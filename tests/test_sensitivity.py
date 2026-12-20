"""Tests for deterministic age-unknown sensitivity bounds (delta_min / delta_max)."""

from __future__ import annotations

import polars as pl

from machi.compare.engine import build_comparison_table
from machi.compare.provenance import ProvenanceBundle


def _make_age(pop_total: int, pop_0_9: int, age_unk: int, year: int, key: str) -> pl.DataFrame:
    return pl.DataFrame(
        {
            "year": [year],
            "city_code": ["27210"],
            "area_code": [key],
            "raw_key": [f"27210_{key}"],
            "hierarchy_level": [4],
            "suppression_flag": [""],
            "suppressed_to": [""],
            "merged_from": [""],
            "pref_name": ["大阪府"],
            "municipality": ["枚方市"],
            "area_name": [f"地区{key}"],
            "pop_total": [pop_total],
            "pop_0_9": [pop_0_9],
            "pop_0_14": [pop_0_9],
            "pop_30_44": [50],
            "pop_65_plus": [30],
            "pop_age_unknown": [age_unk],
            "pop_known_age": [pop_total - age_unk],
        }
    )


def _make_hou(year: int, key: str) -> pl.DataFrame:
    return pl.DataFrame(
        {
            "raw_key": [f"27210_{key}"],
            "hh_total": [100],
            "hh_main": [100],
            "hh_detached": [70],
            "hh_apartment": [30],
        }
    )


def test_sensitivity_three_cases() -> None:
    """Verify exact bounds for increase (100->142, U 8->6), indeterminate (10->15, U 7->1), decrease (80->60, U 3->4)."""
    age20 = pl.concat(
        [
            _make_age(300, 100, 8, 2020, "001001"),
            _make_age(200, 10, 7, 2020, "001002"),
            _make_age(250, 80, 3, 2020, "001003"),
        ]
    )
    age25 = pl.concat(
        [
            _make_age(320, 142, 6, 2025, "001001"),
            _make_age(200, 15, 1, 2025, "001002"),
            _make_age(230, 60, 4, 2025, "001003"),
        ]
    )
    hou20 = pl.concat([_make_hou(2020, k) for k in ("001001", "001002", "001003")])
    hou25 = pl.concat([_make_hou(2025, k) for k in ("001001", "001002", "001003")])

    prov = ProvenanceBundle(dataset_name="test", base_year=2020, target_year=2025)
    df = build_comparison_table(age20, hou20, age25, hou25, provenance=prov).table

    rows = {r["unit_id"]: r for r in df.to_dicts()}

    # 100 -> 142 with U: 8 -> 6 => [+34, +48] => increase
    r1 = rows["27210_001001"]
    assert (r1["child_delta_min"], r1["child_delta_max"], r1["child_verdict"]) == (
        34,
        48,
        "increase",
    )

    # 10 -> 15 with U: 7 -> 1 => [-2, +6] => indeterminate
    r2 = rows["27210_001002"]
    assert (r2["child_delta_min"], r2["child_delta_max"], r2["child_verdict"]) == (
        -2,
        6,
        "indeterminate",
    )

    # 80 -> 60 with U: 3 -> 4 => [-23, -16] => decrease
    r3 = rows["27210_001003"]
    assert (r3["child_delta_min"], r3["child_delta_max"], r3["child_verdict"]) == (
        -23,
        -16,
        "decrease",
    )
