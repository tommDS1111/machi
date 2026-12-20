# machi

machi is an open-source Python prototype for preparing and comparing small-area census data in Japan using reproducible checks for unknown ages, ward reorganizations and boundary changes. For ten designated cities, version 0.1.0 uses housing tables to verify reporting units and tests whether different assumptions about missing ages change the conclusion about growth or decline in the population aged 0–9.

> [GitHub repository](REPOSITORY_URL) ·
> [GitHub Pages demo](PAGES_DEMO_URL)

[Japanese guide](../../README.md) · [Selection manifest](../demo/data/selection_manifest.json)

## Primary sources and verification

Each ID opens the original e-Stat file. Dates are in UTC.

|Scope|Table or record|Source|Retrieved|
|---|---|---|---|
|2025 National|第2-3表 男女、年齢（5歳階級及び3区分）、国籍総数か日本人別人口、平均年齢、年齢中位数及び人口構成比［年齢別］－全国、都道府県、21大都市、特別区、人口50万以上の市|[000040506427](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040506427&fileKind=0) (Excel)|2026-12-19|
|2025 National|第1-1表 男女別人口、世帯の種類別世帯数及び世帯人員並びに2020年（令和2年）の人口（組替）、2020年（令和2年）の世帯数（組替）、5年間の人口増減数、5年間の人口増減率、5年間の世帯増減数、5年間の世帯増減率、人口性比、面積（参考）及び人口密度－全国、都道府県、市区町村（2000年（平成12年）市区町村含む）|[000040506423](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040506423&fileKind=0) (Excel)|2026-12-19|
|machi|City selection|[docs/demo/data/selection_manifest.json](../../docs/demo/data/selection_manifest.json)|—|
|machi|Coverage and exclusions|[manifests/coverage.json](../../manifests/coverage.json)|—|
|machi|Release tests|[tests/test_release_gate.py](../../tests/test_release_gate.py)|—|

<details>
<summary>Primary sources for small-area tables (CSV, all 10 cities)</summary>

|City|2020 Age 3|2020 Housing 8-1|2025 Age 3|2025 Housing 8-1|2025 Imputed 3|Retrieved|
|---|---|---|---|---|---|---|
|静岡市|[000032163410](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000032163410&fileKind=1)|[000032163420](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000032163420&fileKind=1)|[000040527914](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040527914&fileKind=1)|[000040527924](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040527924&fileKind=1)|[000040528666](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040528666&fileKind=1)|2026-12-19|
|札幌市|[000032163095](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000032163095&fileKind=1)|[000032163105](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000032163105&fileKind=1)|[000040527578](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040527578&fileKind=1)|[000040527588](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040527588&fileKind=1)|[000040528330](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040528330&fileKind=1)|2026-12-19|
|浜松市|[000032163410](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000032163410&fileKind=1)|[000032163420](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000032163420&fileKind=1)|[000040527914](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040527914&fileKind=1)|[000040527924](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040527924&fileKind=1)|[000040528666](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040528666&fileKind=1)|2026-12-19|
|熊本市|[000032163725](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000032163725&fileKind=1)|[000032163735](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000032163735&fileKind=1)|[000040528250](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040528250&fileKind=1)|[000040528260](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040528260&fileKind=1)|[000040529002](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040529002&fileKind=1)|2026-12-19|
|千葉市|[000032163260](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000032163260&fileKind=1)|[000032163270](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000032163270&fileKind=1)|[000040527754](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040527754&fileKind=1)|[000040527764](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040527764&fileKind=1)|[000040528506](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040528506&fileKind=1)|2026-12-19|
|相模原市|[000032163290](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000032163290&fileKind=1)|[000032163300](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000032163300&fileKind=1)|[000040527786](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040527786&fileKind=1)|[000040527796](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040527796&fileKind=1)|[000040528538](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040528538&fileKind=1)|2026-12-19|
|岡山市|[000032163575](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000032163575&fileKind=1)|[000032163585](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000032163585&fileKind=1)|[000040528090](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040528090&fileKind=1)|[000040528100](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040528100&fileKind=1)|[000040528842](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040528842&fileKind=1)|2026-12-19|
|福岡市|[000032163680](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000032163680&fileKind=1)|[000032163690](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000032163690&fileKind=1)|[000040528202](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040528202&fileKind=1)|[000040528212](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040528212&fileKind=1)|[000040528954](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040528954&fileKind=1)|2026-12-19|
|大阪市|[000032163485](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000032163485&fileKind=1)|[000032163495](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000032163495&fileKind=1)|[000040527994](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040527994&fileKind=1)|[000040528004](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040528004&fileKind=1)|[000040528746](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040528746&fileKind=1)|2026-12-19|
|名古屋市|[000032163425](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000032163425&fileKind=1)|[000032163435](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000032163435&fileKind=1)|[000040527930](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040527930&fileKind=1)|[000040527940](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040527940&fileKind=1)|[000040528682](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040528682&fileKind=1)|2026-12-19|

</details>

[Hamamatsu ward changes](https://www.city.hamamatsu.shizuoka.jp/kikaku/kuseido/) · [Sagamihara population reconciliation](../project_status.md) ・ [e-Stat](https://www.e-stat.go.jp/terms-of-use) ・ [公共データ利用規約](https://www.digital.go.jp/resources/open_data/public_data_license_v1.0)

## Scope and interpretation

The demo explores changes in the population aged 0–9 between the 2020 and 2025 censuses. It ranks Japan’s 20 designated cities by the share of residents whose age was unknown in 2025. It uses unrounded shares and breaks ties by city code. The cities at ranks 1, 3, 5, 7, 9, 12, 14, 16, 18 and 20 illustrate the method. They are not a nationally representative sample.

Because Hamamatsu reorganized its wards, the demo compares only citywide totals there. In Sagamihara, it covers only Midori and Minami wards because the adjusted population count for Chuo Ward differs from the original count. The comparison with the official 2025 imputed figures covers all wards. The 2025 boundaries remain unverified. The 500 m² review threshold is provisional. Passing software tests does not establish statistical validity.

- **Future scope** Validation currently covers ages 0–9 in ten designated cities. The same rules for interpreting intervals, checking boundaries and verifying data quality can apply to other municipalities and age groups, including older adults and the working-age population.

Version 0.1.0 is being prepared for release.

Source: Statistics Bureau of Japan, Population Census, processed from [e-Stat](https://www.e-stat.go.jp/).
