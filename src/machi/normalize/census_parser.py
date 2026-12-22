"""Vectorized e-Stat Census small-area CSV parser (2020 & 2025 schemas).

Handles real-world e-Stat quirks discovered in Phase 0:
- Files are encoded in cp932 even when HTTP headers declare UTF-8.
- Header row is preceded by title/footnote lines and detected dynamically.
- 2025 inserts `政令市・郡・振興局名` between `都道府県名` and `市区町村名` and uses
  `"-"` where 2020 uses `""`.
- Numeric `"-"`: zero / not applicable; `"X"`: suppressed.
- Hierarchy levels 1/2/3/4 coexist: level 3 (`大字・町`) can itself be a merge
  target (`合算地域あり`) absorbing its level 4 (`字・丁目`) children.
- Every municipality is reconciled against its level 1 total (`L1`).
"""

from __future__ import annotations

import io
import operator
from dataclasses import dataclass
from functools import reduce
from pathlib import Path

import polars as pl

from machi.cohorts import AGE_COHORTS

AGE_BAND_MAP: dict[str, str] = {
    "総数": "pop_total",
    "0～4歳": "pop_0_4",
    "5～9歳": "pop_5_9",
    "10～14歳": "pop_10_14",
    "15～19歳": "pop_15_19",
    "20～24歳": "pop_20_24",
    "25～29歳": "pop_25_29",
    "30～34歳": "pop_30_34",
    "35～39歳": "pop_35_39",
    "40～44歳": "pop_40_44",
    "45～49歳": "pop_45_49",
    "50～54歳": "pop_50_54",
    "55～59歳": "pop_55_59",
    "60～64歳": "pop_60_64",
    "65～69歳": "pop_65_69",
    "70～74歳": "pop_70_74",
    "75～79歳": "pop_75_79",
    "80～84歳": "pop_80_84",
    "85～89歳": "pop_85_89",
    "90～94歳": "pop_90_94",
    "95～99歳": "pop_95_99",
    "100歳以上": "pop_100_plus",
    "年齢「不詳」": "pop_age_unknown",
    "（再掲）15歳未満": "pop_0_14_reported",
    "（再掲）15～64歳": "pop_15_64_reported",
    "（再掲）65歳以上": "pop_65_plus_reported",
    "（再掲）75歳以上": "pop_75_plus_reported",
}

HOUSING_COL_MAP: dict[str, str] = {
    "総数": "hh_total",
    "うち住宅に住む一般世帯": "hh_in_housing",
    "うち主世帯": "hh_main",
    "一戸建": "hh_detached",
    "長屋建": "hh_tenement",
    "共同住宅": "hh_apartment",
    "共同住宅（1・2階建）": "hh_apt_1_2",
    "共同住宅（3～5階建）": "hh_apt_3_5",
    "共同住宅（6～10階建）": "hh_apt_6_10",
    "共同住宅（11階建以上）": "hh_apt_11_plus",
    "その他": "hh_other",
}


@dataclass(frozen=True)
class ReconciliationReport:
    """Reconciliation result verifying leaf sum equals municipality level-1 total."""

    city_code: str
    year: int
    table_key: str
    total_l1: int
    leaf_sum: int
    diff: int
    ok: bool


def _read_estat_csv_raw(
    path: Path, *, year: int | None = None, official: bool = False
) -> pl.DataFrame:
    """Decode cp932 CSV, dynamically locate header row, and load all columns as Utf8."""
    raw_bytes = path.read_bytes()
    text = raw_bytes.decode("cp932", errors="strict")
    lines = text.splitlines()

    import unicodedata

    title = unicodedata.normalize("NFKC", lines[0] if lines else "")
    if ("不詳補完" in title) != official:
        raise ValueError("原数値と不詳補完値の区分が違います")
    if year is not None and (
        year not in (2020, 2025) or ("令和" in title and f"令和{year - 2018}年" not in title)
    ):
        raise ValueError("調査年が一致しません")
    header_idx: int | None = None
    for i, line in enumerate(lines[:30]):
        if "市区町村コード" in line and "町丁字コード" in line:
            header_idx = i
            break
    if header_idx is None:
        raise ValueError(f"Could not detect e-Stat header row in {path}")

    body = "\n".join(lines[header_idx:])
    # Deduplicate empty / "-" placeholder column names to satisfy Polars.
    df = pl.read_csv(
        io.StringIO(body),
        infer_schema=False,
        null_values=[],
    )
    # Strip whitespace from column names.
    df = df.rename({c: c.strip() for c in df.columns})
    return df


def _clean_text_expr(col_name: str, dash_is_empty: bool = True) -> pl.Expr:
    expr = pl.col(col_name).cast(pl.Utf8).fill_null("").str.strip_chars()
    if dash_is_empty:
        expr = pl.when(expr == "-").then(pl.lit("")).otherwise(expr)
    return expr


def _parse_stat_int_expr(col_name: str) -> pl.Expr:
    """Parse e-Stat integer cell: '-' -> 0, 'X'/'' -> null, digits -> Int64."""
    s = pl.col(col_name).cast(pl.Utf8).fill_null("").str.strip_chars()
    return (
        pl.when(s == "-")
        .then(pl.lit(0, dtype=pl.Int64))
        .when((s == "") | (s == "X") | (s == "x") | (s == "…"))
        .then(pl.lit(None, dtype=pl.Int64))
        .otherwise(s.cast(pl.Int64, strict=False))
    )


def _normalize_common_meta(df: pl.DataFrame, year: int) -> pl.DataFrame:
    """Normalize area identification and suppression metadata across 2020/2025 schemas."""
    has_sub_pref = "政令市・郡・振興局名" in df.columns
    sub_pref_expr = (
        _clean_text_expr("政令市・郡・振興局名") if has_sub_pref else pl.lit("", dtype=pl.Utf8)
    )
    return df.with_columns(
        pl.lit(year, dtype=pl.Int32).alias("year"),
        _clean_text_expr("市区町村コード", dash_is_empty=False).str.zfill(5).alias("city_code"),
        _clean_text_expr("町丁字コード", dash_is_empty=True).alias("area_code"),
        _clean_text_expr("地域階層レベル", dash_is_empty=True)
        .cast(pl.Int8, strict=False)
        .alias("hierarchy_level"),
        _clean_text_expr("秘匿処理", dash_is_empty=True).alias("suppression_flag"),
        _clean_text_expr("秘匿先情報", dash_is_empty=True).alias("suppressed_to"),
        _clean_text_expr("合算地域", dash_is_empty=True).alias("merged_from"),
        _clean_text_expr("都道府県名", dash_is_empty=True).alias("pref_name"),
        sub_pref_expr.alias("sub_pref_name"),
        _clean_text_expr("市区町村名", dash_is_empty=True).alias("municipality"),
        _clean_text_expr("大字・町名", dash_is_empty=True).alias("town_name"),
        _clean_text_expr("字・丁目名", dash_is_empty=True).alias("sub_area_name"),
    ).with_columns(
        (pl.col("town_name") + pl.col("sub_area_name")).alias("area_name"),
        (pl.col("city_code") + "_" + pl.col("area_code")).alias("raw_key"),
    )


def _select_atomic_rows(df: pl.DataFrame) -> pl.DataFrame:
    """Annotate each row with `is_atomic` (true leaf publishing unit) avoiding double counting.

    Verified against all 322 municipalities x 2 years (644 tables) in Hokkaido/Tokyo/Osaka:
    - level 2: always atomic
    - level 3: atomic iff no level-4 child exists OR itself is `合算地域あり`
    - level 4: atomic iff its 4-char parent code is NOT a `合算地域あり` level-3 row
    """
    if (
        df.is_empty()
        or df["raw_key"].n_unique() != df.height
        or df.filter(
            ~pl.col("city_code").str.contains(r"^[0-9]{5}$")
            | (pl.col("city_code") == "00000")
            | ~pl.col("hierarchy_level").fill_null(0).is_in([1, 2, 3, 4])
            | (
                (pl.col("hierarchy_level") != 1)
                & ~pl.col("area_code").str.contains(r"^[0-9]{4}([0-9]{2})?$")
            )
        ).height
    ):
        raise ValueError("地域コード、階層、重複または空データを確認してください")
    l4_parents = (
        df.filter((pl.col("hierarchy_level") == 4) & (pl.col("area_code").str.len_chars() >= 4))
        .select(
            "city_code",
            pl.col("area_code").str.slice(0, 4).alias("parent_code"),
        )
        .unique()
        .with_columns(pl.lit(True).alias("_has_l4_child"))
    )
    l3_agg = (
        df.filter((pl.col("hierarchy_level") == 3) & (pl.col("suppression_flag") == "合算地域あり"))
        .select("city_code", pl.col("area_code").alias("parent_code"))
        .unique()
        .with_columns(pl.lit(True).alias("_l3_is_agg"))
    )

    out = df.with_columns(
        pl.when(pl.col("hierarchy_level") == 4)
        .then(pl.col("area_code").str.slice(0, 4))
        .otherwise(pl.col("area_code"))
        .alias("_parent_code")
    )
    out = out.join(
        l4_parents,
        left_on=["city_code", "_parent_code"],
        right_on=["city_code", "parent_code"],
        how="left",
    )
    out = out.join(
        l3_agg,
        left_on=["city_code", "_parent_code"],
        right_on=["city_code", "parent_code"],
        how="left",
    )
    out = out.with_columns(
        pl.col("_has_l4_child").fill_null(False),
        pl.col("_l3_is_agg").fill_null(False),
    )
    out = out.with_columns(
        pl.when(pl.col("hierarchy_level") == 2)
        .then(True)
        .when(pl.col("hierarchy_level") == 3)
        .then((~pl.col("_has_l4_child")) | pl.col("_l3_is_agg"))
        .when(pl.col("hierarchy_level") == 4)
        .then(~pl.col("_l3_is_agg"))
        .otherwise(False)
        .alias("is_atomic")
    ).drop(["_parent_code", "_has_l4_child", "_l3_is_agg"])
    hosts = out.filter(
        (pl.col("hierarchy_level") == 3) & (pl.col("suppression_flag") == "合算地域あり")
    )
    children = {}
    value = "pop_total" if "pop_total" in out else "hh_total"
    for cc, code, dst, count in (
        out.filter((pl.col("hierarchy_level") == 4) & ~pl.col("is_atomic"))
        .select("city_code", "area_code", "suppressed_to", value)
        .iter_rows()
    ):
        if dst != code[:4] and (dst or count != 0):
            raise ValueError("親への合算と子行が一致しません")
        if dst:
            children.setdefault((cc, dst), set()).add(code)
    for cc, code, refs in hosts.select("city_code", "area_code", "merged_from").iter_rows():
        if children.get((cc, code)) != set(refs.split(";")):
            raise ValueError("合算対象の子コード集合が一致しません")
    return out


def parse_age_table(
    csv_path: Path,
    year: int,
    *,
    city_codes: tuple[str, ...] | None = None,
    official: bool = False,
) -> tuple[pl.DataFrame, pl.DataFrame, list[ReconciliationReport]]:
    """Parse e-Stat Table 3 (age 5-year bands, 総数 rows only).

    Returns:
        (atomic_df, city_totals_df, reconciliation_reports)
    """
    raw = _read_estat_csv_raw(csv_path, year=year, official=official)
    required = {
        "男女",
        "総数",
        "0～4歳",
        "5～9歳",
        "10～14歳",
        "30～34歳",
        "35～39歳",
        "40～44歳",
        "年齢「不詳」",
        "（再掲）65歳以上",
    }
    # Allow the documented compact extract, but never accept a partly changed full schema.
    full_bands = set(list(AGE_BAND_MAP)[1:22])
    if (full_bands - required).intersection(raw.columns):
        required.update(full_bands)
        required.add("（再掲）15歳未満")
    if required.difference(raw.columns):
        raise ValueError(f"年齢階級の変更・欠落: {required.difference(raw.columns)}")
    if "男女" in raw.columns:
        raw = raw.filter(_clean_text_expr("男女", dash_is_empty=False) == "総数")

    df = _normalize_common_meta(raw, year)
    if city_codes is not None:
        df = df.filter(pl.col("city_code").is_in(list(city_codes)))

    stat_exprs: list[pl.Expr] = []
    for jp_name, en_name in AGE_BAND_MAP.items():
        if jp_name in df.columns:
            stat_exprs.append(_parse_stat_int_expr(jp_name).alias(en_name))
        else:
            stat_exprs.append(pl.lit(None, dtype=pl.Int64).alias(en_name))

    meta_cols = [
        "year",
        "city_code",
        "area_code",
        "raw_key",
        "hierarchy_level",
        "suppression_flag",
        "suppressed_to",
        "merged_from",
        "pref_name",
        "sub_pref_name",
        "municipality",
        "town_name",
        "sub_area_name",
        "area_name",
    ]
    parsed = df.select(meta_cols + stat_exprs)

    # Derived canonical age cohorts (null preserved when suppressed).
    def _sum_bands_strict(band_cols: tuple[str, ...]) -> pl.Expr:
        return reduce(operator.add, (pl.col(b) for b in band_cols))

    cohort_exprs: list[pl.Expr] = []
    for cohort in AGE_COHORTS:
        band_sum = _sum_bands_strict(cohort.bands)
        if cohort.reported_col is None:
            expr = band_sum
        else:
            expr = (
                pl.when(band_sum.is_not_null())
                .then(band_sum)
                .otherwise(pl.col(cohort.reported_col))
            )
        cohort_exprs.append(expr.cast(pl.Int64).alias(cohort.pop_col))
    cohort_exprs.append((pl.col("pop_total") - pl.col("pop_age_unknown")).alias("pop_known_age"))
    parsed = parsed.with_columns(cohort_exprs)

    with_atomic = _select_atomic_rows(parsed)
    bands = list(AGE_BAND_MAP.values())[1:22]
    if full_bands.issubset(raw.columns):
        valid = with_atomic.filter(pl.col("is_atomic") | (pl.col("hierarchy_level") == 1)).filter(
            pl.col("suppression_flag") != "秘匿地域"
        )
        derived_cols = [c.pop_col for c in AGE_COHORTS]
        check_cols = bands + ["pop_age_unknown", "pop_total", *derived_cols]
        invalid = (
            pl.any_horizontal(pl.col(check_cols).is_null() | (pl.col(check_cols) < 0))
            | (pl.sum_horizontal(bands) != pl.col("pop_known_age"))
            | (
                (pl.col("pop_0_14") + pl.col("pop_15_64") + pl.col("pop_65_plus"))
                != pl.col("pop_known_age")
            )
            | (pl.col("pop_0_9") > pl.col("pop_0_14"))
            | (pl.col("pop_75_plus") > pl.col("pop_65_plus"))
            | (pl.col("pop_30_44") > pl.col("pop_15_64"))
        )
        for cohort in AGE_COHORTS:
            if cohort.reported_col and cohort.reported_jp in raw.columns:
                invalid = invalid | (pl.col(cohort.pop_col) != pl.col(cohort.reported_col))
        if valid.filter(invalid).height:
            raise ValueError("年齢階級・不詳と総数・再掲が不整合です")
    city_totals = with_atomic.filter(pl.col("hierarchy_level") == 1)
    atomic_df = with_atomic.filter(pl.col("is_atomic"))

    reports = _reconcile_totals(city_totals, atomic_df, "pop_total", year, "age")
    if city_codes is not None and set(city_codes) != set(city_totals["city_code"]):
        raise ValueError("指定した市区町村の一部がありません")
    if not all(r.ok for r in reports):
        raise ValueError("市区町村計と公表値の合計が一致しません")
    return atomic_df.with_columns(pl.lit(official).alias("official_imputed")), city_totals, reports


def parse_housing_table(
    csv_path: Path,
    year: int,
    *,
    city_codes: tuple[str, ...] | None = None,
) -> tuple[pl.DataFrame, pl.DataFrame, list[ReconciliationReport]]:
    """Parse e-Stat Table 8-1 (general households by type of building).

    Returns:
        (atomic_df, city_totals_df, reconciliation_reports)
    """
    raw = _read_estat_csv_raw(csv_path, year=year)
    if not {"総数", "うち主世帯", "一戸建", "共同住宅", "長屋建", "その他"}.issubset(raw.columns):
        raise ValueError("住宅表の列が不足しています")
    df = _normalize_common_meta(raw, year)
    if city_codes is not None:
        df = df.filter(pl.col("city_code").is_in(list(city_codes)))

    stat_exprs: list[pl.Expr] = []
    for jp_name, en_name in HOUSING_COL_MAP.items():
        if jp_name in df.columns:
            stat_exprs.append(_parse_stat_int_expr(jp_name).alias(en_name))
        else:
            stat_exprs.append(pl.lit(None, dtype=pl.Int64).alias(en_name))

    meta_cols = [
        "year",
        "city_code",
        "area_code",
        "raw_key",
        "hierarchy_level",
        "suppression_flag",
        "suppressed_to",
        "merged_from",
        "pref_name",
        "sub_pref_name",
        "municipality",
        "town_name",
        "sub_area_name",
        "area_name",
    ]
    parsed = df.select(meta_cols + stat_exprs)
    with_atomic = _select_atomic_rows(parsed)
    city_totals = with_atomic.filter(pl.col("hierarchy_level") == 1)
    atomic_df = with_atomic.filter(pl.col("is_atomic"))

    cols = ["hh_detached", "hh_tenement", "hh_apartment", "hh_other"]
    if (
        atomic_df.filter(pl.col("suppression_flag") != "秘匿地域")
        .filter(
            pl.any_horizontal(
                pl.col(cols + ["hh_main"]).is_null() | (pl.col(cols + ["hh_main"]) < 0)
            )
            | (pl.sum_horizontal(cols) != pl.col("hh_main"))
            | (pl.col("hh_main") > pl.col("hh_total"))
        )
        .height
    ):
        raise ValueError("主世帯と住宅の建て方別内訳が不一致です")
    reports = _reconcile_totals(city_totals, atomic_df, "hh_total", year, "housing")
    if city_codes is not None and set(city_codes) != set(city_totals["city_code"]):
        raise ValueError("指定した市区町村の一部がありません")
    if not all(r.ok for r in reports):
        raise ValueError("市区町村計と公表値の合計が一致しません")
    return atomic_df, city_totals, reports


def _reconcile_totals(
    city_totals: pl.DataFrame,
    atomic_df: pl.DataFrame,
    value_col: str,
    year: int,
    table_key: str,
) -> list[ReconciliationReport]:
    if (
        set(city_totals["city_code"]) != set(atomic_df["city_code"])
        or city_totals[value_col].null_count()
        or atomic_df.filter(
            (pl.col("suppression_flag") != "秘匿地域") & pl.col(value_col).is_null()
        ).height
    ):
        raise ValueError("市区町村計または公表値が欠落しています")
    l1_map = dict(city_totals.select("city_code", pl.col(value_col).fill_null(0)).iter_rows())
    leaf_agg = (
        atomic_df.filter(pl.col("suppression_flag") != "秘匿地域")
        .group_by("city_code")
        .agg(pl.col(value_col).fill_null(0).sum().alias("leaf_sum"))
    )
    leaf_map = dict(leaf_agg.iter_rows())

    reports: list[ReconciliationReport] = []
    for cc in sorted(l1_map):
        total_l1 = int(l1_map[cc] or 0)
        leaf_sum = int(leaf_map.get(cc, 0) or 0)
        diff = leaf_sum - total_l1
        reports.append(
            ReconciliationReport(
                city_code=cc,
                year=year,
                table_key=table_key,
                total_l1=total_l1,
                leaf_sum=leaf_sum,
                diff=diff,
                ok=(diff == 0),
            )
        )
    return reports
