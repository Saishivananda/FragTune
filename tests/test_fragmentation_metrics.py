import unittest

from fragmentation_metrics import (
    low_order_free_pages_pct,
    blocks_at_or_above_order,
)


class TestFragmentationMetrics(unittest.TestCase):
    def test_page_weighting(self):
        # One order-0 block has 1 page; one order-1 block has 2 pages.
        self.assertEqual(low_order_free_pages_pct([1, 1], 1), 33.33)

    def test_target_order_count(self):
        self.assertEqual(blocks_at_or_above_order([5, 4, 3, 2], 2), 5)

    def test_zero_free_blocks(self):
        self.assertEqual(low_order_free_pages_pct([0, 0, 0], 1), 0.0)
        self.assertEqual(blocks_at_or_above_order([0, 0, 0], 1), 0)

    def test_invalid_negative_count(self):
        with self.assertRaises(ValueError):
            low_order_free_pages_pct([2, -1, 3], 1)

    def test_empty_input(self):
        with self.assertRaises(ValueError):
            blocks_at_or_above_order([], 0)

    def test_invalid_target_order(self):
        with self.assertRaises(ValueError):
            low_order_free_pages_pct([1, 2], 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
