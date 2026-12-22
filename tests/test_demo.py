"""Public demo selection, scope and exact payload checks."""

import json
from fractions import Fraction
from pathlib import Path

import polars as pl
import pytest
from scripts import build_release as gate
from scripts.build_demo_data import EXTRA_COHORTS, STATES, TOP_AREAS, comparable_wards
from scripts.select_demo_cities import rank_cities

from machi.compare.robustness import compute_robustness, compute_sensitivity

DATA = Path("docs/demo/data")
RELEASE_PARQUET = Path("dist/release-v0.4.0/machi_small_area_v0.4.0.parquet")


def test_selection_uses_exact_rates_then_code():
    rows = [(str(i), str(i), 100, i) for i in range(10, 30)]
    rows[0] = ("01100", "A", 100, 10)
    rows[1] = ("02100", "B", 200, 20)
    rows[2] = ("00100", "C", 10**18, 10**17 + 1)
    ranked = rank_cities(rows[::-1])
    assert [r["code"] for r in ranked[:3]] == ["01100", "02100", "00100"]
    assert [r["rank"] for r in ranked if r["selected"]] == [1, 3, 5, 7, 9, 12, 14, 16, 18, 20]


def test_reorganized_wards_do_not_match_by_name_or_code_alone():
    assert comparable_wards(
        {"01": "旧区", "02": "天竜区", "03": "同一区"},
        {"01": "新区", "04": "天竜区", "03": "同一区"},
    ) == ["03"]
    city = json.loads((DATA / "22130.json").read_text())
    assert len(city["wards_2020"]) == 7 and len(city["wards_2025"]) == 3
    assert not city["comparable_wards"] and not city["areas"] and city["only_2025"]


def test_demo_counts_and_states():
    cities = json.loads((DATA / "index.json").read_text())["cities"]
    selected = json.loads((DATA / "selection_manifest.json").read_text())["cities"]
    assert [c["code"] for c in cities] == [c["code"] for c in selected if c["selected"]]
    for city in cities:
        detail = json.loads((DATA / (city["code"] + ".json")).read_text())
        areas = detail["areas"]
        if city["reorganized"]:
            assert city["counts"] is None and city["population_2020"] == city["adjusted_2020"]
        if city["code"] == "14150":
            assert "14152" not in detail["comparable_wards"] and city["whole"] is None
        for step in range(41):
            counts = [0] * 4
            for a in areas + ([city["whole"]] if city["whole"] else []):
                lo = 200 * a["raw_delta"] - step * a["unknown_2020"]
                hi = 200 * a["raw_delta"] + step * a["unknown_2025"]
                state = 0 if lo > 0 else 2 if hi < 0 else 3 if lo == hi == 0 else 1
                assert int(a["states"][step]) == state
                if a is not city["whole"]:
                    counts[state] += 1
            if areas:
                assert city["counts"][step] == counts


def test_demo_extra_cohorts_counts_and_states():
    base_cities = json.loads((DATA / "index.json").read_text())["cities"]
    expected_codes = [c["code"] for c in base_cities]
    base_by_code = {c["code"]: c for c in base_cities}
    base_top = {
        code: json.loads((DATA / f"{code}.json").read_text())["areas"][:TOP_AREAS]
        for code in expected_codes
    }
    for cohort in EXTRA_COHORTS:
        cdir = DATA / "cohorts" / cohort.prefix
        idx = json.loads((cdir / "index.json").read_text())
        assert idx["cohort"] == cohort.prefix
        assert idx["label"] == cohort.label_ja
        assert idx["metric"] == cohort.delta_col
        assert (idx["max_pct"], idx["step_pct"], idx["default_pct"]) == (100, 1, 100)
        assert idx["states"] == list(STATES)
        assert list(idx["cities"].keys()) == expected_codes
        for code in expected_codes:
            base_city = base_by_code[code]
            c_entry = idx["cities"][code]
            detail = json.loads((cdir / f"{code}.json").read_text())
            assert detail["code"] == code and detail["cohort"] == cohort.prefix
            if base_city["whole"] is None:
                assert c_entry["whole"] is None
            else:
                assert c_entry["whole"] is not None
                assert c_entry["whole"]["id"] == base_city["whole"]["id"]
                assert c_entry["whole"]["unknown_2020"] == base_city["whole"]["unknown_2020"]
                assert c_entry["whole"]["unknown_2025"] == base_city["whole"]["unknown_2025"]
            areas = detail["areas"]
            assert len(areas) == len(base_top[code])
            for a, b in zip(areas, base_top[code], strict=True):
                assert (a["id"], a["name"], a["unknown_2020"], a["unknown_2025"]) == (
                    b["id"],
                    b["name"],
                    b["unknown_2020"],
                    b["unknown_2025"],
                )
            for a in areas + ([c_entry["whole"]] if c_entry["whole"] else []):
                d, u20, u25 = a["raw_delta"], a["unknown_2020"], a["unknown_2025"]
                exp_tip = (
                    d / u20 if (d > 0 and u20 > 0) else -d / u25 if (d < 0 and u25 > 0) else None
                )
                assert a["tipping_share"] == exp_tip
                assert len(a["states"]) == 101
                for step in range(101):
                    lo = 100 * d - step * u20
                    hi = 100 * d + step * u25
                    state = 0 if lo > 0 else 2 if hi < 0 else 3 if lo == hi == 0 else 1
                    assert int(a["states"][step]) == state
            if base_city["counts"] is None:
                assert c_entry["counts"] is None and not areas
            else:
                total_units = sum(base_city["counts"][0])
                assert len(c_entry["counts"]) == 101
                for step in range(101):
                    assert sum(c_entry["counts"][step]) == total_units


def test_demo_extra_cohorts_match_python_engine():
    if not RELEASE_PARQUET.exists():
        pytest.skip("Release parquet not present for parity check.")
    df = pl.read_parquet(RELEASE_PARQUET)
    base_cities = json.loads((DATA / "index.json").read_text())["cities"]
    for cohort in EXTRA_COHORTS:
        cdir = DATA / "cohorts" / cohort.prefix
        idx = json.loads((cdir / "index.json").read_text())
        for city in base_cities:
            code = city["code"]
            if city["counts"] is None:
                assert idx["cities"][code]["counts"] is None
                continue
            sub = df.filter(
                (pl.col("city_code") == code) & pl.col("status").is_in(["standalone", "merged"])
            ).select(
                "unit_id",
                "pop_age_unknown_2020",
                "pop_age_unknown_2025",
                cohort.delta_col,
            )
            rob = (
                compute_robustness(sub, metric=cohort.delta_col)
                .to_polars()
                .with_columns((pl.col("unknown_2020") + pl.col("unknown_2025")).alias("total"))
                .sort(["total", "unit_id"], descending=[True, False])
            )
            top = rob.head(TOP_AREAS)
            top_ids = top["unit_id"].to_list()
            detail = json.loads((cdir / f"{code}.json").read_text())
            assert [a["id"] for a in detail["areas"]] == top_ids
            for row, area in zip(top.iter_rows(named=True), detail["areas"], strict=True):
                assert area["raw_delta"] == row["raw_delta"]
                assert area["tipping_share"] == row["tipping_share"]
            counts_by_step = idx["cities"][code]["counts"]
            for step in range(101):
                sens = compute_sensitivity(
                    sub, metric=cohort.delta_col, unknown_share_max=Fraction(step, 100)
                ).to_polars()
                lookup = dict(sens.select("unit_id", "scenario_verdict").iter_rows())
                expected_counts = [sum(1 for v in lookup.values() if v == s) for s in STATES]
                assert counts_by_step[step] == expected_counts
                for i, uid in enumerate(top_ids):
                    assert int(detail["areas"][i]["states"][step]) == STATES.index(lookup[uid])


def test_demo_html_controls_and_subpath():
    html = (DATA.parent / "index.html").read_text(encoding="utf-8")
    gate.pages_gate(html)
    for label in ("0〜9歳", "0〜14歳", "15〜64歳", "30〜44歳", "65歳以上", "75歳以上"):
        assert label in html
    assert "保守的な最大範囲" in html
    assert "仮定であり確率ではありません" in html
    assert "col-profile" in html
    assert "profile-only" in html
    assert "浜松市の行政区再編" in html
    assert "相模原市" in html
    assert "仮定内で増加" in html
    assert "仮定内で減少" in html
    assert "増加断定" not in html
    assert "減少断定" not in html
    assert "2025年の実境界は未照合" in html
    assert "2025年実境界は未取得" in html
    assert "公開先の設定後に利用できます" not in html
    assert "選定根拠" in html
    assert "利用規約" in html
