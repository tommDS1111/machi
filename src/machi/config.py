"""Core configuration and policy definitions for machi."""

from __future__ import annotations

from dataclasses import dataclass, field
from math import isfinite
from pathlib import Path


@dataclass(frozen=True)
class TargetMunicipality:
    """Target municipality definition (city-level or ward-level for designated cities)."""

    label: str
    pref_code: str
    pref_name: str
    city_codes: tuple[str, ...]


# Standard Phase 0 validation targets: Hirakata, Tama, and Sapporo (all 10 wards).
PHASE0_MUNICIPALITIES: dict[str, TargetMunicipality] = {
    "hirakata": TargetMunicipality(
        label="枚方市",
        pref_code="27",
        pref_name="大阪府",
        city_codes=("27210",),
    ),
    "tama": TargetMunicipality(
        label="多摩市",
        pref_code="13",
        pref_name="東京都",
        city_codes=("13224",),
    ),
    "sapporo": TargetMunicipality(
        label="札幌市",
        pref_code="01",
        pref_name="北海道",
        city_codes=(
            "01101",
            "01102",
            "01103",
            "01104",
            "01105",
            "01106",
            "01107",
            "01108",
            "01109",
            "01110",
        ),
    ),
}

PREF_CODE_TO_NAME: dict[str, str] = {
    "01": "北海道",
    "02": "青森県",
    "03": "岩手県",
    "04": "宮城県",
    "05": "秋田県",
    "06": "山形県",
    "07": "福島県",
    "08": "茨城県",
    "09": "栃木県",
    "10": "群馬県",
    "11": "埼玉県",
    "12": "千葉県",
    "13": "東京都",
    "14": "神奈川県",
    "15": "新潟県",
    "16": "富山県",
    "17": "石川県",
    "18": "福井県",
    "19": "山梨県",
    "20": "長野県",
    "21": "岐阜県",
    "22": "静岡県",
    "23": "愛知県",
    "24": "三重県",
    "25": "滋賀県",
    "26": "京都府",
    "27": "大阪府",
    "28": "兵庫県",
    "29": "奈良県",
    "30": "和歌山県",
    "31": "鳥取県",
    "32": "島根県",
    "33": "岡山県",
    "34": "広島県",
    "35": "山口県",
    "36": "徳島県",
    "37": "香川県",
    "38": "愛媛県",
    "39": "高知県",
    "40": "福岡県",
    "41": "佐賀県",
    "42": "長崎県",
    "43": "熊本県",
    "44": "大分県",
    "45": "宮崎県",
    "46": "鹿児島県",
    "47": "沖縄県",
}


@dataclass(frozen=True)
class BoundaryPolicy:
    """Multi-criteria boundary comparability policy.

    IoU alone NEVER guarantees geographic identity (e.g., narrow enclaves, splits,
    slivers, or boundary shifts can preserve high IoU while changing the actual area).
    All thresholds are configurable so analysts can tune strictness transparently.
    """

    min_iou: float = 0.98
    max_area_ratio_diff: float = 0.02
    max_symmetric_diff_ratio: float = 0.03
    max_centroid_shift_m: float = 25.0
    max_hausdorff_distance_m: float = 50.0
    require_same_part_count: bool = True
    require_name_consistency: bool = True
    require_both_years_geometry: bool = True

    def __post_init__(self) -> None:
        if not all(
            map(
                isfinite,
                (
                    self.max_area_ratio_diff,
                    self.max_symmetric_diff_ratio,
                    self.max_centroid_shift_m,
                    self.max_hausdorff_distance_m,
                ),
            )
        ):
            raise ValueError("境界の閾値は有限値にしてください")
        if not (0.0 <= self.min_iou <= 1.0):
            raise ValueError(f"min_iou must be in [0, 1], got {self.min_iou}")
        if self.max_area_ratio_diff < 0.0:
            raise ValueError("max_area_ratio_diff must be >= 0")
        if self.max_symmetric_diff_ratio < 0.0:
            raise ValueError("max_symmetric_diff_ratio must be >= 0")
        if self.max_centroid_shift_m < 0.0:
            raise ValueError("max_centroid_shift_m must be >= 0")
        if self.max_hausdorff_distance_m < 0.0:
            raise ValueError("max_hausdorff_distance_m must be >= 0")


@dataclass(frozen=True)
class SensitivityPolicy:
    """Conservative interval sensitivity policy for age-unknown population."""

    enabled: bool = True
    strict_positive_threshold: float = 0.0
    strict_negative_threshold: float = 0.0

    def __post_init__(self):
        if not all(
            isfinite(x) and x >= 0
            for x in (self.strict_positive_threshold, self.strict_negative_threshold)
        ):
            raise ValueError("増減閾値は0以上の有限値にしてください")


@dataclass(frozen=True)
class MachiConfig:
    """Top-level configuration for cache and data directories."""

    data_dir: Path = field(default_factory=lambda: Path("data"))
    boundary_policy: BoundaryPolicy = field(default_factory=BoundaryPolicy)
    sensitivity_policy: SensitivityPolicy = field(default_factory=SensitivityPolicy)
    request_timeout_s: float = 30.0
    user_agent: str = "machi-stats-client/0.1 (+local-research)"

    @property
    def raw_dir(self) -> Path:
        return self.data_dir / "raw"

    @property
    def processed_dir(self) -> Path:
        return self.data_dir / "processed"

    @property
    def cache_dir(self) -> Path:
        return self.data_dir / "cache"
