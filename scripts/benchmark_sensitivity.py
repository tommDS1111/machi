"""Compare working tree to local Phase 2.5 code in isolated processes."""

import resource
import subprocess
import sys
import time
import types

import numpy as np
import polars as pl

from machi.compare import robustness


def run(version):
    module = robustness
    if version == "8b53403":
        module = types.ModuleType("previous")
        sys.modules[module.__name__] = module
        exec(
            subprocess.check_output(["git", "show", "8b53403:src/machi/compare/robustness.py"]),
            module.__dict__,
        )
    rng = np.random.default_rng(42)
    df = pl.DataFrame(
        {
            k: rng.integers(-100 if k == "child_delta" else 0, 200, 1000000)
            for k in ["child_delta", "pop_age_unknown_2020", "pop_age_unknown_2025"]
        }
    )
    times = []
    for _ in range(12):
        start = time.perf_counter()
        module.compute_sensitivity(df, unknown_share_max=0.05)
        times.append(1000 * (time.perf_counter() - start))
    print(
        version,
        "median ms",
        np.median(times[2:]),
        "peak MiB",
        resource.getrusage(0).ru_maxrss / (1048576 if sys.platform == "darwin" else 1024),
    )


if __name__ == "__main__":
    if len(sys.argv) > 1:
        run(sys.argv[1])
    else:
        for version in ("8b53403", "current"):
            subprocess.run([sys.executable, __file__, version], check=True)
