# Changelog

リリースバージョンとデータスキーマ版（`schema_version`）・パイプライン版（`pipeline_version`）を区別して記載する。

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
