"""Precompute the static demo from version-pinned e-Stat tables."""

import json
from collections import Counter
from fractions import Fraction
from pathlib import Path

import openpyxl
import polars as pl

from machi import Machi
from machi.cohorts import COHORT_BY_POP
from machi.compare.engine import build_comparison_table
from machi.compare.provenance import ProvenanceBundle
from machi.compare.robustness import compute_robustness, compute_sensitivity
from machi.normalize.census_parser import parse_age_table, parse_housing_table

if __package__:
    from .select_demo_cities import DATA, URL, asset, select
else:
    from select_demo_cities import DATA, URL, asset, select

STATES = ("increase", "indeterminate", "decrease", "unchanged")
TOP_AREAS = 12
EXTRA_COHORTS = tuple(
    COHORT_BY_POP[k] for k in ("pop_0_14", "pop_15_64", "pop_30_44", "pop_65_plus", "pop_75_plus")
)
SUM_INDEX = {
    "pop_0_9": 2,
    "pop_0_14": 3,
    "pop_15_64": 4,
    "pop_30_44": 5,
    "pop_65_plus": 6,
    "pop_75_plus": 7,
}


def comparable_wards(before, after):
    """Only unchanged code/name pairs. Never match reorganized wards by name alone."""
    return sorted(code for code, name in before.items() if after.get(code) == name)


def profile(raw, official):
    keys = [
        "raw_key",
        "hierarchy_level",
        "suppression_flag",
        "suppressed_to",
        "merged_from",
        "pop_total",
    ]
    valid = (
        raw.filter(
            (pl.col("suppression_flag") != "秘匿地域")
            & (pl.col("pop_age_unknown") > 0)
            & (pl.col("pop_known_age") > 0)
        )
        .join(
            official.select(*keys, pl.col("pop_0_9").alias("imputed")),
            on=keys,
            nulls_equal=True,
            validate="1:1",
        )
        .drop_nulls(["pop_0_9", "imputed"])
    )
    above = valid.filter(
        (pl.col("imputed") - pl.col("pop_0_9")) * 20 > pl.col("pop_age_unknown")
    ).height
    return dict(
        count=above,
        total=valid.height,
        pct=round(100 * above / valid.height, 2) if valid.height else None,
    )


def encode(frame, *, metric="child_delta", steps=40, denom=200, limit=None):
    rows = (
        compute_robustness(frame, metric=metric)
        .to_polars()
        .with_columns((pl.col("unknown_2020") + pl.col("unknown_2025")).alias("total"))
        .sort(["total", "unit_id"], descending=[True, False])
    )
    ids = rows["unit_id"].to_list()
    keep = len(ids) if limit is None else min(limit, len(ids))
    counts = []
    states = []
    for step in range(steps + 1):
        verdict = compute_sensitivity(
            frame, metric=metric, unknown_share_max=Fraction(step, denom)
        ).to_polars()
        lookup = dict(verdict.select("unit_id", "scenario_verdict").iter_rows())
        if len(lookup) != len(ids):
            raise ValueError("Duplicate units")
        freq = Counter(lookup.values())
        counts.append([freq[key] for key in STATES])
        states.append("".join(str(STATES.index(lookup[key])) for key in ids[:keep]))
    records = []
    for i, r in enumerate(rows.head(keep).iter_rows(named=True)):
        records.append(
            dict(
                id=r["unit_id"],
                name=r["municipality"] + r["area_name"],
                raw_delta=r["raw_delta"],
                unknown_2020=r["unknown_2020"],
                unknown_2025=r["unknown_2025"],
                tipping_share=r["tipping_share"],
                states="".join(s[i] for s in states),
            )
        )
    return counts, records


def build_extra_cohorts(city, summary, table, sums):
    code, name = city["code"], city["name"]
    frame = (
        Machi.from_dataframe(table, provenance=ProvenanceBundle(name, 2020, 2025))
        .compare()
        .to_polars()
        if table is not None
        else None
    )
    index_entries = {}
    detail_entries = {}
    for cohort in EXTRA_COHORTS:
        idx = SUM_INDEX[cohort.pop_col]
        if summary["whole"] is not None:
            municipal = pl.DataFrame(
                {
                    "unit_id": [code],
                    "municipality": [name],
                    "area_name": ["全域"],
                    cohort.delta_col: [sums[1][idx] - sums[0][idx]],
                    "pop_age_unknown_2020": [sums[0][1]],
                    "pop_age_unknown_2025": [sums[1][1]],
                }
            )
            whole = encode(municipal, metric=cohort.delta_col, steps=100, denom=100)[1][0]
        else:
            whole = None
        if frame is not None:
            counts, records = encode(
                frame, metric=cohort.delta_col, steps=100, denom=100, limit=TOP_AREAS
            )
        else:
            counts, records = None, []
        index_entries[cohort.prefix] = dict(whole=whole, counts=counts)
        detail_entries[cohort.prefix] = dict(code=code, cohort=cohort.prefix, areas=records)
    return index_entries, detail_entries


def build_inputs(city, files, totals):
    name, code = city["name"], city["code"]
    is_designated = city.get("municipality_type", "designated") == "designated"
    wards = []
    ages = []
    sums = []
    populations = []
    for year in (2020, 2025):
        areas, all_totals, _ = parse_age_table(files[f"age{year}"], year)
        if is_designated:
            subset = all_totals.filter(
                pl.col("municipality").str.starts_with(name)
                & pl.col("municipality").str.ends_with("区")
            )
        else:
            subset = all_totals.filter(pl.col("city_code") == code)
        populations.append(dict(subset.select("city_code", "pop_total").iter_rows()))
        wards.append(dict(subset.select("city_code", "municipality").iter_rows()))
        ages.append(areas.filter(pl.col("city_code").is_in(list(wards[-1]))))
        sums.append(
            subset.select(
                "pop_total",
                "pop_age_unknown",
                "pop_0_9",
                "pop_0_14",
                "pop_15_64",
                "pop_30_44",
                "pop_65_plus",
                "pop_75_plus",
            )
            .sum()
            .row(0)
        )
    official_totals = totals[code]
    if sums[1][0] != official_totals[1] or (
        "population" in city
        and "unknown" in city
        and sums[1][:2] != (city["population"], city["unknown"])
    ):
        raise ValueError(f"{name}: totals disagree with city tables")
    official = parse_age_table(files["official"], 2025, city_codes=tuple(wards[1]), official=True)[
        0
    ]
    exc = profile(ages[1], official)
    codes = comparable_wards(*wards)
    mismatches = [k for k in codes if populations[0][k] != totals[k][0]]
    codes = [k for k in codes if k not in mismatches]
    summary = dict(
        city,
        profile=exc,
        reorganized=wards[0] != wards[1],
        population_2020=sums[0][0],
        adjusted_2020=official_totals[0],
        excluded=[wards[0][k] for k in mismatches],
    )
    municipal = pl.DataFrame(
        dict(
            unit_id=[code],
            municipality=[name],
            area_name=["全域"],
            child_delta=[sums[1][2] - sums[0][2]],
            pop_age_unknown_2020=[sums[0][1]],
            pop_age_unknown_2025=[sums[1][1]],
        )
    )
    summary["whole"] = encode(municipal)[1][0] if sums[0][0] == official_totals[0] else None
    summary["counts"] = None
    records = []
    table = None
    if codes:
        tables = []
        for year, age in zip((2020, 2025), ages, strict=True):
            tables.extend(
                [
                    age.filter(pl.col("city_code").is_in(codes)),
                    parse_housing_table(files[f"housing{year}"], year, city_codes=tuple(codes))[0],
                ]
            )
        source = ProvenanceBundle(name, 2020, 2025)
        table = build_comparison_table(*tables, provenance=source).table
        frame = Machi.from_dataframe(table, provenance=source).compare().to_polars()
        summary["counts"], records = encode(frame)
    detail = dict(
        code=code, wards_2020=wards[0], wards_2025=wards[1], comparable_wards=codes, areas=records
    )
    if len(codes) < len(wards[1]):
        detail["only_2025"] = (
            ages[1]
            .filter(~pl.col("city_code").is_in(codes) & (pl.col("suppression_flag") != "秘匿地域"))
            .select("raw_key", "municipality", "area_name", "pop_0_9", "pop_age_unknown")
            .sort("raw_key")
            .to_dicts()
        )
    return summary, detail, table, ages, sums


def build(city, files, totals):
    return build_inputs(city, files, totals)[:2]


def references(entry, pins):
    """Link release and demo evidence to the same pinned files."""
    ids = entry["source_ids"]
    tables = {}
    for key, meta in pins["tables"].items():
        if key not in ids:
            continue
        sid = ids[key]
        tables[key] = dict(
            meta,
            statInfId=sid,
            url=URL.format(sid, 0 if key in ("selection", "city") else 1),
            retrieved_at=pins["retrieved_at"][sid],
        )
    evidence = [
        dict(label=e["label"], url=tables[e["source"]]["url"] if "source" in e else e["url"])
        for e in entry.get("evidence", [])
    ]
    return dict(tables=tables, exception_note=entry["exception_note"], evidence=evidence)


def main():
    manifest = json.loads((DATA / "selection_manifest.json").read_text(encoding="utf-8"))
    if manifest != json.loads(json.dumps(select())):
        raise ValueError("Regenerate selection_manifest.json")
    sources = json.loads(Path("manifests/demo_sources.json").read_text())
    ledger = json.loads(Path("manifests/coverage.json").read_text(encoding="utf-8"))
    entries = {c["city_code"]: c for c in ledger["cities"]}
    sid, sha = sources["city"]
    book = openpyxl.load_workbook(asset(sid, 0, sha), read_only=True, data_only=True)
    totals = {r[5]: (r[10], r[7]) for r in book["b01_01"].values if r[0] in ("0", "1")}
    book.close()
    index = dict(city_source=URL.format(sid, 0), states=STATES, cities=[])
    outputs = {}
    cohort_indexes = {
        c.prefix: dict(
            cohort=c.prefix,
            label=c.label_ja,
            metric=c.delta_col,
            max_pct=100,
            step_pct=1,
            default_pct=100,
            states=STATES,
            cities={},
        )
        for c in EXTRA_COHORTS
    }
    cohort_outputs = {}
    for city in manifest["cities"]:
        if not city["selected"]:
            continue
        code = city["code"]
        files = {k: asset(sid, 1, sha) for k, (sid, sha) in sources[code[:2]].items()}
        summary, detail, table, _, sums = build_inputs(city, files, totals)
        summary["references"] = references(entries[code], sources)
        index["cities"].append(summary)
        outputs[code] = detail
        extra_idx, extra_det = build_extra_cohorts(city, summary, table, sums)
        for prefix, entry in extra_idx.items():
            cohort_indexes[prefix]["cities"][code] = entry
        for prefix, payload in extra_det.items():
            cohort_outputs[(prefix, code)] = payload
    outputs["index"] = index
    for key, obj in outputs.items():
        (DATA / f"{key}.json").write_text(
            json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n",
            encoding="utf-8",
        )
    for prefix, obj in cohort_indexes.items():
        target = DATA / "cohorts" / prefix
        target.mkdir(parents=True, exist_ok=True)
        (target / "index.json").write_text(
            json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n",
            encoding="utf-8",
        )
    for (prefix, code), obj in cohort_outputs.items():
        target = DATA / "cohorts" / prefix / f"{code}.json"
        target.write_text(
            json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n",
            encoding="utf-8",
        )
    print(
        f"built {len(index['cities'])} cities, {len(EXTRA_COHORTS) + 1} cohorts "
        f"({len(cohort_outputs) + len(cohort_indexes)} cohort files)",
        flush=True,
    )


if __name__ == "__main__":
    main()
