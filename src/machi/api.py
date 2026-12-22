"""Public high-level API for machi."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import numpy as np
import polars as pl

from machi.compare.engine import build_comparison_table
from machi.compare.provenance import ProvenanceBundle, SourceTableRef
from machi.config import (
    PHASE0_MUNICIPALITIES,
    BoundaryPolicy,
    MachiConfig,
    SensitivityPolicy,
)
from machi.engine.index import ColumnarIndex
from machi.engine.query import ComparisonResult
from machi.ingest.boundary_fetcher import fetch_boundary_zip
from machi.ingest.estat_catalog import resolve_prefecture_tables
from machi.ingest.estat_fetcher import fetch_table_csv
from machi.normalize.census_parser import parse_age_table, parse_housing_table

HELP = "対応年は2020→2025。標準データは枚方市・多摩市・札幌市。python scripts/run_phase0.py で取得できます。他の地域・年度は自動取得未対応です。"

DEFAULT_SIMILAR_FEATURES: tuple[str, ...] = (
    "pop_total_2020",
    "elderly_rate_2020",
    "detached_house_ratio_2020",
    "child_rate_2020",
)


@dataclass
class Machi:
    """High-level entry point for Japanese small-area official statistics analysis.

    Example:
        >>> db = Machi.load("data/processed/phase0_2020_2025.arrow")
        >>> res = (
        ...     db.compare(2020, 2025)
        ...       .filter(prefecture="大阪府", elderly_rate_2020_min=0.3, child_delta_min=1)
        ...       .sort("child_delta", descending=True)
        ... )
        >>> res.summary()
    """

    index: ColumnarIndex
    provenance: ProvenanceBundle | None = None
    base_year: int = 2020
    target_year: int = 2025

    @classmethod
    def from_dataframe(
        cls,
        df: pl.DataFrame,
        *,
        provenance: ProvenanceBundle | None = None,
        base_year: int = 2020,
        target_year: int = 2025,
        build_unit_lookup: bool = True,
    ) -> Machi:
        """Create a Machi instance directly from a Polars DataFrame."""
        meta = provenance.to_dict() if provenance else {}
        idx = ColumnarIndex.from_polars(
            df,
            metadata=meta,
            build_unit_lookup=build_unit_lookup,
        )
        return cls(index=idx, provenance=provenance, base_year=base_year, target_year=target_year)

    @classmethod
    def load(
        cls,
        path: str | Path = "data/processed/phase0_2020_2025.arrow",
        *,
        build_unit_lookup: bool = True,
    ) -> Machi:
        """Load a cached Arrow IPC dataset using memory mapping (`mmap`) for instant startup."""
        p = Path(path)
        if not p.exists():
            raise FileNotFoundError(
                f"Dataset not found at {p}. Build it first with Machi.build_municipalities() "
                f"or pass an explicit Arrow IPC / Parquet path. {HELP}"
            )
        if p.suffix.lower() in (".arrow", ".ipc", ".feather"):
            idx = ColumnarIndex.load_ipc(p, build_unit_lookup=build_unit_lookup)
        elif p.suffix.lower() == ".parquet":
            df = pl.read_parquet(p)
            idx = ColumnarIndex.from_polars(df, build_unit_lookup=build_unit_lookup)
        else:
            raise ValueError(f"Unsupported dataset format: {p.suffix}")

        prov: ProvenanceBundle | None = None
        if idx.metadata and "source_tables" in idx.metadata:
            src_tbls = tuple(SourceTableRef(**t) for t in idx.metadata.get("source_tables", []))
            extra = {k: idx.metadata[k] for k in ("formulas", "notes") if k in idx.metadata}
            prov = ProvenanceBundle(
                **extra,
                dataset_name=idx.metadata.get("dataset_name", p.stem),
                base_year=int(idx.metadata.get("base_year", 2020)),
                target_year=int(idx.metadata.get("target_year", 2025)),
                value_type=idx.metadata.get("value_type", "原数値（不詳補完値なし）"),
                source_tables=src_tbls,
                boundary_sources=idx.metadata.get("boundary_sources", {}),
            )
        return cls(
            index=idx,
            provenance=prov,
            base_year=prov.base_year if prov else 2020,
            target_year=prov.target_year if prov else 2025,
        )

    def save(self, path: str | Path) -> Path:
        """Save the underlying table to Arrow IPC for fast mmap reloads."""
        return self.index.save_ipc(Path(path))

    @classmethod
    def build_municipalities(
        cls,
        municipality_keys: tuple[str, ...] = ("hirakata", "tama", "sapporo"),
        *,
        config: MachiConfig | None = None,
        save_path: str | Path | None = None,
        fetch_boundaries: bool = True,
    ) -> Machi:
        """Download (or reuse cache), normalize, harmonize, and index target municipalities."""
        cfg = config or MachiConfig()
        boundary_policy = cfg.boundary_policy or BoundaryPolicy()
        sensitivity_policy = cfg.sensitivity_policy or SensitivityPolicy()

        age_2020_parts: list[pl.DataFrame] = []
        hou_2020_parts: list[pl.DataFrame] = []
        age_2025_parts: list[pl.DataFrame] = []
        hou_2025_parts: list[pl.DataFrame] = []
        source_refs: list[SourceTableRef] = []
        boundary_info: dict[str, Any] = {"2020": {}, "2025": {}}

        # Group target city codes by prefecture to download each pref CSV only once.
        by_pref: dict[str, list[str]] = {}
        for key in municipality_keys:
            if key not in PHASE0_MUNICIPALITIES:
                raise ValueError(HELP)
            m = PHASE0_MUNICIPALITIES[key]
            by_pref.setdefault(m.pref_code, []).extend(m.city_codes)

        for pref_code, city_codes in sorted(by_pref.items()):
            cc_tuple = tuple(sorted(set(city_codes)))
            for year in (2020, 2025):
                tables = resolve_prefecture_tables(
                    year,
                    pref_code,
                    cache_dir=cfg.cache_dir,
                    timeout_s=cfg.request_timeout_s,
                    user_agent=cfg.user_agent,
                )
                age_file = fetch_table_csv(
                    tables["age"],
                    cfg.raw_dir,
                    timeout_s=cfg.request_timeout_s,
                    user_agent=cfg.user_agent,
                )
                hou_file = fetch_table_csv(
                    tables["housing"],
                    cfg.raw_dir,
                    timeout_s=cfg.request_timeout_s,
                    user_agent=cfg.user_agent,
                )
                for ff in (age_file, hou_file):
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
                age_df, _, _ = parse_age_table(age_file.local_path, year, city_codes=cc_tuple)
                hou_df, _, _ = parse_housing_table(hou_file.local_path, year, city_codes=cc_tuple)
                if year == 2020:
                    age_2020_parts.append(age_df)
                    hou_2020_parts.append(hou_df)
                else:
                    age_2025_parts.append(age_df)
                    hou_2025_parts.append(hou_df)

            if fetch_boundaries:
                for cc in cc_tuple:
                    for year in (2020, 2025):
                        br = fetch_boundary_zip(
                            year,
                            cc,
                            cfg.raw_dir,
                            timeout_s=cfg.request_timeout_s,
                            user_agent=cfg.user_agent,
                        )
                        boundary_info[str(year)][cc] = {
                            "available": br.available,
                            "status_code": br.status_code,
                            "reason": br.reason,
                        }

        provenance = ProvenanceBundle(
            dataset_name=",".join(municipality_keys),
            base_year=2020,
            target_year=2025,
            source_tables=tuple(source_refs),
            boundary_sources=boundary_info,
        )

        comp = build_comparison_table(
            pl.concat(age_2020_parts),
            pl.concat(hou_2020_parts),
            pl.concat(age_2025_parts),
            pl.concat(hou_2025_parts),
            provenance=provenance,
            boundary_policy=boundary_policy,
            sensitivity_policy=sensitivity_policy,
        )

        instance = cls.from_dataframe(comp.table, provenance=provenance)
        if save_path is not None:
            p = Path(save_path)
            instance.save(p)
            # Save audit metadata sidecar for reproducibility.
            p.with_suffix(".suppression_audit.json").write_text(
                json.dumps(
                    {
                        "atomic_rows_base": comp.suppression_audit.atomic_rows_base,
                        "atomic_rows_target": comp.suppression_audit.atomic_rows_target,
                        "suppressed_rows_base": comp.suppression_audit.suppressed_rows_base,
                        "suppressed_rows_target": comp.suppression_audit.suppressed_rows_target,
                        "merge_scope_changed_units": comp.suppression_audit.merge_scope_changed_units,
                        "unresolved_refs_base": comp.suppression_audit.unresolved_refs_base,
                        "unresolved_refs_target": comp.suppression_audit.unresolved_refs_target,
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
        return instance

    def compare(
        self,
        base_year: int = 2020,
        target_year: int = 2025,
        *,
        mode: Literal["raw", "conservative", "estimated"] = "conservative",
        include_uncomparable: bool = False,
        include_unverified_boundary: bool = True,
    ) -> ComparisonResult:
        """Return a lazy `ComparisonResult` view with explicit comparability defaults."""
        if base_year != self.base_year or target_year != self.target_year:
            raise ValueError(
                f"Loaded dataset covers {self.base_year}->{self.target_year}, "
                f"requested {base_year}->{target_year}. {HELP}"
            )
        if mode not in ("raw", "conservative", "estimated"):
            raise ValueError("mode は raw / conservative / estimated から選択してください")
        if mode == "estimated" and "child_estimated_delta" not in self.index.numeric:
            raise ValueError(
                "推定列がありません。python scripts/run_phase0.py で再構築してください"
            )
        res = ComparisonResult(index=self.index, provenance=self.provenance, mode=mode)
        if not include_uncomparable and "stat_status" in self.index.categories:
            res = res.filter(("stat_status", "in", ("standalone", "merged")))
        if not include_unverified_boundary:
            if "boundary_status" not in self.index.categories:
                raise ValueError("境界情報がないため検証済み比較はできません")
            res = res.filter(("boundary_status", "==", "verified"))
        return res

    def search(self, query: str, *, limit: int = 20) -> pl.DataFrame:
        """Search small areas by partial match on code, prefecture, municipality, or area name."""
        if limit < 1:
            raise ValueError("limit は1以上を指定してください")
        q = query.strip()
        cols = [
            c
            for c in (
                "unit_id",
                "pref_name",
                "municipality",
                "area_name",
                "stat_status",
                "boundary_status",
                "comparability",
                "pop_total_2020",
                "pop_total_2025",
                "child_delta",
                "elderly_rate_2020",
            )
            if c in self.index.table.column_names
        ]
        df = pl.from_arrow(self.index.table.select(cols))
        if not q:
            return df.head(limit)
        fields = [
            pl.col(c).cast(pl.String)
            for c in cols
            if c in ("unit_id", "pref_name", "municipality", "area_name")
        ]
        names = [pl.col(c) for c in ("pref_name", "municipality", "area_name") if c in cols]
        if names:
            fields.append(pl.concat_str(names))
        if len(names) > 1:
            fields.append(pl.concat_str(names[-2:]))
        hits = df.filter(pl.any_horizontal([f.str.contains(q, literal=True) for f in fields])).head(
            limit
        )
        if hits.is_empty():
            import warnings

            warnings.warn(f"「{q}」は見つかりません。{HELP}", UserWarning, stacklevel=2)
        return hits

    def explain(self, unit_id: str) -> dict[str, Any]:
        """出典、集計範囲、計算式と判定根拠。"""
        return self.compare(include_uncomparable=True).explain(unit_id)

    def definitions(self) -> dict[str, str]:
        """Return a copy of the dataset's indicator dictionary (including sensitivity terms)."""
        defs = dict(
            (
                self.provenance or ProvenanceBundle("custom", self.base_year, self.target_year)
            ).formulas
        )
        defs.setdefault(
            "increase_tipping_share",
            "raw_delta / U_2020（raw_delta>0かつU_2020>0）。等号時は横ばい、厳密反転には超過が必要（確率ではない）",
        )
        defs.setdefault(
            "decrease_tipping_share",
            "abs(raw_delta) / U_2025（raw_delta<0かつU_2025>0）。等号時は横ばい、厳密反転には超過が必要（確率ではない）",
        )
        defs.setdefault(
            "min_flip_count",
            "厳密に増減方向を反転させる最小整数人数（|raw_delta|+1、不詳人数未満で実行可能な場合のみ算出）",
        )
        defs.setdefault(
            "scenario_delta_bounds",
            "[raw_delta + share_min*U_2025 - share_max*U_2020, raw_delta + share_max*U_2025 - share_min*U_2020]",
        )
        return defs

    def imputation_profile(
        self,
        region: str | None = None,
        *,
        threshold: float = 0.05,
        profile_path: str | Path = "data/processed/imputation_profiles_2025.json",
    ) -> dict[str, Any]:
        """Inspect 2025 official CANCEIS imputation characteristics for a municipality.

        Helps evaluate whether a scenario assumption (e.g. `unknown_share_max=0.05`)
        is realistic for that municipality. Does NOT treat 5% as a universal default.
        """
        from machi.compare.imputation_profile import lookup_imputation_profile

        return lookup_imputation_profile(region, profile_path=profile_path, threshold=threshold)

    def _resolve_target_row(self, target: str) -> int:
        if not target.strip():
            raise ValueError("地名またはunit_idを入力してください")
        try:
            return self.index.lookup(target)
        except KeyError:
            pass
        hits = self.search(target, limit=6)
        if not len(hits):
            raise KeyError(f"{target}: {HELP}")
        if len(hits) > 1:
            raise ValueError(
                f"複数候補があります。search() で確認しunit_idを指定してください。候補例 {hits['unit_id'].to_list()}"
            )
        return self.index.lookup(hits["unit_id"][0])

    def _similar_city(self, target: str, n: int) -> pl.DataFrame:
        """Pool comparable areas within each of the three study cities."""
        cols = [
            "municipality",
            "pop_total_2020",
            "pop_total_2025",
            "pop_known_age_2020",
            "pop_0_9_2020",
            "pop_65_plus_2020",
            "hh_main_2020",
            "hh_detached_2020",
        ]
        _, ids = self.compare()._eval()
        frame = pl.from_arrow(self.index.table.select(cols).take(ids))
        city = (
            pl.when(pl.col("municipality").str.starts_with("札幌市"))
            .then(pl.lit("札幌市"))
            .otherwise(pl.col("municipality"))
        )
        group = (
            frame.group_by(city.alias("city"))
            .agg(pl.col(cols[1:]).sum())
            .with_columns(
                (pl.col("pop_total_2025") - pl.col("pop_total_2020")).alias("pop_delta"),
                (pl.col("pop_65_plus_2020") / pl.col("pop_known_age_2020")).alias(
                    "elderly_rate_2020"
                ),
                (pl.col("pop_0_9_2020") / pl.col("pop_known_age_2020")).alias("child_rate_2020"),
                (pl.col("hh_detached_2020") / pl.col("hh_main_2020")).alias(
                    "detached_house_ratio_2020"
                ),
            )
            .sort("city")
        )
        distances = []
        for f in DEFAULT_SIMILAR_FEATURES:
            col = pl.col(f)
            distances.append(
                ((col - col.filter(pl.col("city") == target).first()) / col.std(ddof=0)).fill_nan(
                    0.0
                )
                ** 2
            )
        return (
            group.with_columns(
                pl.sum_horizontal(distances).sqrt().alias("similarity_distance"),
                pl.lit("比較対象小地域の合計・探索用").alias("scope"),
            )
            .filter(pl.col("city") != target)
            .sort(["similarity_distance", "city"])
            .head(n)
        )

    def similar(
        self,
        target: str,
        *,
        features: tuple[str, ...] = DEFAULT_SIMILAR_FEATURES,
        k: int | None = None,
        n: int | None = None,
        same_municipality: bool = False,
    ) -> pl.DataFrame:
        """Find comparable peer areas with similar baseline characteristics (explainable z-distance).

        Returns the top-k nearest peers along with exact Euclidean z-distance and per-feature
        baseline values so analysts can verify why each peer was selected.
        """
        if k is not None and n is not None:
            raise ValueError("n と k は片方だけ指定してください")
        k = k if k is not None else (n if n is not None else 10)
        if k < 1:
            raise ValueError("n は1以上を指定してください")
        if (
            target in {m.label for m in PHASE0_MUNICIPALITIES.values()}
            and "pop_known_age_2020" in self.index.numeric
            and self.provenance
            and self.provenance.source_tables
            and not self.search(target, limit=1).is_empty()
        ):
            if features != DEFAULT_SIMILAR_FEATURES or same_municipality:
                raise ValueError("市別比較は既定の特徴量のみです")
            return self._similar_city(target, k)
        row_idx = self._resolve_target_row(target)
        usable = [f for f in features if f in self.index.numeric]
        if not usable or len(usable) != len(features):
            raise ValueError(f"No usable numeric features found in {features}")

        n = self.index.n_rows
        valid_mask = np.ones(n, dtype=bool)
        if "stat_status" in self.index.categories:
            cat = self.index.categories["stat_status"]
            ok_codes = [cat.vocab[v] for v in ("standalone", "merged") if v in cat.vocab]
            if not ok_codes:
                raise ValueError("統計比較可能な地域がありません")
            if ok_codes:
                sm = np.zeros(n, dtype=bool)
                for c in ok_codes:
                    sm |= cat.codes == c
                valid_mask &= sm

        if same_municipality and "city_code" in self.index.categories:
            cc_cat = self.index.categories["city_code"]
            t_cc = int(cc_cat.codes[row_idx])
            valid_mask &= cc_cat.codes == t_cc

        cols_mat: list[np.ndarray] = []
        for f in usable:
            nc = self.index.numeric[f]
            arr = nc.values.astype(np.float64, copy=False)
            if nc.valid is not None:
                valid_mask &= nc.valid
            valid_mask &= np.isfinite(arr)
            cols_mat.append(arr)

        if not valid_mask[row_idx]:
            raise ValueError(f"Target row {target!r} has missing feature values for {usable}")

        dist2 = np.zeros(n, dtype=np.float64)
        for arr in cols_mat:
            vals_ok = arr[valid_mask]
            std = float(np.std(vals_ok))
            if std <= 1e-12:
                continue
            z_diff = (arr - float(arr[row_idx])) / std
            dist2 += z_diff * z_diff

        valid_mask[row_idx] = False  # exclude self
        cand = np.flatnonzero(valid_mask)
        if cand.size == 0:
            return pl.DataFrame()
        d = np.sqrt(dist2[cand])
        kk = min(k, cand.size)
        order = np.argsort(d, kind="stable")[:kk]
        best_idx = cand[order]
        best_dist = d[order]

        import pyarrow as pa

        sub = pl.from_arrow(self.index.table.take(pa.array(best_idx, type=pa.int64())))
        show_cols = [
            c
            for c in (
                "unit_id",
                "pref_name",
                "municipality",
                "area_name",
                "stat_status",
                "boundary_status",
                *usable,
                "pop_delta",
                "child_delta",
                "child_verdict",
                "elderly_rate_pt",
                "apartment_delta",
            )
            if c in sub.columns
        ]
        return sub.select(show_cols).with_columns(
            pl.Series("similarity_distance", np.round(best_dist, 4))
        )

    def trend(self, target: str) -> pl.DataFrame:
        """Return multi-year long-form trend table for a target area.

        Currently exposes 2020 and 2025; designed to accept additional census years
        (e.g., 2005-2025 mesh statistics) without breaking callers.
        """
        row_idx = self._resolve_target_row(target)
        row = self.index.table.slice(row_idx, 1).to_pylist()[0]
        records = []
        for yr in (self.base_year, self.target_year):
            records.append(
                {
                    "unit_id": row.get("unit_id"),
                    "area_name": f"{row.get('pref_name', '')}{row.get('municipality', '')}{row.get('area_name', '')}",
                    "year": yr,
                    "pop_total": row.get(f"pop_total_{yr}"),
                    "pop_0_9": row.get(f"pop_0_9_{yr}"),
                    "pop_0_14": row.get(f"pop_0_14_{yr}"),
                    "pop_15_64": row.get(f"pop_15_64_{yr}"),
                    "pop_30_44": row.get(f"pop_30_44_{yr}"),
                    "pop_65_plus": row.get(f"pop_65_plus_{yr}"),
                    "pop_75_plus": row.get(f"pop_75_plus_{yr}"),
                    "pop_age_unknown": row.get(f"pop_age_unknown_{yr}"),
                    "elderly_rate": row.get(f"elderly_rate_{yr}"),
                    "hh_total": row.get(f"hh_total_{yr}"),
                    "hh_detached": row.get(f"hh_detached_{yr}"),
                    "hh_apartment": row.get(f"hh_apartment_{yr}"),
                }
            )
        return pl.DataFrame(records)
