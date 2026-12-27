import signal
import unittest
import tempfile
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import patch

import controller_v6_monitor as monitor
from proactiveness_actuator import ActuationError


class TestControllerV6Monitor(unittest.TestCase):
    def test_record_enforces_read_only_action_and_preserves_missing_scores(self):
        snapshot = SimpleNamespace(
            pressure_pct=20.0,
            low_order_share_pct=55.0,
            high_order_blocks=12,
            high_order_loss_pct=0.0,
            thp_demand_score=None,
            compaction_cost_score=None,
            errors=(),
        )
        baseline = SimpleNamespace(
            baseline_blocks=12.0,
            state="BASELINE_ESTABLISHED",
            change_pct=0.0,
        )
        result = {
            "score": None,
            "mode": "LOW",
            "state": "OBSERVE_ONLY",
            "reason": "Missing signals",
            "transition_streak": 0,
            "action": "NO_KERNEL_WRITE",
        }

        row = monitor.make_record(snapshot, baseline, result, 1.25)

        self.assertFalse(row["kernel_interfaces_written"])
        self.assertEqual(row["high_order_loss_pct"], 0.0)
        self.assertIsNone(row["thp_demand_score"])
        self.assertIsNone(row["compaction_cost_score"])
        self.assertEqual(row["state"], "OBSERVE_ONLY")

    def test_non_read_only_action_is_rejected(self):
        snapshot = SimpleNamespace()
        baseline = SimpleNamespace()
        with self.assertRaisesRegex(AssertionError, "non-read-only"):
            monitor.make_record(
                snapshot, baseline, {"action": "WRITE"}, 0
            )

    def test_bounded_cli_values(self):
        self.assertEqual(monitor.bounded_duration("30"), 30.0)
        self.assertEqual(monitor.bounded_interval("5"), 5.0)
        with self.assertRaises(Exception):
            monitor.bounded_duration("0")
        with self.assertRaises(Exception):
            monitor.bounded_interval("301")
        self.assertEqual(monitor.bounded_change_interval("5"), 5.0)
        with self.assertRaises(Exception):
            monitor.bounded_change_interval("4.9")

    def test_apply_preflight_rejects_unwritable_sysctl_before_creating_log_dir(self):
        with tempfile.TemporaryDirectory() as directory:
            log_dir = Path(directory) / "logs"
            with patch.object(monitor.os, "access", return_value=False):
                with self.assertRaisesRegex(ActuationError, "not writable"):
                    monitor.run_monitor(1, 1, log_dir, apply=True)
            self.assertFalse(log_dir.exists())



    def test_sigterm_restores_previous_handler_on_exit(self):
        before = signal.getsignal(signal.SIGTERM)
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(monitor, "collect_snapshot_with_baseline", side_effect=KeyboardInterrupt):
                with self.assertRaises(KeyboardInterrupt):
                    monitor.run_monitor(5, 1, Path(directory), apply=False)
        self.assertEqual(signal.getsignal(signal.SIGTERM), before)

if __name__ == "__main__":
    unittest.main()
