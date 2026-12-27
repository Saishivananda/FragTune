import unittest

import signal_audit as audit


def values(**overrides):
    sample = {name: 100 for name in audit.TRACKED_COUNTERS}
    sample.update(overrides)
    return sample


class TestSignalAudit(unittest.TestCase):
    def test_vmstat_parser_keeps_only_known_nonnegative_counters(self):
        parsed = audit.parse_vmstat(
            "thp_fault_alloc 8\nthp_fault_fallback -1\n"
            "compact_stall nope\nunknown_counter 99\n"
        )
        self.assertEqual(parsed["thp_fault_alloc"], 8)
        self.assertIsNone(parsed["thp_fault_fallback"])
        self.assertIsNone(parsed["compact_stall"])
        self.assertNotIn("unknown_counter", parsed)

    def test_fallback_and_collapse_rates_are_outcome_ratios(self):
        before = values()
        after = values(
            thp_fault_alloc=130,
            thp_fault_fallback=120,
            thp_fault_fallback_charge=110,
            thp_collapse_alloc=108,
            thp_collapse_alloc_failed=112,
            compact_stall=102,
            compact_success=103,
            compact_fail=101,
            compact_migrate_scanned=150,
            compact_free_scanned=250,
        )
        result = audit.analyze_interval(before, after, 10)

        self.assertEqual(result["thp_fault_outcomes"]["outcomes"], 50)
        self.assertEqual(result["thp_fault_outcomes"]["fallback_rate_pct"], 40.0)
        self.assertEqual(result["thp_fault_outcomes"]["charge_fallback_share_pct"], 50.0)
        self.assertEqual(
            result["khugepaged_collapse_allocation_outcomes"]["failure_rate_pct"],
            60.0,
        )
        self.assertEqual(
            result["global_compaction_activity"]["stall_events_per_second"],
            0.2,
        )
        self.assertIsNone(result["controller_inputs"]["thp_demand_score"])
        self.assertIsNone(result["controller_inputs"]["compaction_cost_score"])

    def test_zero_outcomes_and_reset_counters_are_unavailable(self):
        before = values()
        after = values(thp_fault_alloc=100, thp_fault_fallback=100, compact_stall=99)
        result = audit.analyze_interval(before, after, 5)

        self.assertIsNone(result["thp_fault_outcomes"]["fallback_rate_pct"])
        self.assertIsNone(result["counter_deltas"]["compact_stall"])
        self.assertIn("counter decreased", result["unavailable_counters"]["compact_stall"])
        self.assertIsNone(result["global_compaction_activity"]["stall_events_per_second"])

    def test_missing_counters_fail_closed(self):
        result = audit.analyze_interval({}, {}, 1)
        self.assertIsNone(result["thp_fault_outcomes"]["fallback_rate_pct"])
        self.assertEqual(len(result["unavailable_counters"]), len(audit.TRACKED_COUNTERS))

    def test_timed_audit_preserves_read_only_score_boundary(self):
        class Clock:
            now = 0.0

            def monotonic(self):
                return self.now

            def sleep(self, seconds):
                self.now += seconds

        clock = Clock()
        calls = 0

        def read_counters():
            nonlocal calls
            calls += 1
            return values(thp_fault_alloc=100 + calls)

        report = audit.collect_audit(
            10,
            5,
            read_counters=read_counters,
            sleep=clock.sleep,
            monotonic=clock.monotonic,
        )

        self.assertEqual(len(report["samples"]), 3)
        self.assertEqual(len(report["intervals"]), 2)
        self.assertFalse(report["kernel_interfaces_written"])
        self.assertIsNone(report["controller_scores"]["thp_demand_score"])
        self.assertIsNone(report["controller_scores"]["compaction_cost_score"])

    def test_timed_audit_rejects_invalid_bounds(self):
        for duration, interval in ((0, 1), (1, 0), (float("nan"), 1), (1, float("inf"))):
            with self.subTest(duration=duration, interval=interval):
                with self.assertRaises(ValueError):
                    audit.collect_audit(duration, interval)

    def test_audit_result_writer_creates_new_json_files(self):
        import json
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as directory:
            first = audit.write_result(Path(directory), {"run": 1})
            second = audit.write_result(Path(directory), {"run": 2})
            self.assertNotEqual(first, second)
            self.assertEqual(json.loads(first.read_text())["run"], 1)
            self.assertEqual(json.loads(second.read_text())["run"], 2)

    def test_invalid_duration_is_rejected(self):
        for duration in (0, -1, float("nan"), True):
            with self.subTest(duration=duration):
                with self.assertRaises(ValueError):
                    audit.analyze_interval(values(), values(), duration)


if __name__ == "__main__":
    unittest.main()
