"""Statistical comparison engine and provenance metadata."""

from machi.compare.engine import ComparisonBuildResult, build_comparison_table
from machi.compare.provenance import ProvenanceBundle, SourceTableRef
from machi.compare.robustness import (
    AnalysisTable,
    compute_robustness,
    compute_sensitivity,
    compute_sensitivity_curve,
)

__all__ = [
    "AnalysisTable",
    "ComparisonBuildResult",
    "ProvenanceBundle",
    "SourceTableRef",
    "build_comparison_table",
    "compute_robustness",
    "compute_sensitivity",
    "compute_sensitivity_curve",
]
