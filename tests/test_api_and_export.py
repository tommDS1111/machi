"""Tests for Machi API, Arrow IPC mmap roundtrip, and tabular/web exporters."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import polars as pl
from openpyxl import load_workbook

from machi import Machi
from machi.compare.provenance import ProvenanceBundle, SourceTableRef


def _sample_machi() -> Machi:
    df = pl.DataFrame(
        {
            "unit_id": ["27210_0010", "27210_0020", "13224_0010", "01101_0010"],
            "city_code": ["27210", "27210", "13224", "01101"],
            "pref_name": ["大阪府", "大阪府", "東京都", "北海道"],
            "municipality": ["枚方市", "枚方市", "多摩市", "札幌市中央区"],
            "area_name": ["A町", "B台", "Cヶ丘", "D通り"],
            "stat_status": ["standalone", "standalone", "merged", "uncomparable"],
            "boundary_status": ["unverified_missing_boundary"] * 4,
            "comparability": ["standalone", "standalone", "merged", "uncomparable"],
            "stat_reason": ["単独一致", "単独一致", "合算一致", "解決不能"],
            "boundary_iou": [None, None, None, None],
            "boundary_reason": ["2025未公開"] * 4,
            "member_keys_2020": ["27210_0010", "27210_0020", "13224_0010;13224_0011", "01101_0010"],
            "member_keys_2025": ["27210_0010", "27210_0020", "13224_0010;13224_0011", "01101_0010"],
            "pop_total_2020": [1000, 1050, 2000, 500],
            "pop_total_2025": [1120, 1080, 2100, 490],
            "pop_delta": [120, 30, 100, -10],
            "pop_0_9_2020": [80, 82, 160, 40],
            "pop_0_9_2025": [110, 90, 200, 35],
            "pop_0_14_2020": [120, 125, 230, 60],
            "pop_0_14_2025": [160, 130, 270, 55],
            "pop_30_44_2020": [180, 190, 350, 90],
            "pop_30_44_2025": [220, 200, 400, 80],
            "pop_65_plus_2020": [320, 330, 600, 150],
            "pop_65_plus_2025": [300, 325, 590, 155],
            "pop_age_unknown_2020": [2, 1, 0, 5],
            "pop_age_unknown_2025": [1, 2, 0, 5],
            "child_delta": [30, 8, 40, -5],
            "child_growth_rate": [0.375, 0.0975, 0.25, -0.125],
            "child_delta_min": [28, 7, 40, -10],
            "child_delta_max": [31, 10, 40, 0],
            "child_verdict": ["increase", "increase", "increase", "indeterminate"],
            "adult_delta": [40, 10, 50, -10],
            "elderly_rate_2020": [0.32, 0.315, 0.30, 0.30],
            "elderly_rate_2025": [0.27, 0.30, 0.28, 0.31],
            "elderly_rate_pt": [-5.0, -1.5, -2.0, 1.0],
            "child_rate_2020": [0.08, 0.078, 0.08, 0.08],
            "hh_total_2020": [400, 410, 800, 200],
            "hh_total_2025": [420, 415, 830, 195],
            "hh_detached_2020": [300, 305, 500, 80],
            "hh_detached_2025": [310, 305, 520, 80],
            "hh_apartment_2020": [100, 105, 300, 120],
            "hh_apartment_2025": [105, 110, 305, 115],
            "detached_house_ratio_2020": [0.75, 0.74, 0.625, 0.40],
            "apartment_delta": [5, 5, 5, -5],
        }
    )
    prov = ProvenanceBundle(
        dataset_name="unit_test",
        base_year=2020,
        target_year=2025,
        source_tables=(
            SourceTableRef(
                year=2020,
                table_key="age",
                table_number="3",
                title="年齢5歳階級別人口",
                stat_inf_id="000032163485",
                survey_date="2020-10",
                published_date="2022-02-10",
                source_page_url="https://www.e-stat.go.jp/",
                download_url="https://www.e-stat.go.jp/",
            ),
        ),
    )
    return Machi.from_dataframe(df, provenance=prov)


def test_api_query_chain_save_load_and_methods(tmp_path: Path) -> None:
    db = _sample_machi()
    ipc = tmp_path / "sample.arrow"
    db.save(ipc)

    reloaded = Machi.load(ipc)
    res = (
        reloaded.compare(2020, 2025)
        .filter(prefecture="大阪府", child_growth_min=0.1, elderly_rate_min=0.3)
        .sort("child_growth", descending=True)
    )
    assert res.count() == 1
    out_pl = res.to_polars()
    assert out_pl["unit_id"][0] == "27210_0010"
    assert len(res.to_pandas()) == 1

    # Strict boundary filter returns 0 when 2025 boundaries are missing.
    assert reloaded.compare(2020, 2025, include_unverified_boundary=False).count() == 0

    summ = res.summary()
    assert summ["matched_rows"] == 1
    assert "child_verdict_counts" in summ

    exp = res.explain("27210_0010")
    assert exp["child_0_9"]["verdict"] == "increase"
    assert exp["provenance"]["dataset_name"] == "unit_test"

    assert len(reloaded.search("枚方市")) == 2

    peers = reloaded.similar("27210_0010", k=2)
    assert len(peers) == 2
    assert peers["unit_id"][0] == "27210_0020"  # closest baseline profile

    tr = reloaded.trend("27210_0010")
    assert tr["year"].to_list() == [2020, 2025]
    assert tr["pop_total"].to_list() == [1000, 1120]


def test_exporters_csv_excel_and_web_bundle(tmp_path: Path) -> None:
    db = _sample_machi()
    res = db.compare(2020, 2025).sort("child_delta", descending=True)

    csv_p = res.to_csv(tmp_path / "out.csv")
    assert csv_p.read_bytes().startswith(b"\xef\xbb\xbf")

    xlsx_p = res.to_excel(tmp_path / "out.xlsx")
    wb = load_workbook(xlsx_p)
    assert wb.sheetnames == ["data", "summary", "provenance"]
    assert wb["data"].max_row == 4  # header + 3 comparable rows

    manifest_p = res.to_web_bundle(tmp_path / "bundle")
    manifest = json.loads(manifest_p.read_text(encoding="utf-8"))
    assert manifest["row_count"] == 3
    for col in manifest["columns"]:
        raw = (tmp_path / "bundle" / col["file"]).read_bytes()
        assert len(raw) == col["bytes"] == 3 * 4
        dtype = "<i4" if col["dtype"] == "Int32Array" else "<f4"
        assert len(np.frombuffer(raw, dtype=dtype)) == 3


def test_mode_top_and_ambiguous_search(tmp_path):
    import pytest

    path = _sample_machi().save(tmp_path / "sample.arrow")
    db = Machi.load(path, build_unit_lookup=False)
    assert db.similar("枚方市A町", n=1)["unit_id"][0] == "27210_0020"
    with pytest.raises(ValueError, match="候補"):
        db.trend("枚方市")
    with pytest.warns(UserWarning, match="未対応"):
        assert db.search("未取得市").is_empty()
    assert db.explain("27210_0010")["values"]["pop_delta"] == 120
    assert db.definitions()["child_delta"].startswith("pop_0_9")
    q = db.compare().filter(prefecture="大阪府", child_delta_min=1).top(1)
    assert q.head(10).height == 1
    assert "探索" in q._repr_html_()
    assert q.sort_col == "child_delta_min"
    assert db.compare(mode="raw").top().sort_col == "child_delta"
    with pytest.raises(KeyError):
        db.compare().filter(typo_min=1)
    with pytest.raises(ValueError):
        db.compare(2010, 2015)
    with pytest.raises(ValueError):
        db.compare(mode="invalid")
    with pytest.raises(ValueError):
        db.compare(mode="estimated")
    with pytest.raises(ValueError):
        q.limit(-1)
    with pytest.raises(ValueError):
        db.similar("A町", n=2, k=3)
    assert db.compare().filter(prefecture=["東京都", "大阪府"]).count() == 3
