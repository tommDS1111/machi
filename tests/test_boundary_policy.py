"""Tests for multi-criteria BoundaryPolicy (proving IoU alone is NEVER sufficient)."""

from __future__ import annotations

from shapely.geometry import MultiPolygon, box

from machi.config import BoundaryPolicy
from machi.normalize.boundary import evaluate_boundary_pair


def test_identical_polygons_are_verified() -> None:
    # Metric CRS (e.g., EPSG:32653 UTM 53N) directly.
    g = box(500_000, 3_850_000, 501_000, 3_851_000)
    res = evaluate_boundary_pair(
        g, g, source_crs="EPSG:32653", name_base="テスト町一丁目", name_target="テスト町一丁目"
    )
    assert res.boundary_status == "verified"
    assert res.iou == 1.0
    assert res.hausdorff_distance_m == 0.0
    assert res.failed_checks == ()


def test_high_iou_but_hausdorff_exceeds_limit_is_needs_review() -> None:
    """CRITICAL TEST: IoU >= 0.98 MUST still fail when a thin protrusion shifts Hausdorff > 50m."""
    # Main square: 1,000m x 1,000m = 1,000,000 m^2.
    g_base = box(500_000, 3_850_000, 501_000, 3_851_000)
    # Add a thin 1m x 120m spike (area = 120 m^2 -> IoU = 0.99988!).
    spike = box(501_000, 3_850_500, 501_120, 3_850_501)
    g_target = g_base.union(spike)

    res = evaluate_boundary_pair(
        g_base,
        g_target,
        policy=BoundaryPolicy(min_iou=0.98, max_hausdorff_distance_m=50.0),
        source_crs="EPSG:32653",
        name_base="テスト町",
        name_target="テスト町",
    )
    assert res.iou is not None and res.iou >= 0.999
    assert res.hausdorff_distance_m is not None and res.hausdorff_distance_m > 100.0
    assert res.boundary_status == "needs_review"
    assert any("hausdorff_m" in f for f in res.failed_checks)


def test_high_iou_but_part_count_changed_is_needs_review() -> None:
    """CRITICAL TEST: Adding a tiny detached enclave keeps IoU >= 0.999 yet must flag review."""
    main = box(500_000, 3_850_000, 501_000, 3_851_000)
    enclave = box(501_010, 3_850_500, 501_030, 3_850_520)  # 400 m^2 -> IoU = 0.9996
    g_target = MultiPolygon([main, enclave])

    res = evaluate_boundary_pair(
        main,
        g_target,
        policy=BoundaryPolicy(
            min_iou=0.98, max_hausdorff_distance_m=100.0, require_same_part_count=True
        ),
        source_crs="EPSG:32653",
        name_base="テスト町",
        name_target="テスト町",
    )
    assert res.iou is not None and res.iou >= 0.999
    assert res.boundary_status == "needs_review"
    assert any("part_count" in f for f in res.failed_checks)


def test_policy_thresholds_are_configurable() -> None:
    g_base = box(500_000, 3_850_000, 501_000, 3_851_000)
    spike = box(501_000, 3_850_500, 501_120, 3_850_501)
    g_target = g_base.union(spike)

    relaxed = BoundaryPolicy(min_iou=0.98, max_hausdorff_distance_m=150.0)
    res = evaluate_boundary_pair(
        g_base, g_target, policy=relaxed, source_crs="EPSG:32653", name_base="A", name_target="A"
    )
    assert res.boundary_status == "verified"


def test_missing_2025_boundary_does_not_halt_and_marks_unverified() -> None:
    g_base = box(500_000, 3_850_000, 501_000, 3_851_000)
    res = evaluate_boundary_pair(g_base, None, source_crs="EPSG:32653")
    assert res.boundary_status == "unverified_missing_boundary"
    assert res.iou is None
    assert "missing_geometry" in res.failed_checks


def test_unsupported_crs_missing_names_and_zero_area():
    import pytest
    from shapely.geometry import Point

    g = box(0, 0, 10, 10)
    with pytest.raises(ValueError):
        evaluate_boundary_pair(g, g, source_crs="EPSG:2263")
    assert evaluate_boundary_pair(g, g, source_crs="EPSG:32653").boundary_status == "needs_review"
    assert evaluate_boundary_pair(g, Point(0, 0), source_crs="EPSG:32653").to_dict()[
        "failed_checks"
    ] == ["zero_area"]
    for key in [
        "max_area_ratio_diff",
        "min_iou",
        "max_symmetric_diff_ratio",
        "max_centroid_shift_m",
        "max_hausdorff_distance_m",
    ]:
        with pytest.raises(ValueError):
            BoundaryPolicy(**{key: -1})
