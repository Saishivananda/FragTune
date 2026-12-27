import unittest

from counter_delta_analysis import (
    find_counter_delta_columns,
    summarize_deltas,
)


class TestCounterDeltaAnalysis(unittest.TestCase):
    def test_all_zero_deltas(self):
        result = summarize_deltas(
            [{"counter_delta": "0"}, {"counter_delta": "0"}],
            "counter_delta",
        )
        self.assertEqual(result, {
            "recorded": 2,
            "positive": 0,
            "zero": 2,
            "negative": 0,
            "missing": 0,
            "recorded_delta_sum": 0,
        })

    def test_positive_increments(self):
        result = summarize_deltas(
            [{"counter_delta": "2"}, {"counter_delta": "5"}],
            "counter_delta",
        )
        self.assertEqual(result["positive"], 2)
        self.assertEqual(result["recorded_delta_sum"], 7)

    def test_missing_first_sample(self):
        result = summarize_deltas(
            [{"counter_delta": ""}, {"counter_delta": "3"}],
            "counter_delta",
        )
        self.assertEqual(result["missing"], 1)
        self.assertEqual(result["recorded"], 1)

    def test_negative_delta_is_counted(self):
        result = summarize_deltas(
            [{"counter_delta": "-4"}],
            "counter_delta",
        )
        self.assertEqual(result["negative"], 1)
        self.assertEqual(result["recorded_delta_sum"], -4)

    def test_malformed_values_are_missing(self):
        result = summarize_deltas(
            [
                {"counter_delta": "not-a-number"},
                {"counter_delta": None},
                {},
            ],
            "counter_delta",
        )
        self.assertEqual(result["missing"], 3)
        self.assertEqual(result["recorded"], 0)

    def test_empty_rows(self):
        result = summarize_deltas([], "counter_delta")
        self.assertEqual(result["recorded"], 0)
        self.assertEqual(result["missing"], 0)
        self.assertEqual(result["recorded_delta_sum"], 0)

    def test_finds_only_compact_and_thp_delta_columns(self):
        rows = [{
            "compact_success_delta": "0",
            "thp_fault_alloc_delta": "1",
            "memory_pressure_pct": "10.2",
            "compact_success": "100",
        }]
        self.assertEqual(
            find_counter_delta_columns(rows),
            ["compact_success_delta", "thp_fault_alloc_delta"],
        )


if __name__ == "__main__":
    unittest.main()
