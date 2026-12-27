"""Tests for plot_results.py and sensitivity_analysis.py."""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

import plot_results
import sensitivity_analysis


class TestPlotAndSensitivity(unittest.TestCase):
    def test_plot_results_prints_no_data_yet_when_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            log_dir = Path(tmp) / "logs"
            out_dir = Path(tmp) / "figs"
            log_dir.mkdir()
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = plot_results.main(["--log-dir", str(log_dir), "--out-dir", str(out_dir)])
            self.assertEqual(code, 0)
            self.assertIn("no data yet", buf.getvalue())

    def test_plot_results_generates_svgs_from_valid_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            log_dir = Path(tmp) / "logs"
            out_dir = Path(tmp) / "figs"
            log_dir.mkdir()
            (log_dir / "paired_trials_test.json").write_text(json.dumps({
                "comparison": {
                    "by_arm": {
                        "static-0": {"trial_count": 2, "latency_ms": {"median": 80.0}, "thp_success_rate": {"median": 0.7}, "compaction_cpu_seconds": {"median": 0.2}},
                        "static-default": {"trial_count": 2, "latency_ms": {"median": 75.0}, "thp_success_rate": {"median": 0.8}, "compaction_cpu_seconds": {"median": 0.3}},
                        "static-80": {"trial_count": 2, "latency_ms": {"median": 90.0}, "thp_success_rate": {"median": 0.9}, "compaction_cpu_seconds": {"median": 0.8}},
                        "adaptive": {"trial_count": 2, "latency_ms": {"median": 70.0}, "thp_success_rate": {"median": 0.95}, "compaction_cpu_seconds": {"median": 0.4}},
                    }
                }
            }), encoding="utf-8")
            (log_dir / "controller_v6_observe_test.csv").write_text(
                "elapsed_seconds,score,mode,actuator_value\n0.0,10.0,LOW,10\n2.0,45.0,MEDIUM,20\n",
                encoding="utf-8",
            )
            code = plot_results.main(["--log-dir", str(log_dir), "--out-dir", str(out_dir)])
            self.assertEqual(code, 0)
            self.assertTrue((out_dir / "four_arm_comparison.svg").is_file())
            self.assertTrue((out_dir / "adaptive_timeseries.svg").is_file())

    def test_sensitivity_analysis_generates_markdown(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_md = Path(tmp) / "sensitivity.md"
            code = sensitivity_analysis.main([
                "--log-dir", str(Path(__file__).resolve().parent.parent / "logs"),
                "--pattern", "controller_v6_observe_20261124_*.csv",
                "--out-file", str(out_md),
            ])
            self.assertEqual(code, 0)
            text = out_md.read_text(encoding="utf-8")
            self.assertIn("baseline", text)
            self.assertIn("thresholds_+20%", text)
            self.assertIn("drop_pressure", text)
            self.assertIn("drop_compaction_cost_brake", text)
            self.assertIn("matched `32` files", text)

    def test_make_report_regenerates_figures_sensitivity_and_summary(self):
        import make_report
        with tempfile.TemporaryDirectory() as tmp:
            log_dir = Path(tmp) / "logs"
            docs_dir = Path(tmp) / "docs"
            log_dir.mkdir()
            (log_dir / "paired_trials_test.json").write_text(json.dumps({
                "trials": [
                    {"pair_index": 0, "trial_type": "static-default", "compaction_cpu_seconds": 0.2,
                     "workload_summary": {"thp_allocation_latency_ms": 100.0, "thp_success_rate": 0.8, "compact_stall": 5}},
                    {"pair_index": 0, "trial_type": "adaptive", "compaction_cpu_seconds": 0.25,
                     "workload_summary": {"thp_allocation_latency_ms": 95.0, "thp_success_rate": 0.85, "compact_stall": 4}},
                ],
                "comparison": {"by_arm": {
                    "static-default": {"trial_count": 1, "latency_ms": {"median": 100.0, "minimum": 100.0, "maximum": 100.0}, "thp_success_rate": {"median": 0.8}, "total_compact_stalls": 5, "compaction_cpu_seconds": {"median": 0.2, "minimum": 0.2, "maximum": 0.2}, "total_mode_changes": 0, "total_kernel_writes": 0},
                    "adaptive": {"trial_count": 1, "latency_ms": {"median": 95.0, "minimum": 95.0, "maximum": 95.0}, "thp_success_rate": {"median": 0.85}, "total_compact_stalls": 4, "compaction_cpu_seconds": {"median": 0.25, "minimum": 0.25, "maximum": 0.25}, "total_mode_changes": 1, "total_kernel_writes": 1},
                }},
            }), encoding="utf-8")
            (log_dir / "controller_v6_observe_test.csv").write_text(
                "elapsed_seconds,memory_pressure_pct,high_order_loss_pct,low_order_free_pages_pct,thp_demand_score,compaction_cost_score,score,mode,state,actuator_status,actuator_value\n"
                "0.0,20.0,10.0,10.0,5.0,5.0,13.75,MEDIUM,OBSERVE_ONLY,UNCHANGED,20\n"
                "2.0,45.0,30.0,20.0,15.0,10.0,31.5,MEDIUM,OBSERVE_ONLY,UNCHANGED,20\n",
                encoding="utf-8",
            )
            rc = make_report.main(["--log-dir", str(log_dir), "--docs-dir", str(docs_dir)])
            self.assertEqual(rc, 0)
            self.assertTrue((docs_dir / "figures" / "four_arm_comparison.svg").is_file())
            self.assertTrue((docs_dir / "figures" / "adaptive_timeseries.svg").is_file())
            self.assertTrue((docs_dir / "sensitivity.md").is_file())
            self.assertTrue((docs_dir / "paired_summary.md").is_file())


if __name__ == "__main__":
    unittest.main()
