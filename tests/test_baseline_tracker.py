import unittest

from baseline_tracker import HighOrderBaselineTracker


def buddy(high_order_blocks, prefix=100):
    # Order 9 is index 9. The prefix is just illustrative lower orders.
    return [prefix] * 9 + [high_order_blocks, 0]


class TestHighOrderBaselineTracker(unittest.TestCase):

    def test_warms_up_before_baseline(self):
        tracker = HighOrderBaselineTracker(window_size=3)

        self.assertEqual(tracker.update(buddy(100)).state, "WARMING_UP")
        self.assertEqual(tracker.update(buddy(102)).state, "WARMING_UP")

        result = tracker.update(buddy(101))
        self.assertEqual(result.state, "BASELINE_ESTABLISHED")
        self.assertEqual(result.baseline_blocks, 101.0)
        self.assertEqual(result.change_pct, 0.0)

    def test_relative_change(self):
        tracker = HighOrderBaselineTracker(window_size=3)
        for value in (100, 100, 100):
            tracker.update(buddy(value))

        result = tracker.update(buddy(80))
        self.assertEqual(result.state, "TRACKING")
        self.assertEqual(result.change_pct, -20.0)

    def test_positive_change(self):
        tracker = HighOrderBaselineTracker(window_size=3)
        for value in (100, 100, 100):
            tracker.update(buddy(value))

        result = tracker.update(buddy(120))
        self.assertEqual(result.change_pct, 20.0)

    def test_unstable_window_rejected(self):
        tracker = HighOrderBaselineTracker(
            window_size=3,
            stability_pct=10,
        )
        tracker.update(buddy(100))
        tracker.update(buddy(100))
        result = tracker.update(buddy(150))

        self.assertEqual(result.state, "BASELINE_REJECTED")
        self.assertIsNone(tracker.baseline_blocks)

    def test_zero_baseline_rejected(self):
        tracker = HighOrderBaselineTracker(window_size=3)
        for _ in range(3):
            result = tracker.update(buddy(0))

        self.assertEqual(result.state, "BASELINE_REJECTED")
        self.assertIsNone(result.change_pct)
        self.assertIsNone(tracker.baseline_blocks)

    def test_invalid_sample_resets_tracker(self):
        tracker = HighOrderBaselineTracker(window_size=3)
        for value in (100, 100, 100):
            tracker.update(buddy(value))

        result = tracker.update([100, -1])
        self.assertEqual(result.state, "RESET_INVALID_SAMPLE")
        self.assertIsNone(tracker.baseline_blocks)

    def test_too_few_orders_rejected(self):
        tracker = HighOrderBaselineTracker()
        result = tracker.update([1, 2, 3])

        self.assertEqual(result.state, "RESET_INVALID_SAMPLE")
        self.assertIsNone(result.change_pct)

    def test_invalid_configuration_rejected(self):
        with self.assertRaises(ValueError):
            HighOrderBaselineTracker(window_size=1)

        with self.assertRaises(ValueError):
            HighOrderBaselineTracker(target_order=-1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
