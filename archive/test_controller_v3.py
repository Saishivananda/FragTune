import unittest
from controller_v3 import OfflinePolicy


def ready_policy():
    policy = OfflinePolicy(
        baseline_samples=5,
        confirm_samples=3,
        pressure_threshold=20.0,
        block_drop_threshold=5.0,
    )
    # Five stable samples establish a baseline of 100 blocks.
    for _ in range(5):
        result = policy.update(10.0, 100)
    assert result["state"] == "BASELINE_READY"
    assert result["baseline"] == 100.0
    return policy


class TestControllerV3(unittest.TestCase):
    def test_baseline_requires_five_samples(self):
        policy = OfflinePolicy(baseline_samples=5)
        for _ in range(4):
            result = policy.update(10.0, 100)
            self.assertEqual(result["state"], "COLLECTING_BASELINE")
        result = policy.update(10.0, 100)
        self.assertEqual(result["state"], "BASELINE_READY")

    def test_normal_conditions_do_not_trigger(self):
        result = ready_policy().update(10.0, 100)
        self.assertEqual(result["state"], "OBSERVE_ONLY")
        self.assertEqual(result["streak"], 0)
        self.assertFalse(result["confirmed"])

    def test_pressure_alone_does_not_trigger(self):
        result = ready_policy().update(25.0, 100)
        self.assertEqual(result["state"], "OBSERVE_ONLY")
        self.assertEqual(result["streak"], 0)

    def test_block_drop_alone_does_not_trigger(self):
        result = ready_policy().update(10.0, 90)
        self.assertEqual(result["state"], "OBSERVE_ONLY")
        self.assertEqual(result["streak"], 0)

    def test_three_qualifying_samples_confirm(self):
        policy = ready_policy()
        for expected_streak in (1, 2):
            result = policy.update(25.0, 94)
            self.assertEqual(result["streak"], expected_streak)
            self.assertFalse(result["confirmed"])
        result = policy.update(25.0, 94)
        self.assertEqual(result["streak"], 3)
        self.assertTrue(result["confirmed"])
        self.assertEqual(result["state"], "REVIEW_HIGHER_TARGET")

    def test_noisy_sample_resets_streak(self):
        policy = ready_policy()
        policy.update(25.0, 94)
        policy.update(25.0, 94)
        result = policy.update(10.0, 94)
        self.assertEqual(result["streak"], 0)
        self.assertFalse(result["confirmed"])
        result = policy.update(25.0, 94)
        self.assertEqual(result["streak"], 1)
        self.assertFalse(result["confirmed"])

    def test_missing_or_invalid_data_resets_streak(self):
        policy = ready_policy()
        policy.update(25.0, 94)
        result = policy.update(None, 94)
        self.assertEqual(result["state"], "INVALID_SAMPLE")
        self.assertEqual(result["streak"], 0)
        result = policy.update(25.0, 94)
        self.assertEqual(result["streak"], 1)
        result = policy.update(25.0, -1)
        self.assertEqual(result["state"], "INVALID_SAMPLE")
        self.assertEqual(result["streak"], 0)

    def test_recovery_resets_streak_after_confirmation(self):
        policy = ready_policy()
        for _ in range(3):
            result = policy.update(25.0, 94)
        self.assertTrue(result["confirmed"])
        result = policy.update(10.0, 100)
        self.assertEqual(result["streak"], 0)
        self.assertFalse(result["confirmed"])
        self.assertEqual(result["state"], "OBSERVE_ONLY")


if __name__ == "__main__":
    unittest.main(verbosity=2)
