"""Render measured values from the most recent completed benchmark."""

import json
from pathlib import Path

rows = json.loads(Path("data/processed/fair.json").read_text())
assert set(rows) == {"300000", "1000000", "3000000"}
lines = [
    "# 検索ベンチマーク詳細",
    "",
    "単位は時間がms、最大常駐メモリがMiB。手順と解釈は [概要](benchmark_report.md)。",
]
for n, group in rows.items():
    lines += [
        "",
        f"## {int(n):,} 行",
        "",
        "方式 | 初回読込 | 再読込 | 索引 | 検索時ピーク | 全体ピーク | CSV | Excel",
        "---|---:|---:|---:|---:|---:|---:|---:",
    ]
    for r in group:
        lines.append(
            " | ".join(
                map(
                    str,
                    [r[k] for k in ["engine", "read", "reload", "prep", "rss", "peak"]] + r["io"],
                )
            )
        )
    for i, case in enumerate(group[0]["results"]):
        lines += [
            "",
            f"### {case['label']}　{case['total']:,}件（{case['total'] / int(n):.2%}）",
            "",
            "方式 | 初回 | 検索 p50 | p95 | p99 | 表込み p50 | p95 | p99",
            "---|---:|---:|---:|---:|---:|---:|---:",
        ]
        for r in group:
            q = r["results"][i]
            assert q["ids"] == case["ids"] and q["total"] == case["total"]
            lines.append(
                " | ".join(map(str, [r["engine"], q["first"], *q["times"][0], *q["times"][1]]))
            )
Path("docs/benchmark_details.md").write_text("\n".join(lines) + "\n")
