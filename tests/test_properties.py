"""Reference properties for stable search and deterministic intervals."""

import polars as pl
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from machi import Machi, SensitivityPolicy
from machi.compare.engine import _sensitivity_exprs


@given(
    st.lists(st.one_of(st.none(), st.integers(-8, 8)), min_size=1, max_size=130),
    st.integers(0, 100),
    st.booleans(),
)
@settings(deadline=None, max_examples=150)
def test_top_matches_stable_python(values, k, desc):
    frame = pl.DataFrame({"id": range(len(values)), "v": pl.Series(values, dtype=pl.Int64)})
    expected = sorted(
        range(len(values)),
        key=lambda i: (values[i] is None, (-1 if desc else 1) * (values[i] or 0)),
    )[:k]
    result = Machi.from_dataframe(frame).compare().sort("v", descending=desc).head(k)
    assert result["id"].to_list() == expected


@given(st.integers(0, 10**10), st.integers(0, 10**10), st.integers(0, 10), st.integers(0, 10))
@settings(deadline=None)
def test_all_possible_allocations(b, t, u, v):
    actual = (
        pl.DataFrame(dict(b=[b], t=[t], u=[u], v=[v]))
        .select(_sensitivity_exprs("x", "b", "t", "u", "v", SensitivityPolicy()))
        .row(0)
    )
    deltas = [(t + j) - (b + i) for i in range(u + 1) for j in range(v + 1)]
    verdict = (
        "increase"
        if min(deltas) > 0
        else "decrease"
        if max(deltas) < 0
        else "unchanged"
        if set(deltas) == {0}
        else "indeterminate"
    )
    assert actual == (min(deltas), max(deltas), verdict)


def test_predicates_exclude_nulls_and_nonfinite():
    q = Machi.from_dataframe(
        pl.DataFrame(
            {
                "x": [None, 0.0, 1.0, float("nan"), float("inf")],
                "city_code": [None, "01101", "01102", "01101", "01103"],
            }
        )
    ).compare()
    assert q.filter(("x", "!=", 0)).count() == 1
    assert q.filter(("city_code", "!=", "01101")).count() == 2
    assert q.filter(x_in=[0.0, 1.0]).count() == 2
    assert q.filter(x_min=0, x_max=1).count() == 2
    assert q.filter(x=1.0).count() == 1
    assert q.filter(("x", ">", 0), ("x", "<", 1)).summary()["matched_rows"] == 0
    assert q.filter(city_code_in=[]).to_polars().is_empty()
    assert q.sort("city_code").head(1)["city_code"][0] == "01103"
    for col in ("x", "city_code"):
        with pytest.raises(ValueError):
            q.filter((col, "unknown", 3)).count()
