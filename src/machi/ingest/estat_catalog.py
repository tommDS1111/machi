"""e-Stat catalog resolver for 2020 and 2025 Census small-area tables.

Automatically resolves `statInfId` and direct CSV download URLs from e-Stat
catalog HTML without requiring an API key, with local JSON caching.
"""

from __future__ import annotations

import json
import re
import urllib.request
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

from machi.config import PREF_CODE_TO_NAME

ESTAT_BASE_URL = "https://www.e-stat.go.jp"

# Known root URLs for Census small-area raw tables (人口等基本集計・原数値).
# Resolved against e-Stat catalog on 2026-12-19; refreshed dynamically on cache miss.
CENSUS_SMALL_AREA_ROOTS: dict[int, dict[str, str]] = {
    2020: {
        "tstat": "000001136464",
        "tclass1": "000001136472",
        "pref_param": "tclass2",
        "label": "令和2年国勢調査 小地域集計（人口等基本集計・原数値）",
        "survey_date": "2020-10",
    },
    2025: {
        "tstat": "000001230925",
        "tclass1": "000001230926",
        "tclass2": "000001250569",
        "pref_param": "tclass3",
        "label": "令和7年国勢調査 小地域集計（人口等基本集計・原数値）",
        "survey_date": "2025-10",
    },
}

# Canonical table identifiers requested by machi.
# "age" -> 第3表 男女、年齢（5歳階級）別人口…町丁・字等
# "housing" -> 第8-1表 住宅の建て方別一般世帯数－町丁・字等
TABLE_PATTERNS: dict[str, tuple[str, ...]] = {
    "age": ("表番号 3 ", "第3表", "年齢（5歳階級）別人口"),
    "housing": ("表番号 8-1 ", "第8-1表", "住宅の建て方別一般世帯数"),
}


@dataclass(frozen=True)
class EstatTableEntry:
    """Resolved e-Stat small-area CSV table entry."""

    year: int
    pref_code: str
    pref_name: str
    table_key: str
    table_number: str
    title: str
    stat_inf_id: str
    download_url: str
    source_page_url: str
    survey_date: str
    published_date: str
    is_raw: bool = True


def _fetch_html(url: str, timeout_s: float = 30.0, user_agent: str = "machi/0.1") -> str:
    req = urllib.request.Request(url, headers={"User-Agent": user_agent})
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        return resp.read().decode("utf-8", errors="replace")


def _root_list_url(year: int) -> str:
    cfg = CENSUS_SMALL_AREA_ROOTS[year]
    if year == 2020:
        return f"{ESTAT_BASE_URL}/stat-search/files?page=1&toukei=00200521&tstat={cfg['tstat']}&cycle=0&tclass1={cfg['tclass1']}"
    if year == 2025:
        return (
            f"{ESTAT_BASE_URL}/stat-search/files?page=1&toukei=00200521"
            f"&tstat={cfg['tstat']}&cycle=0&tclass1={cfg['tclass1']}&tclass2={cfg['tclass2']}"
        )
    raise ValueError(
        f"Unsupported census year: {year}. Supported: {sorted(CENSUS_SMALL_AREA_ROOTS)}"
    )


def _clean_text(html_fragment: str) -> str:
    txt = re.sub(r"<[^>]+>", " ", html_fragment)
    txt = txt.replace("&nbsp;", " ").replace("&amp;", "&")
    return " ".join(txt.split())


def resolve_prefecture_page_urls(
    year: int,
    *,
    cache_path: Path | None = None,
    timeout_s: float = 30.0,
    user_agent: str = "machi/0.1",
) -> dict[str, str]:
    """Return mapping of pref_code ('01'..'47') -> e-Stat table listing URL."""
    if cache_path and cache_path.exists():
        data = json.loads(cache_path.read_text(encoding="utf-8"))
        if str(year) in data:
            return dict(data[str(year)])

    root_url = _root_list_url(year)
    html = _fetch_html(root_url, timeout_s=timeout_s, user_agent=user_agent)
    pref_param = CENSUS_SMALL_AREA_ROOTS[year]["pref_param"]

    pref_urls: dict[str, str] = {}
    for m in re.finditer(r'href="([^"]*' + pref_param + r'=[^"]*)"[^>]*>(.*?)</a>', html, re.S):
        href = m.group(1).replace("&amp;", "&")
        txt = _clean_text(m.group(2))
        pm = re.match(r"^(\d{2})[：:]", txt)
        if pm:
            pref_code = pm.group(1)
            full_url = href if href.startswith("http") else f"{ESTAT_BASE_URL}{href}"
            pref_urls[pref_code] = full_url

    if cache_path:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        existing = json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.exists() else {}
        existing[str(year)] = pref_urls
        existing["_updated_at"] = datetime.now(timezone.utc).isoformat()
        cache_path.write_text(json.dumps(existing, ensure_ascii=False, indent=2), encoding="utf-8")

    return pref_urls


def resolve_prefecture_tables(
    year: int,
    pref_code: str,
    *,
    cache_dir: Path | None = None,
    timeout_s: float = 30.0,
    user_agent: str = "machi/0.1",
    force_refresh: bool = False,
) -> dict[str, EstatTableEntry]:
    """Resolve age (3) and housing (8-1) small-area CSV entries for a prefecture & year."""
    pref_code = pref_code.zfill(2)
    pref_name = PREF_CODE_TO_NAME.get(pref_code, pref_code)
    table_cache = cache_dir / f"estat_tables_{year}_{pref_code}.json" if cache_dir else None

    if table_cache and table_cache.exists() and not force_refresh:
        raw = json.loads(table_cache.read_text(encoding="utf-8"))
        return {k: EstatTableEntry(**v) for k, v in raw.items()}

    pref_urls = resolve_prefecture_page_urls(
        year,
        cache_path=cache_dir / "estat_pref_urls.json" if cache_dir and not force_refresh else None,
        timeout_s=timeout_s,
        user_agent=user_agent,
    )
    if pref_code not in pref_urls:
        raise RuntimeError(f"Could not find e-Stat listing URL for year={year}, pref={pref_code}")

    page_url = pref_urls[pref_code]
    html = _fetch_html(page_url, timeout_s=timeout_s, user_agent=user_agent)

    resolved: dict[str, EstatTableEntry] = {}
    for article in re.findall(r"<article[^>]*>(.*?)</article>", html, re.S):
        txt = _clean_text(article)
        dls = [
            h.replace("&amp;", "&")
            for h in re.findall(r'href="([^"]*file-download[^"]*fileKind=1[^"]*)"', article)
        ]
        if not dls:
            continue
        dl_path = dls[0]
        dl_url = dl_path if dl_path.startswith("http") else f"{ESTAT_BASE_URL}{dl_path}"
        sid_m = re.search(r"statInfId=(\d+)", dl_url)
        if not sid_m:
            continue
        stat_inf_id = sid_m.group(1)

        pub_m = re.search(r"公開（更新）日\s*(\d{4}-\d{2}-\d{2})", txt)
        published_date = pub_m.group(1) if pub_m else ""
        tbl_m = re.search(r"表番号\s*([0-9]+(?:-[0-9]+)?)\s+([^調]+)", txt)
        table_num = tbl_m.group(1) if tbl_m else ""
        title = tbl_m.group(2).strip() if tbl_m else txt[:120]

        if table_num == "3" and "年齢（5歳階級）別人口" in title:
            resolved["age"] = EstatTableEntry(
                year=year,
                pref_code=pref_code,
                pref_name=pref_name,
                table_key="age",
                table_number="3",
                title=title,
                stat_inf_id=stat_inf_id,
                download_url=dl_url,
                source_page_url=page_url,
                survey_date=CENSUS_SMALL_AREA_ROOTS[year]["survey_date"],
                published_date=published_date,
                is_raw=True,
            )
        elif table_num == "8-1" and "住宅の建て方別一般世帯数" in title:
            resolved["housing"] = EstatTableEntry(
                year=year,
                pref_code=pref_code,
                pref_name=pref_name,
                table_key="housing",
                table_number="8-1",
                title=title,
                stat_inf_id=stat_inf_id,
                download_url=dl_url,
                source_page_url=page_url,
                survey_date=CENSUS_SMALL_AREA_ROOTS[year]["survey_date"],
                published_date=published_date,
                is_raw=True,
            )

    missing = {"age", "housing"} - set(resolved)
    if missing:
        raise RuntimeError(
            f"Missing expected e-Stat tables {sorted(missing)} for year={year}, pref={pref_code} ({page_url})"
        )

    if table_cache:
        table_cache.parent.mkdir(parents=True, exist_ok=True)
        table_cache.write_text(
            json.dumps({k: asdict(v) for k, v in resolved.items()}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    return resolved
