"""Schema-driven binary bundle exporter for future static Web Worker + TypedArray UI."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import polars as pl

from machi.compare.provenance import ProvenanceBundle

DEFAULT_WEB_NUMERIC_COLS: dict[str, str] = {
    "pop_total_2020": "int32",
    "pop_total_2025": "int32",
    "pop_delta": "int32",
    "child_delta": "int32",
    "child014_delta": "int32",
    "adult_delta": "int32",
    "apartment_delta": "int32",
    "elderly_rate_2020": "float32",
    "elderly_rate_2025": "float32",
    "elderly_rate_pt": "float32",
    "child_growth_rate": "float32",
    "detached_house_ratio_2020": "float32",
    "child_delta_min": "int32",
    "child_delta_max": "int32",
}


def export_web_bundle(
    df: pl.DataFrame,
    output_dir: Path,
    *,
    numeric_cols: dict[str, str] | None = None,
    provenance: ProvenanceBundle | None = None,
) -> Path:
    """Export schema-driven `manifest.json` + column-oriented `.bin` files.

    Null numeric values are encoded as NaN for float32 or INT32_MIN (-2147483648)
    for int32, clearly declared in `manifest.json` so any frontend can decode them.
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    cols_spec = numeric_cols or DEFAULT_WEB_NUMERIC_COLS

    manifest_cols: list[dict[str, Any]] = []
    n_rows = len(df)

    for col_name, dtype_str in cols_spec.items():
        if col_name not in df.columns:
            continue
        bin_name = f"{col_name}.{dtype_str}.bin"
        bin_path = output_dir / bin_name
        s = df[col_name]
        if dtype_str == "int32":
            sentinel = np.int32(-2147483648)
            if len(s.drop_nulls()) and (s.min() <= int(sentinel) or s.max() > 2147483647):
                raise OverflowError(col_name)
            arr = s.fill_null(int(sentinel)).to_numpy().astype("<i4", copy=False)
            bin_path.write_bytes(arr.tobytes())
            manifest_cols.append(
                {
                    "name": col_name,
                    "dtype": "Int32Array",
                    "file": bin_name,
                    "bytes": int(arr.nbytes),
                    "null_sentinel": int(sentinel),
                }
            )
        elif dtype_str == "float32":
            arr = s.to_numpy().astype("<f4", copy=False)
            bin_path.write_bytes(arr.tobytes())
            manifest_cols.append(
                {
                    "name": col_name,
                    "dtype": "Float32Array",
                    "file": bin_name,
                    "bytes": int(arr.nbytes),
                    "null_sentinel": "NaN",
                }
            )

    # Compact area labels JSON for display lookup (separate from numeric search columns).
    label_cols = [
        c
        for c in (
            "unit_id",
            "city_code",
            "pref_name",
            "municipality",
            "area_name",
            "stat_status",
            "boundary_status",
            "child_verdict",
        )
        if c in df.columns
    ]
    labels_path = output_dir / "labels.json"
    labels_path.write_text(
        json.dumps(df.select(label_cols).to_dict(as_series=False), ensure_ascii=False),
        encoding="utf-8",
    )

    manifest: dict[str, Any] = {
        "schema_version": "0.1.0",
        "row_count": n_rows,
        "columns": manifest_cols,
        "labels_file": labels_path.name,
        "provenance": provenance.to_dict() if provenance else None,
    }
    manifest_path = output_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest_path
