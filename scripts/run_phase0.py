"""Run Phase 0 real-data quality audit for Hirakata, Tama, and Sapporo."""

from __future__ import annotations

import json
from pathlib import Path

from machi.phase0 import run_phase0_audit


def main() -> None:
    report = run_phase0_audit()
    ov = report["overall"]
    sa = report["suppression_audit"]
    rc = report["reconciliation"]
    rk = report["ranking_comparison_vs_naive_join"]
    perf = report["performance"]

    print("=== PHASE 0 REAL-DATA AUDIT (e-Stat 2020 vs 2025) ===")
    print(f"Atomic rows: 2020={ov['atomic_rows_2020']}, 2025={ov['atomic_rows_2025']}")
    print(
        f"Raw code match rate: {ov['raw_key_match_rate_pct']}% ({ov['raw_key_intersection']}/{ov['raw_key_union']})"
    )
    print(
        f"Suppressed: 2020={ov['suppressed_2020']} ({ov['suppressed_2020_pct']}%), 2025={ov['suppressed_2025']} ({ov['suppressed_2025_pct']}%)"
    )
    print(
        f"Merge hosts: 2020={ov['merge_hosts_2020']} ({ov['merge_hosts_2020_pct']}%), 2025={ov['merge_hosts_2025']} ({ov['merge_hosts_2025_pct']}%)"
    )
    print(
        f"Merge scope changed units (Union-Find): {sa['merge_scope_changed_units_union_find']} (raw areas={sa['merge_scope_changed_raw_areas']})"
    )
    print(
        f"Unresolved suppression refs: 2020={sa['unresolved_refs_base']}, 2025={sa['unresolved_refs_target']}"
    )
    print(
        f"Age/Housing suppression parity: 2020={sa['age_housing_suppression_parity_2020']}, 2025={sa['age_housing_suppression_parity_2025']}"
    )
    print(
        f"Units total={ov['common_units_total']}: standalone={ov['standalone_units']} ({ov['standalone_rate_pct']}%), merged={ov['merged_units']} ({ov['merged_rate_pct']}%), uncomparable={ov['uncomparable_units']} ({ov['uncomparable_rate_pct']}%), missing_year={ov['missing_year_units']} ({ov['missing_year_rate_pct']}%)"
    )
    print(
        f"Population coverage: 2020={ov['pop_2020_comparable_coverage_pct']}%, 2025={ov['pop_2025_comparable_coverage_pct']}%"
    )
    print(f"Reconciliation checks: {rc['total_checks']} checks, {rc['failed_checks']} failed")
    print(
        f"Naive join population error: 2020={rc['naive_double_count_error_2020']:+,} / 2025={rc['naive_double_count_error_2025']:+,}"
    )
    print("Age-unknown indeterminate rates:")
    for _k, v in ov["age_unknown_sensitivity"].items():
        print(
            f"  {v['label']}: inc={v['increase']}, dec={v['decrease']}, indet={v['indeterminate']} ({v['indeterminate_rate_pct']}%)"
        )
    print("Ranking diff vs naive JOIN:")
    for k in ("pop_delta_top20_inc", "pop_delta_top20_dec", "child_0_9_delta_top20_inc"):
        r = rk[k]
        print(
            f"  {k}: overlap={r['machi_vs_naive_top_n_overlap']}/{r['top_n']} ({r['overlap_rate'] * 100:.1f}%), naive_l3_in_top20={r['naive_top_n_l3_rows']}, machi_merged_in_top20={r['machi_top_n_merged_groups']}, machi_indet_in_top20={r['machi_top_n_child_indeterminate']}, spearman={r['spearman_rho_on_common_keys']}"
        )
    print(
        f"Perf: elapsed={perf['total_elapsed_s']}s, peak_py={perf['peak_python_alloc_mb']} MB, rss={perf['rss_start_mb']}->{perf['rss_end_mb']} MB, cache={perf['dataset_size_kb']} KiB"
    )
    print(f"Saved JSON: {Path('data/processed/phase0_audit.json')}")
    _ = json


if __name__ == "__main__":
    main()
