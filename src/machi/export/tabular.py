"""CSV and multi-sheet Excel exporters with embedded provenance & filter summary."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import polars as pl

from machi.compare.provenance import ProvenanceBundle


def export_csv(df: pl.DataFrame, path: Path) -> Path:
    """Write UTF-8-SIG CSV for clean Japanese display in Excel and Python tools."""
    path.parent.mkdir(parents=True, exist_ok=True)
    # Write UTF-8 BOM explicitly so Excel on Windows/Mac renders Japanese cleanly.
    csv_text = df.write_csv()
    path.write_bytes(b"\xef\xbb\xbf" + csv_text.encode("utf-8"))
    return path


def export_excel(
    df: pl.DataFrame,
    path: Path,
    *,
    summary: dict[str, Any] | None = None,
    provenance: ProvenanceBundle | None = None,
) -> Path:
    """Write Excel workbook with 3 sheets: `data`, `summary`, `provenance`."""
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    path.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()

    # Sheet 1: Data
    ws_data = wb.active
    ws_data.title = "data"
    header_fill = PatternFill(start_color="E6F0FA", end_color="E6F0FA", fill_type="solid")
    bold_font = Font(bold=True)

    cols = list(df.columns)
    ws_data.append(cols)
    for cell in ws_data[1]:
        cell.font = bold_font
        cell.fill = header_fill

    for row in df.iter_rows():
        ws_data.append(list(row))
    ws_data.freeze_panes = "A2"

    # Sheet 2: Filter & Comparability Summary
    ws_sum = wb.create_sheet("summary")
    ws_sum.append(["項目", "値"])
    for cell in ws_sum[1]:
        cell.font = bold_font
        cell.fill = header_fill
    if summary:
        for k, v in summary.items():
            val = json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v
            ws_sum.append([k, val])
    ws_sum.column_dimensions["A"].width = 30
    ws_sum.column_dimensions["B"].width = 80

    # Sheet 3: Provenance & Methodology
    ws_prov = wb.create_sheet("provenance")
    ws_prov.append(["区分", "項目", "内容"])
    for cell in ws_prov[1]:
        cell.font = bold_font
        cell.fill = header_fill
    if provenance:
        ws_prov.append(["概要", "データセット", provenance.dataset_name])
        ws_prov.append(["概要", "比較年", f"{provenance.base_year} → {provenance.target_year}"])
        ws_prov.append(["概要", "数値区分", provenance.value_type])
        for tbl in provenance.source_tables:
            ws_prov.append(
                [
                    "出典統計表",
                    f"{tbl.year}年 第{tbl.table_number}表 ({tbl.stat_inf_id})",
                    f"{tbl.title} | 調査年月:{tbl.survey_date} | 公表日:{tbl.published_date} | {tbl.source_page_url}",
                ]
            )
        for fk, fval in provenance.formulas.items():
            ws_prov.append(["計算式", fk, fval])
        for i, note in enumerate(provenance.notes, start=1):
            ws_prov.append(["注記", str(i), note])
    ws_prov.column_dimensions["A"].width = 16
    ws_prov.column_dimensions["B"].width = 34
    ws_prov.column_dimensions["C"].width = 96

    wb.save(path)
    return path
