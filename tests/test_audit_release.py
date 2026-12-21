"""Offline unit tests for scripts/audit_release.py."""

from __future__ import annotations

from pathlib import Path

import polars as pl
from scripts import audit_release as audit


def _make_row(city_code: str, unit_id: str, pop_2025: int = 110) -> dict:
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


def test_population_conservation_detects_one_person_error():
    df = pl.from_dicts([_make_row("99100", "0001")], schema=audit.EXPECTED_SCHEMA)
    assert (
        audit._check_population_conservation(df, {"99100": (100, 3, 6, 110, 4, 8)})["status"]
        == "PASS"
    )
    res = audit._check_population_conservation(df, {"99100": (100, 3, 6, 111, 4, 8)})
    assert res["status"] == "FAIL"
    assert res["mismatches"][0]["diffs"] == {"pop_total_2025": -1}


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
    import json

    md_path = Path("docs/release_audit_v0_2.md")
    if not md_path.exists():
        return
    cov = json.loads(Path("manifests/coverage.json").read_text(encoding="utf-8"))
    done_count = sum(1 for c in cov["cities"] if c["status"] == "done")
    txt = md_path.read_text(encoding="utf-8")
    for prefix in ("/Us" + "ers/", "/ho" + "me/", "C:\\" + "Users\\"):
        assert prefix not in txt
    assert (
        len([ln for ln in txt.splitlines() if ln.startswith("|") and ln[1:6].isdigit()])
        == done_count
    )


def test_audit_md_path_separates_versions():
    assert audit.audit_md_path("0.2.0") == Path("docs/release_audit_v0_2.md")
    assert audit.audit_md_path("0.3.0") == Path("docs/release_audit_v0_3.md")
    assert audit.audit_md_path("0.3.0-dev") == Path("docs/release_audit_v0_3_0_dev.md")
    assert audit.audit_md_path("0.3.0-dev") != audit.audit_md_path("0.2.0")
