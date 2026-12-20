"""Municipality-level imputation profile diagnostics (2025 CANCEIS reference).

Helps users evaluate whether a chosen scenario assumption (e.g., `unknown_share_max=0.05`)
is realistic for a given municipality, WITHOUT presenting 5% as a universal default.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from machi.regions import DEFAULT_REGION_MASTER


def compute_small_area_profile(
    label: str,
    *,
    year: int,
    pop_total: int,
    age_unknown_total: int,
    c09_inc_total: int,
    raw_c09: np.ndarray,
    imp_c09: np.ndarray,
    prop_c09: np.ndarray,
    u_arr: np.ndarray,
    thresholds: tuple[float, ...] = (0.01, 0.03, 0.05, 0.10, 0.20),
    excluded_scope_diff: int = 0,
    indeterminate_rate_pct: float | None = None,
) -> dict[str, Any]:
    """Compute a comprehensive municipality imputation profile from aligned small-area arrays."""
    valid = np.isfinite(raw_c09) & np.isfinite(imp_c09) & np.isfinite(prop_c09) & np.isfinite(u_arr)
    raw_v = raw_c09[valid]
    imp_v = imp_c09[valid]
    prop_v = prop_c09[valid]
    u_v = u_arr[valid]
    inc_v = imp_v - raw_v

    imp_sum = float(np.abs(imp_v).sum())
    raw_err = raw_v - imp_v
    prop_err = prop_v - imp_v

    raw_mae = float(np.abs(raw_err).mean()) if raw_v.size else None
    prop_mae = float(np.abs(prop_err).mean()) if prop_v.size else None
    raw_wape = float(100.0 * np.abs(raw_err).sum() / imp_sum) if imp_sum > 0 else None
    prop_wape = float(100.0 * np.abs(prop_err).sum() / imp_sum) if imp_sum > 0 else None

    # Small areas with U > 0 (where share = inc / U is well-defined).
    has_u = u_v > 0
    shares = (inc_v[has_u] / u_v[has_u]) if has_u.any() else np.array([], dtype=np.float64)
    u_pos = u_v[has_u]

    quantiles: dict[str, float | None]
    if shares.size:
        quantiles = {
            "p25": round(float(np.percentile(shares, 25)), 5),
            "p50_median": round(float(np.percentile(shares, 50)), 5),
            "p75": round(float(np.percentile(shares, 75)), 5),
            "p90": round(float(np.percentile(shares, 90)), 5),
            "p95": round(float(np.percentile(shares, 95)), 5),
        }
        simple_mean_share = round(float(shares.mean()), 5)
        weighted_mean_share = round(float(inc_v[has_u].sum() / u_pos.sum()), 5)
    else:
        quantiles = {"p25": None, "p50_median": None, "p75": None, "p90": None, "p95": None}
        simple_mean_share = None
        weighted_mean_share = None

    exceed_counts: dict[str, dict[str, Any]] = {}
    for thr in thresholds:
        cnt = int(np.sum(shares > thr)) if shares.size else 0
        pct = round(100.0 * cnt / shares.size, 2) if shares.size else None
        key = f"{thr:.2f}"
        exceed_counts[key] = {"count": cnt, "total_with_u": int(shares.size), "pct": pct}

    # Distribution stratified by age-unknown count bin.
    by_u_bin: dict[str, dict[str, Any]] = {}
    for bname, lo, hi in (
        ("1_to_9", 1, 9),
        ("10_to_49", 10, 49),
        ("50_to_99", 50, 99),
        ("100_plus", 100, 10**9),
    ):
        bm = has_u & (u_v >= lo) & (u_v <= hi)
        if bm.any():
            bs = inc_v[bm] / u_v[bm]
            gt5 = int(np.sum(bs > 0.05))
            by_u_bin[bname] = {
                "regions": int(bm.sum()),
                "weighted_share_pct": round(100.0 * float(inc_v[bm].sum() / u_v[bm].sum()), 3),
                "simple_mean_share_pct": round(100.0 * float(bs.mean()), 3),
                "median_share_pct": round(100.0 * float(np.median(bs)), 3),
                "gt_5pct_count": gt5,
                "gt_5pct_rate_pct": round(100.0 * gt5 / int(bm.sum()), 2),
            }

    return {
        "label": label,
        "year": year,
        "pop_total": int(pop_total),
        "age_unknown_total": int(age_unknown_total),
        "unknown_rate_pct": round(100.0 * age_unknown_total / pop_total, 3)
        if pop_total > 0
        else None,
        "official_c09_inc_total": int(c09_inc_total),
        "official_c09_share_city_level_pct": round(100.0 * c09_inc_total / age_unknown_total, 3)
        if age_unknown_total > 0
        else None,
        "evaluated_small_areas": int(valid.sum()),
        "small_areas_with_unknown": int(shares.size),
        "excluded_scope_diff_rows": int(excluded_scope_diff),
        "small_area_simple_mean_share": simple_mean_share,
        "small_area_weighted_mean_share": weighted_mean_share,
        "share_quantiles": quantiles,
        "exceedance_by_threshold": exceed_counts,
        "share_by_unknown_bin": by_u_bin,
        "raw_mae": round(raw_mae, 4) if raw_mae is not None else None,
        "raw_wape_pct": round(raw_wape, 3) if raw_wape is not None else None,
        "prop_mae": round(prop_mae, 4) if prop_mae is not None else None,
        "prop_wape_pct": round(prop_wape, 3) if prop_wape is not None else None,
        "indeterminate_rate_pct": indeterminate_rate_pct,
        "note": (
            "2025年公式補完値（CANCEIS）との比較参考値です。"
            "2020年の実年齢分布や全国共通の妥当なしきい値を保証するものではありません。"
        ),
    }


def load_imputation_profiles(
    path: str | Path = "data/processed/imputation_profiles_2025.json",
) -> dict[str, Any]:
    p = Path(path)
    if not p.exists():
        return {}
    return json.loads(p.read_text(encoding="utf-8"))


def lookup_imputation_profile(
    region: str | None = None,
    *,
    profile_path: str | Path = "data/processed/imputation_profiles_2025.json",
    threshold: float = 0.05,
) -> dict[str, Any]:
    """Retrieve a stored 2025 imputation profile by region code or name."""
    data = load_imputation_profiles(profile_path)
    if not data:
        raise FileNotFoundError(
            f"Imputation profiles not found at {profile_path}. "
            "Run `python scripts/analyze_age_structure.py` to generate them."
        )

    profiles: dict[str, dict[str, Any]] = data.get("profiles", {})
    if region is None:
        return {
            "year": data.get("year", 2025),
            "available_regions": list(profiles.keys()),
            "concentration": data.get("concentration", {}),
            "profiles": profiles,
        }

    q = region.strip()
    if q in profiles:
        result = dict(profiles[q])
    else:
        # Try canonical code expansion via RegionMaster.
        codes = DEFAULT_REGION_MASTER.expand_city_codes(q)
        matched = None
        for _key, prof in profiles.items():
            pcodes = tuple(prof.get("city_codes", ()))
            if codes and set(codes) == set(pcodes):
                matched = prof
                break
            if prof.get("label") == q or q in prof.get("aliases", []):
                matched = prof
                break
        if matched is None:
            raise KeyError(
                f"補完プロファイルが見つかりません: {region!r}（利用可能: {list(profiles.keys())}）"
            )
        result = dict(matched)

    # Highlight requested threshold exceedance explicitly.
    tkey = f"{threshold:.2f}"
    exc = result.get("exceedance_by_threshold", {}).get(tkey)
    if exc is None or float(tkey) != threshold:
        raise ValueError(f"利用可能な閾値: {list(result['exceedance_by_threshold'])}")
    if exc is not None:
        result["requested_threshold"] = threshold
        result["requested_threshold_exceedance"] = exc
        result["context_message"] = (
            f"{result['year']}年の{result['label']}では、評価対象{exc['total_with_u']}地域のうち"
            f"{exc['count']}地域（{exc['pct']}%）で公式補完配分率が{threshold * 100:.1f}%を超えています。"
        )
    return result
