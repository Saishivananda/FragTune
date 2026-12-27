import csv
import tempfile
import unittest
from pathlib import Path

import analyze_controlled_experiments_v2 as analyzer


class TestControlledExperimentAnalyzerV2(unittest.TestCase):
    def test_sample_rows_support_current_and_historical_schemas(self):
        rows = [
            {"record_type": "EVENT", "memory_pressure_pct": ""},
            {"record_type": "SAMPLE", "memory_pressure_pct": "12"},
            {"record_type": "", "memory_pressure_pct": "13"},
            {"record_type": "", "memory_pressure_pct": ""},
            {"record_type": None, "memory_pressure_pct": None},
        ]
        self.assertEqual(len(analyzer.sample_rows(rows)), 2)

    def test_finite_values_skips_malformed_and_nonfinite_measurements(self):
        rows = [
            {"metric": "1.25"},
            {"metric": "nan"},
            {"metric": "inf"},
            {"metric": "bad"},
            {},
        ]
        self.assertEqual(analyzer.finite_values(rows, "metric"), [1.25])

    def test_analysis_handles_missing_baseline_and_malformed_metrics(self):
        rows = [
            {
                "record_type": "SAMPLE",
                "phase": "BASELINE",
                "memory_pressure_pct": "bad",
                "blocks_at_or_above_order_9": "0",
                "low_order_free_pages_pct": "2",
            },
            {
                "record_type": "SAMPLE",
                "phase": "WORKLOAD",
                "memory_pressure_pct": "12",
                "blocks_at_or_above_order_9": "10",
                "low_order_free_pages_pct": "3",
                "thp_fault_alloc_delta": "4",
            },
        ]
        result = analyzer.analyze_rows(rows)

        self.assertEqual(result["measurement_count"], 2)
        self.assertIsNone(
            result["baseline_relative_high_order_change_pct"]["workload"]
        )
        self.assertEqual(
            result["counter_deltas"]["WORKLOAD"]["thp_fault_alloc_delta"]["positive"],
            1,
        )
        self.assertIn("unavailable", analyzer.render_analysis({**result, "path": "x.csv"}))

    def test_analyze_file_ignores_event_rows_and_never_needs_output_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "controlled_experiment_sample.csv"
            fields = [
                "record_type", "phase", "memory_pressure_pct",
                "blocks_at_or_above_order_9", "low_order_free_pages_pct",
            ]
            with path.open("w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=fields)
                writer.writeheader()
                writer.writerow({"record_type": "EVENT", "phase": "BASELINE"})
                writer.writerow({
                    "record_type": "SAMPLE",
                    "phase": "BASELINE",
                    "memory_pressure_pct": "10",
                    "blocks_at_or_above_order_9": "100",
                    "low_order_free_pages_pct": "20",
                })

            result = analyzer.analyze_file(path)

            self.assertNotIn("error", result)
            self.assertEqual(result["measurement_count"], 1)
            self.assertEqual(result["phases"]["BASELINE"]["sample_count"], 1)
            self.assertFalse((Path(directory) / "report.txt").exists())

    def test_missing_file_is_reported_without_raising(self):
        result = analyzer.analyze_file(Path("/definitely/missing/experiment.csv"))
        self.assertIn("error", result)


if __name__ == "__main__":
    unittest.main(verbosity=2)
