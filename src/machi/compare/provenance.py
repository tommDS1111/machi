"""Provenance metadata for statistical comparability and auditability."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class SourceTableRef:
    """Reference to an official source table used in a calculation."""

    year: int
    table_key: str
    table_number: str
    title: str
    stat_inf_id: str
    survey_date: str
    published_date: str
    source_page_url: str
    download_url: str
    is_raw: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ProvenanceBundle:
    """Dataset-level provenance and methodology definitions."""

    dataset_name: str
    base_year: int
    target_year: int
    value_type: str = "原数値（不詳補完値なし）"
    source_tables: tuple[SourceTableRef, ...] = ()
    boundary_sources: dict[str, Any] = field(default_factory=dict)
    formulas: dict[str, str] = field(
        default_factory=lambda: {
            "pop_delta": "2025年総人口 − 2020年総人口（年齢不詳を含む）",
            "adult_delta": "30〜44歳の原数値差（人）",
            "elderly_rate_pt": "（2025年高齢化率 − 2020年高齢化率）×100",
            "child_delta_min": "出力は0〜9歳の可能増減下限。検索引数としては原数値差の下限指定",
            "analysis_direction": "raw と estimated は各差の符号。conservative は区間全体で判定",
            "pop_0_9": "pop_0_4 + pop_5_9",
            "pop_0_14": "pop_0_4 + pop_5_9 + pop_10_14",
            "pop_30_44": "pop_30_34 + pop_35_39 + pop_40_44",
            "pop_65_plus": "pop_65_69 + ... + pop_100_plus（原表65歳以上再掲が一致する場合は照合）",
            "elderly_rate": "pop_65_plus / pop_known_age（年齢判明人口ベース）",
            "estimated_delta": "各年の年齢判明者中の対象比率 × 総人口の差（独自推定、判明者0の有人地域は欠測）",
            "child_delta": "pop_0_9_target - pop_0_9_base",
            "child_growth_rate": "(pop_0_9_target - pop_0_9_base) / pop_0_9_base",
            "delta_min": "P_target - (P_base + U_base)  [年齢不詳すべてを2020年のみ加算した保守的下限]",
            "delta_max": "(P_target + U_target) - P_base  [年齢不詳すべてを2025年のみ加算した保守的上限]",
            "detached_house_ratio": "households_detached / households_main（主世帯ベース）",
            "apartment_delta": "households_apartment_target - households_apartment_base",
        }
    )
    notes: tuple[str, ...] = (
        "年齢不詳の感度区間（delta_min / delta_max）は、同じ地域範囲・人口母集団で確認でき、"
        "年齢不詳のみが未配分の場合の決定論的感度分析であり、統計的信頼区間ではありません。",
        "共同住宅の世帯数が増えていなくても、住宅の建て替えや新規マンション建設がなかったとは断定できません。",
        "世代交代に関する指標は『世代交代の兆候が見られる地域』を抽出するものであり、因果関係を示すものではありません。",
        "IoUが0.98以上であっても地理的に同一とは限らないため、BoundaryPolicyの複数基準で検証します。",
    )

    def to_dict(self) -> dict[str, Any]:
        return {
            "dataset_name": self.dataset_name,
            "base_year": self.base_year,
            "target_year": self.target_year,
            "value_type": self.value_type,
            "source_tables": [t.to_dict() for t in self.source_tables],
            "boundary_sources": self.boundary_sources,
            "formulas": self.formulas,
            "notes": list(self.notes),
        }
