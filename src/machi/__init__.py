"""machi: Fast, reliable Python library for Japanese small-area official statistics."""

from machi.api import Machi
from machi.config import (
    PHASE0_MUNICIPALITIES,
    BoundaryPolicy,
    MachiConfig,
    SensitivityPolicy,
)
from machi.engine.query import ComparisonResult

__version__ = "0.3.0"

__all__ = [
    "BoundaryPolicy",
    "ComparisonResult",
    "Machi",
    "MachiConfig",
    "PHASE0_MUNICIPALITIES",
    "SensitivityPolicy",
    "__version__",
]
