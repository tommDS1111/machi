"""Public demo selection, scope and exact payload checks."""

import json
from pathlib import Path

from scripts.build_demo_data import comparable_wards
from scripts.select_demo_cities import rank_cities

DATA = Path("docs/demo/data")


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
