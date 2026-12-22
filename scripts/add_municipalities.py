"""Automate incremental municipality additions to the v0.1.0 release ledger.

Usage:
    python scripts/add_municipalities.py --status
    python scripts/add_municipalities.py --dry-run --next 1
    python scripts/add_municipalities.py --next 1
    python scripts/add_municipalities.py --next 3
"""

from __future__ import annotations

import argparse
import contextlib
import copy
import csv
import hashlib
import io
import json
import re
import sys
import tempfile
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import openpyxl
import polars as pl

from machi.config import PREF_CODE_TO_NAME
from machi.ingest.estat_catalog import ESTAT_BASE_URL, resolve_prefecture_tables
from machi.normalize.census_parser import AGE_BAND_MAP, parse_age_table

if __package__:
    from . import build_release as gate
    from .build_demo_data import build_inputs
    from .select_demo_cities import DATA, URL, asset, select
else:
    import build_release as gate
    from build_demo_data import build_inputs
    from select_demo_cities import DATA, URL, asset, select

LEDGER_PATH = gate.LEDGER
SOURCES_PATH = Path("manifests/demo_sources.json")
RAW_DIR = Path("data/raw/demo")
CACHE_DIR = Path("data/cache")
CANDIDATE_PATH = Path("data/processed/candidate.json")
LOG_DIR = Path("data/processed/logs")
BASELINE_V020_PARQUET = Path("data/processed/baseline_v0.2.0/machi_small_area_v0.2.0.parquet")

OFFICIAL_IMPUTED_ROOT_URL = (
    f"{ESTAT_BASE_URL}/stat-search/files?page=1&toukei=00200521&tstat=000001230925"
    "&cycle=0&tclass1=000001230928&tclass2=000001244578&tclass3=000001250617"
)
RAW_TABLE_KEYS = ("age2020", "housing2020", "age2025", "housing2025")
SOURCE_TABLE_KEYS = ("age2020", "age2025", "housing2020", "housing2025", "official")
AGE_BAND_COLS = list(AGE_BAND_MAP.values())[1:22]
OFFICIAL_SCOPE_KEYS = [
    "raw_key",
    "hierarchy_level",
    "suppression_flag",
    "suppressed_to",
    "merged_from",
    "pop_total",
]


class UnhandledMunicipalityError(ValueError):
    """Raised when a municipality requires manual review under project rules."""


def _utc_today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _new_log_path() -> Path:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    candidate = LOG_DIR / f"add_{stamp}.log"
    suffix = 1
    while candidate.exists():
        candidate = LOG_DIR / f"add_{stamp}_{suffix}.log"
        suffix += 1
    return candidate


def _write_log(path: Path, lines: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _dump_json(obj: dict[str, Any]) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=2) + "\n"


def _sorted_dict(mapping: dict[str, Any]) -> dict[str, Any]:
    return {k: mapping[k] for k in sorted(mapping)}


def _fetch_bytes(url: str, timeout_s: float = 120.0) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "machi/0.1"})
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        return resp.read()


def _fetch_html(url: str, timeout_s: float = 30.0) -> str:
    return _fetch_bytes(url, timeout_s=timeout_s).decode("utf-8", errors="replace")


def _clean_text(html_fragment: str) -> str:
    txt = re.sub(r"<[^>]+>", " ", html_fragment)
    txt = txt.replace("&nbsp;", " ").replace("&amp;", "&")
    return " ".join(txt.split())


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _verify_csv_header(path: Path, pref_code: str, table_key: str) -> None:
    pref_name = PREF_CODE_TO_NAME.get(pref_code, "")
    header_lines = path.read_bytes().decode("cp932", errors="replace").splitlines()[:12]
    header = "\n".join(header_lines)
    if "市区町村コード" not in header:
        raise ValueError(f"{path.name}: missing 市区町村コード header")
    if pref_name and pref_name not in header:
        raise ValueError(f"{path.name}: prefecture mismatch (expected {pref_name})")
    is_imputed = "不詳補完" in header
    if table_key == "official" and not is_imputed:
        raise ValueError(f"{path.name}: expected 不詳補完値 table")
    if table_key != "official" and is_imputed:
        raise ValueError(f"{path.name}: unexpected 不詳補完値 in raw table")
    expected_num = "第8-1表" if table_key.startswith("housing") else "第3表"
    if expected_num not in header:
        raise ValueError(f"{path.name}: expected {expected_num}")


def _download_or_reuse_csv(sid: str, expected_sha: str | None = None) -> tuple[Path, str]:
    if expected_sha is not None:
        path = asset(sid, 1, expected_sha)
        return path, expected_sha
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    path = RAW_DIR / f"{sid}.csv"
    if path.exists():
        content = path.read_bytes()
    else:
        content = _fetch_bytes(URL.format(sid, 1))
        path.write_bytes(content)
    return path, _sha256_bytes(content)


def resolve_official_imputed_table(
    pref_code: str,
    *,
    cache_dir: Path | None = None,
) -> dict[str, str]:
    """Resolve 2025 official imputed Table 3 statInfId for a prefecture."""
    pref_code = pref_code.zfill(2)
    cache_path = cache_dir / f"estat_official_t3_2025_{pref_code}.json" if cache_dir else None
    if cache_path and cache_path.exists():
        return dict(json.loads(cache_path.read_text(encoding="utf-8")))

    root_html = _fetch_html(OFFICIAL_IMPUTED_ROOT_URL)
    pref_url: str | None = None
    for match in re.finditer(r'href="([^"]*tclass4=[^"]*)"[^>]*>(.*?)</a>', root_html, re.S):
        label = _clean_text(match.group(2))
        if re.match(rf"^{re.escape(pref_code)}[：:]", label):
            href = match.group(1).replace("&amp;", "&")
            pref_url = href if href.startswith("http") else f"{ESTAT_BASE_URL}{href}"
            break
    if not pref_url:
        raise RuntimeError(f"Could not find 2025 official imputed listing for pref={pref_code}")

    page_html = _fetch_html(pref_url)
    for article in re.findall(r"<article[^>]*>(.*?)</article>", page_html, re.S):
        txt = _clean_text(article)
        dls = [
            h.replace("&amp;", "&")
            for h in re.findall(r'href="([^"]*file-download[^"]*fileKind=1[^"]*)"', article)
        ]
        if not dls:
            continue
        if "表番号 3 " in txt or "第3表" in txt or "年齢（5歳階級）別人口" in txt:
            dl_url = dls[0] if dls[0].startswith("http") else f"{ESTAT_BASE_URL}{dls[0]}"
            sid_match = re.search(r"statInfId=(\d+)", dl_url)
            if sid_match:
                entry = {
                    "stat_inf_id": sid_match.group(1),
                    "download_url": dl_url,
                    "source_page_url": pref_url,
                }
                if cache_path:
                    cache_path.parent.mkdir(parents=True, exist_ok=True)
                    cache_path.write_text(_dump_json(entry), encoding="utf-8")
                return entry
    raise RuntimeError(f"Could not find 2025 official imputed Table 3 for pref={pref_code}")


def _resolve_prefecture_assets(
    pref_code: str,
    pins: dict[str, Any],
    log_lines: list[str],
) -> tuple[dict[str, Path], dict[str, list[str]], dict[str, str], bool]:
    """Return (files, source_map, retrieved_dates, is_new_pref)."""
    if pref_code in pins:
        source_map = copy.deepcopy(pins[pref_code])
        files = {key: _download_or_reuse_csv(sid, sha)[0] for key, (sid, sha) in source_map.items()}
        dates = {sid: pins["retrieved_at"][sid] for sid, _ in source_map.values()}
        log_lines.append(f"[cache] pref={pref_code} reused pinned sources")
        return files, source_map, dates, False

    today = _utc_today()
    t2020 = resolve_prefecture_tables(2020, pref_code, cache_dir=CACHE_DIR)
    t2025 = resolve_prefecture_tables(2025, pref_code, cache_dir=CACHE_DIR)
    official = resolve_official_imputed_table(pref_code, cache_dir=CACHE_DIR)

    resolved_ids = {
        "age2020": t2020["age"].stat_inf_id,
        "age2025": t2025["age"].stat_inf_id,
        "housing2020": t2020["housing"].stat_inf_id,
        "housing2025": t2025["housing"].stat_inf_id,
        "official": official["stat_inf_id"],
    }
    files: dict[str, Path] = {}
    source_map: dict[str, list[str]] = {}
    dates: dict[str, str] = {}
    for key in SOURCE_TABLE_KEYS:
        sid = resolved_ids[key]
        path, sha = _download_or_reuse_csv(sid)
        _verify_csv_header(path, pref_code, key)
        files[key] = path
        source_map[key] = [sid, sha]
        dates[sid] = today
        log_lines.append(f"[fetch] pref={pref_code} {key}={sid} sha256={sha} retrieved={today}")
    return files, source_map, dates, True


def _load_city_totals(pins: dict[str, Any]) -> dict[str, tuple[int, int]]:
    sid, sha = pins["city"]
    book = openpyxl.load_workbook(asset(sid, 0, sha), read_only=True, data_only=True)
    try:
        return {r[5]: (r[10], r[7]) for r in book["b01_01"].values if r[0] in ("0", "1", "2")}
    finally:
        book.close()


def _csv_non_level1_keys(csv_path: Path, unit_codes: tuple[str, ...]) -> set[str]:
    """Return all non-level-1 raw keys (city_code_area_code) for 総数 rows in unit_codes."""
    target_set = set(unit_codes)
    keys: set[str] = set()
    with csv_path.open(encoding="cp932", newline="") as f:
        reader = csv.reader(f)
        header: list[str] | None = None
        col_sex = col_city = col_area = col_lvl = -1
        for row in reader:
            if header is None:
                if "市区町村コード" in row and "男女" in row and "地域階層レベル" in row:
                    header = [col.strip() for col in row]
                    col_sex = header.index("男女")
                    col_city = header.index("市区町村コード")
                    col_area = header.index("町丁字コード")
                    col_lvl = header.index("地域階層レベル")
                continue
            if len(row) <= max(col_sex, col_city, col_area, col_lvl):
                continue
            if row[col_sex].strip() != "総数":
                continue
            cc = row[col_city].strip().zfill(5)
            lvl = row[col_lvl].strip()
            if cc in target_set and lvl != "1":
                keys.add(f"{cc}_{row[col_area].strip()}")
    return keys


def _verify_official_imputed_table(
    name: str,
    code: str,
    raw_areas: pl.DataFrame,
    raw_totals: pl.DataFrame,
    off_areas: pl.DataFrame,
    off_totals: pl.DataFrame,
    log_lines: list[str],
    *,
    raw_all_keys: set[str] | None = None,
    off_all_keys: set[str] | None = None,
) -> tuple[int, int]:
    """Validate official CANCEIS imputed Table 3 while allowing consistent residual unknowns."""
    raw_leaf_keys = set(raw_areas["raw_key"])
    off_leaf_keys = set(off_areas["raw_key"])
    leaf_diffs = 0
    if raw_all_keys is not None and off_all_keys is not None:
        if raw_all_keys != off_all_keys:
            raise ValueError(f"{name} ({code}): official imputed all-row raw_key set mismatch")
        leaf_diffs = len(raw_leaf_keys ^ off_leaf_keys)
    elif raw_leaf_keys != off_leaf_keys:
        raise ValueError(f"{name} ({code}): official imputed raw_key set mismatch")

    raw_t = raw_totals.sort("city_code")
    off_t = off_totals.sort("city_code")
    if raw_t["city_code"].to_list() != off_t["city_code"].to_list():
        raise ValueError(f"{name} ({code}): official imputed ward code set mismatch")
    if not raw_t["pop_total"].equals(off_t["pop_total"]):
        raise ValueError(f"{name} ({code}): official imputed ward population mismatch")

    off_ns = off_areas.filter(pl.col("suppression_flag") != "秘匿地域")
    raw_ns = raw_areas.filter(pl.col("suppression_flag") != "秘匿地域")

    req_cols = ["pop_total", "pop_known_age", "pop_age_unknown", "pop_0_9"]
    for label, frame in (("ward totals", off_t), ("non-suppressed areas", off_ns)):
        if frame.filter(
            pl.any_horizontal(pl.col(req_cols).is_null() | (pl.col(req_cols) < 0))
            | (pl.col("pop_known_age") + pl.col("pop_age_unknown") != pl.col("pop_total"))
        ).height:
            raise ValueError(
                f"{name} ({code}): official imputed {label} total/known/unknown mismatch"
            )
        if (
            all(col in frame.columns for col in AGE_BAND_COLS)
            and not frame.select(pl.any_horizontal(pl.col(AGE_BAND_COLS).is_null()))
            .to_series()
            .any()
            and frame.filter(
                pl.any_horizontal(pl.col(AGE_BAND_COLS) < 0)
                | (pl.sum_horizontal(AGE_BAND_COLS) != pl.col("pop_known_age"))
            ).height
        ):
            raise ValueError(f"{name} ({code}): official imputed {label} age band sum mismatch")

    ward_check = raw_t.select(
        "city_code",
        pl.col("pop_age_unknown").alias("raw_u"),
    ).join(
        off_t.select("city_code", pl.col("pop_age_unknown").alias("off_u")),
        on="city_code",
        validate="1:1",
    )
    if ward_check.filter((pl.col("off_u") < 0) | (pl.col("off_u") > pl.col("raw_u"))).height:
        raise ValueError(f"{name} ({code}): official imputed ward unknown exceeds raw or negative")

    for row in off_t.iter_rows(named=True):
        wc = row["city_code"]
        ns_sum = off_ns.filter(pl.col("city_code") == wc).select(req_cols).sum().row(0)
        expected_sum = tuple(row[col] for col in req_cols)
        if ns_sum != expected_sum:
            raise ValueError(f"{name} ({code}) ward {wc}: official imputed atomic sum mismatch")

    matched = raw_ns.select(
        *OFFICIAL_SCOPE_KEYS,
        pl.col("pop_age_unknown").alias("raw_u"),
        pl.col("pop_0_9").alias("raw_c"),
    ).join(
        off_ns.select(
            *OFFICIAL_SCOPE_KEYS,
            pl.col("pop_age_unknown").alias("off_u"),
            pl.col("pop_0_9").alias("off_c"),
        ),
        on=OFFICIAL_SCOPE_KEYS,
        nulls_equal=True,
        validate="1:1",
    )
    if matched.filter(
        pl.any_horizontal(pl.col(["raw_u", "raw_c", "off_u", "off_c"]).is_null())
        | (pl.col("off_u") < 0)
        | (pl.col("off_u") > pl.col("raw_u"))
    ).height:
        raise ValueError(f"{name} ({code}): official imputed area unknown exceeds raw or negative")
    if matched.filter(
        (pl.col("off_c") < pl.col("raw_c"))
        | (pl.col("off_c") > pl.col("raw_c") + (pl.col("raw_u") - pl.col("off_u")))
    ).height:
        raise ValueError(
            f"{name} ({code}): official imputed 0-9 count outside resolved unknown bounds"
        )

    raw_unknown_total = int(raw_t["pop_age_unknown"].sum() or 0)
    residual_unknown = int(off_t["pop_age_unknown"].sum() or 0)
    residual_areas = off_ns.filter(pl.col("pop_age_unknown") > 0).height
    extra = f" leaf_diffs={leaf_diffs}" if leaf_diffs else ""
    log_lines.append(
        f"[official] {name} ({code}): raw_unknown={raw_unknown_total} "
        f"residual_unknown={residual_unknown} residual_areas={residual_areas}{extra}"
    )
    return residual_unknown, residual_areas


def _resolve_ward_adjustment_exception(
    name: str,
    code: str,
    wards_2020: dict[str, str],
    wards_2025: dict[str, str],
    comparable_wards: list[str],
    reorganized: bool,
    raw_ward_pops_2020: dict[str, int],
    totals: dict[str, tuple[int, int]],
) -> tuple[str, list[dict[str, str]]]:
    """Allow zero-sum inter-ward 2020 adjusted-population differences with evidence.

    Stops on administrative ward reorganization, city-total mismatch, non-zero net
    difference, or when no comparable ward remains.
    """
    if reorganized or wards_2020 != wards_2025:
        raise UnhandledMunicipalityError(
            f"{name} ({code}): administrative ward reorganization detected; manual review required"
        )
    city_raw_2020 = sum(raw_ward_pops_2020.values())
    city_adj_2020 = totals[code][0]
    diffs: list[tuple[str, str, int, int, int]] = []
    for wc in sorted(wards_2020):
        raw_p = raw_ward_pops_2020[wc]
        adj_p = totals[wc][0]
        if raw_p != adj_p:
            diffs.append((wc, wards_2020[wc], raw_p, adj_p, adj_p - raw_p))
    expected_comparable = sorted(set(wards_2020) - {wc for wc, *_ in diffs})
    if comparable_wards != expected_comparable:
        raise UnhandledMunicipalityError(
            f"{name} ({code}): comparable ward set differs from adjustment check; manual review required"
        )
    if not diffs:
        if city_raw_2020 != city_adj_2020:
            raise ValueError(
                f"{name} ({code}): 2020 total {city_raw_2020} != adjusted {city_adj_2020}"
            )
        return "", []

    net_diff = sum(d[4] for d in diffs)
    if city_raw_2020 != city_adj_2020 or net_diff != 0 or not comparable_wards:
        excluded_names = ", ".join(d[1] for d in diffs)
        raise UnhandledMunicipalityError(
            f"{name} ({code}): 2020 adjusted population mismatch in {excluded_names} "
            f"(city_diff={city_adj_2020 - city_raw_2020}, ward_net_diff={net_diff}); "
            "manual review required"
        )

    shorts = [ward_name.removeprefix(name) or ward_name for _, ward_name, *_ in diffs]
    detail_text = "、".join(
        f"{short}（{raw_p:,}→{adj_p:,}、{diff:+,}）"
        for short, (_, _, raw_p, adj_p, diff) in zip(shorts, diffs, strict=True)
    )
    exception_note = (
        f"{'・'.join(shorts)}は2020年組替人口に差（{detail_text}、"
        f"差合計0、市計{city_adj_2020:,}人一致）があり両年を別行で収録。"
    )
    evidence: list[dict[str, str]] = []
    for short, (wc, _, raw_p, adj_p, _) in zip(shorts, diffs, strict=True):
        evidence.append({"label": f"{short}（{wc}）の2020年原表 {raw_p:,}人", "source": "age2020"})
        evidence.append({"label": f"{short}（{wc}）の2020年組替人口 {adj_p:,}人", "source": "city"})
    evidence.append(
        {
            "label": f"市計2020年原表・組替人口とも {city_adj_2020:,}人（組替差合計0）",
            "source": "city",
        }
    )
    return exception_note, evidence


def _verify_municipality(
    city: dict[str, Any],
    files: dict[str, Path],
    totals: dict[str, tuple[int, int]],
    log_lines: list[str],
) -> tuple[dict[str, Any], dict[str, Any], str, list[dict[str, str]]]:
    code = city["code"]
    name = city["name"]
    is_designated = city.get("municipality_type", "designated") == "designated"
    summary, detail, table, ages, sums = build_inputs(city, files, totals)
    if is_designated:
        if summary["reorganized"] or detail["wards_2020"] != detail["wards_2025"]:
            raise UnhandledMunicipalityError(
                f"{name} ({code}): administrative ward reorganization detected; manual review required"
            )
    elif (
        detail["wards_2020"] != {code: name}
        or detail["wards_2025"] != {code: name}
        or detail["comparable_wards"] != [code]
    ):
        raise UnhandledMunicipalityError(
            f"{name} ({code}): city code/name or 2020 adjusted population mismatch; manual review required"
        )

    ward_codes = tuple(sorted(detail["wards_2025"]))
    _, ward_totals_2020, _ = parse_age_table(files["age2020"], 2020, city_codes=ward_codes)
    _, ward_totals_2025, _ = parse_age_table(files["age2025"], 2025, city_codes=ward_codes)
    raw_ward_pops_2020 = dict(ward_totals_2020.select("city_code", "pop_total").iter_rows())
    if is_designated:
        exception_note, evidence = _resolve_ward_adjustment_exception(
            name,
            code,
            detail["wards_2020"],
            detail["wards_2025"],
            detail["comparable_wards"],
            summary["reorganized"],
            raw_ward_pops_2020,
            totals,
        )
    else:
        exception_note, evidence = "", []
    if sums[0][0] != totals[code][0]:
        raise UnhandledMunicipalityError(
            f"{name} ({code}): 2020 total {sums[0][0]} != adjusted {totals[code][0]}"
        )
    if sums[1][0] != totals[code][1] or (
        "population" in city
        and "unknown" in city
        and sums[1][:2] != (city["population"], city["unknown"])
    ):
        raise ValueError(f"{name} ({code}): 2025 total mismatch with Table 1-1 / Table 2-3")

    for year, age_df, ward_totals in (
        (2020, ages[0], ward_totals_2020),
        (2025, ages[1], ward_totals_2025),
    ):
        for row in ward_totals.sort("city_code").iter_rows(named=True):
            wc = row["city_code"]
            ns = age_df.filter(
                (pl.col("city_code") == wc) & (pl.col("suppression_flag") != "秘匿地域")
            )
            ns_sum = ns.select("pop_total", "pop_age_unknown", "pop_0_9").sum().row(0)
            expected_sum = (row["pop_total"], row["pop_age_unknown"], row["pop_0_9"])
            if ns_sum != expected_sum:
                raise ValueError(f"{name} ({code}) {year} ward {wc}: non-suppressed sum mismatch")

    off_areas, off_totals, _ = parse_age_table(
        files["official"], 2025, city_codes=ward_codes, official=True
    )
    _verify_official_imputed_table(
        name,
        code,
        ages[1],
        ward_totals_2025,
        off_areas,
        off_totals,
        log_lines,
        raw_all_keys=_csv_non_level1_keys(files["age2025"], ward_codes),
        off_all_keys=_csv_non_level1_keys(files["official"], ward_codes),
    )

    if exception_note:
        log_lines.append(f"[excluded_wards] {name} ({code}): {exception_note}")
    counts = (
        dict(table.group_by("stat_status").len().sort("stat_status").iter_rows())
        if table is not None
        else {}
    )
    log_lines.append(
        f"[verify] {name} ({code}): wards={len(ward_codes)} comparable={len(detail['comparable_wards'])} "
        f"rows={table.height if table is not None else 0} status={counts} profile={summary['profile']}"
    )
    return summary, detail, exception_note, evidence


@contextlib.contextmanager
def _override_gate_sources(pins: dict[str, Any]):
    original_read = gate.read

    def _patched_read(path: Path) -> Any:
        if Path(path) == Path("manifests/demo_sources.json"):
            return pins
        return original_read(path)

    gate.read = _patched_read
    try:
        yield
    finally:
        gate.read = original_read


def _validate_candidate(
    candidate_ledger: dict[str, Any],
    staged_pins: dict[str, Any],
    prev_done_codes: set[str],
    log_lines: list[str],
) -> tuple[pl.DataFrame, dict[str, tuple[int, ...]]]:
    CANDIDATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    CANDIDATE_PATH.write_text(_dump_json(candidate_ledger), encoding="utf-8")

    entries = gate.done(candidate_ledger)
    gate.pages_gate((DATA.parent / "index.html").read_text(encoding="utf-8"))
    with _override_gate_sources(staged_pins):
        df, expected = gate.regenerate(entries)
        gate.OUT.parent.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=gate.OUT.parent) as tmp:
            gate.package(Path(tmp), df, expected, entries)

    prev_parquet = gate.OUT / gate.FILES[0]
    if prev_parquet.exists() and prev_done_codes:
        old_df = pl.read_parquet(prev_parquet)
        current_existing = df.filter(pl.col("city_code").is_in(sorted(prev_done_codes)))
        if not current_existing.equals(old_df):
            raise ValueError("Existing municipality rows changed compared to current release")
        log_lines.append(f"[drift] existing {len(prev_done_codes)} cities match previous release")

    if BASELINE_V020_PARQUET.exists():
        base_df = pl.read_parquet(BASELINE_V020_PARQUET)
        base_codes = sorted(base_df["city_code"].unique().to_list())
        curr_base = df.filter(pl.col("city_code").is_in(base_codes))
        if not curr_base.equals(base_df):
            raise ValueError("Published v0.2.0 baseline municipality rows changed")
        log_lines.append(f"[baseline] v0.2.0 {len(base_codes)} cities immutable")

    log_lines.append(f"[gate] PASS cities={len(entries)} rows={df.height}")
    return df, expected


def _progress_summary(ledger: dict[str, Any]) -> tuple[int, int, int, list[dict[str, Any]]]:
    cities = ledger["cities"]
    done_count = sum(1 for c in cities if c["status"] == "done")
    queued = [c for c in cities if c["status"] == "queued"]
    return done_count, len(queued), len(cities), queued


def _format_city(entry: dict[str, Any] | None) -> str:
    if entry is None:
        return "none"
    return f"{entry['city_name']} ({entry['city_code']})"


def cmd_status() -> int:
    ledger = _read_json(LEDGER_PATH)
    done_count, queued_count, total, queued = _progress_summary(ledger)
    next_city = queued[0] if queued else None
    print("STATUS")
    print(f"Progress: {done_count}/{total} (done {done_count}, queued {queued_count})")
    print(f"Next: {_format_city(next_city)}")
    if queued:
        preview = ", ".join(_format_city(c) for c in queued[:5])
        suffix = f" (+{queued_count - 5} more)" if queued_count > 5 else ""
        print(f"Queued: {preview}{suffix}")
    return 0


def cmd_add(count: int, dry_run: bool) -> int:
    log_path = _new_log_path()
    log_lines: list[str] = [f"mode={'dry-run' if dry_run else 'apply'} next={count}"]
    target_label = "none"

    orig_ledger_bytes = LEDGER_PATH.read_bytes()
    orig_sources_bytes = SOURCES_PATH.read_bytes()
    try:
        ledger = json.loads(orig_ledger_bytes.decode("utf-8"))
        pins = json.loads(orig_sources_bytes.decode("utf-8"))
        done_before, queued_before, total, queued = _progress_summary(ledger)
        prev_done_codes = {c["city_code"] for c in ledger["cities"] if c["status"] == "done"}

        if not queued:
            log_lines.append("no queued municipalities remaining")
            _write_log(log_path, log_lines)
            print("NO_OP")
            print(f"Progress: {done_before}/{total} (queued 0)")
            print("Next: none")
            print(f"Log: {log_path}")
            return 0

        targets = queued[:count]
        target_label = ", ".join(_format_city(c) for c in targets)
        log_lines.append(f"targets={target_label}")

        manifest = _read_json(DATA / "selection_manifest.json")
        if manifest != json.loads(json.dumps(select())):
            raise ValueError("selection_manifest.json mismatch")
        manifest_cities = {c["code"]: c for c in manifest["cities"]}
        selection_id = manifest["url"].split("statInfId=")[1].split("&")[0]
        city_table_id = pins["city"][0]
        totals = _load_city_totals(pins)

        staged_pins = copy.deepcopy(pins)
        pins_modified = False
        candidate_ledger = copy.deepcopy(ledger)
        candidate_by_code = {c["city_code"]: c for c in candidate_ledger["cities"]}
        today = _utc_today()

        for entry in targets:
            code = entry["city_code"]
            name = entry["city_name"]
            mtype = entry.get("municipality_type", "designated")
            pref = code[:2]
            if mtype == "designated":
                if code not in manifest_cities:
                    raise UnhandledMunicipalityError(
                        f"{name} ({code}): not found in selection_manifest.json"
                    )
                city_obj = manifest_cities[code]
            else:
                if code not in totals:
                    raise UnhandledMunicipalityError(
                        f"{name} ({code}): not found in 2025 Census Table 1-1"
                    )
                city_obj = {"code": code, "name": name, "municipality_type": mtype}
            files, source_map, retrieved_dates, is_new_pref = _resolve_prefecture_assets(
                pref, staged_pins, log_lines
            )
            _, _, exception_note, evidence = _verify_municipality(
                city_obj, files, totals, log_lines
            )

            if is_new_pref:
                pref_entries = {k: v for k, v in staged_pins.items() if re.fullmatch(r"\d{2}", k)}
                pref_entries[pref] = source_map
                meta_entries = {
                    k: v for k, v in staged_pins.items() if not re.fullmatch(r"\d{2}", k)
                }
                merged_retrieved = _sorted_dict({**staged_pins["retrieved_at"], **retrieved_dates})
                meta_entries["retrieved_at"] = merged_retrieved
                staged_pins = {**_sorted_dict(pref_entries), **meta_entries}
                pins_modified = True

            target_row = candidate_by_code[code]
            target_row["status"] = "done"
            target_row["exception_note"] = exception_note
            if evidence:
                target_row["evidence"] = evidence
            else:
                target_row.pop("evidence", None)
            src_ids = {"city": city_table_id, **{k: v[0] for k, v in source_map.items()}}
            if mtype == "designated":
                src_ids = {
                    "city": city_table_id,
                    "selection": selection_id,
                    **{k: v[0] for k, v in source_map.items()},
                }
            target_row["source_ids"] = src_ids
            target_row["updated_at"] = today
            target_row["retrieved_at"] = max(retrieved_dates.values())

        df, _ = _validate_candidate(candidate_ledger, staged_pins, prev_done_codes, log_lines)
        added_rows = df.filter(pl.col("city_code").is_in([c["city_code"] for c in targets])).height
        done_after, queued_after, total_after, remaining = _progress_summary(candidate_ledger)
        next_city = remaining[0] if remaining else None

        if dry_run:
            _write_log(log_path, log_lines)
            print("DRY_RUN_PASS")
            print(f"Targets: {target_label} (+{added_rows} rows)")
            print(f"Progress: {done_before}/{total} -> {done_after}/{total_after}")
            print("Quality gate: PASS")
            print(f"Next: {_format_city(next_city)}")
            print(f"Log: {log_path}")
            return 0

        wrote_sources = False
        try:
            if pins_modified:
                SOURCES_PATH.write_text(_dump_json(staged_pins), encoding="utf-8")
                wrote_sources = True
            LEDGER_PATH.write_text(_dump_json(candidate_ledger), encoding="utf-8")
            captured = io.StringIO()
            with contextlib.redirect_stdout(captured):
                gate.main(candidate=None)
            build_out = captured.getvalue().strip()
            if build_out:
                log_lines.append(f"[build] {build_out}")
        except Exception:
            LEDGER_PATH.write_bytes(orig_ledger_bytes)
            if wrote_sources:
                SOURCES_PATH.write_bytes(orig_sources_bytes)
            raise

        _write_log(log_path, log_lines)
        print("SUCCESS")
        print(f"Added: {target_label} (+{added_rows} rows)")
        print(f"Progress: {done_after}/{total_after} (queued {queued_after})")
        print("Quality gate: PASS")
        print(f"Next: {_format_city(next_city)}")
        print(f"Log: {log_path}")
        return 0
    except Exception as exc:
        log_lines.append(f"[error] {type(exc).__name__}: {exc}")
        _write_log(log_path, log_lines)
        print("ERROR")
        print(f"Target: {target_label}")
        print(f"Reason: {exc}")
        print(f"Log: {log_path}")
        return 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Add queued municipalities to the v0.1.0 release ledger."
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument(
        "--status",
        action="store_true",
        help="Show progress from manifests/coverage.json without recomputing.",
    )
    group.add_argument(
        "--next",
        type=int,
        metavar="N",
        help="Process the next N queued municipalities in ledger order.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate without modifying manifests or dist outputs (requires --next).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.next is not None and args.next <= 0:
        parser.error("--next must be >= 1")
    if args.dry_run and args.next is None:
        parser.error("--dry-run requires --next")
    if args.status:
        return cmd_status()
    return cmd_add(args.next, dry_run=args.dry_run)


if __name__ == "__main__":
    sys.exit(main())
