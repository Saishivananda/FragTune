import unittest
from unittest.mock import patch

import telemetry_adapter as adapter
from baseline_tracker import HighOrderBaselineTracker


MEMINFO = "MemTotal: 1000000 kB\nMemAvailable: 800000 kB\n"
VMSTAT = "compact_stall 0\ncompact_success 0\nthp_fault_alloc 0\n"


def buddy_text(high_order):
    counts = [100] * 9 + [high_order, 0]
    return "Node 0, zone Normal " + " ".join(map(str, counts)) + "\n"


class TestBaselineIntegration(unittest.TestCase):

    def test_baseline_warms_up_and_establishes(self):
        tracker = HighOrderBaselineTracker(window_size=3)

        def fake_read(path):
            if path == adapter.MEMINFO:
                return MEMINFO
            if path == adapter.VMSTAT:
                return VMSTAT
            if path == adapter.BUDDYINFO:
                return buddy_text(100)
            return None

        with patch.object(adapter, "_read_text", side_effect=fake_read):
            first_snapshot, first = adapter.collect_snapshot_with_baseline(
                tracker
            )
            second_snapshot, second = adapter.collect_snapshot_with_baseline(
                tracker
            )
            third_snapshot, third = adapter.collect_snapshot_with_baseline(
                tracker
            )

        self.assertEqual(first.state, "WARMING_UP")
        self.assertEqual(second.state, "WARMING_UP")
        self.assertEqual(third.state, "BASELINE_ESTABLISHED")
        self.assertEqual(third.baseline_blocks, 100.0)
        self.assertEqual(third.change_pct, 0.0)
        self.assertEqual(third_snapshot.high_order_blocks, 100)

    def test_stable_baseline_derives_availability_loss_only(self):
        tracker = HighOrderBaselineTracker(window_size=3)
        for value in (100, 100, 100):
            tracker.update([100] * 9 + [value, 0])

        with patch.object(
            adapter, "_read_text",
            side_effect=lambda path: {
                adapter.MEMINFO: MEMINFO,
                adapter.VMSTAT: VMSTAT,
                adapter.BUDDYINFO: buddy_text(80),
            }.get(path),
        ):
            snapshot, baseline = adapter.collect_snapshot_with_baseline(
                tracker
            )

        self.assertEqual(baseline.change_pct, -20.0)
        self.assertEqual(snapshot.high_order_loss_pct, 20.0)
        self.assertIsNone(snapshot.thp_demand_score)
        self.assertIsNone(snapshot.compaction_cost_score)

    def test_warming_up_or_invalid_baseline_has_no_loss_score(self):
        tracker = HighOrderBaselineTracker(window_size=3)

        with patch.object(
            adapter, "_read_text",
            side_effect=lambda path: {
                adapter.MEMINFO: MEMINFO,
                adapter.VMSTAT: VMSTAT,
                adapter.BUDDYINFO: buddy_text(100),
            }.get(path),
        ):
            snapshot, baseline = adapter.collect_snapshot_with_baseline(
                tracker
            )

        self.assertEqual(baseline.state, "WARMING_UP")
        self.assertIsNone(snapshot.high_order_loss_pct)

    def test_availability_gain_is_zero_loss(self):
        tracker = HighOrderBaselineTracker(window_size=3)
        for value in (100, 100, 100):
            tracker.update([100] * 9 + [value, 0])

        with patch.object(
            adapter, "_read_text",
            side_effect=lambda path: {
                adapter.MEMINFO: MEMINFO,
                adapter.VMSTAT: VMSTAT,
                adapter.BUDDYINFO: buddy_text(125),
            }.get(path),
        ):
            snapshot, _ = adapter.collect_snapshot_with_baseline(tracker)

        self.assertEqual(snapshot.high_order_loss_pct, 0.0)

    def test_invalid_buddy_data_resets_tracker(self):
        tracker = HighOrderBaselineTracker(window_size=3)
        for value in (100, 100, 100):
            tracker.update([100] * 9 + [value, 0])

        with patch.object(
            adapter, "_read_text",
            side_effect=lambda path: {
                adapter.MEMINFO: MEMINFO,
                adapter.VMSTAT: VMSTAT,
                adapter.BUDDYINFO: "invalid data\n",
            }.get(path),
        ):
            _, result = adapter.collect_snapshot_with_baseline(tracker)

        self.assertEqual(result.state, "RESET_INVALID_SAMPLE")
        self.assertIsNone(tracker.baseline_blocks)


if __name__ == "__main__":
    unittest.main(verbosity=2)
