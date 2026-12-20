"""Offline regression against the optional local Phase 0 cache."""

from pathlib import Path

import polars as pl
import pytest

from machi import Machi
from machi.ingest.boundary_fetcher import BoundaryFetchResult
from machi.normalize.boundary import load_boundary_geometries
from machi.phase0 import run_phase0_audit


@pytest.mark.skipif(
    len(list(Path("data/raw/estat").glob("*/*/*.csv"))) < 12
    or len(list(Path("data/raw/boundaries/2020").glob("*.zip"))) < 12,
    reason="Run scripts/run_phase0.py first",
)
def test_cached_pipeline(tmp_path, monkeypatch):
    import machi.api as api
    import machi.phase0.audit as audit

    real = api.fetch_boundary_zip

    def cached(year, cc, path, **kwargs):
        if year == 2025:
            return BoundaryFetchResult(year, cc, False, None, "offline", 404)
        return real(year, cc, path, **kwargs)

    monkeypatch.setattr(api, "fetch_boundary_zip", cached)
    monkeypatch.setattr(audit, "fetch_boundary_zip", cached)

    def offline(*a, **kw):
        pytest.fail("unexpected network call")

    monkeypatch.setattr("urllib.request.urlopen", offline)
    path = tmp_path / "phase0.arrow"
    report = run_phase0_audit(save_dataset_path=path, save_report_json=tmp_path / "audit.json")
    assert report["reconciliation"]["failed_checks"] == 0
    assert report["reconciliation"]["total_checks"] == 48
    assert report["overall"]["merge_scope_changed_units"] == 70
    assert report["boundary_audit"]["2020_total_features"] == 6289
    geoms, crs = load_boundary_geometries(next(Path("data/raw/boundaries/2020").glob("*.zip")))
    assert geoms and crs
    db = Machi.load(path)
    assert db.compare(include_unverified_boundary=False).count() == 0
    assert db.compare().summary()["stat_status_counts"] == {"standalone": 5948, "merged": 138}
    assert db.compare().summary()["child_verdict_counts"] == dict(
        increase=996, decrease=2383, indeterminate=2260, unchanged=447
    )
    frame = db.compare().to_polars()
    assert frame["pop_total_2020"].sum() == 2516658
    assert frame["pop_total_2025"].sum() == 2491376
    assert frame["child_estimated_delta"].null_count() == 7
    assert not frame.filter(
        (pl.col("child_estimated_delta") < pl.col("child_delta_min"))
        | (pl.col("child_estimated_delta") > pl.col("child_delta_max"))
    ).height
    assert db.similar("枚方市", n=10)["city"].to_list() == ["多摩市", "札幌市"]
    with pytest.raises(ValueError, match="候補"):
        db.similar("和田")
    db2 = Machi.build_municipalities(save_path=tmp_path / "other.arrow")
    assert db2.compare().to_polars().equals(frame)
