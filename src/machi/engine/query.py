"""Lazy, copy-minimizing query view (`ComparisonResult`) over a `ColumnarIndex`."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import polars as pl
import pyarrow as pa
import pyarrow.compute as pc

from machi.compare.provenance import ProvenanceBundle
from machi.compare.robustness import (
    AnalysisTable,
    compute_robustness,
    compute_sensitivity,
    compute_sensitivity_curve,
)
from machi.engine.index import ColumnarIndex
from machi.regions import DEFAULT_REGION_MASTER

# Explicit alias table resolving user-friendly filter names with documented definitions.
FILTER_ALIASES: dict[str, tuple[str, str, str]] = {
    # alias: (canonical_column, op, definition_note)
    "prefecture": ("pref_name", "==", "都道府県名一致"),
    "municipality": ("municipality", "==", "市区町村名一致"),
    "city_code": ("city_code", "==", "市区町村コード(5桁)一致"),
    "child_delta_min": ("child_delta", ">=", "0〜9歳 実人数差の下限（人）"),
    "child_delta_max": ("child_delta", "<=", "0〜9歳 実人数差の上限（人）"),
    "child_growth_rate_min": ("child_growth_rate", ">=", "0〜9歳 変化率の下限（比率: 0.1=+10%）"),
    "child_growth_rate_max": ("child_growth_rate", "<=", "0〜9歳 変化率の上限（比率）"),
    # Backward-friendly alias clearly logged in summary() as 0-9歳変化率
    "child_growth_min": (
        "child_growth_rate",
        ">=",
        "0〜9歳 変化率の下限（エイリアス: child_growth_rate_min）",
    ),
    "child014_delta_min": ("child014_delta", ">=", "0〜14歳 実人数差の下限（人）"),
    "child014_delta_max": ("child014_delta", "<=", "0〜14歳 実人数差の上限（人）"),
    "child014_growth_rate_min": ("child014_growth_rate", ">=", "0〜14歳 変化率の下限（比率）"),
    "child014_verdict": (
        "child014_verdict",
        "==",
        "0〜14歳 年齢不詳感度判定（increase/decrease/unchanged/indeterminate）",
    ),
    "working_delta_min": ("working_delta", ">=", "15〜64歳 実人数差の下限（人）"),
    "working_delta_max": ("working_delta", "<=", "15〜64歳 実人数差の上限（人）"),
    "working_growth_rate_min": ("working_growth_rate", ">=", "15〜64歳 変化率の下限（比率）"),
    "working_verdict": (
        "working_verdict",
        "==",
        "15〜64歳 年齢不詳感度判定（increase/decrease/unchanged/indeterminate）",
    ),
    "adult_delta_min": ("adult_delta", ">=", "30〜44歳 実人数差の下限（人）"),
    "adult_delta_max": ("adult_delta", "<=", "30〜44歳 実人数差の上限（人）"),
    "adult_growth_rate_min": ("adult_growth_rate", ">=", "30〜44歳 変化率の下限（比率）"),
    "adult_verdict": (
        "adult_verdict",
        "==",
        "30〜44歳 年齢不詳感度判定（increase/decrease/unchanged/indeterminate）",
    ),
    "elderly_delta_min": ("elderly_delta", ">=", "65歳以上 実人数差の下限（人）"),
    "elderly_delta_max": ("elderly_delta", "<=", "65歳以上 実人数差の上限（人）"),
    "elderly_growth_rate_min": ("elderly_growth_rate", ">=", "65歳以上 変化率の下限（比率）"),
    "elderly_verdict": (
        "elderly_verdict",
        "==",
        "65歳以上 年齢不詳感度判定（increase/decrease/unchanged/indeterminate）",
    ),
    "elderly75_delta_min": ("elderly75_delta", ">=", "75歳以上 実人数差の下限（人）"),
    "elderly75_delta_max": ("elderly75_delta", "<=", "75歳以上 実人数差の上限（人）"),
    "elderly75_growth_rate_min": ("elderly75_growth_rate", ">=", "75歳以上 変化率の下限（比率）"),
    "elderly75_verdict": (
        "elderly75_verdict",
        "==",
        "75歳以上 年齢不詳感度判定（increase/decrease/unchanged/indeterminate）",
    ),
    "elderly_rate_min": (
        "elderly_rate_2020",
        ">=",
        "2020年高齢化率の下限（エイリアス: elderly_rate_2020_min）",
    ),
    "elderly_rate_2020_min": (
        "elderly_rate_2020",
        ">=",
        "2020年高齢化率の下限（年齢判明人口ベース）",
    ),
    "elderly_rate_2025_min": (
        "elderly_rate_2025",
        ">=",
        "2025年高齢化率の下限（年齢判明人口ベース）",
    ),
    "elderly_rate_pt_max": ("elderly_rate_pt", "<=", "高齢化率変化(pt)の上限"),
    "detached_house_ratio_min": (
        "detached_house_ratio_2020",
        ">=",
        "2020年一戸建て世帯割合の下限（主世帯ベース）",
    ),
    "apartment_delta_max": ("apartment_delta", "<=", "共同住宅世帯数の増減上限（世帯）"),
    "pop_2020_min": ("pop_total_2020", ">=", "2020年総人口の下限（人）"),
    "pop_2025_min": ("pop_total_2025", ">=", "2025年総人口の下限（人）"),
    "child_verdict": (
        "child_verdict",
        "==",
        "0〜9歳 年齢不詳感度判定（increase/decrease/unchanged/indeterminate）",
    ),
    "stat_status": ("stat_status", "==", "統計整合ステータス"),
    "boundary_status": ("boundary_status", "==", "境界検証ステータス"),
    "comparability": ("comparability", "==", "統合比較可能性ステータス"),
}


@dataclass(frozen=True)
class ComparisonResult:
    """Immutable lazy view over a `ColumnarIndex`.

    Chaining `filter()`, `sort()`, and `limit()` creates only lightweight descriptor
    objects without copying any underlying numeric arrays.
    """

    index: ColumnarIndex
    filters: tuple[tuple[str, str, Any], ...] = ()
    applied_notes: tuple[str, ...] = ()
    sort_col: str | None = None
    descending: bool = True
    row_limit: int | None = None
    provenance: ProvenanceBundle | None = None
    mode: str = "conservative"
    _cached_eval: tuple[int, np.ndarray] | None = field(default=None, repr=False, compare=False)

    @property
    def metric(self) -> str:
        """Default 0–9 ranking score. Raw data columns never change meaning."""
        return {
            "raw": "child_delta",
            "conservative": "child_delta_min",
            "estimated": "child_estimated_delta",
        }[self.mode]

    def _eval(self) -> tuple[int, np.ndarray]:
        mask = self.index.evaluate_mask(list(self.filters))
        total, idx = self.index.top_k_indices(
            mask,
            sort_col=self.sort_col,
            descending=self.descending,
            limit=self.row_limit,
        )
        return total, idx

    def filter(
        self,
        *raw_conditions: tuple[str, str, Any],
        prefecture: str | None = None,
        municipality: str | None = None,
        child_delta_min: int | None = None,
        score_min: float | None = None,
        score_max: float | None = None,
        **kwargs: Any,
    ) -> ComparisonResult:
        """Apply filter predicates lazily.

        Supports named aliases (e.g., `prefecture="大阪府"`, `child_delta_min=20`,
        `elderly_rate_2020_min=0.3`) and generic `<col>_{min,max}` / `<col>=val`.
        """
        kwargs.update(
            prefecture=prefecture,
            municipality=municipality,
            child_delta_min=child_delta_min,
            score_min=score_min,
            score_max=score_max,
        )
        new_filters = list(self.filters)
        new_notes = list(self.applied_notes)

        for cond in raw_conditions:
            new_filters.append(cond)
            new_notes.append(f"{cond[0]} {cond[1]} {cond[2]!r}")

        for key, val in kwargs.items():
            if val is None:
                continue
            if key in ("score_min", "score_max"):
                new_filters.append((self.metric, ">=" if key == "score_min" else "<=", val))
                new_notes.append(f"{key}={val} ({self.metric})")
            elif (
                key in ("municipality", "city_code")
                and isinstance(val, str)
                and "city_code" in self.index.categories
            ):
                codes = DEFAULT_REGION_MASTER.expand_city_codes(
                    val, prefecture=kwargs.get("prefecture")
                )
                if codes:
                    op = "==" if len(codes) == 1 else "in"
                    v: Any = codes[0] if len(codes) == 1 else codes
                    new_filters.append(("city_code", op, v))
                    new_notes.append(f"{key}={val!r} -> city_code {op} {v!r} (地域マスター解決)")
                else:
                    col, op, desc = FILTER_ALIASES[key]
                    new_filters.append((col, op, val))
                    new_notes.append(f"{key}={val!r} ({desc})")
            elif key in FILTER_ALIASES:
                col, op, desc = FILTER_ALIASES[key]
                if op == "==" and isinstance(val, (tuple, list, set)):
                    op = "in"
                    val = tuple(val)
                new_filters.append((col, op, val))
                new_notes.append(f"{key}={val!r} ({desc})")
            elif key.endswith("_min"):
                col = key[:-4]
                new_filters.append((col, ">=", val))
                new_notes.append(f"{col} >= {val!r}")
            elif key.endswith("_max"):
                col = key[:-4]
                new_filters.append((col, "<=", val))
                new_notes.append(f"{col} <= {val!r}")
            elif key.endswith("_in"):
                col = key[:-3]
                new_filters.append((col, "in", tuple(val)))
                new_notes.append(f"{col} in {list(val)!r}")
            else:
                op = "in" if isinstance(val, (list, tuple, set)) else "=="
                v = tuple(val) if op == "in" else val
                new_filters.append((key, op, v))
                new_notes.append(f"{key} {op} {val!r}")

        for column, _, _ in new_filters:
            if column not in self.index.categories and column not in self.index.numeric:
                raise KeyError(
                    f"検索列 {column} がありません。db.definitions() で指標を確認してください"
                )
        return ComparisonResult(
            index=self.index,
            filters=tuple(new_filters),
            applied_notes=tuple(new_notes),
            sort_col=self.sort_col,
            descending=self.descending,
            row_limit=self.row_limit,
            provenance=self.provenance,
            mode=self.mode,
        )

    def sort(self, column: str, *, descending: bool = True) -> ComparisonResult:
        """Set sort column (executed lazily on index vector)."""
        # Resolve friendly sort alias.
        col = "child_growth_rate" if column == "child_growth" else column
        if col not in self.index.table.column_names:
            raise KeyError(f"並べ替え列 {col} がありません")
        return ComparisonResult(
            index=self.index,
            filters=self.filters,
            applied_notes=self.applied_notes,
            sort_col=col,
            descending=descending,
            row_limit=self.row_limit,
            provenance=self.provenance,
            mode=self.mode,
        )

    def limit(self, n: int) -> ComparisonResult:
        """Restrict materialized output to at most n rows."""
        if n < 0:
            raise ValueError("n は0以上を指定してください")
        if self.row_limit is not None:
            n = min(n, self.row_limit)
        return ComparisonResult(
            index=self.index,
            filters=self.filters,
            applied_notes=self.applied_notes,
            sort_col=self.sort_col,
            descending=self.descending,
            row_limit=int(n),
            provenance=self.provenance,
            mode=self.mode,
        )

    def top(self, n: int = 20, by: str | None = None) -> ComparisonResult:
        """Rank by explicit column, prior sort or mode-specific child score."""
        if by is not None:
            return self.sort(by).limit(n)
        return (self if self.sort_col else self.sort(self.metric)).limit(n)

    def __repr__(self) -> str:
        return f"ComparisonResult(mode={self.mode!r}, filters={self.filters!r}, sort={self.sort_col!r}, limit={self.row_limit!r})"

    def _repr_html_(self) -> str:
        from html import escape

        info = self.summary()
        fields = list(
            dict.fromkeys(
                c
                for c in (
                    "unit_id",
                    "municipality",
                    "area_name",
                    "boundary_status",
                    "pop_delta",
                    "child_delta",
                    "child_delta_min",
                    "child_delta_max",
                    "child_verdict",
                    self.metric,
                    self.sort_col,
                )
                if c in self.index.table.column_names
            )
        )
        df = pl.from_arrow(self.limit(10).to_arrow().select(fields))
        return (
            f"<strong>{escape(self.mode)} · {info['matched_rows']:,} 件（上限適用前）</strong>　境界未確認は探索用"
            + df._repr_html_()
        )

    def head(self, n: int = 10) -> pl.DataFrame:
        """Return top `n` rows as a Polars DataFrame."""
        return self.limit(n).to_polars()

    def count(self) -> int:
        """Return total number of rows matching filters (before `limit`)."""
        mask = self.index.evaluate_mask(list(self.filters))
        return int(mask.sum())

    def to_arrow(self) -> pa.Table:
        """Materialize matching rows as a PyArrow Table."""
        _, idx = self._eval()
        table = self.index.table
        out = table.slice(0, 0) if idx.size == 0 else table.take(pa.array(idx, type=pa.int64()))
        if self.metric not in out.column_names:
            return out
        score = out[self.metric]
        if self.mode == "conservative":
            if "child_verdict" not in out.column_names:
                return out
            direction = out["child_verdict"]
        else:
            direction = pc.fill_null(
                pc.if_else(
                    pc.greater(score, 0),
                    "increase",
                    pc.if_else(pc.less(score, 0), "decrease", "unchanged"),
                ),
                "missing",
            )
        return out.append_column("analysis_" + self.mode + "_score", score).append_column(
            "analysis_" + self.mode + "_direction", direction
        )

    def to_polars(self) -> pl.DataFrame:
        """Materialize matching rows as a Polars DataFrame."""
        return pl.from_arrow(self.to_arrow())

    def to_pandas(self) -> Any:
        """Materialize matching rows as a pandas DataFrame (requires pandas)."""
        return self.to_arrow().to_pandas()

    def summary(self) -> dict[str, Any]:
        """Return concise audit summary including comparability and indeterminate counts."""
        mask = self.index.evaluate_mask(list(self.filters))
        matched = int(mask.sum())
        info: dict[str, Any] = {
            "mode": self.mode,
            "score": self.metric,
            "score_type": {
                "raw": "原数値差",
                "conservative": "可能増減幅の下限",
                "estimated": "独自推定差（地域比例）",
            }[self.mode],
            "total_rows_in_index": self.index.n_rows,
            "matched_rows": matched,
            "applied_filters": list(self.applied_notes),
            "sort": f"{self.sort_col} ({'desc' if self.descending else 'asc'})"
            if self.sort_col
            else None,
            "limit": self.row_limit,
        }
        if matched == 0:
            return info

        def cat_counts(col: str) -> dict[str, int]:
            if col not in self.index.categories:
                return {}
            cat = self.index.categories[col]
            codes = cat.codes[mask]
            out: dict[str, int] = {}
            for lbl, code in cat.vocab.items():
                c = int((codes == code).sum())
                if c > 0:
                    out[lbl] = c
            return out

        info["stat_status_counts"] = cat_counts("stat_status")
        info["boundary_status_counts"] = cat_counts("boundary_status")
        info["child_verdict_counts"] = cat_counts("child_verdict")
        if "pop_delta" in self.index.numeric:
            nc = self.index.numeric["pop_delta"]
            vals = nc.values[mask]
            if nc.valid is not None:
                vals = vals[nc.valid[mask]]
            if vals.size:
                info["pop_delta_sum"] = int(vals.sum())
        if "child_delta" in self.index.numeric:
            nc = self.index.numeric["child_delta"]
            vals = nc.values[mask]
            if nc.valid is not None:
                vals = vals[nc.valid[mask]]
            if vals.size:
                info["child_delta_sum"] = int(vals.sum())
        if self.provenance is not None:
            info["value_type"] = self.provenance.value_type
        return info

    def explain(self, unit_id: str) -> dict[str, Any]:
        """Return full provenance and methodology explanation for a single `unit_id`."""
        row_idx = self.index.lookup(unit_id)
        row = self.index.table.slice(row_idx, 1).to_pylist()[0]
        c_raw = row.get("child_delta")
        u20 = row.get("pop_age_unknown_2020")
        u25 = row.get("pop_age_unknown_2025")
        c_min = row.get("child_delta_min")
        c_max = row.get("child_delta_max")
        tip_share: float | None = None
        min_flip: int | None = None
        if c_raw is not None and u20 is not None and u25 is not None:
            if c_raw > 0 and u20 > 0:
                tip_share = c_raw / u20
                min_flip = c_raw + 1 if u20 >= c_raw + 1 else None
            elif c_raw < 0 and u25 > 0:
                tip_share = (-c_raw) / u25
                min_flip = (-c_raw) + 1 if u25 >= (-c_raw) + 1 else None
        can_flat = (c_min <= 0 <= c_max) if (c_min is not None and c_max is not None) else None
        can_rev = (c_min < 0 < c_max) if (c_min is not None and c_max is not None) else None
        return {
            "values": row,
            "mode": self.mode,
            "score": row.get(self.metric),
            "score_column": self.metric,
            "unit_id": unit_id,
            "name": f"{row.get('pref_name', '')}{row.get('municipality', '')}{row.get('area_name', '')}",
            "stat_status": row.get("stat_status"),
            "stat_reason": row.get("stat_reason"),
            "boundary_status": row.get("boundary_status"),
            "boundary_iou": row.get("boundary_iou"),
            "boundary_reason": row.get("boundary_reason"),
            "member_keys_2020": row.get("member_keys_2020"),
            "member_keys_2025": row.get("member_keys_2025"),
            "child_0_9": {
                "2020": row.get("pop_0_9_2020"),
                "2025": row.get("pop_0_9_2025"),
                "delta": c_raw,
                "growth_rate": row.get("child_growth_rate"),
                "delta_min": c_min,
                "delta_max": c_max,
                "verdict": row.get("child_verdict"),
                "tipping_share": tip_share,
                "min_flip_count": min_flip,
                "can_be_flat": can_flat,
                "can_reverse_direction": can_rev,
            },
            "age_unknown": {
                "2020": u20,
                "2025": u25,
            },
            "provenance": self.provenance.to_dict() if self.provenance else None,
        }

    def robustness(self, *, metric: str = "child_delta") -> AnalysisTable:
        """Compute tipping-point shares, minimum flip counts, and robustness labels.

        Note: Deterministic sensitivity analysis only (NOT probabilistic confidence).
        """
        return compute_robustness(self.to_polars(), metric=metric, provenance=self.provenance)

    def sensitivity(
        self,
        *,
        metric: str = "child_delta",
        unknown_share_max: float | None = None,
        unknown_share_min: float = 0.0,
    ) -> AnalysisTable:
        """Evaluate scenario bounds assuming unknown shares lie in [min, max]."""
        return compute_sensitivity(
            self.to_polars(),
            metric=metric,
            unknown_share_max=unknown_share_max,
            unknown_share_min=unknown_share_min,
            provenance=self.provenance,
        )

    def sensitivity_curve(
        self,
        *,
        metric: str = "child_delta",
        shares: tuple[float, ...] | list[float] | None = None,
        municipality: str | None = None,
        prefecture: str | None = None,
        city_code: str | None = None,
        top_n: int = 20,
    ) -> pl.DataFrame:
        """Summarize verdict counts & Top-N stability across multiple unknown-share caps."""
        return compute_sensitivity_curve(
            self.to_polars(),
            metric=metric,
            shares=shares,
            municipality=municipality,
            prefecture=prefecture,
            city_code=city_code,
            top_n=top_n,
        )

    def to_csv(self, path: str | Path) -> Path:
        """Export materialized rows to UTF-8 BOM CSV (Excel-friendly on macOS/Windows)."""
        from machi.export.tabular import export_csv

        return export_csv(self.to_polars(), Path(path))

    def to_excel(self, path: str | Path) -> Path:
        """Export materialized rows + summary + provenance sheets to Excel (.xlsx)."""
        from machi.export.tabular import export_excel

        return export_excel(
            self.to_polars(),
            Path(path),
            summary=self.summary(),
            provenance=self.provenance,
        )

    def to_web_bundle(self, output_dir: str | Path) -> Path:
        """Export schema-driven manifest.json + TypedArray binary columns for web frontends."""
        from machi.export.web_bundle import export_web_bundle

        return export_web_bundle(
            self.to_polars(),
            Path(output_dir),
            provenance=self.provenance,
        )
