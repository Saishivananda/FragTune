"""Tests for analyze_policy_comparison.py."""

import json
import tempfile
import unittest
from pathlib import Path

from analyze_policy_comparison import analyze_monitor_csv, analyze_workload_json, compare_runs


class TestAnalyzePolicyComparison(unittest.TestCase):
    def test_analyze_monitor_csv_summarizes_modes_and_writes(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "controller_v6_observe_test.csv"
            p.write_text(
                "elapsed_seconds,memory_pressure_pct,high_order_blocks_all_zones,score,mode,state,actuator_status,actuator_value,kernel_interfaces_written\n"
                "0.0,10.0,1000,,MEDIUM,OBSERVE_ONLY,BLOCKED_MISSING_INPUT,20,False\n"
                "2.0,12.0,990,5.0,LOW,MODE_CHANGED,APPLIED,10,True\n"
                "4.0,11.0,995,5.0,LOW,OBSERVE_ONLY,UNCHANGED,10,False\n",
                encoding="utf-8",
            )
            res = analyze_monitor_csv(p)
            self.assertEqual(res["sample_count"], 3)
            self.assertEqual(res["mode_changes"], 1)
            self.assertEqual(res["kernel_writes"], 1)
            self.assertEqual(res["mode_counts"], {"MEDIUM": 1, "LOW": 2})
            self.assertEqual(res["actuator_values_observed"], [10.0, 20.0])

    def test_compare_runs_flags_zero_compaction_stalls(self):
        with tempfile.TemporaryDirectory() as tmp:
            w = Path(tmp) / "frag_workload_test.json"
            w.write_text(json.dumps({
                "configuration": {"total_mib": 512, "thp_mib": 128},
                "thp_allocation_latency_ms": 50.0,
                "total_duration_seconds": 2.5,
                "vmstat_deltas": {"thp_fault_alloc": 64, "thp_fault_fallback": 0, "compact_stall": 0},
            }), encoding="utf-8")
            res = compare_runs([], [w])
            self.assertFalse(res["summary"]["any_compaction_stalls_observed"])
            self.assertIn("unvalidated", res["summary"]["validation_note"])



    def test_exact_wilcoxon_signed_rank_and_markdown_table(self):
        from analyze_policy_comparison import exact_wilcoxon_signed_rank, format_arm_markdown_table, thp_success_rate
        self.assertEqual(thp_success_rate(90, 10), 0.9)
        self.assertIsNone(thp_success_rate(0, 0))
        res = exact_wilcoxon_signed_rank([100.0, 95.0, 98.0], [105.0, 99.0, 102.0])
        self.assertEqual(res["n_nonzero"], 3)
        self.assertFalse(res["significant_at_0_05"])
        tbl = format_arm_markdown_table({
            "static-default": {"trial_count": 3, "latency_ms": {"median": 80.0, "minimum": 70.0, "maximum": 90.0}, "thp_success_rate": {"median": 0.8}, "total_compact_stalls": 10, "compaction_cpu_seconds": {"median": 0.5, "minimum": 0.4, "maximum": 0.6}, "total_mode_changes": 0, "total_kernel_writes": 0}
        })
        self.assertIn("static-default", tbl)
        self.assertIn("80.0%", tbl)

    def test_holm_bonferroni_and_bootstrap_ci_and_effect_size(self):
        from analyze_policy_comparison import (
            bootstrap_median_diff_ci,
            compute_paired_tests,
            exact_wilcoxon_signed_rank,
            holm_bonferroni,
            write_arm_csv,
        )
        # Holm-Bonferroni step-down with monotonicity
        adj = holm_bonferroni([0.004, 0.01, 0.04, 0.20])
        self.assertEqual(adj, [0.016, 0.03, 0.08, 0.20])

        # Seeded bootstrap 95% CI is deterministic
        a = [10.0, 12.0, 14.0, 16.0, 18.0, 20.0]
        b = [20.0, 22.0, 24.0, 26.0, 28.0, 30.0]
        ci1 = bootstrap_median_diff_ci(a, b, n_boot=500, seed=42)
        ci2 = bootstrap_median_diff_ci(a, b, n_boot=500, seed=42)
        self.assertEqual(ci1, ci2)
        self.assertEqual(ci1["median_diff"], -10.0)
        self.assertEqual(ci1["ci_95_low"], -10.0)
        self.assertEqual(ci1["ci_95_high"], -10.0)

        wres = exact_wilcoxon_signed_rank(a, b)
        self.assertEqual(wres["rank_biserial"], -1.0)
        self.assertEqual(wres["median_diff"], -10.0)

        # compute_paired_tests across 9 tests (3 arms x 3 metrics)
        by_arm = {arm: {} for arm in ("static-0", "static-default", "static-80", "adaptive")}
        for idx in range(6):
            by_arm["static-default"][idx] = {
                "compaction_cpu_seconds": 1.0,
                "workload_summary": {"thp_allocation_latency_ms": 200.0, "thp_success_rate": 0.6},
            }
            by_arm["static-0"][idx] = {
                "compaction_cpu_seconds": 0.8,
                "workload_summary": {"thp_allocation_latency_ms": 220.0, "thp_success_rate": 0.5},
            }
            by_arm["static-80"][idx] = {
                "compaction_cpu_seconds": 1.2,
                "workload_summary": {"thp_allocation_latency_ms": 140.0, "thp_success_rate": 0.9},
            }
            by_arm["adaptive"][idx] = {
                "compaction_cpu_seconds": 1.5,
                "workload_summary": {"thp_allocation_latency_ms": 210.0, "thp_success_rate": 0.55},
            }
        tests = compute_paired_tests(by_arm)
        self.assertEqual(len(tests), 9)
        self.assertTrue(all("p_adjusted_holm" in t and "ci_95_low" in t and "rank_biserial" in t for t in tests))

        with tempfile.TemporaryDirectory() as tmp:
            csv_p = Path(tmp) / "out.csv"
            write_arm_csv({"static-default": {"trial_count": 6}}, csv_p, paired_tests=tests)
            text = csv_p.read_text(encoding="utf-8")
            self.assertIn("p_adjusted_holm", text)
            self.assertIn("ci_95_low", text)
            self.assertIn("rank_biserial", text)


if __name__ == "__main__":
    unittest.main()
