"""
FragTune Controller V2 — Offline Policy Tests

EXPERIMENTAL ONLY:
- Uses synthetic samples, not live kernel control.
- Never writes to /proc/sys or changes kernel settings.
- Thresholds are placeholders and are not experimentally validated.
"""

import math
import unittest

PRESSURE_THRESHOLD = 20.0
BLOCK_DROP_THRESHOLD = 5.0
REQUIRED_CONSECUTIVE_SAMPLES = 3
RECOMMENDED_TARGET = 30


def valid_number(value):
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


class OfflinePolicy:
    def __init__(self):
        self.consecutive_hits = 0

    def evaluate(self, pressure_pct, actual_order9_blocks,
                 baseline_order9_blocks):
        # Fail safely when data is missing or invalid.
        values = (
            pressure_pct,
            actual_order9_blocks,
            baseline_order9_blocks,
        )

        if not all(valid_number(v) for v in values):
            self.consecutive_hits = 0
            return "OBSERVE_ONLY"

        if not (0 <= pressure_pct <= 100):
            self.consecutive_hits = 0
            return "OBSERVE_ONLY"

        if actual_order9_blocks < 0 or baseline_order9_blocks <= 0:
            self.consecutive_hits = 0
            return "OBSERVE_ONLY"

        block_drop_pct = (
            (baseline_order9_blocks - actual_order9_blocks)
            / baseline_order9_blocks
        ) * 100

        pressure_high = pressure_pct >= PRESSURE_THRESHOLD
        blocks_dropped = block_drop_pct >= BLOCK_DROP_THRESHOLD

        if pressure_high and blocks_dropped:
            self.consecutive_hits += 1
        else:
            self.consecutive_hits = 0

        if self.consecutive_hits >= REQUIRED_CONSECUTIVE_SAMPLES:
            return f"RECOMMEND_TARGET_{RECOMMENDED_TARGET}"

        return "OBSERVE_ONLY"


class TestOfflinePolicy(unittest.TestCase):
    def test_normal_conditions(self):
        policy = OfflinePolicy()
        for _ in range(5):
            result = policy.evaluate(10, 100, 100)
        self.assertEqual(result, "OBSERVE_ONLY")

    def test_pressure_only(self):
        policy = OfflinePolicy()
        for _ in range(5):
            result = policy.evaluate(25, 100, 100)
        self.assertEqual(result, "OBSERVE_ONLY")

    def test_block_drop_only(self):
        policy = OfflinePolicy()
        for _ in range(5):
            result = policy.evaluate(10, 90, 100)
        self.assertEqual(result, "OBSERVE_ONLY")

    def test_sustained_pressure_and_block_drop(self):
        policy = OfflinePolicy()
        samples = [
            policy.evaluate(25, 94, 100),
            policy.evaluate(26, 93, 100),
            policy.evaluate(24, 94, 100),
        ]
        self.assertEqual(
            samples,
            [
                "OBSERVE_ONLY",
                "OBSERVE_ONLY",
                "RECOMMEND_TARGET_30",
            ],
        )

    def test_missing_and_invalid_data_fail_safely(self):
        policy = OfflinePolicy()
        policy.evaluate(25, 90, 100)
        self.assertEqual(
            policy.evaluate(None, 90, 100),
            "OBSERVE_ONLY",
        )
        self.assertEqual(
            policy.evaluate(25, -1, 100),
            "OBSERVE_ONLY",
        )
        self.assertEqual(
            policy.evaluate(25, 90, 0),
            "OBSERVE_ONLY",
        )
        # Invalid data reset the consecutive-sample counter.
        self.assertEqual(
            policy.evaluate(25, 94, 100),
            "OBSERVE_ONLY",
        )

    def test_single_noisy_sample_does_not_trigger(self):
        policy = OfflinePolicy()
        self.assertEqual(
            policy.evaluate(25, 90, 100),
            "OBSERVE_ONLY",
        )
        self.assertEqual(
            policy.evaluate(10, 100, 100),
            "OBSERVE_ONLY",
        )
        self.assertEqual(
            policy.evaluate(25, 90, 100),
            "OBSERVE_ONLY",
        )

    def test_recommendation_is_only_a_string(self):
        policy = OfflinePolicy()
        for _ in range(3):
            result = policy.evaluate(25, 94, 100)
        self.assertEqual(result, "RECOMMEND_TARGET_30")
        # This module contains no kernel-writing operation.


if __name__ == "__main__":
    print("FragTune V2: synthetic offline tests only")
    print("No kernel settings will be changed.")
    unittest.main(verbosity=2)
