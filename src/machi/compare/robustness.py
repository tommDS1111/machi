"""Statistical robustness, exact-integer sensitivity, and tipping-point analysis.

All indicators in this module are DETERMINISTIC sensitivity quantities based on
published raw counts and age-unknown counts (`U_2020`, `U_2025`). They are NOT
probabilistic confidence intervals or statistical confidence levels.

Floating-point boundary safety:
Scalar scenario shares (`unknown_share_min`, `unknown_share_max`) are converted
once to exact rationals via `Fraction(str(val))` and scaled to a common integer
denominator `D`. All row-level comparisons run via vectorized Polars `int64`
arithmetic (with an automatic overflow guard falling back to exact Python ints
only when `D` is extraordinarily large, e.g. unrounded float artifacts such as
`0.1 + 0.2 == 0.30000000000000004`). No per-row `Fraction` objects are created.
"""

from __future__ import annotations

import math
import warnings
from dataclasses import dataclass
from fractions import Fraction
from html import escape
from pathlib import Path
from typing import Any

import numpy as np
import polars as pl

from machi.cohorts import (
    AGE_COHORTS,
    CHILD_DEFAULT_SHARES,
    COHORT_ALIASES,
    COHORT_BY_DELTA,
)
from machi.compare.provenance import ProvenanceBundle
from machi.regions import DEFAULT_REGION_MASTER

INT64_MAX = np.iinfo(np.int64).max

METRIC_SPECS: dict[str, tuple[str, str, str, str, str, str]] = {
    c.delta_col: (
        c.delta_col,
        c.estimated_col,
        c.delta_min_col,
        c.delta_max_col,
        c.verdict_col,
        c.label_ja,
    )
    for c in AGE_COHORTS
}

METRIC_ALIASES: dict[str, str] = {k: v for k, v in COHORT_ALIASES.items() if k != v}

DEFAULT_SHARES: tuple[float, ...] = CHILD_DEFAULT_SHARES

META_COLS: tuple[str, ...] = (
    "unit_id",
    "city_code",
    "pref_name",
    "municipality",
    "area_name",
    "stat_status",
    "boundary_status",
    "comparability",
)


def resolve_metric(metric: str) -> tuple[str, tuple[str, str, str, str, str, str]]:
    """Resolve metric name or shorthand alias to its canonical column spec."""
    canonical = METRIC_ALIASES.get(metric, metric)
    if canonical not in METRIC_SPECS:
        valid = ", ".join(sorted(METRIC_SPECS))
        raise ValueError(f"未対応の指標です: {metric!r}（対応指標: {valid}）")
    return canonical, METRIC_SPECS[canonical]


def _validate_and_rationalize_shares(
    unknown_share_min: float, unknown_share_max: float
) -> tuple[int, int, int]:
    """Validate scalar share bounds and return `(n_min, n_max, common_denom)`."""
    for name, val in (
        ("unknown_share_min", unknown_share_min),
        ("unknown_share_max", unknown_share_max),
    ):
        if isinstance(val, bool) or not isinstance(val, (int, float, Fraction)):
            raise ValueError(f"{name} must be a finite number in [0, 1], got {val!r}")
        if not isinstance(val, Fraction) and not math.isfinite(float(val)):
            raise ValueError(f"{name} must be finite, got {val!r}")
        fval = val if isinstance(val, Fraction) else Fraction(str(val))
        if fval < 0 or fval > 1:
            raise ValueError(f"{name} must be in [0, 1], got {val!r}")

    f_min = (
        unknown_share_min
        if isinstance(unknown_share_min, Fraction)
        else Fraction(str(unknown_share_min))
    )
    f_max = (
        unknown_share_max
        if isinstance(unknown_share_max, Fraction)
        else Fraction(str(unknown_share_max))
    )
    if f_min > f_max:
        raise ValueError(
            f"unknown_share_min ({unknown_share_min}) must be <= unknown_share_max ({unknown_share_max})"
        )
    denom = math.lcm(f_min.denominator, f_max.denominator)
    n_min = f_min.numerator * (denom // f_min.denominator)
    n_max = f_max.numerator * (denom // f_max.denominator)
    return n_min, n_max, denom


def _deterministic_sort(
    df: pl.DataFrame,
    by: str | list[str] | tuple[str, ...],
    *,
    descending: bool | list[bool] | tuple[bool, ...] = True,
) -> pl.DataFrame:
    """Sort deterministically: float NaN normalized to null, nulls last, unit_id ascending."""
    cols = [by] if isinstance(by, str) else list(by)
    if not cols:
        raise ValueError("並べ替え列を1つ以上指定してください")
    for c in cols:
        if c not in df.columns:
            raise KeyError(f"並べ替え列 {c} がありません")

    if isinstance(descending, bool):
        descs = [descending] * len(cols)
    else:
        descs = list(descending)
        if len(descs) != len(cols):
            raise ValueError("descending の長さが by の長さと一致しません")

    # Replace float NaN with null inside temporary sort keys without mutating display columns.
    temp_cols: list[str] = []
    exprs: list[pl.Expr] = []
    sort_cols: list[str] = []
    for i, c in enumerate(cols):
        dt = df.schema[c]
        if dt in (pl.Float32, pl.Float64):
            tmp = f"__sort_key_{i}"
            temp_cols.append(tmp)
            exprs.append(pl.when(pl.col(c).is_nan()).then(None).otherwise(pl.col(c)).alias(tmp))
            sort_cols.append(tmp)
        else:
            sort_cols.append(c)

    work = df.with_columns(exprs) if exprs else df
    if "unit_id" in work.columns and "unit_id" not in cols:
        sort_cols.append("unit_id")
        descs.append(False)

    sorted_df = work.sort(sort_cols, descending=descs, nulls_last=True)
    return sorted_df.drop(temp_cols) if temp_cols else sorted_df


@dataclass(frozen=True)
class AnalysisTable:
    """Immutable result wrapper for robustness() and sensitivity() outputs."""

    frame: pl.DataFrame
    kind: str
    metric: str
    default_sort: str | tuple[str, ...]
    metadata: dict[str, Any]
    provenance: ProvenanceBundle | None = None
    default_descending: bool | tuple[bool, ...] = True

    def top(
        self,
        n: int = 20,
        by: str | list[str] | tuple[str, ...] | None = None,
        *,
        descending: bool | list[bool] | tuple[bool, ...] | None = None,
    ) -> AnalysisTable:
        """Take top `n` rows, preserving prior `sort()` column and direction when `by=None`."""
        if n < 0:
            raise ValueError("n は0以上を指定してください")
        col = self.default_sort if by is None else (by if isinstance(by, str) else tuple(by))
        if descending is not None:
            desc: bool | tuple[bool, ...] = (
                descending if isinstance(descending, bool) else tuple(descending)
            )
        elif by is None:
            desc = self.default_descending
        else:
            desc = True if isinstance(col, str) else tuple([True] * len(col))

        sorted_df = _deterministic_sort(self.frame, col, descending=desc).head(n)
        return AnalysisTable(
            frame=sorted_df,
            kind=self.kind,
            metric=self.metric,
            default_sort=col,
            default_descending=desc,
            metadata={**self.metadata, "limit": n, "sort": col, "descending": desc},
            provenance=self.provenance,
        )

    def sort(
        self,
        by: str | list[str] | tuple[str, ...],
        *,
        descending: bool | list[bool] | tuple[bool, ...] = True,
    ) -> AnalysisTable:
        col: str | tuple[str, ...] = by if isinstance(by, str) else tuple(by)
        desc: bool | tuple[bool, ...] = (
            descending if isinstance(descending, bool) else tuple(descending)
        )
        sorted_df = _deterministic_sort(self.frame, col, descending=desc)
        return AnalysisTable(
            frame=sorted_df,
            kind=self.kind,
            metric=self.metric,
            default_sort=col,
            default_descending=desc,
            metadata={**self.metadata, "sort": col, "descending": desc},
            provenance=self.provenance,
        )

    def filter(self, **kwargs: Any) -> AnalysisTable:
        df = self.frame
        for key, val in kwargs.items():
            if val is None:
                continue
            if key == "prefecture":
                df = df.filter(pl.col("pref_name") == val)
            elif key == "municipality" and "city_code" in df.columns:
                codes = DEFAULT_REGION_MASTER.expand_city_codes(str(val))
                if codes:
                    df = df.filter(pl.col("city_code").is_in(list(codes)))
                else:
                    df = df.filter(pl.col("municipality") == val)
            elif key.endswith("_min"):
                df = df.filter(pl.col(key[:-4]) >= val)
            elif key.endswith("_max"):
                df = df.filter(pl.col(key[:-4]) <= val)
            elif isinstance(val, (list, tuple, set)):
                df = df.filter(pl.col(key).is_in(list(val)))
            else:
                df = df.filter(pl.col(key) == val)
        return AnalysisTable(
            frame=df,
            kind=self.kind,
            metric=self.metric,
            default_sort=self.default_sort,
            default_descending=self.default_descending,
            metadata=self.metadata,
            provenance=self.provenance,
        )

    def count(self) -> int:
        return len(self.frame)

    def summary(self) -> dict[str, Any]:
        info: dict[str, Any] = {
            "kind": self.kind,
            "metric": self.metric,
            "rows": len(self.frame),
            "note": "年齢不詳に対する決定論的感度分析です（確率的信頼度・信頼区間ではありません）。",
            **self.metadata,
        }
        for col in ("robustness_label", "conservative_verdict", "scenario_verdict"):
            if col in self.frame.columns and len(self.frame) > 0:
                vc = dict(self.frame.group_by(col).len().sort(col).iter_rows())
                info[f"{col}_counts"] = vc
        if "boundary_status" in self.frame.columns and len(self.frame) > 0:
            info["boundary_status_counts"] = dict(
                self.frame.group_by("boundary_status").len().sort("boundary_status").iter_rows()
            )
        return info

    def to_polars(self) -> pl.DataFrame:
        return self.frame.clone()

    def to_pandas(self) -> Any:
        return self.frame.to_pandas()

    def to_csv(self, path: str | Path) -> Path:
        from machi.export.tabular import export_csv

        return export_csv(self.frame, Path(path))

    def to_excel(self, path: str | Path) -> Path:
        from machi.export.tabular import export_excel

        return export_excel(
            self.frame,
            Path(path),
            summary=self.summary(),
            provenance=self.provenance,
        )

    def _repr_html_(self) -> str:
        return (
            f"<strong>{escape(self.kind)} ({escape(self.metric)}) · {len(self.frame):,} 件</strong>"
            "　決定論的感度分析（確率・信頼度ではありません）" + self.frame.head(10)._repr_html_()
        )


def compute_robustness(
    df: pl.DataFrame,
    *,
    metric: str = "child_delta",
    provenance: ProvenanceBundle | None = None,
) -> AnalysisTable:
    """Compute bidirectional tipping points, exact flip counts, and robustness labels."""
    canonical, (raw_col, est_col, min_col, max_col, verdict_col, jp_label) = resolve_metric(metric)

    required = [raw_col, "pop_age_unknown_2020", "pop_age_unknown_2025"]
    missing_cols = [c for c in required if c not in df.columns]
    if missing_cols:
        raise KeyError(f"必要な列が不足しています: {missing_cols}")

    present_meta = [c for c in META_COLS if c in df.columns]
    has_est = est_col in df.columns
    has_bounds = min_col in df.columns and max_col in df.columns
    has_verdict = verdict_col in df.columns

    work = df.select(
        [
            *present_meta,
            pl.col(raw_col).cast(pl.Int64).alias("raw_delta"),
            (
                pl.col(est_col).cast(pl.Float64).alias("estimated_delta")
                if has_est
                else pl.lit(None, dtype=pl.Float64).alias("estimated_delta")
            ),
            pl.col("pop_age_unknown_2020").cast(pl.Int64).alias("unknown_2020"),
            pl.col("pop_age_unknown_2025").cast(pl.Int64).alias("unknown_2025"),
            *([pl.col(min_col).cast(pl.Int64).alias("worst_case_delta")] if has_bounds else []),
            *([pl.col(max_col).cast(pl.Int64).alias("best_case_delta")] if has_bounds else []),
            *(
                [pl.col(verdict_col).cast(pl.Utf8).alias("conservative_verdict")]
                if has_verdict
                else []
            ),
        ]
    )

    if not has_bounds:
        avail = (
            pl.col("raw_delta").is_not_null()
            & pl.col("unknown_2020").is_not_null()
            & pl.col("unknown_2025").is_not_null()
        )
        work = work.with_columns(
            pl.when(avail)
            .then(pl.col("raw_delta") - pl.col("unknown_2020"))
            .alias("worst_case_delta"),
            pl.when(avail)
            .then(pl.col("raw_delta") + pl.col("unknown_2025"))
            .alias("best_case_delta"),
        )

    if not has_verdict:
        w = pl.col("worst_case_delta")
        b = pl.col("best_case_delta")
        work = work.with_columns(
            pl.when(w.is_null() | b.is_null())
            .then(pl.lit("missing"))
            .when((w == 0) & (b == 0))
            .then(pl.lit("unchanged"))
            .when(w > 0)
            .then(pl.lit("increase"))
            .when(b < 0)
            .then(pl.lit("decrease"))
            .otherwise(pl.lit("indeterminate"))
            .alias("conservative_verdict")
        )

    r = pl.col("raw_delta")
    e = pl.col("estimated_delta")
    u20 = pl.col("unknown_2020")
    u25 = pl.col("unknown_2025")
    w = pl.col("worst_case_delta")
    b = pl.col("best_case_delta")
    valid = (
        r.is_not_null() & u20.is_not_null() & u25.is_not_null() & w.is_not_null() & b.is_not_null()
    )

    inc_tip = (
        pl.when(valid & (r > 0) & (u20 > 0))
        .then(r.cast(pl.Float64) / u20.cast(pl.Float64))
        .otherwise(pl.lit(None, dtype=pl.Float64))
    )
    dec_tip = (
        pl.when(valid & (r < 0) & (u25 > 0))
        .then((-r).cast(pl.Float64) / u25.cast(pl.Float64))
        .otherwise(pl.lit(None, dtype=pl.Float64))
    )
    tip = (
        pl.when(r > 0)
        .then(inc_tip)
        .when(r < 0)
        .then(dec_tip)
        .otherwise(pl.lit(None, dtype=pl.Float64))
    )

    min_flat = (
        pl.when(valid & (r > 0) & (u20 >= r))
        .then(r)
        .when(valid & (r < 0) & (u25 >= (-r)))
        .then(-r)
        .otherwise(pl.lit(None, dtype=pl.Int64))
    )
    min_flip = (
        pl.when(valid & (r > 0) & (u20 >= r + 1))
        .then(r + 1)
        .when(valid & (r < 0) & (u25 >= (-r) + 1))
        .then((-r) + 1)
        .otherwise(pl.lit(None, dtype=pl.Int64))
    )
    exceeds_100 = pl.when(valid).then((w > 0) | (b < 0)).otherwise(pl.lit(None, dtype=pl.Boolean))
    can_flat = pl.when(valid).then((w <= 0) & (b >= 0)).otherwise(pl.lit(None, dtype=pl.Boolean))
    can_rev = pl.when(valid).then((w < 0) & (b > 0)).otherwise(pl.lit(None, dtype=pl.Boolean))
    est_flip = (
        pl.when(r.is_not_null() & e.is_not_null())
        .then(((r > 0) & (e < 0)) | ((r < 0) & (e > 0)))
        .otherwise(pl.lit(None, dtype=pl.Boolean))
    )

    label = (
        pl.when(~valid)
        .then(pl.lit("missing"))
        .when(w > 0)
        .then(pl.lit("increase_robust"))
        .when(b < 0)
        .then(pl.lit("decrease_robust"))
        .when((w == 0) & (b == 0))
        .then(pl.lit("flat_exact"))
        .when(est_flip.fill_null(False))
        .then(pl.lit("estimated_flipped"))
        .otherwise(pl.lit("indeterminate"))
    )

    out = work.with_columns(
        inc_tip.alias("increase_tipping_share"),
        dec_tip.alias("decrease_tipping_share"),
        tip.alias("tipping_share"),
        exceeds_100.alias("tipping_exceeds_100pct"),
        min_flat.alias("min_count_to_flat"),
        min_flip.alias("min_flip_count"),
        can_flat.alias("can_be_flat"),
        can_rev.alias("can_reverse_direction"),
        est_flip.alias("estimated_direction_flipped"),
        label.alias("robustness_label"),
    )

    ordered_cols = [
        *present_meta,
        "raw_delta",
        "estimated_delta",
        "worst_case_delta",
        "best_case_delta",
        "unknown_2020",
        "unknown_2025",
        "conservative_verdict",
        "increase_tipping_share",
        "decrease_tipping_share",
        "tipping_share",
        "tipping_exceeds_100pct",
        "min_count_to_flat",
        "min_flip_count",
        "can_be_flat",
        "can_reverse_direction",
        "estimated_direction_flipped",
        "robustness_label",
    ]
    out = out.select([c for c in ordered_cols if c in out.columns])
    return AnalysisTable(
        frame=_deterministic_sort(out, "raw_delta", descending=True),
        kind="robustness",
        metric=canonical,
        default_sort="raw_delta",
        default_descending=True,
        metadata={
            "metric_label": jp_label,
            "analysis_scope": "independent_single_cohort",
        },
        provenance=provenance,
    )


def compute_sensitivity(
    df: pl.DataFrame,
    *,
    metric: str = "child_delta",
    unknown_share_max: float | None = None,
    unknown_share_min: float = 0.0,
    provenance: ProvenanceBundle | None = None,
    imputation_context: str | None = None,
) -> AnalysisTable:
    """Evaluate bounded unknown-share scenario using EXACT integer arithmetic.

    Eliminates binary float drift such as `29 - 100 * 0.29 == 3.55e-15` -> false increase.
    Scales only scalar bounds once (`Fraction(str(val))` -> common denominator `D`) and
    executes vectorized Polars `int64` arithmetic with automatic overflow fallback.
    """
    canonical, (raw_col, est_col, _min_col, _max_col, verdict_col, jp_label) = resolve_metric(
        metric
    )
    cohort = COHORT_BY_DELTA[canonical]
    if unknown_share_max is None:
        if cohort.default_sensitivity_share_max is not None:
            effective_share_max = cohort.default_sensitivity_share_max
            share_source = "child_0_9_default"
        else:
            effective_share_max = 1.0
            share_source = "conservative_unbounded_default"
    else:
        effective_share_max = unknown_share_max
        share_source = "user_specified"
    n_min, n_max, denom = _validate_and_rationalize_shares(unknown_share_min, effective_share_max)

    required = [raw_col, "pop_age_unknown_2020", "pop_age_unknown_2025"]
    missing_cols = [c for c in required if c not in df.columns]
    if missing_cols:
        raise KeyError(f"必要な列が不足しています: {missing_cols}")

    present_meta = [c for c in META_COLS if c in df.columns]
    has_est = est_col in df.columns
    has_verdict = verdict_col in df.columns

    work = df.select(
        [
            *present_meta,
            pl.col(raw_col).cast(pl.Int64).alias("raw_delta"),
            (
                pl.col(est_col).cast(pl.Float64).alias("estimated_delta")
                if has_est
                else pl.lit(None, dtype=pl.Float64).alias("estimated_delta")
            ),
            pl.col("pop_age_unknown_2020").cast(pl.Int64).alias("unknown_2020"),
            pl.col("pop_age_unknown_2025").cast(pl.Int64).alias("unknown_2025"),
            *(
                [pl.col(verdict_col).cast(pl.Utf8).alias("conservative_verdict")]
                if has_verdict
                else []
            ),
        ]
    )

    n_rows = len(work)
    if n_rows == 0:
        out = work.with_columns(
            pl.lit(None, dtype=pl.Float64).alias("scenario_delta_min"),
            pl.lit(None, dtype=pl.Float64).alias("scenario_delta_max"),
            pl.lit(float(Fraction(n_min, denom)), dtype=pl.Float64).alias("unknown_share_min"),
            pl.lit(float(Fraction(n_max, denom)), dtype=pl.Float64).alias("unknown_share_max"),
            pl.lit(None, dtype=pl.Utf8).alias("scenario_verdict"),
        )
    else:
        r_s = work["raw_delta"]
        u20_s = work["unknown_2020"]
        u25_s = work["unknown_2025"]
        max_abs = max(max(abs(a.min() or 0), abs(a.max() or 0)) for a in (r_s, u20_s, u25_s))
        if denom + n_min + n_max <= INT64_MAX // max(1, max_abs):
            r, u20, u25 = pl.col("raw_delta"), pl.col("unknown_2020"), pl.col("unknown_2025")
            low = r * denom + n_min * u25 - n_max * u20
            high = r * denom + n_max * u25 - n_min * u20
            out = work.with_columns(
                (low / denom).alias("scenario_delta_min"),
                (high / denom).alias("scenario_delta_max"),
                pl.lit(n_min / denom).alias("unknown_share_min"),
                pl.lit(n_max / denom).alias("unknown_share_max"),
                pl.when(low.is_null() | high.is_null())
                .then(pl.lit("missing"))
                .when((low == 0) & (high == 0))
                .then(pl.lit("unchanged"))
                .when(low > 0)
                .then(pl.lit("increase"))
                .when(high < 0)
                .then(pl.lit("decrease"))
                .otherwise(pl.lit("indeterminate"))
                .alias("scenario_verdict"),
            )
        else:
            valid = (
                r_s.is_not_null().to_numpy()
                & u20_s.is_not_null().to_numpy()
                & u25_s.is_not_null().to_numpy()
            )
            r_arr = r_s.fill_null(0).to_numpy().astype(np.int64, copy=False)
            u20_arr = u20_s.fill_null(0).to_numpy().astype(np.int64, copy=False)
            u25_arr = u25_s.fill_null(0).to_numpy().astype(np.int64, copy=False)

            # Safe arbitrary-precision integer fallback for gigantic denominators (e.g. unrounded float artifacts).
            r, u20, u25 = (a.astype(object) for a in (r_arr, u20_arr, u25_arr))
            low = r * denom + n_min * u25 - n_max * u20
            high = r * denom + n_max * u25 - n_min * u20
            verdict_arr = np.full(n_rows, "indeterminate", dtype=object)
            verdict_arr[(low == 0) & (high == 0)] = "unchanged"
            verdict_arr[low > 0] = "increase"
            verdict_arr[high < 0] = "decrease"
            verdict_arr[~valid] = "missing"
            fmin = (low / denom).astype(float)
            fmax = (high / denom).astype(float)

            smin_series = pl.Series(
                "scenario_delta_min", np.where(valid, fmin, np.nan), dtype=pl.Float64
            )
            smax_series = pl.Series(
                "scenario_delta_max", np.where(valid, fmax, np.nan), dtype=pl.Float64
            )
            smin_series = smin_series.fill_nan(None)
            smax_series = smax_series.fill_nan(None)

            out = work.with_columns(
                smin_series,
                smax_series,
                pl.lit(float(Fraction(n_min, denom)), dtype=pl.Float64).alias("unknown_share_min"),
                pl.lit(float(Fraction(n_max, denom)), dtype=pl.Float64).alias("unknown_share_max"),
                pl.Series("scenario_verdict", verdict_arr.tolist(), dtype=pl.Utf8),
            )

    meta: dict[str, Any] = {
        "metric_label": jp_label,
        "unknown_share_min": float(Fraction(n_min, denom)),
        "unknown_share_max": float(Fraction(n_max, denom)),
        "exact_rational_denominator": denom,
        "share_assumption_source": share_source,
        "analysis_scope": "independent_single_cohort",
    }
    if imputation_context:
        meta["imputation_context"] = imputation_context

    return AnalysisTable(
        frame=_deterministic_sort(out, "scenario_delta_min", descending=True),
        kind="sensitivity",
        metric=canonical,
        default_sort="scenario_delta_min",
        default_descending=True,
        metadata=meta,
        provenance=provenance,
    )


def compute_sensitivity_curve(
    df: pl.DataFrame,
    *,
    metric: str = "child_delta",
    shares: tuple[float, ...] | list[float] | None = None,
    municipality: str | None = None,
    prefecture: str | None = None,
    city_code: str | None = None,
    top_n: int = 20,
) -> pl.DataFrame:
    """Sweep `unknown_share_max` and summarize verdict counts & Top-N stability.

    Resolves designated cities (e.g. '札幌市' -> '01101'..'01110', '大阪市', '東京23区')
    via `DEFAULT_REGION_MASTER`. Returns `indeterminate_rate_pct=None` and emits a
    UserWarning when 0 rows match instead of reporting a misleading 0.0%.
    """
    canonical, (raw_col, _, min_col, _, _, _) = resolve_metric(metric)
    cohort = COHORT_BY_DELTA[canonical]
    effective_shares: tuple[float, ...] | list[float] = (
        cohort.default_curve_shares if shares is None else shares
    )
    if not effective_shares:
        raise ValueError("shares は1件以上指定してください")

    sub = df
    if prefecture is not None and "pref_name" in sub.columns:
        sub = sub.filter(pl.col("pref_name") == prefecture)

    region_query = city_code or municipality
    if region_query is not None:
        if "city_code" in sub.columns:
            codes = DEFAULT_REGION_MASTER.expand_city_codes(
                str(region_query), prefecture=prefecture
            )
            if codes:
                sub = sub.filter(pl.col("city_code").is_in(list(codes)))
            elif "municipality" in sub.columns:
                sub = sub.filter(pl.col("municipality") == str(region_query))
            else:
                sub = sub.slice(0, 0)
        elif "municipality" in sub.columns:
            sub = sub.filter(pl.col("municipality") == str(region_query))

    if len(sub) == 0:
        warnings.warn(
            f"指定条件に該当する地域データが0件です（prefecture={prefecture!r}, "
            f"municipality={municipality!r}, city_code={city_code!r}）。",
            UserWarning,
            stacklevel=2,
        )

    canonical, (raw_col, _, min_col, _, _, _) = resolve_metric(metric)

    raw_top_ids: set[str] = set()
    cons_top_ids: set[str] = set()
    if "unit_id" in sub.columns and top_n > 0 and len(sub) > 0:
        raw_top_ids = set(
            _deterministic_sort(sub, raw_col, descending=True).head(top_n)["unit_id"].to_list()
        )
        if min_col in sub.columns:
            cons_top_ids = set(
                _deterministic_sort(sub, min_col, descending=True).head(top_n)["unit_id"].to_list()
            )
        else:
            cons_ref = compute_sensitivity(sub, metric=canonical, unknown_share_max=1.0).frame
            cons_top_ids = set(cons_ref.head(top_n)["unit_id"].to_list())

    rows: list[dict[str, Any]] = []
    for sh in effective_shares:
        _validate_and_rationalize_shares(0.0, sh)
        sf = compute_sensitivity(sub, metric=canonical, unknown_share_max=sh).frame
        n_total = len(sf)
        vc = dict(sf.group_by("scenario_verdict").len().iter_rows()) if n_total else {}
        n_inc = int(vc.get("increase", 0))
        n_dec = int(vc.get("decrease", 0))
        n_flat = int(vc.get("unchanged", 0))
        n_ind = int(vc.get("indeterminate", 0))
        n_miss = int(vc.get("missing", 0))
        denom = n_total - n_miss
        ind_rate: float | None = round(100.0 * n_ind / denom, 2) if denom > 0 else None

        ov_raw = None
        ov_cons = None
        if "unit_id" in sf.columns and top_n > 0 and n_total > 0:
            cur_top = set(sf.head(top_n)["unit_id"].to_list())
            ov_raw = len(cur_top & raw_top_ids)
            ov_cons = len(cur_top & cons_top_ids)

        rows.append(
            {
                "metric": canonical,
                "unknown_share_max": float(sh),
                "total_units": n_total,
                "increase": n_inc,
                "decrease": n_dec,
                "unchanged": n_flat,
                "indeterminate": n_ind,
                "missing": n_miss,
                "indeterminate_rate_pct": ind_rate,
                f"top_{top_n}_overlap_vs_raw": ov_raw,
                f"top_{top_n}_overlap_vs_conservative": ov_cons,
            }
        )
    return pl.DataFrame(rows)
