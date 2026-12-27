import csv
import tempfile
import unittest
from pathlib import Path

import evaluate_controller_v6_offline as evaluator


def row(value):
    return {name: value for name in evaluator.SIGNALS}


class TestOfflineControllerReplay(unittest.TestCase):
    def test_synthetic_suite_checks_dwell_missing_data_and_safe_action(self):
        report = evaluator.summarize_suite(
            [
                (name, evaluator.replay_trace(rows))
                for name, rows in evaluator.synthetic_traces().items()
            ],
            "synthetic policy scenarios",
        )
        by_name = {run["name"]: run for run in report["runs"]}

        self.assertEqual(
            by_name["upward-dwell-and-stepwise-modes"]["transition_count"], 2
        )
        self.assertEqual(
            by_name["downward-dwell-and-stepwise-modes"]["transition_count"], 4
        )
        self.assertEqual(
            by_name["missing-data-resets-dwell"]["transition_count"], 1
        )
        self.assertEqual(
            by_name["missing-data-resets-dwell"][
                "missing_or_invalid_sample_count"
            ],
            1,
        )
        self.assertEqual(report["kernel_writes"], 0)

    def test_csv_loading_preserves_missing_and_replays(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "trace.csv"
            with path.open("w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=evaluator.SIGNALS)
                writer.writeheader()
                writer.writerow(row(10))
                missing = row(80)
                missing["compaction_cost_score"] = ""
                writer.writerow(missing)

            trace = evaluator.load_trace(path)
            result = evaluator.replay_trace(trace)

        self.assertEqual(len(trace), 2)
        self.assertIsNone(trace[1]["compaction_cost_score"])
        self.assertEqual(result["missing_or_invalid_sample_count"], 1)
        self.assertEqual(result["kernel_writes"], 0)

    def test_missing_required_column_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "incomplete.csv"
            path.write_text("pressure_pct\n10\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "lacks required columns"):
                evaluator.load_trace(path)

    def test_empty_trace_is_reported_without_mode_samples(self):
        result = evaluator.replay_trace([])
        self.assertEqual(result["sample_count"], 0)
        self.assertEqual(result["mode_sample_counts"], {})
        self.assertEqual(result["kernel_writes"], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
