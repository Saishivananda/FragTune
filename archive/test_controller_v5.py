#!/usr/bin/env python3
"""Offline unit tests for FragTune V5. No kernel writes."""

import unittest
from controller_v5 import WorkloadAwarePolicy


class TestControllerV5(unittest.TestCase):
    def make_baseline(self, policy, phase="IDLE"):
        for _ in range(4):
            result = policy.update(10.0, 1000, phase, "FRESH_EVENT")
        self.assertEqual(result["state"], "COLLECTING_BASELINE")

        result = policy.update(10.0, 1000, phase, "FRESH_EVENT")
        self.assertEqual(result["state"], "BASELINE_READY")
        self.assertEqual(result["baseline"], 1000.0)

    def test_stable_baseline(self):
        policy = WorkloadAwarePolicy()
        self.make_baseline(policy)
        self.assertEqual(policy.baseline, 1000.0)

    def test_unstable_baseline_rejected(self):
        policy = WorkloadAwarePolicy()
        for value in [1000, 1000, 1000, 1000, 1100]:
            result = policy.update(10.0, value, "IDLE", "FRESH_EVENT")
        self.assertEqual(result["state"], "BASELINE_UNSTABLE")
        self.assertIsNone(policy.baseline)

    def test_only_hold_phase_can_qualify(self):
        policy = WorkloadAwarePolicy()
        self.make_baseline(policy)
        result = policy.update(
            25.0, 900, "RELEASED", "FRESH_EVENT"
        )
        self.assertEqual(result["state"], "OBSERVE_ONLY")
        self.assertEqual(result["streak"], 0)

    def test_three_qualifying_hold_samples_confirm(self):
        policy = WorkloadAwarePolicy()
        self.make_baseline(policy)

        for _ in range(2):
            result = policy.update(
                25.0, 900, "ALLOCATED_AND_HELD", "FRESH_EVENT"
            )
            self.assertFalse(result["confirmed"])

        result = policy.update(
            25.0, 900, "ALLOCATED_AND_HELD", "FRESH_EVENT"
        )
        self.assertEqual(result["streak"], 3)
        self.assertTrue(result["confirmed"])

    def test_low_pressure_does_not_trigger(self):
        policy = WorkloadAwarePolicy()
        self.make_baseline(policy)
        result = policy.update(
            10.0, 900, "ALLOCATED_AND_HELD", "FRESH_EVENT"
        )
        self.assertEqual(result["state"], "OBSERVE_ONLY")
        self.assertEqual(result["streak"], 0)

    def test_stale_event_does_not_trigger(self):
        policy = WorkloadAwarePolicy()
        self.make_baseline(policy)
        result = policy.update(
            25.0, 900, "ALLOCATED_AND_HELD", "LAST_EVENT_STALE"
        )
        self.assertEqual(result["state"], "OBSERVE_ONLY")
        self.assertEqual(result["streak"], 0)

    def test_failed_sample_resets_streak(self):
        policy = WorkloadAwarePolicy()
        self.make_baseline(policy)

        policy.update(25.0, 900, "ALLOCATED_AND_HELD", "FRESH_EVENT")
        result = policy.update(
            10.0, 900, "ALLOCATED_AND_HELD", "FRESH_EVENT"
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
            25.0, 900, "ALLOCATED_AND_HELD", "FRESH_EVENT"
        )
        self.assertNotIn("write", result)


if __name__ == "__main__":
    unittest.main(verbosity=2)
