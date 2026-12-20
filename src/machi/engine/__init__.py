"""High-speed columnar search engine."""

from machi.engine.index import DEFAULT_CATEGORY_COLS, ColumnarIndex
from machi.engine.query import FILTER_ALIASES, ComparisonResult

__all__ = [
    "DEFAULT_CATEGORY_COLS",
    "FILTER_ALIASES",
    "ColumnarIndex",
    "ComparisonResult",
]
