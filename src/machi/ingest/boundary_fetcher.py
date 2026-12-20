"""e-Stat GIS small-area boundary shapefile fetcher.

Gracefully handles unpublished datasets (such as 2025 boundaries as of Dec 2026)
by returning a structured unavailable result instead of halting the pipeline.
"""

from __future__ import annotations

import hashlib
import json
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

ESTAT_GIS_DOWNLOAD_URL = "https://www.e-stat.go.jp/gis/statmap-search/data"


@dataclass(frozen=True)
class BoundaryFetchResult:
    """Result of attempting to fetch a municipality's small-area boundary ZIP."""

    year: int
    city_code: str
    available: bool
    local_path: Path | None
    source_url: str
    status_code: int | None
    sha256: str | None = None
    size_bytes: int = 0
    reason: str = ""
    from_cache: bool = False
    checked_at: str = ""


def _boundary_url(year: int, city_code: str) -> str:
    survey_id = f"A00200521{year}"
    return (
        f"{ESTAT_GIS_DOWNLOAD_URL}?dlserveyId={survey_id}"
        f"&code={city_code}&coordSys=1&format=shape&downloadType=5"
    )


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def fetch_boundary_zip(
    year: int,
    city_code: str,
    raw_dir: Path,
    *,
    timeout_s: float = 30.0,
    user_agent: str = "machi/0.1",
    force_download: bool = False,
) -> BoundaryFetchResult:
    """Fetch small-area boundary ZIP from e-Stat GIS.

    Never raises on HTTP 404 (unpublished boundary data); records status explicitly.
    """
    city_code = city_code.zfill(5)
    url = _boundary_url(year, city_code)
    target_dir = raw_dir / "boundaries" / str(year)
    target_dir.mkdir(parents=True, exist_ok=True)
    zip_path = target_dir / f"A00200521{year}DDSWC{city_code}.zip"
    meta_path = target_dir / f"{city_code}.meta.json"
    now_iso = datetime.now(timezone.utc).isoformat()

    meta = json.loads(meta_path.read_text()) if meta_path.exists() and not force_download else {}
    if zip_path.exists() and not force_download and meta.get("available"):
        if meta.get("sha256") != _sha256_file(zip_path) or not zipfile.is_zipfile(zip_path):
            raise ValueError("境界キャッシュ破損。force_download=True で再取得してください")
        sha = _sha256_file(zip_path)
        return BoundaryFetchResult(
            year=year,
            city_code=city_code,
            available=True,
            local_path=zip_path,
            source_url=url,
            status_code=200,
            sha256=sha,
            size_bytes=zip_path.stat().st_size,
            reason="cached",
            from_cache=True,
            checked_at=now_iso,
        )

    if meta_path.exists() and not force_download:
        cached_meta = json.loads(meta_path.read_text(encoding="utf-8"))
        if (
            cached_meta.get("status_code") == 404
            and 0
            <= (
                datetime.now(timezone.utc) - datetime.fromisoformat(cached_meta["checked_at"])
            ).total_seconds()
            < 86400
        ):
            return BoundaryFetchResult(
                year=year,
                city_code=city_code,
                available=False,
                local_path=None,
                source_url=url,
                status_code=cached_meta.get("status_code"),
                reason=cached_meta.get("reason", "cached_unavailable"),
                from_cache=True,
                checked_at=cached_meta.get("checked_at", now_iso),
            )

    req = urllib.request.Request(url, headers={"User-Agent": user_agent})
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            status = getattr(resp, "status", 200)
            tmp_path = zip_path.with_suffix(".zip.part")
            with tmp_path.open("wb") as out:
                while True:
                    chunk = resp.read(1 << 16)
                    if not chunk:
                        break
                    out.write(chunk)
            with zipfile.ZipFile(tmp_path) as archive:
                if archive.testzip() or not any(
                    x.lower().endswith(".shp") for x in archive.namelist()
                ):
                    raise ValueError("境界 ZIP が破損しています")
            tmp_path.replace(zip_path)
        sha = _sha256_file(zip_path)
        size = zip_path.stat().st_size
        meta = {
            "year": year,
            "city_code": city_code,
            "available": True,
            "status_code": status,
            "source_url": url,
            "sha256": sha,
            "size_bytes": size,
            "checked_at": now_iso,
            "reason": "downloaded",
        }
        meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        return BoundaryFetchResult(
            year=year,
            city_code=city_code,
            available=True,
            local_path=zip_path,
            source_url=url,
            status_code=status,
            sha256=sha,
            size_bytes=size,
            reason="downloaded",
            from_cache=False,
            checked_at=now_iso,
        )
    except urllib.error.HTTPError as exc:
        reason = (
            f"boundary_unavailable_http_{exc.code}" if exc.code == 404 else f"http_error_{exc.code}"
        )
        meta = {
            "year": year,
            "city_code": city_code,
            "available": False,
            "status_code": exc.code,
            "source_url": url,
            "checked_at": now_iso,
            "reason": reason,
        }
        meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        return BoundaryFetchResult(
            year=year,
            city_code=city_code,
            available=False,
            local_path=None,
            source_url=url,
            status_code=exc.code,
            reason=reason,
            from_cache=False,
            checked_at=now_iso,
        )
    except urllib.error.URLError as exc:
        reason = f"network_error: {exc.reason}"
        return BoundaryFetchResult(
            year=year,
            city_code=city_code,
            available=False,
            local_path=None,
            source_url=url,
            status_code=None,
            reason=reason,
            from_cache=False,
            checked_at=now_iso,
        )
