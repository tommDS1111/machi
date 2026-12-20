"""Lazy-loaded GIS boundary matching engine with STRtree and multi-criteria ablation.

IMPORTANT: `geopandas`, `shapely`, and `pyproj` are strictly imported inside
functions so regular `machi` demographic queries NEVER load GIS libraries.
"""

from __future__ import annotations

import json
import zipfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from machi.config import BoundaryPolicy


@dataclass(frozen=True)
class BoundaryLayer:
    """Normalized single-year boundary layer projected into a metric CRS."""

    year: int
    city_code: str
    source_crs: str
    projected_crs: str
    raw_feature_count: int
    unique_key_count: int
    duplicate_key_codes: tuple[str, ...]
    water_or_zero_pop_keys: tuple[str, ...]
    enclave_multipolygon_keys: tuple[str, ...]
    invalid_repaired_count: int
    geoms: dict[str, Any]  # KEY_CODE -> Shapely geometry in projected_crs
    names: dict[str, str]  # KEY_CODE -> normalized S_NAME
    pops: dict[str, int | None]  # KEY_CODE -> JINKO if present


@dataclass(frozen=True)
class BoundaryMatchRecord:
    """Cross-year topological & geometric matching record."""

    base_keys: tuple[str, ...]
    target_keys: tuple[str, ...]
    relation: str  # 8 classes below
    iou: float | None
    area_ratio_diff: float | None
    sym_diff_ratio: float | None
    centroid_shift_m: float | None
    hausdorff_m: float | None
    part_count_base: int
    part_count_target: int
    name_changed: bool
    has_duplicate_key_code: bool
    has_enclave_multipolygon: bool
    zero_pop_or_water: bool
    micro_boundary_jitter: bool
    verdict_iou_only: str  # "verified" | "needs_review" | "unmatched"
    verdict_area_sym: str
    verdict_full_policy: str
    failed_checks_full: tuple[str, ...]
    severity: str | None = None

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["base_keys"] = list(self.base_keys)
        d["target_keys"] = list(self.target_keys)
        d["failed_checks_full"] = list(self.failed_checks_full)
        return d


def _normalize_name(name: str | None) -> str:
    """Normalize Japanese chome/area names (whitespace, full-width, Arabic<->Kanji numerals).

    Real e-Stat 2015->2020 backtest revealed that 2015 shapefiles encode chome numbers
    with full-width Arabic digits (e.g. `新町１丁目`) while 2020 shapefiles use Kanji
    numerals (`新町一丁目`). Normalizing prevents ~5,946 false name-change alarms.
    """
    import re
    import unicodedata

    if not name:
        return ""
    s = unicodedata.normalize("NFKC", str(name)).strip().replace(" ", "").replace("　", "")
    # Canonicalize numbered 条 and chome numbers like 一丁目..三十丁目 <-> 1丁目..30丁目.
    kmap = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}

    def kanji_to_int(m: re.Match[str]) -> str:
        raw = m.group(1)
        if "十" in raw:
            parts = raw.split("十")
            tens = kmap.get(parts[0], 1) if parts[0] else 1
            ones = kmap.get(parts[1], 0) if len(parts) > 1 and parts[1] else 0
            return f"{tens * 10 + ones}"
        return f"{kmap[raw]}"

    s = re.sub(
        r"([一二三四五六七八九]?十[一二三四五六七八九]?|[一二三四五六七八九])(?=丁目|条(?:[東西南北]|[0-9]|$))",
        kanji_to_int,
        s,
    )
    return s


def _choose_utm_epsg(lon: float, lat: float) -> int:
    zone = int((lon + 180.0) // 6.0) + 1
    return (32600 if lat >= 0 else 32700) + zone


def _count_poly_parts(geom: Any) -> int:
    if geom is None or geom.is_empty:
        return 0
    if geom.geom_type == "Polygon":
        return 1
    if geom.geom_type in ("MultiPolygon", "GeometryCollection"):
        return sum(1 for p in geom.geoms if p.geom_type == "Polygon" and not p.is_empty)
    return 0


def load_boundary_layer(
    zip_path: Path,
    year: int,
    city_code: str,
    *,
    target_epsg: int | None = None,
) -> BoundaryLayer:
    """Load an e-Stat GIS boundary ZIP, preserving duplicate/water/enclave metadata."""
    import geopandas as gpd
    from pyproj import CRS
    from shapely.ops import unary_union
    from shapely.validation import make_valid

    with zipfile.ZipFile(zip_path) as zf:
        shp_names = [n for n in zf.namelist() if n.lower().endswith(".shp")]
    if not shp_names:
        raise ValueError(f"No .shp found inside {zip_path}")

    uri = f"zip://{zip_path}!{shp_names[0]}"
    try:
        gdf = gpd.read_file(uri)
    except Exception:
        gdf = gpd.read_file(uri, encoding="cp932")

    src_crs = CRS.from_user_input(gdf.crs) if gdf.crs is not None else CRS.from_epsg(4326)
    if target_epsg is not None:
        proj_crs = CRS.from_epsg(target_epsg)
    elif src_crs.is_projected:
        proj_crs = src_crs
    else:
        non_empty = gdf[~gdf.geometry.is_empty]
        c = non_empty.geometry.iloc[0].centroid if len(non_empty) else None
        lon, lat = (float(c.x), float(c.y)) if c is not None else (139.7, 35.6)
        proj_crs = CRS.from_epsg(_choose_utm_epsg(lon, lat))

    gdf_proj = gdf.to_crs(proj_crs) if src_crs != proj_crs else gdf

    by_key_geoms: dict[str, list[Any]] = {}
    key_counts: dict[str, int] = {}
    names: dict[str, str] = {}
    pops: dict[str, int | None] = {}
    water_or_zero: set[str] = set()
    invalid_repaired = 0

    has_sname = "S_NAME" in gdf_proj.columns
    has_kigo = "KIGO_E" in gdf_proj.columns
    has_jinko = "JINKO" in gdf_proj.columns
    has_hcode = "HCODE" in gdf_proj.columns

    for row in gdf_proj.itertuples(index=False):
        key = str(getattr(row, "KEY_CODE", "")).strip()
        if not key:
            continue
        geom = row.geometry
        if geom is None or geom.is_empty:
            continue
        if not geom.is_valid:
            geom = make_valid(geom)
            invalid_repaired += 1

        key_counts[key] = key_counts.get(key, 0) + 1
        by_key_geoms.setdefault(key, []).append(geom)

        if has_sname and key not in names:
            names[key] = _normalize_name(getattr(row, "S_NAME", ""))
        if has_jinko:
            jval = getattr(row, "JINKO", None)
            if jval is not None:
                try:
                    jint = int(jval)
                    pops[key] = (pops.get(key) or 0) + jint
                except (TypeError, ValueError):
                    pass
        if has_kigo and str(getattr(row, "KIGO_E", "") or "").strip() not in ("", "None"):
            # E1/E2/E3 in e-Stat indicate enclaves / multiple parts.
            pass
        if has_hcode:
            hc = str(getattr(row, "HCODE", "") or "").strip()
            if hc and hc != "8101":
                water_or_zero.add(key)

    geoms: dict[str, Any] = {}
    enclaves: set[str] = set()
    for k, gs in by_key_geoms.items():
        merged = gs[0] if len(gs) == 1 else unary_union(gs)
        geoms[k] = merged
        if _count_poly_parts(merged) > 1:
            enclaves.add(k)
        if k in pops and pops[k] == 0:
            water_or_zero.add(k)

    dup_keys = tuple(sorted(k for k, cnt in key_counts.items() if cnt > 1))
    return BoundaryLayer(
        year=year,
        city_code=city_code,
        source_crs=str(src_crs.to_string()),
        projected_crs=str(proj_crs.to_string()),
        raw_feature_count=len(gdf_proj),
        unique_key_count=len(geoms),
        duplicate_key_codes=dup_keys,
        water_or_zero_pop_keys=tuple(sorted(water_or_zero)),
        enclave_multipolygon_keys=tuple(sorted(enclaves)),
        invalid_repaired_count=invalid_repaired,
        geoms=geoms,
        names=names,
        pops=pops,
    )


def _evaluate_pair_profiles(
    ga: Any,
    gb: Any,
    *,
    name_base: str,
    name_target: str,
    policy: BoundaryPolicy,
) -> tuple[float, float, float, float, float, int, int, bool, str, str, str, tuple[str, ...]]:
    """Compute geometric metrics once and evaluate 3 nested profiles."""
    area_a = float(ga.area)
    area_b = float(gb.area)
    max_area = max(area_a, area_b)
    if max_area <= 0.0:
        return (
            0.0,
            1.0,
            1.0,
            0.0,
            0.0,
            0,
            0,
            False,
            "needs_review",
            "needs_review",
            "needs_review",
            ("zero_area",),
        )

    inter = float(ga.intersection(gb).area)
    union = float(ga.union(gb).area)
    sym_diff = max(0.0, union - inter)

    iou = inter / union if union > 0.0 else 0.0
    area_ratio_diff = abs(area_b - area_a) / max_area
    sym_diff_ratio = sym_diff / union if union > 0.0 else 1.0
    centroid_shift_m = float(ga.centroid.distance(gb.centroid))
    hausdorff_m = float(ga.hausdorff_distance(gb))
    pa_cnt = _count_poly_parts(ga)
    pb_cnt = _count_poly_parts(gb)
    name_changed = bool(
        _normalize_name(name_base)
        and _normalize_name(name_target)
        and _normalize_name(name_base) != _normalize_name(name_target)
    )

    # Profile 1: IoU only
    v_iou = "verified" if iou >= policy.min_iou else "needs_review"

    # Profile 2: IoU + area ratio + symmetric diff
    v_area_sym = (
        "verified"
        if (
            iou >= policy.min_iou
            and area_ratio_diff <= policy.max_area_ratio_diff
            and sym_diff_ratio <= policy.max_symmetric_diff_ratio
        )
        else "needs_review"
    )

    # Profile 3: Full BoundaryPolicy
    failed: list[str] = []
    if iou < policy.min_iou:
        failed.append(f"iou({iou:.4f}<{policy.min_iou:.4f})")
    if area_ratio_diff > policy.max_area_ratio_diff:
        failed.append(f"area_ratio_diff({area_ratio_diff:.4f}>{policy.max_area_ratio_diff:.4f})")
    if sym_diff_ratio > policy.max_symmetric_diff_ratio:
        failed.append(f"sym_diff_ratio({sym_diff_ratio:.4f}>{policy.max_symmetric_diff_ratio:.4f})")
    if centroid_shift_m > policy.max_centroid_shift_m:
        failed.append(f"centroid_shift_m({centroid_shift_m:.1f}>{policy.max_centroid_shift_m:.1f})")
    if hausdorff_m > policy.max_hausdorff_distance_m:
        failed.append(f"hausdorff_m({hausdorff_m:.1f}>{policy.max_hausdorff_distance_m:.1f})")
    if policy.require_same_part_count and pa_cnt != pb_cnt:
        failed.append(f"part_count({pa_cnt}!={pb_cnt})")
    if policy.require_name_consistency and name_changed:
        failed.append(f"name_changed({name_base}->{name_target})")

    v_full = "needs_review" if failed else "verified"
    return (
        iou,
        area_ratio_diff,
        sym_diff_ratio,
        centroid_shift_m,
        hausdorff_m,
        pa_cnt,
        pb_cnt,
        name_changed,
        v_iou,
        v_area_sym,
        v_full,
        tuple(failed),
    )


def match_boundary_layers(
    base: BoundaryLayer,
    target: BoundaryLayer,
    *,
    policy: BoundaryPolicy | None = None,
    overlap_threshold: float = 0.10,
    minor_diff_area_m2: float = 500.0,
) -> list[BoundaryMatchRecord]:
    """Match base & target boundary layers using STRtree spatial index + connected components.

    minor_diff_area_m2 is a provisional symmetric difference threshold in m².
    Below it, review alerts are INFO without changing the verdict.

    Classifies every component into one of:
    - `same_code_same_boundary`
    - `same_code_boundary_changed`
    - `code_changed_same_boundary`
    - `split` (1:N)
    - `merge` (N:1)
    - `reorganized` (M:N)
    - `unmatched_base` / `unmatched_target`
    """
    from shapely import STRtree
    from shapely.ops import unary_union

    pol = policy or BoundaryPolicy()
    if base.projected_crs != target.projected_crs:
        raise ValueError(
            f"Projected CRS mismatch: base={base.projected_crs} vs target={target.projected_crs}. "
            "Load both layers with the same target_epsg."
        )

    b_keys = sorted(base.geoms)
    t_keys = sorted(target.geoms)
    b_dup = set(base.duplicate_key_codes)
    t_dup = set(target.duplicate_key_codes)
    b_enc = set(base.enclave_multipolygon_keys)
    t_enc = set(target.enclave_multipolygon_keys)
    b_wz = set(base.water_or_zero_pop_keys)
    t_wz = set(target.water_or_zero_pop_keys)

    # Build bipartite graph of significant spatial overlaps (plus exact code links).
    adj: dict[str, set[str]] = {}
    for k in b_keys:
        adj.setdefault(f"B:{k}", set())
    for k in t_keys:
        adj.setdefault(f"T:{k}", set())

    # Exact code edges guarantee same-code comparison even after large shifts.
    common_codes = set(b_keys) & set(t_keys)
    for k in common_codes:
        adj[f"B:{k}"].add(f"T:{k}")
        adj[f"T:{k}"].add(f"B:{k}")

    # Spatial overlap edges via STRtree for non-identical/split/merge/code-changed areas.
    if t_keys:
        t_geoms = [target.geoms[k] for k in t_keys]
        tree = STRtree(t_geoms)
        for bk in b_keys:
            bg = base.geoms[bk]
            ba = float(bg.area)
            if ba <= 0.0:
                continue
            for ti in tree.query(bg, predicate="intersects"):
                tk = t_keys[int(ti)]
                if tk == bk:
                    continue
                tg = t_geoms[int(ti)]
                ta = float(tg.area)
                if ta <= 0.0:
                    continue
                inter = float(bg.intersection(tg).area)
                if inter <= 0.0:
                    continue
                # Edge if intersection covers >= overlap_threshold of either polygon.
                if (inter / ba) >= overlap_threshold or (inter / ta) >= overlap_threshold:
                    adj[f"B:{bk}"].add(f"T:{tk}")
                    adj[f"T:{tk}"].add(f"B:{bk}")

    # Extract connected components.
    visited: set[str] = set()
    records: list[BoundaryMatchRecord] = []

    for node in sorted(adj):
        if node in visited:
            continue
        stack = [node]
        comp: list[str] = []
        visited.add(node)
        while stack:
            cur = stack.pop()
            comp.append(cur)
            for nb in adj[cur]:
                if nb not in visited:
                    visited.add(nb)
                    stack.append(nb)

        cb = tuple(sorted(n[2:] for n in comp if n.startswith("B:")))
        ct = tuple(sorted(n[2:] for n in comp if n.startswith("T:")))

        has_dup = any(k in b_dup for k in cb) or any(k in t_dup for k in ct)
        has_enc = any(k in b_enc for k in cb) or any(k in t_enc for k in ct)
        is_wz = any(k in b_wz for k in cb) or any(k in t_wz for k in ct)

        if not ct:
            records.append(
                BoundaryMatchRecord(
                    base_keys=cb,
                    target_keys=(),
                    relation="unmatched_base",
                    iou=None,
                    area_ratio_diff=None,
                    sym_diff_ratio=None,
                    centroid_shift_m=None,
                    hausdorff_m=None,
                    part_count_base=_count_poly_parts(unary_union([base.geoms[k] for k in cb])),
                    part_count_target=0,
                    name_changed=False,
                    has_duplicate_key_code=has_dup,
                    has_enclave_multipolygon=has_enc,
                    zero_pop_or_water=is_wz,
                    micro_boundary_jitter=False,
                    verdict_iou_only="unmatched",
                    verdict_area_sym="unmatched",
                    verdict_full_policy="unmatched",
                    failed_checks_full=("missing_target_boundary",),
                )
            )
            continue

        if not cb:
            records.append(
                BoundaryMatchRecord(
                    base_keys=(),
                    target_keys=ct,
                    relation="unmatched_target",
                    iou=None,
                    area_ratio_diff=None,
                    sym_diff_ratio=None,
                    centroid_shift_m=None,
                    hausdorff_m=None,
                    part_count_base=0,
                    part_count_target=_count_poly_parts(unary_union([target.geoms[k] for k in ct])),
                    name_changed=False,
                    has_duplicate_key_code=has_dup,
                    has_enclave_multipolygon=has_enc,
                    zero_pop_or_water=is_wz,
                    micro_boundary_jitter=False,
                    verdict_iou_only="unmatched",
                    verdict_area_sym="unmatched",
                    verdict_full_policy="unmatched",
                    failed_checks_full=("missing_base_boundary",),
                )
            )
            continue

        ga = base.geoms[cb[0]] if len(cb) == 1 else unary_union([base.geoms[k] for k in cb])
        gb = target.geoms[ct[0]] if len(ct) == 1 else unary_union([target.geoms[k] for k in ct])
        nb = "・".join(dict.fromkeys(base.names.get(k, "") for k in cb if base.names.get(k)))
        nt = "・".join(dict.fromkeys(target.names.get(k, "") for k in ct if target.names.get(k)))

        (
            iou,
            area_diff,
            sym_diff,
            c_shift,
            hausdorff,
            p_b,
            p_t,
            name_ch,
            v_iou,
            v_area,
            v_full,
            failed,
        ) = _evaluate_pair_profiles(ga, gb, name_base=nb, name_target=nt, policy=pol)

        severity = None
        if v_full == "needs_review":
            severity = "WARNING"
            if "zero_area" not in failed and ga.symmetric_difference(gb).area < minor_diff_area_m2:
                severity = "INFO"

        micro_jitter = (iou >= 0.995) and (hausdorff > 0.0) and (hausdorff <= 5.0)

        if len(cb) == 1 and len(ct) == 1:
            if cb[0] == ct[0]:
                relation = (
                    "same_code_same_boundary"
                    if v_full == "verified"
                    else "same_code_boundary_changed"
                )
            else:
                relation = (
                    "code_changed_same_boundary"
                    if (v_area == "verified" and hausdorff <= pol.max_hausdorff_distance_m)
                    else "reorganized"
                )
        elif len(cb) == 1 and len(ct) > 1:
            relation = "split"
        elif len(cb) > 1 and len(ct) == 1:
            relation = "merge"
        else:
            relation = "reorganized"

        records.append(
            BoundaryMatchRecord(
                base_keys=cb,
                target_keys=ct,
                relation=relation,
                iou=round(iou, 6),
                area_ratio_diff=round(area_diff, 6),
                sym_diff_ratio=round(sym_diff, 6),
                centroid_shift_m=round(c_shift, 3),
                hausdorff_m=round(hausdorff, 3),
                part_count_base=p_b,
                part_count_target=p_t,
                name_changed=name_ch,
                has_duplicate_key_code=has_dup,
                has_enclave_multipolygon=has_enc,
                zero_pop_or_water=is_wz,
                micro_boundary_jitter=micro_jitter,
                verdict_iou_only=v_iou,
                verdict_area_sym=v_area,
                verdict_full_policy=v_full,
                failed_checks_full=failed,
                severity=severity,
            )
        )

    return records


def save_boundary_match_cache(records: list[BoundaryMatchRecord], path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps([r.to_dict() for r in records], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return path


def load_boundary_match_cache(path: Path) -> list[dict[str, Any]]:
    return json.loads(path.read_text(encoding="utf-8"))


def render_boundary_review_html(
    items: list[dict[str, Any]],
    output_path: Path,
    *,
    title: str = "machi 境界照合 目視確認ビューア (2015 vs 2020)",
) -> Path:
    """Generate a self-contained offline HTML viewer with inline SVG overlays."""
    from html import escape

    cards: list[str] = []
    for item in items:
        b_svg = item.get("base_svg_paths", "")
        t_svg = item.get("target_svg_paths", "")
        cards.append(
            f"""
            <div class="card" data-rel="{escape(item["relation"])}">
              <div class="hdr">
                <span class="badge {escape(item["relation"])}">{escape(item["relation"])}</span>
                <strong>{escape(item["title"])}</strong>
              </div>
              <svg viewBox="0 0 240 200" width="240" height="200">
                <rect x="0" y="0" width="240" height="200" fill="#f8fafc" stroke="#e2e8f0"/>
                <g fill="rgba(59,130,246,0.18)" stroke="#2563eb" stroke-width="1.6" stroke-dasharray="4,2">{b_svg}</g>
                <g fill="rgba(239,68,68,0.15)" stroke="#dc2626" stroke-width="1.6">{t_svg}</g>
              </svg>
              <div class="meta">
                <div>IoU: <b>{escape(str(item["iou"]))}</b> | Hausdorff: <b>{escape(str(item["hausdorff_m"]))}m</b></div>
                <div>Centroid: {escape(str(item["centroid_shift_m"]))}m | Parts: {item["part_count_base"]}→{item["part_count_target"]}</div>
                <div>iou_only: {escape(item["verdict_iou_only"])} / full: <b>{escape(item["verdict_full_policy"])}</b></div>
                <div class="small">{escape(item.get("severity") or "")} {escape(item.get("failed_checks", ""))}</div>
              </div>
            </div>
            """
        )

    html = f"""<!doctype html>
<html lang="ja"><head><meta charset="utf-8"><title>{escape(title)}</title>
<style>
body {{ font-family: -apple-system, BlinkMacSystemFont, sans-serif; margin: 20px; background: #f1f5f9; color: #0f172a; }}
.legend {{ margin-bottom: 12px; font-size: 13px; }}
.filters button {{ margin: 0 6px 8px 0; padding: 6px 10px; border: 1px solid #cbd5e1; border-radius: 6px; background: #fff; cursor: pointer; }}
.filters button.active {{ background: #0f172a; color: #fff; }}
.grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(260px, 1fr)); gap: 14px; }}
.card {{ background: #fff; border: 1px solid #e2e8f0; border-radius: 10px; padding: 10px; }}
.hdr {{ font-size: 12px; margin-bottom: 6px; display: flex; gap: 6px; align-items: center; flex-wrap: wrap; }}
.badge {{ padding: 2px 6px; border-radius: 4px; font-size: 11px; color: #fff; background: #475569; }}
.badge.code_changed_same_boundary {{ background: #7c3aed; }}
.badge.split {{ background: #ea580c; }}
.badge.merge {{ background: #0284c7; }}
.badge.reorganized {{ background: #be123c; }}
.badge.same_code_boundary_changed {{ background: #d97706; }}
.meta {{ font-size: 11px; margin-top: 6px; line-height: 1.5; }}
.small {{ color: #64748b; word-break: break-word; }}
</style></head><body>
<h2>{escape(title)}</h2>
<div class="legend">青破線: 2015年境界 ／ 赤実線: 2020年境界（正解ラベルなしのため一致率は「精度」ではなく要確認候補の可視化）</div>
<div class="filters">
  <button class="active" onclick="flt('all',this)">すべて</button>
  <button onclick="flt('same_code_boundary_changed',this)">同一コード境界変更</button>
  <button onclick="flt('code_changed_same_boundary',this)">異コード同一境界</button>
  <button onclick="flt('split',this)">分割</button>
  <button onclick="flt('merge',this)">統合</button>
  <button onclick="flt('reorganized',this)">再編</button>
</div>
<div class="grid">{"".join(cards)}</div>
<script>
function flt(rel, btn){{
  document.querySelectorAll('.filters button').forEach(b=>b.classList.remove('active'));
  btn.classList.add('active');
  document.querySelectorAll('.card').forEach(c=>{{
    c.style.display = (rel==='all' || c.dataset.rel===rel) ? '' : 'none';
  }});
}}
</script></body></html>"""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(html, encoding="utf-8")
    return output_path
