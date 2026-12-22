# machi

machi prepares small-area Japanese Population Census tables and shows how far 2020 and 2025 counts can be compared after accounting for suppressed cells and unknown ages. Across 6 age cohorts, you can inspect whether area-level changes increase under assumptions, remain indeterminate, decrease under assumptions, or stay flat.

> **Note** Verdicts are based on assumptions about how unknown-age counts are allocated. Official 2025 boundaries have not been verified yet, so observed changes may include effects of boundary changes.

## Overview

- **Coverage**: 82 cities (all 20 designated cities outside Tokyo’s special wards and all 62 core cities as of 2023-04-01; 44 prefectures, 220 small-area CSVs), 70,457 rows, 39 columns
- **Age cohorts (6)**: 0–9, 0–14, 15–64, 30–44, 65+ and 75+
- **Versions**: `release_version = 0.4.0`, `schema_version = 0.2.0`, `pipeline_version = 0.2.0`
- **Release vs. demo**: The release dataset covers 82 cities. The static GitHub Pages demo remains fixed to 10 designated cities at ranks 1, 3, 5, 7, 9, 12, 14, 16, 18 and 20 by unrounded 2025 unknown-age share (ties broken by city code). Neither set is a nationally representative sample.

## Try it in the browser (GitHub Pages)

Open the [GitHub Pages demo (fixed 10 cities)](https://tommDS1111.github.io/machi/demo/) directly with no installation. The demo supports switching across all 6 age cohorts while keeping existing 0–9 JSON files intact and lazy-loading the five added cohorts from `docs/demo/data/cohorts/{cohort}/`.

To run it locally over HTTP from the repository root:

```sh
python -m http.server 8000 --bind 127.0.0.1 --directory docs
```

Then open `http://localhost:8000/demo/`.

## Get the data (GitHub Releases)

Download the 82-city dataset from [GitHub Releases](https://github.com/tommDS1111/machi/releases). The description below corresponds to the 39-column `v0.4.0` format (`v0.3.0` uses the earlier 19-column, 0–9-only schema).

The `v0.4.0` release includes:

- `machi_small_area_v0.4.0.parquet` (70,457 rows, 39 columns)
- `machi_small_area_v0.4.0.csv.gz` (UTF-8)
- `SCHEMA.md` (column definitions and status codes)
- `DATA_LICENSE.md` (source table IDs, UTC retrieval dates, and ward exception notes)
- `SHA256SUMS.txt` (SHA-256 checksums)

To build `dist/release-v0.4.0/` locally from the repository after installing dependencies:

```sh
python scripts/build_release.py
```

## Minimal Python example

Read the distributed Parquet file with `polars` and restrict comparisons to rows where `status` is `standalone` or `merged`:

```python
import polars as pl

df = pl.read_parquet("machi_small_area_v0.4.0.parquet")
comparable = df.filter(pl.col("status").is_in(["standalone", "merged"]))

# Ages 0–9: top 5 areas increasing under the 5% cap (index 10 in `states`, 0-based)
child_up = (
    comparable.filter(pl.col("states").str.slice(10, 1) == "0")
    .select("city_name", "name", "pop_0_9_2020", "pop_0_9_2025", "raw_delta", "tipping_share")
    .sort("raw_delta", descending=True)
    .head(5)
)
print(child_up)

# Ages 65+: top 5 areas increasing even under the conservative 100% cap
elderly_up = (
    comparable.filter(pl.col("elderly_delta") > pl.col("pop_age_unknown_2020"))
    .select(
        "city_name",
        "name",
        "pop_65_plus_2020",
        "pop_65_plus_2025",
        "elderly_delta",
        "elderly_tipping_share",
    )
    .sort("elderly_delta", descending=True)
    .head(5)
)
print(elderly_up)
```

Excluded single-year rows are kept in the file so municipal totals add up. Always filter `status` to `standalone` or `merged` for change analysis.

## Known limits

- **Unverified 2025 boundaries**: Official 2025 boundaries have not been verified yet. Matching population totals do not establish geographic identity, and observed changes may include effects of boundary changes. The 500 m² review threshold is provisional.
- **Overlapping cohorts**: Cohorts overlap (0–9 ⊆ 0–14, 30–44 ⊆ 15–64, 75+ ⊆ 65+) and cannot be summed directly. The exclusive partition satisfies `pop_0_14 + pop_15_64 + pop_65_plus == pop_total - pop_age_unknown`.
- **Independent deterministic assumptions**: Sensitivity outputs apply independent deterministic assumptions to each cohort. They are not probabilistic confidence levels or jointly consistent age distributions.
- **Default share caps and 5% exceedance rate**: In `sensitivity()`, the default cap is 5% for ages 0–9 and 100% for the other five cohorts. In `sensitivity_curve()`, defaults focus on 0–20% plus 100% for 0–9, and 0/10/25/50/75/100% for the other five cohorts. The demo uses 0–20% (0.5 pt steps, default 5%) for 0–9 and 0–100% (1 pt steps, default 100%) for the other five cohorts. The 2025 official CANCEIS 5% exceedance rate applies only to ages 0–9.
- **Excluded wards (3 cities)**: Hamamatsu compares citywide totals only because of its 2024 ward reorganization (7 wards to 3). Sagamihara excludes Chuo Ward (4-person 2020 adjusted-population difference). Kyoto excludes Minami (+7) and Fushimi (-7) wards (zero net difference, citywide 2020 total matches at 1,463,723). None of the 62 core cities have excluded areas or 2020 adjusted-population mismatches.
- **Residual unknowns and granularity differences**: Official 2025 CANCEIS imputed tables retain residual unknown-age counts in 10 cities (579 people across 71 areas) and show suppression-granularity differences in 6 cities (8 cases) where all-row key sets and population totals match. Comparison with imputed tables does not guarantee true age distributions or causality.
- **Scope and tests**: Support for other general municipalities is not yet implemented. Passing software tests does not establish statistical validity.

## Specification, reproduction and primary sources

[GitHub repository](https://github.com/tommDS1111/machi) · [Japanese guide](../../README.md) · [Release notes (v0.4.0)](../releases/v0.4.0.md) · [Independent audit](../release_audit_v0_4.md) · [Selection manifest](../demo/data/selection_manifest.json) · [Changelog](../../CHANGELOG.md)

### Schema (39 columns)

The original 19 columns keep the same names, types and order (only the `schema_version` value changed from `0.1.0` to `0.2.0`, with zero mismatches in existing 0–9 counts or verdicts vs. `v0.3.0`). Five added cohorts contribute 20 columns (`pop_*_2020`, `pop_*_2025`, `*_delta`, `*_tipping_share`). The 41-character `states` column remains specific to ages 0–9.

### Repository library API example (development)

No PyPI package is published yet. Clone the repository and run `python -m pip install -e '.[all]'` to use the Python API:

```python
from machi import Machi

db = Machi.load("data/processed/phase0_2020_2025.arrow")
res = db.compare(2020, 2025)

# Metrics: child_delta / child014_delta / working_delta / adult_delta / elderly_delta / elderly75_delta
# Aliases such as "0-9", "0-14", "15-64", "30-44", "65+", "75+" are also accepted.
res.robustness(metric="elderly_delta")
res.sensitivity(metric="child_delta")  # default unknown_share_max=0.05 (5%)
res.sensitivity(metric="working_delta")  # default unknown_share_max=1.00 (100%)
res.sensitivity(metric="working_delta", unknown_share_max=0.25)
res.sensitivity_curve(metric="65+")  # default shares: 0, 10, 25, 50, 75, 100%
```

### Primary sources and verification

Each ID opens the original e-Stat file. Dates are in UTC.

|Scope|Table or record|Source|Retrieved|
|---|---|---|---|
|2025 National|第2-3表 男女、年齢（5歳階級及び3区分）、国籍総数か日本人別人口、平均年齢、年齢中位数及び人口構成比［年齢別］－全国、都道府県、21大都市、特別区、人口50万以上の市|[000040506427](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040506427&fileKind=0) (Excel)|2026-12-19|
|2025 National|第1-1表 男女別人口、世帯の種類別世帯数及び世帯人員並びに2020年（令和2年）の人口（組替）、2020年（令和2年）の世帯数（組替）、5年間の人口増減数、5年間の人口増減率、5年間の世帯増減数、5年間の世帯増減率、人口性比、面積（参考）及び人口密度－全国、都道府県、市区町村（2000年（平成12年）市区町村含む）|[000040506423](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040506423&fileKind=0) (Excel)|2026-12-19|
|machi|City selection|[docs/demo/data/selection_manifest.json](../../docs/demo/data/selection_manifest.json)|—|
|machi|Coverage and exclusions|[manifests/coverage.json](../../manifests/coverage.json)|—|
|MIC (Japan)|Core Cities list (62 cities, as of 2023-04-01)|[000885088.pdf](https://www.soumu.go.jp/main_content/000885088.pdf)|2026-12-21|
|machi|Release tests|[tests/test_release_gate.py](../../tests/test_release_gate.py)|—|
|machi|Independent audit|[scripts/audit_release.py](../../scripts/audit_release.py)|—|

<details>
<summary>Primary sources for small-area tables (CSV, 20 designated cities; see manifests/demo_sources.json and DATA_LICENSE.md for all 82 cities / 220 files)</summary>

|City|2020 Age 3|2020 Housing 8-1|2025 Age 3|2025 Housing 8-1|2025 Imputed 3|Retrieved|
|---|---|---|---|---|---|---|
|静岡市|[000032163410](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000032163410&fileKind=1)|[000032163420](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000032163420&fileKind=1)|[000040527914](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040527914&fileKind=1)|[000040527924](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040527924&fileKind=1)|[000040528666](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040528666&fileKind=1)|2026-12-19|
|新潟市|[000032163305](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000032163305&fileKind=1)|[000032163315](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000032163315&fileKind=1)|[000040527802](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040527802&fileKind=1)|[000040527812](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040527812&fileKind=1)|[000040528554](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040528554&fileKind=1)|2026-12-20|
|札幌市|[000032163095](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000032163095&fileKind=1)|[000032163105](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000032163105&fileKind=1)|[000040527578](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040527578&fileKind=1)|[000040527588](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040527588&fileKind=1)|[000040528330](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040528330&fileKind=1)|2026-12-19|
|川崎市|[000032163290](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000032163290&fileKind=1)|[000032163300](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000032163300&fileKind=1)|[000040527786](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040527786&fileKind=1)|[000040527796](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040527796&fileKind=1)|[000040528538](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040528538&fileKind=1)|2026-12-19|
|浜松市|[000032163410](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000032163410&fileKind=1)|[000032163420](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000032163420&fileKind=1)|[000040527914](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040527914&fileKind=1)|[000040527924](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040527924&fileKind=1)|[000040528666](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040528666&fileKind=1)|2026-12-19|
|横浜市|[000032163290](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000032163290&fileKind=1)|[000032163300](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000032163300&fileKind=1)|[000040527786](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040527786&fileKind=1)|[000040527796](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040527796&fileKind=1)|[000040528538](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040528538&fileKind=1)|2026-12-19|
|熊本市|[000032163725](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000032163725&fileKind=1)|[000032163735](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000032163735&fileKind=1)|[000040528250](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040528250&fileKind=1)|[000040528260](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040528260&fileKind=1)|[000040529002](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040529002&fileKind=1)|2026-12-19|
|広島市|[000032163590](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000032163590&fileKind=1)|[000032163600](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000032163600&fileKind=1)|[000040528106](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040528106&fileKind=1)|[000040528116](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040528116&fileKind=1)|[000040528858](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040528858&fileKind=1)|2026-12-21|
|千葉市|[000032163260](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000032163260&fileKind=1)|[000032163270](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000032163270&fileKind=1)|[000040527754](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040527754&fileKind=1)|[000040527764](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040527764&fileKind=1)|[000040528506](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040528506&fileKind=1)|2026-12-19|
|堺市|[000032163485](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000032163485&fileKind=1)|[000032163495](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000032163495&fileKind=1)|[000040527994](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040527994&fileKind=1)|[000040528004](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040528004&fileKind=1)|[000040528746](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040528746&fileKind=1)|2026-12-19|
|北九州市|[000032163680](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000032163680&fileKind=1)|[000032163690](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000032163690&fileKind=1)|[000040528202](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040528202&fileKind=1)|[000040528212](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040528212&fileKind=1)|[000040528954](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040528954&fileKind=1)|2026-12-19|
|相模原市|[000032163290](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000032163290&fileKind=1)|[000032163300](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000032163300&fileKind=1)|[000040527786](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040527786&fileKind=1)|[000040527796](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040527796&fileKind=1)|[000040528538](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040528538&fileKind=1)|2026-12-19|
|仙台市|[000032163140](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000032163140&fileKind=1)|[000032163150](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000032163150&fileKind=1)|[000040527626](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040527626&fileKind=1)|[000040527636](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040527636&fileKind=1)|[000040528378](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040528378&fileKind=1)|2026-12-21|
|岡山市|[000032163575](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000032163575&fileKind=1)|[000032163585](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000032163585&fileKind=1)|[000040528090](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040528090&fileKind=1)|[000040528100](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040528100&fileKind=1)|[000040528842](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040528842&fileKind=1)|2026-12-19|
|さいたま市|[000032163245](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000032163245&fileKind=1)|[000032163255](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000032163255&fileKind=1)|[000040527738](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040527738&fileKind=1)|[000040527748](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040527748&fileKind=1)|[000040528490](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040528490&fileKind=1)|2026-12-21|
|福岡市|[000032163680](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000032163680&fileKind=1)|[000032163690](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000032163690&fileKind=1)|[000040528202](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040528202&fileKind=1)|[000040528212](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040528212&fileKind=1)|[000040528954](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040528954&fileKind=1)|2026-12-19|
|京都市|[000032163470](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000032163470&fileKind=1)|[000032163480](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000032163480&fileKind=1)|[000040527978](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040527978&fileKind=1)|[000040527988](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040527988&fileKind=1)|[000040528730](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040528730&fileKind=1)|2026-12-21|
|大阪市|[000032163485](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000032163485&fileKind=1)|[000032163495](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000032163495&fileKind=1)|[000040527994](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040527994&fileKind=1)|[000040528004](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040528004&fileKind=1)|[000040528746](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040528746&fileKind=1)|2026-12-19|
|神戸市|[000032163500](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000032163500&fileKind=1)|[000032163510](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000032163510&fileKind=1)|[000040528010](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040528010&fileKind=1)|[000040528020](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040528020&fileKind=1)|[000040528762](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040528762&fileKind=1)|2026-12-21|
|名古屋市|[000032163425](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000032163425&fileKind=1)|[000032163435](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000032163435&fileKind=1)|[000040527930](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040527930&fileKind=1)|[000040527940](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040527940&fileKind=1)|[000040528682](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040528682&fileKind=1)|2026-12-19|

</details>

[Hamamatsu ward changes](https://www.city.hamamatsu.shizuoka.jp/kikaku/kuseido/) · [Audit report](../release_audit_v0_4.md) · [e-Stat](https://www.e-stat.go.jp/terms-of-use) · [公共データ利用規約](https://www.digital.go.jp/resources/open_data/public_data_license_v1.0)

### License and data terms

The source code is licensed under the MIT License ([LICENSE](../../LICENSE)). The dataset is processed from the Statistics Bureau of Japan Population Census on [e-Stat](https://www.e-stat.go.jp/). Reuse of the data is subject to the [e-Stat terms of use](https://www.e-stat.go.jp/terms-of-use), the [Public Data License (Version 1.0)](https://www.digital.go.jp/resources/open_data/public_data_license_v1.0), and `DATA_LICENSE.md` in the release archive. The MIT License for the code does not alter the terms governing the source statistics.
