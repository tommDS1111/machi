# machi 自治体追加 Runbook

リポジトリ直下で `source .venv/bin/activate` を実行してから操作する。

## 進捗確認コマンド（台帳参照のみ・再計算なし）

```bash
python scripts/add_municipalities.py --status
```

## 通常実行コマンド

```bash
python scripts/add_municipalities.py --dry-run --next 1
python scripts/add_municipalities.py --next 1
python scripts/add_municipalities.py --next 3
```

正常時は10行以内の要約のみ出力される。詳細ログは `data/processed/logs/` に保存される。
台帳には政令市と中核市（自治体コード昇順・`municipality_type` 区別）を収録。
今後の配布ビルド先は `dist/release-v0.3.0-dev/`（公開済み `v0.1.0` / `v0.2.0` は保持）。
追加後に `docs/project_status.md` を更新し、`pytest -q`・Ruff・`audit_release.py` を通す。

## エラー時の対応

- 標準出力の `Target` / `Reason` と `Log` パスを確認する。
- 失敗時は台帳・出典・既存配布物が保持される。
- 行政区再編・組替人口差・表形式変更などの例外は自動修正せず停止し、原因と必要判断を報告する。
- 失敗した自治体を別の自治体に差し替えない。

## 禁止事項

- コア統計ロジック・厳密整数演算・`schema_version` / `pipeline_version` の変更
- 品質基準の緩和、既存収録自治体（`v0.2.0` 20市含む）の数値変更、固定デモ10市の変更
- 公開済み `v0.1.0` / `v0.2.0` 配布物の上書き
- 自治体固有の `if` 分岐追加
- `data/`・`dist/`・`.venv/`・キャッシュのコミット
- Git履歴の書き換え・`push`・既存 GitHub Releases の上書き
