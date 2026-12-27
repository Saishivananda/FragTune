import unittest
from pathlib import Path

import analyze_thp_comparison_runs as analyzer


def phase(mode, anon_huge_pages, fault_alloc, fault_fallback=0,
          compact_stall=0, compact_success=0, collapsed=0,
          mem_available=1000000):
    return {
        "mode": mode,
        "status": "COMPLETED",
        "before": {
            "meminfo_kib": {"MemAvailable": mem_available},
        },
        "during": {
            "meminfo_kib": {"AnonHugePages": anon_huge_pages},
        },
        "during_deltas": {
            "vmstat": {
                "thp_fault_alloc": fault_alloc,
                "thp_fault_fallback": fault_fallback,
                "compact_stall": compact_stall,
                "compact_success": compact_success,
            },
            "khugepaged_pages_collapsed": collapsed,
        },
    }


def result(size_mib=64, hold_seconds=5.0, ordinary_anon=0, thp_anon=65536,
           ordinary_faults=0, thp_faults=32):
    return {
        "kernel_interfaces_written": False,
        "configuration": {
            "size_mib": size_mib,
            "hold_seconds": hold_seconds,
        },
        "phases": [
            phase("ordinary", ordinary_anon, ordinary_faults),
            phase("thp", thp_anon, thp_faults),
        ],
    }


class TestAnalyzeThpComparisonRuns(unittest.TestCase):
    def test_repeated_pair_summarizes_modes_and_difference(self):
        first = result()
        second = result(thp_anon=61440, thp_faults=30)
        analysis = analyzer.analyze_payloads([
            (Path("one.json"), first),
            (Path("two.json"), second),
        ])

        self.assertEqual(analysis["accepted_run_count"], 2)
        self.assertEqual(len(analysis["groups"]), 1)
        metric = analysis["groups"][0]["metrics"][
            "thp_fault_alloc delta during phase"
        ]
        self.assertEqual(metric["ordinary"]["median"], 0.0)
        self.assertEqual(metric["thp"]["median"], 31.0)
        self.assertEqual(metric["thp_minus_ordinary"]["median"], 31.0)

    def test_mixed_configurations_are_not_combined(self):
        analysis = analyzer.analyze_payloads([
            (Path("64.json"), result(size_mib=64)),
            (Path("128.json"), result(size_mib=128)),
        ])

        self.assertEqual(len(analysis["groups"]), 2)
        self.assertEqual(
            [group["run_count"] for group in analysis["groups"]],
            [1, 1],
        )

    def test_missing_metric_is_unavailable_not_zero(self):
        incomplete = result()
        del incomplete["phases"][1]["during_deltas"]["vmstat"][
            "compact_stall"
        ]

        analysis = analyzer.analyze_payloads([
            (Path("incomplete.json"), incomplete),
        ])
        metric = analysis["groups"][0]["metrics"][
            "compact_stall delta during phase"
        ]
        self.assertEqual(metric["ordinary"]["count"], 1)
        self.assertIsNone(metric["thp"])
        self.assertIsNone(metric["thp_minus_ordinary"])

    def test_unsafe_or_incomplete_runs_are_skipped(self):
        written = result()
        written["kernel_interfaces_written"] = True
        missing_phase = result()
        missing_phase["phases"].pop()

        analysis = analyzer.analyze_payloads([
            (Path("written.json"), written),
            (Path("missing.json"), missing_phase),
        ])

        self.assertEqual(analysis["accepted_run_count"], 0)
        self.assertEqual(len(analysis["skipped"]), 2)
        self.assertIn("kernel_interfaces_written", analysis["skipped"][0]["reason"])
        self.assertIn("expected one ordinary", analysis["skipped"][1]["reason"])

    def test_render_marks_global_counter_limitation(self):
        analysis = analyzer.analyze_payloads([
            (Path("one.json"), result()),
        ])

        rendered = analyzer.render_analysis(analysis)

        self.assertIn("global observations", rendered)
        self.assertIn("No logs or kernel interfaces were written", rendered)


if __name__ == "__main__":
    unittest.main(verbosity=2)
