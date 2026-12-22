"""Verify 6-cohort identities, 82-city conservation, and v0.3.0 immutability.

Uses only local cached files in data/raw/demo/ and never writes to dist/.
"""

from __future__ import annotations

import csv
import gzip
import hashlib
import json
from pathlib import Path

import openpyxl
import polars as pl

from machi.cohorts import AGE_COHORTS
from machi.compare.engine import build_comparison_table
from machi.compare.provenance import ProvenanceBundle
from machi.compare.robustness import (
    compute_robustness,
    compute_sensitivity,
    compute_sensitivity_curve,
)
from machi.normalize.census_parser import AGE_BAND_MAP, parse_age_table, parse_housing_table

try:
    from scripts import build_release
    from scripts.build_demo_data import comparable_wards
except ImportError:
    import build_release
    from build_demo_data import comparable_wards

DATA_DIR = Path("data/raw/demo")
V030_PARQUET = Path("dist/release-v0.3.0/machi_small_area_v0.3.0.parquet")
V040_DIR = Path("dist/release-v0.4.0-dev")
BAND_JP = tuple(list(AGE_BAND_MAP.keys())[1:22])
BAND_EN = tuple(list(AGE_BAND_MAP.values())[1:22])
EN_TO_JP = {en: jp for jp, en in AGE_BAND_MAP.items()}


def _cached_path(sid: str, kind: int, expected_sha: str) -> Path:
    path = DATA_DIR / (sid + (".csv" if kind else ".xlsx"))
    if not path.exists():
        raise FileNotFoundError(f"Missing cached file: {path}")
    if hashlib.sha256(path.read_bytes()).hexdigest() != expected_sha:
        raise ValueError(f"SHA-256 mismatch: {path}")
    return path


def _parse_int(raw: str) -> int | None:
    s = raw.strip()
    if s == "-":
        return 0
    if s in ("", "X", "x", "…"):
        return None
    return int(s.replace(",", ""))


def _independent_city_totals(
    csv_path: Path, city_codes: tuple[str, ...]
) -> dict[str, dict[str, int]]:
    """Independently read raw e-Stat CSV L1 totals without reusing census_parser."""
    text = csv_path.read_bytes().decode("cp932")
    lines = text.splitlines()
    header_idx = next(
        i for i, ln in enumerate(lines[:30]) if "市区町村コード" in ln and "町丁字コード" in ln
    )
    reader = csv.DictReader(lines[header_idx:])
    target = set(city_codes)
    totals: dict[str, dict[str, int]] = {}
    for row in reader:
        if row["男女"].strip() != "総数":
            continue
        code = row["市区町村コード"].strip().zfill(5)
        if code not in target:
            continue
        if row["地域階層レベル"].strip() != "1":
            continue
        pop_total = _parse_int(row["総数"])
        pop_unk = _parse_int(row["年齢「不詳」"])
        if pop_total is None or pop_unk is None:
            raise ValueError(f"Unexpected suppressed L1 row: {csv_path} {code}")
        named = {}
        for jp, en in zip(BAND_JP, BAND_EN, strict=True):
            v = _parse_int(row[jp])
            if v is None:
                raise ValueError(f"Unexpected suppressed L1 band {jp}: {csv_path} {code}")
            named[en] = v
        acc = totals.setdefault(
            code, {"pop_total": 0, "pop_age_unknown": 0, **{c.pop_col: 0 for c in AGE_COHORTS}}
        )
        acc["pop_total"] += pop_total
        acc["pop_age_unknown"] += pop_unk
        for c in AGE_COHORTS:
            acc[c.pop_col] += sum(named[b] for b in c.bands)
    return totals


def _independent_atomic_sums(csv_path: Path, atomic_keys: set[str]) -> dict[str, int]:
    """Independently sum 5-year bands over the exact published atomic raw_keys."""
    text = csv_path.read_bytes().decode("cp932")
    lines = text.splitlines()
    header_idx = next(
        i for i, ln in enumerate(lines[:30]) if "市区町村コード" in ln and "町丁字コード" in ln
    )
    reader = csv.DictReader(lines[header_idx:])
    sums = {"pop_total": 0, "pop_age_unknown": 0, **{c.pop_col: 0 for c in AGE_COHORTS}}
    seen = 0
    for row in reader:
        if row["男女"].strip() != "総数":
            continue
        code = row["市区町村コード"].strip().zfill(5)
        area = row["町丁字コード"].strip()
        if area == "-":
            area = ""
        key = f"{code}_{area}"
        if key not in atomic_keys or row["秘匿処理"].strip() == "秘匿地域":
            continue
        pop_total = _parse_int(row["総数"])
        pop_unk = _parse_int(row["年齢「不詳」"])
        if pop_total is None or pop_unk is None:
            raise ValueError(f"Suppressed value in non-suppressed key: {csv_path} {key}")
        named = {}
        for jp, en in zip(BAND_JP, BAND_EN, strict=True):
            v = _parse_int(row[jp])
            if v is None:
                raise ValueError(f"Suppressed band {jp} in key: {csv_path} {key}")
            named[en] = v
        sums["pop_total"] += pop_total
        sums["pop_age_unknown"] += pop_unk
        for c in AGE_COHORTS:
            sums[c.pop_col] += sum(named[b] for b in c.bands)
        seen += 1
    if seen == 0:
        raise ValueError(f"No atomic rows matched for {csv_path}")
    return sums


def main() -> int:
    ledger = json.loads(Path("manifests/coverage.json").read_text(encoding="utf-8"))
    pins = json.loads(Path("manifests/demo_sources.json").read_text(encoding="utf-8"))
    entries = [r for r in ledger["cities"] if r["status"] == "done"]

    # Cache parsed prefecture CSVs to avoid reparsing 44 prefectures 82 times.
    pref_cache: dict[str, tuple[dict[str, Path], dict[int, tuple[pl.DataFrame, pl.DataFrame]]]] = {}
    identity_mismatches = 0
    conservation_mismatches = 0
    suppressed_null_leaks = 0
    comparison_mismatches = 0
    noncomparable_leaks = 0
    total_rows_2020 = 0
    total_rows_2025 = 0
    cohorts_check_cols = [c.pop_col for c in AGE_COHORTS]

    for entry in entries:
        code = entry["city_code"]
        pref = code[:2]
        mtype = entry.get("municipality_type", "designated")
        if pref not in pref_cache:
            src = pins[pref]
            paths = {k: _cached_path(sid, 1, sha) for k, (sid, sha) in src.items()}
            parsed_by_yr: dict[int, tuple[pl.DataFrame, pl.DataFrame]] = {}
            for yr in (2020, 2025):
                at, ct, _ = parse_age_table(paths[f"age{yr}"], yr)
                parsed_by_yr[yr] = (at, ct)
            pref_cache[pref] = (paths, parsed_by_yr)

        paths, parsed_by_yr = pref_cache[pref]
        name = entry["city_name"]
        ward_codes_by_yr: dict[int, tuple[str, ...]] = {}
        for yr in (2020, 2025):
            at_pref, ct_pref = parsed_by_yr[yr]
            if mtype == "designated":
                ct = ct_pref.filter(
                    pl.col("municipality").str.starts_with(name)
                    & pl.col("municipality").str.ends_with("区")
                )
            else:
                ct = ct_pref.filter(pl.col("city_code") == code)
            codes = tuple(sorted(ct["city_code"].to_list()))
            at = at_pref.filter(pl.col("city_code").is_in(list(codes)))
            ward_codes_by_yr[yr] = codes
            if yr == 2020:
                total_rows_2020 += at.height
            else:
                total_rows_2025 += at.height

            # Check suppressed rows remain NULL for all 6 cohorts.
            supp = at.filter(pl.col("suppression_flag") == "秘匿地域")
            if supp.height:
                leaks = supp.filter(pl.any_horizontal(pl.col(cohorts_check_cols).is_not_null()))
                suppressed_null_leaks += leaks.height

            # Check cohort identities & subset inequalities on every published atomic row & L1.
            check_cols = ["pop_total", "pop_age_unknown", *cohorts_check_cols]
            pub = pl.concat(
                [
                    at.filter(pl.col("suppression_flag") != "秘匿地域").select(check_cols),
                    ct.select(check_cols),
                ]
            )
            bad = pub.filter(
                (
                    (pl.col("pop_0_14") + pl.col("pop_15_64") + pl.col("pop_65_plus"))
                    != (pl.col("pop_total") - pl.col("pop_age_unknown"))
                )
                | (pl.col("pop_0_9") > pl.col("pop_0_14"))
                | (pl.col("pop_75_plus") > pl.col("pop_65_plus"))
                | (pl.col("pop_30_44") > pl.col("pop_15_64"))
            )
            identity_mismatches += bad.height

            # Independent raw CSV re-aggregation vs parsed atomic sums and L1 totals.
            ind_l1 = _independent_city_totals(paths[f"age{yr}"], codes)
            atomic_keys = set(
                at.filter(pl.col("suppression_flag") != "秘匿地域")["raw_key"].to_list()
            )
            ind_sum = _independent_atomic_sums(paths[f"age{yr}"], atomic_keys)
            parsed_sum = (
                at.filter(pl.col("suppression_flag") != "秘匿地域")
                .select(["pop_total", "pop_age_unknown", *cohorts_check_cols])
                .sum()
                .row(0, named=True)
            )
            l1_sum = {
                k: sum(ind_l1[wc][k] for wc in codes)
                for k in ("pop_total", "pop_age_unknown", *cohorts_check_cols)
            }
            for k in ("pop_total", "pop_age_unknown", *cohorts_check_cols):
                if parsed_sum[k] != ind_sum[k] or ind_sum[k] != l1_sum[k]:
                    conservation_mismatches += 1

        # Verify comparison table on comparable wards/city.
        w20 = {
            r["city_code"]: r["municipality"]
            for r in parsed_by_yr[2020][1]
            .filter(pl.col("city_code").is_in(list(ward_codes_by_yr[2020])))
            .iter_rows(named=True)
        }
        w25 = {
            r["city_code"]: r["municipality"]
            for r in parsed_by_yr[2025][1]
            .filter(pl.col("city_code").is_in(list(ward_codes_by_yr[2025])))
            .iter_rows(named=True)
        }
        comp_codes = comparable_wards(w20, w25)
        if not comp_codes:
            continue
        a20 = parsed_by_yr[2020][0].filter(pl.col("city_code").is_in(comp_codes))
        a25 = parsed_by_yr[2025][0].filter(pl.col("city_code").is_in(comp_codes))
        h20, _, _ = parse_housing_table(paths["housing2020"], 2020, city_codes=tuple(comp_codes))
        h25, _, _ = parse_housing_table(paths["housing2025"], 2025, city_codes=tuple(comp_codes))
        prov = ProvenanceBundle(f"verify_{code}", 2020, 2025)
        tbl = build_comparison_table(a20, h20, a25, h25, provenance=prov).table

        for yr, adf in ((2020, a20), (2025, a25)):
            pub_adf = adf.filter(pl.col("suppression_flag") != "秘匿地域")
            for col in ("pop_total", "pop_age_unknown", *cohorts_check_cols):
                expected = int(pub_adf[col].sum())
                actual = int(tbl[f"{col}_{yr}"].sum() or 0)
                if actual != expected:
                    comparison_mismatches += 1

        unusable = tbl.filter(~pl.col("stat_status").is_in(["standalone", "merged"]))
        if unusable.height:
            delta_cols = [c.delta_col for c in AGE_COHORTS]
            verdict_cols = [c.verdict_col for c in AGE_COHORTS]
            leaks = unusable.filter(
                pl.any_horizontal(pl.col(delta_cols).is_not_null())
                | pl.any_horizontal(pl.col(verdict_cols) != "missing")
            )
            noncomparable_leaks += leaks.height

        # Smoke-test robustness/sensitivity/curve on first designated and first core city.
        if code in ("01100", "01202"):
            for c in AGE_COHORTS:
                compute_robustness(tbl, metric=c.delta_col)
                compute_sensitivity(tbl, metric=c.delta_col)
                compute_sensitivity_curve(tbl, metric=c.delta_col)

    # Verify v0.3.0 immutability IN MEMORY (explicit schema_version exception only).
    sid, sha = pins["city"]
    book = openpyxl.load_workbook(_cached_path(sid, 0, sha), read_only=True, data_only=True)
    book.close()
    regen_df, expected = build_release.regenerate(entries)
    v030_df = pl.read_parquet(V030_PARQUET)
    legacy_cols = v030_df.columns
    key_match = regen_df.height == v030_df.height and regen_df.select("city_code", "unit_id").sort(
        "city_code", "unit_id"
    ).equals(v030_df.select("city_code", "unit_id").sort("city_code", "unit_id"))
    prefix_schema_match = list(regen_df.schema.items())[: len(legacy_cols)] == list(
        v030_df.schema.items()
    )
    version_ok = set(v030_df["schema_version"].to_list()) == {"0.1.0"} and set(
        regen_df["schema_version"].to_list()
    ) == {"0.2.0"}
    v030_diff_cols = []
    if key_match and prefix_schema_match:
        r_sorted = regen_df.sort("city_code", "unit_id")
        b_sorted = v030_df.sort("city_code", "unit_id")
        for col in legacy_cols:
            if col == "schema_version":
                continue
            if not (
                r_sorted[col].dtype == b_sorted[col].dtype
                and r_sorted[col].is_null().equals(b_sorted[col].is_null())
                and r_sorted[col].equals(b_sorted[col])
            ):
                v030_diff_cols.append(col)
    v030_match = key_match and prefix_schema_match and version_ok and not v030_diff_cols

    # Verify built dist/release-v0.4.0-dev/ if present.
    v040_ok = True
    v040_msg = "not built"
    if V040_DIR.exists():
        sums_ok = (V040_DIR / "SHA256SUMS.txt").read_text(encoding="utf-8") == build_release.hashes(
            V040_DIR
        )
        pq = pl.read_parquet(V040_DIR / build_release.FILES[0])
        with gzip.open(V040_DIR / build_release.FILES[1], "rb") as f:
            cv = pl.read_csv(f.read(), schema_overrides=build_release.SCHEMA, infer_schema=False)
        build_release.validate(pq, expected)
        build_release.validate(cv, expected)
        v040_ok = sums_ok and pq.equals(cv) and pq.equals(regen_df)
        v040_msg = (
            f"{'PASS' if v040_ok else 'FAIL'} (cols={pq.width}, rows={pq.height}, sha={sums_ok})"
        )

    print(f"Cities: {len(entries)} (2020 rows={total_rows_2020}, 2025 rows={total_rows_2025})")
    print(f"Identity mismatches: {identity_mismatches}")
    print(f"Conservation mismatches: {conservation_mismatches}")
    print(f"Suppressed null leaks: {suppressed_null_leaks}")
    print(f"Comparison mismatches: {comparison_mismatches}")
    print(f"Non-comparable leaks: {noncomparable_leaks}")
    print(
        f"v0.3.0 immutability: {'PASS' if v030_match else 'FAIL'} "
        f"(rows={v030_df.height}, diff_cols={len(v030_diff_cols)}, prefix_ok={prefix_schema_match})"
    )
    print(f"v0.4.0-dev artifact: {v040_msg}")
    ok = (
        identity_mismatches == 0
        and conservation_mismatches == 0
        and suppressed_null_leaks == 0
        and comparison_mismatches == 0
        and noncomparable_leaks == 0
        and v030_match
        and v040_ok
    )
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
