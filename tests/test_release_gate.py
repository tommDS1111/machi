"""The same release checks run on synthetic rows and on the local distribution."""

import gzip
from pathlib import Path

import polars as pl
import pytest
from scripts import build_release as gate


def test_ledger_and_pages():
    ledger = gate.read(gate.LEDGER)
    selected = gate.done(ledger)
    selection = gate.read(gate.DATA / "selection_manifest.json")["cities"]
    assert {c["code"] for c in selection} <= {r["city_code"] for r in ledger["cities"]}
    assert {c["code"] for c in selection if c["selected"]} <= {r["city_code"] for r in selected}
    assert all(c["status"] == "done" for c in selected)
    assert len(selected) == sum(r["status"] == "done" for r in ledger["cities"])
    gate.pages_gate((gate.DATA.parent / "index.html").read_text())
    with pytest.raises(ValueError, match="root-absolute"):
        gate.pages_gate('fetch("/demo/data/index.json")')
    with pytest.raises(ValueError, match="version"):
        gate.done(dict(ledger, schema_version="9.9.9"))


@pytest.fixture
def sample():
    entries = gate.done(gate.read(gate.LEDGER))[:2]
    rows = []
    expected = {}
    for i, r in enumerate(entries):
        code = r["city_code"]
        values = (
            100 + i,
            3,
            6,
            10,
            60 + i,
            20,
            27,
            12,
            110 + i,
            4,
            8,
            11,
            65 + i,
            22,
            30,
            14,
        )
        expected[code] = values
        rows.append(
            dict(
                schema_version=gate.VERSION,
                city_code=code,
                city_name=r["city_name"],
                ward_code=code,
                unit_id="0001",
                name="例区",
                status="standalone",
                reorganized=False,
                ward_excluded=False,
                raw_delta=2,
                tipping_share=2 / 3,
                states="0" * 41,
                child014_delta=1,
                child014_tipping_share=1 / 3,
                working_delta=5,
                working_tipping_share=5 / 3,
                adult_delta=2,
                adult_tipping_share=2 / 3,
                elderly_delta=3,
                elderly_tipping_share=1.0,
                elderly75_delta=2,
                elderly75_tipping_share=2 / 3,
                **dict(zip(gate.COUNTS, values, strict=True)),
            )
        )
    return pl.from_dicts(rows, schema=gate.SCHEMA), expected, entries


def test_schema_and_conservation(sample):
    df, expected, _ = sample
    gate.validate(df, expected)
    for broken in (
        df.drop("states"),
        df.cast({"pop_total_2020": pl.Float64}),
        df.with_columns(schema_version=pl.lit("0.0.1")),
        df.with_columns(reorganized=pl.lit(True)),
        df.with_columns(ward_excluded=pl.lit(True)),
        df.with_columns(elderly_delta=pl.col("elderly_delta") + 1),
        df.with_columns(elderly_tipping_share=pl.lit(0.5)),
        df.with_columns(pop_75_plus_2020=pl.col("pop_65_plus_2020") + 1),
    ):
        with pytest.raises(ValueError):
            gate.validate(broken, expected)
    # Non-comparable rows must keep added cohort deltas/tipping shares null.
    excl = df.head(1).with_columns(
        status=pl.lit("only_2025"),
        ward_excluded=pl.lit(True),
        exception_note=pl.lit("例外"),
        **{f"{m}_2020": pl.lit(None, dtype=pl.Int64) for m in gate.METRICS},
        raw_delta=pl.lit(None, dtype=pl.Int64),
        tipping_share=pl.lit(None, dtype=pl.Float64),
        states=pl.lit(None, dtype=pl.String),
        **{c: pl.lit(None, dtype=pl.Int64) for c in gate.EXTRA_DELTA_COLS},
        **{c: pl.lit(None, dtype=pl.Float64) for c in gate.EXTRA_TIPPING_COLS},
    )
    excl_exp = {excl["city_code"][0]: (0,) * 8 + excl.select(gate.COUNTS[8:]).row(0)}
    gate.validate(excl, excl_exp)
    with pytest.raises(ValueError, match="excluded comparison"):
        gate.validate(excl.with_columns(elderly_delta=pl.lit(1, dtype=pl.Int64)), excl_exp)
    with pytest.raises(ValueError, match="excluded comparison"):
        gate.validate(excl.with_columns(elderly_tipping_share=pl.lit(0.5)), excl_exp)
    # Swapping populations preserves the global total and row identities but breaks both city totals.
    with pytest.raises(ValueError, match="conservation"):
        gate.validate(
            df.with_columns(
                pl.col("pop_total_2025").reverse(),
                pl.col("pop_15_64_2025").reverse(),
                pl.col("pop_total_2020").reverse(),
                pl.col("pop_15_64_2020").reverse(),
            ),
            expected,
        )
    with pytest.raises(ValueError, match="conservation"):
        gate.validate(df.head(1), expected)


def test_release_roundtrip_and_tampering(sample, tmp_path):
    df, expected, entries = sample
    gate.package(tmp_path, df, expected, entries)
    assert gate.verify(tmp_path, expected).equals(df)
    with gzip.open(tmp_path / gate.FILES[1], "wb") as output:
        output.write(df.head(1).write_csv().encode())
    with pytest.raises(ValueError, match="SHA256"):
        gate.verify(tmp_path, expected)
    (tmp_path / "SHA256SUMS.txt").write_text(gate.hashes(tmp_path))
    with pytest.raises(ValueError, match="conservation"):
        gate.verify(tmp_path, expected)


def test_build_matches_local_sources(tmp_path):
    entries = gate.done(gate.read(gate.LEDGER))
    if not Path("data/raw/demo").exists() and not gate.OUT.exists():
        pytest.skip("No local release inputs. Run python scripts/build_release.py for integration.")
    frame, totals = gate.regenerate(entries)
    gate.package(tmp_path, frame, totals, entries)
    if gate.OUT.exists():
        assert gate.verify(gate.OUT, totals).equals(frame)
        for name, body in zip(gate.FILES[2:], gate.documents(entries), strict=True):
            assert (gate.OUT / name).read_text() == body
