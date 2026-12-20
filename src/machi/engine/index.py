"""High-speed columnar in-memory index backed by contiguous NumPy arrays & Arrow IPC mmap.

Design goals:
- Zero Python row loops during filtering/sorting.
- Category string columns are dictionary-encoded to int32 once at build time.
- Numeric columns are stored as contiguous NumPy arrays with paired null masks.
- Filters operate in-place on a single bool mask; slicing/sorting only permutes
  an int32 index vector (no data copies until materialization).
- Disk cache uses Arrow IPC (`memory_map=True`) for fast cold-to-warm reloads.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

import numpy as np
import polars as pl
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.ipc as pa_ipc

DEFAULT_CATEGORY_COLS: tuple[str, ...] = (
    "city_code",
    "pref_name",
    "municipality",
    "stat_status",
    "boundary_status",
    "comparability",
    "child_verdict",
    "child014_verdict",
    "adult_verdict",
    "elderly_verdict",
)


def _digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


@dataclass
class _CategoryColumn:
    codes: np.ndarray  # int32, -1 for null
    vocab: dict[str, int]
    labels: list[str]


@dataclass
class _NumericColumn:
    values: np.ndarray  # contiguous float64 / int32 / int64
    valid: np.ndarray | None  # bool array if nulls exist, else None (zero overhead!)


@dataclass
class ColumnarIndex:
    """Contiguous columnar index over a Polars / Arrow comparison table."""

    table: pa.Table
    n_rows: int
    numeric: dict[str, _NumericColumn] = field(default_factory=dict)
    categories: dict[str, _CategoryColumn] = field(default_factory=dict)
    unit_id_to_row: dict[str, int] = field(default_factory=dict)
    source_path: Path | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_polars(
        cls,
        df: pl.DataFrame,
        *,
        index_cols: tuple[str, ...] | None = None,
        category_cols: tuple[str, ...] = DEFAULT_CATEGORY_COLS,
        metadata: dict[str, Any] | None = None,
        build_unit_lookup: bool = True,
    ) -> ColumnarIndex:
        """Build a ColumnarIndex from a Polars DataFrame without row loops."""
        arrow_table = df.to_arrow()
        return cls.from_arrow(
            arrow_table,
            index_cols=index_cols,
            category_cols=category_cols,
            metadata=metadata,
            build_unit_lookup=build_unit_lookup,
        )

    @classmethod
    def from_arrow(
        cls,
        table: pa.Table,
        *,
        index_cols: tuple[str, ...] | None = None,
        category_cols: tuple[str, ...] = DEFAULT_CATEGORY_COLS,
        metadata: dict[str, Any] | None = None,
        source_path: Path | None = None,
        build_unit_lookup: bool = True,
    ) -> ColumnarIndex:
        """Build a ColumnarIndex from a PyArrow Table (supports mmap-backed tables)."""
        n_rows = table.num_rows
        combined = table.combine_chunks() if any(c.num_chunks > 1 for c in table.columns) else table
        # Normalize Arrow `string_view` (emitted by Polars 2.0) to `large_string` once at load time
        # so PyArrow 25 compute kernels (`take`, `dictionary_encode`) work universally.
        if hasattr(pa.types, "is_string_view"):
            sv_cols = [f.name for f in combined.schema if pa.types.is_string_view(f.type)]
            if sv_cols:
                new_cols = []
                for f in combined.schema:
                    c = combined.column(f.name)
                    new_cols.append(c.cast(pa.large_string()) if f.name in sv_cols else c)
                combined = pa.table(new_cols, names=combined.schema.names)
        cat_set = set(category_cols)
        idx_set = set(index_cols) if index_cols is not None else None

        numeric: dict[str, _NumericColumn] = {}
        categories: dict[str, _CategoryColumn] = {}

        for field_meta in combined.schema:
            name = field_meta.name
            if idx_set is not None and name not in idx_set and name not in cat_set:
                continue
            col = (
                combined.column(name).chunk(0)
                if combined.column(name).num_chunks
                else pa.array([], type=field_meta.type)
            )
            dtype = field_meta.type

            is_str_like = (
                pa.types.is_string(dtype)
                or pa.types.is_large_string(dtype)
                or pa.types.is_dictionary(dtype)
                or (hasattr(pa.types, "is_string_view") and pa.types.is_string_view(dtype))
            )
            if name in cat_set and is_str_like:
                if pa.types.is_dictionary(dtype):
                    dict_arr = col
                elif hasattr(pa.types, "is_string_view") and pa.types.is_string_view(dtype):
                    dict_arr = col.cast(pa.large_string()).dictionary_encode()
                else:
                    dict_arr = col.dictionary_encode()
                labels = [str(v) for v in dict_arr.dictionary.to_pylist()]
                vocab = {lbl: i for i, lbl in enumerate(labels)}
                codes = (
                    dict_arr.indices.fill_null(-1)
                    .to_numpy(zero_copy_only=False)
                    .astype(np.int32, copy=False)
                )
                if dict_arr.null_count > 0:
                    null_mask = dict_arr.is_null().to_numpy(zero_copy_only=False)
                    codes = codes.copy()
                    codes[null_mask] = -1
                categories[name] = _CategoryColumn(codes=codes, vocab=vocab, labels=labels)
            elif pa.types.is_integer(dtype) or pa.types.is_floating(dtype):
                has_nulls = col.null_count > 0
                if pa.types.is_floating(dtype):
                    # Zero-copy view for clean float64 Arrow buffers.
                    arr = col.to_numpy(zero_copy_only=False)
                    if not arr.flags.c_contiguous:
                        arr = np.ascontiguousarray(arr)
                    valid = np.isfinite(arr)
                    if valid.all():
                        valid = None
                    numeric[name] = _NumericColumn(values=arr, valid=valid)
                else:
                    if has_nulls:
                        null_mask = col.is_null().to_numpy(zero_copy_only=False)
                        valid = ~null_mask
                        # Fill null integer slots with 0 (guarded by `valid` mask).
                        filled = pa.compute.fill_null(col, 0).to_numpy(zero_copy_only=False)
                        arr = np.ascontiguousarray(filled)
                        numeric[name] = _NumericColumn(values=arr, valid=valid)
                    else:
                        arr = col.to_numpy(zero_copy_only=True)
                        if not arr.flags.c_contiguous:
                            arr = np.ascontiguousarray(arr)
                        numeric[name] = _NumericColumn(values=arr, valid=None)

        unit_lookup: dict[str, int] = {}
        if build_unit_lookup and "unit_id" in combined.schema.names and n_rows <= 500_000:
            uid_list = combined.column("unit_id").to_pylist()
            unit_lookup = {str(u): i for i, u in enumerate(uid_list)}

        return cls(
            table=combined,
            n_rows=n_rows,
            numeric=numeric,
            categories=categories,
            unit_id_to_row=unit_lookup,
            source_path=source_path,
            metadata=metadata or {},
        )

    def lookup(self, unit_id: str) -> int:
        if unit_id in self.unit_id_to_row:
            return self.unit_id_to_row[unit_id]
        if not self.unit_id_to_row and "unit_id" in self.table.column_names:
            row = pc.index(self.table["unit_id"], unit_id).as_py()
            if row >= 0:
                return row
        raise KeyError(f"unit_id がありません: {unit_id}。search() で候補を確認してください")

    def save_ipc(self, path: Path) -> Path:
        """Persist table as Arrow IPC file (uncompressed for fastest mmap reload)."""
        path.parent.mkdir(parents=True, exist_ok=True)
        # Replace instead of truncating: readers may still mmap the old file.
        info = json.dumps(self.metadata, ensure_ascii=False).encode()
        table = self.table.replace_schema_metadata({b"machi": info})
        with (
            NamedTemporaryFile(dir=path.parent, delete=False) as tmp,
            pa_ipc.new_file(tmp, table.schema) as writer,
        ):
            writer.write_table(table)
        staging = Path(tmp.name)
        meta_path = path.with_suffix(path.suffix + ".meta.json")
        with NamedTemporaryFile(dir=path.parent, delete=False, mode="w", encoding="utf8") as side:
            json.dump({**self.metadata, "_sha256": _digest(staging)}, side, ensure_ascii=False)
        staging.replace(path)
        Path(side.name).replace(meta_path)
        return path

    @classmethod
    def load_ipc(
        cls,
        path: Path,
        *,
        index_cols: tuple[str, ...] | None = None,
        category_cols: tuple[str, ...] = DEFAULT_CATEGORY_COLS,
        build_unit_lookup: bool = True,
    ) -> ColumnarIndex:
        """Load cached Arrow IPC file via memory mapping (`pa.memory_map`)."""
        meta_path = path.with_suffix(path.suffix + ".meta.json")
        metadata = json.loads(meta_path.read_text(encoding="utf8")) if meta_path.exists() else {}
        checksum = metadata.pop("_sha256", None)
        if checksum and checksum != _digest(path):
            raise ValueError("Arrowキャッシュ破損。再構築してください")
        with pa.memory_map(str(path), "r") as source:
            table = pa_ipc.open_file(source).read_all()
        embedded = (table.schema.metadata or {}).get(b"machi")
        if embedded is not None and (not checksum or json.loads(embedded) != metadata):
            raise ValueError("Arrowと出典メタデータが一致しません")
        return cls.from_arrow(
            table,
            index_cols=index_cols,
            category_cols=category_cols,
            metadata=metadata,
            source_path=path,
            build_unit_lookup=build_unit_lookup,
        )

    def evaluate_mask(self, filters: list[tuple[str, str, Any]]) -> np.ndarray:
        """Evaluate list of `(column, op, value)` filters into a single bool mask."""
        mask = np.ones(self.n_rows, dtype=bool)
        if not filters:
            return mask

        tmp = np.empty(self.n_rows, dtype=bool)
        for col_name, op, value in filters:
            if col_name in self.categories:
                cat = self.categories[col_name]
                if op == "==":
                    code = cat.vocab.get(str(value), -999999)
                    if code == -999999:
                        mask.fill(False)
                        return mask
                    np.equal(cat.codes, code, out=tmp)
                    mask &= tmp
                elif op == "!=":
                    mask &= cat.codes >= 0
                    code = cat.vocab.get(str(value), -999999)
                    if code != -999999:
                        np.not_equal(cat.codes, code, out=tmp)
                        mask &= tmp
                elif op == "in":
                    codes = [cat.vocab[str(v)] for v in value if str(v) in cat.vocab]
                    if not codes:
                        mask.fill(False)
                        return mask
                    if len(codes) == 1:
                        np.equal(cat.codes, codes[0], out=tmp)
                    else:
                        sub = np.zeros(self.n_rows, dtype=bool)
                        for c in codes:
                            np.equal(cat.codes, c, out=tmp)
                            sub |= tmp
                        mask &= sub
                        continue
                    mask &= tmp
                else:
                    raise ValueError(f"Unsupported category op: {op}")
            elif col_name in self.numeric:
                ncol = self.numeric[col_name]
                vals = ncol.values
                if op == "in":
                    tmp[:] = np.isin(vals, value)
                elif op == ">=":
                    np.greater_equal(vals, value, out=tmp)
                elif op == ">":
                    np.greater(vals, value, out=tmp)
                elif op == "<=":
                    np.less_equal(vals, value, out=tmp)
                elif op == "<":
                    np.less(vals, value, out=tmp)
                elif op == "==":
                    np.equal(vals, value, out=tmp)
                elif op == "!=":
                    np.not_equal(vals, value, out=tmp)
                else:
                    raise ValueError(f"Unsupported numeric op: {op}")
                if ncol.valid is not None:
                    tmp &= ncol.valid
                mask &= tmp
            else:
                raise KeyError(f"Unknown indexed column: {col_name}")

            if not mask.any():
                return mask

        return mask

    def top_k_indices(
        self,
        mask: np.ndarray,
        *,
        sort_col: str | None = None,
        descending: bool = True,
        limit: int | None = None,
    ) -> tuple[int, np.ndarray]:
        """Return `(total_matches, selected_row_indices)` using argpartition for Top-K."""
        if limit is not None and limit < 0:
            raise ValueError("limit は0以上です")
        cand = np.flatnonzero(mask)
        total = int(cand.size)
        if total == 0 or sort_col is None or limit == 0:
            if limit is not None and total > limit:
                return total, cand[:limit]
            return total, cand

        ncol = self.numeric.get(sort_col)
        if ncol is None:
            # Fallback to Arrow/Polars for non-numeric sort columns.
            sub = self.table[sort_col].take(cand)
            order = pc.sort_indices(
                sub,
                sort_keys=[("", "descending" if descending else "ascending")],
            ).to_numpy()
            return total, cand[order[:limit]]
        missing = np.empty(0, dtype=np.intp)
        if ncol.valid is not None:
            valid = ncol.valid[cand]
            missing, cand = cand[~valid], cand[valid]
        vals = ncol.values[cand]
        # Integer complement reverses order even for unsigned values and INT_MIN.
        key = (~vals if vals.dtype.kind in "iu" else -vals) if descending else vals
        if limit is not None and limit < len(key):
            threshold = np.partition(key, limit - 1)[limit - 1]
            better = np.flatnonzero(key < threshold)
            ties = np.flatnonzero(key == threshold)[: limit - len(better)]
            return total, cand[
                np.concatenate([better[np.argsort(key[better], kind="stable")], ties])
            ]
        ordered = cand[np.argsort(key, kind="stable")]
        return total, np.concatenate([ordered, missing])[:limit]
