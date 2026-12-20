"""Tests for hierarchical JIS region master and disambiguation."""

from __future__ import annotations

import pytest

from machi.regions import (
    DEFAULT_REGION_MASTER,
    AmbiguousRegionError,
    normalize_area_code,
)


def test_designated_cities_and_special_wards() -> None:
    # Sapporo whole city (10 wards) vs single ward.
    assert len(DEFAULT_REGION_MASTER.expand_city_codes("札幌市")) == 10
    assert len(DEFAULT_REGION_MASTER.expand_city_codes("01100")) == 10
    assert DEFAULT_REGION_MASTER.expand_city_codes("札幌市中央区") == ("01101",)
    assert DEFAULT_REGION_MASTER.expand_city_codes("01101") == ("01101",)

    # Osaka whole city (24 wards) and Tokyo 23 special wards.
    assert len(DEFAULT_REGION_MASTER.expand_city_codes("大阪市")) == 24
    assert len(DEFAULT_REGION_MASTER.expand_city_codes("27100")) == 24
    assert len(DEFAULT_REGION_MASTER.expand_city_codes("東京23区")) == 23
    assert len(DEFAULT_REGION_MASTER.expand_city_codes("13100")) == 23


def test_ambiguous_names_and_homonymous_municipalities() -> None:
    # Homonymous Fuchu-shi: Tokyo (13206) vs Hiroshima (34208).
    with pytest.raises(AmbiguousRegionError):
        DEFAULT_REGION_MASTER.expand_city_codes("府中市")
    assert DEFAULT_REGION_MASTER.expand_city_codes("東京都府中市") == ("13206",)
    assert DEFAULT_REGION_MASTER.expand_city_codes("府中市", prefecture="広島県") == ("34208",)

    # Ambiguous ward names across multiple cities.
    with pytest.raises(AmbiguousRegionError):
        DEFAULT_REGION_MASTER.expand_city_codes("中央区")
    with pytest.raises(AmbiguousRegionError):
        DEFAULT_REGION_MASTER.expand_city_codes("北区")


def test_6digit_jis_check_digit_and_unknown() -> None:
    # Sapporo-shi 01100 + check digit 2 = 011002
    assert normalize_area_code("011002") == "01100"
    assert normalize_area_code("27210") == "27210"
    with pytest.raises(ValueError):
        normalize_area_code("011009")  # invalid check digit
    assert DEFAULT_REGION_MASTER.expand_city_codes("未知の自治体名") == ()
    assert DEFAULT_REGION_MASTER.expand_city_codes("") == ()
