"""Build and validate the local release. Run from the repository root."""

import gzip
import hashlib
import json
import re
import tempfile
from datetime import date
from pathlib import Path

import openpyxl
import polars as pl

from machi.cohorts import COHORT_BY_POP
from machi.compare.robustness import compute_robustness

if __package__:
    from .build_demo_data import STATES, build_inputs, references
    from .select_demo_cities import DATA, URL, asset, select
else:
    from build_demo_data import STATES, build_inputs, references
    from select_demo_cities import DATA, URL, asset, select

VERSION = "0.2.0"
PIPELINE = "0.2.0"
RELEASE_VERSION = "0.4.0-dev"
OUT = Path("dist") / f"release-v{RELEASE_VERSION}"
STEM = f"machi_small_area_v{RELEASE_VERSION}"
FILES = (STEM + ".parquet", STEM + ".csv.gz", "SCHEMA.md", "DATA_LICENSE.md")
LEDGER = Path("manifests/coverage.json")
LEGACY_METRICS = ("pop_total", "pop_age_unknown", "pop_0_9")
EXTRA_COHORTS = tuple(
    COHORT_BY_POP[k] for k in ("pop_0_14", "pop_15_64", "pop_30_44", "pop_65_plus", "pop_75_plus")
)
METRICS = (*LEGACY_METRICS, *(c.pop_col for c in EXTRA_COHORTS))
COUNTS = [f"{m}_{y}" for y in (2020, 2025) for m in METRICS]
EXTRA_DELTA_COLS = [c.delta_col for c in EXTRA_COHORTS]
EXTRA_TIPPING_COLS = [f"{c.prefix}_tipping_share" for c in EXTRA_COHORTS]
ALL_TIPPING_COLS = ["tipping_share", *EXTRA_TIPPING_COLS]
FIELDS = {
    "schema_version": (pl.String, "配布スキーマ版"),
    "city_code": (pl.String, "市コード（5桁、先頭ゼロ保持）"),
    "city_name": (pl.String, "市名"),
    "ward_code": (pl.String, "各年の行政区コード"),
    "unit_id": (pl.String, "市内単位ID。区比較対象外は年と原表キーを連結"),
    "name": (pl.String, "区名を含む公表地域名"),
    "status": (pl.String, "統計比較区分"),
    "reorganized": (pl.Boolean, "市の区コード・区名構成が両年で異なる"),
    "ward_excluded": (pl.Boolean, "区再編または組替人口差による区単位の比較対象外"),
    "exception_note": (pl.String, "市の例外事項。該当なしは空欄"),
    **{
        f"{m}_{y}": (pl.Int64, f"{y}年 {label}（人）")
        for y in (2020, 2025)
        for m, label in zip(LEGACY_METRICS, ("総人口", "年齢不詳", "0〜9歳人口"), strict=True)
    },
    "raw_delta": (pl.Int64, "0〜9歳の2025年原数値 − 2020年原数値（人）"),
    "tipping_share": (
        pl.Float64,
        "0〜9歳の増減がゼロになり得る臨界割合。1は100%、算出対象外は欠損",
    ),
    "states": (
        pl.String,
        "0〜9歳の配分上限0〜20%の0.5ポイント刻み、41文字。0増加・1保留・2減少・3横ばい",
    ),
}
for _c in EXTRA_COHORTS:
    FIELDS[f"{_c.pop_col}_2020"] = (pl.Int64, f"2020年 {_c.label_ja}人口（人）")
    FIELDS[f"{_c.pop_col}_2025"] = (pl.Int64, f"2025年 {_c.label_ja}人口（人）")
    FIELDS[_c.delta_col] = (pl.Int64, f"{_c.label_ja}の2025年原数値 − 2020年原数値（人）")
    FIELDS[f"{_c.prefix}_tipping_share"] = (
        pl.Float64,
        f"{_c.label_ja}の増減がゼロになり得る臨界割合。1は100%、算出対象外は欠損",
    )
SCHEMA = {k: v[0] for k, v in FIELDS.items()}


def check(ok, message):
    if not ok:
        raise ValueError(message)


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def done(ledger):
    check(
        ledger["schema_version"] == VERSION and ledger["pipeline_version"] == PIPELINE,
        "version mismatch",
    )
    rows = ledger["cities"]
    required = {"city_code", "city_name", "status", "exception_note", "source_ids", "updated_at"}
    check(all(required <= r.keys() for r in rows), "missing ledger fields")
    check(len({r["city_code"] for r in rows}) == len(rows), "duplicate city")
    for r in rows:
        check(
            r["status"] in ("done", "queued") and re.fullmatch(r"\d{5}", r["city_code"]),
            "invalid ledger",
        )
        if "municipality_type" in r:
            check(r["municipality_type"] in ("designated", "core"), "invalid municipality_type")
        date.fromisoformat(r["updated_at"])
    result = [r for r in rows if r["status"] == "done"]
    check(result, "empty release")
    return result


def pages_gate(html):
    check(not re.search(r"""(?:^|['"`(=\s])/demo(?:/|['"`?#])""", html), "root-absolute demo path")


def city_frame(entry, summary, detail, table, ages, sums):
    code = entry["city_code"]
    note = entry["exception_note"].strip()
    codes = detail["comparable_wards"]
    excluded = any(set(detail[f"wards_{y}"]) != set(codes) for y in (2020, 2025))
    check(
        not (excluded or summary["reorganized"] or summary["excluded"]) or note,
        f"{code}: exception_note required",
    )
    common = dict(
        schema_version=VERSION,
        city_code=code,
        city_name=entry["city_name"],
        reorganized=summary["reorganized"],
        exception_note=note or None,
    )
    demo = {a["id"]: a for a in detail["areas"]}
    rows = []
    if table is not None:
        usable_tbl = table.filter(pl.col("stat_status").is_in(["standalone", "merged"]))
        tipping_maps: dict[str, dict[str, float | None]] = {}
        for c in EXTRA_COHORTS:
            if usable_tbl.height > 0:
                rob = compute_robustness(usable_tbl, metric=c.delta_col).to_polars()
                tipping_maps[c.prefix] = dict(rob.select("unit_id", "tipping_share").iter_rows())
            else:
                tipping_maps[c.prefix] = {}
        for r in table.iter_rows(named=True):
            uid = r["unit_id"]
            item = demo.pop(uid, None)
            usable = r["stat_status"] in ("standalone", "merged")
            check(usable == (item is not None), f"{code}: demo unit {uid}")
            values = {k: r[k] for k in COUNTS}
            if usable:
                check(
                    (r["child_delta"], r["pop_age_unknown_2020"], r["pop_age_unknown_2025"])
                    == (item["raw_delta"], item["unknown_2020"], item["unknown_2025"]),
                    f"{code}: demo mismatch",
                )
            extra_values = {}
            for c in EXTRA_COHORTS:
                extra_values[c.delta_col] = r[c.delta_col] if usable else None
                extra_values[f"{c.prefix}_tipping_share"] = (
                    tipping_maps[c.prefix].get(uid) if usable else None
                )
            rows.append(
                dict(
                    common,
                    **values,
                    **extra_values,
                    ward_code=r["city_code"],
                    unit_id=uid,
                    name=r["municipality"] + r["area_name"],
                    status=r["stat_status"],
                    ward_excluded=False,
                    raw_delta=r["child_delta"],
                    tipping_share=item["tipping_share"] if item else None,
                    states=item["states"] if item else None,
                )
            )
    check(not demo, f"{code}: omitted demo rows")
    for y, age in zip((2020, 2025), ages, strict=True):
        other = age.filter(
            ~pl.col("city_code").is_in(codes) & (pl.col("suppression_flag") != "秘匿地域")
        )
        for r in other.iter_rows(named=True):
            values = {f"{m}_{y}": r[m] for m in METRICS}
            rows.append(
                dict(
                    common,
                    **values,
                    ward_code=r["city_code"],
                    unit_id=f"{y}:{r['raw_key']}",
                    name=r["municipality"] + r["area_name"],
                    status=f"only_{y}",
                    ward_excluded=True,
                )
            )
    return pl.from_dicts(rows, schema=SCHEMA), tuple(v for year in sums for v in year)


def validate(df, expected):
    check(list(df.schema.items()) == list(SCHEMA.items()), "column order or type mismatch")
    required = [
        "schema_version",
        "city_code",
        "city_name",
        "ward_code",
        "unit_id",
        "name",
        "status",
        "reorganized",
        "ward_excluded",
    ]
    check(
        not any(df.select(required).null_count().row(0)) and set(df["schema_version"]) == {VERSION},
        "missing key or schema version",
    )
    check(df.unique(["city_code", "unit_id"]).height == df.height, "duplicate units")
    for year, other in ((2020, 2025), (2025, 2020)):
        year_cols = [f"{m}_{year}" for m in METRICS]
        metrics = pl.col(year_cols)
        has_any = pl.any_horizontal(metrics.is_not_null())
        has_all = pl.all_horizontal(metrics.is_not_null())
        check(
            df.filter(
                pl.any_horizontal(metrics < 0)
                | ((pl.col("status") == f"only_{other}") & has_any)
                | ((pl.col("status") == f"only_{year}") & ~has_all)
                | (has_any & ~has_all)
            ).is_empty(),
            "invalid annual values",
        )
        check(
            df.filter(
                has_all
                & (
                    (
                        pl.col(f"pop_0_14_{year}")
                        + pl.col(f"pop_15_64_{year}")
                        + pl.col(f"pop_65_plus_{year}")
                        != pl.col(f"pop_total_{year}") - pl.col(f"pop_age_unknown_{year}")
                    )
                    | (pl.col(f"pop_0_9_{year}") > pl.col(f"pop_0_14_{year}"))
                    | (pl.col(f"pop_30_44_{year}") > pl.col(f"pop_15_64_{year}"))
                    | (pl.col(f"pop_75_plus_{year}") > pl.col(f"pop_65_plus_{year}"))
                )
            ).is_empty(),
            f"cohort identity/inclusion violation ({year})",
        )
    check(
        df.filter(
            (pl.col("ward_excluded") | pl.col("reorganized"))
            & (pl.col("exception_note").fill_null("").str.strip_chars() == "")
        ).is_empty(),
        "exception_note required",
    )
    usable = pl.col("status").is_in(["standalone", "merged"])
    check(
        df.filter(
            ~pl.col("status").is_in(
                ["standalone", "merged", "uncomparable", "missing_year", "only_2020", "only_2025"]
            )
            | (pl.col("ward_excluded") != pl.col("status").str.starts_with("only_"))
        ).is_empty(),
        "invalid status",
    )
    delta_checks = [pl.col("raw_delta") != pl.col("pop_0_9_2025") - pl.col("pop_0_9_2020")]
    for c in EXTRA_COHORTS:
        delta_checks.append(
            pl.col(c.delta_col) != pl.col(f"{c.pop_col}_2025") - pl.col(f"{c.pop_col}_2020")
        )
    check(
        df.filter(
            usable
            & (
                pl.any_horizontal(
                    pl.col(COUNTS + ["raw_delta", "states", *EXTRA_DELTA_COLS]).is_null()
                )
                | pl.any_horizontal(*delta_checks)
                | ~pl.col("states").str.contains(r"^[0-3]{41}$")
            )
        ).is_empty(),
        "invalid comparison",
    )
    u20 = pl.col("pop_age_unknown_2020")
    u25 = pl.col("pop_age_unknown_2025")
    for delta_col, tip_col in zip(["raw_delta", *EXTRA_DELTA_COLS], ALL_TIPPING_COLS, strict=True):
        d = pl.col(delta_col)
        expected_tip = (
            pl.when((d > 0) & (u20 > 0))
            .then(d.cast(pl.Float64) / u20.cast(pl.Float64))
            .when((d < 0) & (u25 > 0))
            .then((-d).cast(pl.Float64) / u25.cast(pl.Float64))
            .otherwise(pl.lit(None, dtype=pl.Float64))
        )
        t = pl.col(tip_col)
        check(
            df.filter(
                usable
                & (
                    (t.is_not_null() & (t.is_nan() | t.is_infinite()))
                    | (t.is_null() != expected_tip.is_null())
                    | (t.is_not_null() & (t != expected_tip))
                )
            ).is_empty(),
            f"invalid tipping_share: {tip_col}",
        )
    check(
        df.filter(
            ~usable
            & pl.any_horizontal(
                pl.col(["states", "raw_delta", *EXTRA_DELTA_COLS, *ALL_TIPPING_COLS]).is_not_null()
            )
        ).is_empty(),
        "excluded comparison",
    )
    actual = {
        k: tuple(v) for k, *v in df.group_by("city_code").agg(pl.col(COUNTS).sum()).iter_rows()
    }
    check(actual == expected, "city conservation failure")
    check(
        df.select(COUNTS).sum().row(0) == tuple(map(sum, zip(*expected.values(), strict=True))),
        "total conservation failure",
    )


def regenerate(entries):
    manifest = read(DATA / "selection_manifest.json")
    check(manifest == json.loads(json.dumps(select())), "selection mismatch")
    cities = {c["code"]: c for c in manifest["cities"]}
    pins = read(Path("manifests/demo_sources.json"))
    sid, sha = pins["city"]
    book = openpyxl.load_workbook(asset(sid, 0, sha), read_only=True, data_only=True)
    totals = {r[5]: (r[10], r[7]) for r in book["b01_01"].values if r[0] in ("0", "1", "2")}
    book.close()
    index = read(DATA / "index.json")
    check(
        index["states"] == list(STATES) and index["city_source"] == URL.format(sid, 0),
        "demo metadata",
    )
    published = {c["code"]: c for c in index["cities"]}
    check(
        set(published) == {k for k, c in cities.items() if c["selected"]}
        and len(published) == len(index["cities"]),
        "demo city set",
    )
    frames = []
    expected = {}
    for entry in entries:
        code = entry["city_code"]
        mtype = entry.get("municipality_type", "designated")
        source = pins[code[:2]]
        ids = {k: v[0] for k, v in source.items()}
        if mtype == "designated":
            city = cities[code]
            check(entry["city_name"] == city["name"], f"{code}: city name mismatch")
            expected_ids = dict(
                ids, city=sid, selection=manifest["url"].split("statInfId=")[1].split("&")[0]
            )
        else:
            check(code in totals, f"{code}: missing in city table")
            city = dict(code=code, name=entry["city_name"], municipality_type=mtype)
            expected_ids = dict(ids, city=sid)
        check(entry["source_ids"] == expected_ids, f"{code}: source IDs")
        files = {k: asset(key, 1, digest) for k, (key, digest) in source.items()}
        inputs = build_inputs(city, files, totals)
        if code in published:
            check(
                dict(inputs[0], references=references(entry, pins)) == published[code]
                and inputs[1] == read(DATA / f"{code}.json"),
                f"{code}: demo drift",
            )
        frame, expected[code] = city_frame(entry, *inputs)
        frames.append(frame)
    check(set(published) <= set(expected), "incomplete demo coverage")
    df = pl.concat(frames).sort("city_code", "unit_id")
    validate(df, expected)
    return df, expected


def documents(entries):
    schema = f"""# machi 小地域データ

release_version = {RELEASE_VERSION}
schema_version = {VERSION}
pipeline_version = {PIPELINE}

市コードと unit_id の組が一意。CSV は UTF-8、コード・判定列は文字列で読む。

|列|Parquet 読込型（Polars）|内容|
|---|---|---|
"""
    schema += "".join(f"|{k}|{dtype}|{label}|\n" for k, (dtype, label) in FIELDS.items())
    schema += """
standalone は単独、merged は両年で範囲を揃えた合算。missing_year は片年のみ、uncomparable は集計範囲等が不一致。only_2020 と only_2025 は区比較対象外で当該年の公表値だけを収録する。区の直接比較ができない行を地域名で再結合しないこと。

既存19列（schema_version〜states）は v0.1.0 スキーマと同じ名称・型・順序を維持し、末尾に5階級（0〜14歳・15〜64歳・30〜44歳・65歳以上・75歳以上）の20列を追加した。各追加階級の区間上下限（delta − U_2020、delta + U_2025）および配分上限別 states は、既存の年齢不詳人数（pop_age_unknown_2020 / pop_age_unknown_2025）と原数値増減から一意に導出できるため重複収録していない。既存0〜9歳の states は維持している。

公表値のある各年で、`pop_0_14 + pop_15_64 + pop_65_plus == pop_total - pop_age_unknown` の保存則および `pop_0_9 <= pop_0_14`・`pop_30_44 <= pop_15_64`・`pop_75_plus <= pop_65_plus` の包含関係が成立する。

増減・臨界割合・判定は standalone と merged のみ。tipping_share および各追加階級の `*_tipping_share` は決定論的感度指標（増減がゼロになり得る最小の年齢不詳配分割合）であり、確率的信頼度ではない。秘匿個別値は復元せず、合算先の公表値に一度だけ含める。Parquet の null と CSV の空欄は欠損・対象外を表し、ゼロと区別する。人口合計は年度ごとに全行を集計する。states は整数演算済みで、丸めた臨界割合から再判定しない。
"""
    license_text = """# データ出典・利用条件

総務省統計局「国勢調査」を政府統計の総合窓口 [e-Stat](https://www.e-stat.go.jp/) から取得し、machi で加工。
再利用時は [e-Stat 利用規約](https://www.e-stat.go.jp/terms-of-use) を参照。コードの MIT ライセンスは原統計の利用条件を変更しない。

2025年人口等基本集計の原数値（第2-3表・第1-1表）、両年の小地域原数値（第3表・第8-1表）、2025年小地域不詳補完値（第3表）を使用。表の識別子は e-Stat statInfId。取得日は入力版の取得日（UTC）。

[公共データ利用規約（第1.0版）](https://www.digital.go.jp/resources/open_data/public_data_license_v1.0)

|市|年|集計|表番号・正式表題|statInfId（原表）|取得日（UTC）|
|---|---|---|---|---|---|
"""
    pins = read(Path("manifests/demo_sources.json"))
    notes = []
    for r in entries:
        refs = references(r, pins)
        for t in refs["tables"].values():
            day = date.fromisoformat(t["retrieved_at"])
            license_text += f"|{r['city_name']}|{t['year']}|{t['series']}|{t['number']} {t['title']}|[{t['statInfId']}]({t['url']})|{day}|\n"
        if refs["exception_note"]:
            links = " ・ ".join(f"[{e['label']}]({e['url']})" for e in refs["evidence"])
            notes.append(f"- {r['city_name']}　{refs['exception_note']} {links}")
    license_text += "\n## 比較対象外の根拠\n\n" + "\n".join(notes) + "\n"
    return (
        schema,
        license_text
        + """
秘匿範囲を整合して6年齢階級（0〜9歳・0〜14歳・15〜64歳・30〜44歳・65歳以上・75歳以上）の原数値増減および決定論的感度指標（臨界割合。0〜9歳は配分上限別判定を収録）を算出。臨界割合は確率的信頼度ではない。公式補完表は検証用。配布対象は全国の代表標本ではない。2025年実境界は未照合であり、地理的同一性・真の年齢分布・因果関係は保証しない。
""",
    )


def hashes(folder):
    return "".join(
        f"{hashlib.sha256((folder / name).read_bytes()).hexdigest()}  {name}\n" for name in FILES
    )


def verify(folder, expected):
    check((folder / "SHA256SUMS.txt").read_text() == hashes(folder), "SHA256SUMS mismatch")
    parquet = pl.read_parquet(folder / FILES[0])
    with gzip.open(folder / FILES[1], "rb") as f:
        csv = pl.read_csv(f.read(), schema_overrides=SCHEMA, infer_schema=False)
    validate(parquet, expected)
    validate(csv, expected)
    check(parquet.equals(csv), "CSV/Parquet row mismatch")
    return parquet


def package(folder, df, expected, entries):
    validate(df, expected)
    df.write_parquet(folder / FILES[0])
    with (
        (folder / FILES[1]).open("wb") as output,
        gzip.GzipFile(fileobj=output, mode="wb", mtime=0, filename="") as stream,
    ):
        stream.write(df.write_csv().encode())
    for name, body in zip(FILES[2:], documents(entries), strict=True):
        (folder / name).write_text(body, encoding="utf-8")
    (folder / "SHA256SUMS.txt").write_text(hashes(folder), encoding="utf-8")
    check(verify(folder, expected).equals(df), "round trip mismatch")


def main(candidate=None):
    entries = done(read(candidate or LEDGER))
    pages_gate((DATA.parent / "index.html").read_text(encoding="utf-8"))
    df, expected = regenerate(entries)
    OUT.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=OUT.parent) as tmp:
        staging = Path(tmp)
        package(staging, df, expected, entries)
        if candidate is None:
            OUT.mkdir(exist_ok=True)
            names = (*FILES, "SHA256SUMS.txt")
            check(
                all(p.name in names for p in OUT.iterdir()), "unexpected file in release directory"
            )
            for name in names:
                (staging / name).replace(OUT / name)
            verify(OUT, expected)
    print(
        f"Verified {len(entries)} cities, {df.height} rows",
        OUT if candidate is None else "(candidate only)",
    )


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--candidate", type=Path, help="Validate a provisional ledger without publishing files"
    )
    main(parser.parse_args().candidate)
