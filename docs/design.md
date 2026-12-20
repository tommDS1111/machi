> Phase 0 / 1 の原設計。現行仕様は [開発状況](project_status.md) を参照。特に区間 [0,0] は unchanged、境界未照合は exploratory とする。

# `machi` 設計書（Phase 0 / Phase 1）

## 1. 目的と基本原則

`machi` は、日本の公的統計（第一弾：令和2年/2020年・令和7年/2025年国勢調査 小地域集計）を、**一般利用者・自治体職員・研究者のいずれもが高速かつ説明可能な形で分析できる** Python OSS ライブラリです。

最優先の3原則：

1. **圧倒的な処理速度**：列指向処理・連続メモリ（NumPy / Arrow IPC `mmap`）・遅延評価により、30万行 ≤ 20ms、100万行 ≤ 50ms の条件検索を M1/M2 Mac（RAM 8GB 想定、GPU なし）で達成する。
2. **ユーザーフレンドリーな操作性**：エンコーディング変換、階層二重計上排除、秘匿合算、年齢不詳感度分析などの複雑さをライブラリ内部に隠蔽し、数行のメソッドチェーンで完結させる。
3. **実務・研究で利用できる信頼性**：出典メタデータ（provenance）・比較可能性の2軸評価・年齢不詳の保守的増減区間をすべての結果に保持し、「正確性を犠牲にした高速化」を禁止する。

> **注記**：本リポジトリは暫定名 `machi` であり、現段階では PyPI 公開・外部デプロイ・外部リモートへの push は行わない。

---

## 2. 依存ライブラリの選定と理由

| ライブラリ | 区分 | 採用理由 |
|---|---|---|
| `polars` | Core | CSV正規化・グループ集計・Parquet/Arrow入出力を高速かつ省メモリに実行。行単位Pythonループを排除。 |
| `pyarrow` | Core | Arrow IPC (`memory_map=True`) によるゼロコピーに近い高速再起動・列指向相互運用。 |
| `numpy` | Core | 検索エンジン `ColumnarIndex` の連続配列保持、インプレース論理マスク合成、`np.argpartition` による高速Top-K抽出。 |
| `shapely` / `geopandas` / `pyogrio` / `pyproj` | Optional (`geo`) | 2020年以降の小地域境界 Shapefile 読み込み・メートル系投影変換・多基準境界判定。 |
| `openpyxl` | Optional (`excel`) | データ・条件サマリー・出典の3シート付き Excel レポート出力。 |
| `pandas` / `psutil` | Optional (`bench`) | 素朴実装との比較ベンチマークおよび RSS メモリ実測専用。Core 依存には含めない。 |
| **DuckDB** | **現フェーズ不採用** | Polars + Arrow IPC + NumPy 連続配列で集計・検索・mmap キャッシュが完結し、30万〜100万行のインメモリ検索では DuckDB のクエリプランナ呼び出しオーバーヘッドが不利になりやすいため。将来的に数十GBの全国多年度・メッシュ結合が必要になった時点で再評価する。 |

---

## 3. 疎結合アーキテクチャ

```text
src/machi/
├── config.py              # 設定・ポリシー (BoundaryPolicy, SensitivityPolicy, MachiConfig)
├── ingest/                # データ取得層（ネットワーク・キャッシュ・ハッシュ検証）
│   ├── estat_catalog.py   #   e-Stat カタログHTMLから statInfId / URL を自動解決
│   ├── estat_fetcher.py   #   小地域CSVのダウンロード + manifest.json (SHA-256)
│   └── boundary_fetcher.py#   統計GIS境界ZIP取得（404等の未公開時も停止せず構造化返却）
├── normalize/             # 正規化・整合層（スキーマ差吸収・秘匿合算・境界判定）
│   ├── census_parser.py   #   2020/2025 cp932 CSV 動的ヘッダ検出 + 末端葉ノード抽出
│   ├── suppression.py     #   Union-Find による年度内・年度間の共通比較単位（連結成分）生成
│   └── boundary.py        #   多基準境界評価 (IoU単独で断定しない)
├── compare/               # 比較・統計判定層
│   ├── provenance.py      #   出典・計算式・合算コード・判定理由メタデータ
│   └── engine.py          #   実人数差・変化率・年齢不詳感度区間・2軸比較可能性判定
├── engine/                # 高速検索エンジン層
│   ├── index.py           #   ColumnarIndex（連続 NumPy 配列 + 辞書コード化 + Arrow IPC mmap）
│   └── query.py           #   ComparisonResult（遅延マスク評価・インデックスソート・Top-K）
├── export/                # 出力層（将来のWebフロント連携を含む）
│   ├── tabular.py         #   CSV / Excel (3シート: データ・条件・出典)
│   └── web_bundle.py      #   manifest.json + 列別 TypedArray (.bin) バイナリ出力
├── phase0/                # Phase 0 実データ品質監査層
│   └── audit.py           #   単純JOINとの差分比較・指標集計・メモリ/時間計測
└── api.py                 # 公開ユーザー API (Machi)
```

データ取得（`ingest`）・正規化（`normalize`）・比較（`compare`）・高速検索（`engine`）・出力（`export`）・監査（`phase0`）は明確なデータ契約（Polars DataFrame / dataclass / Arrow IPC）で疎結合に接続される。

---

## 4. 統計・データ品質仕様

### 4.1 e-Stat 小地域 CSV（2020年・2025年）の実測前提

事前確認により以下が判明している：

- **エンコーディング**: HTTP ヘッダに関わらず中身は `cp932`（Shift-JIS系）。
- **動的ヘッダ検出**: 先頭数行は注記であり、`市区町村コード` と `町丁字コード` を含む行をヘッダとして検出する。
- **2020/2025 スキーマ差**: 2025年には `都道府県名` と `市区町村名` の間に `政令市・郡・振興局名` 列が追加され、空欄が `""` から `"-"` に変わる箇所がある。
- **記号**: 0/該当なしは `"-"`、秘匿は `"X"`。
- **対象表**: 第3表（男女、年齢5歳階級別人口－町丁・字等、`"総数"` 行を使用）、第8-1表（住宅の建て方別一般世帯数－町丁・字等）。

### 4.2 末端（葉）小地域抽出と二重計上防止

e-Stat の小地域CSVには `地域階層レベル` として市区町村計（`1`）、大字・町計（`3`）、字・丁目（`4`）等が混在する（実際の値域は Phase 0 で全ユニーク値を確認する）。
大字・町（`level=3`）は配下に `level=4`（字・丁目）を持つ場合**小計行**であり、そのまま合算すると二重計上となる。
`machi` は各市区町村内で「より深い階層の小地域を配下に持たない行（葉ノード）」のみを抽出し、`level=1`（市区町村計）との総人口・世帯数整合を必ず検証する。

### 4.3 秘匿処理と Union-Find による共通比較単位

- 秘匿された小地域（`秘匿処理 == "秘匿"` または `秘匿先情報` が非空の行）を、その合算先（秘匿先）とグラフの辺で結ぶ。
- Union-Find により **2020年度内・2025年度内・2020↔2025年度間閉包** の連結成分（共通比較単位 `unit_id`）を構築する。
- 秘匿先コードが同一市町村内に解決できない場合や、表3と表8-1で整合が取れない場合は、推測で埋めず `stat_status="uncomparable"` として理由付きで記録する。
- 年度間の合算範囲変更件数（2020年の成分構成 ≠ 2025年の成分構成）を明示的に計測する。

### 4.4 年齢不詳の感度分析（保守的増減幅）

2020年の小地域には2025年と同等の不詳補完表が確認できないため、原数値ベースで次の保守的区間を算出する（同じ地域範囲・人口母集団で確認でき、年齢不詳のみが未配分の場合の**決定論的感度分析**であり、確率的な信頼区間ではない）：

$$\Delta_{\min} = P_{2025} - (P_{2020} + U_{2020})$$
$$\Delta_{\max} = (P_{2025} + U_{2025}) - P_{2020}$$

- $\Delta_{\min} > 0 \Rightarrow$ `"increase"`（増加確実）
- $\Delta_{\max} < 0 \Rightarrow$ `"decrease"`（減少確実）
- 上記以外 $\Rightarrow$ `"indeterminate"`（判断保留）

対象世代：`pop_0_9`（0〜9歳）、`pop_0_14`（0〜14歳）、`pop_30_44`（30〜44歳）、`pop_65_plus`（65歳以上）。

### 4.5 2軸の比較可能性ステータス

単一フラグに潰さず、**統計整合**と**境界検証**を分離する：

1. `stat_status`（統計整合）
   - `standalone`: 単一町丁コードで2020・2025両年の原数値が揃い、秘匿・合算なし
   - `merged`: Union-Find による複数町丁の合算単位で両年の比較が可能
   - `uncomparable`: 秘匿先未解決・片年秘匿残存等により比較不能
   - `missing_year`: 片方の年のみ存在
2. `boundary_status`（境界検証）
   - `verified`: 設定した `BoundaryPolicy` の**全基準**を満たし、両年ポリゴンの整合を確認済み
   - `needs_review`: 両年ポリゴンがあるが、いずれかの基準（IoU, 面積比差, 対称差, 重心移動, Hausdorff距離, パーツ数, 名称一致）を満たさない
   - `unverified_missing_boundary`: 片年または両年の境界データが未公開・未取得（2025年未公開時など）
   - `not_checked`: 境界検証を無効化して実行
3. `comparability`（統合ステータス）：標準ランキング採用可否や表示ラベル生成に使用する。

### 4.6 多基準境界判定ポリシー (`BoundaryPolicy`)

**IoU ≥ 0.98 であっても、細長い飛地の入れ替わり・分断・スリバー等により地理的に同一とは限らない。**
したがって `BoundaryPolicy` では以下すべての基準をデフォルト有効とし、全項目をユーザーが設定変更可能とする：

| パラメータ | 既定値 | 役割 |
|---|---|---|
| `min_iou` | `0.98` | 面積の重なり率 (Intersection / Union) 下限 |
| `max_area_ratio_diff` | `0.02` | `|area_2025 - area_2020| / max(area)` 上限 |
| `max_symmetric_diff_ratio` | `0.03` | 対称差面積 / Union面積 上限 |
| `max_centroid_shift_m` | `25.0` | 重心移動距離（メートル）上限 |
| `max_hausdorff_distance_m` | `50.0` | 境界線の最大乖離（Hausdorff距離, m）上限 |
| `require_same_part_count` | `True` | 単一/マルチポリゴンのパーツ数変化を検出 |
| `require_name_consistency` | `True` | 大字・町名の大幅な変更を検出 |
| `require_both_years_geometry` | `True` | 両年の実ポリゴンが無い限り `verified` にしない |

※ 距離・面積は必ず平面直角座標系または UTM（メートル系）に投影変換した上で算出する。

---

## 5. 提案 API の批判的検討と改善案

当初の提案 API イメージ：

```python
result = (
    db.compare(2020, 2025)
      .filter(prefecture="大阪府", child_growth_min=0.1, elderly_rate_min=0.3)
      .sort("child_growth", descending=True)
)
```

### 批判的検討と改善点

1. **曖昧な指標名の解消（重大）**
   - `child_growth_min=0.1` は「0〜9歳か0〜14歳か」「実人数差か変化率（10%）か」が曖昧であり、自治体実務で取り違え事故を起こしやすい。
   - **改善**：`child_delta_min`（0〜9歳 実人数差）、`child_growth_rate_min`（0〜9歳 変化率）、`child014_delta_min` / `child014_growth_rate_min`、`elderly_rate_2020_min` / `elderly_rate_2025_min` を正式名とする。利便性のため `elderly_rate_min` は `elderly_rate_2020_min` の明確なエイリアスとして受理し、`result.summary()` に実際に適用された定義式を表示する。
2. **比較可能フィルタの明示的デフォルト**
   - 既定で `uncomparable` / `missing_year` をランキングに混ぜると誤解を招く。一方、2025年境界未公開時に `boundary_status=="verified"` のみを残すと0件になってしまう。
   - **改善**：`db.compare(2020, 2025, include_uncomparable=False, include_unverified_boundary=True)` を既定とし、結果サマリーに必ず「境界未検証の件数」と「年齢不詳判断保留の件数」を表示する。境界データ公開後は `include_unverified_boundary=False` で厳格モードに即座に切替可能。
3. **「地域」と「市区町村」の粒度の明確化**
   - `db.search("静岡市")` や `db.similar("静岡市")` は市区町村単位なのか小地域（町丁）単位なのかが曖昧になりやすい。
   - **改善**：`db.search(query)` は小地域コード・都道府県・市区町村・町丁名の部分一致で上位候補を返し、`db.similar(target)` は対象小地域（または `unit_id`）に対して2020年の初期条件（人口規模・高齢化率・一戸建て割合・年少人口割合）が近い小地域を**特徴量差分付きで**返す。ブラックボックスなクラスタ番号は使わない。
4. **説明可能性のファーストクラス化**
   - `result.explain(unit_id)` を追加し、出典表・調査年月・原数値区分・合算構成コード・比較可能性理由・年齢不詳感度区間・e-Stat URL を辞書/整形表示で即座に取得できるようにする。
5. **コピー最小化の遅延評価**
   - `filter()` / `sort()` / `limit()` は `np.ndarray` の元データを一切コピーせず、行インデックス配列（`int32`）のビューを返すのみとする。実体化は `to_polars()` / `to_pandas()` / `to_csv()` / `to_excel()` の呼び出し時のみ行う。

---

## 6. 性能設計と目標

- **検索目標**: 30万行 ≤ 20ms、100万行 ≤ 50ms（取得済みデータの複合条件検索＋件数＋Top-50抽出）
- **再起動**: Arrow IPC (`memory_map=True`) により、再読み込み時のCSV再パースと不要コピーを排除。
- **メモリ**: 通常利用・100万行検索でピーク RSS ≤ 2GB（M1 RAM 8GB 実機環境）。
- **アルゴリズム**:
  - 文字列カテゴリ列（`prefecture`, `municipality`, `stat_status`, `boundary_status`, `comparability`, `child_verdict` 等）はインデックス構築時に辞書コード化（`int16` / `int32`）。
  - フィルタは事前確保した `bool` マスク1本に対するインプレース `&=` 合成。
  - ソートは対象インデックス配列上の `np.argpartition`（`limit` 指定時）または `np.argsort` のみ。

---

## 7. 将来の拡張設計（今回は未実装）

- 静的 Web フロントエンド：`export/web_bundle.py` が出力する `manifest.json` + 列別 `.bin` をそのまま Web Worker + TypedArray で消費可能。
- 2027年公表予定の2025年地域メッシュ統計および2005〜2025年長期時系列：`db.trend()` と年次スキーマ正規化層をそのまま再利用。
- MCP サーバー・生成AI連携・類似地域クラスタリング：`Machi` / `ComparisonResult` の構造化出力（dict / Arrow / Polars）をそのままラップ可能。
