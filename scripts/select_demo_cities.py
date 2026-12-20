"""Select designated cities using e-Stat census table 2-3, before rounding."""

import hashlib
import json
from fractions import Fraction
from pathlib import Path
from urllib.request import urlopen

import openpyxl

RANKS = (1, 3, 5, 7, 9, 12, 14, 16, 18, 20)
DATA = Path("docs/demo/data")
URL = "https://www.e-stat.go.jp/stat-search/file-download?statInfId={}&fileKind={}"


def asset(sid, kind, expected):
    url = URL.format(sid, kind)
    path = Path("data/raw/demo") / (sid + (".csv" if kind else ".xlsx"))
    path.parent.mkdir(exist_ok=True, parents=True)
    if not path.exists():
        with urlopen(url, timeout=120) as response:
            content = response.read()
        if hashlib.sha256(content).hexdigest() != expected:
            raise ValueError(f"Unexpected revision: {url}")
        path.write_bytes(content)
    if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise ValueError(f"Check {path} against {url}")
    return path


def rank_cities(rows):
    if len(rows) != 20 or len({r[0] for r in rows}) != 20:
        raise ValueError("Expected 20 distinct designated cities")
    ordered = sorted(rows, key=lambda r: (Fraction(r[3], r[2]), r[0]))
    return [
        dict(
            rank=i,
            code=code,
            name=name,
            population=n,
            unknown=u,
            rate_pct=round(100 * u / n, 6),
            selected=i in RANKS,
        )
        for i, (code, name, n, u) in enumerate(ordered, 1)
    ]


def select():
    sid = "000040506427"
    digest = "d0d25e19f05c37d690eee0ea93b426605e934f92ea37fd171a56a6f52d826e0c"
    pins = json.loads(Path("manifests/demo_sources.json").read_text(encoding="utf-8"))
    book = openpyxl.load_workbook(asset(sid, 0, digest), read_only=True, data_only=True)
    rows = []
    for i, row in enumerate(book["b02_03"].values):
        if i == 7 and (row[4], row[28]) != ("00_総数", "24_年齢「不詳」"):
            raise ValueError("Unexpected table 2-3 columns")
        if row[:3] == ("0_国籍総数", "0_総数", "1"):
            code, name = row[3].split("_")
            if code != "13100":
                rows.append((code, name, row[4], row[28]))
    book.close()
    return dict(
        source="総務省統計局 令和7年国勢調査 人口等基本集計 原数値 第2-3表",
        statInfId=sid,
        **pins["tables"]["selection"],
        retrieved_at=pins["retrieved_at"][sid],
        url=URL.format(sid, 0),
        sha256=digest,
        as_of="2025-10-01",
        conditions="国籍総数・男女総数、地域識別コード1から特別区部13100を除く。年齢不詳人口÷総人口の有理数昇順、同率時は市コード昇順。表示は百分率小数6桁。",
        command="python scripts/select_demo_cities.py",
        ranks=RANKS,
        cities=rank_cities(rows),
    )


if __name__ == "__main__":
    DATA.mkdir(parents=True, exist_ok=True)
    (DATA / "selection_manifest.json").write_text(
        json.dumps(select(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
