"""Phase 0 real-data quality & feasibility audit for Hirakata, Tama, and Sapporo.

Measures EVERY requested metric on REAL e-Stat 2020 & 2025 small-area CSVs and
real 2020 GIS boundary ZIPs (explicitly recording 2025 boundary unavailability):
- Area counts, code match rates, suppression & merge counts/rates
- Year-over-year merge-scope change counts
- Standalone / merged / uncomparable / missing_year rates & failure reasons
- Population coverage of comparable units (2020 & 2025)
- Indeterminate rates from age-unknown sensitivity analysis (0-9, 0-14, 30-44, 65+)
- Quantitative ranking diff vs naive JOIN (top-20 overlap, Spearman rho, concrete shifts)
- Processing time and peak memory (tracemalloc + RSS)
"""

from __future__ import annotations

import json
import time
import tracemalloc
from pathlib import Path
from typing import Any

import numpy as np
import polars as pl
import psutil

from machi.compare.engine import build_comparison_table
from machi.compare.provenance import ProvenanceBundle, SourceTableRef
from machi.config import PHASE0_MUNICIPALITIES, MachiConfig
from machi.engine.index import ColumnarIndex
from machi.ingest.boundary_fetcher import fetch_boundary_zip
from machi.ingest.estat_catalog import resolve_prefecture_tables
from machi.ingest.estat_fetcher import fetch_table_csv
from machi.normalize.boundary import audit_single_year_boundary_zip
from machi.normalize.census_parser import (
    _read_estat_csv_raw,
    parse_age_table,
    parse_housing_table,
)
from machi.normalize.suppression import build_common_units


def _naive_join_ranking(
    csv_2020: Path,
    csv_2025: Path,
    city_codes: tuple[str, ...],
) -> pl.DataFrame:
    """Deliberately naive join mimicking common ad-hoc analysis mistakes:

    - Drops only level-1 total rows (leaves level-3 subtotals mixed with level-4!).
    - Does NOT harmonize `秘匿地域` / `合算地域あり`.
    - Simply inner-joins on raw `(city_code, area_code)`.
    - Ignores `年齢「不詳」`.
    """

    def load_naive(path: Path, suffix: str) -> pl.DataFrame:
        raw = _read_estat_csv_raw(path)
        raw = raw.filter(pl.col("男女").cast(pl.Utf8).str.strip_chars() == "総数")
        df = raw.with_columns(
            pl.col("市区町村コード")
            .cast(pl.Utf8)
            .str.strip_chars()
            .str.zfill(5)
            .alias("city_code"),
            pl.col("町丁字コード").cast(pl.Utf8).str.strip_chars().alias("area_code"),
            pl.col("地域階層レベル").cast(pl.Utf8).str.strip_chars().alias("lv"),
            pl.col("大字・町名").cast(pl.Utf8).fill_null("").str.strip_chars().alias("tname"),
            pl.col("字・丁目名").cast(pl.Utf8).fill_null("").str.strip_chars().alias("sname"),
            pl.col("10～14歳").cast(pl.Int64, strict=False).fill_null(0).alias(f"c10_{suffix}"),
            pl.col("総数")
            .cast(pl.Utf8)
            .str.strip_chars()
            .cast(pl.Int64, strict=False)
            .alias(f"pop_{suffix}"),
            (
                pl.col("0～4歳")
                .cast(pl.Utf8)
                .str.strip_chars()
                .cast(pl.Int64, strict=False)
                .fill_null(0)
                + pl.col("5～9歳")
                .cast(pl.Utf8)
                .str.strip_chars()
                .cast(pl.Int64, strict=False)
                .fill_null(0)
            ).alias(f"c09_{suffix}"),
        ).filter(pl.col("city_code").is_in(list(city_codes)) & (pl.col("lv") != "1"))
        return df.with_columns(
            (pl.col("city_code") + "_" + pl.col("area_code")).alias("raw_key"),
            (pl.col("tname") + pl.col("sname")).alias("area_name"),
        ).select(
            "raw_key",
            "city_code",
            "lv",
            "area_name",
            f"pop_{suffix}",
            f"c09_{suffix}",
            f"c10_{suffix}",
        )

    d20 = load_naive(csv_2020, "2020")
    d25 = load_naive(csv_2025, "2025")
    j = d20.join(
        d25.select("raw_key", "pop_2025", "c09_2025", "c10_2025"), on="raw_key", how="inner"
    )
    return j.with_columns(
        (pl.col("c09_2025") + pl.col("c10_2025") - pl.col("c09_2020") - pl.col("c10_2020")).alias(
            "child014_delta"
        ),
        (pl.col("pop_2025") - pl.col("pop_2020")).alias("pop_delta"),
        (pl.col("c09_2025") - pl.col("c09_2020")).alias("child_delta"),
    )


def _rank_comparison(
    machi_df: pl.DataFrame,
    naive_df: pl.DataFrame,
    metric: str,
    *,
    top_n: int = 20,
    descending: bool = True,
) -> dict[str, Any]:
    """Compare Top-N rankings and Spearman correlation between machi and naive join."""
    m_sub = (
        machi_df.filter(pl.col("stat_status").is_in(["standalone", "merged"]))
        .filter(pl.col(metric).is_not_null())
        .sort([metric, "unit_id"], descending=[descending, False])
    )
    n_sub = naive_df.filter(pl.col(metric).is_not_null()).sort(
        [metric, "raw_key"], descending=[descending, False]
    )

    m_top = m_sub.head(top_n)
    n_top = n_sub.head(top_n)

    m_keys = set(m_top["unit_id"].to_list())
    # Map naive raw_key directly (group units in machi won't match raw_key string!).
    n_keys = set(n_top["raw_key"].to_list())
    overlap = len(m_keys & n_keys)

    # Identify concrete anomalies in naive top-N (level-3 subtotals or merged groups missing).
    naive_only_l3_subtotals = int((n_top["lv"] == "3").sum())
    machi_top_merged_groups = int((m_top["stat_status"] == "merged").sum())
    machi_top_indeterminate = (
        int((m_top["child_verdict"] == "indeterminate").sum())
        if metric == "child_delta" and "child_verdict" in m_top.columns
        else 0
    )

    # Spearman rho on intersecting standalone raw keys.
    both = m_sub.select(pl.col("unit_id").alias("k"), pl.col(metric).alias("m_val")).join(
        n_sub.select(pl.col("raw_key").alias("k"), pl.col(metric).alias("n_val")),
        on="k",
        how="inner",
    )
    spearman_rho: float | None = None
    if len(both) >= 3:
        mr = both["m_val"].rank().to_numpy().astype(np.float64)
        nr = both["n_val"].rank().to_numpy().astype(np.float64)
        spearman_rho = float(np.corrcoef(mr, nr)[0, 1])

    def top_preview(df: pl.DataFrame, key_col: str) -> list[dict[str, Any]]:
        rows = []
        for rank, r in enumerate(df.head(5).iter_rows(named=True), start=1):
            rows.append(
                {
                    "rank": rank,
                    "key": r[key_col],
                    "name": f"{r.get('municipality', '')}{r.get('area_name', '')}".strip(),
                    "delta": r[metric],
                    "extra": (
                        f"stat={r.get('stat_status')},verdict={r.get('child_verdict')}"
                        if "stat_status" in r
                        else f"lv={r.get('lv')}"
                    ),
                }
            )
        return rows

    return {
        "metric": metric,
        "descending": descending,
        "top_n": top_n,
        "machi_vs_naive_top_n_overlap": overlap,
        "overlap_rate": round(overlap / top_n, 4),
        "naive_top_n_l3_rows": naive_only_l3_subtotals,
        "machi_top_n_merged_groups": machi_top_merged_groups,
        "machi_top_n_child_indeterminate": machi_top_indeterminate,
        "spearman_rho_on_common_keys": round(spearman_rho, 6) if spearman_rho is not None else None,
        "common_key_count": len(both),
        "machi_top5": top_preview(m_top, "unit_id"),
        "naive_top5": top_preview(n_top, "raw_key"),
    }


def _pct(num: int, den: int) -> float:
    return round((num / den) * 100.0, 2) if den > 0 else 0.0


def run_phase0_audit(
    *,
    config: MachiConfig | None = None,
    municipality_keys: tuple[str, ...] = ("hirakata", "tama", "sapporo"),
    save_dataset_path: Path = Path("data/processed/phase0_2020_2025.arrow"),
    save_report_json: Path = Path("data/processed/phase0_audit.json"),
) -> dict[str, Any]:
    """Execute full Phase 0 real-data audit and persist harmonized dataset + JSON report."""
    cfg = config or MachiConfig()
    proc = psutil.Process()
    rss_start_mb = proc.memory_info().rss / (1024 * 1024)
    tracemalloc.start()
    t0 = time.perf_counter()

    age20_parts, hou20_parts, age25_parts, hou25_parts = [], [], [], []
    naive_parts = []
    source_refs: list[SourceTableRef] = []
    reconciliation_summary: list[dict[str, Any]] = []
    boundary_2020_audits: dict[str, Any] = {}
    boundary_2025_status: dict[str, Any] = {}
    muni_city_codes: dict[str, tuple[str, ...]] = {}

    for key in municipality_keys:
        m = PHASE0_MUNICIPALITIES[key]
        muni_city_codes[key] = m.city_codes
        csv_paths: dict[tuple[int, str], Path] = {}

        for year in (2020, 2025):
            tables = resolve_prefecture_tables(
                year,
                m.pref_code,
                cache_dir=cfg.cache_dir,
                timeout_s=cfg.request_timeout_s,
                user_agent=cfg.user_agent,
            )
            for tkey in ("age", "housing"):
                ff = fetch_table_csv(
                    tables[tkey],
                    cfg.raw_dir,
                    timeout_s=cfg.request_timeout_s,
                    user_agent=cfg.user_agent,
                )
                csv_paths[(year, tkey)] = ff.local_path
                e = ff.entry
                source_refs.append(
                    SourceTableRef(
                        year=e.year,
                        table_key=e.table_key,
                        table_number=e.table_number,
                        title=e.title,
                        stat_inf_id=e.stat_inf_id,
                        survey_date=e.survey_date,
                        published_date=e.published_date,
                        source_page_url=e.source_page_url,
                        download_url=e.download_url,
                        is_raw=e.is_raw,
                    )
                )

            age_df, _, age_rep = parse_age_table(
                csv_paths[(year, "age")], year, city_codes=m.city_codes
            )
            hou_df, _, hou_rep = parse_housing_table(
                csv_paths[(year, "housing")], year, city_codes=m.city_codes
            )
            for r in age_rep + hou_rep:
                reconciliation_summary.append(
                    {
                        "muni": key,
                        "city_code": r.city_code,
                        "year": r.year,
                        "table": r.table_key,
                        "total_l1": r.total_l1,
                        "leaf_sum": r.leaf_sum,
                        "diff": r.diff,
                        "ok": r.ok,
                    }
                )
            if year == 2020:
                age20_parts.append(age_df)
                hou20_parts.append(hou_df)
            else:
                age25_parts.append(age_df)
                hou25_parts.append(hou_df)

        naive_parts.append(
            _naive_join_ranking(
                csv_paths[(2020, "age")],
                csv_paths[(2025, "age")],
                m.city_codes,
            )
        )

        # Boundary checks (2020 available; 2025 checked gracefully).
        for cc in m.city_codes:
            b20 = fetch_boundary_zip(2020, cc, cfg.raw_dir, timeout_s=cfg.request_timeout_s)
            if b20.available and b20.local_path is not None:
                boundary_2020_audits[cc] = audit_single_year_boundary_zip(b20.local_path)
            else:
                boundary_2020_audits[cc] = {"available": False, "reason": b20.reason}

            b25 = fetch_boundary_zip(2025, cc, cfg.raw_dir, timeout_s=cfg.request_timeout_s)
            boundary_2025_status[cc] = {
                "available": b25.available,
                "status_code": b25.status_code,
                "reason": b25.reason,
            }

    age20_all = pl.concat(age20_parts)
    hou20_all = pl.concat(hou20_parts)
    age25_all = pl.concat(age25_parts)
    hou25_all = pl.concat(hou25_parts)
    naive_all = pl.concat(naive_parts)

    provenance = ProvenanceBundle(
        dataset_name="phase0_hirakata_tama_sapporo",
        base_year=2020,
        target_year=2025,
        source_tables=tuple(source_refs),
        boundary_sources={
            "2020_available_cities": sum(
                1 for v in boundary_2020_audits.values() if v.get("feature_count", 0) > 0
            ),
            "2025_available_cities": sum(
                1 for v in boundary_2025_status.values() if v.get("available", False)
            ),
            "2025_note": "取得結果は市区別に記録。年度間の境界照合は未実施。",
        },
    )

    comp = build_comparison_table(
        age20_all,
        hou20_all,
        age25_all,
        hou25_all,
        provenance=provenance,
        boundary_policy=cfg.boundary_policy,
        sensitivity_policy=cfg.sensitivity_policy,
    )
    df = comp.table

    # Save Arrow IPC cache.
    idx = ColumnarIndex.from_polars(df, metadata=provenance.to_dict())
    idx.save_ipc(save_dataset_path)

    elapsed_s = time.perf_counter() - t0
    _, peak_py_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    rss_end_mb = proc.memory_info().rss / (1024 * 1024)

    # Helper to compute detailed metrics for a slice (overall or per municipality).
    def summarize_slice(
        label: str,
        city_codes: tuple[str, ...],
        a20: pl.DataFrame,
        a25: pl.DataFrame,
        cdf: pl.DataFrame,
    ) -> dict[str, Any]:
        keys20 = set(a20["raw_key"].to_list())
        keys25 = set(a25["raw_key"].to_list())
        union_keys = keys20 | keys25
        inter_keys = keys20 & keys25

        sup20 = int((a20["suppression_flag"] == "秘匿地域").sum())
        sup25 = int((a25["suppression_flag"] == "秘匿地域").sum())
        host20 = int((a20["suppression_flag"] == "合算地域あり").sum())
        host25 = int((a25["suppression_flag"] == "合算地域あり").sum())

        n_units = len(cdf)
        st_counts = dict(cdf.group_by("stat_status").len().iter_rows())
        n_standalone = int(st_counts.get("standalone", 0))
        n_merged = int(st_counts.get("merged", 0))
        n_uncomp = int(st_counts.get("uncomparable", 0))
        n_missing = int(st_counts.get("missing_year", 0))
        n_comp_total = n_standalone + n_merged

        # Population coverage (2020 & 2025).
        pop20_all = int(cdf["pop_total_2020"].fill_null(0).sum())
        pop25_all = int(cdf["pop_total_2025"].fill_null(0).sum())
        comp_df = cdf.filter(pl.col("stat_status").is_in(["standalone", "merged"]))
        pop20_comp = int(comp_df["pop_total_2020"].fill_null(0).sum())
        pop25_comp = int(comp_df["pop_total_2025"].fill_null(0).sum())

        # Merge-scope changed units in this slice.
        changed_units = build_common_units(a20, a25)[2].merge_scope_changed_units

        # Uncomparable reason breakdown.
        uncomp_reasons = dict(
            cdf.filter(pl.col("stat_status").is_in(["uncomparable", "missing_year"]))
            .group_by("stat_reason")
            .len()
            .iter_rows()
        )

        # Age-unknown sensitivity indeterminate rates among comparable units.
        indet: dict[str, Any] = {}
        for col_prefix, jp_label in (
            ("child", "0〜9歳"),
            ("child014", "0〜14歳"),
            ("adult", "30〜44歳"),
            ("elderly", "65歳以上"),
        ):
            vc = dict(comp_df.group_by(f"{col_prefix}_verdict").len().iter_rows())
            n_inc = int(vc.get("increase", 0))
            n_dec = int(vc.get("decrease", 0))
            n_ind = int(vc.get("indeterminate", 0))
            indet[col_prefix] = {
                "label": jp_label,
                "increase": n_inc,
                "decrease": n_dec,
                "unchanged": vc.get("unchanged", 0),
                "legacy_indeterminate": n_ind + vc.get("unchanged", 0),
                "indeterminate": n_ind,
                "indeterminate_rate_pct": _pct(n_ind, n_comp_total),
            }

        return {
            "label": label,
            "city_codes": list(city_codes),
            "atomic_rows_2020": len(a20),
            "atomic_rows_2025": len(a25),
            "raw_key_union": len(union_keys),
            "raw_key_intersection": len(inter_keys),
            "raw_key_match_rate_pct": _pct(len(inter_keys), len(union_keys)),
            "suppressed_2020": sup20,
            "suppressed_2020_pct": _pct(sup20, len(a20)),
            "suppressed_2025": sup25,
            "suppressed_2025_pct": _pct(sup25, len(a25)),
            "merge_hosts_2020": host20,
            "merge_hosts_2020_pct": _pct(host20, len(a20)),
            "merge_hosts_2025": host25,
            "merge_hosts_2025_pct": _pct(host25, len(a25)),
            "common_units_total": n_units,
            "standalone_units": n_standalone,
            "standalone_rate_pct": _pct(n_standalone, n_units),
            "merged_units": n_merged,
            "merged_rate_pct": _pct(n_merged, n_units),
            "uncomparable_units": n_uncomp,
            "uncomparable_rate_pct": _pct(n_uncomp, n_units),
            "missing_year_units": n_missing,
            "missing_year_rate_pct": _pct(n_missing, n_units),
            "uncomparable_or_missing_reasons": uncomp_reasons,
            "merge_scope_changed_units": changed_units,
            "pop_2020_total": pop20_all,
            "pop_2025_total": pop25_all,
            "pop_2020_comparable_coverage_pct": _pct(pop20_comp, pop20_all),
            "pop_2025_comparable_coverage_pct": _pct(pop25_comp, pop25_all),
            "age_unknown_sensitivity": indet,
        }

    all_city_codes = tuple(c for codes in muni_city_codes.values() for c in codes)
    by_muni: dict[str, Any] = {}
    for key, codes in muni_city_codes.items():
        m_label = PHASE0_MUNICIPALITIES[key].label
        by_muni[key] = summarize_slice(
            m_label,
            codes,
            age20_all.filter(pl.col("city_code").is_in(list(codes))),
            age25_all.filter(pl.col("city_code").is_in(list(codes))),
            df.filter(pl.col("city_code").is_in(list(codes))),
        )

    overall = summarize_slice("3自治体合計", all_city_codes, age20_all, age25_all, df)

    # Check age vs housing suppression parity for target cities.
    sup_parity_2020 = set(
        age20_all.select("raw_key", "suppression_flag", "suppressed_to", "merged_from").iter_rows()
    ) == set(
        hou20_all.select("raw_key", "suppression_flag", "suppressed_to", "merged_from").iter_rows()
    )
    sup_parity_2025 = set(
        age25_all.select("raw_key", "suppression_flag", "suppressed_to", "merged_from").iter_rows()
    ) == set(
        hou25_all.select("raw_key", "suppression_flag", "suppressed_to", "merged_from").iter_rows()
    )

    # Also check exact pop_delta sum vs L1 city total delta!
    l1_pop20 = sum(
        r["total_l1"] for r in reconciliation_summary if r["year"] == 2020 and r["table"] == "age"
    )
    l1_pop25 = sum(
        r["total_l1"] for r in reconciliation_summary if r["year"] == 2025 and r["table"] == "age"
    )
    naive_pop20 = int(naive_all["pop_2020"].fill_null(0).sum())
    naive_pop25 = int(naive_all["pop_2025"].fill_null(0).sum())

    rankings = {
        "pop_delta_top20_inc": _rank_comparison(
            df, naive_all, "pop_delta", top_n=20, descending=True
        ),
        "pop_delta_top20_dec": _rank_comparison(
            df, naive_all, "pop_delta", top_n=20, descending=False
        ),
        "child_0_9_delta_top20_inc": _rank_comparison(
            df, naive_all, "child_delta", top_n=20, descending=True
        ),
        "child_0_14_delta_top20_inc": _rank_comparison(
            df,
            naive_all,
            "child014_delta",
            top_n=20,
            descending=True,
        ),
    }

    report: dict[str, Any] = {
        "data_kind": "REAL_ESTAT_OFFICIAL_DATA",
        "overall": overall,
        "by_municipality": by_muni,
        "suppression_audit": {
            "atomic_rows_base": comp.suppression_audit.atomic_rows_base,
            "atomic_rows_target": comp.suppression_audit.atomic_rows_target,
            "suppressed_rows_base": comp.suppression_audit.suppressed_rows_base,
            "suppressed_rows_target": comp.suppression_audit.suppressed_rows_target,
            "merge_host_rows_base": comp.suppression_audit.merge_host_rows_base,
            "merge_host_rows_target": comp.suppression_audit.merge_host_rows_target,
            "unresolved_refs_base": comp.suppression_audit.unresolved_refs_base,
            "unresolved_refs_target": comp.suppression_audit.unresolved_refs_target,
            "merge_scope_changed_units_union_find": comp.suppression_audit.merge_scope_changed_units,
            "merge_scope_changed_raw_areas": comp.suppression_audit.merge_scope_changed_raw_areas,
            "age_housing_suppression_parity_2020": sup_parity_2020,
            "age_housing_suppression_parity_2025": sup_parity_2025,
        },
        "reconciliation": {
            "total_checks": len(reconciliation_summary),
            "failed_checks": sum(1 for r in reconciliation_summary if not r["ok"]),
            "l1_pop_2020_total": l1_pop20,
            "l1_pop_2025_total": l1_pop25,
            "naive_join_pop_2020_sum": naive_pop20,
            "naive_join_pop_2025_sum": naive_pop25,
            "naive_double_count_error_2020": naive_pop20 - l1_pop20,
            "naive_double_count_error_2025": naive_pop25 - l1_pop25,
        },
        "ranking_comparison_vs_naive_join": rankings,
        "boundary_audit": {
            "2020_cities_loaded": sum(
                1 for v in boundary_2020_audits.values() if v.get("feature_count", 0) > 0
            ),
            "2020_total_features": sum(
                int(v.get("feature_count", 0)) for v in boundary_2020_audits.values()
            ),
            "2020_total_invalid_geoms": sum(
                int(v.get("invalid_count", 0)) for v in boundary_2020_audits.values()
            ),
            "2020_total_empty_geoms": sum(
                int(v.get("empty_count", 0)) for v in boundary_2020_audits.values()
            ),
            "2020_per_city": boundary_2020_audits,
            "2025_availability": boundary_2025_status,
            "2025_note": "取得結果は市区別に記録。年度間の境界照合は未実施。",
        },
        "performance": {
            "total_elapsed_s": round(elapsed_s, 3),
            "peak_python_alloc_mb": round(peak_py_bytes / (1024 * 1024), 2),
            "rss_start_mb": round(rss_start_mb, 2),
            "rss_end_mb": round(rss_end_mb, 2),
            "dataset_saved_path": str(save_dataset_path),
            "dataset_size_kb": round(save_dataset_path.stat().st_size / 1024, 1),
        },
    }

    save_report_json.parent.mkdir(parents=True, exist_ok=True)
    save_report_json.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report
