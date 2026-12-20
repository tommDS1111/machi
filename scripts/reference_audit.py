"""Independent CSV + Python set/graph oracle for the cached Phase 0 snapshot."""

import csv
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median

import polars as pl

CITIES = {"27": ["27210"], "13": ["13224"], "01": [f"011{i:02}" for i in range(1, 11)]}
KEYS = [
    "総数",
    "0～4歳",
    "5～9歳",
    "年齢「不詳」",
    "10～14歳",
    "30～34歳",
    "35～39歳",
    "40～44歳",
    "（再掲）65歳以上",
]


def rows(path):
    with path.open(encoding="cp932") as f:
        it = csv.reader(f)
        header = next(r for r in it if "市区町村コード" in r)
        for row in it:
            r = dict(zip(header, row, strict=True))
            if r.get("男女", "総数") == "総数":
                yield r


def values(r, age=True):
    if r["秘匿処理"] == "秘匿地域":
        return (0,) * (6 if age else 2)

    def number(k):
        return 0 if r[k] == "-" else int(r[k])

    if not age:
        return number("総数"), number("共同住宅")
    n, a, b, u, c, d, e, f, g = map(number, KEYS)
    return n, a + b, u, a + b + c, d + e + f, g


def read_year(year):
    atomic = {}
    naive = {}
    totals = {}
    graph = defaultdict(set)
    for pref, cities in CITIES.items():
        root = Path("data/raw/estat") / str(year) / pref
        scopes = []
        for table in ("age", "housing"):
            age = table == "age"
            city_rows = defaultdict(dict)
            for r in rows(next(root.glob(table + "_*.csv"))):
                cc = r["市区町村コード"]
                code = r["町丁字コード"]
                assert code not in city_rows[cc]
                city_rows[cc][code] = r
            scopes.append(
                {
                    (cc, k, r["地域階層レベル"], r["秘匿処理"], r["秘匿先情報"], r["合算地域"])
                    for cc, d in city_rows.items()
                    for k, r in d.items()
                }
            )
            for cc, d in city_rows.items():
                subtotal = {k[:4] for k, r in d.items() if r["地域階層レベル"] == "4"}
                hosts = {k for k in subtotal if d[k]["合算地域"]}
                leaves = {
                    k: r
                    for k, r in d.items()
                    if r["地域階層レベル"] != "1"
                    and (k in hosts or (k not in subtotal and k[:4] not in hosts))
                }
                total = next(values(r, age) for r in d.values() if r["地域階層レベル"] == "1")
                assert sum(values(r, age)[0] for r in leaves.values()) == total[0], (year, cc)
                if cc not in cities:
                    continue
                if age:
                    totals[cc] = total
                if age:
                    for k, r in d.items():
                        if r["地域階層レベル"] != "1":
                            naive[cc + "_" + k] = tuple(
                                int(r[x]) if r[x].isdigit() else 0 for x in KEYS[:3]
                            ) + (r["総数"].isdigit(),)
                for k, r in leaves.items():
                    uid = cc + "_" + k
                    if not age:
                        atomic[uid] += values(r, False)
                        continue
                    atomic[uid] = values(r)
                    graph[uid]
                    for src in filter(None, r["合算地域"].split(";")):
                        assert d[src]["秘匿先情報"] == k
                        graph[uid].add(cc + "_" + src)
                        graph[cc + "_" + src].add(uid)
                    if r["秘匿先情報"]:
                        assert k in d[r["秘匿先情報"]]["合算地域"].split(";")
        print(year, pref, len(city_rows), "scope diff", len(scopes[0] ^ scopes[1]))
        assert scopes[0] == scopes[1]
    return atomic, naive, totals, graph


def components(graph):
    unseen = set(graph)
    while unseen:
        start = unseen.pop()
        group = {start}
        stack = [start]
        while stack:
            for k in graph[stack.pop()] & unseen:
                unseen.remove(k)
                group.add(k)
                stack.append(k)
        yield frozenset(group)


def audit():
    (a, bad0, t0, g), (b, bad1, t1, h) = map(read_year, [2020, 2025])
    full = {k: g.get(k, set()) | h.get(k, set()) for k in g.keys() | h.keys()}
    parts = [{k: s for s in components(net) for k in s} for net in (g, h)]
    changed = []
    ref = {}
    for group in components(full):
        if not group.intersection(a) or not group.intersection(b):
            continue
        if {parts[0][k] for k in group if k in a} != {parts[1][k] for k in group if k in b}:
            changed.append(len(group))
        uid = ("G:" if len(group) > 1 else "") + min(group)
        ref[uid] = [
            tuple(map(sum, zip(*(year[k] for k in group if k in year), strict=True)))
            for year in (a, b)
        ]
    print(
        "atomic/inter/union/changed",
        len(a),
        len(b),
        len(a.keys() & b.keys()),
        len(a.keys() | b.keys()),
        len(changed),
        sum(changed),
    )
    result = pl.read_ipc("data/processed/phase0_2020_2025.arrow").filter(
        pl.col("stat_status").is_in(["standalone", "merged"])
    )
    assert set(ref) == set(result["unit_id"])
    cols = [
        "pop_total",
        "pop_0_9",
        "pop_age_unknown",
        "pop_0_14",
        "pop_30_44",
        "pop_65_plus",
        "hh_total",
        "hh_apartment",
    ]
    for row in result.iter_rows(named=True):
        uid = row["unit_id"]
        assert row["stat_status"] == ("merged" if uid.startswith("G:") else "standalone")
        for y, v in zip([2020, 2025], ref[uid], strict=True):
            assert v == tuple(row[f"{c}_{y}"] for c in cols), uid
    for pref in [*CITIES, ""]:
        items = [v for k, v in ref.items() if k.removeprefix("G:").startswith(pref)]
        print(
            pref or "all",
            len(items),
            "standalone",
            sum(k.startswith(pref) and not k.startswith("G:") for k in ref),
        )
        for i, t in enumerate([t0, t1]):
            print(
                "pop covered/L1, U all, U comparable, median",
                sum(x[i][0] for x in items),
                sum(v[0] for k, v in t.items() if k.startswith(pref)),
                sum(v[2] for k, v in t.items() if k.startswith(pref)),
                sum(x[i][2] for x in items),
                median(x[i][2] for x in items),
            )
        for j in [1, 3, 4, 5]:
            print(
                j,
                Counter(
                    "+"
                    if y[j] > x[j] + x[2]
                    else "-"
                    if y[j] + y[2] < x[j]
                    else "="
                    if y[j] == x[j] and not x[2] + y[2]
                    else "?"
                    for x, y in items
                ),
            )
    common = bad0.keys() & bad1.keys()
    print(
        "naive errors",
        [
            sum(d[k][0] for k in common) - sum(r[0] for r in t.values())
            for d, t in [(bad0, t0), (bad1, t1)]
        ],
    )
    for j, direction in [(0, -1), (0, 1), (1, -1)]:

        def top(s, direction=direction):
            return set(sorted(s, key=lambda uid: (direction * s[uid], uid))[:20])

        target = top({k: y[j] - x[j] for k, (x, y) in ref.items()})
        naive = top(
            {
                k: (sum(bad1[k][1:3]) - sum(bad0[k][1:3]) if j else bad1[k][0] - bad0[k][0])
                for k in common
                if j or (bad0[k][-1] and bad1[k][-1])
            }
        )
        clean = {k: b[k][j] - a[k][j] for k in a.keys() & b.keys() if not g[k] and not h[k]}
        print(
            "naive/clean overlaps, clean N",
            len(target & naive),
            len(target & top(clean)),
            len(clean),
        )
    return ref


if __name__ == "__main__":
    audit()
