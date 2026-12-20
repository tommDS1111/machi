"""Hierarchical Japanese municipality/ward region master based on JIS X 0401 / 0402 codes.

Area codes (5-digit or 6-digit with JIS check digit) and parent-child hierarchies
are the canonical identifiers. Region names serve only as lookup helpers, and
ambiguous names (e.g., '中央区', '北区', '府中市') raise an explicit error instead
of silently picking the first match.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class RegionNode:
    """Single region entry in the official code hierarchy."""

    code: str  # canonical 5-digit JIS code (or 2-digit pref code)
    name: str
    pref_code: str
    pref_name: str
    level: str  # "prefecture" | "designated_city" | "special_wards" | "ward" | "municipality"
    parent_code: str | None = None
    children: tuple[str, ...] = ()


class AmbiguousRegionError(ValueError):
    """Raised when a region name matches multiple distinct administrative codes."""

    def __init__(self, query: str, candidates: list[RegionNode]) -> None:
        self.query = query
        self.candidates = candidates
        labels = ", ".join(f"{c.pref_name}{c.name} ({c.code})" for c in candidates)
        super().__init__(
            f"地域名 '{query}' は複数の地域に該当するため一意に特定できません。"
            f"コードまたは都道府県付きで指定してください: {labels}"
        )


def _jis_check_digit(code5: str) -> str:
    """Compute the JIS X 0402 check digit for a 5-digit municipality code."""
    weights = (6, 5, 4, 3, 2)
    s = sum(int(d) * w for d, w in zip(code5, weights, strict=True))
    r = s % 11
    return str((11 - r) % 10) if r > 1 else ("0" if r == 0 else "0")


def normalize_area_code(raw: str) -> str | None:
    """Normalize a 5-digit or 6-digit municipality code to canonical 5-digit code.

    Validates the JIS X 0402 check digit when a 6-digit code is provided.
    Returns None if `raw` is not a 5- or 6-digit numeric string.
    """
    s = raw.strip()
    if not s.isdigit():
        return None
    if len(s) == 5:
        return s
    if len(s) == 6:
        code5, check = s[:5], s[5]
        expected = _jis_check_digit(code5)
        if check != expected:
            raise ValueError(
                f"6桁自治体コード '{raw}' のチェックディジットが不正です（期待値: {expected}）"
            )
        return code5
    return None


def _build_default_nodes() -> tuple[RegionNode, ...]:
    nodes: list[RegionNode] = []

    def add_group(
        parent_code: str,
        parent_name: str,
        pref_code: str,
        pref_name: str,
        level: str,
        wards: list[tuple[str, str]],
    ) -> None:
        child_codes = tuple(c for c, _ in wards)
        nodes.append(
            RegionNode(
                code=parent_code,
                name=parent_name,
                pref_code=pref_code,
                pref_name=pref_name,
                level=level,
                parent_code=pref_code,
                children=child_codes,
            )
        )
        for wc, wname in wards:
            nodes.append(
                RegionNode(
                    code=wc,
                    name=wname,
                    pref_code=pref_code,
                    pref_name=pref_name,
                    level="ward",
                    parent_code=parent_code,
                )
            )

    # Sapporo (01100 -> 01101..01110)
    add_group(
        "01100",
        "札幌市",
        "01",
        "北海道",
        "designated_city",
        [
            ("01101", "札幌市中央区"),
            ("01102", "札幌市北区"),
            ("01103", "札幌市東区"),
            ("01104", "札幌市白石区"),
            ("01105", "札幌市豊平区"),
            ("01106", "札幌市南区"),
            ("01107", "札幌市西区"),
            ("01108", "札幌市厚別区"),
            ("01109", "札幌市手稲区"),
            ("01110", "札幌市清田区"),
        ],
    )
    # Osaka (27100 -> all 24 wards)
    add_group(
        "27100",
        "大阪市",
        "27",
        "大阪府",
        "designated_city",
        [
            ("27102", "大阪市都島区"),
            ("27103", "大阪市福島区"),
            ("27104", "大阪市此花区"),
            ("27106", "大阪市西区"),
            ("27107", "大阪市港区"),
            ("27108", "大阪市大正区"),
            ("27109", "大阪市天王寺区"),
            ("27111", "大阪市浪速区"),
            ("27113", "大阪市西淀川区"),
            ("27114", "大阪市東淀川区"),
            ("27115", "大阪市東成区"),
            ("27116", "大阪市生野区"),
            ("27117", "大阪市旭区"),
            ("27118", "大阪市城東区"),
            ("27119", "大阪市阿倍野区"),
            ("27120", "大阪市住吉区"),
            ("27121", "大阪市東住吉区"),
            ("27122", "大阪市西成区"),
            ("27123", "大阪市淀川区"),
            ("27124", "大阪市鶴見区"),
            ("27125", "大阪市住之江区"),
            ("27126", "大阪市平野区"),
            ("27127", "大阪市北区"),
            ("27128", "大阪市中央区"),
        ],
    )
    # Tokyo 23 special wards (13100 -> 13101..13123)
    add_group(
        "13100",
        "特別区部",
        "13",
        "東京都",
        "special_wards",
        [
            ("13101", "千代田区"),
            ("13102", "中央区"),
            ("13103", "港区"),
            ("13104", "新宿区"),
            ("13105", "文京区"),
            ("13106", "台東区"),
            ("13107", "墨田区"),
            ("13108", "江東区"),
            ("13109", "品川区"),
            ("13110", "目黒区"),
            ("13111", "大田区"),
            ("13112", "世田谷区"),
            ("13113", "渋谷区"),
            ("13114", "中野区"),
            ("13115", "杉並区"),
            ("13116", "豊島区"),
            ("13117", "北区"),
            ("13118", "荒川区"),
            ("13119", "板橋区"),
            ("13120", "練馬区"),
            ("13121", "足立区"),
            ("13122", "葛飾区"),
            ("13123", "江戸川区"),
        ],
    )
    # Kyoto (26100 -> 11 wards)
    add_group(
        "26100",
        "京都市",
        "26",
        "京都府",
        "designated_city",
        [
            ("26101", "京都市北区"),
            ("26102", "京都市上京区"),
            ("26103", "京都市左京区"),
            ("26104", "京都市中京区"),
            ("26105", "京都市東山区"),
            ("26106", "京都市下京区"),
            ("26107", "京都市南区"),
            ("26108", "京都市右京区"),
            ("26109", "京都市伏見区"),
            ("26110", "京都市山科区"),
            ("26111", "京都市西京区"),
        ],
    )
    # Fukuoka (40130 -> 7 wards)
    add_group(
        "40130",
        "福岡市",
        "40",
        "福岡県",
        "designated_city",
        [
            ("40131", "福岡市東区"),
            ("40132", "福岡市博多区"),
            ("40133", "福岡市中央区"),
            ("40134", "福岡市南区"),
            ("40135", "福岡市西区"),
            ("40136", "福岡市城南区"),
            ("40137", "福岡市早良区"),
        ],
    )
    # Representative standalone municipalities (including homonymous Fuchu-shi!)
    for code, name, pc, pn in [
        ("27210", "枚方市", "27", "大阪府"),
        ("27207", "高槻市", "27", "大阪府"),
        ("13224", "多摩市", "13", "東京都"),
        ("13201", "八王子市", "13", "東京都"),
        ("13206", "府中市", "13", "東京都"),
        ("34208", "府中市", "34", "広島県"),
        ("01204", "旭川市", "01", "北海道"),
        ("01234", "北広島市", "01", "北海道"),
    ]:
        nodes.append(
            RegionNode(
                code=code,
                name=name,
                pref_code=pc,
                pref_name=pn,
                level="municipality",
                parent_code=pc,
            )
        )
    return tuple(nodes)


class RegionMaster:
    """Lookup & expansion resolver for Japanese administrative codes and names."""

    def __init__(self, nodes: tuple[RegionNode, ...] | None = None) -> None:
        self._nodes: tuple[RegionNode, ...] = nodes if nodes is not None else _build_default_nodes()
        self._by_code: dict[str, RegionNode] = {n.code: n for n in self._nodes}
        self._by_exact_name: dict[str, list[RegionNode]] = {}
        self._by_full_name: dict[str, list[RegionNode]] = {}
        self._by_short_ward: dict[str, list[RegionNode]] = {}

        for n in self._nodes:
            self._by_exact_name.setdefault(n.name, []).append(n)
            self._by_full_name.setdefault(f"{n.pref_name}{n.name}", []).append(n)
            # Extract trailing ward name (e.g. '札幌市中央区' -> '中央区') for ambiguity detection.
            if n.level == "ward" and "市" in n.name:
                short = n.name.split("市", 1)[1]
                self._by_short_ward.setdefault(short, []).append(n)

    def get(self, code: str) -> RegionNode | None:
        norm = normalize_area_code(code)
        return self._by_code.get(norm) if norm is not None else None

    def expand_city_codes(
        self,
        query: str,
        *,
        prefecture: str | None = None,
    ) -> tuple[str, ...]:
        """Resolve a code or region name to canonical 5-digit leaf city/ward codes.

        - Supports 5-digit and 6-digit JIS codes (e.g. '01100', '01101', '27100', '13100').
        - Expands parent designated cities and Tokyo 23 special wards into leaf codes.
        - Raises `AmbiguousRegionError` when a name matches multiple codes (e.g. '府中市', '中央区', '北区').
        - Returns empty tuple `()` when the query does not match any known region.
        """
        q = query.strip()
        if not q:
            return ()

        # 1. Code lookup (5- or 6-digit JIS code).
        code = normalize_area_code(q)
        if code is not None:
            node = self._by_code.get(code)
            if node is None:
                return (code,)
            if node.children:
                return node.children
            return (node.code,)

        # 2. Aliases for Tokyo special wards.
        if q in ("東京23区", "東京都特別区部", "東京都23区", "23区"):
            return self._by_code["13100"].children

        # 3. Full prefecture+name exact match (e.g. '東京都府中市', '広島県府中市', '北海道札幌市').
        hits = list(self._by_full_name.get(q, []))
        if not hits:
            # Combine exact names (incl. Tokyo special wards like 中央区/北区) AND short ward names
            # (e.g. 札幌市中央区/大阪市中央区) so ambiguous ward queries NEVER silently pick Tokyo!
            seen: dict[str, RegionNode] = {}
            for n in self._by_exact_name.get(q, []):
                seen[n.code] = n
            for n in self._by_short_ward.get(q, []):
                seen[n.code] = n
            hits = list(seen.values())

        if prefecture is not None:
            hits = [h for h in hits if h.pref_name == prefecture]

        if not hits:
            return ()
        if len(hits) > 1:
            raise AmbiguousRegionError(q, hits)

        node = hits[0]
        if node.children:
            return node.children
        return (node.code,)


DEFAULT_REGION_MASTER = RegionMaster()
