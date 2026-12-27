#!/usr/bin/env python3
"""Offline unit tests for FragTune V5. No kernel writes."""

import unittest
from controller_v5_1 import WorkloadAwarePolicy


class TestControllerV5(unittest.TestCase):
    def make_baseline(self, policy, phase="BASELINE", pid="101"):
        for _ in range(4):
            result = policy.update(
                10.0, 1000, phase, "FRESH_EVENT", pid
            )
        self.assertEqual(result["state"], "COLLECTING_BASELINE")

        result = policy.update(
            10.0, 1000, phase, "FRESH_EVENT", pid
        )
        self.assertEqual(result["state"], "BASELINE_READY")
        self.assertEqual(result["baseline"], 1000.0)

    def test_stale_idle_event_cannot_establish_baseline(self):
        policy = WorkloadAwarePolicy()
        for _ in range(5):
            result = policy.update(
                10.0, 1000, "IDLE", "LAST_EVENT_STALE"
            )
        self.assertEqual(result["state"], "WAITING_FOR_VALID_EVENT")
        self.assertIsNone(policy.baseline)
        self.assertEqual(len(policy.samples), 0)

    def test_fresh_idle_event_cannot_establish_baseline(self):
        policy = WorkloadAwarePolicy()
        for _ in range(5):
            result = policy.update(
                10.0, 1000, "IDLE", "FRESH_EVENT", "101"
            )
        self.assertEqual(result["state"], "WAITING_FOR_BASELINE_PHASE")
        self.assertIsNone(policy.baseline)
        self.assertEqual(len(policy.samples), 0)

    def test_missing_event_cannot_establish_baseline(self):
        policy = WorkloadAwarePolicy()
        result = policy.update(
            10.0, 1000, "UNKNOWN", "EVENT_LOG_MISSING"
        )
        self.assertEqual(result["state"], "WAITING_FOR_VALID_EVENT")
        self.assertIsNone(policy.baseline)

    def test_pid_change_resets_confirmation_streak(self):
        policy = WorkloadAwarePolicy()
        self.make_baseline(policy, phase="BASELINE")

        policy.update(
            25.0, 900, "ALLOCATED_AND_HELD", "FRESH_EVENT", "101"
        )
        result = policy.update(
            25.0, 900, "ALLOCATED_AND_HELD", "FRESH_EVENT", "101"
        )
        self.assertEqual(result["streak"], 2)

        # Changing PID must invalidate the old baseline and streak.
        result = policy.update(
            25.0, 900, "ALLOCATED_AND_HELD", "FRESH_EVENT", "202"
        )
        self.assertIsNone(policy.baseline)
        self.assertEqual(result["streak"], 0)
        self.assertFalse(result["confirmed"])

        # The new PID must establish its own baseline.
        for _ in range(4):
            result = policy.update(
                10.0, 1000, "BASELINE", "FRESH_EVENT", "202"
            )
        self.assertEqual(result["state"], "COLLECTING_BASELINE")

        result = policy.update(
            10.0, 1000, "BASELINE", "FRESH_EVENT", "202"
        )
        self.assertEqual(result["state"], "BASELINE_READY")
        self.assertEqual(result["baseline"], 1000.0)

    def test_pid_change_resets_baseline_and_samples(self):
        policy = WorkloadAwarePolicy()
        self.make_baseline(policy)
        self.assertEqual(policy.baseline, 1000.0)

        result = policy.update(
            25.0, 900, "ALLOCATED_AND_HELD", "FRESH_EVENT", "new-pid"
        )
        self.assertIsNone(policy.baseline)
        self.assertEqual(len(policy.samples), 0)
        self.assertEqual(result["streak"], 0)
        self.assertEqual(result["state"], "WAITING_FOR_BASELINE_PHASE")

    def test_stable_baseline(self):
        policy = WorkloadAwarePolicy()
        self.make_baseline(policy)
        self.assertEqual(policy.baseline, 1000.0)

    def test_unstable_baseline_rejected(self):
        policy = WorkloadAwarePolicy()
        for value in [1000, 1000, 1000, 1000, 1100]:
            result = policy.update(10.0, value, "BASELINE", "FRESH_EVENT")
        self.assertEqual(result["state"], "BASELINE_UNSTABLE")
        self.assertIsNone(policy.baseline)

    def test_only_hold_phase_can_qualify(self):
        policy = WorkloadAwarePolicy()
        self.make_baseline(policy)
        result = policy.update(
            25.0, 900, "RELEASED", "FRESH_EVENT", "101"
        )
        self.assertEqual(result["state"], "OBSERVE_ONLY")
        self.assertEqual(result["streak"], 0)

    def test_three_qualifying_hold_samples_confirm(self):
        policy = WorkloadAwarePolicy()
        self.make_baseline(policy)

        for _ in range(2):
            result = policy.update(
                25.0, 900, "ALLOCATED_AND_HELD", "FRESH_EVENT", "101"
            )
            self.assertFalse(result["confirmed"])

        result = policy.update(
            25.0, 900, "ALLOCATED_AND_HELD", "FRESH_EVENT", "101"
        )
        self.assertEqual(result["streak"], 3)
        self.assertTrue(result["confirmed"])

    def test_low_pressure_does_not_trigger(self):
        policy = WorkloadAwarePolicy()
        self.make_baseline(policy)
        result = policy.update(
            10.0, 900, "ALLOCATED_AND_HELD", "FRESH_EVENT", "101"
        )
        self.assertEqual(result["state"], "OBSERVE_ONLY")
        self.assertEqual(result["streak"], 0)

    def test_stale_event_does_not_trigger(self):
        policy = WorkloadAwarePolicy()
        self.make_baseline(policy)
        result = policy.update(
            25.0, 900, "ALLOCATED_AND_HELD", "LAST_EVENT_STALE", "101"
        )
        self.assertEqual(result["state"], "OBSERVE_ONLY")
        self.assertEqual(result["streak"], 0)

    def test_failed_sample_resets_streak(self):
        policy = WorkloadAwarePolicy()
        self.make_baseline(policy)

        policy.update(
            25.0, 900, "ALLOCATED_AND_HELD", "FRESH_EVENT", "101"
        )
        result = policy.update(
            10.0, 900, "ALLOCATED_AND_HELD", "FRESH_EVENT", "101"
        )
        self.assertEqual(result["streak"], 0)

    def test_missing_measurement_is_rejected(self):
        policy = WorkloadAwarePolicy()
        result = policy.update(
            None, 900, "ALLOCATED_AND_HELD", "FRESH_EVENT"
        )
        self.assertEqual(result["state"], "INVALID_SAMPLE")

    def test_never_requests_kernel_write(self):
        policy = WorkloadAwarePolicy()
        self.make_baseline(policy)
        result = policy.update(
            25.0, 900, "ALLOCATED_AND_HELD", "FRESH_EVENT", "101"
        )
        self.assertNotIn("write", result)


if __name__ == "__main__":
    unittest.main(verbosity=2)
