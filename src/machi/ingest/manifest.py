"""External data manifest loader with SHA-256 verification and revision safety.

Never embeds URLs or hashes inside analysis scripts. If an existing verified
file or a newly fetched file diverges from the manifest SHA-256, it is NEVER
overwritten; instead, a revision file is saved separately and a
`ManifestRevisionError` is raised so analysts can inspect the change explicitly.
"""

from __future__ import annotations

import hashlib
import json
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any


class ManifestRevisionError(RuntimeError):
    """Raised when a local or remote file differs from its manifest SHA-256 digest."""


@dataclass(frozen=True)
class ManifestEntry:
    """Single tracked dataset asset entry."""

    entry_id: str
    url: str
    local_path: Path
    sha256: str
    size_bytes: int
    metadata: dict[str, Any]


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_manifest(manifest_path: str | Path) -> dict[str, ManifestEntry]:
    """Load an external JSON data manifest into typed `ManifestEntry` objects."""
    mp = Path(manifest_path)
    raw = json.loads(mp.read_text(encoding="utf-8"))
    out: dict[str, ManifestEntry] = {}
    for eid, info in raw.get("files", {}).items():
        out[eid] = ManifestEntry(
            entry_id=eid,
            url=str(info["url"]),
            local_path=Path(info["local_path"]),
            sha256=str(info["sha256"]),
            size_bytes=int(info.get("size_bytes", 0)),
            metadata={k: v for k, v in info.items() if k not in ("url", "local_path", "sha256")},
        )
    return out


def ensure_manifest_file(
    entry: ManifestEntry,
    *,
    base_dir: Path | None = None,
    allow_download: bool = True,
    timeout_s: float = 60.0,
    user_agent: str = "machi-stats-client/0.1",
) -> Path:
    """Verify local asset against manifest SHA-256, downloading only if missing.

    On digest mismatch, raises `ManifestRevisionError` without overwriting the
    existing verified file. Newly downloaded revisions are stored with a
    `.revised.<sha8>` suffix for safe manual inspection.
    """
    target = (base_dir / entry.local_path) if base_dir is not None else entry.local_path
    if target.exists():
        actual = _sha256_file(target)
        if actual != entry.sha256:
            raise ManifestRevisionError(
                f"Manifest SHA-256 mismatch for '{entry.entry_id}' at {target}: "
                f"expected {entry.sha256[:12]}..., got {actual[:12]}.... "
                "Existing file was NOT overwritten."
            )
        return target

    if not allow_download:
        raise FileNotFoundError(
            f"Missing asset '{entry.entry_id}' at {target}. "
            f"Download enabled mode or manual fetch from: {entry.url}"
        )

    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".part")
    req = urllib.request.Request(entry.url, headers={"User-Agent": user_agent})
    with urllib.request.urlopen(req, timeout=timeout_s) as resp, tmp.open("wb") as out:
        while True:
            chunk = resp.read(1 << 16)
            if not chunk:
                break
            out.write(chunk)

    actual = _sha256_file(tmp)
    if actual != entry.sha256:
        rev_path = target.with_name(f"{target.stem}.revised.{actual[:8]}{target.suffix}")
        tmp.replace(rev_path)
        raise ManifestRevisionError(
            f"Remote file revised for '{entry.entry_id}': expected {entry.sha256[:12]}..., "
            f"got {actual[:12]}.... Saved separately to {rev_path} without overwriting."
        )
    tmp.replace(target)
    return target
