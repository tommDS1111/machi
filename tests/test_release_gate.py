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
        values = (100 + i, 3, 6, 110 + i, 4, 8)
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
    ):
        with pytest.raises(ValueError):
            gate.validate(broken, expected)
    # Swapping populations preserves the global total but breaks both city totals.
    with pytest.raises(ValueError, match="conservation"):
        gate.validate(df.with_columns(pl.col("pop_total_2025").reverse()), expected)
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
