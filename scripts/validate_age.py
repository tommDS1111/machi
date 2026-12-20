"""Validate exploratory child counts, without fitting on evaluation labels."""

import hashlib
import urllib.request
from pathlib import Path

import numpy as np
import polars as pl

from machi import PHASE0_MUNICIPALITIES, Machi
from machi.normalize import parse_age_table

OFFICIAL = {
    "01": ("000040528330", "1eaa5027793217a87fad6544ce8be02660eaae83e4722359a8f17ccd5620ca60"),
    "13": ("000040528522", "7b4941308a229d1f9c08cacff67678faa13af348a4aff8768ca1a356ca92c601"),
    "27": ("000040528746", "78117ac57aa9b44e76242f019cde1c9ee9b4ca1193a70895d577869a4a8d839b"),
}


def official(df):
    lookup = {}
    excluded = set()
    for m in PHASE0_MUNICIPALITIES.values():
        sid, digest = OFFICIAL[m.pref_code]
        path = Path(f"data/raw/official/{sid}.csv")
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            urllib.request.urlretrieve(
                f"https://www.e-stat.go.jp/stat-search/file-download?statInfId={sid}&fileKind=1",
                path,
            )
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError("公式補完表の版を再確認してください")
        raw = next(Path(f"data/raw/estat/2025/{m.pref_code}").glob("age*.csv"))
        a = parse_age_table(raw, 2025, city_codes=m.city_codes)[0]
        b = parse_age_table(path, 2025, city_codes=m.city_codes, official=True)[0]
        scope = [
            "raw_key",
            "hierarchy_level",
            "suppression_flag",
            "suppressed_to",
            "merged_from",
            "pop_total",
        ]
        assert set(a["raw_key"]) == set(b["raw_key"])
        excluded.update(a.join(b, on=scope, how="anti", nulls_equal=True)["raw_key"])
        assert b["pop_age_unknown"].sum() == 0
        lookup.update(b.select("raw_key", "pop_0_9").rows_by_key("raw_key", unique=True))
    return np.array(
        [
            np.nan
            if excluded.intersection(ks.split(";"))
            else sum(lookup[k][0] or 0 for k in ks.split(";"))
            for ks in df["member_keys_2025"]
        ]
    )


def metrics(pred, ref):
    valid = np.isfinite(pred) & np.isfinite(ref)
    p, r = pred[valid], ref[valid]
    err = p - r
    mae = np.abs(err).mean()
    rmse = np.sqrt((err**2).mean())
    wape = 100 * np.abs(err).sum() / np.abs(r).sum() if np.abs(r).sum() else np.nan
    rho = (
        np.corrcoef(pl.Series(p).rank(), pl.Series(r).rank())[0, 1]
        if np.ptp(p) and np.ptp(r)
        else np.nan
    )

    def overlap(n):
        if len(r) < n or not np.ptp(r):
            return "—"
        return str(
            len(
                set(np.argsort(-p, kind="stable")[:n])
                & set(np.argsort(-r.astype(float), kind="stable")[:n])
            )
        )

    return f"{len(p)} | {mae:.3f} | {rmse:.3f} | {wape:.2f} | {rho:.5f} | {overlap(20)} | {overlap(100)}"


def main():
    df = Machi.load().compare().to_polars().sort("unit_id")
    target = official(df)
    n, x, u, local = [
        df[c + "_2025"].to_numpy()
        for c in ["pop_total", "pop_0_9", "pop_age_unknown", "child_estimated"]
    ]
    unknown = u / np.maximum(n, 1)
    pref = np.array([cc[:2] for cc in df["city_code"]])
    city = x.astype(float)
    for p in OFFICIAL:
        mask = pref == p
        city[mask] += u[mask] * x[mask].sum() / (n[mask] - u[mask]).sum()
    target[~np.isfinite(local)] = np.nan
    lines = [
        "# 0〜9歳の検証結果",
        "",
        "区分 | N | MAE 人 | RMSE 人 | WAPE % | Spearman | Top20 件 | Top100 件",
        "---|---:|---:|---:|---:|---:|---:|---:",
    ]
    for label, pred in [("原数値", x), ("市比例", city), ("地域比例", local)]:
        lines.append(f"{label} | " + metrics(pred, target))
    for label, mask in [
        ("札幌", pref == "01"),
        ("多摩", pref == "13"),
        ("枚方", pref == "27"),
        ("無人", n == 0),
        ("1〜299人", (n > 0) & (n < 300)),
        ("300〜999人", (n >= 300) & (n < 1000)),
        ("1000人以上", n >= 1000),
        ("不詳なし", (n > 0) & (u == 0)),
        ("0超〜2%未満", (u > 0) & (unknown < 0.02)),
        ("2〜5%未満", (unknown >= 0.02) & (unknown < 0.05)),
        ("5%以上", unknown >= 0.05),
        ("不詳あり", u > 0),
    ]:
        if np.any(mask):
            lines.append(f"{label} | " + metrics(local[mask], target[mask]))
    for label, mask in [("札幌", pref == "01"), ("多摩", pref == "13"), ("枚方", pref == "27")]:
        lines.append(f"{label} 原数値 | " + metrics(x[mask], target[mask]))
    rng = np.random.default_rng(42)
    for label, rate in [("ランダム", 0.07), ("子偏重", 0.21)]:
        totals = []
        for _ in range(50):
            pairs = []
            for y in (2020, 2025):
                k = df[f"pop_known_age_{y}"].to_numpy()
                c = df[f"pop_0_9_{y}"].to_numpy()
                left = c - rng.binomial(c, rate)
                known = left + k - c - rng.binomial(k - c, 0.07)
                est = np.divide(left * k, known, out=np.full(len(c), np.nan), where=known > 0)
                est[k == 0] = 0
                pairs.append((c, est, left))
            (a, p, raw0), (b, q, raw1) = pairs
            totals.append((b, q, raw1, b - a, q - p, raw1 - raw0))
        b, q, raw1, delta, est, rawdelta = map(np.concatenate, zip(*totals, strict=True))
        for method, pred, change in [("原数値", raw1, rawdelta), ("地域比例", q, est)]:
            ok = np.isfinite(change)
            acc = np.mean(np.sign(change[ok]) == np.sign(delta[ok]))
            lines.append(
                f"{label} {method}（方向 {acc:.2%}、N={ok.sum()}） | "
                + metrics(pred, b).rsplit(" | ", 2)[0]
                + " | — | —"
            )
    lines.extend(
        [
            "",
            f"比較対象 {len(df)}、公式値が原数値〜原数値＋不詳の範囲外 {np.sum((target < x) | (target > x + u))}。地域比例が未定義 {np.isnan(local).sum()}。",
        ]
    )
    Path("data/processed/age_metrics.md").write_text("\n".join(lines).replace("nan", "—") + "\n")


if __name__ == "__main__":
    main()
