import unittest
from statistics import mean


def stable_baseline(samples, required=5, max_range_pct=2.0):
    """Return a baseline only when enough valid samples are stable."""
    if len(samples) < required:
        return None, "INSUFFICIENT_SAMPLES"

    values = samples[:required]
    if any(
        value is None or not isinstance(value, (int, float)) or value < 0
        for value in values
    ):
        return None, "INVALID_SAMPLE"

    baseline = mean(values)
    if baseline <= 0:
        return None, "INVALID_BASELINE"

    variation_pct = (max(values) - min(values)) / baseline * 100.0
    if variation_pct > max_range_pct:
        return None, "BASELINE_UNSTABLE"

    return baseline, "BASELINE_READY"


class TestStableBaseline(unittest.TestCase):
    def test_stable_samples_are_accepted(self):
        baseline, state = stable_baseline([100, 100, 101, 100, 100])
        self.assertEqual(state, "BASELINE_READY")
        self.assertAlmostEqual(baseline, 100.2)

    def test_insufficient_samples_are_rejected(self):
        baseline, state = stable_baseline([100, 100, 100, 100])
        self.assertIsNone(baseline)
        self.assertEqual(state, "INSUFFICIENT_SAMPLES")

    def test_unstable_samples_are_rejected(self):
        baseline, state = stable_baseline([100, 100, 105, 100, 100])
        self.assertIsNone(baseline)
        self.assertEqual(state, "BASELINE_UNSTABLE")

    def test_missing_sample_is_rejected(self):
        baseline, state = stable_baseline([100, 100, None, 100, 100])
        self.assertIsNone(baseline)
        self.assertEqual(state, "INVALID_SAMPLE")

    def test_zero_baseline_is_rejected(self):
        baseline, state = stable_baseline([0, 0, 0, 0, 0])
        self.assertIsNone(baseline)
        self.assertEqual(state, "INVALID_BASELINE")

    def test_only_first_required_samples_are_used(self):
        baseline, state = stable_baseline([100, 100, 100, 100, 100, 500])
        self.assertEqual(state, "BASELINE_READY")
        self.assertEqual(baseline, 100)


if __name__ == "__main__":
    unittest.main(verbosity=2)
