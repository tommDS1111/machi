"""e-Stat data ingestion layer."""

from machi.ingest.boundary_fetcher import BoundaryFetchResult, fetch_boundary_zip
from machi.ingest.estat_catalog import EstatTableEntry, resolve_prefecture_tables
from machi.ingest.estat_fetcher import FetchedFile, fetch_table_csv

__all__ = [
    "BoundaryFetchResult",
    "EstatTableEntry",
    "FetchedFile",
    "fetch_boundary_zip",
    "fetch_table_csv",
    "resolve_prefecture_tables",
]
