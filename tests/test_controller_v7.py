"""Tests for FragTune V7 controller, monitor CLI, and LOW-floor actuator."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from controller_v6 import Telemetry
from controller_v7 import AdaptivePolicyV7
import controller_v7_monitor as v7_mon
from proactiveness_actuator import ProactivenessActuator


def _tel(
    pressure=20.0,
    loss=20.0,
    low_share=20.0,
    thp_demand=10.0,
    cost=10.0,
):
    return Telemetry(
        pressure_pct=pressure,
        high_order_loss_pct=loss,
        low_order_share_pct=low_share,
        thp_demand_score=thp_demand,
        compaction_cost_score=cost,
    )


class TestControllerV7(unittest.TestCase):
    def test_fast_up_within_one_sample_on_high_score(self):
        policy = AdaptivePolicyV7(initial_mode="LOW")
        res = policy.update(_tel(pressure=90.0, loss=90.0, low_share=80.0, thp_demand=80.0))
        self.assertEqual(res["mode"], "HIGH")
        self.assertEqual(res["state"], "MODE_CHANGED")
        self.assertEqual(res["action"], "NO_KERNEL_WRITE")

    def test_fast_up_within_one_sample_on_stall_fallback_or_pressure(self):
        # 1) compact_stall_rate trigger even with low weighted score
        p1 = AdaptivePolicyV7(initial_mode="MEDIUM")
        r1 = p1.update(_tel(pressure=10.0, loss=10.0, low_share=10.0, thp_demand=0.0), compact_stall_rate=1.0)
        self.assertEqual(r1["mode"], "HIGH")
        self.assertEqual(r1["state"], "MODE_CHANGED")

        # 2) thp_fallback_rate trigger
        p2 = AdaptivePolicyV7(initial_mode="MEDIUM")
        r2 = p2.update(_tel(pressure=10.0, loss=10.0, low_share=10.0, thp_demand=0.0), thp_fallback_rate=1.0)
        self.assertEqual(r2["mode"], "HIGH")

        # 3) thp_demand_score trigger (>= 50)
        p3 = AdaptivePolicyV7(initial_mode="MEDIUM")
        r3 = p3.update(_tel(pressure=10.0, loss=10.0, low_share=10.0, thp_demand=55.0))
        self.assertEqual(r3["mode"], "HIGH")

        # 4) high pressure trigger (>= 70)
        p4 = AdaptivePolicyV7(initial_mode="MEDIUM")
        r4 = p4.update(_tel(pressure=75.0, loss=0.0, low_share=0.0, thp_demand=0.0))
        self.assertEqual(r4["mode"], "HIGH")

    def test_slow_down_requires_long_quiet_period(self):
        policy = AdaptivePolicyV7(initial_mode="HIGH", down_dwell_samples=10)
        quiet = _tel(pressure=5.0, loss=5.0, low_share=5.0, thp_demand=0.0, cost=0.0)
        for i in range(9):
            res = policy.update(quiet)
            self.assertEqual(res["mode"], "HIGH", f"De-escalated too early at sample {i + 1}")
            self.assertEqual(res["state"], "TRANSITION_PENDING")
        res_10 = policy.update(quiet)
        self.assertEqual(res_10["mode"], "MEDIUM")
        self.assertEqual(res_10["state"], "MODE_CHANGED")

    def test_cost_brake_caps_at_medium_and_steps_down_immediately(self):
        policy = AdaptivePolicyV7(initial_mode="HIGH")
        res = policy.update(_tel(pressure=90.0, loss=90.0, low_share=80.0, thp_demand=80.0, cost=65.0))
        self.assertEqual(res["mode"], "MEDIUM")
        self.assertEqual(res["state"], "MODE_CHANGED")
        self.assertIn("cost brake", res["reason"])

        # Burst trigger while cost-braked stays capped at MEDIUM
        res2 = policy.update(_tel(pressure=80.0, cost=70.0), compact_stall_rate=2.0)
        self.assertEqual(res2["mode"], "MEDIUM")

    def test_fail_closed_on_missing_signal_resets_streak(self):
        policy = AdaptivePolicyV7(initial_mode="HIGH", down_dwell_samples=5)
        quiet = _tel(pressure=5.0, loss=5.0, low_share=5.0, thp_demand=0.0, cost=0.0)
        policy.update(quiet)
        policy.update(quiet)
        self.assertEqual(policy.transition_streak, 2)

        missing = Telemetry(20.0, 20.0, 20.0, None, 10.0)
        res = policy.update(missing)
        self.assertIsNone(res["score"])
        self.assertEqual(res["state"], "OBSERVE_ONLY")
        self.assertEqual(res["action"], "NO_KERNEL_WRITE")
        self.assertEqual(res["transition_streak"], 0)
        self.assertEqual(policy.mode, "HIGH")

    def test_actuator_floor_at_original_never_drops_below_host_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "compaction_proactiveness"
            p.write_text("20\n", encoding="ascii")
            act = ProactivenessActuator(p, minimum_change_interval=0.0, floor_at_original=True)
            levels = act.start()
            self.assertEqual(levels, {"LOW": 20, "MEDIUM": 20, "HIGH": 40})
            res = act.apply_mode("LOW")
            self.assertEqual(res["status"], "UNCHANGED")
            self.assertEqual(res["value"], 20)

    def test_v7_monitor_cli_parses_low_floor(self):
        args = v7_mon.parse_args(["--duration-seconds", "30", "--low-floor", "25"])
        self.assertEqual(args.low_floor, 25)
        with self.assertRaises(SystemExit):
            v7_mon.parse_args(["--low-floor", "90"])

    def test_slow_down_uses_default_5_samples(self):
        policy = AdaptivePolicyV7(initial_mode="HIGH")
        self.assertEqual(policy.up_dwell_samples, 1)
        self.assertEqual(policy.down_dwell_samples, 5)
        quiet = _tel(pressure=5.0, loss=5.0, low_share=5.0, thp_demand=0.0, cost=0.0)
        for i in range(4):
            res = policy.update(quiet)
            self.assertEqual(res["mode"], "HIGH", f"De-escalated too early at sample {i + 1}")
            self.assertEqual(res["state"], "TRANSITION_PENDING")
        res_5 = policy.update(quiet)
        self.assertEqual(res_5["mode"], "MEDIUM")
        self.assertEqual(res_5["state"], "MODE_CHANGED")

    def test_actuator_low_floor_with_zero_host_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "compaction_proactiveness"
            p.write_text("0\n", encoding="ascii")
            act = ProactivenessActuator(p, minimum_change_interval=0.0, low_floor=20, floor_at_original=True)
            levels = act.start()
            self.assertEqual(levels, {"LOW": 20, "MEDIUM": 20, "HIGH": 30})
            res = act.apply_mode("HIGH")
            self.assertEqual(res["status"], "APPLIED")
            self.assertEqual(res["value"], 30)
            act.restore()
            self.assertEqual(p.read_text(encoding="ascii").strip(), "0")

    def test_interval_signal_estimator_exposes_stall_and_fallback_rates(self):
        from interval_signals import IntervalSignalEstimator

        with tempfile.TemporaryDirectory() as tmp:
            vm = Path(tmp) / "vmstat"
            vm.write_text(
                "thp_fault_alloc 100\nthp_fault_fallback 0\nthp_collapse_alloc 0\n"
                "thp_collapse_alloc_failed 0\ncompact_stall 10\n",
                encoding="utf-8",
            )
            with patch("interval_signals.time.monotonic", side_effect=[100.0, 102.0]):
                est = IntervalSignalEstimator(vmstat_path=vm, use_tracefs=False)
                est.sample()
                self.assertIsNone(est.last_compact_stall_rate)
                self.assertIsNone(est.last_thp_fallback_rate)

                vm.write_text(
                    "thp_fault_alloc 100\nthp_fault_fallback 4\nthp_collapse_alloc 0\n"
                    "thp_collapse_alloc_failed 0\ncompact_stall 16\n",
                    encoding="utf-8",
                )
                thp_score, _ = est.sample()
                self.assertIsNotNone(thp_score)
                self.assertAlmostEqual(est.last_compact_stall_rate, 3.0, places=3)
                self.assertAlmostEqual(est.last_thp_fallback_rate, 2.0, places=3)

    def test_v7_monitor_apply_performs_kernel_writes_with_low_floor(self):
        import csv
        from types import SimpleNamespace
        import controller_v6_monitor as v6_mon
        from telemetry_adapter import TelemetrySnapshot

        class FakeEstimator:
            def __init__(self):
                self.calls = 0
                self.last_compact_stall_rate = None
                self.last_thp_fallback_rate = None

            def sample(self):
                self.calls += 1
                if self.calls >= 2:
                    self.last_compact_stall_rate = 2.0
                    self.last_thp_fallback_rate = 1.5
                    return 75.0, 10.0
                return None, None

            def close(self):
                pass

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            sysctl_path = tmp_path / "compaction_proactiveness"
            sysctl_path.write_text("20\n", encoding="ascii")
            log_dir = tmp_path / "logs"

            snap = TelemetrySnapshot(
                pressure_pct=80.0,
                low_order_share_pct=70.0,
                high_order_blocks=20,
                high_order_loss_pct=60.0,
            )
            base = SimpleNamespace(
                baseline_blocks=100.0,
                state="TRACKING",
                change_pct=-80.0,
            )

            with patch.object(v6_mon, "DEFAULT_PATH", sysctl_path), \
                 patch.object(v6_mon.os, "access", return_value=True), \
                 patch.object(v6_mon, "collect_snapshot_with_baseline", return_value=(snap, base)), \
                 patch("interval_signals.IntervalSignalEstimator", return_value=FakeEstimator()):
                rc = v7_mon.main([
                    "--duration-seconds", "1.0",
                    "--interval-seconds", "0.2",
                    "--log-dir", str(log_dir),
                    "--apply",
                    "--enable-interval-signals",
                    "--low-floor", "20",
                    "--min-change-interval-seconds", "5",
                ])

            self.assertEqual(rc, 0)
            # Startup host default must be restored on exit.
            self.assertEqual(sysctl_path.read_text(encoding="ascii").strip(), "20")
            csv_files = list(log_dir.glob("controller_v7_observe_*.csv"))
            self.assertEqual(len(csv_files), 1)
            with csv_files[0].open(newline="", encoding="utf-8") as handle:
                rows = list(csv.DictReader(handle))
            written_rows = [r for r in rows if r["kernel_interfaces_written"] == "True"]
            self.assertTrue(written_rows, f"Expected kernel writes in rows: {rows}")
            self.assertEqual(written_rows[0]["actuator_status"], "APPLIED")
            self.assertEqual(written_rows[0]["actuator_mode"], "HIGH")
            self.assertEqual(written_rows[0]["actuator_value"], "40")


if __name__ == "__main__":
    unittest.main()
