import unittest
from unittest.mock import patch

import controlled_experiment as experiment


class TestControlledExperiment(unittest.TestCase):
    def test_deadline_helper_rejects_time_at_or_after_deadline(self):
        deadline = 100.0
        self.assertTrue(experiment.before_deadline(deadline, now=99.9))
        self.assertFalse(experiment.before_deadline(deadline, now=100.0))
        self.assertFalse(experiment.before_deadline(deadline, now=100.1))

    def test_timestamp_includes_milliseconds(self):
        value = experiment.timestamp()
        self.assertRegex(
            value,
            r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}"
        )

    def test_parse_key_values_handles_missing_input(self):
        self.assertEqual(experiment.parse_key_values(None), {})

    def test_parse_key_values_ignores_invalid_values(self):
        result = experiment.parse_key_values(
            "MemTotal: 1000 kB\nbad: nope\ncompact_success 3\n"
        )
        self.assertEqual(result["MemTotal"], 1000)
        self.assertEqual(result["compact_success"], 3)
        self.assertNotIn("bad", result)

    def test_buddy_parser_rejects_missing_file(self):
        with patch.object(experiment, "read_text", return_value=None):
            self.assertIsNone(experiment.read_normal_buddy_blocks())

    def test_buddy_parser_reads_normal_zone(self):
        text = (
            "Node 0, zone DMA 1 2 3\n"
            "Node 0, zone Normal 10 9 8 7 6 5 4 3 2 1 0\n"
        )
        with patch.object(experiment, "read_text", return_value=text):
            self.assertEqual(
                experiment.read_normal_buddy_blocks(),
                [10, 9, 8, 7, 6, 5, 4, 3, 2, 1, 0],
            )


    def test_collect_sample_aggregates_zones_and_logs_each_zone(self):
        buddy = (
            "Node 0, zone DMA 0 0 0 0 0 0 0 0 0 2 1\n"
            "Node 0, zone DMA32 1 1 1 1 1 1 1 1 1 3 4\n"
            "Node 0, zone Normal 2 2 2 2 2 2 2 2 2 0 0\n"
        )
        with patch.object(experiment, "read_text") as mock_read:
            mock_read.side_effect = [
                "MemTotal: 1000000 kB\nMemAvailable: 800000 kB\n",
                "compact_success 0\n",
                buddy,
            ]
            sample = experiment.collect_sample()

        self.assertEqual(sample["blocks_at_or_above_order_9"], 10)
        self.assertIn('"node0:DMA32"', sample["free_blocks_by_zone_json"])
        self.assertEqual(mock_read.call_count, 3)

    def test_collect_sample_uses_one_buddy_snapshot(self):
        meminfo = (
            "MemTotal: 1000000 kB\n"
            "MemAvailable: 800000 kB\n"
        )
        vmstat = "compact_success 3\n"
        buddy = (
            "Node 0, zone Normal "
            "10 9 8 7 6 5 4 3 2 1 0\n"
        )

        with patch.object(experiment, "read_text") as mock_read:
            mock_read.side_effect = [meminfo, vmstat, buddy]
            sample = experiment.collect_sample()

        self.assertEqual(
            sample["blocks_at_or_above_order_9"],
            experiment.blocks_at_or_above_order(
                [10, 9, 8, 7, 6, 5, 4, 3, 2, 1, 0], 9
            ),
        )
        self.assertEqual(mock_read.call_count, 3)



if __name__ == "__main__":
    unittest.main(verbosity=2)
