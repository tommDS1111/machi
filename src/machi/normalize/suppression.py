"""Union-Find harmonization of suppressed/merged census small areas across years.

Constructs:
1. Per-year suppression groups (each `秘匿地域` connected to its `秘匿先情報`,
   and each `合算地域あり` connected to all codes listed in `合算地域`).
2. Cross-year transitive closure (2020 <-> 2025) so every merged unit represents
   the minimal common set of area codes spanning both years.
3. Exact audit metrics: suppressed counts, merged counts, unresolved suppression
   references, and year-over-year merge-scope changes.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import polars as pl


class _UnionFind:
    """Compact path-compressing Union-Find over string keys."""

    def __init__(self) -> None:
        self._parent: dict[str, str] = {}

    def add(self, x: str) -> None:
        if x not in self._parent:
            self._parent[x] = x

    def find(self, x: str) -> str:
        parent = self._parent
        if x not in parent:
            parent[x] = x
            return x
        root = x
        while parent[root] != root:
            root = parent[root]
        while parent[x] != root:
            parent[x], x = root, parent[x]
        return root

    def union(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return
        # Always keep lexicographically smallest key as canonical representative.
        if ra < rb:
            self._parent[rb] = ra
        else:
            self._parent[ra] = rb

    def components(self) -> dict[str, list[str]]:
        groups: dict[str, list[str]] = {}
        for k in self._parent:
            groups.setdefault(self.find(k), []).append(k)
        for v in groups.values():
            v.sort()
        return groups


@dataclass(frozen=True)
class SuppressionAudit:
    """Audit summary for suppression and cross-year merge harmonization."""

    atomic_rows_base: int
    atomic_rows_target: int
    suppressed_rows_base: int
    suppressed_rows_target: int
    merge_host_rows_base: int
    merge_host_rows_target: int
    unresolved_refs_base: int
    unresolved_refs_target: int
    merge_scope_changed_units: int
    merge_scope_changed_raw_areas: int
    unresolved_details: tuple[dict[str, Any], ...]


def _extract_year_graph(
    df: pl.DataFrame,
) -> tuple[_UnionFind, set[str], list[dict[str, Any]], int, int]:
    """Build within-year Union-Find over atomic rows and record unresolved references.

    Note on e-Stat `L3 合算地域あり` rows:
    When a level-3 town (`大字・町`) absorbs its own level-4 chomes (`字・丁目`),
    those level-4 rows are intentionally excluded from within-year summing so they
    are not double-counted. Here we still link them to the level-3 node inside the
    Union-Find graph as *resolved* rollups (never flagged as unresolved references),
    so that if the town is later published at level-4 in the other census year, the
    cross-year closure unifies both years cleanly into one comparable unit.
    """
    uf = _UnionFind()
    cols = df.select(
        "city_code",
        "area_code",
        "raw_key",
        "hierarchy_level",
        "suppression_flag",
        "suppressed_to",
        "merged_from",
    ).to_dicts()
    present_keys = {r["raw_key"] for r in cols}
    by_key = {r["raw_key"]: r for r in cols}
    if len(present_keys) != len(cols):
        raise ValueError("地域コードが重複しています")
    l3_agg_keys = {
        r["raw_key"]
        for r in cols
        if r["hierarchy_level"] == 3 and r["suppression_flag"] == "合算地域あり"
    }
    suppressed_cnt = 0
    merge_host_cnt = 0
    unresolved: list[dict[str, Any]] = []

    for r in cols:
        rk = r["raw_key"]
        cc = r["city_code"]
        flag = r["suppression_flag"]
        uf.add(rk)

        if flag == "秘匿地域":
            suppressed_cnt += 1
        elif flag == "合算地域あり":
            merge_host_cnt += 1

        dst = (r["suppressed_to"] or "").strip()
        if (
            flag not in ("", "秘匿地域", "合算地域あり")
            or (flag == "秘匿地域") != bool(dst)
            or (flag == "合算地域あり") != bool(r["merged_from"])
        ):
            raise ValueError(f"秘匿フラグと参照が不一致: {rk}")
        if dst:
            dst_key = f"{cc}_{dst}"
            if dst_key in present_keys:
                if r["area_code"] not in by_key[dst_key]["merged_from"].split(";"):
                    raise ValueError(f"秘匿先の逆参照が不一致: {rk}")
                uf.union(rk, dst_key)
            else:
                unresolved.append(
                    {
                        "raw_key": rk,
                        "city_code": cc,
                        "kind": "suppressed_to_missing",
                        "ref": dst_key,
                    }
                )

        merged_raw = (r["merged_from"] or "").strip()
        if merged_raw:
            for part in merged_raw.split(";"):
                code = part.strip()
                if not code:
                    continue
                src_key = f"{cc}_{code}"
                if src_key in present_keys:
                    if by_key[src_key]["suppressed_to"] != r["area_code"]:
                        raise ValueError(f"合算元の逆参照が不一致: {rk}")
                    uf.union(rk, src_key)
                elif (
                    rk in l3_agg_keys
                    and len(code) == 6
                    and code.isdigit()
                    and code.startswith(r["area_code"])
                ):
                    # Expected rollup: level-3 host already holds its absorbed level-4 children.
                    # Link the child key in UF so cross-year un-suppression merges cleanly.
                    uf.add(src_key)
                    uf.union(rk, src_key)
                else:
                    unresolved.append(
                        {
                            "raw_key": rk,
                            "city_code": cc,
                            "kind": "merged_from_missing",
                            "ref": src_key,
                        }
                    )

    return uf, present_keys, unresolved, suppressed_cnt, merge_host_cnt


def build_common_units(
    df_base: pl.DataFrame,
    df_target: pl.DataFrame,
) -> tuple[dict[str, str], dict[str, str], SuppressionAudit]:
    """Build cross-year harmonized unit_id mappings for base and target years.

    Returns:
        (raw_key_to_unit_base, raw_key_to_unit_target, SuppressionAudit)
    """
    uf_base, keys_base, unres_base, sup_base, host_base = _extract_year_graph(df_base)
    uf_target, keys_target, unres_target, sup_target, host_target = _extract_year_graph(df_target)

    # Build combined transitive closure across both years.
    uf_all = _UnionFind()
    all_keys = keys_base | keys_target
    for k in all_keys:
        uf_all.add(k)

    comp_base = uf_base.components()
    comp_target = uf_target.components()

    for members in comp_base.values():
        first = members[0]
        for m in members[1:]:
            uf_all.union(first, m)
    for members in comp_target.values():
        first = members[0]
        for m in members[1:]:
            uf_all.union(first, m)

    # Determine canonical unit_id per component.
    all_components = uf_all.components()
    raw_to_unit: dict[str, str] = {}
    for root, members in all_components.items():
        unit_id = root if len(members) == 1 else f"G:{root}"
        for m in members:
            raw_to_unit[m] = unit_id

    # Count units whose per-year merge scope differs between base and target.
    base_group_of = {k: tuple(comp_base[uf_base.find(k)]) for k in keys_base}
    target_group_of = {k: tuple(comp_target[uf_target.find(k)]) for k in keys_target}

    changed_units = 0
    changed_raw_areas = 0
    for _root, members in all_components.items():
        # Collect distinct within-year partitions inside this cross-year unit.
        base_parts = {base_group_of[m] for m in members if m in base_group_of}
        target_parts = {target_group_of[m] for m in members if m in target_group_of}
        if base_parts and target_parts and base_parts != target_parts:
            changed_units += 1
            changed_raw_areas += len(members)

    # Also build lookup including rolled-up L4 keys mapped into L3 hosts so cross-year
    # closure matches cleanly even when a town switched between L3 rollup and L4 chomes.
    map_base = {k: raw_to_unit[k] for k in keys_base}
    map_target = {k: raw_to_unit[k] for k in keys_target}

    audit = SuppressionAudit(
        atomic_rows_base=len(keys_base),
        atomic_rows_target=len(keys_target),
        suppressed_rows_base=sup_base,
        suppressed_rows_target=sup_target,
        merge_host_rows_base=host_base,
        merge_host_rows_target=host_target,
        unresolved_refs_base=len(unres_base),
        unresolved_refs_target=len(unres_target),
        merge_scope_changed_units=changed_units,
        merge_scope_changed_raw_areas=changed_raw_areas,
        unresolved_details=tuple(unres_base + unres_target),
    )
    return map_base, map_target, audit
