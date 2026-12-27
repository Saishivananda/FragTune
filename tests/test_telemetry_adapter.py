import unittest
from unittest.mock import patch

import telemetry_adapter as adapter
from controller_v6 import AdaptivePolicy


MEMINFO_SAMPLE = """\
MemTotal:       1000000 kB
MemAvailable:    800000 kB
"""

BUDDYINFO_SAMPLE = (
    "Node 0, zone Normal "
    "100 80 60 40 20 10 8 6 4 3 2\n"
)

VMSTAT_SAMPLE = """\
compact_stall 0
compact_success 0
thp_fault_alloc 10
thp_fault_fallback 2
"""


class TestTelemetryAdapter(unittest.TestCase):

    def test_parse_normal_zone(self):
        blocks = adapter._parse_normal_buddy_blocks(BUDDYINFO_SAMPLE)
        self.assertEqual(blocks, [100, 80, 60, 40, 20, 10, 8, 6, 4, 3, 2])

    def test_missing_normal_zone(self):
        result = adapter._parse_normal_buddy_blocks(
            "Node 0, zone DMA32 10 20 30\n"
        )
        self.assertIsNone(result)

    def test_negative_buddy_count_rejected(self):
        result = adapter._parse_normal_buddy_blocks(
            "Node 0, zone Normal 1 2 3 4 5 6 7 8 9 -1 0\n"
        )
        self.assertIsNone(result)

    def test_snapshot_aggregates_orders_across_buddy_zones(self):
        buddy = (
            "Node 0, zone DMA 0 0 0 0 0 0 0 0 0 2 1\n"
            "Node 0, zone DMA32 1 1 1 1 1 1 1 1 1 3 4\n"
            "Node 0, zone Normal 2 2 2 2 2 2 2 2 2 0 0\n"
        )
        with patch.object(
            adapter, "_read_text",
            side_effect=lambda path: {
                adapter.MEMINFO: MEMINFO_SAMPLE,
                adapter.BUDDYINFO: buddy,
                adapter.VMSTAT: VMSTAT_SAMPLE,
            }.get(path),
        ):
            snapshot = adapter.collect_snapshot()

        self.assertEqual(snapshot.high_order_blocks, 10)
        self.assertEqual(snapshot.free_blocks_by_order[9:], [5, 5])

    def test_pressure_calculation(self):
        with patch.object(
            adapter, "_read_text",
            side_effect=lambda path: {
                adapter.MEMINFO: MEMINFO_SAMPLE,
                adapter.BUDDYINFO: BUDDYINFO_SAMPLE,
                adapter.VMSTAT: VMSTAT_SAMPLE,
            }.get(path),
        ):
            snapshot = adapter.collect_snapshot()

        self.assertEqual(snapshot.pressure_pct, 20.0)
        self.assertIsNotNone(snapshot.low_order_share_pct)
        self.assertEqual(snapshot.high_order_blocks, 5)
        self.assertIsNone(snapshot.thp_demand_score)
        self.assertIsNone(snapshot.compaction_cost_score)

    def test_missing_meminfo_fails_closed(self):
        with patch.object(
            adapter, "_read_text",
            side_effect=lambda path: {
                adapter.MEMINFO: None,
                adapter.BUDDYINFO: BUDDYINFO_SAMPLE,
                adapter.VMSTAT: VMSTAT_SAMPLE,
            }.get(path),
        ):
            snapshot = adapter.collect_snapshot()

        self.assertIsNone(snapshot.pressure_pct)
        self.assertTrue(snapshot.errors)

    def test_invalid_memory_values_rejected(self):
        bad_meminfo = "MemTotal: 0 kB\nMemAvailable: 10 kB\n"
        with patch.object(
            adapter, "_read_text",
            side_effect=lambda path: {
                adapter.MEMINFO: bad_meminfo,
                adapter.BUDDYINFO: BUDDYINFO_SAMPLE,
                adapter.VMSTAT: VMSTAT_SAMPLE,
            }.get(path),
        ):
            snapshot = adapter.collect_snapshot()

        self.assertIsNone(snapshot.pressure_pct)

    def test_v6_stays_observation_only(self):
        with patch.object(
            adapter, "_read_text",
            side_effect=lambda path: {
                adapter.MEMINFO: MEMINFO_SAMPLE,
                adapter.BUDDYINFO: BUDDYINFO_SAMPLE,
                adapter.VMSTAT: VMSTAT_SAMPLE,
            }.get(path),
        ):
            snapshot = adapter.collect_snapshot()

        telemetry = adapter.to_controller_telemetry(snapshot)
        result = AdaptivePolicy().update(telemetry)

        self.assertIsNone(result["score"])
        self.assertEqual(result["state"], "OBSERVE_ONLY")
        self.assertEqual(result["action"], "NO_KERNEL_WRITE")

    def test_high_order_loss_alone_does_not_make_v6_score_ready(self):
        with patch.object(
            adapter, "_read_text",
            side_effect=lambda path: {
                adapter.MEMINFO: MEMINFO_SAMPLE,
                adapter.BUDDYINFO: BUDDYINFO_SAMPLE,
                adapter.VMSTAT: VMSTAT_SAMPLE,
            }.get(path),
        ):
            snapshot = adapter.collect_snapshot()

        snapshot = adapter.TelemetrySnapshot(
            pressure_pct=snapshot.pressure_pct,
            low_order_share_pct=snapshot.low_order_share_pct,
            high_order_blocks=snapshot.high_order_blocks,
            high_order_loss_pct=20.0,
            thp_demand_score=snapshot.thp_demand_score,
            compaction_cost_score=snapshot.compaction_cost_score,
            errors=snapshot.errors,
        )
        result = AdaptivePolicy().update(
            adapter.to_controller_telemetry(snapshot)
        )

        self.assertIsNone(result["score"])
        self.assertEqual(result["state"], "OBSERVE_ONLY")
        self.assertIn("thp_demand", result["reason"])
        self.assertIn("compaction_cost", result["reason"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
