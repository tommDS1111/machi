"""Comprehensive tests for robustness(), sensitivity(), and sensitivity_curve()."""

from __future__ import annotations

from pathlib import Path

import polars as pl
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from openpyxl import load_workbook

from machi import Machi
from machi.compare.robustness import (
    compute_robustness,
    compute_sensitivity,
    compute_sensitivity_curve,
)


def _toy_df() -> pl.DataFrame:
    return pl.DataFrame(
        {
            "unit_id": ["U1", "U2", "U3", "U4", "U5", "U6", "U7", "U8"],
            "city_code": ["27210"] * 6 + ["13224"] * 2,
            "pref_name": ["大阪府"] * 6 + ["東京都"] * 2,
            "municipality": ["枚方市"] * 6 + ["多摩市"] * 2,
            "area_name": [
                "宮之阪型",  # +94, U20=198, U25=127 -> 47.4747%
                "長尾元町型",  # +2, U20=190, U25=90 -> 1.0526%, est=-9.84 flipped
                "減少保留型",  # -10, U20=5, U25=20 -> dec_tip=0.5, flip=11
                "増加頑健型",  # +50, U20=20, U25=10 -> exceeds 100%, min_flip=None
                "分母ゼロ型",  # +5, U20=0, U25=0 -> increase_robust, tip=None
                "横ばい確定",  # 0, U20=0, U25=0 -> flat_exact
                "横ばい保留",  # 0, U20=3, U25=4 -> can_be_flat=True, can_rev=True
                "欠測型",  # null delta
            ],
            "stat_status": ["standalone"] * 7 + ["uncomparable"],
            "boundary_status": ["unverified_missing_boundary"] * 8,
            "comparability": ["exploratory"] * 7 + ["uncomparable"],
            "child_delta": [94, 2, -10, 50, 5, 0, 0, None],
            "child_estimated_delta": [None, -9.84, -8.0, 48.0, 5.0, 0.0, 0.0, None],
            "pop_age_unknown_2020": [198, 190, 5, 20, 0, 0, 3, 10],
            "pop_age_unknown_2025": [127, 90, 20, 10, 0, 0, 4, 10],
        }
    )


def test_robustness_bidirectional_tipping_and_edge_cases() -> None:
    rob = compute_robustness(_toy_df(), metric="child_delta")
    rows = {r["unit_id"]: r for r in rob.to_polars().to_dicts()}

    # U1: +94, U20=198, U25=127
    u1 = rows["U1"]
    assert u1["increase_tipping_share"] == pytest.approx(94 / 198, rel=1e-9)
    assert u1["tipping_share"] == pytest.approx(94 / 198, rel=1e-9)
    assert u1["decrease_tipping_share"] is None
    assert u1["min_count_to_flat"] == 94
    assert u1["min_flip_count"] == 95
    assert u1["can_be_flat"] is True
    assert u1["can_reverse_direction"] is True
    assert u1["tipping_exceeds_100pct"] is False
    assert u1["robustness_label"] == "indeterminate"

    # U2: +2, est=-9.84 -> estimated_flipped
    u2 = rows["U2"]
    assert u2["tipping_share"] == pytest.approx(2 / 190, rel=1e-9)
    assert u2["min_count_to_flat"] == 2
    assert u2["min_flip_count"] == 3
    assert u2["estimated_direction_flipped"] is True
    assert u2["robustness_label"] == "estimated_flipped"

    # U3: decrease direction (-10, U20=5, U25=20)
    u3 = rows["U3"]
    assert u3["increase_tipping_share"] is None
    assert u3["decrease_tipping_share"] == pytest.approx(10 / 20, rel=1e-9)
    assert u3["tipping_share"] == pytest.approx(0.5, rel=1e-9)
    assert u3["min_count_to_flat"] == 10
    assert u3["min_flip_count"] == 11
    assert u3["can_reverse_direction"] is True

    # U4: +50, U20=20 -> tipping > 100%, min_flip is None, increase_robust
    u4 = rows["U4"]
    assert u4["increase_tipping_share"] == pytest.approx(2.5, rel=1e-9)
    assert u4["tipping_exceeds_100pct"] is True
    assert u4["min_count_to_flat"] is None
    assert u4["min_flip_count"] is None
    assert u4["robustness_label"] == "increase_robust"

    # U5: zero denominator (U20=0, U25=0)
    u5 = rows["U5"]
    assert u5["tipping_share"] is None
    assert u5["tipping_exceeds_100pct"] is True
    assert u5["robustness_label"] == "increase_robust"

    # U6: exact zero [0, 0]
    u6 = rows["U6"]
    assert u6["conservative_verdict"] == "unchanged"
    assert u6["robustness_label"] == "flat_exact"
    assert u6["can_be_flat"] is True
    assert u6["can_reverse_direction"] is False

    # U7: raw=0 with positive unknowns -> can reverse both ways
    u7 = rows["U7"]
    assert u7["tipping_share"] is None
    assert u7["can_be_flat"] is True
    assert u7["can_reverse_direction"] is True
    assert u7["robustness_label"] == "indeterminate"

    # U8: missing
    u8 = rows["U8"]
    assert u8["conservative_verdict"] == "missing"
    assert u8["robustness_label"] == "missing"


def test_analysis_table_methods_and_exporters(tmp_path: Path) -> None:
    rob = compute_robustness(_toy_df(), metric="child")
    assert rob.count() == 8
    assert rob.filter(prefecture="大阪府").count() == 6
    assert rob.filter(raw_delta_min=1).count() == 4
    assert rob.filter(raw_delta_max=0).count() == 3
    assert rob.filter(robustness_label=["increase_robust"]).count() == 2
    assert rob.top(3).to_polars()["unit_id"].to_list() == ["U1", "U4", "U5"]
    assert rob.sort("raw_delta", descending=False).to_polars()["unit_id"][0] == "U3"
    assert len(rob.to_pandas()) == 8
    assert "robustness" in rob._repr_html_()
    summ = rob.summary()
    assert summ["rows"] == 8
    assert "robustness_label_counts" in summ

    csv_p = rob.to_csv(tmp_path / "rob.csv")
    assert csv_p.read_bytes().startswith(b"\xef\xbb\xbf")
    xlsx_p = rob.to_excel(tmp_path / "rob.xlsx")
    wb = load_workbook(xlsx_p)
    assert wb.sheetnames == ["data", "summary", "provenance"]


def test_sensitivity_validation_and_curve() -> None:
    df = _toy_df()
    with pytest.raises(ValueError):
        compute_robustness(df, metric="unknown_metric")
    with pytest.raises(ValueError):
        compute_sensitivity(df, unknown_share_max=1.5)
    with pytest.raises(ValueError):
        compute_sensitivity(df, unknown_share_min=0.2, unknown_share_max=0.1)
    with pytest.raises(ValueError):
        compute_sensitivity_curve(df, shares=())

    # Curve monotonicity check across increasing unknown_share_max.
    curve = compute_sensitivity_curve(
        df,
        shares=(0.0, 0.05, 0.20, 0.50, 1.0),
        municipality="枚方市",
        top_n=3,
    )
    inc = curve["increase"].to_list()
    dec = curve["decrease"].to_list()
    ind = curve["indeterminate"].to_list()
    assert all(inc[i] >= inc[i + 1] for i in range(len(inc) - 1))
    assert all(dec[i] >= dec[i + 1] for i in range(len(dec) - 1))
    assert all(ind[i] <= ind[i + 1] for i in range(len(ind) - 1))


@given(
    raw_delta=st.integers(-200, 200),
    u20=st.integers(0, 300),
    u25=st.integers(0, 300),
    share_max=st.floats(min_value=0.0, max_value=1.0, allow_nan=False, allow_infinity=False),
)
@settings(max_examples=120, deadline=None)
def test_property_tipping_and_scenario_invariants(
    raw_delta: int, u20: int, u25: int, share_max: float
) -> None:
    """Property checks: exact flip boundary (k vs k-1) and endpoint equivalence."""
    df = pl.DataFrame(
        {
            "unit_id": ["P1"],
            "child_delta": [raw_delta],
            "pop_age_unknown_2020": [u20],
            "pop_age_unknown_2025": [u25],
        }
    )
    r = compute_robustness(df).to_polars().row(0, named=True)
    # 1. Exact min_flip_count reverses sign strictly; min_flip_count - 1 does NOT reverse sign.
    k = r["min_flip_count"]
    if k is not None:
        if raw_delta > 0:
            assert raw_delta - k < 0
            assert raw_delta - (k - 1) >= 0
        else:
            assert raw_delta + k > 0
            assert raw_delta + (k - 1) <= 0

    # 2. sensitivity(0, 1) matches conservative_verdict exactly.
    s_cons = compute_sensitivity(df, unknown_share_min=0.0, unknown_share_max=1.0).to_polars()
    assert s_cons["scenario_verdict"][0] == r["conservative_verdict"]

    # 3. sensitivity(0, 0) matches raw sign exactly.
    s_raw = compute_sensitivity(df, unknown_share_min=0.0, unknown_share_max=0.0).to_polars()
    expected_raw = "increase" if raw_delta > 0 else ("decrease" if raw_delta < 0 else "unchanged")
    assert s_raw["scenario_verdict"][0] == expected_raw

    # 4. Monotonicity: scenario(0, share_max) cannot turn indeterminate into certain vs conservative.
    s_mid = compute_sensitivity(df, unknown_share_min=0.0, unknown_share_max=share_max).to_polars()
    assert s_mid["scenario_delta_min"][0] >= r["worst_case_delta"] - 1e-9
    assert s_mid["scenario_delta_max"][0] <= r["best_case_delta"] + 1e-9


def test_real_hirakata_tipping_points_via_api() -> None:
    """Verify exact tipping points on cached real Phase 0 dataset if present."""
    cache = Path("data/processed/phase0_2020_2025.arrow")
    if not cache.exists():
        pytest.skip("Phase 0 cache not present")
    db = Machi.load(cache)
    assert "increase_tipping_share" in db.definitions()

    comp = db.compare(2020, 2025)
    exp = comp.explain("27210_095002")  # 宮之阪二丁目
    assert exp["child_0_9"]["delta"] == 94
    assert exp["child_0_9"]["tipping_share"] == pytest.approx(94 / 198, rel=1e-6)
    assert exp["child_0_9"]["min_flip_count"] == 95

    h_curve = comp.sensitivity_curve(
        metric="child_delta",
        municipality="枚方市",
        shares=(0.0, 0.05, 1.0),
    )
    assert len(h_curve) == 3
    assert h_curve["indeterminate"][0] == 0
    assert h_curve["indeterminate"][2] == 300

    # Regression #2: Sapporo city-wide must expand all 10 wards (>5,000 units, NOT 0!).
    s_curve = comp.sensitivity_curve(metric="child_delta", municipality="札幌市", shares=(0.05,))
    assert s_curve["total_units"][0] > 5000
    assert s_curve["indeterminate_rate_pct"][0] is not None

    # Regression #3: ascending sort() MUST be preserved by top()!
    rob = comp.robustness(metric="child_delta")
    asc3 = rob.sort("tipping_share", descending=False).top(3).to_polars()
    vals = asc3["tipping_share"].to_list()
    assert all(v is not None for v in vals)
    assert vals[0] <= vals[1] <= vals[2] and vals[0] < 0.05
    # Verify non-destructive immutability.
    desc3 = rob.top(3, by="tipping_share", descending=True).to_polars()["tipping_share"].to_list()
    assert desc3[0] > 10.0


def test_exact_integer_sensitivity_no_float_drift() -> None:
    """Regression #1: 29 - 100 * 0.29 MUST be exact 0.0 -> indeterminate (NOT increase!)."""
    df = pl.DataFrame(
        {
            "unit_id": ["E1", "E2", "E3"],
            "child_delta": [29, 0, -30],
            "pop_age_unknown_2020": [100, 0, 0],
            "pop_age_unknown_2025": [0, 0, 100],
        }
    )
    s29 = compute_sensitivity(df, unknown_share_min=0.0, unknown_share_max=0.29).to_polars()
    rows = {r["unit_id"]: r for r in s29.to_dicts()}
    assert rows["E1"]["scenario_delta_min"] == 0.0
    assert rows["E1"]["scenario_verdict"] == "indeterminate"  # [0, 29] -> indeterminate!
    assert rows["E2"]["scenario_verdict"] == "unchanged"  # [0, 0] -> unchanged!
    assert rows["E3"]["scenario_delta_max"] < 0.0
    assert rows["E3"]["scenario_verdict"] == "decrease"

    # Unrounded float arithmetic artifact (0.1 + 0.2 == 0.30000000000000004) triggers safe fallback.
    s_art = compute_sensitivity(df, unknown_share_min=0.0, unknown_share_max=0.1 + 0.2).to_polars()
    assert s_art.filter(pl.col("unit_id") == "E1")["scenario_verdict"][0] == "indeterminate"

    # Invalid scalar inputs raise ValueError cleanly.
    for bad in (float("nan"), float("inf"), -0.01, 1.01, True):
        with pytest.raises(ValueError):
            compute_sensitivity(df, unknown_share_max=bad)  # type: ignore[arg-type]


def test_sort_top_nan_null_multirow_and_zero_row_warning() -> None:
    df = pl.DataFrame(
        {
            "unit_id": ["A", "B", "C", "D"],
            "city_code": ["27210", "27210", "27210", "27210"],
            "pref_name": ["大阪府"] * 4,
            "municipality": ["枚方市"] * 4,
            "child_delta": [10, 10, None, 5],
            "child_estimated_delta": [float("nan"), 2.0, 1.0, None],
            "pop_age_unknown_2020": [0, 0, 0, 0],
            "pop_age_unknown_2025": [0, 0, 0, 0],
        }
    )
    rob = compute_robustness(df)
    # NaN and None must sort last in ascending & descending order.
    s_asc = rob.sort("estimated_delta", descending=False).to_polars()["unit_id"].to_list()
    assert s_asc[:2] == ["C", "B"]
    assert set(s_asc[2:]) == {"A", "D"}

    # Multi-column sort determinism.
    mc = (
        rob.sort(["raw_delta", "unit_id"], descending=[True, False])
        .to_polars()["unit_id"]
        .to_list()
    )
    assert mc == ["A", "B", "D", "C"]

    # Zero-row sensitivity_curve emits warning and returns None rate (NEVER 0.0%!).
    with pytest.warns(UserWarning):
        z = compute_sensitivity_curve(df, municipality="存在しない市", shares=(0.05,))
    assert z["total_units"][0] == 0
    assert z["indeterminate_rate_pct"][0] is None


def test_huge_denominator_and_signed_minimum():
    from fractions import Fraction

    from machi.compare.robustness import compute_sensitivity

    d = pl.DataFrame(
        dict(child_delta=[-(2**63), 0], pop_age_unknown_2020=[0, 1], pop_age_unknown_2025=[0, 0])
    )
    for share in (0.5, Fraction(1, 10**400)):
        assert compute_sensitivity(d, unknown_share_max=share).frame.sort("raw_delta")[
            "scenario_verdict"
        ].to_list() == ["decrease", "indeterminate"]
