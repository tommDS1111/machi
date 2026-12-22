# Changelog

リリースバージョンとデータスキーマ版（`schema_version`）・パイプライン版（`pipeline_version`）を区別して記載する。

## v0.4.0（2026-12-22）

- パッケージ・リリース版: `0.4.0`
- データスキーマ版 / パイプライン版: `0.2.0`（`0.1.0` から更新）

### 追加・拡大
- 6年齢階級（0〜9歳・0〜14歳・15〜64歳・30〜44歳・65歳以上・75歳以上）の分析APIを統一（`src/machi/cohorts.py`）。`robustness()`、`sensitivity()`、`sensitivity_curve()` で6指標と別名を指定可能。
- 全82市（政令市20＋中核市62、70,457行）の配布スキーマを19列から39列へ拡張。末尾に追加5階級×4列（`pop_*_2020`, `pop_*_2025`, `*_delta`, `*_tipping_share`、計20列）を追加。
- 固定10市デモ（`docs/demo/`）に6年齢階級の切替を追加。追加5階級は `docs/demo/data/cohorts/{cohort}/`（計55ファイル、遅延読込）に分離。
- 6階級検証スクリプト（`scripts/verify_age_cohorts.py`）、正式版独立監査レポート（`docs/release_audit_v0_4.md`）、リリースノート（`docs/releases/v0.4.0.md`）を追加。

### 変更
- `pyproject.toml`・`src/machi/__init__.py`・`scripts/build_release.py`・`scripts/audit_release.py`・`scripts/verify_age_cohorts.py`・`tests/test_demo.py` のリリース版を `0.4.0` に確定し、正式版配布物の出力先を `dist/release-v0.4.0/` に設定。
- `sensitivity()` の既定配分上限を0〜9歳は5%、他5階級は100%に設定。`sensitivity_curve()` の既定点は0〜9歳が0〜20%中心＋100%、他5階級が0・10・25・50・75・100%。デモUIは0〜9歳が0〜20%（0.5pt刻み・初期5%）、他5階級が0〜100%（1pt刻み・初期100%）。
- 5%超過率の算出・表示は0〜9歳専用に限定。
- `README.md`・`docs/en/README.md`・`docs/project_status.md` をv0.4.0仕様（39列・6年齢階級・API使用例・重複と独立仮定・既知の制約）に更新。

### 不変事項
- 収録自治体（全82市、70,457行）、固定デモ10市、既存0〜9歳JSON（`index.json` および10市 `{code}.json`）は未変更。
- 既存19列の名称・型・順序は維持（`schema_version` 値のみ `0.1.0` → `0.2.0`）。既存0〜9歳の全数値・全判定は公開済み `v0.3.0` Parquetと不一致0件。
- 過去の配布物（`v0.1.0` / `v0.2.0` / `v0.3.0` / `v0.4.0-dev`）および過去の監査レポート・リリースノートは未変更。

## v0.3.0（2026-12-22）

- パッケージ・リリース版: `0.3.0`
- データスキーマ版 / パイプライン版: `0.1.0`（変更なし）

### 追加・拡大
- 配布対象を全20政令市（36,547行）から全82市（政令市20＋中核市62、70,457行、44都道府県・原表220件）へ拡大。
- 総務省「中核市一覧」（2023-04-01現在、`000885088.pdf`）を一次出典として `manifests/coverage.json` に記録。
- 中核市対応基盤（`scripts/add_municipalities.py` / `scripts/build_demo_data.py` / `scripts/build_release.py` / `scripts/audit_release.py`）と独立監査レポート（`docs/release_audit_v0_3.md`）を追加。

### 変更
- `scripts/add_municipalities.py`: 2025年公式補完値（CANCEIS）の検証を非lvl1の全行 `raw_key` 集合一致へ変更し、秘匿合算粒度差（6市・8か所、全行キー・人口は保存）を `leaf_diffs` としてログ記録。
- `scripts/audit_release.py`: 配布バージョン別の監査Markdown出力分離に対応し、公開済み `docs/release_audit_v0_2.md` を保持。
- `tests/test_audit_release.py`: 凍結版監査レポートの行数照合をレポート自身の `収録市数` ヘッダー基準に変更。
- `README.md`・`docs/en/README.md`・`docs/project_status.md` を82市収録と固定10市デモの区別に更新。

### 不変事項
- コア統計ロジック・厳密整数演算・`schema_version`（`0.1.0`）・`pipeline_version`（`0.1.0`）は未変更。
- 固定デモ10市（`docs/demo/data/`）は未変更。
- 既存20政令市の全36,547行・全数値・全判定は公開済み `v0.2.0` Parquetと完全一致。

## v0.2.0（2026-12-21）

- パッケージ・リリース版: `0.2.0`
- データスキーマ版 / パイプライン版: `0.1.0`（変更なし）

### 追加・拡大
- 配布対象を10政令市（18,111行）から全20政令市（特別区部除く、36,547行）へ拡大。
  - 追加10市: 新潟市、川崎市、横浜市、広島市、堺市、北九州市、仙台市、さいたま市、京都市、神戸市。
- 自治体追加自動化CLI（`scripts/add_municipalities.py`）と手順書（`RUNBOOK.md`）、CLIテスト（`tests/test_add_municipalities.py`）を追加。
- 独立監査スクリプト（`scripts/audit_release.py`）と監査レポート（`docs/release_audit_v0_2.md`）を追加。

### 変更
- `scripts/add_municipalities.py` の2025年公式補完値検証で、残存不詳ゼロ必須条件を総人口保存・年齢階級計・区計整合・`0 <= 不詳 <= 原表`・0〜9歳増分上限の汎用検証へ変更（総務省統計局のCANCEIS公表仕様に準拠）。
- `scripts/add_municipalities.py` で、区再編なし・市計一致・組替差合計0・比較可能区ありの場合のみ差異区を単年別行（増減判定なし）で許容し、`exception_note` と `evidence` を自動記録。京都市（南区+7・伏見区-7）に適用。
- `scripts/build_release.py` で `RELEASE_VERSION`（`0.2.0`）を `schema_version` / `pipeline_version`（`0.1.0`）から分離し、出力先を `dist/release-v0.2.0/` に設定。
- `docs/statistical_validation.md` にCANCEIS残存不詳時の5%超過率の扱いを追記。
- `README.md`・`docs/en/README.md` を20政令市（36,547行）と固定10市デモの区別に更新。

### 不変事項
- コア統計ロジック・厳密整数演算・`schema_version`（`0.1.0`）・`pipeline_version`（`0.1.0`）は未変更。
- 固定デモ10市（`docs/demo/data/`）は未変更。
- 初期10市の全行・全数値・全判定は公開済み `v0.1.0` Parquetと完全一致。

## v0.1.0（2026-12-20）

- 機械抽出10政令市（18,111行）の初回公開リリース。
- 静的デモ（`docs/demo/`）と配布データ（Parquet / CSV.gz、`SCHEMA.md`、`DATA_LICENSE.md`、`SHA256SUMS.txt`）を公開。
