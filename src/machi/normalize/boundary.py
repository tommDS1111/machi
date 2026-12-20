"""Multi-criteria boundary comparability evaluator.

CRITICAL: IoU alone NEVER confirms geographic identity. A high IoU (e.g., >= 0.98)
can hide split enclaves, long slivers, Hausdorff boundary shifts, or changed
polygon topology. This module computes multiple geometric metrics in a metric
CRS (UTM zone auto-selected per geometry) and applies a configurable BoundaryPolicy.
"""

from __future__ import annotations

import zipfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from machi.config import BoundaryPolicy


@dataclass(frozen=True)
class BoundaryMetrics:
    """Geometric comparison metrics between two census-year polygons."""

    boundary_status: str  # "verified" | "needs_review" | "unverified_missing_boundary"
    iou: float | None
    area_2020_m2: float | None
    area_2025_m2: float | None
    area_ratio_diff: float | None
    symmetric_diff_ratio: float | None
    centroid_shift_m: float | None
    hausdorff_distance_m: float | None
    part_count_2020: int | None
    part_count_2025: int | None
    name_consistent: bool | None
    failed_checks: tuple[str, ...]
    reason: str

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["failed_checks"] = list(self.failed_checks)
        return d


def _count_parts(geom: Any) -> int:
    if geom is None or geom.is_empty:
        return 0
    gtype = geom.geom_type
    if gtype == "Polygon":
        return 1
    if gtype in ("MultiPolygon", "GeometryCollection"):
        return sum(1 for part in geom.geoms if part.geom_type == "Polygon" and not part.is_empty)
    return 0


def _ensure_metric_crs(geom_a: Any, geom_b: Any, source_crs: Any) -> tuple[Any, Any]:
    """Project WGS84/geographic geometries to an appropriate UTM metric CRS."""
    from pyproj import CRS, Transformer
    from shapely.ops import transform

    crs = CRS.from_user_input(source_crs) if source_crs is not None else None
    if crs is not None and crs.is_projected:
        if any(axis.unit_conversion_factor != 1 for axis in crs.axis_info[:2]):
            raise ValueError("メートル単位の投影座標系が必要です")
        return geom_a, geom_b

    # Compute approximate centroid longitude/latitude to choose UTM zone (Japan: 51N-56N).
    c = geom_a.centroid if not geom_a.is_empty else geom_b.centroid
    lon, lat = float(c.x), float(c.y)
    zone = int((lon + 180.0) // 6.0) + 1
    epsg = 32600 + zone if lat >= 0 else 32700 + zone
    src = crs if crs is not None else CRS.from_epsg(4326)
    transformer = Transformer.from_crs(src, CRS.from_epsg(epsg), always_xy=True)
    return transform(transformer.transform, geom_a), transform(transformer.transform, geom_b)


def _normalize_name(name: str | None) -> str:
    """Normalize Japanese area names including Arabic<->Kanji chome numerals."""
    import re
    import unicodedata

    if not name:
        return ""
    s = unicodedata.normalize("NFKC", str(name)).strip().replace(" ", "").replace("　", "")
    kmap = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}

    def kanji_to_int(m: re.Match[str]) -> str:
        raw = m.group(1)
        if "十" in raw:
            parts = raw.split("十")
            tens = kmap.get(parts[0], 1) if parts[0] else 1
            ones = kmap.get(parts[1], 0) if len(parts) > 1 and parts[1] else 0
            return f"{tens * 10 + ones}丁目"
        return f"{kmap[raw]}丁目"

    return re.sub(
        r"([一二三四五六七八九]?十[一二三四五六七八九]?|[一二三四五六七八九])丁目", kanji_to_int, s
    )


def evaluate_boundary_pair(
    geom_base: Any | None,
    geom_target: Any | None,
    *,
    policy: BoundaryPolicy | None = None,
    source_crs: Any = "EPSG:4326",
    name_base: str | None = None,
    name_target: str | None = None,
) -> BoundaryMetrics:
    """Evaluate comparability of two geometries under a multi-criteria BoundaryPolicy.

    If either geometry is missing, returns `unverified_missing_boundary`.
    """
    from shapely.validation import make_valid

    pol = policy or BoundaryPolicy()

    if geom_base is None or geom_target is None or geom_base.is_empty or geom_target.is_empty:
        return BoundaryMetrics(
            boundary_status="unverified_missing_boundary",
            iou=None,
            area_2020_m2=None,
            area_2025_m2=None,
            area_ratio_diff=None,
            symmetric_diff_ratio=None,
            centroid_shift_m=None,
            hausdorff_distance_m=None,
            part_count_2020=_count_parts(geom_base) if geom_base is not None else None,
            part_count_2025=_count_parts(geom_target) if geom_target is not None else None,
            name_consistent=(
                (_normalize_name(name_base) == _normalize_name(name_target))
                if (name_base is not None and name_target is not None)
                else None
            ),
            failed_checks=("missing_geometry",),
            reason="片年または両年の境界ポリゴンが未取得・空のため未検証",
        )

    ga, gb = _ensure_metric_crs(geom_base, geom_target, source_crs)
    if not ga.is_valid:
        ga = make_valid(ga)
    if not gb.is_valid:
        gb = make_valid(gb)

    area_a = float(ga.area)
    area_b = float(gb.area)
    max_area = max(area_a, area_b)
    if min(area_a, area_b) <= 0.0:
        return BoundaryMetrics(
            boundary_status="needs_review",
            iou=0.0,
            area_2020_m2=area_a,
            area_2025_m2=area_b,
            area_ratio_diff=None,
            symmetric_diff_ratio=None,
            centroid_shift_m=None,
            hausdorff_distance_m=None,
            part_count_2020=_count_parts(ga),
            part_count_2025=_count_parts(gb),
            name_consistent=None,
            failed_checks=("zero_area",),
            reason="面積が0以下のため要確認",
        )

    inter_area = float(ga.intersection(gb).area)
    union_area = float(ga.union(gb).area)
    sym_diff_area = float(ga.symmetric_difference(gb).area)

    iou = inter_area / union_area if union_area > 0.0 else 0.0
    area_ratio_diff = abs(area_b - area_a) / max_area
    sym_diff_ratio = sym_diff_area / union_area if union_area > 0.0 else 1.0
    centroid_shift_m = float(ga.centroid.distance(gb.centroid))
    hausdorff_m = float(ga.hausdorff_distance(gb))
    parts_a = _count_parts(ga)
    parts_b = _count_parts(gb)

    name_ok: bool | None = None
    if _normalize_name(name_base) and _normalize_name(name_target):
        name_ok = _normalize_name(name_base) == _normalize_name(name_target)

    failed: list[str] = []
    if iou < pol.min_iou:
        failed.append(f"iou({iou:.4f}<{pol.min_iou:.4f})")
    if area_ratio_diff > pol.max_area_ratio_diff:
        failed.append(f"area_ratio_diff({area_ratio_diff:.4f}>{pol.max_area_ratio_diff:.4f})")
    if sym_diff_ratio > pol.max_symmetric_diff_ratio:
        failed.append(f"sym_diff_ratio({sym_diff_ratio:.4f}>{pol.max_symmetric_diff_ratio:.4f})")
    if centroid_shift_m > pol.max_centroid_shift_m:
        failed.append(f"centroid_shift_m({centroid_shift_m:.1f}>{pol.max_centroid_shift_m:.1f})")
    if hausdorff_m > pol.max_hausdorff_distance_m:
        failed.append(f"hausdorff_m({hausdorff_m:.1f}>{pol.max_hausdorff_distance_m:.1f})")
    if pol.require_same_part_count and parts_a != parts_b:
        failed.append(f"part_count({parts_a}!={parts_b})")
    if pol.require_name_consistency and name_ok is not True:
        failed.append(f"name_mismatch({name_base}!={name_target})")

    if failed:
        return BoundaryMetrics(
            boundary_status="needs_review",
            iou=iou,
            area_2020_m2=area_a,
            area_2025_m2=area_b,
            area_ratio_diff=area_ratio_diff,
            symmetric_diff_ratio=sym_diff_ratio,
            centroid_shift_m=centroid_shift_m,
            hausdorff_distance_m=hausdorff_m,
            part_count_2020=parts_a,
            part_count_2025=parts_b,
            name_consistent=name_ok,
            failed_checks=tuple(failed),
            reason="境界判定基準未達: " + ", ".join(failed),
        )

    return BoundaryMetrics(
        boundary_status="verified",
        iou=iou,
        area_2020_m2=area_a,
        area_2025_m2=area_b,
        area_ratio_diff=area_ratio_diff,
        symmetric_diff_ratio=sym_diff_ratio,
        centroid_shift_m=centroid_shift_m,
        hausdorff_distance_m=hausdorff_m,
        part_count_2020=parts_a,
        part_count_2025=parts_b,
        name_consistent=name_ok,
        failed_checks=(),
        reason="全境界判定基準を満たす",
    )


def audit_single_year_boundary_zip(zip_path: Path) -> dict[str, Any]:
    """Audit geometry quality of a single-year e-Stat GIS boundary ZIP."""
    import geopandas as gpd

    with zipfile.ZipFile(zip_path) as zf:
        shp_names = [n for n in zf.namelist() if n.lower().endswith(".shp")]
    if not shp_names:
        return {"zip": zip_path.name, "error": "no_shp_found", "feature_count": 0}

    shp_uri = f"zip://{zip_path}!{shp_names[0]}"
    try:
        gdf = gpd.read_file(shp_uri)
    except Exception:
        gdf = gpd.read_file(shp_uri, encoding="cp932")

    n_features = len(gdf)
    if n_features == 0:
        return {"zip": zip_path.name, "feature_count": 0, "invalid_count": 0, "empty_count": 0}

    # Check validity & area in metric CRS.
    crs = gdf.crs
    c = gdf.geometry.iloc[0].centroid
    zone = int((float(c.x) + 180.0) // 6.0) + 1
    proj_gdf = gdf.to_crs(epsg=32600 + zone) if (crs is not None and not crs.is_projected) else gdf
    invalid_count = int((~gdf.geometry.is_valid).sum())
    empty_count = int(gdf.geometry.is_empty.sum())
    areas_km2 = proj_gdf.geometry.area / 1e6

    key_col = "KEY_CODE" if "KEY_CODE" in gdf.columns else None
    unique_keys = int(gdf[key_col].nunique()) if key_col else 0

    return {
        "zip": zip_path.name,
        "crs": str(crs),
        "projected_crs": str(proj_gdf.crs),
        "feature_count": n_features,
        "unique_key_codes": unique_keys,
        "invalid_count": invalid_count,
        "empty_count": empty_count,
        "total_area_km2": round(float(areas_km2.sum()), 3),
        "key_col": key_col,
        "columns": list(gdf.columns)[:16],
    }


def load_boundary_geometries(zip_path: Path) -> tuple[dict[str, Any], Any]:
    """Load KEY_CODE -> geometry mapping and CRS from an e-Stat GIS boundary ZIP."""
    import geopandas as gpd
    from shapely.ops import unary_union

    with zipfile.ZipFile(zip_path) as zf:
        shp_names = [n for n in zf.namelist() if n.lower().endswith(".shp")]
    if not shp_names:
        return {}, None

    shp_uri = f"zip://{zip_path}!{shp_names[0]}"
    try:
        gdf = gpd.read_file(shp_uri)
    except Exception:
        gdf = gpd.read_file(shp_uri, encoding="cp932")

    if "KEY_CODE" not in gdf.columns:
        return {}, gdf.crs

    geoms: dict[str, list[Any]] = {}
    for k, g in zip(gdf["KEY_CODE"].astype(str), gdf.geometry, strict=False):
        if g is not None and not g.is_empty:
            geoms.setdefault(k.strip(), []).append(g)

    merged = {k: (gs[0] if len(gs) == 1 else unary_union(gs)) for k, gs in geoms.items()}
    return merged, gdf.crs
