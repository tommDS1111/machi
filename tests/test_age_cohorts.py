"""Regression and property tests for unified 6-cohort age analysis."""

from __future__ import annotations

from pathlib import Path

import polars as pl
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from machi import Machi
from machi.cohorts import AGE_COHORTS, CHILD_DEFAULT_SHARES, GENERAL_DEFAULT_SHARES
from machi.compare.engine import build_comparison_table
from machi.compare.provenance import ProvenanceBundle
from machi.compare.robustness import (
    DEFAULT_SHARES,
    compute_robustness,
    compute_sensitivity,
)
from machi.normalize.census_parser import AGE_BAND_MAP, parse_age_table

FULL_BANDS = tuple(list(AGE_BAND_MAP.values())[1:22])
FULL_BANDS_JP = tuple(list(AGE_BAND_MAP.keys())[1:22])
ALL_COHORT_DELTAS = tuple(c.delta_col for c in AGE_COHORTS)


def _write_full_age_csv(
    path: Path,
    year: int,
    rows: list[tuple[str, str, int, int, list[int], int, str, str, str]],
    *,
    reported_overrides: dict[str, int] | None = None,
) -> Path:
    """Write a minimal e-Stat Table 3 CSV with all 21 five-year bands and subtotals.

    Row tuple: (area_code, area_name, level, pop_total, bands[21], unk, flag, supp_to, merged_from)
    """
    header = [
        "市区町村コード",
        "町丁字コード",
        "地域階層レベル",
        "秘匿処理",
        "秘匿先情報",
        "合算地域",
        "都道府県名",
        *(["政令市・郡・振興局名"] if year == 2025 else []),
        "市区町村名",
        "大字・町名",
        "字・丁目名",
        "男女",
        "総数",
        *FULL_BANDS_JP,
        "年齢「不詳」",
        "（再掲）15歳未満",
        "（再掲）15～64歳",
        "（再掲）65歳以上",
        "（再掲）75歳以上",
    ]
    lines = [",".join(header)]
    for area_code, name, level, total, bands, unk, flag, supp_to, merged_from in rows:
        if flag == "秘匿地域":
            vals = ["X"] * (1 + 21 + 1 + 4)
        else:
            r_0_14 = sum(bands[0:3])
            r_15_64 = sum(bands[3:13])
            r_65_plus = sum(bands[13:21])
            r_75_plus = sum(bands[15:21])
            if reported_overrides and area_code == rows[0][0]:
                r_0_14 = reported_overrides.get("0_14", r_0_14)
                r_15_64 = reported_overrides.get("15_64", r_15_64)
                r_65_plus = reported_overrides.get("65_plus", r_65_plus)
                r_75_plus = reported_overrides.get("75_plus", r_75_plus)
            vals = [str(v) for v in (total, *bands, unk, r_0_14, r_15_64, r_65_plus, r_75_plus)]
        mid = ["-"] if year == 2025 else []
        meta = [
            "99999",
            area_code,
            str(level),
            flag,
            supp_to,
            merged_from,
            "テスト県",
            *mid,
            "テスト市",
            name,
            "" if year == 2020 else "-",
            "総数",
        ]
        lines.append(",".join(meta + vals))
    path.write_bytes(("\n".join(lines) + "\n").encode("cp932"))
    return path


def _make_housing(age_df: pl.DataFrame) -> pl.DataFrame:
    return age_df.select(
        [
            "raw_key",
            "year",
            "hierarchy_level",
            "suppression_flag",
            "suppressed_to",
            "merged_from",
        ]
    ).with_columns(
        pl.when(pl.col("suppression_flag") == "秘匿地域")
        .then(pl.lit(None, dtype=pl.Int64))
        .otherwise(pl.lit(50, dtype=pl.Int64))
        .alias("hh_total"),
        pl.when(pl.col("suppression_flag") == "秘匿地域")
        .then(pl.lit(None, dtype=pl.Int64))
        .otherwise(pl.lit(50, dtype=pl.Int64))
        .alias("hh_main"),
        pl.when(pl.col("suppression_flag") == "秘匿地域")
        .then(pl.lit(None, dtype=pl.Int64))
        .otherwise(pl.lit(30, dtype=pl.Int64))
        .alias("hh_detached"),
        pl.when(pl.col("suppression_flag") == "秘匿地域")
        .then(pl.lit(None, dtype=pl.Int64))
        .otherwise(pl.lit(20, dtype=pl.Int64))
        .alias("hh_apartment"),
    )


def test_parser_derives_all_six_cohorts_and_preserves_nulls(tmp_path: Path) -> None:
    b1 = [10, 12, 8] + [20] * 10 + [15, 14, 11, 9, 6, 4, 2, 3]  # 100+ = 3
    u1 = 50  # Large age_unknown must NOT leak into pop_15_64
    t1 = sum(b1) + u1
    b2 = [5, 5, 5] + [10] * 10 + [8, 7, 6, 5, 4, 3, 2, 1]
    u2 = 4
    t2 = sum(b2) + u2
    tot_bands = [a + b for a, b in zip(b1, b2, strict=True)]
    tot_u = u1 + u2
    tot = t1 + t2

    csv_path = _write_full_age_csv(
        tmp_path / "age_2025.csv",
        2025,
        [
            ("", "", 1, tot, tot_bands, tot_u, "-", "-", "-"),
            ("001001", "甲町", 4, t1, b1, u1, "-", "-", "-"),
            ("001002", "乙町", 4, t2, b2, u2, "合算地域あり", "-", "001003"),
            ("001003", "丙町", 4, 0, [0] * 21, 0, "秘匿地域", "001002", "-"),
        ],
    )
    atomic, city_tot, reports = parse_age_table(csv_path, 2025)
    assert all(r.ok for r in reports)
    assert city_tot.height == 1
    assert atomic.height == 3

    rows = {r["area_code"]: r for r in atomic.to_dicts()}
    r1 = rows["001001"]
    assert r1["pop_0_9"] == 22
    assert r1["pop_0_14"] == 30
    assert r1["pop_15_64"] == 200  # excludes u1=50
    assert r1["pop_30_44"] == 60
    assert r1["pop_65_plus"] == 64
    assert r1["pop_75_plus"] == 35  # includes pop_100_plus=3
    assert r1["pop_0_14"] + r1["pop_15_64"] + r1["pop_65_plus"] == r1["pop_total"] - u1
    assert r1["pop_0_9"] <= r1["pop_0_14"]
    assert r1["pop_75_plus"] <= r1["pop_65_plus"]
    assert r1["pop_30_44"] <= r1["pop_15_64"]

    # Suppressed row stays NULL across all 6 cohorts (never zero-filled).
    r3 = rows["001003"]
    for c in AGE_COHORTS:
        assert r3[c.pop_col] is None


def test_parser_rejects_subtotal_mismatch(tmp_path: Path) -> None:
    b = [10] * 21
    csv_15_64 = _write_full_age_csv(
        tmp_path / "bad_15_64.csv",
        2020,
        [
            ("", "", 1, sum(b) + 5, b, 5, "", "", ""),
            ("001001", "甲町", 4, sum(b) + 5, b, 5, "", "", ""),
        ],
        reported_overrides={"15_64": 999},
    )
    with pytest.raises(ValueError, match="不整合"):
        parse_age_table(csv_15_64, 2020)

    csv_75 = _write_full_age_csv(
        tmp_path / "bad_75.csv",
        2020,
        [
            ("", "", 1, sum(b) + 5, b, 5, "", "", ""),
            ("001001", "甲町", 4, sum(b) + 5, b, 5, "", "", ""),
        ],
        reported_overrides={"75_plus": 999},
    )
    with pytest.raises(ValueError, match="不整合"):
        parse_age_table(csv_75, 2020)


def test_comparison_api_and_share_policy_all_six_cohorts(tmp_path: Path) -> None:
    b20_a = [10, 10, 10] + [20] * 10 + [10, 10, 10, 10, 5, 5, 2, 1]
    b25_a = [12, 11, 10] + [22] * 10 + [11, 10, 12, 10, 6, 5, 2, 2]
    b20_b = [5, 5, 5] + [8] * 10 + [5, 5, 4, 4, 3, 2, 1, 1]
    b25_b = [6, 5, 4] + [7] * 10 + [5, 6, 4, 5, 3, 2, 1, 1]

    p20 = _write_full_age_csv(
        tmp_path / "a20.csv",
        2020,
        [
            (
                "",
                "",
                1,
                sum(b20_a) + sum(b20_b) + 15,
                [x + y for x, y in zip(b20_a, b20_b, strict=True)],
                15,
                "",
                "",
                "",
            ),
            ("001001", "単独町", 4, sum(b20_a) + 10, b20_a, 10, "", "", ""),
            ("001002", "合算先町", 4, sum(b20_b) + 5, b20_b, 5, "合算地域あり", "", "001003"),
            ("001003", "被合算町", 4, 0, [0] * 21, 0, "秘匿地域", "001002", ""),
        ],
    )
    b25_c = [1] * 21
    p25 = _write_full_age_csv(
        tmp_path / "a25_v2.csv",
        2025,
        [
            (
                "",
                "",
                1,
                sum(b25_a) + sum(b25_b) + sum(b25_c) + 14,
                [x + y + z for x, y, z in zip(b25_a, b25_b, b25_c, strict=True)],
                14,
                "-",
                "-",
                "-",
            ),
            ("001001", "単独町", 4, sum(b25_a) + 8, b25_a, 8, "-", "-", "-"),
            ("001002", "合算先町", 4, sum(b25_b) + 4, b25_b, 4, "-", "-", "-"),
            ("001003", "被合算町", 4, 0, [0] * 21, 0, "-", "-", "-"),
            ("001004", "片年町", 4, sum(b25_c) + 2, b25_c, 2, "-", "-", "-"),
        ],
    )

    age20, _, _ = parse_age_table(p20, 2020)
    age25, _, _ = parse_age_table(p25, 2025)
    hou20 = _make_housing(age20)
    hou25 = _make_housing(age25)
    prov = ProvenanceBundle("test", 2020, 2025)
    comp_tbl = build_comparison_table(age20, hou20, age25, hou25, provenance=prov).table

    # Non-comparable single-year row keeps null deltas & missing verdict across all 6 cohorts.
    single_row = comp_tbl.filter(pl.col("stat_status") == "missing_year").row(0, named=True)
    for c in AGE_COHORTS:
        assert single_row[c.delta_col] is None
        assert single_row[c.verdict_col] == "missing"

    # Merged row avoids double-counting.
    merged_row = comp_tbl.filter(pl.col("stat_status") == "merged").row(0, named=True)
    assert merged_row["pop_15_64_2020"] == sum(b20_b[3:13])
    assert merged_row["pop_15_64_2025"] == sum(b25_b[3:13])
    assert merged_row["pop_75_plus_2020"] == sum(b20_b[15:21])
    assert merged_row["pop_75_plus_2025"] == sum(b25_b[15:21])

    # API access via ComparisonResult with aliases & share defaults.
    db = Machi.from_dataframe(comp_tbl, provenance=prov)
    view = db.compare(2020, 2025)
    assert view.filter(working_delta_min=1).count() == 1
    assert view.filter(elderly75_delta_min=1).count() == 2

    for alias, expected in [
        ("0_9", "child_delta"),
        ("0_14", "child014_delta"),
        ("15_64", "working_delta"),
        ("working", "working_delta"),
        ("65_plus", "elderly_delta"),
        ("75_plus", "elderly75_delta"),
        ("elderly75", "elderly75_delta"),
        ("30_44", "adult_delta"),
    ]:
        rob = view.robustness(metric=alias)
        assert rob.metric == expected
        assert rob.metadata["analysis_scope"] == "independent_single_cohort"

    # Default sensitivity share policy: 0-9 retains 0.05; others default to 1.0 (unbounded).
    for c in AGE_COHORTS:
        sens = view.sensitivity(metric=c.delta_col)
        curve = view.sensitivity_curve(metric=c.delta_col, municipality="テスト市", top_n=2)
        assert sens.metadata["analysis_scope"] == "independent_single_cohort"
        if c.delta_col == "child_delta":
            assert sens.metadata["unknown_share_max"] == 0.05
            assert sens.metadata["share_assumption_source"] == "child_0_9_default"
            assert tuple(curve["unknown_share_max"].to_list()) == CHILD_DEFAULT_SHARES
            assert DEFAULT_SHARES == CHILD_DEFAULT_SHARES
        else:
            assert sens.metadata["unknown_share_max"] == 1.0
            assert sens.metadata["share_assumption_source"] == "conservative_unbounded_default"
            assert tuple(curve["unknown_share_max"].to_list()) == GENERAL_DEFAULT_SHARES

    # Exact integer arithmetic boundary (no float drift) for all 6 cohorts.
    edge_df = pl.DataFrame(
        {
            "unit_id": ["E1"],
            **{c.delta_col: [29] for c in AGE_COHORTS},
            "pop_age_unknown_2020": [100],
            "pop_age_unknown_2025": [0],
        }
    )
    for c in AGE_COHORTS:
        s29 = compute_sensitivity(edge_df, metric=c.delta_col, unknown_share_max=0.29).to_polars()
        assert s29["scenario_delta_min"][0] == 0.0
        assert s29["scenario_verdict"][0] == "indeterminate"


@given(
    bands20=st.lists(st.integers(0, 50), min_size=21, max_size=21),
    bands25=st.lists(st.integers(0, 50), min_size=21, max_size=21),
    u20=st.integers(0, 60),
    u25=st.integers(0, 60),
    share_max=st.floats(min_value=0.0, max_value=1.0, allow_nan=False, allow_infinity=False),
)
@settings(max_examples=80, deadline=None)
def test_property_all_six_cohorts_identities_and_sensitivity(
    bands20: list[int], bands25: list[int], u20: int, u25: int, share_max: float
) -> None:
    def _derive(bands: list[int]) -> dict[str, int]:
        named = dict(zip(FULL_BANDS, bands, strict=True))
        return {c.pop_col: sum(named[b] for b in c.bands) for c in AGE_COHORTS}

    d20 = _derive(bands20)
    d25 = _derive(bands25)
    t20 = sum(bands20) + u20
    t25 = sum(bands25) + u25

    for d, t, u in ((d20, t20, u20), (d25, t25, u25)):
        assert d["pop_0_14"] + d["pop_15_64"] + d["pop_65_plus"] == t - u
        assert d["pop_0_9"] <= d["pop_0_14"]
        assert d["pop_75_plus"] <= d["pop_65_plus"]
        assert d["pop_30_44"] <= d["pop_15_64"]

    df = pl.DataFrame(
        {
            "unit_id": ["P1"],
            **{c.delta_col: [d25[c.pop_col] - d20[c.pop_col]] for c in AGE_COHORTS},
            "pop_age_unknown_2020": [u20],
            "pop_age_unknown_2025": [u25],
        }
    )
    for c in AGE_COHORTS:
        raw_delta = d25[c.pop_col] - d20[c.pop_col]
        r = compute_robustness(df, metric=c.delta_col).to_polars().row(0, named=True)
        k = r["min_flip_count"]
        if k is not None:
            if raw_delta > 0:
                assert raw_delta - k < 0
                assert raw_delta - (k - 1) >= 0
            else:
                assert raw_delta + k > 0
                assert raw_delta + (k - 1) <= 0
        s_mid = compute_sensitivity(
            df, metric=c.delta_col, unknown_share_min=0.0, unknown_share_max=share_max
        ).to_polars()
        assert r["worst_case_delta"] - 1e-9 <= s_mid["scenario_delta_min"][0] <= raw_delta + 1e-9
        assert raw_delta - 1e-9 <= s_mid["scenario_delta_max"][0] <= r["best_case_delta"] + 1e-9
        s_cons = compute_sensitivity(
            df, metric=c.delta_col, unknown_share_min=0.0, unknown_share_max=1.0
        ).to_polars()
        assert s_cons["scenario_verdict"][0] == r["conservative_verdict"]
        s_raw = compute_sensitivity(
            df, metric=c.delta_col, unknown_share_min=0.0, unknown_share_max=0.0
        ).to_polars()
        expected_raw = (
            "increase" if raw_delta > 0 else ("decrease" if raw_delta < 0 else "unchanged")
        )
        assert s_raw["scenario_verdict"][0] == expected_raw
