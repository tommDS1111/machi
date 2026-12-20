"""Performance smoke test on 100,000 synthetic rows with correctness assertion."""

from __future__ import annotations

import time

import numpy as np
import polars as pl

from machi import Machi


def test_100k_query_speed_and_exactness() -> None:
    n = 100_000
    rng = np.random.default_rng(7)
    child_delta = rng.integers(-50, 100, size=n, dtype=np.int32)
    elderly_rate = rng.uniform(0.1, 0.5, size=n).astype(np.float64)
    detached_ratio = rng.uniform(0.1, 0.95, size=n).astype(np.float64)
    stat_status = np.where(rng.random(n) < 0.9, "standalone", "uncomparable").tolist()

    df = pl.DataFrame(
        {
            "unit_id": [f"T{i:06d}" for i in range(n)],
            "stat_status": stat_status,
            "child_delta": child_delta,
            "elderly_rate_2020": elderly_rate,
            "detached_house_ratio_2020": detached_ratio,
        }
    )
    db = Machi.from_dataframe(df, build_unit_lookup=False)

    res = (
        db.compare(2020, 2025, include_uncomparable=True)
        .filter(
            stat_status="standalone",
            elderly_rate_2020_min=0.30,
            detached_house_ratio_min=0.70,
            child_delta_min=10,
        )
        .sort("child_delta", descending=True)
        .limit(50)
    )

    # Warmup + timed execution.
    _ = res.to_arrow()
    t0 = time.perf_counter()
    mask = res.index.evaluate_mask(list(res.filters))
    total, idx = res.index.top_k_indices(mask, sort_col="child_delta", descending=True, limit=50)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    # Compare against Polars ground truth.
    truth = df.filter(
        (pl.col("stat_status") == "standalone")
        & (pl.col("elderly_rate_2020") >= 0.30)
        & (pl.col("detached_house_ratio_2020") >= 0.70)
        & (pl.col("child_delta") >= 10)
    )
    assert total == len(truth)
    assert int(res.index.numeric["child_delta"].values[idx].sum()) == int(
        truth.sort("child_delta", descending=True).head(50)["child_delta"].sum()
    )
    assert (
        res.to_polars()["unit_id"].to_list()
        == truth.sort(["child_delta", "unit_id"], descending=[True, False])
        .head(50)["unit_id"]
        .to_list()
    )
    assert elapsed_ms < 20.0, f"100k query too slow: {elapsed_ms:.2f}ms"
