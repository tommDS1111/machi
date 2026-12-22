"""Independent pre-release audit for machi v0.2.0.

Usage:
    python scripts/audit_release.py
    python scripts/audit_release.py --baseline path/to/v0.1.0.parquet

Reads raw e-Stat CSVs directly with stdlib csv.reader (cp932) and Excel tables
with openpyxl without reusing scripts/build_release.py or machi.normalize for
aggregation. Writes:
    data/processed/audit_release.json
    docs/release_audit_v0_2.md
"""

from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
import re
import subprocess
import sys
from datetime import date
from pathlib import Path
from typing import Any

import openpyxl
import polars as pl

VERSION = "0.2.0"
PIPELINE_VERSION = "0.2.0"
RELEASE_VERSION = "0.4.0"
DIST_DIR = Path("dist") / f"release-v{RELEASE_VERSION}"
PARQUET_NAME = f"machi_small_area_v{RELEASE_VERSION}.parquet"
CSV_GZ_NAME = f"machi_small_area_v{RELEASE_VERSION}.csv.gz"
SCHEMA_NAME = "SCHEMA.md"
LICENSE_NAME = "DATA_LICENSE.md"
SUMS_NAME = "SHA256SUMS.txt"
RELEASE_FILES = (PARQUET_NAME, CSV_GZ_NAME, SCHEMA_NAME, LICENSE_NAME)

COVERAGE_PATH = Path("manifests/coverage.json")
SOURCES_PATH = Path("manifests/demo_sources.json")
RAW_DIR = Path("data/raw/demo")
DEMO_DIR = Path("docs/demo/data")
BASELINE_DEFAULT = Path("dist/release-v0.3.0/machi_small_area_v0.3.0.parquet")
CACHE_SHA_PATH = Path("dist/release-v0.3.0/SHA256SUMS.txt")
AUDIT_JSON_PATH = Path("data/processed/audit_release.json")
AUDIT_MD_PATH = Path("docs/release_audit_v0_4.md")


def audit_md_path(release_version: str) -> Path:
    """Derive a version-specific audit report path so prior releases stay intact."""
    m = re.fullmatch(r"(\d+)\.(\d+)\.0", release_version)
    if m:
        return Path(f"docs/release_audit_v{m.group(1)}_{m.group(2)}.md")
    slug = re.sub(r"[^0-9A-Za-z]+", "_", release_version).strip("_")
    return Path(f"docs/release_audit_v{slug}.md")


EXTRA_COHORTS_INDEPENDENT: tuple[tuple[str, str, tuple[int, ...]], ...] = (
    ("pop_0_14", "child014", (0, 1, 2)),
    ("pop_15_64", "working", tuple(range(3, 13))),
    ("pop_30_44", "adult", (6, 7, 8)),
    ("pop_65_plus", "elderly", tuple(range(13, 21))),
    ("pop_75_plus", "elderly75", tuple(range(15, 21))),
)
LEGACY_METRICS = ("pop_total", "pop_age_unknown", "pop_0_9")
METRICS = (*LEGACY_METRICS, *(p for p, _, _ in EXTRA_COHORTS_INDEPENDENT))
COUNT_COLS = [f"{m}_{y}" for y in (2020, 2025) for m in METRICS]
EXTRA_DELTA_COLS = [f"{pfx}_delta" for _, pfx, _ in EXTRA_COHORTS_INDEPENDENT]
EXTRA_TIPPING_COLS = [f"{pfx}_tipping_share" for _, pfx, _ in EXTRA_COHORTS_INDEPENDENT]
ALL_DELTA_COLS = ["raw_delta", *EXTRA_DELTA_COLS]
ALL_TIPPING_COLS = ["tipping_share", *EXTRA_TIPPING_COLS]
LEGACY_19_SCHEMA: dict[str, pl.DataType] = {
    "schema_version": pl.String,
    "city_code": pl.String,
    "city_name": pl.String,
    "ward_code": pl.String,
    "unit_id": pl.String,
    "name": pl.String,
    "status": pl.String,
    "reorganized": pl.Boolean,
    "ward_excluded": pl.Boolean,
    "exception_note": pl.String,
    "pop_total_2020": pl.Int64,
    "pop_age_unknown_2020": pl.Int64,
    "pop_0_9_2020": pl.Int64,
    "pop_total_2025": pl.Int64,
    "pop_age_unknown_2025": pl.Int64,
    "pop_0_9_2025": pl.Int64,
    "raw_delta": pl.Int64,
    "tipping_share": pl.Float64,
    "states": pl.String,
}
ADDED_20_SCHEMA: dict[str, pl.DataType] = {}
for _pop_col, _pfx, _ in EXTRA_COHORTS_INDEPENDENT:
    ADDED_20_SCHEMA[f"{_pop_col}_2020"] = pl.Int64
    ADDED_20_SCHEMA[f"{_pop_col}_2025"] = pl.Int64
    ADDED_20_SCHEMA[f"{_pfx}_delta"] = pl.Int64
    ADDED_20_SCHEMA[f"{_pfx}_tipping_share"] = pl.Float64
EXPECTED_SCHEMA: dict[str, pl.DataType] = {**LEGACY_19_SCHEMA, **ADDED_20_SCHEMA}

AGE_BAND_HEADERS = (
    "0～4歳",
    "5～9歳",
    "10～14歳",
    "15～19歳",
    "20～24歳",
    "25～29歳",
    "30～34歳",
    "35～39歳",
    "40～44歳",
    "45～49歳",
    "50～54歳",
    "55～59歳",
    "60～64歳",
    "65～69歳",
    "70～74歳",
    "75～79歳",
    "80～84歳",
    "85～89歳",
    "90～94歳",
    "95～99歳",
    "100歳以上",
)

INITIAL_10_COMMIT = "929c292"


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _clean_text(value: str, *, dash_is_empty: bool = True) -> str:
    s = value.strip()
    if dash_is_empty and s == "-":
        return ""
    return s


def _parse_int(value: str) -> int | None:
    s = value.strip()
    if s in ("", "X", "x", "…", "..."):
        return None
    if s == "-":
        return 0
    return int(s)


def _load_raw_age_csv_independent(path: Path) -> dict[str, Any]:
    """Parse an e-Stat Table 3 CSV (2020/2025 raw or 2025 official) independently."""
    with path.open(encoding="cp932", newline="") as f:
        reader = csv.reader(f)
        header: list[str] | None = None
        rows: list[list[str]] = []
        for row in reader:
            if header is None:
                if "市区町村コード" in row and "男女" in row and "年齢「不詳」" in row:
                    header = [col.strip() for col in row]
                continue
            if len(row) < len(header):
                row = row + [""] * (len(header) - len(row))
            if row[header.index("男女")].strip() == "総数":
                rows.append(row)

    if header is None:
        raise ValueError(f"{path.name}: header not found")

    idx = {name: i for i, name in enumerate(header)}
    for band in AGE_BAND_HEADERS:
        if band not in idx:
            raise ValueError(f"{path.name}: missing age band {band}")

    col_city = idx["市区町村コード"]
    col_area = idx["町丁字コード"]
    col_lvl = idx["地域階層レベル"]
    col_supp = idx["秘匿処理"]
    col_dst = idx["秘匿先情報"]
    col_merged = idx["合算地域"]
    col_muni = idx["市区町村名"]
    col_tot = idx["総数"]
    col_unk = idx["年齢「不詳」"]
    band_indices = [idx[b] for b in AGE_BAND_HEADERS]

    parsed: list[dict[str, Any]] = []
    l4_parents: set[tuple[str, str]] = set()
    l3_agg: set[tuple[str, str]] = set()
    for row in rows:
        city_code = _clean_text(row[col_city], dash_is_empty=False).zfill(5)
        area_code = _clean_text(row[col_area])
        lvl = int(_clean_text(row[col_lvl]))
        supp = _clean_text(row[col_supp])
        dst = _clean_text(row[col_dst])
        merged = _clean_text(row[col_merged])
        muni = _clean_text(row[col_muni], dash_is_empty=False)
        pop_total = _parse_int(row[col_tot])
        pop_unk = _parse_int(row[col_unk])
        bands = [_parse_int(row[bi]) for bi in band_indices]
        pop_0_9 = None if bands[0] is None or bands[1] is None else bands[0] + bands[1]
        extra_pops = {
            pop_col: None
            if any(bands[i] is None for i in idxs)
            else sum(bands[i] for i in idxs if bands[i] is not None)
            for pop_col, _, idxs in EXTRA_COHORTS_INDEPENDENT
        }
        band_sum = None if any(b is None for b in bands) else sum(b for b in bands if b is not None)
        pop_known = None if pop_total is None or pop_unk is None else pop_total - pop_unk
        raw_key = f"{city_code}_{area_code}" if lvl != 1 else f"{city_code}_-"
        rec = {
            "city_code": city_code,
            "area_code": area_code,
            "raw_key": raw_key,
            "hierarchy_level": lvl,
            "suppression_flag": supp,
            "suppressed_to": dst,
            "merged_from": merged,
            "municipality": muni,
            "pop_total": pop_total,
            "pop_age_unknown": pop_unk,
            "pop_0_9": pop_0_9,
            **extra_pops,
            "pop_known_age": pop_known,
            "band_sum": band_sum,
            "has_negative_band": any(b is not None and b < 0 for b in bands),
        }
        parsed.append(rec)
        if lvl == 4 and len(area_code) >= 4:
            l4_parents.add((city_code, area_code[:4]))
        if lvl == 3 and supp == "合算地域あり":
            l3_agg.add((city_code, area_code))

    wards: dict[str, dict[str, Any]] = {}
    atomic: dict[str, list[dict[str, Any]]] = {}
    all_keys: dict[str, set[str]] = {}
    for rec in parsed:
        cc = rec["city_code"]
        lvl = rec["hierarchy_level"]
        if lvl == 1:
            wards[cc] = rec
            continue
        all_keys.setdefault(cc, set()).add(rec["raw_key"])
        is_atomic = False
        if lvl == 2:
            is_atomic = True
        elif lvl == 3:
            is_atomic = (cc, rec["area_code"]) not in l4_parents or (
                cc,
                rec["area_code"],
            ) in l3_agg
        elif lvl == 4:
            is_atomic = (cc, rec["area_code"][:4]) not in l3_agg
        if is_atomic:
            atomic.setdefault(cc, []).append(rec)

    return {"wards": wards, "atomic": atomic, "all_keys": all_keys}


def _load_table_1_1() -> dict[str, tuple[int, int]]:
    book = openpyxl.load_workbook(RAW_DIR / "000040506423.xlsx", read_only=True, data_only=True)
    try:
        return {
            str(r[5]): (int(r[10]), int(r[7]))
            for r in book["b01_01"].values
            if r[0] in ("0", "1", "2") and r[5] is not None
        }
    finally:
        book.close()


def _load_table_2_3() -> dict[str, tuple[int, int]]:
    book = openpyxl.load_workbook(RAW_DIR / "000040506427.xlsx", read_only=True, data_only=True)
    try:
        out: dict[str, tuple[int, int]] = {}
        for row in book["b02_03"].values:
            if row[:3] == ("0_国籍総数", "0_総数", "1"):
                code, _ = str(row[3]).split("_", 1)
                if code != "13100":
                    out[code] = (int(row[4]), int(row[28]))
        return out
    finally:
        book.close()


def _city_wards(parsed: dict[str, Any], city_name: str) -> dict[str, dict[str, Any]]:
    return {
        code: rec
        for code, rec in sorted(parsed["wards"].items())
        if rec["municipality"].startswith(city_name) and rec["municipality"].endswith("区")
    }


def _sum_atomic_ns(rows: list[dict[str, Any]]) -> tuple[int, ...]:
    totals = [0] * len(METRICS)
    for r in rows:
        if r["suppression_flag"] == "秘匿地域":
            continue
        for i, m in enumerate(METRICS):
            totals[i] += r[m] or 0
    return tuple(totals)


def _check_residual_unknown_city(
    raw_wards: dict[str, dict[str, Any]],
    raw_atomic_by_ward: dict[str, list[dict[str, Any]]],
    off_wards: dict[str, dict[str, Any]],
    off_atomic_by_ward: dict[str, list[dict[str, Any]]],
    *,
    raw_all_keys_by_ward: dict[str, set[str]] | None = None,
    off_all_keys_by_ward: dict[str, set[str]] | None = None,
) -> dict[str, Any]:
    """Independently check official residual unknowns and 5% exceedance metrics."""
    errors: list[str] = []
    if set(raw_wards) != set(off_wards):
        errors.append("ward code set mismatch between raw and official")

    raw_unk_total = 0
    res_unk_total = 0
    res_area_count = 0
    leaf_granularity_diffs = 0
    exc_denom = 0
    exc_num = 0
    res_in_denom = 0
    res_in_num = 0

    for wc in sorted(raw_wards):
        rw = raw_wards[wc]
        ow = off_wards.get(wc)
        if ow is None:
            continue
        raw_unk_total += rw["pop_age_unknown"] or 0
        res_unk_total += ow["pop_age_unknown"] or 0
        if ow["pop_total"] != rw["pop_total"]:
            errors.append(f"ward {wc}: official total != raw total")
        if (
            ow["pop_total"] is None
            or ow["pop_age_unknown"] is None
            or ow["pop_known_age"] is None
            or ow["band_sum"] is None
            or ow["has_negative_band"]
            or ow["pop_age_unknown"] < 0
            or ow["pop_age_unknown"] > (rw["pop_age_unknown"] or 0)
            or ow["band_sum"] + ow["pop_age_unknown"] != ow["pop_total"]
        ):
            errors.append(f"ward {wc}: official total/band/unknown invariant failed")

        raw_rows = raw_atomic_by_ward.get(wc, [])
        off_rows = off_atomic_by_ward.get(wc, [])
        raw_leaf_keys = {r["raw_key"] for r in raw_rows}
        off_leaf_keys = {r["raw_key"] for r in off_rows}
        if raw_all_keys_by_ward is not None and off_all_keys_by_ward is not None:
            if raw_all_keys_by_ward.get(wc, set()) != off_all_keys_by_ward.get(wc, set()):
                errors.append(f"ward {wc}: all-row raw_key set mismatch between raw and official")
            if raw_leaf_keys != off_leaf_keys:
                leaf_granularity_diffs += len(raw_leaf_keys ^ off_leaf_keys)
        elif raw_leaf_keys != off_leaf_keys:
            errors.append(f"ward {wc}: raw_key set mismatch between raw and official")

        off_ns = [r for r in off_rows if r["suppression_flag"] != "秘匿地域"]
        off_sum = _sum_atomic_ns(off_rows)
        if off_sum[:3] != (ow["pop_total"], ow["pop_age_unknown"], ow["pop_0_9"]):
            errors.append(f"ward {wc}: official atomic sum != ward total")

        for r in off_ns:
            if (
                r["pop_total"] is None
                or r["pop_age_unknown"] is None
                or r["band_sum"] is None
                or r["has_negative_band"]
                or r["pop_age_unknown"] < 0
                or r["band_sum"] + r["pop_age_unknown"] != r["pop_total"]
            ):
                errors.append(f"ward {wc} {r['raw_key']}: official row invariant failed")
            elif r["pop_age_unknown"] > 0:
                res_area_count += 1

        def scope_key(rec: dict[str, Any]) -> tuple[Any, ...]:
            return (
                rec["raw_key"],
                rec["hierarchy_level"],
                rec["suppression_flag"],
                rec["suppressed_to"],
                rec["merged_from"],
                rec["pop_total"],
            )

        raw_by_scope = {scope_key(r): r for r in raw_rows if r["suppression_flag"] != "秘匿地域"}
        off_by_scope = {scope_key(r): r for r in off_ns}
        for sk in set(raw_by_scope) & set(off_by_scope):
            rr = raw_by_scope[sk]
            oo = off_by_scope[sk]
            ru = rr["pop_age_unknown"] or 0
            ou = oo["pop_age_unknown"] or 0
            rc = rr["pop_0_9"] or 0
            oc = oo["pop_0_9"] or 0
            if ou > ru or oc < rc or oc > rc + (ru - ou):
                errors.append(f"ward {wc} {rr['raw_key']}: official bound invariant failed")
            if ru > 0 and (rr["pop_known_age"] or 0) > 0:
                exc_denom += 1
                is_above = (oc - rc) * 20 > ru
                if is_above:
                    exc_num += 1
                if ou > 0:
                    res_in_denom += 1
                    if is_above:
                        res_in_num += 1

    pct = round(100 * exc_num / exc_denom, 2) if exc_denom else None
    return {
        "raw_unknown": raw_unk_total,
        "residual_unknown": res_unk_total,
        "residual_areas": res_area_count,
        "exc_5pct_num": exc_num,
        "exc_5pct_denom": exc_denom,
        "exc_5pct_pct": pct,
        "residual_in_5pct_denom": res_in_denom,
        "residual_in_5pct_num": res_in_num,
        "leaf_granularity_diffs": leaf_granularity_diffs,
        "errors": errors,
    }


def _check_population_conservation(
    df: pl.DataFrame,
    expected_by_city: dict[str, tuple[int, ...]],
) -> dict[str, Any]:
    """Compare Parquet sums against independent expected totals with 0-person tolerance."""
    mismatches: list[dict[str, Any]] = []
    if df.unique(["city_code", "unit_id"]).height != df.height:
        mismatches.append({"scope": "global", "issue": "duplicate (city_code, unit_id)"})

    actual_by_city = {
        k: tuple(int(v or 0) for v in vals)
        for k, *vals in df.group_by("city_code").agg(pl.col(COUNT_COLS).sum()).iter_rows()
    }
    if set(actual_by_city) != set(expected_by_city):
        mismatches.append(
            {
                "scope": "global",
                "issue": "city_code set mismatch",
                "missing": sorted(set(expected_by_city) - set(actual_by_city)),
                "extra": sorted(set(actual_by_city) - set(expected_by_city)),
            }
        )
    for code, exp in sorted(expected_by_city.items()):
        act = actual_by_city.get(code)
        if act != exp:
            diffs = (
                {c: act[i] - exp[i] for i, c in enumerate(COUNT_COLS) if act[i] != exp[i]}
                if act is not None
                else {"all": None}
            )
            mismatches.append({"scope": code, "issue": "sum mismatch", "diffs": diffs})

    # Check negative values, single-year null exclusivity, and cohort identities/inclusions
    for year, other in ((2020, 2025), (2025, 2020)):
        cols = [f"{m}_{year}" for m in METRICS]
        has_any = pl.any_horizontal(pl.col(cols).is_not_null())
        has_all = pl.all_horizontal(pl.col(cols).is_not_null())
        bad_neg = df.filter(pl.any_horizontal(pl.col(cols) < 0)).height
        if bad_neg:
            mismatches.append(
                {"scope": "global", "issue": f"negative {year} values", "count": bad_neg}
            )
        bad_only_other = df.filter((pl.col("status") == f"only_{other}") & has_any).height
        bad_only_year = df.filter((pl.col("status") == f"only_{year}") & ~has_all).height
        bad_partial = df.filter(has_any & ~has_all).height
        if bad_only_other or bad_only_year or bad_partial:
            mismatches.append(
                {
                    "scope": "global",
                    "issue": f"only_{year}/{other} null exclusivity failure",
                    "bad_only_other": bad_only_other,
                    "bad_only_year": bad_only_year,
                    "bad_partial": bad_partial,
                }
            )
        bad_id = df.filter(
            has_all
            & (
                (
                    pl.col(f"pop_0_14_{year}")
                    + pl.col(f"pop_15_64_{year}")
                    + pl.col(f"pop_65_plus_{year}")
                    != pl.col(f"pop_total_{year}") - pl.col(f"pop_age_unknown_{year}")
                )
                | (pl.col(f"pop_0_9_{year}") > pl.col(f"pop_0_14_{year}"))
                | (pl.col(f"pop_30_44_{year}") > pl.col(f"pop_15_64_{year}"))
                | (pl.col(f"pop_75_plus_{year}") > pl.col(f"pop_65_plus_{year}"))
            )
        ).height
        if bad_id:
            mismatches.append(
                {"scope": "global", "issue": f"{year} cohort identity/inclusion", "count": bad_id}
            )

    missing_year_df = df.filter(pl.col("status") == "missing_year")
    if missing_year_df.height:
        has_2020 = pl.any_horizontal(pl.col([f"{m}_2020" for m in METRICS]).is_not_null())
        has_2025 = pl.any_horizontal(pl.col([f"{m}_2025" for m in METRICS]).is_not_null())
        bad_my = missing_year_df.filter(has_2020 & has_2025).height
        if bad_my:
            mismatches.append(
                {"scope": "global", "issue": "missing_year has both years", "count": bad_my}
            )

    # Check delta & tipping_share consistency for all 6 cohorts on usable rows
    usable = pl.col("status").is_in(["standalone", "merged"])
    u20 = pl.col("pop_age_unknown_2020")
    u25 = pl.col("pop_age_unknown_2025")
    for pop_col, delta_col, tip_col in zip(
        ["pop_0_9", *(p for p, _, _ in EXTRA_COHORTS_INDEPENDENT)],
        ALL_DELTA_COLS,
        ALL_TIPPING_COLS,
        strict=True,
    ):
        bad_delta = df.filter(
            usable
            & (
                pl.col(delta_col).is_null()
                | (pl.col(delta_col) != pl.col(f"{pop_col}_2025") - pl.col(f"{pop_col}_2020"))
            )
        ).height
        if bad_delta:
            mismatches.append(
                {"scope": "global", "issue": f"{delta_col} mismatch", "count": bad_delta}
            )
        d = pl.col(delta_col)
        exp_tip = (
            pl.when((d > 0) & (u20 > 0))
            .then(d.cast(pl.Float64) / u20.cast(pl.Float64))
            .when((d < 0) & (u25 > 0))
            .then((-d).cast(pl.Float64) / u25.cast(pl.Float64))
            .otherwise(pl.lit(None, dtype=pl.Float64))
        )
        t = pl.col(tip_col)
        bad_tip = df.filter(
            usable
            & (
                (t.is_not_null() & (t.is_nan() | t.is_infinite()))
                | (t.is_null() != exp_tip.is_null())
                | (t.is_not_null() & (t != exp_tip))
            )
        ).height
        if bad_tip:
            mismatches.append({"scope": "global", "issue": f"{tip_col} mismatch", "count": bad_tip})

    return {
        "status": "PASS" if not mismatches else "FAIL",
        "mismatch_count": len(mismatches),
        "mismatches": mismatches,
        "actual_by_city": actual_by_city,
    }


def _audit_initial_10_immutability(
    current_df: pl.DataFrame,
    initial_codes: set[str],
    baseline_path: Path | None,
) -> dict[str, Any]:
    """Compare the initial 10 cities against an immutable v0.1.0 baseline artifact."""
    chosen: Path | None = None
    if baseline_path is not None and baseline_path.exists():
        chosen = baseline_path
    elif BASELINE_DEFAULT.exists():
        chosen = BASELINE_DEFAULT

    if chosen is None:
        # Supplementary check against committed v0.1.0 demo JSON (not a full Parquet baseline).
        supp_diffs = 0
        supp_checked = 0
        try:
            idx_raw = subprocess.check_output(
                ["git", "show", f"{INITIAL_10_COMMIT}:docs/demo/data/index.json"],
                stderr=subprocess.DEVNULL,
            )
            idx = json.loads(idx_raw.decode("utf-8"))
            for city in idx["cities"]:
                code = city["code"]
                detail_raw = subprocess.check_output(
                    ["git", "show", f"{INITIAL_10_COMMIT}:docs/demo/data/{code}.json"],
                    stderr=subprocess.DEVNULL,
                )
                detail = json.loads(detail_raw.decode("utf-8"))
                sub = current_df.filter(
                    (pl.col("city_code") == code) & pl.col("status").is_in(["standalone", "merged"])
                )
                by_id = {r["unit_id"]: r for r in sub.iter_rows(named=True)}
                for area in detail["areas"]:
                    supp_checked += 1
                    row = by_id.get(area["id"])
                    if row is None or (
                        row["raw_delta"],
                        row["pop_age_unknown_2020"],
                        row["pop_age_unknown_2025"],
                        row["states"],
                    ) != (
                        area["raw_delta"],
                        area["unknown_2020"],
                        area["unknown_2025"],
                        area["states"],
                    ):
                        supp_diffs += 1
        except Exception:
            supp_checked = 0
            supp_diffs = -1
        return {
            "status": "UNVERIFIED",
            "reason": "no local v0.1.0 baseline Parquet/CSV.gz snapshot present",
            "baseline_used": None,
            "mismatch_count": 0,
            "unverified_count": 1,
            "supplementary_git_demo_checked": supp_checked,
            "supplementary_git_demo_diffs": supp_diffs,
        }

    sha = _sha256_file(chosen)
    expected_sha: str | None = None
    sha_file = chosen.parent / SUMS_NAME
    if not sha_file.exists():
        sha_file = CACHE_SHA_PATH
    if sha_file.exists():
        for line in sha_file.read_text(encoding="utf-8").splitlines():
            parts = line.split()
            if len(parts) == 2 and parts[1] == chosen.name:
                expected_sha = parts[0]
                break

    if chosen.suffix == ".gz":
        with gzip.open(chosen, "rb") as f:
            raw_csv = f.read()
        first_line = raw_csv.split(b"\n", 1)[0].decode("utf-8")
        csv_cols = [c.strip() for c in next(csv.reader([first_line]))]
        csv_schema = LEGACY_19_SCHEMA if csv_cols == list(LEGACY_19_SCHEMA) else EXPECTED_SCHEMA
        base_df = pl.read_csv(raw_csv, schema_overrides=csv_schema, infer_schema=False)
    else:
        base_df = pl.read_parquet(chosen)

    base_sub = base_df.filter(pl.col("city_code").is_in(sorted(initial_codes))).sort(
        "city_code", "unit_id"
    )
    curr_sub = current_df.filter(pl.col("city_code").is_in(sorted(initial_codes))).sort(
        "city_code", "unit_id"
    )
    errors: list[str] = []
    existing_col_mismatches = 0
    schema_transition: str | None = None
    if expected_sha and sha != expected_sha:
        errors.append(f"baseline sha256 mismatch ({sha[:12]} != {expected_sha[:12]})")

    base_schema = list(base_sub.schema.items())
    curr_schema = list(curr_sub.schema.items())
    same_schema = base_schema == curr_schema
    is_v010_to_v020 = base_schema == list(LEGACY_19_SCHEMA.items()) and curr_schema == list(
        EXPECTED_SCHEMA.items()
    )
    if not same_schema and not is_v010_to_v020:
        errors.append("schema mismatch against baseline")
    elif base_sub.height != curr_sub.height:
        errors.append(f"row count mismatch ({curr_sub.height} != {base_sub.height})")
    elif not base_sub.select("city_code", "unit_id").equals(
        curr_sub.select("city_code", "unit_id")
    ):
        errors.append("key set mismatch against baseline")
    else:
        base_vers = sorted(set(base_sub["schema_version"].to_list()))
        curr_vers = sorted(set(curr_sub["schema_version"].to_list()))
        if is_v010_to_v020:
            schema_transition = f"{','.join(base_vers)} -> {','.join(curr_vers)}"
            if base_vers != ["0.1.0"] or curr_vers != [VERSION]:
                errors.append(f"unexpected schema_version transition: {schema_transition}")
        elif base_vers != curr_vers:
            errors.append(f"column mismatch: schema_version ({base_vers} != {curr_vers})")

        for col in base_sub.columns:
            if is_v010_to_v020 and col == "schema_version":
                continue
            if not (
                base_sub[col].dtype == curr_sub[col].dtype
                and base_sub[col].is_null().equals(curr_sub[col].is_null())
                and base_sub[col].equals(curr_sub[col])
            ):
                existing_col_mismatches += 1
                errors.append(f"column mismatch: {col}")
    return {
        "status": "PASS" if not errors else "FAIL",
        "baseline_used": chosen.name,
        "baseline_sha256": sha,
        "baseline_sha_verified": expected_sha == sha if expected_sha else None,
        "baseline_columns": base_sub.width,
        "current_columns": curr_sub.width,
        "schema_version_transition": schema_transition,
        "existing_col_mismatches": existing_col_mismatches,
        "compared_rows": base_sub.height,
        "mismatch_count": len(errors),
        "unverified_count": 0,
        "errors": errors,
    }


def _audit_artifacts_and_provenance(
    df: pl.DataFrame,
    coverage: dict[str, Any],
    sources: dict[str, Any],
    demo_index: dict[str, Any],
) -> dict[str, Any]:
    errors: list[str] = []
    # 1. Schema, version, key uniqueness
    if list(df.schema.items()) != list(EXPECTED_SCHEMA.items()):
        errors.append("Parquet column order or dtype mismatch")
    if set(df["schema_version"].to_list()) != {VERSION}:
        errors.append("Unexpected schema_version values")
    if coverage.get("schema_version") != VERSION:
        errors.append("coverage schema_version mismatch")
    if coverage.get("pipeline_version") != PIPELINE_VERSION:
        errors.append("coverage pipeline_version mismatch")
    if df.unique(["city_code", "unit_id"]).height != df.height:
        errors.append("Duplicate (city_code, unit_id) keys")
    schema_text = (DIST_DIR / SCHEMA_NAME).read_text(encoding="utf-8")
    for expected_line in (
        f"release_version = {RELEASE_VERSION}",
        f"schema_version = {VERSION}",
        f"pipeline_version = {PIPELINE_VERSION}",
    ):
        if expected_line not in schema_text:
            errors.append(f"SCHEMA.md missing {expected_line}")
    for col in EXPECTED_SCHEMA:
        if f"|{col}|" not in schema_text:
            errors.append(f"SCHEMA.md missing column {col}")

    # 2. Parquet vs CSV.gz full row/column equality
    csv_gz_path = DIST_DIR / CSV_GZ_NAME
    with gzip.open(csv_gz_path, "rb") as f:
        csv_df = pl.read_csv(f.read(), schema_overrides=EXPECTED_SCHEMA, infer_schema=False)
    if not df.equals(csv_df):
        errors.append("Parquet vs CSV.gz full equality mismatch")

    # 3. SHA256SUMS.txt
    sums_lines = (DIST_DIR / SUMS_NAME).read_text(encoding="utf-8").splitlines()
    parsed_sums = {}
    for line in sums_lines:
        if line.strip():
            digest, name = line.split()
            parsed_sums[name] = digest
    if set(parsed_sums) != set(RELEASE_FILES):
        errors.append("SHA256SUMS.txt file list mismatch")
    for name in RELEASE_FILES:
        actual = _sha256_file(DIST_DIR / name)
        if parsed_sums.get(name) != actual:
            errors.append(f"SHA256SUMS mismatch for {name}")

    # 4. coverage.json vs Parquet cities (dynamic counts)
    done_entries = [c for c in coverage["cities"] if c["status"] == "done"]
    parquet_cities = set(df["city_code"].unique().to_list())
    if not done_entries:
        errors.append("coverage has no done municipalities")
    if {c["city_code"] for c in done_entries} != parquet_cities:
        errors.append("coverage done city set != Parquet city set")

    # 5. All source IDs, files, SHA-256, retrieved_at, DATA_LICENSE.md
    license_text = (DIST_DIR / LICENSE_NAME).read_text(encoding="utf-8")
    verified_files: set[str] = set()
    for c in done_entries:
        pref = c["city_code"][:2]
        src_map = sources.get(pref)
        if not src_map:
            errors.append(f"missing pref {pref} in demo_sources.json")
            continue
        for key, (sid, expected_sha) in src_map.items():
            if c["source_ids"].get(key) != sid:
                errors.append(f"{c['city_code']} source_id mismatch for {key}")
            if sid not in license_text:
                errors.append(f"DATA_LICENSE.md missing {sid}")
            if sid not in verified_files:
                raw_path = RAW_DIR / f"{sid}.csv"
                if not raw_path.exists():
                    errors.append(f"missing local raw file {sid}.csv")
                elif _sha256_file(raw_path) != expected_sha:
                    errors.append(f"sha256 mismatch for {sid}.csv")
                day = sources.get("retrieved_at", {}).get(sid)
                if not day:
                    errors.append(f"missing retrieved_at for {sid}")
                else:
                    date.fromisoformat(day)
                verified_files.add(sid)
    sid, expected_sha = sources["city"]
    raw_path = RAW_DIR / f"{sid}.xlsx"
    if not raw_path.exists() or _sha256_file(raw_path) != expected_sha:
        errors.append(f"city table {sid} missing or sha256 mismatch")
    if sid not in license_text:
        errors.append(f"DATA_LICENSE.md missing {sid}")
    date.fromisoformat(sources["retrieved_at"][sid])

    # Selection table check
    sel_manifest = json.loads((DEMO_DIR / "selection_manifest.json").read_text(encoding="utf-8"))
    sel_sid = sel_manifest["statInfId"]
    sel_sha = sel_manifest["sha256"]
    sel_path = RAW_DIR / f"{sel_sid}.xlsx"
    if not sel_path.exists() or _sha256_file(sel_path) != sel_sha:
        errors.append(f"selection table {sel_sid} missing or sha256 mismatch")
    if sel_sid not in license_text:
        errors.append(f"DATA_LICENSE.md missing {sel_sid}")

    # 6. Fixed 10 demo cities match current Parquet
    demo_codes = {c["code"] for c in demo_index["cities"]}
    selected_codes = {c["code"] for c in sel_manifest["cities"] if c["selected"]}
    if len(demo_codes) != 10 or demo_codes != selected_codes:
        errors.append("demo index city set != fixed 10 selected cities")
    for city in demo_index["cities"]:
        code = city["code"]
        detail = json.loads((DEMO_DIR / f"{code}.json").read_text(encoding="utf-8"))
        sub = df.filter(
            (pl.col("city_code") == code) & pl.col("status").is_in(["standalone", "merged"])
        )
        by_id = {r["unit_id"]: r for r in sub.iter_rows(named=True)}
        if len(by_id) != len(detail["areas"]):
            errors.append(f"demo {code}: comparable row count mismatch")
        for area in detail["areas"]:
            row = by_id.get(area["id"])
            if row is None or (
                row["raw_delta"],
                row["pop_age_unknown_2020"],
                row["pop_age_unknown_2025"],
                row["states"],
            ) != (
                area["raw_delta"],
                area["unknown_2020"],
                area["unknown_2025"],
                area["states"],
            ):
                errors.append(f"demo {code}: area mismatch {area['id']}")
                break

    return {
        "status": "PASS" if not errors else "FAIL",
        "parquet_csv_equal": df.equals(csv_df),
        "verified_raw_csv_count": len(verified_files),
        "demo_city_count": len(demo_codes),
        "mismatch_count": len(errors),
        "errors": errors,
    }


def _audit_quality_and_hygiene() -> dict[str, Any]:
    errors: list[str] = []

    # Run pytest, ruff check, ruff format --check
    def run_cmd(args: list[str]) -> tuple[int, str]:
        proc = subprocess.run(args, capture_output=True, text=True, check=False)
        lines = [ln.strip() for ln in (proc.stdout + "\n" + proc.stderr).splitlines() if ln.strip()]
        summary = lines[-1] if lines else ""
        return proc.returncode, summary

    pytest_rc, pytest_sum = run_cmd([sys.executable, "-m", "pytest", "-q"])
    ruff_rc, ruff_sum = run_cmd(["ruff", "check", "src", "scripts", "tests"])
    fmt_rc, fmt_sum = run_cmd(["ruff", "format", "--check", "src", "scripts", "tests"])
    if pytest_rc != 0:
        errors.append(f"pytest failed: {pytest_sum}")
    if ruff_rc != 0:
        errors.append(f"ruff check failed: {ruff_sum}")
    if fmt_rc != 0:
        errors.append(f"ruff format failed: {fmt_sum}")

    # Git hygiene check
    tracked = subprocess.check_output(["git", "ls-files"], text=True).splitlines()
    bad_tracked = [
        p
        for p in tracked
        if p.startswith(("data/", "dist/", ".venv/", "legacy_demo/"))
        or p.endswith((".csv", ".xlsx", ".parquet", ".gz", ".arrow", ".log"))
    ]
    if bad_tracked:
        errors.append(f"forbidden tracked files: {bad_tracked[:5]}")

    # Dynamic pattern avoids triggering self-detection on source code.
    home_pat = re.compile(
        "(?:" + "/Us" + "ers/" + "|" + "/ho" + "me/[A-Za-z0-9_-]+/" + "|" + "C:\\\\" + "Users\\\\)"
    )
    email_pat = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
    abs_hits: list[str] = []
    email_hits: list[str] = []
    for rel in tracked:
        fp = Path(rel)
        if not fp.is_file() or rel.endswith((".png", ".jpg", ".pdf", ".ipynb")):
            continue
        txt = fp.read_text(encoding="utf-8", errors="ignore")
        if home_pat.search(txt):
            abs_hits.append(rel)
        for m in email_pat.findall(txt):
            if "users.noreply.github.com" not in m and "example." not in m:
                email_hits.append(f"{rel}:email")
                break
    if abs_hits:
        errors.append(f"local path leaks in tracked files: {abs_hits[:5]}")
    if email_hits:
        errors.append(f"personal email leaks in tracked files: {email_hits[:5]}")

    return {
        "status": "PASS" if not errors else "FAIL",
        "pytest": pytest_sum,
        "ruff_check": ruff_sum,
        "ruff_format": fmt_sum,
        "tracked_file_count": len(tracked),
        "bad_tracked": bad_tracked,
        "local_path_hits": abs_hits,
        "email_hits": email_hits,
        "mismatch_count": len(errors),
        "errors": errors,
    }


def _render_markdown(result: dict[str, Any]) -> str:
    sections = result["sections"]
    sec_d = sections["D"]
    d_note = sec_d.get("reason") or (
        f"{sec_d.get('baseline_columns', '')}→{sec_d.get('current_columns', '')}列・"
        f"{sec_d.get('schema_version_transition') or '同一版'}・"
        f"既存列不一致{sec_d.get('existing_col_mismatches', 0)}件"
    )
    lines = [
        f"# machi v{RELEASE_VERSION} 公開前独立監査レポート",
        "",
        f"- 判定: **{result['decision']}**",
        f"- 収録市数: {result['city_count']}市 / 総行数: {result['total_rows']:,}行",
        f"- 基準配布物: `dist/release-v{RELEASE_VERSION}/`（release_version `{RELEASE_VERSION}` / schema_version `{VERSION}`）",
        "- 既知の制約: 2025年実境界は未取得。市計・区計の一致は地理的同一性を証明しない。公式補完値は検証用。",
        "",
        "## 監査項目サマリー",
        "",
        "|項目|内容|判定|不一致・未検証|備考|",
        "|---|---|---|---|---|",
        f"|A|人口保存則（収録{result['city_count']}市・両年・6階級・許容誤差0人）|{sections['A']['status']}|{sections['A']['mismatch_count']}|原表独立集計と全{len(COUNT_COLS)}指標一致・追加階級不一致{sections['A'].get('added_cohort_mismatches', 0)}件|",
        f"|B|残存年齢不詳・5%超過率独立再計算|{sections['B']['status']}|{sections['B']['mismatch_count']}|残存計{sections['B']['total_residual_unknown']}人（{sections['B']['total_residual_areas']}地域）|",
        f"|C|行政区再編・組替人口差・注記整合|{sections['C']['status']}|{sections['C']['mismatch_count']}|例外{sections['C']['exception_city_count']}市|",
        f"|D|既存収録市の不変性（基準スナップショット比較）|{sec_d['status']}|{sec_d['mismatch_count']} / 未検証{sec_d['unverified_count']}|{d_note}|",
        f"|E|配布物・SHA256・出典・固定デモ10市|{sections['E']['status']}|{sections['E']['mismatch_count']}|Parquet/CSV.gz完全一致・原表{sections['E']['verified_raw_csv_count']}件検証|",
        f"|F|pytest・Ruff・Git衛生チェック|{sections['F']['status']}|{sections['F']['mismatch_count']}|{sections['F']['pytest']} / {sections['F']['ruff_check']}|",
        "",
        "## 公開を妨げる事項",
        "",
    ]
    blockers = result["blockers"]
    if blockers:
        lines.extend(f"- {b}" for b in blockers)
    else:
        lines.append("- なし")

    lines.extend(
        [
            "",
            f"## 収録自治体 監査結果一覧（全{result['city_count']}市）",
            "",
            "|市コード|市名|行数|2020総数|2025総数|2025不詳|残存不詳(地域)|5%超過(分母)|再編|除外区|人口保存|",
            "|---|---|---:|---:|---:|---:|---:|---:|---|---|---|",
        ]
    )
    for row in result["cities"]:
        reorg = "有" if row["reorganized"] else "無"
        excl = "・".join(row["excluded_wards"]) if row["excluded_wards"] else "なし"
        pct = f"{row['exc_5pct_pct']:.2f}%" if row["exc_5pct_pct"] is not None else "—"
        lines.append(
            f"|{row['city_code']}|{row['city_name']}|{row['rows']:,}|"
            f"{row['pop_total_2020']:,}|{row['pop_total_2025']:,}|{row['pop_age_unknown_2025']:,}|"
            f"{row['residual_unknown']} ({row['residual_areas']})|"
            f"{row['exc_5pct_num']}/{row['exc_5pct_denom']} ({pct})|"
            f"{reorg}|{excl}|{row['conservation']}|"
        )
    lines.extend(
        [
            "",
            "注記: 2025年公式補完値（CANCEIS）の残存不詳は総務省統計局の公表仕様でありゼロ埋めしない。残存不詳がある地域も原表に不詳者・年齢判明者があり集計範囲が一致すれば5%超過率の分母に含め、分子は補完済み0〜9歳増分と原表不詳人数で算出する。",
            "注記: 名古屋市中川区（23110）の横井（2490）は原表でlvl3合算（441人）、公式補完表でlvl4分離（13人+428人=441人、うち残存不詳11人）となっており、全行キー集合と区計は一致。集計範囲差のため5%超過率の評価対象外。",
        ]
    )
    return "\n".join(lines) + "\n"


def run_audit(baseline_path: Path | None = None, *, run_quality: bool = True) -> dict[str, Any]:
    coverage = json.loads(COVERAGE_PATH.read_text(encoding="utf-8"))
    sources = json.loads(SOURCES_PATH.read_text(encoding="utf-8"))
    demo_index = json.loads((DEMO_DIR / "index.json").read_text(encoding="utf-8"))
    df = pl.read_parquet(DIST_DIR / PARQUET_NAME)
    t11 = _load_table_1_1()
    t23 = _load_table_2_3()

    csv_cache: dict[str, dict[str, Any]] = {}

    def get_csv(sid: str) -> dict[str, Any]:
        if sid not in csv_cache:
            csv_cache[sid] = _load_raw_age_csv_independent(RAW_DIR / f"{sid}.csv")
        return csv_cache[sid]

    expected_by_city: dict[str, tuple[int, ...]] = {}
    a_extra_errors: list[str] = []
    b_errors: list[str] = []
    c_errors: list[str] = []
    city_rows: list[dict[str, Any]] = []
    total_residual_unknown = 0
    total_residual_areas = 0
    exception_cities: list[str] = []

    license_text = (DIST_DIR / LICENSE_NAME).read_text(encoding="utf-8")
    row_counts = dict(df.group_by("city_code").len().iter_rows())
    demo_profiles = {c["code"]: c["profile"] for c in demo_index["cities"]}

    done_cities = [c for c in coverage["cities"] if c["status"] == "done"]
    for entry in sorted(done_cities, key=lambda r: r["city_code"]):
        code = entry["city_code"]
        name = entry["city_name"]
        mtype = entry.get("municipality_type", "designated")
        pref = code[:2]
        src_map = sources[pref]
        raw20 = get_csv(src_map["age2020"][0])
        raw25 = get_csv(src_map["age2025"][0])
        off25 = get_csv(src_map["official"][0])

        if mtype == "designated":
            w20 = _city_wards(raw20, name)
            w25 = _city_wards(raw25, name)
        else:
            w20 = {code: raw20["wards"][code]} if code in raw20["wards"] else {}
            w25 = {code: raw25["wards"][code]} if code in raw25["wards"] else {}
        ow25 = {k: off25["wards"][k] for k in sorted(w25) if k in off25["wards"]}

        sum20 = [0] * len(METRICS)
        for wc, wr in w20.items():
            ns_sum = _sum_atomic_ns(raw20["atomic"].get(wc, []))
            exp_w = tuple(wr[m] for m in METRICS)
            if ns_sum != exp_w:
                a_extra_errors.append(f"{code} 2020 ward {wc}: raw leaf sum != ward total")
            for i, v in enumerate(exp_w):
                sum20[i] += v

        sum25 = [0] * len(METRICS)
        for wc, wr in w25.items():
            ns_sum = _sum_atomic_ns(raw25["atomic"].get(wc, []))
            exp_w = tuple(wr[m] for m in METRICS)
            if ns_sum != exp_w:
                a_extra_errors.append(f"{code} 2025 ward {wc}: raw leaf sum != ward total")
            for i, v in enumerate(exp_w):
                sum25[i] += v

        if (sum25[0],) != (t11[code][1],) or (
            mtype == "designated" and (sum25[0], sum25[1]) != t23[code]
        ):
            a_extra_errors.append(f"{code} 2025: sum != Table 1-1 / Table 2-3")

        expected_by_city[code] = tuple(sum20 + sum25)

        # Audit B per city
        b_res = _check_residual_unknown_city(
            w25,
            {wc: raw25["atomic"].get(wc, []) for wc in w25},
            ow25,
            {wc: off25["atomic"].get(wc, []) for wc in ow25},
            raw_all_keys_by_ward={wc: raw25["all_keys"].get(wc, set()) for wc in w25},
            off_all_keys_by_ward={wc: off25["all_keys"].get(wc, set()) for wc in ow25},
        )
        b_errors.extend(f"{code}: {e}" for e in b_res["errors"])
        if code in demo_profiles:
            dp = demo_profiles[code]
            if (b_res["exc_5pct_num"], b_res["exc_5pct_denom"], b_res["exc_5pct_pct"]) != (
                dp["count"],
                dp["total"],
                dp["pct"],
            ):
                b_errors.append(f"{code}: 5% exceedance mismatch vs demo index.json")
        total_residual_unknown += b_res["residual_unknown"]
        total_residual_areas += b_res["residual_areas"]

        # Audit C per city
        map20 = {wc: wr["municipality"] for wc, wr in w20.items()}
        map25 = {wc: wr["municipality"] for wc, wr in w25.items()}
        reorganized = map20 != map25
        comparable_wards = sorted(wc for wc, wn in map20.items() if map25.get(wc) == wn)
        adj_diff_wards = [wc for wc in comparable_wards if w20[wc]["pop_total"] != t11[wc][0]]
        comparable_wards = [wc for wc in comparable_wards if wc not in adj_diff_wards]
        excluded_wards_20 = sorted(set(map20) - set(comparable_wards))
        excluded_wards_25 = sorted(set(map25) - set(comparable_wards))
        has_exc = bool(reorganized or adj_diff_wards)
        if has_exc:
            exception_cities.append(code)
            if not entry.get("exception_note", "").strip():
                c_errors.append(f"{code}: missing exception_note")
            if not entry.get("evidence"):
                c_errors.append(f"{code}: missing evidence")
            if entry.get("exception_note", "") not in license_text:
                c_errors.append(f"{code}: exception_note missing from DATA_LICENSE.md")
        elif entry.get("exception_note", "").strip():
            c_errors.append(f"{code}: unexpected exception_note")

        sub_df = df.filter(pl.col("city_code") == code)
        if set(sub_df["reorganized"].to_list()) != {reorganized}:
            c_errors.append(f"{code}: Parquet reorganized flag mismatch")
        excl_df = sub_df.filter(pl.col("ward_excluded"))
        comp_df = sub_df.filter(~pl.col("ward_excluded"))
        if set(excl_df["ward_code"].to_list()) != set(excluded_wards_20 + excluded_wards_25):
            c_errors.append(f"{code}: Parquet ward_excluded ward_code set mismatch")
        if not set(excl_df["status"].to_list()) <= {"only_2020", "only_2025"}:
            c_errors.append(f"{code}: excluded rows have invalid status")
        if not set(comp_df["ward_code"].to_list()) <= set(comparable_wards):
            c_errors.append(f"{code}: non-excluded rows contain excluded ward")
        non_comp_df = sub_df.filter(~pl.col("status").is_in(["standalone", "merged"]))
        if non_comp_df.filter(
            pl.any_horizontal(pl.col([*ALL_DELTA_COLS, *ALL_TIPPING_COLS, "states"]).is_not_null())
        ).height:
            c_errors.append(f"{code}: non-comparable row has verdict or delta")

        # Independently verify single-year atomic rows against raw CSV for all 6 cohorts
        raw20_by_key = {
            r["raw_key"]: r
            for wc in w20
            for r in raw20["atomic"].get(wc, [])
            if r["suppression_flag"] != "秘匿地域"
        }
        raw25_by_key = {
            r["raw_key"]: r
            for wc in w25
            for r in raw25["atomic"].get(wc, [])
            if r["suppression_flag"] != "秘匿地域"
        }
        for row in sub_df.iter_rows(named=True):
            st = row["status"]
            uid = row["unit_id"]
            if st == "standalone":
                r20 = raw20_by_key.get(uid)
                r25 = raw25_by_key.get(uid)
                if r20 is None or r25 is None:
                    a_extra_errors.append(f"{code} {uid}: missing standalone raw key")
                    continue
                for m in METRICS:
                    if row[f"{m}_2020"] != r20[m] or row[f"{m}_2025"] != r25[m]:
                        a_extra_errors.append(f"{code} {uid}: standalone raw mismatch {m}")
                        break
            elif st in ("only_2020", "only_2025"):
                yr = 2020 if st == "only_2020" else 2025
                raw_key = uid.split(":", 1)[1]
                rr = (raw20_by_key if yr == 2020 else raw25_by_key).get(raw_key)
                if rr is None:
                    a_extra_errors.append(f"{code} {uid}: missing {st} raw key")
                    continue
                for m in METRICS:
                    if row[f"{m}_{yr}"] != rr[m]:
                        a_extra_errors.append(f"{code} {uid}: {st} raw mismatch {m}")
                        break

        excl_labels = [
            (map20.get(wc) or map25.get(wc) or wc).removeprefix(name)
            for wc in sorted(set(excluded_wards_20 + excluded_wards_25))
        ]
        if reorganized:
            excl_labels = [f"全区再編({len(map20)}→{len(map25)})"]

        city_rows.append(
            {
                "city_code": code,
                "city_name": name,
                "rows": int(row_counts.get(code, 0)),
                "pop_total_2020": sum20[0],
                "pop_age_unknown_2020": sum20[1],
                "pop_0_9_2020": sum20[2],
                "pop_total_2025": sum25[0],
                "pop_age_unknown_2025": sum25[1],
                "pop_0_9_2025": sum25[2],
                "adjusted_2020": t11[code][0],
                "residual_unknown": b_res["residual_unknown"],
                "residual_areas": b_res["residual_areas"],
                "exc_5pct_num": b_res["exc_5pct_num"],
                "exc_5pct_denom": b_res["exc_5pct_denom"],
                "exc_5pct_pct": b_res["exc_5pct_pct"],
                "residual_in_5pct_denom": b_res["residual_in_5pct_denom"],
                "residual_in_5pct_num": b_res["residual_in_5pct_num"],
                "leaf_granularity_diffs": b_res["leaf_granularity_diffs"],
                "reorganized": reorganized,
                "excluded_wards": excl_labels,
            }
        )

    sec_a = _check_population_conservation(df, expected_by_city)
    if a_extra_errors:
        sec_a["status"] = "FAIL"
        sec_a["mismatches"].extend({"scope": "raw", "issue": e} for e in a_extra_errors)
        sec_a["mismatch_count"] = len(sec_a["mismatches"])
    extra_cohort_tokens = tuple(
        t for pop_col, pfx, _ in EXTRA_COHORTS_INDEPENDENT for t in (pop_col, pfx)
    )
    added_cohort_mismatches = sum(
        1
        for mm in sec_a["mismatches"]
        if any(tok in str(mm.get("issue", "")) for tok in extra_cohort_tokens)
        or any(any(tok in k for tok in extra_cohort_tokens) for k in (mm.get("diffs") or {}))
    )
    sec_a["added_cohort_mismatches"] = added_cohort_mismatches

    for row in city_rows:
        act = sec_a["actual_by_city"].get(row["city_code"])
        row["conservation"] = "PASS" if act == expected_by_city[row["city_code"]] else "FAIL"
    sec_a.pop("actual_by_city", None)

    sec_b = {
        "status": "PASS" if not b_errors else "FAIL",
        "total_residual_unknown": total_residual_unknown,
        "total_residual_areas": total_residual_areas,
        "mismatch_count": len(b_errors),
        "errors": b_errors,
    }
    sec_c = {
        "status": "PASS" if not c_errors else "FAIL",
        "exception_city_count": len(exception_cities),
        "exception_cities": exception_cities,
        "mismatch_count": len(c_errors),
        "errors": c_errors,
    }
    baseline_target = baseline_path if baseline_path is not None else BASELINE_DEFAULT
    if baseline_target.exists():
        if baseline_target.suffix == ".gz":
            with gzip.open(baseline_target, "rb") as f:
                raw_csv = f.read()
            base_codes = set(
                pl.read_csv(raw_csv, schema_overrides={"city_code": pl.String}, infer_schema=False)[
                    "city_code"
                ]
                .unique()
                .to_list()
            )
        else:
            base_codes = set(
                pl.read_parquet(baseline_target, columns=["city_code"])["city_code"]
                .unique()
                .to_list()
            )
    else:
        base_codes = {c["code"] for c in demo_index["cities"]}
    sec_d = _audit_initial_10_immutability(df, base_codes, baseline_path)
    sec_e = _audit_artifacts_and_provenance(df, coverage, sources, demo_index)
    sec_f = (
        _audit_quality_and_hygiene()
        if run_quality
        else {
            "status": "UNVERIFIED",
            "pytest": "skipped",
            "ruff_check": "skipped",
            "ruff_format": "skipped",
            "mismatch_count": 0,
            "unverified_count": 1,
        }
    )

    sections = {"A": sec_a, "B": sec_b, "C": sec_c, "D": sec_d, "E": sec_e, "F": sec_f}
    blockers = [
        f"項目{key}: {sec['status']}（{sec.get('reason') or ', '.join(sec.get('errors', [])[:2]) or '不一致検出'}）"
        for key, sec in sections.items()
        if sec["status"] != "PASS"
    ]
    decision = "GO" if not blockers else "NO_GO"
    return {
        "schema_version": VERSION,
        "decision": decision,
        "city_count": len(city_rows),
        "total_rows": df.height,
        "sections": sections,
        "blockers": blockers,
        "cities": city_rows,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Independent pre-release audit for machi.")
    parser.add_argument(
        "--baseline",
        type=Path,
        default=None,
        help="Optional path to baseline Parquet or CSV.gz for item D.",
    )
    parser.add_argument(
        "--dist-dir",
        type=Path,
        default=None,
        help="Optional release directory to audit (defaults to release-v0.4.0 if present, else release-v0.4.0-dev / release-v0.3.0).",
    )
    args = parser.parse_args(argv)
    global DIST_DIR, PARQUET_NAME, CSV_GZ_NAME, RELEASE_FILES, RELEASE_VERSION
    if args.dist_dir is not None:
        DIST_DIR = args.dist_dir
    elif (Path("dist") / "release-v0.4.0").exists():
        DIST_DIR = Path("dist") / "release-v0.4.0"
    elif (Path("dist") / "release-v0.4.0-dev").exists():
        DIST_DIR = Path("dist") / "release-v0.4.0-dev"
    elif (Path("dist") / "release-v0.3.0").exists():
        DIST_DIR = Path("dist") / "release-v0.3.0"
    elif (Path("dist") / "release-v0.3.0-dev").exists():
        DIST_DIR = Path("dist") / "release-v0.3.0-dev"
    else:
        DIST_DIR = Path("dist") / "release-v0.2.0"
    m = re.search(r"release-v(.+)$", DIST_DIR.name)
    if m:
        RELEASE_VERSION = m.group(1)
        PARQUET_NAME = f"machi_small_area_v{RELEASE_VERSION}.parquet"
        CSV_GZ_NAME = f"machi_small_area_v{RELEASE_VERSION}.csv.gz"
        RELEASE_FILES = (PARQUET_NAME, CSV_GZ_NAME, SCHEMA_NAME, LICENSE_NAME)
    result = run_audit(baseline_path=args.baseline, run_quality=True)
    report_path = audit_md_path(RELEASE_VERSION)

    AUDIT_JSON_PATH.parent.mkdir(parents=True, exist_ok=True)
    AUDIT_JSON_PATH.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    report_path.write_text(_render_markdown(result), encoding="utf-8")

    sec = result["sections"]
    statuses = " ".join(f"{k}={sec[k]['status']}" for k in "ABCDEF")
    print(f"AUDIT {result['decision']}")
    print(f"Cities: {result['city_count']} Rows: {result['total_rows']}")
    print(f"Checks: {statuses}")
    print(f"JSON: {AUDIT_JSON_PATH}")
    print(f"Report: {report_path}")
    if result["blockers"]:
        print(f"Blockers: {'; '.join(result['blockers'])}")
    return 0 if result["decision"] == "GO" else 1


if __name__ == "__main__":
    sys.exit(main())
