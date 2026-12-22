# machi

日本の国勢調査の小地域データを整備し、秘匿合算や年齢不詳を考慮して、年度間でどこまで比較できるかを示すプロジェクトです。2020年と2025年の6年齢階級について、年齢不詳者の配分仮定に応じた増減判定（仮定内で増加・判断保留・仮定内で減少・横ばい）を確認できます。

> **注意**　判定は年齢不詳者の配分に関する仮定に基づきます。2025年の実境界は未照合のため、増減には境界変更の影響が混じっている可能性があります。

## 概要

- **収録規模**: 全82市（全20政令市＋全62中核市、44都道府県・原表220件）、70,457行、39列（v0.4.0）
- **対象6年齢階級**: 0〜9歳、0〜14歳、15〜64歳、30〜44歳、65歳以上、75歳以上
- **バージョン**: `release_version = 0.4.0`、`schema_version = 0.2.0`、`pipeline_version = 0.2.0`
- **配布データとデモの区別**: 配布データは全82市です。GitHub Pagesのデモは当初の機械抽出10政令市（1・3・5・7・9・12・14・16・18・20位）に固定しています。全国の代表標本ではありません。

## ブラウザで試す（GitHub Pages）

[GitHub Pages デモ（固定10政令市）](https://tommDS1111.github.io/machi/demo/) からインストール不要で操作できます。6年齢階級の切替に対応しています。既存0〜9歳のJSONは維持し、追加5階級は `docs/demo/data/cohorts/{cohort}/` から遅延読込します。

ローカルで開く場合は、リポジトリ直下で次のコマンドを実行し、[http://localhost:8000/demo/](http://localhost:8000/demo/) にアクセスします。JSONを読み込むため `docs/demo/index.html` は直接開かずHTTP経由で開いてください。

```sh
python -m http.server 8000 --bind 127.0.0.1 --directory docs
```

## データを取得する（GitHub Releases）

全82市の配布データは [GitHub Releases](https://github.com/tommDS1111/machi/releases) から取得できます。以下の説明は `v0.4.0` の39列形式に対応しています（`v0.3.0` は19列・0〜9歳のみであり、`v0.4.0` とはスキーマが異なります）。

`v0.4.0` の同梱ファイルは次の5点です。主形式は統合Parquet、補助形式はUTF-8のgzip圧縮CSVです。

- `machi_small_area_v0.4.0.parquet`（70,457行・39列）
- `machi_small_area_v0.4.0.csv.gz`（UTF-8）
- `SCHEMA.md`（列定義・比較区分）
- `DATA_LICENSE.md`（全82市の出典・取得日・例外根拠）
- `SHA256SUMS.txt`（ハッシュ一覧）

リポジトリからローカルで生成する場合は、依存関係セットアップ後に次を実行します（出力先 `dist/release-v0.4.0/`）。

```sh
python scripts/build_release.py
```

## Pythonで読み込む最小コード例

配布済みParquetを `polars` で読み込み、比較可能な行（`status` が `standalone` または `merged`）から結果を得る例です。

```python
import polars as pl

df = pl.read_parquet("machi_small_area_v0.4.0.parquet")
comparable = df.filter(pl.col("status").is_in(["standalone", "merged"]))

# 0〜9歳: 配分上限5%（states の10文字目、0始まり）で「仮定内で増加」("0")の上位5地域
child_up = (
    comparable.filter(pl.col("states").str.slice(10, 1) == "0")
    .select("city_name", "name", "pop_0_9_2020", "pop_0_9_2025", "raw_delta", "tipping_share")
    .sort("raw_delta", descending=True)
    .head(5)
)
print(child_up)

# 65歳以上: 保守的100%上限で増加（elderly_delta > pop_age_unknown_2020）の上位5地域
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

比較対象外の単年行も人口合計を保存するためデータに含まれています。増減を調べる場合は必ず `status` を `standalone` または `merged` に限定してください。

## 既知の制約

- **境界未照合**: 2025年実境界は未取得です。市計・区計の一致は地理的同一性を証明せず、増減には境界変更の影響が混じっている可能性があります。境界差の重要度に用いる500m²は暫定値です。
- **階級の重複**: 年齢階級には重複（0〜9歳 ⊆ 0〜14歳、30〜44歳 ⊆ 15〜64歳、75歳以上 ⊆ 65歳以上）があるため単純合算はできません。排他的3区分は `0〜14歳 + 15〜64歳 + 65歳以上 = 総人口 − 年齢不詳` を満たします。
- **独立した決定論的仮定**: 各階級の感度分析は階級ごとに独立した決定論的仮定です。確率的信頼度や同時整合的な年齢分布の推定ではありません。
- **既定配分上限と5%超過率**: `sensitivity()` の既定配分上限は0〜9歳が5%、他5階級が100%（保守的最大範囲）です。`sensitivity_curve()` の既定点は0〜9歳が0〜20%中心＋100%、他5階級が0・10・25・50・75・100%です。デモUIは0〜9歳が0〜20%（0.5pt刻み・初期5%）、他5階級が0〜100%（1pt刻み・初期100%）です。2025年公式補完5%超過率は0〜9歳専用の別集計であり、他5階級では算出・表示しません。
- **比較対象外（3市）**: 浜松市は行政区再編（7区→3区）のため市全体のみ比較。相模原市は中央区の2020年組替人口差（4人）のため緑区・南区のみ比較。京都市は南区（+7）・伏見区（-7）の2020年組替人口差（差合計0、市計一致）のため残り9区のみ比較します。中核市62市に除外区・組替人口差はありません。[監査結果](docs/release_audit_v0_4.md)と[区別の照合結果](docs/project_status.md)を参照してください。
- **公式補完表の残存不詳・粒度差**: 2025年公式補完値（CANCEIS）には残存不詳（82市計579人・71地域・10市）および秘匿合算の粒度差（6市・8か所、全行キー集合と人口は保存）が含まれる場合があります。公式補完表との比較は真の年齢分布や因果関係を保証しません。
- **対象範囲・妥当性**: 全国の代表標本ではなく、一般市区町村への拡張は未着手です。テスト合格数と統計的妥当性は別です。

## 詳細仕様・再現方法・一次出典

[GitHub リポジトリ](https://github.com/tommDS1111/machi) ・ [リリースノート（v0.4.0）](docs/releases/v0.4.0.md) ・ [独立監査レポート](docs/release_audit_v0_4.md) ・ [変更履歴](CHANGELOG.md) ・ [20市の選定記録](docs/demo/data/selection_manifest.json) ・ [判定の検算表](docs/statistical_validation.md) ・ [English](docs/en/README.md)

### 列構成（39列）

既存19列は名称・型・順序を維持し、`schema_version` 値のみ `0.1.0` から `0.2.0` に更新しました。既存0〜9歳の数値・判定は `v0.3.0` と不一致0件です。末尾に追加5階級×4列（`pop_*_2020`, `pop_*_2025`, `*_delta`, `*_tipping_share`、計20列）を追加しました。配分上限0〜20%の41文字 `states` は0〜9歳のみ維持しています。

### リポジトリ版ライブラリのAPI例（開発用）

PyPIパッケージは未公開のため、リポジトリをクローンして編集可能インストール（`python -m pip install -e '.[all]'`）で利用します。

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

### データの再生成・検証

Python 3.10以上で実行します。取得した統計表は `data/raw/demo/` に保存し、指定した版のSHA-256と照合します。初回の原表取得にはネットワーク接続が必要です。配信済みのJSONを読むだけなら再生成は不要です。

```sh
python -m pip install -e '.[all]'
python scripts/select_demo_cities.py
python scripts/build_demo_data.py
python scripts/build_release.py
python -m pytest -q
ruff check src scripts tests
ruff format --check src scripts tests
```

デモ対象は静岡市、札幌市、浜松市、熊本市、千葉市、相模原市、岡山市、福岡市、大阪市、名古屋市です。配布対象全82市の一覧は [manifests/coverage.json](manifests/coverage.json) および [独立監査レポート](docs/release_audit_v0_4.md) を参照してください。

[10市の分析例](notebooks/01_quickstart.ipynb) ・ [感度分析](notebooks/05_robustness_and_sensitivity.ipynb) ・ [設計](docs/design.md) ・ [合成データの性能測定](docs/benchmark_report.md)

### 一次出典・検証根拠へのリンク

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

### ライセンスと出典

コードは [LICENSE](LICENSE)（MIT License）で提供しています。総務省統計局「国勢調査」2025年人口等基本集計の原数値（第2-3表・第1-1表）、2020・2025年小地域集計の原数値（第3表・第8-1表）、2025年小地域集計の不詳補完値（第3表）を[e-Stat](https://www.e-stat.go.jp/)から取得し加工しました。データ利用時は[e-Stat 利用規約](https://www.e-stat.go.jp/terms-of-use)、[公共データ利用規約（第1.0版）](https://www.digital.go.jp/resources/open_data/public_data_license_v1.0)、[使用表のID・ハッシュ](manifests/demo_sources.json)および配布物同梱の `DATA_LICENSE.md` を確認してください。コードのMITライセンスは原統計の利用条件を変更しません。
