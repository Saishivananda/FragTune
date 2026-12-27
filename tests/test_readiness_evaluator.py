import unittest
from types import SimpleNamespace

from readiness_evaluator import (
    REQUIRED_SCORE_SIGNALS,
    evaluate_readiness,
    score_signals_from_snapshot,
)


def make_report(
    meminfo=True,
    buddyinfo=True,
    vmstat=True,
    counter_count=34,
):
    return {
        "proc": {
            "meminfo": {"read_ok": meminfo},
            "buddyinfo": {"read_ok": buddyinfo},
            "vmstat": {"read_ok": vmstat},
        },
        "vmstat_compact_thp_counter_count": counter_count,
        "actuation_enabled": False,
    }


class TestReadinessEvaluator(unittest.TestCase):
    def test_readable_telemetry_does_not_mean_score_ready(self):
        result = evaluate_readiness(make_report())

        self.assertTrue(result["telemetry_ready"])
        self.assertFalse(result["score_inputs_ready"])
        self.assertEqual(
            result["missing_score_signals"],
            list(REQUIRED_SCORE_SIGNALS),
        )

    def test_missing_proc_file_blocks_telemetry_readiness(self):
        result = evaluate_readiness(make_report(buddyinfo=False))

        self.assertFalse(result["telemetry_ready"])
        self.assertIn("buddyinfo", result["missing_proc_files"])
        self.assertFalse(result["score_inputs_ready"])

    def test_zero_counters_blocks_telemetry_readiness(self):
        result = evaluate_readiness(make_report(counter_count=0))

        self.assertFalse(result["telemetry_ready"])
        self.assertFalse(result["vmstat_counters_available"])

    def test_all_score_signals_allow_score_readiness(self):
        signals = {name: 1.0 for name in REQUIRED_SCORE_SIGNALS}
        result = evaluate_readiness(make_report(), signals)

        self.assertTrue(result["telemetry_ready"])
        self.assertTrue(result["score_inputs_ready"])

    def test_missing_score_signal_blocks_score_readiness(self):
        signals = {name: 1.0 for name in REQUIRED_SCORE_SIGNALS}
        signals["thp_demand_score"] = None
        result = evaluate_readiness(make_report(), signals)

        self.assertFalse(result["score_inputs_ready"])
        self.assertIn(
            "thp_demand_score", result["missing_score_signals"]
        )

    def test_actuation_is_always_disabled(self):
        signals = {name: 1.0 for name in REQUIRED_SCORE_SIGNALS}
        result = evaluate_readiness(make_report(), signals)

        self.assertEqual(result["controller_mode"], "SHADOW_READY")
        self.assertFalse(result["kernel_actuation_ready"])
        self.assertFalse(result["kernel_actuation_enabled"])

    def test_actuator_readiness_requires_valid_scores_root_and_writable_sysctl(self):
        signals = {name: 1.0 for name in REQUIRED_SCORE_SIGNALS}
        report = make_report()
        report["is_root"] = True
        report["compaction_proactiveness"] = {"writable_by_process": True}
        result = evaluate_readiness(report, signals)

        self.assertTrue(result["kernel_actuation_ready"])
        self.assertFalse(result["kernel_actuation_enabled"])

    def test_snapshot_signal_extraction_preserves_unavailable_values(self):
        snapshot = SimpleNamespace(
            pressure_pct=20.0,
            high_order_loss_pct=None,
            low_order_share_pct=10.0,
            thp_demand_score=None,
            compaction_cost_score=None,
        )

        signals = score_signals_from_snapshot(snapshot)

        self.assertEqual(signals["pressure_pct"], 20.0)
        self.assertIsNone(signals["high_order_loss_pct"])
        self.assertIsNone(signals["thp_demand_score"])


if __name__ == "__main__":
    unittest.main()
