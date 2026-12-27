import argparse
import tempfile
import unittest
from pathlib import Path

import thp_comparison_probe as probe


class TestThpComparisonProbe(unittest.TestCase):
    def test_bounded_size_accepts_limits_and_rejects_unsafe_values(self):
        self.assertEqual(probe.bounded_size_mib("1"), 1)
        self.assertEqual(
            probe.bounded_size_mib(str(probe.MAX_SIZE_MIB)), probe.MAX_SIZE_MIB
        )
        for value in ("0", str(probe.MAX_SIZE_MIB + 1), "not-a-number"):
            with self.assertRaises(argparse.ArgumentTypeError):
                probe.bounded_size_mib(value)

    def test_bounded_hold_time_accepts_zero_and_rejects_out_of_range(self):
        self.assertEqual(probe.bounded_hold_seconds("0"), 0.0)
        self.assertEqual(
            probe.bounded_hold_seconds(str(probe.MAX_HOLD_SECONDS)),
            probe.MAX_HOLD_SECONDS,
        )
        for value in ("-0.1", str(probe.MAX_HOLD_SECONDS + 1), "nan"):
            with self.assertRaises(argparse.ArgumentTypeError):
                probe.bounded_hold_seconds(value)

    def test_advice_selects_distinct_per_mapping_modes(self):
        ordinary_code, ordinary_name = probe.advice_for_mode("ordinary")
        thp_code, thp_name = probe.advice_for_mode("thp")

        self.assertEqual(ordinary_name, "MADV_NOHUGEPAGE")
        self.assertEqual(thp_name, "MADV_HUGEPAGE")
        self.assertNotEqual(ordinary_code, thp_code)
        with self.assertRaises(ValueError):
            probe.advice_for_mode("unknown")

    def test_snapshot_deltas_preserve_unavailable_values(self):
        before = {
            "vmstat": {"compact_success": 3, "thp_fault_alloc": 7, "pgfault": 10},
            "meminfo_kib": {"AnonHugePages": 0, "MemAvailable": None},
            "khugepaged_pages_collapsed": None,
        }
        after = {
            "vmstat": {"compact_success": 5, "thp_fault_fallback": 2, "pgfault": 15},
            "meminfo_kib": {"AnonHugePages": 2048, "MemAvailable": 100},
            "khugepaged_pages_collapsed": 4,
        }

        deltas = probe.snapshot_deltas(before, after)

        self.assertEqual(deltas["vmstat"]["compact_success"], 2)
        self.assertIsNone(deltas["vmstat"]["thp_fault_alloc"])
        self.assertIsNone(deltas["vmstat"]["thp_fault_fallback"])
        self.assertEqual(deltas["vmstat"]["pgfault"], 5)
        self.assertEqual(deltas["meminfo_kib"]["AnonHugePages"], 2048)
        self.assertIsNone(deltas["meminfo_kib"]["MemAvailable"])
        self.assertIsNone(deltas["khugepaged_pages_collapsed"])

    def test_scalar_reader_handles_single_value_statistic(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "pages_collapsed"
            path.write_text("0\n", encoding="utf-8")
            self.assertEqual(probe.read_nonnegative_scalar(path), 0)
            path.write_text("invalid\n", encoding="utf-8")
            self.assertIsNone(probe.read_nonnegative_scalar(path))

    def test_result_writer_uses_exclusive_new_file(self):
        with tempfile.TemporaryDirectory() as directory:
            log_dir = Path(directory) / "new-logs"
            first = probe.write_new_result(log_dir, {"test": 1})
            second = probe.write_new_result(log_dir, {"test": 2})

            self.assertNotEqual(first, second)
            self.assertEqual(
                first.read_text(encoding="utf-8").strip(), '{\n  "test": 1\n}'
            )
            self.assertEqual(
                second.read_text(encoding="utf-8").strip(), '{\n  "test": 2\n}'
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
