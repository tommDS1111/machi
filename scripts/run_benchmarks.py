"""Isolated synthetic benchmarks. Ties use input order for every engine."""

import json
import resource
import subprocess
import sys
from pathlib import Path
from time import perf_counter

import numpy as np
import polars as pl
import pyarrow as pa

PREFS = ["北海道", "東京都", "大阪府", "神奈川県", "愛知県", "福岡県", "京都府", "兵庫県"]
STATUSES = ["standalone", "standalone", "standalone", "merged", "uncomparable"]
VERDICTS = ["increase", "decrease", "indeterminate"]


def generate_synthetic_arrow(n_rows: int, path: Path, seed: int = 42) -> Path:
    """Generate realistic synthetic census comparison dataset and save as Arrow IPC."""
    rng = np.random.default_rng(seed)
    unit_id = [f"S{i:07d}" for i in range(n_rows)]
    pref_idx = rng.integers(0, len(PREFS), size=n_rows)
    pref_arr = np.array(PREFS, dtype=object)[pref_idx].tolist()
    stat_idx = rng.integers(0, len(STATUSES), size=n_rows)
    stat_arr = np.array(STATUSES, dtype=object)[stat_idx].tolist()
    verd_idx = rng.integers(0, len(VERDICTS), size=n_rows)
    verd_arr = np.array(VERDICTS, dtype=object)[verd_idx].tolist()

    pop_2020 = rng.integers(100, 6000, size=n_rows, dtype=np.int32)
    elderly_rate = rng.uniform(0.10, 0.55, size=n_rows).astype(np.float64)
    detached_ratio = rng.uniform(0.05, 0.98, size=n_rows).astype(np.float64)
    child_delta = rng.integers(-120, 180, size=n_rows, dtype=np.int32)
    adult_delta = rng.integers(-200, 260, size=n_rows, dtype=np.int32)
    apartment_delta = rng.integers(-40, 160, size=n_rows, dtype=np.int32)
    pop_0_9_2020 = rng.integers(10, 500, size=n_rows, dtype=np.int32)
    child_growth_rate = child_delta.astype(np.float64) / pop_0_9_2020.astype(np.float64)
    elderly_rate_pt = rng.uniform(-6.0, 6.0, size=n_rows).astype(np.float64)

    df = pl.DataFrame(
        {
            "unit_id": unit_id,
            "pref_name": pref_arr,
            "stat_status": stat_arr,
            "child_verdict": verd_arr,
            "pop_total_2020": pop_2020,
            "elderly_rate_2020": elderly_rate,
            "detached_house_ratio_2020": detached_ratio,
            "child_delta": child_delta,
            "adult_delta": adult_delta,
            "apartment_delta": apartment_delta,
            "child_growth_rate": child_growth_rate,
            "elderly_rate_pt": elderly_rate_pt,
        }
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    df.write_ipc(path, compression="uncompressed")
    return path


ROOT = Path("data/cache/bench")
ENGINES = ["machi", "numpy", "polars", "pandas-opt", "pandas"]
BASE = [
    ("elderly_rate_2020", ">=", 0.30),
    ("detached_house_ratio_2020", ">=", 0.65),
    ("child_delta", ">=", 10),
    ("adult_delta", ">=", 1),
    ("apartment_delta", "<=", 10),
    ("stat_status", "==", "standalone"),
]
CASES = [
    ("A", BASE, "child_delta"),
    ("B", [("pref_name", "==", "東京都"), ("child_delta", ">=", 165)], "adult_delta"),
    ("C", [("adult_delta", ">=", 0)], "elderly_rate_pt"),
]
OPS = {">=": np.greater_equal, "<=": np.less_equal, "==": np.equal}


def ms(start):
    return round((perf_counter() - start) * 1000, 3)


def peak():
    return round(
        resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        / (1048576 if sys.platform == "darwin" else 1024),
        1,
    )


def worker(path, engine, reps):

    from machi.engine.index import ColumnarIndex

    def load():
        with pa.memory_map(str(path)) as src:
            table = pa.ipc.open_file(src).read_all()
        # Normalize Arrow string_view for all engines before measuring index work.
        return pa.table(
            {
                f.name: table[f.name].cast(pa.large_string())
                if str(f.type) == "string_view"
                else table[f.name]
                for f in table.schema
            }
        )

    t = perf_counter()
    table = load()
    if engine.startswith("pandas"):
        df = table.to_pandas()
    if engine == "polars":
        df = pl.from_arrow(table)
    read = ms(t)
    t = perf_counter()
    if engine == "machi":
        idx = ColumnarIndex.from_arrow(table, build_unit_lookup=False)
    if engine == "numpy":
        cols = {
            k: table[k].combine_chunks().to_numpy(zero_copy_only=False)
            for k in [
                "child_delta",
                "adult_delta",
                "apartment_delta",
                "elderly_rate_2020",
                "detached_house_ratio_2020",
                "elderly_rate_pt",
            ]
        }
        cats = {
            k: table[k].combine_chunks().dictionary_encode() for k in ["stat_status", "pref_name"]
        }
        vocab = {k: v.dictionary.to_pylist() for k, v in cats.items()}
        cols.update({k: v.indices.to_numpy() for k, v in cats.items()})
    if engine == "pandas-opt":
        for col in ("stat_status", "pref_name", "child_verdict"):
            df[col] = df[col].astype("category")
    prep = ms(t)

    def query(conditions, sort, frame):
        if engine == "machi":
            total, pos = idx.top_k_indices(idx.evaluate_mask(conditions), sort_col=sort, limit=50)
        elif engine == "numpy":
            mask = np.ones(len(table), dtype=bool)
            for k, op, v in conditions:
                mask &= OPS[op](cols[k], vocab[k].index(v) if k in vocab else v)
            found = np.flatnonzero(mask)
            total = len(found)
            val = cols[sort][found]
            if total > 50:
                threshold = np.partition(val, -50)[-50]
                good = np.flatnonzero(val > threshold)
                keep = np.r_[good, np.flatnonzero(val == threshold)[: 50 - len(good)]]
                found = found[keep]
            pos = found[np.argsort(-cols[sort][found], kind="stable")][:50]
        elif engine == "polars":
            expr = pl.all_horizontal(
                [
                    {"==": pl.col(k) == v, ">=": pl.col(k) >= v, "<=": pl.col(k) <= v}[op]
                    for k, op, v in conditions
                ]
            )
            sub = df.select(sort).with_row_index("i").filter(df.select(expr).to_series())
            total = len(sub)
            pos = (
                sub.top_k(50, by=[sort, "i"], reverse=[False, True])
                .sort([sort, "i"], descending=[True, False])["i"]
                .to_numpy()
            )
        else:
            mask = True
            for k, op, v in conditions:
                mask = mask & OPS[op](df[k], v)
            sub = df.loc[mask, sort]
            total = len(sub)
            pos = (
                sub.nlargest(50, keep="first")
                if engine == "pandas-opt"
                else sub.sort_values(ascending=False, kind="stable").head(50)
            ).index.to_numpy()
        if frame:
            result = (
                df.iloc[pos]
                if engine.startswith("pandas")
                else df[pos]
                if engine == "polars"
                else pl.from_arrow(table.take(pos))
            )
            return total, list(result["unit_id"]), result
        return total, table["unit_id"].take(pos).to_pylist(), None

    results = []
    for label, conditions, sort in CASES:
        t = perf_counter()
        total, ids, _ = query(conditions, sort, False)
        first = ms(t)
        times = []
        for frame in (False, True):
            measurements = []
            for _ in range(reps):
                t = perf_counter()
                actual, selected, out = query(conditions, sort, frame)
                measurements.append(ms(t))
                assert (actual, selected) == (total, ids)
            times.append(np.round(np.percentile(measurements, [50, 95, 99]), 3).tolist())
        results.append(dict(label=label, total=total, ids=ids, first=first, times=times))
    rss = peak()
    from machi.export.tabular import export_csv, export_excel

    if engine.startswith("pandas"):
        out = pl.from_pandas(out)
    io = []
    for fx, ext in [(export_csv, "csv"), (export_excel, "xlsx")]:
        vals = []
        for _ in range(5):
            t = perf_counter()
            fx(out, ROOT / f"top50.{ext}")
            vals.append(ms(t))
        io.append(round(float(np.median(vals)), 3))
    t = perf_counter()
    warm = load()
    if engine.startswith("pandas"):
        warm = warm.to_pandas()
    if engine == "polars":
        warm = pl.from_arrow(warm)
    return dict(
        engine=engine,
        read=read,
        reload=ms(t),
        prep=prep,
        rss=rss,
        io=io,
        peak=peak(),
        results=results,
    )


def main():
    all_data = {}
    for n in [300000, 1000000, 3000000]:
        path = generate_synthetic_arrow(n, ROOT / f"fair{n}.arrow")
        group = []
        for engine in ENGINES:
            data = json.loads(
                subprocess.check_output([sys.executable, __file__, str(path), engine, "100"])
            )
            if group:
                for a, b in zip(group[0]["results"], data["results"], strict=True):
                    assert (a["total"], a["ids"]) == (b["total"], b["ids"])
            group.append(data)
            print(n, engine, data["rss"], data["results"][0]["times"], flush=True)
        all_data[n] = group
        Path("data/processed").mkdir(parents=True, exist_ok=True)
        Path("data/processed/fair.json").write_text(json.dumps(all_data, indent=2))


if __name__ == "__main__":
    if len(sys.argv) > 1:
        print(json.dumps(worker(Path(sys.argv[1]), sys.argv[2], int(sys.argv[3]))))
    else:
        main()
