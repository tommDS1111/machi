"""Centralized age-cohort definitions shared across parsing, comparison, and analysis."""

from __future__ import annotations

from dataclasses import dataclass

CHILD_DEFAULT_SHARES: tuple[float, ...] = (0.0, 0.01, 0.03, 0.05, 0.10, 0.20, 1.00)
GENERAL_DEFAULT_SHARES: tuple[float, ...] = (0.0, 0.10, 0.25, 0.50, 0.75, 1.00)


@dataclass(frozen=True)
class AgeCohortSpec:
    """Canonical specification of an age cohort derived from 5-year census bands."""

    pop_col: str
    prefix: str
    label_ja: str
    bands: tuple[str, ...]
    reported_col: str | None = None
    reported_jp: str | None = None
    aliases: tuple[str, ...] = ()
    default_sensitivity_share_max: float | None = None
    default_curve_shares: tuple[float, ...] = GENERAL_DEFAULT_SHARES

    @property
    def delta_col(self) -> str:
        return f"{self.prefix}_delta"

    @property
    def estimated_col(self) -> str:
        return f"{self.prefix}_estimated_delta"

    @property
    def delta_min_col(self) -> str:
        return f"{self.prefix}_delta_min"

    @property
    def delta_max_col(self) -> str:
        return f"{self.prefix}_delta_max"

    @property
    def verdict_col(self) -> str:
        return f"{self.prefix}_verdict"

    @property
    def growth_rate_col(self) -> str:
        return f"{self.prefix}_growth_rate"


AGE_COHORTS: tuple[AgeCohortSpec, ...] = (
    AgeCohortSpec(
        pop_col="pop_0_9",
        prefix="child",
        label_ja="0〜9歳",
        bands=("pop_0_4", "pop_5_9"),
        aliases=("child", "0_9", "0-9", "pop_0_9"),
        default_sensitivity_share_max=0.05,
        default_curve_shares=CHILD_DEFAULT_SHARES,
    ),
    AgeCohortSpec(
        pop_col="pop_0_14",
        prefix="child014",
        label_ja="0〜14歳",
        bands=("pop_0_4", "pop_5_9", "pop_10_14"),
        reported_col="pop_0_14_reported",
        reported_jp="（再掲）15歳未満",
        aliases=("child014", "0_14", "0-14", "pop_0_14"),
    ),
    AgeCohortSpec(
        pop_col="pop_15_64",
        prefix="working",
        label_ja="15〜64歳",
        bands=(
            "pop_15_19",
            "pop_20_24",
            "pop_25_29",
            "pop_30_34",
            "pop_35_39",
            "pop_40_44",
            "pop_45_49",
            "pop_50_54",
            "pop_55_59",
            "pop_60_64",
        ),
        reported_col="pop_15_64_reported",
        reported_jp="（再掲）15～64歳",
        aliases=("working", "15_64", "15-64", "pop_15_64"),
    ),
    AgeCohortSpec(
        pop_col="pop_65_plus",
        prefix="elderly",
        label_ja="65歳以上",
        bands=(
            "pop_65_69",
            "pop_70_74",
            "pop_75_79",
            "pop_80_84",
            "pop_85_89",
            "pop_90_94",
            "pop_95_99",
            "pop_100_plus",
        ),
        reported_col="pop_65_plus_reported",
        reported_jp="（再掲）65歳以上",
        aliases=("elderly", "65_plus", "65+", "pop_65_plus"),
    ),
    AgeCohortSpec(
        pop_col="pop_75_plus",
        prefix="elderly75",
        label_ja="75歳以上",
        bands=(
            "pop_75_79",
            "pop_80_84",
            "pop_85_89",
            "pop_90_94",
            "pop_95_99",
            "pop_100_plus",
        ),
        reported_col="pop_75_plus_reported",
        reported_jp="（再掲）75歳以上",
        aliases=("elderly75", "75_plus", "75+", "pop_75_plus"),
    ),
    AgeCohortSpec(
        pop_col="pop_30_44",
        prefix="adult",
        label_ja="30〜44歳",
        bands=("pop_30_34", "pop_35_39", "pop_40_44"),
        aliases=("adult", "30_44", "30-44", "pop_30_44"),
    ),
)

COHORT_BY_DELTA: dict[str, AgeCohortSpec] = {c.delta_col: c for c in AGE_COHORTS}
COHORT_BY_POP: dict[str, AgeCohortSpec] = {c.pop_col: c for c in AGE_COHORTS}
COHORT_ALIASES: dict[str, str] = {}
for _cohort in AGE_COHORTS:
    COHORT_ALIASES[_cohort.delta_col] = _cohort.delta_col
    for _alias in _cohort.aliases:
        COHORT_ALIASES[_alias] = _cohort.delta_col
