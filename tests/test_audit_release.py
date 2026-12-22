"""Offline unit tests for scripts/audit_release.py."""

from __future__ import annotations

from pathlib import Path

import polars as pl
from scripts import audit_release as audit


def _make_row(city_code: str, unit_id: str, pop_2025: int = 110) -> dict:
    diff = pop_2025 - 110
    return {
        "schema_version": audit.VERSION,
        "city_code": city_code,
        "city_name": "例市",
        "ward_code": city_code,
        "unit_id": unit_id,
        "name": "例区",
        "status": "standalone",
        "reorganized": False,
        "ward_excluded": False,
        "exception_note": None,
        "pop_total_2020": 100,
        "pop_age_unknown_2020": 3,
        "pop_0_9_2020": 6,
        "pop_total_2025": pop_2025,
        "pop_age_unknown_2025": 4,
        "pop_0_9_2025": 8,
        "raw_delta": 2,
        "tipping_share": 2 / 3,
        "states": "0" * 41,
        "pop_0_14_2020": 10,
        "pop_0_14_2025": 11,
        "child014_delta": 1,
        "child014_tipping_share": 1 / 3,
        "pop_15_64_2020": 60,
        "pop_15_64_2025": 65 + diff,
        "working_delta": 5 + diff,
        "working_tipping_share": (5 + diff) / 3,
        "pop_30_44_2020": 20,
        "pop_30_44_2025": 22,
        "adult_delta": 2,
        "adult_tipping_share": 2 / 3,
        "pop_65_plus_2020": 27,
        "pop_65_plus_2025": 30,
        "elderly_delta": 3,
        "elderly_tipping_share": 1.0,
        "pop_75_plus_2020": 12,
        "pop_75_plus_2025": 14,
        "elderly75_delta": 2,
        "elderly75_tipping_share": 2 / 3,
    }


def _make_rec(
    raw_key: str,
    *,
    lvl: int = 2,
    pop_total: int = 100,
    pop_unk: int = 10,
    pop_0_9: int = 5,
    band_sum: int | None = None,
) -> dict:
    return {
        "city_code": "99101",
        "area_code": "-" if lvl == 1 else "0001",
        "raw_key": raw_key,
        "hierarchy_level": lvl,
        "suppression_flag": "",
        "suppressed_to": "",
        "merged_from": "",
        "municipality": "例市甲区",
        "pop_total": pop_total,
        "pop_age_unknown": pop_unk,
        "pop_0_9": pop_0_9,
        "pop_0_14": pop_0_9,
        "pop_15_64": pop_total - pop_unk - pop_0_9,
        "pop_30_44": 0,
        "pop_65_plus": 0,
        "pop_75_plus": 0,
        "pop_known_age": pop_total - pop_unk,
        "band_sum": pop_total - pop_unk if band_sum is None else band_sum,
        "has_negative_band": False,
    }


def test_initial_10_unverified_when_baseline_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(audit, "BASELINE_DEFAULT", tmp_path / "missing.parquet")
    monkeypatch.setattr(audit, "CACHE_SHA_PATH", tmp_path / "missing.sha256")
    df = pl.from_dicts([_make_row("22100", "0001")], schema=audit.EXPECTED_SCHEMA)
    res = audit._audit_initial_10_immutability(df, {"22100"}, None)
    assert res["status"] == "UNVERIFIED"
    assert res["unverified_count"] == 1


def test_initial_10_pass_and_fail_against_baseline(tmp_path, monkeypatch):
    baseline = tmp_path / "base.parquet"
    monkeypatch.setattr(audit, "CACHE_SHA_PATH", tmp_path / "missing.sha256")
    df = pl.from_dicts([_make_row("22100", "0001")], schema=audit.EXPECTED_SCHEMA)
    df.write_parquet(baseline)
    assert audit._audit_initial_10_immutability(df, {"22100"}, baseline)["status"] == "PASS"

    mutated_val = pl.from_dicts(
        [_make_row("22100", "0001", pop_2025=111)], schema=audit.EXPECTED_SCHEMA
    )
    assert (
        audit._audit_initial_10_immutability(mutated_val, {"22100"}, baseline)["status"] == "FAIL"
    )

    mutated_verdict = df.with_columns(pl.lit("1" * 41).alias("states"))
    assert (
        audit._audit_initial_10_immutability(mutated_verdict, {"22100"}, baseline)["status"]
        == "FAIL"
    )

    mutated_count = pl.concat(
        [df, pl.from_dicts([_make_row("22100", "0002")], schema=audit.EXPECTED_SCHEMA)]
    )
    assert (
        audit._audit_initial_10_immutability(mutated_count, {"22100"}, baseline)["status"] == "FAIL"
    )


def test_cross_schema_baseline_immutability(tmp_path, monkeypatch):
    monkeypatch.setattr(audit, "CACHE_SHA_PATH", tmp_path / "missing.sha256")
    curr = pl.from_dicts([_make_row("22100", "0001")], schema=audit.EXPECTED_SCHEMA)
    base_19 = curr.select(list(audit.LEGACY_19_SCHEMA)).with_columns(
        pl.lit("0.1.0").alias("schema_version")
    )
    baseline = tmp_path / "v030.parquet"
    base_19.write_parquet(baseline)
    res = audit._audit_initial_10_immutability(curr, {"22100"}, baseline)
    assert res["status"] == "PASS"
    assert res["baseline_columns"] == 19
    assert res["current_columns"] == 39
    assert res["schema_version_transition"] == "0.1.0 -> 0.2.0"
    assert res["existing_col_mismatches"] == 0

    mutated = curr.with_columns(pl.lit("改変").alias("name"))
    assert audit._audit_initial_10_immutability(mutated, {"22100"}, baseline)["status"] == "FAIL"
    mutated_null = curr.with_columns(pl.lit("note").alias("exception_note"))
    assert (
        audit._audit_initial_10_immutability(mutated_null, {"22100"}, baseline)["status"] == "FAIL"
    )
    mutated_dtype = curr.with_columns(pl.col("pop_0_9_2020").cast(pl.Float64))
    assert (
        audit._audit_initial_10_immutability(mutated_dtype, {"22100"}, baseline)["status"] == "FAIL"
    )
    mutated_tail = curr.drop("elderly75_tipping_share")
    assert (
        audit._audit_initial_10_immutability(mutated_tail, {"22100"}, baseline)["status"] == "FAIL"
    )


def test_population_conservation_detects_one_person_error():
    df = pl.from_dicts([_make_row("99100", "0001")], schema=audit.EXPECTED_SCHEMA)
    ok_exp = (100, 3, 6, 10, 60, 20, 27, 12, 110, 4, 8, 11, 65, 22, 30, 14)
    assert audit._check_population_conservation(df, {"99100": ok_exp})["status"] == "PASS"
    bad_tot = (100, 3, 6, 10, 60, 20, 27, 12, 111, 4, 8, 11, 65, 22, 30, 14)
    res = audit._check_population_conservation(df, {"99100": bad_tot})
    assert res["status"] == "FAIL"
    assert res["mismatches"][0]["diffs"] == {"pop_total_2025": -1}
    bad_cohort = (100, 3, 6, 10, 60, 20, 27, 12, 110, 4, 8, 11, 65, 22, 31, 14)
    res2 = audit._check_population_conservation(df, {"99100": bad_cohort})
    assert res2["status"] == "FAIL"
    assert res2["mismatches"][0]["diffs"] == {"pop_65_plus_2025": -1}


def test_residual_unknown_consistency_and_5pct_recalc():
    raw_w = {"99101": _make_rec("99101_-", lvl=1, pop_total=100, pop_unk=20, pop_0_9=5)}
    raw_a = {"99101": [_make_rec("99101_0001", pop_total=100, pop_unk=20, pop_0_9=5)]}
    off_w = {"99101": _make_rec("99101_-", lvl=1, pop_total=100, pop_unk=4, pop_0_9=7)}
    off_a = {"99101": [_make_rec("99101_0001", pop_total=100, pop_unk=4, pop_0_9=7)]}
    ok = audit._check_residual_unknown_city(raw_w, raw_a, off_w, off_a)
    assert not ok["errors"]
    assert ok["residual_unknown"] == 4
    assert ok["residual_areas"] == 1
    assert (ok["exc_5pct_num"], ok["exc_5pct_denom"], ok["exc_5pct_pct"]) == (1, 1, 100.0)
    assert (ok["residual_in_5pct_denom"], ok["residual_in_5pct_num"]) == (1, 1)

    # Zeroing unknown without reconciling age-band sum must fail.
    bad_off_w = {
        "99101": _make_rec("99101_-", lvl=1, pop_total=100, pop_unk=0, pop_0_9=7, band_sum=96)
    }
    bad_off_a = {
        "99101": [_make_rec("99101_0001", pop_total=100, pop_unk=0, pop_0_9=7, band_sum=96)]
    }
    bad = audit._check_residual_unknown_city(raw_w, raw_a, bad_off_w, bad_off_a)
    assert bad["errors"]


def test_audit_markdown_has_no_absolute_paths():
    import re

    md_path = Path("docs/release_audit_v0_2.md")
    if not md_path.exists():
        return
    txt = md_path.read_text(encoding="utf-8")
    for prefix in ("/Us" + "ers/", "/ho" + "me/", "C:\\" + "Users\\"):
        assert prefix not in txt
    m = re.search(r"収録市数:\s*(\d+)市", txt)
    assert m is not None
    expected_count = int(m.group(1))
    assert (
        len([ln for ln in txt.splitlines() if ln.startswith("|") and ln[1:6].isdigit()])
        == expected_count
    )


def test_audit_md_path_separates_versions():
    assert audit.audit_md_path("0.2.0") == Path("docs/release_audit_v0_2.md")
    assert audit.audit_md_path("0.3.0") == Path("docs/release_audit_v0_3.md")
    assert audit.audit_md_path("0.3.0-dev") == Path("docs/release_audit_v0_3_0_dev.md")
    assert audit.audit_md_path("0.3.0-dev") != audit.audit_md_path("0.2.0")
