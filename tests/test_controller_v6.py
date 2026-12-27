import unittest

from controller_v6 import (
    AdaptivePolicy,
    Telemetry,
    WEIGHTS,
    calculate_score,
)


def sample(pressure=10, loss=10, low=10, thp=10, cost=10):
    return Telemetry(pressure, loss, low, thp, cost)


def all_signals(value):
    return sample(value, value, value, value, value)


class TestControllerV6(unittest.TestCase):

    def test_weights_sum_to_one(self):
        self.assertAlmostEqual(sum(WEIGHTS.values()), 1.0)

    def test_weighted_score(self):
        score, reason = calculate_score(
            sample(pressure=100, loss=0, low=0, thp=0, cost=0)
        )
        self.assertEqual(score, 35.0)
        self.assertIn("valid", reason)

    def test_missing_signal_fails_closed(self):
        score, reason = calculate_score(
            Telemetry(10, 10, 10, None, 10)
        )
        self.assertIsNone(score)
        self.assertIn("thp_demand", reason)

    def test_out_of_range_signal_rejected(self):
        score, _ = calculate_score(sample(pressure=101))
        self.assertIsNone(score)

    def test_nonfinite_and_boolean_signals_fail_closed(self):
        for invalid in (float("nan"), float("inf"), True):
            with self.subTest(invalid=invalid):
                score, reason = calculate_score(sample(pressure=invalid))
                self.assertIsNone(score)
                self.assertIn("pressure", reason)

    def test_low_score_stays_low(self):
        policy = AdaptivePolicy()
        result = policy.update(all_signals(10))
        self.assertEqual(result["mode"], "LOW")

    def test_upward_transition_requires_three_samples(self):
        policy = AdaptivePolicy()
        high = sample(100, 100, 100, 100, cost=10)

        self.assertEqual(policy.update(high)["mode"], "LOW")
        self.assertEqual(policy.update(high)["mode"], "LOW")

        result = policy.update(high)
        self.assertEqual(result["mode"], "MEDIUM")
        self.assertEqual(result["state"], "MODE_CHANGED")

    def test_high_mode_requires_second_transition(self):
        policy = AdaptivePolicy()
        high = sample(100, 100, 100, 100, cost=10)

        for _ in range(3):
            policy.update(high)
        self.assertEqual(policy.mode, "MEDIUM")

        self.assertEqual(policy.update(high)["mode"], "MEDIUM")
        self.assertEqual(policy.update(high)["mode"], "MEDIUM")
        self.assertEqual(policy.update(high)["mode"], "HIGH")

    def test_downward_transitions_are_gradual(self):
        policy = AdaptivePolicy()
        high = sample(100, 100, 100, 100, cost=10)
        low = all_signals(10)

        for _ in range(6):
            policy.update(high)
        self.assertEqual(policy.mode, "HIGH")

        for _ in range(3):
            policy.update(low)
        self.assertEqual(policy.mode, "MEDIUM")

        for _ in range(3):
            policy.update(low)
        self.assertEqual(policy.mode, "LOW")

    def test_transition_streak_resets_when_conditions_change(self):
        policy = AdaptivePolicy()
        high = sample(100, 100, 100, 100, cost=10)
        low = all_signals(10)

        policy.update(high)
        policy.update(high)
        result = policy.update(low)

        self.assertEqual(result["mode"], "LOW")
        self.assertEqual(result["transition_streak"], 0)

        policy.update(high)
        policy.update(high)
        self.assertEqual(policy.mode, "LOW")

        policy.update(high)
        self.assertEqual(policy.mode, "MEDIUM")

    def test_invalid_sample_resets_pending_transition(self):
        policy = AdaptivePolicy()
        high = sample(100, 100, 100, 100, cost=10)

        policy.update(high)
        policy.update(high)
        result = policy.update(Telemetry(10, 10, 10, None, 10))

        self.assertEqual(result["mode"], "LOW")
        self.assertEqual(result["transition_streak"], 0)

        policy.update(high)
        policy.update(high)
        self.assertEqual(policy.mode, "LOW")

        policy.update(high)
        self.assertEqual(policy.mode, "MEDIUM")

    def test_all_paths_are_read_only(self):
        policy = AdaptivePolicy()

        valid = policy.update(sample(100, 100, 100, 100, cost=10))
        invalid = policy.update(Telemetry(10, 10, 10, None, 10))

        self.assertEqual(valid["action"], "NO_KERNEL_WRITE")
        self.assertEqual(invalid["action"], "NO_KERNEL_WRITE")

    def test_hysteresis_thresholds(self):
        policy = AdaptivePolicy()

        for _ in range(3):
            policy.update(all_signals(40))
        self.assertEqual(policy.mode, "MEDIUM")

        # Score 35 is between the upward and downward thresholds.
        for _ in range(5):
            policy.update(all_signals(35))
        self.assertEqual(policy.mode, "MEDIUM")



    def test_high_compaction_cost_blocks_high_and_caps_at_medium(self):
        policy = AdaptivePolicy()
        braked_high = sample(100, 100, 100, 100, cost=60)
        for _ in range(3):
            policy.update(braked_high)
        self.assertEqual(policy.mode, "MEDIUM")

        # Even with sustained 100 benefit score, cost >= 60 blocks HIGH
        for _ in range(5):
            res = policy.update(braked_high)
        self.assertEqual(res["mode"], "MEDIUM")
        self.assertIn("cost brake", res["reason"])

    def test_cost_brake_steps_down_from_high_to_medium(self):
        policy = AdaptivePolicy()
        low_cost_high = sample(100, 100, 100, 100, cost=10)
        for _ in range(6):
            policy.update(low_cost_high)
        self.assertEqual(policy.mode, "HIGH")

        braked = sample(100, 100, 100, 100, cost=75)
        for _ in range(3):
            res = policy.update(braked)
        self.assertEqual(res["mode"], "MEDIUM")
        self.assertIn("cost brake", res["reason"])

if __name__ == "__main__":
    unittest.main(verbosity=2)
