"""Tests for Union-Find suppression harmonization and cross-year L3/L4 rollup."""

from __future__ import annotations

import polars as pl

from machi.normalize.suppression import build_common_units


def _make_df(rows: list[dict]) -> pl.DataFrame:
    return pl.DataFrame(rows)


def test_union_find_merges_and_detects_scope_change() -> None:
    base = _make_df(
        [
            {
                "city_code": "27210",
                "area_code": "001001",
                "raw_key": "27210_001001",
                "hierarchy_level": 4,
                "suppression_flag": "秘匿地域",
                "suppressed_to": "001002",
                "merged_from": "",
            },
            {
                "city_code": "27210",
                "area_code": "001002",
                "raw_key": "27210_001002",
                "hierarchy_level": 4,
                "suppression_flag": "合算地域あり",
                "suppressed_to": "",
                "merged_from": "001001",
            },
            {
                "city_code": "27210",
                "area_code": "0020",
                "raw_key": "27210_0020",
                "hierarchy_level": 2,
                "suppression_flag": "",
                "suppressed_to": "",
                "merged_from": "",
            },
        ]
    )
    # In target year, 001001 is no longer suppressed (scope changed).
    target = _make_df(
        [
            {
                "city_code": "27210",
                "area_code": "001001",
                "raw_key": "27210_001001",
                "hierarchy_level": 4,
                "suppression_flag": "",
                "suppressed_to": "",
                "merged_from": "",
            },
            {
                "city_code": "27210",
                "area_code": "001002",
                "raw_key": "27210_001002",
                "hierarchy_level": 4,
                "suppression_flag": "",
                "suppressed_to": "",
                "merged_from": "",
            },
            {
                "city_code": "27210",
                "area_code": "0020",
                "raw_key": "27210_0020",
                "hierarchy_level": 2,
                "suppression_flag": "",
                "suppressed_to": "",
                "merged_from": "",
            },
        ]
    )
    map_b, map_t, audit = build_common_units(base, target)
    # Cross-year closure must unify 001001 & 001002 into one unit across both years.
    assert (
        map_b["27210_001001"]
        == map_b["27210_001002"]
        == map_t["27210_001001"]
        == map_t["27210_001002"]
    )
    assert map_b["27210_0020"] == "27210_0020"
    assert audit.merge_scope_changed_units == 1
    assert audit.unresolved_refs_base == 0
    assert audit.unresolved_refs_target == 0


def test_union_find_l3_rollup_not_flagged_unresolved() -> None:
    base = _make_df(
        [
            {
                "city_code": "27210",
                "area_code": "1380",
                "raw_key": "27210_1380",
                "hierarchy_level": 3,
                "suppression_flag": "合算地域あり",
                "suppressed_to": "",
                "merged_from": "138001;138002",
            }
        ]
    )
    target = _make_df(
        [
            {
                "city_code": "27210",
                "area_code": "138001",
                "raw_key": "27210_138001",
                "hierarchy_level": 4,
                "suppression_flag": "",
                "suppressed_to": "",
                "merged_from": "",
            },
            {
                "city_code": "27210",
                "area_code": "138002",
                "raw_key": "27210_138002",
                "hierarchy_level": 4,
                "suppression_flag": "",
                "suppressed_to": "",
                "merged_from": "",
            },
        ]
    )
    map_b, map_t, audit = build_common_units(base, target)
    assert audit.unresolved_refs_base == 0
    assert audit.unresolved_refs_target == 0
    assert map_b["27210_1380"] == map_t["27210_138001"] == map_t["27210_138002"]


def test_union_find_detects_genuinely_unresolved_reference() -> None:
    base = _make_df(
        [
            {
                "city_code": "27210",
                "area_code": "9990",
                "raw_key": "27210_9990",
                "hierarchy_level": 4,
                "suppression_flag": "秘匿地域",
                "suppressed_to": "8888",
                "merged_from": "",
            }
        ]
    )
    _, _, audit = build_common_units(base, base)
    assert audit.unresolved_refs_base == 1
    assert audit.unresolved_details[0]["ref"] == "27210_8888"
