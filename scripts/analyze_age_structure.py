"""Phase 2.5 / 2.5.1 reproducible age-unknown structure analysis (manifest-driven).

All URLs, statInfIds, and SHA-256 digests are loaded from `manifests/census_2025.json`
— NEVER hardcoded inside this script. Generates:
- `data/processed/imputation_profiles_2025.json` (used by `db.imputation_profile()`)
- `data/processed/phase2_5_1_profiles.md`

"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import polars as pl

from machi.compare.imputation_profile import compute_small_area_profile
from machi.ingest.manifest import ManifestEntry, ensure_manifest_file, load_manifest
from machi.normalize.census_parser import _parse_stat_int_expr, _read_estat_csv_raw, parse_age_table

MANIFEST_PATH = Path("manifests/census_2025.json")

AGE_BANDS_21: tuple[str, ...] = (
    "pop_0_4",
    "pop_5_9",
    "pop_10_14",
    "pop_15_19",
    "pop_20_24",
    "pop_25_29",
    "pop_30_34",
    "pop_35_39",
    "pop_40_44",
    "pop_45_49",
    "pop_50_54",
    "pop_55_59",
    "pop_60_64",
    "pop_65_69",
    "pop_70_74",
    "pop_75_79",
    "pop_80_84",
    "pop_85_89",
    "pop_90_94",
    "pop_95_99",
    "pop_100_plus",
)

BAND_LABELS: dict[str, str] = {
    "pop_0_4": "0〜4歳",
    "pop_5_9": "5〜9歳",
    "pop_10_14": "10〜14歳",
    "pop_15_19": "15〜19歳",
    "pop_20_24": "20〜24歳",
    "pop_25_29": "25〜29歳",
    "pop_30_34": "30〜34歳",
    "pop_35_39": "35〜39歳",
    "pop_40_44": "40〜44歳",
    "pop_45_49": "45〜49歳",
    "pop_50_54": "50〜54歳",
    "pop_55_59": "55〜59歳",
    "pop_60_64": "60〜64歳",
    "pop_65_69": "65〜69歳",
    "pop_70_74": "70〜74歳",
    "pop_75_79": "75〜79歳",
    "pop_80_84": "80〜84歳",
    "pop_85_89": "85〜89歳",
    "pop_90_94": "90〜94歳",
    "pop_95_99": "95〜99歳",
    "pop_100_plus": "100歳以上",
}

FOCUS_CITIES: list[tuple[str, str, str, str, tuple[str, ...], str]] = [
    ("hirakata", "枚方市", "27", "大阪府", ("27210",), "不詳率が高い地域（内部）"),
    ("takatsuki", "高槻市", "27", "大阪府", ("27207",), "同一府内の近隣比較（内部）"),
    ("osaka_chuo", "大阪市中央区", "27", "大阪府", ("27128",), "都心部の比較（内部）"),
    (
        "sapporo",
        "札幌市",
        "01",
        "北海道",
        tuple(f"0110{i}" for i in range(1, 10)) + ("01110",),
        "子ども配分率が極端に低い地域（内部）",
    ),
    ("asahikawa", "旭川市", "01", "北海道", ("01204",), "北海道内の比較（内部）"),
    ("kitahiroshima", "北広島市", "01", "北海道", ("01234",), "郊外住宅地との比較（内部）"),
    ("tama", "多摩市", "13", "東京都", ("13224",), "不詳率が極めて低い地域（内部）"),
    ("hachioji", "八王子市", "13", "東京都", ("13201",), "高不詳・高補完の特異自治体（内部）"),
    ("kyoto_sakyo", "京都市左京区", "26", "京都府", ("26103",), "外部検証（新規都道府県）"),
    ("fukuoka_chuo", "福岡市中央区", "40", "福岡県", ("40133",), "外部検証（新規都道府県）"),
]


def _resolve_asset(manifest: dict[str, ManifestEntry], key: str) -> Path:
    return ensure_manifest_file(manifest[key], allow_download=True)


def _pref_paths(manifest: dict[str, ManifestEntry], pref: str) -> dict[str, Path]:
    raw_age_key = (
        f"2025_raw_{pref}_age" if f"2025_raw_{pref}_age" in manifest else f"2025_raw_{pref}_t3"
    )
    hou_key = (
        f"2025_raw_{pref}_housing"
        if f"2025_raw_{pref}_housing" in manifest
        else f"2025_raw_{pref}_t8-1"
    )
    return {
        "raw_age": _resolve_asset(manifest, raw_age_key),
        "imp_age": _resolve_asset(manifest, f"2025_official_{pref}_t3"),
        "t81": _resolve_asset(manifest, hou_key),
        "t51": _resolve_asset(manifest, f"2025_raw_{pref}_t5-1"),
        "t52": _resolve_asset(manifest, f"2025_raw_{pref}_t5-2"),
    }


def _spearman(x: np.ndarray, y: np.ndarray) -> float | None:
    mask = np.isfinite(x) & np.isfinite(y)
    if mask.sum() < 5:
        return None
    xv, yv = x[mask], y[mask]
    if np.ptp(xv) == 0 or np.ptp(yv) == 0:
        return None
    xr = pl.Series(xv).rank().to_numpy().astype(float)
    yr = pl.Series(yv).rank().to_numpy().astype(float)
    return float(np.corrcoef(xr, yr)[0, 1])


def _load_hh_features_level1(paths: dict[str, Path]) -> pl.DataFrame:
    t51 = _read_estat_csv_raw(paths["t51"]).filter(pl.col("地域階層レベル") == "1")
    f51 = t51.select(
        pl.col("市区町村コード").str.strip_chars().str.zfill(5).alias("city_code"),
        _parse_stat_int_expr("総数_duplicated_0").alias("hh51_pop_total"),
        _parse_stat_int_expr("一般世帯_duplicated_0").alias("hh51_pop_general"),
        _parse_stat_int_expr("施設等の世帯_duplicated_0").alias("hh51_pop_institutional"),
    )
    t52 = _read_estat_csv_raw(paths["t52"]).filter(pl.col("地域階層レベル") == "1")
    f52 = t52.select(
        pl.col("市区町村コード").str.strip_chars().str.zfill(5).alias("city_code"),
        _parse_stat_int_expr("総数").alias("hh52_general_total"),
        _parse_stat_int_expr("世帯人員が1人").alias("hh52_single"),
    )
    t81 = _read_estat_csv_raw(paths["t81"]).filter(pl.col("地域階層レベル") == "1")
    f81 = t81.select(
        pl.col("市区町村コード").str.strip_chars().str.zfill(5).alias("city_code"),
        _parse_stat_int_expr("うち主世帯").alias("hh81_main"),
        _parse_stat_int_expr("一戸建").alias("hh81_detached"),
        _parse_stat_int_expr("共同住宅").alias("hh81_apartment"),
    )
    return f51.join(f52, on="city_code", how="inner").join(f81, on="city_code", how="inner")


def _load_city_level1_pair(paths: dict[str, Path]) -> pl.DataFrame:
    _, raw_tot, _ = parse_age_table(paths["raw_age"], 2025)
    _, imp_tot, _ = parse_age_table(paths["imp_age"], 2025, official=True)

    joined = raw_tot.select(
        "city_code",
        "pref_name",
        "municipality",
        pl.col("pop_total").alias("pop_total_raw"),
        pl.col("pop_age_unknown").alias("age_unknown"),
        pl.col("pop_known_age").alias("pop_known"),
        *[pl.col(b).alias(f"{b}_raw") for b in AGE_BANDS_21],
    ).join(
        imp_tot.select(
            "city_code",
            pl.col("pop_total").alias("pop_total_imp"),
            pl.col("pop_age_unknown").alias("age_unknown_imp"),
            *[pl.col(b).alias(f"{b}_imp") for b in AGE_BANDS_21],
        ),
        on="city_code",
        how="inner",
    )
    assert len(joined) == len(raw_tot) == len(imp_tot)
    assert int((joined["pop_total_raw"] - joined["pop_total_imp"]).abs().sum()) == 0

    inc_exprs = [(pl.col(f"{b}_imp") - pl.col(f"{b}_raw")).alias(f"{b}_inc") for b in AGE_BANDS_21]
    joined = joined.with_columns(inc_exprs).with_columns(
        (pl.col("pop_0_4_raw") + pl.col("pop_5_9_raw")).alias("c09_raw"),
        (pl.col("pop_0_4_imp") + pl.col("pop_5_9_imp")).alias("c09_imp"),
        (pl.col("pop_0_4_inc") + pl.col("pop_5_9_inc")).alias("c09_inc"),
        pl.col("pop_10_14_inc").alias("c1014_inc"),
        pl.sum_horizontal(
            [
                f"{b}_inc"
                for b in (
                    "pop_15_19",
                    "pop_20_24",
                    "pop_25_29",
                    "pop_30_34",
                    "pop_35_39",
                    "pop_40_44",
                    "pop_45_49",
                    "pop_50_54",
                    "pop_55_59",
                    "pop_60_64",
                )
            ]
        ).alias("c1564_inc"),
        pl.sum_horizontal(
            [
                f"{b}_inc"
                for b in (
                    "pop_65_69",
                    "pop_70_74",
                    "pop_75_79",
                    "pop_80_84",
                    "pop_85_89",
                    "pop_90_94",
                    "pop_95_99",
                    "pop_100_plus",
                )
            ]
        ).alias("c65p_inc"),
    )
    joined = joined.with_columns(
        (pl.col("age_unknown") / pl.col("pop_total_raw")).alias("unknown_rate"),
        pl.when(pl.col("age_unknown") > 0)
        .then(pl.col("c09_inc") / pl.col("age_unknown"))
        .otherwise(None)
        .alias("c09_imp_share"),
        pl.when(pl.col("age_unknown") > 0)
        .then(pl.col("c65p_inc") / pl.col("age_unknown"))
        .otherwise(None)
        .alias("c65p_imp_share"),
        pl.when(pl.col("pop_known") > 0)
        .then(pl.col("c09_raw") / pl.col("pop_known"))
        .otherwise(None)
        .alias("c09_known_share"),
        pl.when(pl.col("pop_known") > 0)
        .then(pl.col("c09_raw") + pl.col("age_unknown") * pl.col("c09_raw") / pl.col("pop_known"))
        .otherwise(None)
        .alias("c09_prop_est"),
    )
    joined = joined.with_columns(
        (pl.col("c09_imp") - pl.col("c09_raw")).abs().alias("raw_abs_err_c09"),
        (pl.col("c09_prop_est") - pl.col("c09_imp")).abs().alias("prop_abs_err_c09"),
    )
    hh = _load_hh_features_level1(paths)
    return joined.join(hh, on="city_code", how="inner").with_columns(
        (pl.col("hh51_pop_institutional") / pl.col("hh51_pop_total")).alias("institutional_rate"),
        (pl.col("hh52_single") / pl.col("hh52_general_total")).alias("single_hh_rate"),
        (pl.col("hh81_detached") / pl.col("hh81_main")).alias("detached_hh_rate"),
        (pl.col("hh81_apartment") / pl.col("hh81_main")).alias("apartment_hh_rate"),
    )


def _compute_focus_profile(
    label: str,
    paths: dict[str, Path],
    city_codes: tuple[str, ...],
    sub_level1: pl.DataFrame,
    indet_rate_pct: float | None,
) -> dict[str, Any]:
    raw_a, _, _ = parse_age_table(paths["raw_age"], 2025, city_codes=city_codes)
    imp_a, _, _ = parse_age_table(paths["imp_age"], 2025, city_codes=city_codes, official=True)
    scope = [
        "raw_key",
        "hierarchy_level",
        "suppression_flag",
        "suppressed_to",
        "merged_from",
        "pop_total",
    ]
    excluded = set(raw_a.join(imp_a, on=scope, how="anti", nulls_equal=True)["raw_key"].to_list())
    ok = (
        raw_a.filter(~pl.col("raw_key").is_in(list(excluded)))
        .filter(pl.col("suppression_flag") != "秘匿地域")
        .select(
            "raw_key",
            pl.col("pop_total").alias("n"),
            pl.col("pop_0_9").alias("raw_c09"),
            pl.col("pop_age_unknown").alias("u"),
            pl.col("pop_known_age").alias("k"),
        )
        .join(
            imp_a.select("raw_key", pl.col("pop_0_9").alias("imp_c09")), on="raw_key", how="inner"
        )
        .filter(pl.col("raw_c09").is_not_null() & pl.col("imp_c09").is_not_null())
    )
    n = ok["n"].to_numpy().astype(float)
    raw_c = ok["raw_c09"].to_numpy().astype(float)
    imp_c = ok["imp_c09"].to_numpy().astype(float)
    u = ok["u"].to_numpy().astype(float)
    k = ok["k"].to_numpy().astype(float)
    prop_c = np.full(len(n), np.nan)
    prop_c[n == 0] = 0.0
    pos_k = k > 0
    prop_c[pos_k] = raw_c[pos_k] * n[pos_k] / k[pos_k]

    prof = compute_small_area_profile(
        label,
        year=2025,
        pop_total=int(sub_level1["pop_total_raw"].sum()),
        age_unknown_total=int(sub_level1["age_unknown"].sum()),
        c09_inc_total=int(sub_level1["c09_inc"].sum()),
        raw_c09=raw_c,
        imp_c09=imp_c,
        prop_c09=prop_c,
        u_arr=u,
        excluded_scope_diff=len(excluded),
        indeterminate_rate_pct=indet_rate_pct,
    )
    prof["city_codes"] = list(city_codes)
    prof["c04_inc"] = int(sub_level1["pop_0_4_inc"].sum())
    prof["c59_inc"] = int(sub_level1["pop_5_9_inc"].sum())
    prof["c1564_imp_share_pct"] = round(
        100.0
        * float(sub_level1["c1564_inc"].sum())
        / max(float(sub_level1["age_unknown"].sum()), 1.0),
        2,
    )
    prof["c65p_imp_share_pct"] = round(
        100.0
        * float(sub_level1["c65p_inc"].sum())
        / max(float(sub_level1["age_unknown"].sum()), 1.0),
        2,
    )
    prof["single_hh_rate_pct"] = round(
        100.0
        * float(sub_level1["hh52_single"].sum())
        / float(sub_level1["hh52_general_total"].sum()),
        1,
    )
    prof["institutional_rate_pct"] = round(
        100.0
        * float(sub_level1["hh51_pop_institutional"].sum())
        / float(sub_level1["hh51_pop_total"].sum()),
        2,
    )
    prof["detached_hh_rate_pct"] = round(
        100.0 * float(sub_level1["hh81_detached"].sum()) / float(sub_level1["hh81_main"].sum()),
        1,
    )
    prof["atomic_total_rows"] = len(raw_a)
    prof["undefined_prop_rows"] = int(np.sum(~np.isfinite(prop_c)))
    return prof


def main() -> None:
    manifest = load_manifest(MANIFEST_PATH)
    pdf_path = _resolve_asset(manifest, "im_method_2025_pdf")
    pdf_sha = manifest["im_method_2025_pdf"].sha256

    pref_files = {p: _pref_paths(manifest, p) for p in ("01", "13", "26", "27", "40")}
    s1 = pl.concat([_load_city_level1_pair(pref_files[p]) for p in ("01", "13", "27")])
    assert len(s1) == 322
    all5 = pl.concat(
        [s1, _load_city_level1_pair(pref_files["26"]), _load_city_level1_pair(pref_files["40"])]
    )

    # Hachioji concentration metrics (included vs excluded).
    tokyo = s1.filter(pl.col("city_code").str.starts_with("13"))
    tokyo_no_h = tokyo.filter(pl.col("city_code") != "13201")
    s1_no_h = s1.filter(pl.col("city_code") != "13201")
    h_row = s1.filter(pl.col("city_code") == "13201")
    h_c09 = int(h_row["c09_inc"][0])
    h_u = int(h_row["age_unknown"][0])
    tokyo_c09 = int(tokyo["c09_inc"].sum())
    s1_c09 = int(s1["c09_inc"].sum())

    # Simple mean vs weighted mean across 322 municipalities with U > 0.
    s1_pos_u = s1.filter(pl.col("age_unknown") > 0)
    simple_mean_322 = round(100.0 * float(s1_pos_u["c09_imp_share"].mean()), 3)
    weighted_mean_322 = round(
        100.0 * float(s1_pos_u["c09_inc"].sum() / s1_pos_u["age_unknown"].sum()), 3
    )
    weighted_mean_no_h = round(
        100.0 * float(s1_no_h["c09_inc"].sum() / s1_no_h["age_unknown"].sum()), 3
    )

    concentration = {
        "hachioji_c09_inc": h_c09,
        "hachioji_age_unknown": h_u,
        "tokyo_c09_inc_total": tokyo_c09,
        "hachioji_share_of_tokyo_c09_pct": round(100.0 * h_c09 / tokyo_c09, 2),
        "three_pref_c09_inc_total": s1_c09,
        "hachioji_share_of_three_pref_c09_pct": round(100.0 * h_c09 / s1_c09, 2),
        "tokyo_c09_rate_with_hachioji_pct": round(
            100.0 * tokyo_c09 / int(tokyo["age_unknown"].sum()), 3
        ),
        "tokyo_c09_rate_without_hachioji_pct": round(
            100.0 * int(tokyo_no_h["c09_inc"].sum()) / int(tokyo_no_h["age_unknown"].sum()), 3
        ),
        "three_pref_simple_mean_c09_pct": simple_mean_322,
        "three_pref_weighted_mean_c09_pct": weighted_mean_322,
        "three_pref_weighted_mean_without_hachioji_pct": weighted_mean_no_h,
    }

    # Optional indeterminate rates from Phase 0 cache.
    indet_map: dict[str, float] = {}
    phase0_cache = Path("data/processed/phase0_2020_2025.arrow")
    if phase0_cache.exists():
        from machi import Machi

        db = Machi.load(phase0_cache)
        for mkey, mname in (("hirakata", "枚方市"), ("tama", "多摩市"), ("sapporo", "札幌市")):
            c = db.compare(2020, 2025).sensitivity_curve(
                metric="child_delta", municipality=mname, shares=(1.0,)
            )
            val = c["indeterminate_rate_pct"][0]
            if val is not None:
                indet_map[mkey] = float(val)

    profiles: dict[str, dict[str, Any]] = {}
    for pkey, label, pref, pref_name, ccodes, role in FOCUS_CITIES:
        sub = all5.filter(pl.col("city_code").is_in(list(ccodes)))
        prof = _compute_focus_profile(label, pref_files[pref], ccodes, sub, indet_map.get(pkey))
        prof["pref_name"] = pref_name
        prof["role"] = role
        profiles[pkey] = prof

    # Persist machine-readable profiles for `db.imputation_profile()`.
    profiles_out = Path("data/processed/imputation_profiles_2025.json")
    profiles_out.parent.mkdir(parents=True, exist_ok=True)
    profiles_out.write_text(
        json.dumps(
            {
                "year": 2025,
                "manifest": str(MANIFEST_PATH),
                "im_method_pdf": str(pdf_path),
                "im_method_pdf_sha256": pdf_sha,
                "concentration": concentration,
                "profiles": profiles,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    # Also update data/processed/phase2_5_1_profiles.md with Hachioji concentration & 5% exceedance!
    u_total = float(s1["age_unknown"].sum())
    residual_u = int(s1["age_unknown_imp"].sum())
    zero_c09_u100 = s1.filter((pl.col("age_unknown") >= 100) & (pl.col("c09_inc") == 0))
    zero_c09_u500 = s1.filter((pl.col("age_unknown") >= 500) & (pl.col("c09_inc") == 0))

    lines = [
        "# Phase 2.5 / 2.5.1 年齢不詳構造・公式補完（CANCEIS）横断検証レポート",
        "",
        f"- **一次資料**: 総務省統計局「令和7年国勢調査に関する不詳補完値について」(`im_method_2025.pdf`, SHA-256: `{pdf_sha[:16]}...`)",
        f"- **外部マニフェスト**: `{MANIFEST_PATH}`（URL・`statInfId`・SHA-256 はコード外に分離）",
        "- **再現コマンド**: `python scripts/analyze_age_structure.py`",
        "",
        "## 1. 一次資料で確認した公式補完仕様（観測事実）",
        "",
        "- 2025年の小地域不詳補完値は **`CANCEIS`** による算出（2020年の「あん分等」とは別手法）。",
        "- 2020年の CANCEIS 遡及集計に**小地域集計は含まれていない**。",
        f"- 3都道県322市区町村における補完後の残存不詳: **{residual_u} 人**。",
        "",
        "## 2. 八王子市への極端な集中（含む vs 除外）",
        "",
        "| 指標 | 実測値 |",
        "|---|---:|",
        f"| 3都道県 単純平均（0〜9歳補完配分率, U>0） | {concentration['three_pref_simple_mean_c09_pct']:.3f}% |",
        f"| 3都道県 不詳人数加重平均（八王子市含む） | {concentration['three_pref_weighted_mean_c09_pct']:.3f}% |",
        f"| 3都道県 不詳人数加重平均（八王子市除外） | {concentration['three_pref_weighted_mean_without_hachioji_pct']:.3f}% |",
        f"| 東京都 0〜9歳補完配分率（八王子市含む） | {concentration['tokyo_c09_rate_with_hachioji_pct']:.3f}% |",
        f"| 東京都 0〜9歳補完配分率（八王子市除外） | {concentration['tokyo_c09_rate_without_hachioji_pct']:.3f}% |",
        f"| 八王子市の0〜9歳補完人数 | **{h_c09:,} 人**（東京都全体の **{concentration['hachioji_share_of_tokyo_c09_pct']:.1f}%** / 3都道県全体の **{concentration['hachioji_share_of_three_pref_c09_pct']:.1f}%**） |",
        f"| 不詳100人以上で0〜9歳補完0人の市区町村 | {len(zero_c09_u100)} 件（500人以上で {len(zero_c09_u500)} 件） |",
        "",
        "## 3. 対照10自治体の補完プロファイル・小地域5%超過率（2025年）",
        "",
        "> 5%は**全国共通の推奨値ではなく**、あくまでシナリオ例です。",
        "",
        "| 自治体 | 総人口 | 不詳（率） | 0〜9歳配分率 | U>0小地域 | **5%超** | U≥100小地域 | U≥100で5%超 | 原数値MAE | 比例MAE | 中央値 | p95 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for pkey, _label, *_ in FOCUS_CITIES:
        p = profiles[pkey]
        e5 = p["exceedance_by_threshold"]["0.05"]
        b100 = p["share_by_unknown_bin"].get("100_plus", {"regions": 0, "gt_5pct_count": 0})
        q = p["share_quantiles"]
        med = f"{100 * q['p50_median']:.2f}%" if q["p50_median"] is not None else "—"
        p95 = f"{100 * q['p95']:.2f}%" if q["p95"] is not None else "—"
        lines.append(
            f"| {p['label']} | {p['pop_total']:,} | {p['age_unknown_total']:,} ({p['unknown_rate_pct']:.2f}%) | "
            f"{p['official_c09_share_city_level_pct']:.3f}% | {e5['total_with_u']:,} | "
            f"{e5['count']} ({e5['pct']}%) | {b100['regions']} | {b100['gt_5pct_count']} | "
            f"{p['raw_mae']:.3f} | {p['prop_mae']:.3f} | {med} | {p95} |"
        )
    Path("data/processed/phase2_5_1_profiles.md").write_text(
        "\n".join(lines) + "\n", encoding="utf-8"
    )

    # Compact verification printout.
    print("=== PHASE 2.5.1 MANIFEST-DRIVEN AUDIT ===")
    print("Total unknown (322 munis):", int(u_total))
    print("Concentration:", json.dumps(concentration, ensure_ascii=False))
    for pkey in ("hirakata", "sapporo", "hachioji", "kyoto_sakyo", "fukuoka_chuo"):
        p = profiles[pkey]
        e5 = p["exceedance_by_threshold"]["0.05"]
        b100 = p["share_by_unknown_bin"].get("100_plus", {"regions": 0, "gt_5pct_count": 0})
        print(
            f"  {p['label']}: rate={p['official_c09_share_city_level_pct']:.3f}%, "
            f">5%={e5['count']}/{e5['total_with_u']} ({e5['pct']}%), "
            f"U>=100 >5%={b100['gt_5pct_count']}/{b100['regions']}, "
            f"raw_mae={p['raw_mae']:.3f}, prop_mae={p['prop_mae']:.3f}"
        )


if __name__ == "__main__":
    main()
