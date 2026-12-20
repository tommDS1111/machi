"""Tests for lazy-loaded GIS boundary matcher and normal-search import isolation."""

from __future__ import annotations

import subprocess
import sys

from shapely.affinity import translate
from shapely.geometry import MultiPolygon, box

from machi.config import BoundaryPolicy
from machi.normalize.boundary_matcher import (
    BoundaryLayer,
    _normalize_name,
    match_boundary_layers,
)


def _layer(yr: int, geoms: dict, names: dict, dup: tuple[str, ...] = ()) -> BoundaryLayer:
    return BoundaryLayer(
        year=yr,
        city_code="27210",
        source_crs="EPSG:32653",
        projected_crs="EPSG:32653",
        raw_feature_count=len(geoms),
        unique_key_count=len(geoms),
        duplicate_key_codes=dup,
        water_or_zero_pop_keys=(),
        enclave_multipolygon_keys=tuple(
            k for k, g in geoms.items() if g.geom_type == "MultiPolygon"
        ),
        invalid_repaired_count=0,
        geoms=geoms,
        names=names,
        pops={},
    )


def test_kanji_arabic_chome_normalization() -> None:
    assert _normalize_name("新町１丁目") == _normalize_name("新町一丁目")
    assert _normalize_name("香里ケ丘１０丁目") == _normalize_name("香里ケ丘十丁目")
    assert _normalize_name("東香里　２丁目") == _normalize_name("東香里二丁目")


def test_boundary_matcher_relations_and_ablation() -> None:
    sq = box(0, 0, 1000, 1000)
    b_geoms = {
        "SAME": sq,
        "CHGB": translate(sq, xoff=5000),
        "SPLT": translate(sq, xoff=10000),
        "MRG1": translate(box(0, 0, 500, 1000), xoff=15000),
        "MRG2": translate(box(500, 0, 1000, 1000), xoff=15000),
        "SLVR": translate(sq, xoff=20000),
        "ENCL": translate(sq, xoff=25000),
    }
    t_geoms = {
        "SAME": sq,
        "CHGT": translate(sq, xoff=5000),
        "SPL1": translate(box(0, 0, 500, 1000), xoff=10000),
        "SPL2": translate(box(500, 0, 1000, 1000), xoff=10000),
        "MRGT": translate(sq, xoff=15000),
        "SLVR": translate(sq.union(box(1000, 500, 1120, 501)), xoff=20000),
        "ENCL": MultiPolygon(
            [translate(sq, xoff=25000), translate(box(1010, 500, 1030, 520), xoff=25000)]
        ),
    }
    b_names = {k: "新町１丁目" for k in b_geoms}
    t_names = {k: "新町一丁目" for k in t_geoms}

    recs = match_boundary_layers(
        _layer(2015, b_geoms, b_names),
        _layer(2020, t_geoms, t_names),
        policy=BoundaryPolicy(),
    )
    by_rel = {r.relation: r for r in recs}
    assert "same_code_same_boundary" in by_rel
    assert "code_changed_same_boundary" in by_rel
    assert "split" in by_rel
    assert "merge" in by_rel

    # Sliver spike and detached enclave: iou_only says verified, full_policy flags needs_review!
    slvr = next(r for r in recs if r.base_keys == ("SLVR",))
    assert slvr.verdict_iou_only == "verified"
    assert slvr.verdict_full_policy == "needs_review"
    encl = next(r for r in recs if r.base_keys == ("ENCL",))
    assert encl.verdict_iou_only == "verified"
    assert encl.verdict_full_policy == "needs_review"


def test_normal_machi_search_does_not_import_gis_libs() -> None:
    """Ensure core import + search + robustness NEVER loads shapely/geopandas/pyproj."""
    code = """
import sys
from machi import Machi
import polars as pl
df = pl.DataFrame({"unit_id": ["A"], "city_code": ["27210"], "child_delta": [10], "pop_age_unknown_2020": [5], "pop_age_unknown_2025": [2]})
db = Machi.from_dataframe(df)
_ = db.compare(2020, 2025).sensitivity(unknown_share_max=0.05).summary()
loaded = [m for m in ("shapely", "geopandas", "pyproj", "pyogrio") if m in sys.modules]
assert not loaded, f"GIS libs unexpectedly loaded: {loaded}"
print("OK")
"""
    out = subprocess.check_output([sys.executable, "-c", code], text=True)
    assert out.strip().endswith("OK")


def test_real_hirakata_backtest(tmp_path):
    from pathlib import Path

    import pytest

    from machi.ingest.manifest import ensure_manifest_file, load_manifest
    from machi.normalize.boundary_matcher import (
        load_boundary_layer,
        load_boundary_match_cache,
        match_boundary_layers,
        save_boundary_match_cache,
    )

    files = load_manifest(Path("manifests/boundaries_2015_2020.json"))
    layers = []
    for year in [2015, 2020]:
        entry = files[f"bnd_{year}_27210"]
        if not entry.local_path.exists():
            pytest.skip("GIS cache missing")
        layers.append(
            load_boundary_layer(ensure_manifest_file(entry, allow_download=False), year, "27210")
        )
    matches = match_boundary_layers(*layers)
    assert any(m.relation == "split" for m in matches)
    assert (
        len(load_boundary_match_cache(save_boundary_match_cache(matches, tmp_path / "cache.json")))
        == len(matches)
        > 300
    )


def test_sapporo_jo_not_a_name_change():
    for key, old, new, shift in [
        ("01101691001", "南10条西1丁目", "南十条西1丁目", 0.005),
        ("01108500102", "厚別東1条2丁目", "厚別東一条2丁目", 0.251),
        ("01108510305", "厚別北3条5丁目", "厚別北三条5丁目", 0.005),
    ]:
        g = box(0, 0, 500, 100)
        (record,) = match_boundary_layers(
            _layer(2015, {key: g}, {key: old}),
            _layer(2020, {key: translate(g, xoff=shift)}, {key: new}),
        )
        assert record.verdict_full_policy == "verified"
        assert record.failed_checks_full == ()
        assert record.severity is None
    assert _normalize_name("南十条西1丁目") != _normalize_name("南十一条西1丁目")


def test_minor_diff_severity_threshold():
    for area, expected in [(499.9, "INFO"), (500.0, "WARNING")]:
        base = _layer(2015, {"a": box(0, 0, 1000, 100)}, {"a": "町"})
        target = _layer(
            2020, {"a": MultiPolygon([box(0, 0, 1000, 100), box(1100, 0, 1101, area)])}, {"a": "町"}
        )
        (record,) = match_boundary_layers(base, target)
        assert record.verdict_iou_only == "verified"
        assert record.verdict_full_policy == "needs_review"
        assert record.to_dict()["severity"] == expected
