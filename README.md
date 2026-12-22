# machi

日本の国勢調査の小地域集計を、年齢不詳・行政区再編・境界のずれを考慮しながら、再現可能な手順で整形・比較するためのPython OSS（試作）です。v0.4.0では全82市（全20政令市＋全62中核市、70,457行）の配布データを39列・6年齢階級に対応させました。データスキーマ版・パイプライン版は `0.2.0` です。GitHub Pagesデモは初期の機械抽出10政令市に固定し、6年齢階級の切替に対応しています。

> [GitHub リポジトリ](https://github.com/tommDS1111/machi) ・
> [GitHub Pages デモ（固定10市）](https://tommDS1111.github.io/machi/demo/)

> [20市の選定記録](docs/demo/data/selection_manifest.json) ・ [判定の検算表](docs/statistical_validation.md) ・ [独立監査レポート](docs/release_audit_v0_4.md) ・ [変更履歴](CHANGELOG.md) ・ [English](docs/en/README.md)

## 一次出典・検証根拠へのリンク

統計表IDからe-Statの原表を直接ダウンロードできます。取得日はUTCです。

|対象|統計表・記録|統計表ID・参照先|取得日|
|---|---|---|---|
|2025 全国|第2-3表 男女、年齢（5歳階級及び3区分）、国籍総数か日本人別人口、平均年齢、年齢中位数及び人口構成比［年齢別］－全国、都道府県、21大都市、特別区、人口50万以上の市|[000040506427](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040506427&fileKind=0) (Excel)|2026-12-19|
|2025 全国|第1-1表 男女別人口、世帯の種類別世帯数及び世帯人員並びに2020年（令和2年）の人口（組替）、2020年（令和2年）の世帯数（組替）、5年間の人口増減数、5年間の人口増減率、5年間の世帯増減数、5年間の世帯増減率、人口性比、面積（参考）及び人口密度－全国、都道府県、市区町村（2000年（平成12年）市区町村含む）|[000040506423](https://www.e-stat.go.jp/stat-search/file-download?statInfId=000040506423&fileKind=0) (Excel)|2026-12-19|
|machi|10市の機械抽出|[docs/demo/data/selection_manifest.json](docs/demo/data/selection_manifest.json)|—|
|machi|収録状況・例外台帳|[manifests/coverage.json](manifests/coverage.json)|—|
|総務省|中核市一覧（62市、2023-04-01現在）|[000885088.pdf](https://www.soumu.go.jp/main_content/000885088.pdf)|2026-12-21|
|machi|品質ゲート|[tests/test_release_gate.py](tests/test_release_gate.py)|—|
|machi|独立監査|[docs/release_audit_v0_4.md](docs/release_audit_v0_4.md)|—|

<details>
<summary>小地域集計（CSV）の一次出典一覧（20政令市分／全82市・44都道府県・220表は manifests/demo_sources.json と DATA_LICENSE.md を参照）</summary>

|市|2020年 第3表 年齢|2020年 第8-1表 住宅|2025年 第3表 年齢|2025年 第8-1表 住宅|2025年 第3表 不詳補完|取得日|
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

[浜松市の行政区再編](https://www.city.hamamatsu.shizuoka.jp/kikaku/kuseido/) ・ [相模原市中央区の組替人口差](docs/project_status.md) ・ [e-Stat](https://www.e-stat.go.jp/terms-of-use) ・ [公共データ利用規約](https://www.digital.go.jp/resources/open_data/public_data_license_v1.0)

## 対象と読み方

2025年国勢調査の全20政令市（特別区部除く）と総務省「中核市一覧」（62市、2023-04-01現在）の全82市を配布データ（v0.4.0、70,457行、39列）に収録しました。一方、GitHub Pagesのデモは当初の機械抽出10政令市（1・3・5・7・9・12・14・16・18・20位）に固定しています。全国の代表標本ではありません。

デモ対象は静岡市、札幌市、浜松市、熊本市、千葉市、相模原市、岡山市、福岡市、大阪市、名古屋市です。配布データには全20政令市と全62中核市を含みます（全一覧は [manifests/coverage.json](manifests/coverage.json) および [独立監査レポート](docs/release_audit_v0_4.md) を参照）。

- **6年齢階級と列構成**　対象階級は0〜9歳・0〜14歳・15〜64歳・30〜44歳・65歳以上・75歳以上です。既存19列は名称・型・順序を維持し、`schema_version` 値のみ `0.1.0` から `0.2.0` に更新しました。既存0〜9歳の数値・判定は `v0.3.0` と不一致0件です。末尾に追加5階級×4列（`pop_*_2020`, `pop_*_2025`, `*_delta`, `*_tipping_share`、計20列）を追加しました。配分上限0〜20%の41文字 `states` は0〜9歳のみ維持しています。
- **階級の重複と独立仮定**　年齢階級には重複（0〜9歳 ⊆ 0〜14歳、30〜44歳 ⊆ 15〜64歳、75歳以上 ⊆ 65歳以上）があるため単純合算はできません。排他的3区分の保存則は `0〜14歳 + 15〜64歳 + 65歳以上 = 総人口 − 年齢不詳` です。各階級の感度分析は階級ごとに独立した決定論的仮定です。確率的信頼度や同時整合的な年齢分布の推定ではありません。
- **既定配分上限と5%超過率**　`sensitivity()` の既定配分上限は0〜9歳が5%、他5階級が100%（保守的最大範囲）です。`sensitivity_curve()` の既定点は0〜9歳が0〜20%中心＋100%、他5階級が0・10・25・50・75・100%です。デモUIは0〜9歳が0〜20%（0.5pt刻み・初期5%）、他5階級が0〜100%（1pt刻み・初期100%）です。2025年公式補完5%超過率は0〜9歳専用の別集計であり、他5階級では算出・表示しません。
- **比較対象外**　浜松市は行政区再編（7区→3区）のため市全体のみ比較。相模原市は中央区の2020年組替人口差（4人）のため緑区・南区のみ比較。京都市は南区（+7）・伏見区（-7）の2020年組替人口差（差合計0、市計一致）のため残り9区のみ比較します。中核市62市に除外区・組替人口差はありません。[監査結果](docs/release_audit_v0_4.md)と[区別の照合結果](docs/project_status.md)を参照してください。
- **既知の制約**　2025年実境界は未取得です。市計・区計の一致は地理的同一性を証明しません。2025年公式補完値（CANCEIS）には残存不詳（82市計579人・71地域・10市）および秘匿合算の粒度差（6市・8か所、全行キー集合と人口は保存）が含まれる場合があります。境界差の重要度に用いる500m²は暫定値です。テスト合格数と統計的妥当性は別です。
- **今後の拡張範囲**　現在の検証は6年齢階級と82市（政令市20・中核市62）に限定しています。一般市区町村への拡張は未着手です。

## 年齢階級別のAPI使用例

```python
from machi import Machi

db = Machi.load("data/processed/phase0_2020_2025.arrow")
res = db.compare(2020, 2025)

# 対象6指標: child_delta / child014_delta / working_delta / adult_delta / elderly_delta / elderly75_delta
# （"0-9", "0-14", "15-64", "30-44", "65+", "75+" などの別名も指定可能）
res.robustness(metric="elderly_delta")
res.sensitivity(metric="child_delta")  # 既定配分上限 0.05（5%）
res.sensitivity(metric="working_delta")  # 既定配分上限 1.00（100%）
res.sensitivity(metric="working_delta", unknown_share_max=0.25)
res.sensitivity_curve(metric="65+")  # 既定点: 0, 10, 25, 50, 75, 100%
```

## GitHub Releases 向け配布物

リリースバージョンは `v0.4.0`、データスキーマ版（`schema_version`）とパイプライン版（`pipeline_version`）は `0.2.0` です。主形式は統合Parquet、補助形式はUTF-8のgzip圧縮CSVです。列定義、出典と利用条件、SHA-256一覧を同梱します。配布範囲は [進捗台帳](manifests/coverage.json) の done 行（82市・70,457行・39列）で、デモの抽出10市は固定です。

依存関係をセットアップ後、リポジトリ直下で次の1コマンドを実行します。

```sh
python scripts/build_release.py
```

入力版とデモの一致、自治体別・全体の人口合計、両形式の全行とハッシュを照合し、`dist/release-v0.4.0/` に出力します。初回の原表取得にはネットワーク接続が必要です。比較対象外の公表値も人口集計に含めます。増減を調べるときは status が standalone または merged の行に限定してください。

## デモを開く

[GitHub Pagesのデモ](https://tommDS1111.github.io/machi/demo/)からそのままブラウザで確認できます。固定10市で6年齢階級を切り替えられます。既存0〜9歳のJSONは維持し、追加5階級は `docs/demo/data/cohorts/{cohort}/` から遅延読込します。

ローカルで開く場合は、リポジトリ直下で次のコマンドを実行してから、[http://localhost:8000/demo/](http://localhost:8000/demo/)を開きます。JSONを読み込むため、`docs/demo/index.html` を直接開かずHTTP経由でアクセスしてください。

```sh
python -m http.server 8000 --bind 127.0.0.1 --directory docs
```

自分でGitHub Pagesに `docs/` を配信する場合のパスは `demo/` です。

## データを再生成する

Python 3.10以上で実行します。取得した統計表は data/raw/demo/ に保存し、指定した版のSHA-256と照合します。配信済みのJSONを読むだけなら再生成は不要です。

```sh
python -m pip install -e '.[all]'
python scripts/select_demo_cities.py
python scripts/build_demo_data.py
python -m pytest -q
ruff check src scripts tests
ruff format --check src scripts tests
```

[10市の分析例](notebooks/01_quickstart.ipynb) ・ [感度分析](notebooks/05_robustness_and_sensitivity.ipynb) ・ [設計](docs/design.md) ・ [合成データの性能測定](docs/benchmark_report.md)

## 出典と利用規約

総務省統計局「国勢調査」2025年人口等基本集計の原数値（第2-3表・第1-1表）、2020・2025年小地域集計の原数値（第3表・第8-1表）、2025年小地域集計の不詳補完値（第3表）を[e-Stat](https://www.e-stat.go.jp/)から取得し加工しました。[利用規約](https://www.e-stat.go.jp/terms-of-use)と[使用表のID・ハッシュ](manifests/demo_sources.json)をご確認ください。公式補完表との比較は真の年齢分布や因果関係を保証しません。
