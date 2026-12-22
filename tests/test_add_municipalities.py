"""Offline unit and CLI tests for scripts/add_municipalities.py."""

from __future__ import annotations

import json
from pathlib import Path

import polars as pl
import pytest
from scripts import add_municipalities as cli
from scripts import build_release as gate


def _make_row(city_code: str, city_name: str, unit_id: str, pop_2025: int = 110) -> dict:
    diff = pop_2025 - 110
    return {
        "schema_version": gate.VERSION,
        "city_code": city_code,
        "city_name": city_name,
        "ward_code": city_code,
        "unit_id": unit_id,
        "name": f"{city_name}サンプル",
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


def _setup_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, include_prev_parquet: bool = False
):
    ledger_path = tmp_path / "coverage.json"
    sources_path = tmp_path / "demo_sources.json"
    candidate_path = tmp_path / "candidate.json"
    log_dir = tmp_path / "logs"
    out_dir = tmp_path / "dist"
    raw_dir = tmp_path / "raw"
    cache_dir = tmp_path / "cache"
    out_dir.mkdir()
    raw_dir.mkdir()
    cache_dir.mkdir()

    ledger = {
        "schema_version": gate.VERSION,
        "pipeline_version": gate.PIPELINE,
        "cities": [
            {
                "city_code": "14150",
                "city_name": "相模原市",
                "status": "done",
                "exception_note": "",
                "source_ids": {
                    "city": "000040506423",
                    "selection": "000040506427",
                    "age2020": "000032163290",
                    "age2025": "000040527786",
                    "housing2020": "000032163300",
                    "housing2025": "000040527796",
                    "official": "000040528538",
                },
                "updated_at": "2026-12-19",
                "retrieved_at": "2026-12-19",
            },
            {
                "city_code": "14100",
                "city_name": "横浜市",
                "status": "queued",
                "exception_note": "",
                "source_ids": {"city": "000040506423", "selection": "000040506427"},
                "updated_at": "2026-12-19",
                "retrieved_at": None,
            },
            {
                "city_code": "34100",
                "city_name": "広島市",
                "status": "queued",
                "exception_note": "",
                "source_ids": {"city": "000040506423", "selection": "000040506427"},
                "updated_at": "2026-12-19",
                "retrieved_at": None,
            },
        ],
    }
    sources = {
        "14": {
            "age2020": ["000032163290", "aaa"],
            "age2025": ["000040527786", "bbb"],
            "housing2020": ["000032163300", "ccc"],
            "housing2025": ["000040527796", "ddd"],
            "official": ["000040528538", "eee"],
        },
        "city": ["000040506423", "citysha"],
        "tables": {},
        "retrieved_at": {
            "000032163290": "2026-12-19",
            "000032163300": "2026-12-19",
            "000040506423": "2026-12-19",
            "000040506427": "2026-12-19",
            "000040527786": "2026-12-19",
            "000040527796": "2026-12-19",
            "000040528538": "2026-12-19",
        },
    }
    ledger_path.write_text(
        json.dumps(ledger, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    sources_path.write_text(
        json.dumps(sources, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    # Minimal demo files for pages_gate and selection_manifest check
    demo_dir = tmp_path / "demo"
    (demo_dir / "data").mkdir(parents=True)
    (demo_dir / "index.html").write_text("<html></html>", encoding="utf-8")
    selection = {
        "url": "https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040506427&fileKind=0",
        "cities": [
            {
                "code": "14150",
                "name": "相模原市",
                "population": 100,
                "unknown": 3,
                "selected": True,
            },
            {"code": "14100", "name": "横浜市", "population": 100, "unknown": 3, "selected": False},
            {"code": "34100", "name": "広島市", "population": 100, "unknown": 3, "selected": False},
        ],
    }
    (demo_dir / "data" / "selection_manifest.json").write_text(
        json.dumps(selection, ensure_ascii=False), encoding="utf-8"
    )

    if include_prev_parquet:
        prev_df = pl.from_dicts([_make_row("14150", "相模原市", "0001")], schema=gate.SCHEMA)
        prev_df.write_parquet(out_dir / gate.FILES[0])

    monkeypatch.setattr(cli, "LEDGER_PATH", ledger_path)
    monkeypatch.setattr(cli, "SOURCES_PATH", sources_path)
    monkeypatch.setattr(cli, "CANDIDATE_PATH", candidate_path)
    monkeypatch.setattr(cli, "LOG_DIR", log_dir)
    monkeypatch.setattr(cli, "RAW_DIR", raw_dir)
    monkeypatch.setattr(cli, "CACHE_DIR", cache_dir)
    monkeypatch.setattr(cli, "BASELINE_V020_PARQUET", tmp_path / "no_baseline.parquet")
    monkeypatch.setattr(cli, "DATA", demo_dir / "data")
    monkeypatch.setattr(cli, "select", lambda: selection)
    monkeypatch.setattr(
        cli,
        "_load_city_totals",
        lambda pins: {"14150": (100, 110), "14100": (100, 110), "34100": (100, 110)},
    )
    monkeypatch.setattr(gate, "OUT", out_dir)
    monkeypatch.setattr(gate, "LEDGER", ledger_path)

    def fake_resolve(pref_code, pins, log_lines):
        if pref_code == "14":
            return (
                {},
                dict(pins["14"]),
                {sid: "2026-12-19" for sid, _ in pins["14"].values()},
                False,
            )
        new_map = {
            "age2020": ["000032163600", "h1"],
            "age2025": ["000040528110", "h2"],
            "housing2020": ["000032163610", "h3"],
            "housing2025": ["000040528120", "h4"],
            "official": ["000040528860", "h5"],
        }
        dates = {sid: "2026-12-20" for sid, _ in new_map.values()}
        return {}, new_map, dates, True

    def fake_regenerate(entries):
        rows = [_make_row(e["city_code"], e["city_name"], "0001") for e in entries]
        df = pl.from_dicts(rows, schema=gate.SCHEMA)
        expected = {
            e["city_code"]: (100, 3, 6, 10, 60, 20, 27, 12, 110, 4, 8, 11, 65, 22, 30, 14)
            for e in entries
        }
        return df, expected

    monkeypatch.setattr(cli, "_resolve_prefecture_assets", fake_resolve)
    monkeypatch.setattr(
        cli, "_verify_municipality", lambda city, files, totals, log_lines: ({}, {}, "", [])
    )
    monkeypatch.setattr(gate, "regenerate", fake_regenerate)
    monkeypatch.setattr(gate, "package", lambda folder, df, expected, entries: None)
    monkeypatch.setattr(
        gate,
        "main",
        lambda candidate=None: print(f"Built {len(gate.done(cli._read_json(ledger_path)))} cities"),
    )

    return ledger_path, sources_path, log_dir, out_dir


def test_status_reads_ledger_only(tmp_path, monkeypatch, capsys):
    ledger_path, sources_path, log_dir, _ = _setup_env(tmp_path, monkeypatch)
    monkeypatch.setattr(
        cli, "_resolve_prefecture_assets", lambda *a, **k: pytest.fail("must not fetch")
    )
    monkeypatch.setattr(gate, "regenerate", lambda *a, **k: pytest.fail("must not regenerate"))

    rc = cli.main(["--status"])
    out = capsys.readouterr().out.strip().splitlines()
    assert rc == 0
    assert len(out) <= 10
    assert out[0] == "STATUS"
    assert "1/3" in out[1]
    assert "横浜市 (14100)" in out[2]
    assert not log_dir.exists()
    assert sources_path.exists()
    assert ledger_path.exists()


def test_dry_run_preserves_manifests(tmp_path, monkeypatch, capsys):
    ledger_path, sources_path, log_dir, _ = _setup_env(
        tmp_path, monkeypatch, include_prev_parquet=True
    )
    orig_ledger = ledger_path.read_bytes()
    orig_sources = sources_path.read_bytes()

    rc = cli.main(["--dry-run", "--next", "1"])
    out = capsys.readouterr().out.strip().splitlines()
    assert rc == 0
    assert len(out) <= 10
    assert out[0] == "DRY_RUN_PASS"
    assert "横浜市 (14100)" in out[1]
    assert "1/3 -> 2/3" in out[2]
    assert "広島市 (34100)" in out[4]
    assert ledger_path.read_bytes() == orig_ledger
    assert sources_path.read_bytes() == orig_sources
    logs = list(log_dir.glob("add_*.log"))
    assert len(logs) == 1


def test_next_two_updates_ledger_and_pins_new_pref(tmp_path, monkeypatch, capsys):
    ledger_path, sources_path, log_dir, _ = _setup_env(
        tmp_path, monkeypatch, include_prev_parquet=True
    )

    rc = cli.main(["--next", "2"])
    out = capsys.readouterr().out.strip().splitlines()
    assert rc == 0
    assert len(out) <= 10
    assert out[0] == "SUCCESS"
    assert "3/3" in out[2]
    assert "Next: none" in out[4]

    updated_ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
    assert all(c["status"] == "done" for c in updated_ledger["cities"])
    updated_sources = json.loads(sources_path.read_text(encoding="utf-8"))
    assert "34" in updated_sources
    assert updated_sources["retrieved_at"]["000040528860"] == "2026-12-20"
    assert len(list(log_dir.glob("add_*.log"))) == 1


def test_unhandled_reorganization_stops_and_preserves_state(tmp_path, monkeypatch, capsys):
    ledger_path, sources_path, log_dir, _ = _setup_env(tmp_path, monkeypatch)
    orig_ledger = ledger_path.read_bytes()
    orig_sources = sources_path.read_bytes()

    def raise_reorg(city, files, totals, log_lines):
        raise cli.UnhandledMunicipalityError(
            "横浜市 (14100): administrative ward reorganization detected"
        )

    monkeypatch.setattr(cli, "_verify_municipality", raise_reorg)
    rc = cli.main(["--next", "1"])
    out = capsys.readouterr().out.strip().splitlines()
    assert rc == 1
    assert len(out) <= 6
    assert out[0] == "ERROR"
    assert "横浜市 (14100)" in out[1]
    assert "reorganization" in out[2]
    assert ledger_path.read_bytes() == orig_ledger
    assert sources_path.read_bytes() == orig_sources
    assert len(list(log_dir.glob("add_*.log"))) == 1


def test_quality_gate_failure_preserves_state(tmp_path, monkeypatch, capsys):
    ledger_path, sources_path, log_dir, _ = _setup_env(tmp_path, monkeypatch)
    orig_ledger = ledger_path.read_bytes()
    orig_sources = sources_path.read_bytes()

    def fail_gate(entries):
        raise ValueError("city conservation failure")

    monkeypatch.setattr(gate, "regenerate", fail_gate)
    rc = cli.main(["--next", "2"])
    out = capsys.readouterr().out.strip().splitlines()
    assert rc == 1
    assert out[0] == "ERROR"
    assert "city conservation failure" in out[2]
    assert ledger_path.read_bytes() == orig_ledger
    assert sources_path.read_bytes() == orig_sources
    assert len(list(log_dir.glob("add_*.log"))) == 1


def test_drift_failure_preserves_state(tmp_path, monkeypatch, capsys):
    ledger_path, sources_path, log_dir, out_dir = _setup_env(
        tmp_path, monkeypatch, include_prev_parquet=True
    )
    orig_ledger = ledger_path.read_bytes()
    orig_sources = sources_path.read_bytes()
    orig_parquet = (out_dir / gate.FILES[0]).read_bytes()

    def drifted_regenerate(entries):
        rows = [
            _make_row(
                e["city_code"],
                e["city_name"],
                "0001",
                pop_2025=999 if e["city_code"] == "14150" else 110,
            )
            for e in entries
        ]
        df = pl.from_dicts(rows, schema=gate.SCHEMA)
        expected = {
            e["city_code"]: (100, 3, 6, 999 if e["city_code"] == "14150" else 110, 4, 8)
            for e in entries
        }
        return df, expected

    monkeypatch.setattr(gate, "regenerate", drifted_regenerate)
    rc = cli.main(["--next", "1"])
    out = capsys.readouterr().out.strip().splitlines()
    assert rc == 1
    assert "Existing municipality rows changed" in out[2]
    assert ledger_path.read_bytes() == orig_ledger
    assert sources_path.read_bytes() == orig_sources
    assert (out_dir / gate.FILES[0]).read_bytes() == orig_parquet
    assert len(list(log_dir.glob("add_*.log"))) == 1


@pytest.mark.parametrize(
    "argv",
    [
        [],
        ["--next", "0"],
        ["--dry-run"],
        ["--status", "--next", "1"],
    ],
)
def test_invalid_cli_args(argv):
    with pytest.raises(SystemExit) as exc:
        cli.main(argv)
    assert exc.value.code != 0


def test_runbook_line_limit():
    lines = Path("RUNBOOK.md").read_text(encoding="utf-8").splitlines()
    assert 1 <= len(lines) <= 40


def _make_age_df(
    *,
    city_code: str = "99101",
    raw_key: str = "99101_0001",
    hierarchy_level: int = 2,
    suppression_flag: str = "",
    pop_total: int = 100,
    pop_age_unknown: int = 10,
    pop_0_9: int = 5,
    band_override: dict[str, int] | None = None,
) -> pl.DataFrame:
    row: dict[str, object] = {
        "city_code": city_code,
        "raw_key": raw_key,
        "hierarchy_level": hierarchy_level,
        "suppression_flag": suppression_flag,
        "suppressed_to": "",
        "merged_from": "",
        "pop_total": pop_total,
        "pop_age_unknown": pop_age_unknown,
        "pop_known_age": pop_total - pop_age_unknown,
        "pop_0_9": pop_0_9,
    }
    for col in cli.AGE_BAND_COLS:
        row[col] = 0
    row["pop_0_4"] = pop_0_9
    row["pop_15_19"] = pop_total - pop_age_unknown - pop_0_9
    if band_override:
        row.update(band_override)
    return pl.DataFrame([row])


def test_official_imputed_allows_consistent_residual_unknown():
    raw_areas = _make_age_df(pop_total=100, pop_age_unknown=10, pop_0_9=5)
    raw_totals = _make_age_df(
        raw_key="99101_-", hierarchy_level=1, pop_total=100, pop_age_unknown=10, pop_0_9=5
    )
    off_areas = _make_age_df(pop_total=100, pop_age_unknown=2, pop_0_9=6)
    off_totals = _make_age_df(
        raw_key="99101_-", hierarchy_level=1, pop_total=100, pop_age_unknown=2, pop_0_9=6
    )
    logs: list[str] = []
    residual_unknown, residual_areas = cli._verify_official_imputed_table(
        "例市", "99100", raw_areas, raw_totals, off_areas, off_totals, logs
    )
    assert (residual_unknown, residual_areas) == (2, 1)
    assert logs == ["[official] 例市 (99100): raw_unknown=10 residual_unknown=2 residual_areas=1"]


def test_official_imputed_rejects_total_mismatch():
    raw_areas = _make_age_df(pop_total=100, pop_age_unknown=10, pop_0_9=5)
    raw_totals = _make_age_df(
        raw_key="99101_-", hierarchy_level=1, pop_total=100, pop_age_unknown=10, pop_0_9=5
    )
    off_areas = _make_age_df(pop_total=99, pop_age_unknown=2, pop_0_9=6)
    off_totals = _make_age_df(
        raw_key="99101_-", hierarchy_level=1, pop_total=99, pop_age_unknown=2, pop_0_9=6
    )
    with pytest.raises(ValueError, match="ward population mismatch"):
        cli._verify_official_imputed_table(
            "例市", "99100", raw_areas, raw_totals, off_areas, off_totals, []
        )


def test_official_imputed_rejects_age_band_sum_mismatch():
    raw_areas = _make_age_df(pop_total=100, pop_age_unknown=10, pop_0_9=5)
    raw_totals = _make_age_df(
        raw_key="99101_-", hierarchy_level=1, pop_total=100, pop_age_unknown=10, pop_0_9=5
    )
    off_areas = _make_age_df(
        pop_total=100, pop_age_unknown=2, pop_0_9=6, band_override={"pop_20_24": 1}
    )
    off_totals = _make_age_df(
        raw_key="99101_-", hierarchy_level=1, pop_total=100, pop_age_unknown=2, pop_0_9=6
    )
    with pytest.raises(ValueError, match="age band sum mismatch"):
        cli._verify_official_imputed_table(
            "例市", "99100", raw_areas, raw_totals, off_areas, off_totals, []
        )


@pytest.mark.parametrize("bad_unknown", [11, -1])
def test_official_imputed_rejects_unknown_exceeding_raw_or_negative(bad_unknown):
    raw_areas = _make_age_df(pop_total=100, pop_age_unknown=10, pop_0_9=5)
    raw_totals = _make_age_df(
        raw_key="99101_-", hierarchy_level=1, pop_total=100, pop_age_unknown=10, pop_0_9=5
    )
    off_areas = _make_age_df(pop_total=100, pop_age_unknown=bad_unknown, pop_0_9=5)
    off_totals = _make_age_df(
        raw_key="99101_-", hierarchy_level=1, pop_total=100, pop_age_unknown=bad_unknown, pop_0_9=5
    )
    with pytest.raises(ValueError):
        cli._verify_official_imputed_table(
            "例市", "99100", raw_areas, raw_totals, off_areas, off_totals, []
        )


@pytest.mark.parametrize("bad_child", [4, 14])
def test_official_imputed_rejects_child_increase_exceeding_resolved_unknown(bad_child):
    raw_areas = _make_age_df(pop_total=100, pop_age_unknown=10, pop_0_9=5)
    raw_totals = _make_age_df(
        raw_key="99101_-", hierarchy_level=1, pop_total=100, pop_age_unknown=10, pop_0_9=5
    )
    off_areas = _make_age_df(pop_total=100, pop_age_unknown=2, pop_0_9=bad_child)
    off_totals = _make_age_df(
        raw_key="99101_-", hierarchy_level=1, pop_total=100, pop_age_unknown=2, pop_0_9=bad_child
    )
    with pytest.raises(ValueError, match="0-9 count outside resolved unknown bounds"):
        cli._verify_official_imputed_table(
            "例市", "99100", raw_areas, raw_totals, off_areas, off_totals, []
        )


def test_official_imputed_rejects_ward_residual_sum_mismatch():
    raw_areas = _make_age_df(pop_total=100, pop_age_unknown=10, pop_0_9=5)
    raw_totals = _make_age_df(
        raw_key="99101_-", hierarchy_level=1, pop_total=100, pop_age_unknown=10, pop_0_9=5
    )
    off_areas = _make_age_df(pop_total=100, pop_age_unknown=2, pop_0_9=6)
    off_totals = _make_age_df(
        raw_key="99101_-", hierarchy_level=1, pop_total=100, pop_age_unknown=3, pop_0_9=6
    )
    with pytest.raises(ValueError, match="atomic sum mismatch"):
        cli._verify_official_imputed_table(
            "例市", "99100", raw_areas, raw_totals, off_areas, off_totals, []
        )


def test_ward_adjustment_zero_sum_allows_excluded_wards_with_evidence():
    wards = {"99101": "例市甲区", "99102": "例市乙区", "99103": "例市丙区"}
    raw_pops = {"99101": 100, "99102": 200, "99103": 300}
    totals = {"99100": (600, 590), "99101": (100, 95), "99102": (207, 200), "99103": (293, 295)}
    note, evidence = cli._resolve_ward_adjustment_exception(
        "例市", "99100", wards, wards, ["99101"], False, raw_pops, totals
    )
    assert "乙区" in note and "丙区" in note
    assert "差合計0" in note and "600人一致" in note
    assert len(evidence) == 5
    assert {e["source"] for e in evidence} == {"age2020", "city"}


def test_ward_adjustment_nonzero_sum_or_city_mismatch_stops():
    wards = {"99101": "例市甲区", "99102": "例市乙区"}
    raw_pops = {"99101": 100, "99102": 200}
    totals = {"99100": (304, 300), "99101": (100, 95), "99102": (204, 205)}
    with pytest.raises(cli.UnhandledMunicipalityError, match="city_diff=4"):
        cli._resolve_ward_adjustment_exception(
            "例市", "99100", wards, wards, ["99101"], False, raw_pops, totals
        )


def test_ward_adjustment_reorganization_still_stops():
    wards_2020 = {"99101": "例市甲区", "99102": "例市乙区"}
    wards_2025 = {"99101": "例市甲区", "99103": "例市新区"}
    raw_pops = {"99101": 100, "99102": 200}
    totals = {"99100": (300, 300), "99101": (100, 100), "99102": (200, 200)}
    with pytest.raises(cli.UnhandledMunicipalityError, match="reorganization"):
        cli._resolve_ward_adjustment_exception(
            "例市", "99100", wards_2020, wards_2025, ["99101"], True, raw_pops, totals
        )


def test_ward_adjustment_all_wards_mismatched_stops():
    wards = {"99101": "例市甲区", "99102": "例市乙区"}
    raw_pops = {"99101": 100, "99102": 200}
    totals = {"99100": (300, 300), "99101": (105, 100), "99102": (195, 200)}
    with pytest.raises(cli.UnhandledMunicipalityError, match="2020 adjusted population mismatch"):
        cli._resolve_ward_adjustment_exception(
            "例市", "99100", wards, wards, [], False, raw_pops, totals
        )


def test_next_records_exception_note_and_evidence_on_excluded_wards(tmp_path, monkeypatch, capsys):
    ledger_path, sources_path, log_dir, _ = _setup_env(
        tmp_path, monkeypatch, include_prev_parquet=True
    )
    sample_note = "乙区・丙区は2020年組替人口に差（差合計0、市計600人一致）があり両年を別行で収録。"
    sample_evidence = [{"label": "市計600人", "source": "city"}]
    monkeypatch.setattr(
        cli,
        "_verify_municipality",
        lambda city, files, totals, log_lines: ({}, {}, sample_note, sample_evidence),
    )
    rc = cli.main(["--next", "1"])
    out = capsys.readouterr().out.strip().splitlines()
    assert rc == 0
    assert out[0] == "SUCCESS"
    updated_ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
    yokohama = next(c for c in updated_ledger["cities"] if c["city_code"] == "14100")
    assert yokohama["exception_note"] == sample_note
    assert yokohama["evidence"] == sample_evidence
    assert len(list(log_dir.glob("add_*.log"))) == 1

    # Verify excluded single-year rows cannot carry comparison verdicts in release gate.
    bad_row = _make_row("14100", "横浜市", "2025:14102_0001")
    bad_row.update(
        status="only_2025",
        ward_excluded=True,
        exception_note=sample_note,
        **{f"{m}_2020": None for m in gate.METRICS},
    )
    bad_df = pl.from_dicts([bad_row], schema=gate.SCHEMA)
    with pytest.raises(ValueError, match="excluded comparison"):
        gate.validate(bad_df, {"14100": (0, 0, 0, 0, 0, 0, 0, 0, 110, 4, 8, 11, 65, 22, 30, 14)})


def test_coverage_ledger_contains_sorted_core_cities():
    cov = json.loads(Path("manifests/coverage.json").read_text(encoding="utf-8"))
    src = cov["municipality_sources"]["core"]
    assert src["as_of"] == "2023-04-01"
    assert src["url"].startswith("https://www.soumu.go.jp/")
    assert len(src["sha256"]) == 64
    cities = cov["cities"]
    codes = [c["city_code"] for c in cities]
    assert len(codes) == len(set(codes))
    designated = [c for c in cities if c["municipality_type"] == "designated"]
    core = [c for c in cities if c["municipality_type"] == "core"]
    assert designated and all(c["status"] == "done" for c in designated)
    assert core and [c["city_code"] for c in core] == sorted(c["city_code"] for c in core)


def test_core_city_add_without_selection_manifest(tmp_path, monkeypatch, capsys):
    ledger_path, sources_path, log_dir, _ = _setup_env(
        tmp_path, monkeypatch, include_prev_parquet=True
    )
    ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
    ledger["cities"][0]["municipality_type"] = "designated"
    ledger["cities"] = [
        ledger["cities"][0],
        {
            "city_code": "01202",
            "city_name": "函館市",
            "municipality_type": "core",
            "status": "queued",
            "exception_note": "",
            "source_ids": {"city": "000040506423"},
            "updated_at": "2026-12-21",
            "retrieved_at": None,
        },
    ]
    ledger_path.write_text(
        json.dumps(ledger, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    sources = json.loads(sources_path.read_text(encoding="utf-8"))
    sources["01"] = {
        "age2020": ["000032163095", "a1"],
        "age2025": ["000040527578", "a2"],
        "housing2020": ["000032163105", "a3"],
        "housing2025": ["000040527588", "a4"],
        "official": ["000040528330", "a5"],
    }
    for sid in ("000032163095", "000040527578", "000032163105", "000040527588", "000040528330"):
        sources["retrieved_at"][sid] = "2026-12-19"
    sources_path.write_text(
        json.dumps(sources, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    monkeypatch.setattr(
        cli, "_load_city_totals", lambda pins: {"14150": (100, 110), "01202": (100, 110)}
    )
    monkeypatch.setattr(
        cli,
        "_resolve_prefecture_assets",
        lambda pref, pins, logs: (
            {},
            dict(pins["01"]),
            {s: "2026-12-19" for s, _ in pins["01"].values()},
            False,
        ),
    )
    monkeypatch.setattr(cli, "BASELINE_V020_PARQUET", tmp_path / "no_baseline.parquet")

    rc = cli.main(["--next", "1"])
    out = capsys.readouterr().out.strip().splitlines()
    assert rc == 0
    assert out[0] == "SUCCESS"
    assert "函館市 (01202)" in out[1]
    updated = json.loads(ledger_path.read_text(encoding="utf-8"))
    core_row = next(c for c in updated["cities"] if c["city_code"] == "01202")
    assert core_row["status"] == "done"
    assert "selection" not in core_row["source_ids"]
    assert core_row["source_ids"]["city"] == "000040506423"
    assert len(list(log_dir.glob("add_*.log"))) == 1


def test_core_city_2020_mismatch_stops(monkeypatch):
    def fake_build_inputs(city, files, totals):
        detail = {
            "wards_2020": {"01202": "函館市"},
            "wards_2025": {"01202": "函館市"},
            "comparable_wards": [],
        }
        return {"reorganized": False, "excluded": ["函館市"]}, detail, None, [], []

    monkeypatch.setattr(cli, "build_inputs", fake_build_inputs)
    with pytest.raises(cli.UnhandledMunicipalityError, match="2020 adjusted population mismatch"):
        cli._verify_municipality(
            {"code": "01202", "name": "函館市", "municipality_type": "core"},
            {},
            {"01202": (105, 110)},
            [],
        )


def test_official_imputed_allows_suppression_granularity_diff_with_same_all_keys():
    raw_areas = _make_age_df(
        raw_key="05201_1240",
        hierarchy_level=3,
        suppression_flag="合算地域あり",
        pop_total=54,
        pop_age_unknown=1,
        pop_0_9=3,
    )
    raw_totals = _make_age_df(
        city_code="05201",
        raw_key="05201_-",
        hierarchy_level=1,
        pop_total=54,
        pop_age_unknown=1,
        pop_0_9=3,
    )
    off_areas = pl.concat(
        [
            _make_age_df(
                city_code="99101",
                raw_key="05201_124003",
                hierarchy_level=4,
                suppression_flag="合算地域あり",
                pop_total=17,
                pop_age_unknown=0,
                pop_0_9=1,
            ),
            _make_age_df(
                city_code="99101",
                raw_key="05201_124004",
                hierarchy_level=4,
                suppression_flag="合算地域あり",
                pop_total=37,
                pop_age_unknown=0,
                pop_0_9=2,
            ),
        ]
    )
    off_totals = _make_age_df(
        city_code="05201",
        raw_key="05201_-",
        hierarchy_level=1,
        pop_total=54,
        pop_age_unknown=0,
        pop_0_9=3,
    )
    raw_areas = raw_areas.with_columns(pl.lit("05201").alias("city_code"))
    off_areas = off_areas.with_columns(pl.lit("05201").alias("city_code"))
    all_keys = {"05201_1240", "05201_124003", "05201_124004"}
    logs: list[str] = []
    res_u, res_a = cli._verify_official_imputed_table(
        "秋田市",
        "05201",
        raw_areas,
        raw_totals,
        off_areas,
        off_totals,
        logs,
        raw_all_keys=all_keys,
        off_all_keys=all_keys,
    )
    assert (res_u, res_a) == (0, 0)
    assert "leaf_diffs=3" in logs[0]


def test_official_imputed_rejects_all_row_key_mismatch():
    raw_areas = _make_age_df(pop_total=100, pop_age_unknown=10, pop_0_9=5)
    raw_totals = _make_age_df(
        raw_key="99101_-", hierarchy_level=1, pop_total=100, pop_age_unknown=10, pop_0_9=5
    )
    off_areas = _make_age_df(pop_total=100, pop_age_unknown=0, pop_0_9=6)
    off_totals = _make_age_df(
        raw_key="99101_-", hierarchy_level=1, pop_total=100, pop_age_unknown=0, pop_0_9=6
    )
    with pytest.raises(ValueError, match="all-row raw_key set mismatch"):
        cli._verify_official_imputed_table(
            "例市",
            "99100",
            raw_areas,
            raw_totals,
            off_areas,
            off_totals,
            [],
            raw_all_keys={"99101_0001"},
            off_all_keys={"99101_0002"},
        )
