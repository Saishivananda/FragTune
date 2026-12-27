import unittest
from controller_v4 import StableBaselinePolicy


class TestControllerV4(unittest.TestCase):
    def make_ready_policy(self):
        policy = StableBaselinePolicy()
        for _ in range(5):
            result = policy.update(10.0, 100)
        self.assertEqual(result["state"], "BASELINE_READY")
        self.assertEqual(result["baseline"], 100.0)
        return policy

    def test_stable_baseline(self):
        policy = self.make_ready_policy()
        result = policy.update(10.0, 100)
        self.assertEqual(result["state"], "OBSERVE_ONLY")
        self.assertEqual(result["streak"], 0)

    def test_unstable_baseline_is_rejected(self):
        policy = StableBaselinePolicy()
        for value in [100, 100, 100, 100, 110]:
            result = policy.update(10.0, value)
        self.assertEqual(result["state"], "BASELINE_UNSTABLE")
        self.assertIsNone(result["baseline"])

    def test_unstable_batch_can_recover(self):
        policy = StableBaselinePolicy()
        for value in [100, 100, 100, 100, 110]:
            result = policy.update(10.0, value)
        self.assertEqual(result["state"], "BASELINE_UNSTABLE")

        for _ in range(5):
            result = policy.update(10.0, 100)
        self.assertEqual(result["state"], "BASELINE_READY")
        self.assertEqual(result["baseline"], 100.0)

    def test_invalid_sample_resets_baseline_collection(self):
        policy = StableBaselinePolicy()
        for _ in range(3):
            policy.update(10.0, 100)
        result = policy.update(None, 100)
        self.assertEqual(result["state"], "INVALID_SAMPLE")
        self.assertIsNone(result["baseline"])

        for _ in range(5):
            result = policy.update(10.0, 100)
        self.assertEqual(result["state"], "BASELINE_READY")

    def test_three_qualifying_samples(self):
        policy = self.make_ready_policy()
        for expected in (1, 2):
            result = policy.update(25.0, 94)
            self.assertEqual(result["streak"], expected)
            self.assertFalse(result["confirmed"])

        result = policy.update(25.0, 94)
        self.assertEqual(result["streak"], 3)
        self.assertTrue(result["confirmed"])
        self.assertEqual(result["state"], "REVIEW_HIGHER_TARGET")

    def test_failed_condition_resets_streak(self):
        policy = self.make_ready_policy()
        policy.update(25.0, 94)
        policy.update(25.0, 94)
        result = policy.update(10.0, 94)
        self.assertEqual(result["streak"], 0)
        self.assertFalse(result["confirmed"])

    def test_missing_block_count_resets_streak(self):
        policy = self.make_ready_policy()
        policy.update(25.0, 94)
        result = policy.update(25.0, None)
        self.assertEqual(result["state"], "INVALID_SAMPLE")
        self.assertEqual(result["streak"], 0)

    def test_pressure_alone_does_not_trigger(self):
        result = self.make_ready_policy().update(25.0, 100)
        self.assertEqual(result["state"], "OBSERVE_ONLY")
        self.assertFalse(result["confirmed"])

    def test_block_drop_alone_does_not_trigger(self):
        result = self.make_ready_policy().update(10.0, 94)
        self.assertEqual(result["state"], "OBSERVE_ONLY")
        self.assertFalse(result["confirmed"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
