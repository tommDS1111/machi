"""Comparison engine producing harmonized 2020-2025 demographic & housing indicators.

Key guarantees:
1. Harmonizes atomic small areas using Union-Find cross-year closure (`unit_id`).
2. Computes BOTH absolute counts (`*_delta`) AND rates (`*_growth_rate`, `*_pt`).
3. Runs deterministic age-unknown sensitivity analysis (`delta_min`, `delta_max`,
   and four-state verdict including exact zero change).
4. Tracks comparability on two explicit axes (`stat_status` and `boundary_status`)
   so missing 2025 boundaries never masquerade as verified matches.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import polars as pl

from machi.compare.provenance import ProvenanceBundle
from machi.config import BoundaryPolicy, SensitivityPolicy
from machi.normalize.boundary import evaluate_boundary_pair
from machi.normalize.suppression import SuppressionAudit, build_common_units

AGE_SUM_COLS: tuple[str, ...] = (
    "pop_total",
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
    "pop_age_unknown",
    "pop_0_9",
    "pop_0_14",
    "pop_30_44",
    "pop_65_plus",
    "pop_known_age",
)

HOUSING_SUM_COLS: tuple[str, ...] = (
    "hh_total",
    "hh_in_housing",
    "hh_main",
    "hh_detached",
    "hh_tenement",
    "hh_apartment",
    "hh_apt_1_2",
    "hh_apt_3_5",
    "hh_apt_6_10",
    "hh_apt_11_plus",
    "hh_other",
)


@dataclass(frozen=True)
class ComparisonBuildResult:
    """Output of building a harmonized comparison table."""

    table: pl.DataFrame
    suppression_audit: SuppressionAudit
    provenance: ProvenanceBundle


def _sensitivity_exprs(
    prefix: str,
    base_col: str,
    target_col: str,
    u_base_col: str,
    u_target_col: str,
    policy: SensitivityPolicy,
) -> list[pl.Expr]:
    """Compute conservative age-unknown sensitivity bounds and four-state verdict.

    delta_min = P_target - (P_base + U_base)
    delta_max = (P_target + U_target) - P_base
    """
    b = pl.col(base_col)
    t = pl.col(target_col)
    ub = pl.col(u_base_col)
    ut = pl.col(u_target_col)
    available = ub.is_not_null() & ut.is_not_null() & pl.lit(policy.enabled)
    d_min = pl.when(available).then(t - (b + ub))
    d_max = pl.when(available).then((t + ut) - b)
    pos_thr = policy.strict_positive_threshold
    neg_thr = policy.strict_negative_threshold

    verdict = (
        pl.when(b.is_null() | t.is_null() | ~available)
        .then(pl.lit("missing"))
        .when((d_min == 0) & (d_max == 0))
        .then(pl.lit("unchanged"))
        .when(d_min > pos_thr)
        .then(pl.lit("increase"))
        .when(d_max < -neg_thr)
        .then(pl.lit("decrease"))
        .otherwise(pl.lit("indeterminate"))
    )
    return [
        d_min.cast(pl.Int64).alias(f"{prefix}_delta_min"),
        d_max.cast(pl.Int64).alias(f"{prefix}_delta_max"),
        verdict.alias(f"{prefix}_verdict"),
    ]


def _aggregate_year_to_unit(
    age_df: pl.DataFrame,
    housing_df: pl.DataFrame,
    raw_to_unit: dict[str, str],
    suffix: str,
) -> pl.DataFrame:
    """Join atomic age & housing tables and aggregate published rows to `unit_id`."""
    keys = [
        "raw_key",
        *[
            k
            for k in ("year", "hierarchy_level", "suppression_flag", "suppressed_to", "merged_from")
            if k in housing_df
        ],
    ]
    if (
        housing_df["raw_key"].n_unique() != housing_df.height
        or not age_df.select(keys).sort("raw_key").equals(housing_df.select(keys).sort("raw_key"))
        or age_df["year"].unique().to_list() != [int(suffix)]
    ):
        raise ValueError("年・地域・秘匿範囲が年齢表と住宅表で一致しません")
    mapping_df = pl.DataFrame(
        {"raw_key": list(raw_to_unit.keys()), "unit_id": list(raw_to_unit.values())}
    )

    h_cols = ["raw_key"] + [c for c in HOUSING_SUM_COLS if c in housing_df.columns]
    joined = age_df.join(housing_df.select(h_cols), on="raw_key", how="left")
    joined = joined.join(mapping_df, on="raw_key", how="inner")

    # Track membership & names from ALL atomic rows (including suppressed ones).
    meta = (
        joined.sort("raw_key")
        .group_by("unit_id")
        .agg(
            pl.col("city_code").first().alias(f"city_code_{suffix}"),
            pl.col("pref_name").first().alias(f"pref_name_{suffix}"),
            pl.col("municipality").first().alias(f"municipality_{suffix}"),
            pl.col("area_name")
            .sort_by("raw_key")
            .unique(maintain_order=True)
            .str.join("・")
            .alias(f"area_name_{suffix}"),
            pl.col("raw_key").sort().str.join(";").alias(f"member_keys_{suffix}"),
            pl.len().cast(pl.Int64).alias(f"member_count_{suffix}"),
            (pl.col("suppression_flag") == "秘匿地域")
            .sum()
            .cast(pl.Int64)
            .alias(f"suppressed_members_{suffix}"),
        )
    )

    # Sum ONLY published (non-suppressed) rows to avoid null/double-count distortion.
    # For a suppressed row inside a resolved group, its counts are already included in its
    # merge target (`合算地域あり`) row.
    sum_cols = [c for c in AGE_SUM_COLS + HOUSING_SUM_COLS if c in joined.columns]
    pub = (
        joined.filter(pl.col("suppression_flag") != "秘匿地域")
        .group_by("unit_id")
        .agg(
            pl.len().cast(pl.Int64).alias(f"published_count_{suffix}"),
            *[
                pl.when(pl.col(c).null_count() == 0)
                .then(pl.col(c).cast(pl.Int64).sum())
                .alias(f"{c}_{suffix}")
                for c in sum_cols
            ],
        )
    )
    return meta.join(pub, on="unit_id", how="left")


def build_comparison_table(
    age_base: pl.DataFrame,
    housing_base: pl.DataFrame,
    age_target: pl.DataFrame,
    housing_target: pl.DataFrame,
    *,
    provenance: ProvenanceBundle,
    boundary_policy: BoundaryPolicy | None = None,
    sensitivity_policy: SensitivityPolicy | None = None,
    geoms_base: dict[str, Any] | None = None,
    geoms_target: dict[str, Any] | None = None,
    geom_crs: Any = "EPSG:4326",
) -> ComparisonBuildResult:
    """Build harmonized comparison table from normalized age and housing DataFrames."""
    bpol = boundary_policy or BoundaryPolicy()
    spol = sensitivity_policy or SensitivityPolicy()

    if (provenance.base_year, provenance.target_year) != (2020, 2025) or any(
        not t.is_raw or t.year not in (2020, 2025) for t in provenance.source_tables
    ):
        raise ValueError("2020年・2025年の原数値のみ対応します")
    if any("official_imputed" in d and d["official_imputed"].any() for d in (age_base, age_target)):
        raise ValueError("公式補完値は検証専用です")
    map_base, map_target, sup_audit = build_common_units(age_base, age_target)
    u_base = _aggregate_year_to_unit(age_base, housing_base, map_base, "2020")
    u_target = _aggregate_year_to_unit(age_target, housing_target, map_target, "2025")

    merged = u_base.join(u_target, on="unit_id", how="full", coalesce=True)

    # Identify unresolved suppression references per unit.
    unres_unit_ids: set[str] = set()
    for item in sup_audit.unresolved_details:
        rk = item["raw_key"]
        if rk in map_base:
            unres_unit_ids.add(map_base[rk])
        if rk in map_target:
            unres_unit_ids.add(map_target[rk])

    merged = merged.with_columns(
        pl.col("city_code_2025").fill_null(pl.col("city_code_2020")).alias("city_code"),
        pl.col("pref_name_2025").fill_null(pl.col("pref_name_2020")).alias("pref_name"),
        pl.col("municipality_2025").fill_null(pl.col("municipality_2020")).alias("municipality"),
        pl.col("area_name_2025").fill_null(pl.col("area_name_2020")).alias("area_name"),
        pl.col("member_count_2020").fill_null(0).cast(pl.Int64),
        pl.col("member_count_2025").fill_null(0).cast(pl.Int64),
        pl.col("published_count_2020").fill_null(0).cast(pl.Int64),
        pl.col("published_count_2025").fill_null(0).cast(pl.Int64),
        pl.col("unit_id").is_in(list(unres_unit_ids)).alias("_has_unresolved"),
    )

    # Compare member code sets while allowing exact L3-host <-> L4-children rollup equivalence.
    def leaf_sets(df, mapping):
        groups = {}
        for k, cc, level, refs in df.select(
            "raw_key", "city_code", "hierarchy_level", "merged_from"
        ).iter_rows():
            leaves = {cc + "_" + v for v in refs.split(";")} if level == 3 and refs else {k}
            groups.setdefault(mapping[k], set()).update(leaves)
        return groups

    base_sets = leaf_sets(age_base, map_base)
    target_sets = leaf_sets(age_target, map_target)
    eq_flags = [base_sets.get(k) == target_sets.get(k) for k in merged["unit_id"]]
    merged = merged.with_columns(pl.Series("_members_equiv", eq_flags, dtype=pl.Boolean))

    # Statistical axis status (`stat_status`).
    merged = merged.with_columns(
        pl.when(pl.col("_has_unresolved"))
        .then(pl.lit("uncomparable"))
        .when((pl.col("member_count_2020") == 0) | (pl.col("member_count_2025") == 0))
        .then(pl.lit("missing_year"))
        .when((pl.col("published_count_2020") == 0) | (pl.col("published_count_2025") == 0))
        .then(pl.lit("uncomparable"))
        .when(
            (~pl.col("unit_id").str.starts_with("G:"))
            & (pl.col("member_count_2020") == 1)
            & (pl.col("member_count_2025") == 1)
            & (pl.col("member_keys_2020") == pl.col("member_keys_2025"))
        )
        .then(pl.lit("standalone"))
        .when(pl.col("_members_equiv"))
        .then(pl.lit("merged"))
        .otherwise(pl.lit("uncomparable"))
        .alias("stat_status")
    )

    # Boundary evaluation axis (`boundary_status`).
    if geoms_base is not None and geoms_target is not None:
        from shapely.ops import unary_union

        b_statuses: list[str] = []
        b_ious: list[float | None] = []
        b_reasons: list[str] = []
        for row in merged.select(
            "unit_id", "member_keys_2020", "member_keys_2025", "area_name_2020", "area_name_2025"
        ).iter_rows():
            _, keys20, keys25, name20, name25 = row

            def complete_union(geoms, keys):
                parts = [geoms.get(k) for k in keys]
                if not parts or any(g is None or g.is_empty or not g.is_valid for g in parts):
                    return None
                return unary_union(parts)

            g20 = complete_union(geoms_base, base_sets.get(row[0], set()))
            g25 = complete_union(geoms_target, target_sets.get(row[0], set()))
            bm = evaluate_boundary_pair(
                g20,
                g25,
                policy=bpol,
                source_crs=geom_crs,
                name_base=name20,
                name_target=name25,
            )
            b_statuses.append(bm.boundary_status)
            b_ious.append(bm.iou)
            b_reasons.append(bm.reason)
        merged = merged.with_columns(
            pl.Series("boundary_status", b_statuses, dtype=pl.Utf8),
            pl.Series("boundary_iou", b_ious, dtype=pl.Float64),
            pl.Series("boundary_reason", b_reasons, dtype=pl.Utf8),
        )
    else:
        reason = (
            "2025年境界データが未指定のため年度間境界検証は未実施"
            if (geoms_target is None)
            else "境界データが指定されていないため年度間境界検証は未実施"
        )
        merged = merged.with_columns(
            pl.lit("unverified_missing_boundary").alias("boundary_status"),
            pl.lit(None, dtype=pl.Float64).alias("boundary_iou"),
            pl.lit(reason).alias("boundary_reason"),
        )

    # Combined comparability label (explicitly preserves boundary uncertainty).
    merged = merged.with_columns(
        pl.when(pl.col("stat_status") == "missing_year")
        .then(pl.lit("missing_year"))
        .when(pl.col("stat_status") == "uncomparable")
        .then(pl.lit("uncomparable"))
        .when(pl.col("boundary_status") == "needs_review")
        .then(pl.lit("needs_review"))
        .when(pl.col("boundary_status") != "verified")
        .then(pl.lit("exploratory"))
        .when(pl.col("stat_status") == "standalone")
        .then(pl.lit("standalone"))
        .otherwise(pl.lit("merged"))
        .alias("comparability"),
        pl.when(pl.col("_has_unresolved"))
        .then(pl.lit("秘匿先参照が解決不能"))
        .when(pl.col("member_count_2020") == 0)
        .then(pl.lit("2020年データなし"))
        .when(pl.col("member_count_2025") == 0)
        .then(pl.lit("2025年データなし"))
        .when(pl.col("published_count_2020") == 0)
        .then(pl.lit("2020年公表行なし"))
        .when(pl.col("published_count_2025") == 0)
        .then(pl.lit("2025年公表行なし"))
        .when(~pl.col("_members_equiv"))
        .then(pl.lit("年度間で構成コード集合が不一致"))
        .when(pl.col("stat_status") == "standalone")
        .then(pl.lit("単独コードで両年一致"))
        .otherwise(pl.lit("Union-Find合算範囲で両年一致"))
        .alias("stat_reason"),
    ).drop(["_has_unresolved", "_members_equiv"])

    # Core demographic & housing deltas, rates, and shares.
    def safe_rate(delta_expr: pl.Expr, base_expr: pl.Expr) -> pl.Expr:
        return (
            pl.when(base_expr.is_not_null() & (base_expr > 0))
            .then(delta_expr.cast(pl.Float64) / base_expr.cast(pl.Float64))
            .otherwise(pl.lit(None, dtype=pl.Float64))
        )

    def safe_share(num_expr: pl.Expr, den_expr: pl.Expr) -> pl.Expr:
        return (
            pl.when(den_expr.is_not_null() & (den_expr > 0))
            .then(num_expr.cast(pl.Float64) / den_expr.cast(pl.Float64))
            .otherwise(pl.lit(None, dtype=pl.Float64))
        )

    merged = merged.with_columns(
        # Population deltas
        (pl.col("pop_total_2025") - pl.col("pop_total_2020")).cast(pl.Int64).alias("pop_delta"),
        (pl.col("pop_0_9_2025") - pl.col("pop_0_9_2020")).cast(pl.Int64).alias("child_delta"),
        (pl.col("pop_0_14_2025") - pl.col("pop_0_14_2020")).cast(pl.Int64).alias("child014_delta"),
        (pl.col("pop_30_44_2025") - pl.col("pop_30_44_2020")).cast(pl.Int64).alias("adult_delta"),
        (pl.col("pop_65_plus_2025") - pl.col("pop_65_plus_2020"))
        .cast(pl.Int64)
        .alias("elderly_delta"),
        (pl.col("pop_age_unknown_2025") - pl.col("pop_age_unknown_2020"))
        .cast(pl.Int64)
        .alias("age_unknown_delta"),
        # Housing deltas
        (pl.col("hh_total_2025") - pl.col("hh_total_2020")).cast(pl.Int64).alias("hh_delta"),
        (pl.col("hh_detached_2025") - pl.col("hh_detached_2020"))
        .cast(pl.Int64)
        .alias("detached_delta"),
        (pl.col("hh_apartment_2025") - pl.col("hh_apartment_2020"))
        .cast(pl.Int64)
        .alias("apartment_delta"),
        # Shares (known-age denominator for elderly/child rates; main households for housing)
        safe_share(pl.col("pop_65_plus_2020"), pl.col("pop_known_age_2020")).alias(
            "elderly_rate_2020"
        ),
        safe_share(pl.col("pop_65_plus_2025"), pl.col("pop_known_age_2025")).alias(
            "elderly_rate_2025"
        ),
        safe_share(pl.col("pop_0_9_2020"), pl.col("pop_known_age_2020")).alias("child_rate_2020"),
        safe_share(pl.col("pop_0_9_2025"), pl.col("pop_known_age_2025")).alias("child_rate_2025"),
        safe_share(pl.col("hh_detached_2020"), pl.col("hh_main_2020")).alias(
            "detached_house_ratio_2020"
        ),
        safe_share(pl.col("hh_detached_2025"), pl.col("hh_main_2025")).alias(
            "detached_house_ratio_2025"
        ),
        safe_share(pl.col("hh_apartment_2020"), pl.col("hh_main_2020")).alias(
            "apartment_ratio_2020"
        ),
        safe_share(pl.col("hh_apartment_2025"), pl.col("hh_main_2025")).alias(
            "apartment_ratio_2025"
        ),
    )

    merged = merged.with_columns(
        safe_rate(pl.col("pop_delta"), pl.col("pop_total_2020")).alias("pop_growth_rate"),
        safe_rate(pl.col("child_delta"), pl.col("pop_0_9_2020")).alias("child_growth_rate"),
        safe_rate(pl.col("child014_delta"), pl.col("pop_0_14_2020")).alias("child014_growth_rate"),
        safe_rate(pl.col("adult_delta"), pl.col("pop_30_44_2020")).alias("adult_growth_rate"),
        safe_rate(pl.col("elderly_delta"), pl.col("pop_65_plus_2020")).alias("elderly_growth_rate"),
        ((pl.col("elderly_rate_2025") - pl.col("elderly_rate_2020")) * 100.0).alias(
            "elderly_rate_pt"
        ),
        ((pl.col("child_rate_2025") - pl.col("child_rate_2020")) * 100.0).alias("child_rate_pt"),
        # Age-unknown sensitivity analysis (deterministic bounds, NOT confidence intervals)
        *_sensitivity_exprs(
            "child",
            "pop_0_9_2020",
            "pop_0_9_2025",
            "pop_age_unknown_2020",
            "pop_age_unknown_2025",
            spol,
        ),
        *_sensitivity_exprs(
            "child014",
            "pop_0_14_2020",
            "pop_0_14_2025",
            "pop_age_unknown_2020",
            "pop_age_unknown_2025",
            spol,
        ),
        *_sensitivity_exprs(
            "adult",
            "pop_30_44_2020",
            "pop_30_44_2025",
            "pop_age_unknown_2020",
            "pop_age_unknown_2025",
            spol,
        ),
        *_sensitivity_exprs(
            "elderly",
            "pop_65_plus_2020",
            "pop_65_plus_2025",
            "pop_age_unknown_2020",
            "pop_age_unknown_2025",
            spol,
        ),
    )

    # Local proportional allocation at harmonized level only.
    for prefix, band in [
        ("child", "pop_0_9"),
        ("child014", "pop_0_14"),
        ("adult", "pop_30_44"),
        ("elderly", "pop_65_plus"),
    ]:
        estimates = []
        for year in (2020, 2025):
            known = pl.col(f"pop_known_age_{year}")
            total = pl.col(f"pop_total_{year}")
            value = pl.col(f"{band}_{year}")
            estimates.append(
                pl.when(total == 0)
                .then(0.0)
                .when(known > 0)
                .then(value.cast(pl.Float64) * total / known)
                .alias(f"{prefix}_estimated_{year}")
            )
        merged = merged.with_columns(estimates).with_columns(
            (pl.col(f"{prefix}_estimated_2025") - pl.col(f"{prefix}_estimated_2020")).alias(
                f"{prefix}_estimated_delta"
            )
        )
    # Keep inputs for audit, but never issue changes for incompatible scopes.
    usable = pl.col("stat_status").is_in(["standalone", "merged"])
    merged = merged.with_columns(
        *[
            pl.when(usable).then(pl.col(c)).alias(c)
            for c in merged.columns
            if "_delta" in c or c.endswith(("_growth_rate", "_pt"))
        ],
        *[
            pl.when(usable).then(pl.col(c)).otherwise(pl.lit("missing")).alias(c)
            for c in merged.columns
            if c.endswith("_verdict")
        ],
    )

    # Order key columns up front for readability.
    front = [
        "unit_id",
        "city_code",
        "pref_name",
        "municipality",
        "area_name",
        "stat_status",
        "boundary_status",
        "comparability",
        "stat_reason",
        "boundary_iou",
        "boundary_reason",
        "member_count_2020",
        "member_count_2025",
        "member_keys_2020",
        "member_keys_2025",
        "pop_total_2020",
        "pop_total_2025",
        "pop_delta",
        "pop_growth_rate",
        "pop_0_9_2020",
        "pop_0_9_2025",
        "child_delta",
        "child_growth_rate",
        "child_delta_min",
        "child_delta_max",
        "child_verdict",
        "pop_0_14_2020",
        "pop_0_14_2025",
        "child014_delta",
        "child014_growth_rate",
        "child014_delta_min",
        "child014_delta_max",
        "child014_verdict",
        "pop_30_44_2020",
        "pop_30_44_2025",
        "adult_delta",
        "adult_growth_rate",
        "adult_delta_min",
        "adult_delta_max",
        "adult_verdict",
        "pop_65_plus_2020",
        "pop_65_plus_2025",
        "elderly_delta",
        "elderly_growth_rate",
        "elderly_delta_min",
        "elderly_delta_max",
        "elderly_verdict",
        "elderly_rate_2020",
        "elderly_rate_2025",
        "elderly_rate_pt",
        "child_rate_2020",
        "child_rate_2025",
        "child_rate_pt",
        "pop_age_unknown_2020",
        "pop_age_unknown_2025",
        "age_unknown_delta",
        "hh_total_2020",
        "hh_total_2025",
        "hh_delta",
        "hh_detached_2020",
        "hh_detached_2025",
        "detached_delta",
        "detached_house_ratio_2020",
        "detached_house_ratio_2025",
        "hh_apartment_2020",
        "hh_apartment_2025",
        "apartment_delta",
        "apartment_ratio_2020",
        "apartment_ratio_2025",
    ]
    existing_front = [c for c in front if c in merged.columns]
    rest = [c for c in merged.columns if c not in existing_front]
    ordered = merged.select(existing_front + rest).sort("unit_id")

    return ComparisonBuildResult(
        table=ordered,
        suppression_audit=sup_audit,
        provenance=provenance,
    )
