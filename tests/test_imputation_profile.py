"""Tests for imputation_profile() API and manifest revision safety."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from machi import Machi
from machi.ingest.manifest import ManifestEntry, ManifestRevisionError, ensure_manifest_file


def test_imputation_profile_hirakata_and_hachioji_concentration() -> None:
    prof_path = Path("data/processed/imputation_profiles_2025.json")
    cache = Path("data/processed/phase0_2020_2025.arrow")
    if not prof_path.exists() or not cache.exists():
        pytest.skip("Phase 2.5.1 profiles not generated")

    db = Machi.load(cache)
    hp = db.imputation_profile("枚方市", threshold=0.05)
    assert hp["year"] == 2025
    assert hp["official_c09_share_city_level_pct"] == pytest.approx(1.384, abs=0.002)
    assert hp["requested_threshold_exceedance"]["count"] == 31
    assert "枚方市" in hp["context_message"]

    # Sapporo expands cleanly via RegionMaster.
    sp = db.imputation_profile("01100")
    assert sp["label"] == "札幌市"
    assert sp["official_c09_share_city_level_pct"] == pytest.approx(0.080, abs=0.002)

    # Summary includes Hachioji concentration (with/without).
    all_p = db.imputation_profile()
    conc = all_p["concentration"]
    assert conc["hachioji_share_of_tokyo_c09_pct"] > 45.0
    assert conc["tokyo_c09_rate_with_hachioji_pct"] > conc["tokyo_c09_rate_without_hachioji_pct"]


def test_manifest_revision_never_overwrites_existing_file(tmp_path: Path) -> None:
    fp = tmp_path / "verified.csv"
    fp.write_bytes(b"original_verified_content")
    wrong_sha = hashlib.sha256(b"different_content").hexdigest()
    entry = ManifestEntry(
        entry_id="test_item",
        url="https://example.com/nope.csv",
        local_path=fp,
        sha256=wrong_sha,
        size_bytes=fp.stat().st_size,
        metadata={},
    )
    with pytest.raises(ManifestRevisionError):
        ensure_manifest_file(entry, allow_download=False)
    assert fp.read_bytes() == b"original_verified_content"
