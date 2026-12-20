"""e-Stat CSV fetcher with SHA-256 verification and provenance manifest."""

from __future__ import annotations

import hashlib
import json
import urllib.request
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

from machi.ingest.estat_catalog import EstatTableEntry


@dataclass(frozen=True)
class FetchedFile:
    """Metadata of a downloaded raw statistical CSV file."""

    entry: EstatTableEntry
    local_path: Path
    sha256: str
    size_bytes: int
    fetched_at: str
    from_cache: bool


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def fetch_table_csv(
    entry: EstatTableEntry,
    raw_dir: Path,
    *,
    timeout_s: float = 60.0,
    user_agent: str = "machi/0.1",
    force_download: bool = False,
) -> FetchedFile:
    """Download an e-Stat CSV table into raw_dir with SHA-256 manifest caching."""
    target_dir = raw_dir / "estat" / str(entry.year) / entry.pref_code
    target_dir.mkdir(parents=True, exist_ok=True)
    csv_path = target_dir / f"{entry.table_key}_t{entry.table_number}_{entry.stat_inf_id}.csv"
    manifest_path = target_dir / "manifest.json"

    manifest: dict[str, dict] = {}
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    if csv_path.exists() and not force_download:
        cached = manifest.get(entry.table_key)
        sha = _sha256_file(csv_path)
        if cached and cached.get("sha256") == sha and cached.get("entry") == asdict(entry):
            return FetchedFile(
                entry=entry,
                local_path=csv_path,
                sha256=sha,
                size_bytes=csv_path.stat().st_size,
                fetched_at=cached.get("fetched_at", ""),
                from_cache=True,
            )

    req = urllib.request.Request(entry.download_url, headers={"User-Agent": user_agent})
    tmp_path = csv_path.with_suffix(".csv.part")
    with urllib.request.urlopen(req, timeout=timeout_s) as resp, tmp_path.open("wb") as out:
        while True:
            chunk = resp.read(1 << 16)
            if not chunk:
                break
            out.write(chunk)
    with tmp_path.open(encoding="cp932") as f:
        header = "".join(f.readline() for _ in range(12))
    if "市区町村コード" not in header or ("不詳補完" in header) == entry.is_raw:
        raise ValueError("CSVの形式または原数値区分が不正です")
    tmp_path.replace(csv_path)

    sha = _sha256_file(csv_path)
    size = csv_path.stat().st_size
    fetched_at = datetime.now(timezone.utc).isoformat()

    manifest[entry.table_key] = {
        "stat_inf_id": entry.stat_inf_id,
        "download_url": entry.download_url,
        "source_page_url": entry.source_page_url,
        "title": entry.title,
        "survey_date": entry.survey_date,
        "published_date": entry.published_date,
        "sha256": sha,
        "size_bytes": size,
        "fetched_at": fetched_at,
        "filename": csv_path.name,
        "entry": asdict(entry),
    }
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    return FetchedFile(
        entry=entry,
        local_path=csv_path,
        sha256=sha,
        size_bytes=size,
        fetched_at=fetched_at,
        from_cache=False,
    )
