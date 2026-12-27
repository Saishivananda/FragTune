"""Tests for dashboard.py backend and HTTP endpoints."""

import json
import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from dashboard import DashboardState, create_server, is_loopback_host, policy_config


PROJECT_LOGS = Path(__file__).resolve().parent.parent / "logs"


class TestDashboardStateAndHTTP(unittest.TestCase):
    def test_sample_overview_preserves_fail_closed_boundaries(self):
        state = DashboardState(log_dir=PROJECT_LOGS)
        overview = state.sample_overview()
        self.assertEqual(overview["policy"]["action"], "NO_KERNEL_WRITE")
        self.assertEqual(overview["readiness"]["controller_mode"], "OBSERVE_ONLY")
        self.assertIsNone(overview["telemetry"]["thp_demand_score"])
        self.assertIsNone(overview["telemetry"]["compaction_cost_score"])
        self.assertEqual(len(overview["live_history"]), 1)

    def test_list_and_read_monitor_log_and_reject_traversal(self):
        state = DashboardState(log_dir=PROJECT_LOGS)
        logs = state.list_logs()
        self.assertTrue(logs["monitor"])
        data = state.read_monitor_log(logs["monitor"][0])
        self.assertGreater(data["row_count"], 0)
        self.assertIn("thp_demand_score", data["rows"][0])
        self.assertIn("compaction_cost_score", data["rows"][0])
        with self.assertRaises(ValueError):
            state.read_monitor_log("../controller_v6.py")

    def test_analyses_separate_scopes_and_load_real_logs(self):
        state = DashboardState(log_dir=PROJECT_LOGS)
        ctrl = state.controlled_analysis()
        thp = state.thp_analysis()
        audit = state.audit_analysis()
        self.assertGreater(len(ctrl["runs"]), 0)
        scopes = {r["scope"] for r in ctrl["runs"]}
        self.assertIn("all_zones", scopes)
        self.assertGreater(len(thp["groups"]), 0)
        self.assertGreater(len(audit["audits"]), 0)

    def test_http_endpoints_serve_html_and_json(self):
        server, _ = create_server(host="127.0.0.1", port=0, log_dir=PROJECT_LOGS)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with urlopen(f"http://127.0.0.1:{port}/", timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                html = resp.read().decode("utf-8")
                self.assertIn("FragTune", html)

            with urlopen(f"http://127.0.0.1:{port}/api/overview", timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                payload = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(payload["policy"]["action"], "NO_KERNEL_WRITE")

            with urlopen(f"http://127.0.0.1:{port}/api/logs", timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                logs = json.loads(resp.read().decode("utf-8"))
                self.assertIn("monitor", logs)
                self.assertIn("workloads", logs)

            with urlopen(f"http://127.0.0.1:{port}/api/analysis/workloads", timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                workloads = json.loads(resp.read().decode("utf-8"))
                self.assertIn("workloads", workloads)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)


class TestDashboardImprovements(unittest.TestCase):
    def test_policy_config_matches_controller_constants(self):
        import controller_v6 as v6
        cfg = policy_config()
        self.assertEqual(cfg["weights"], v6.WEIGHTS)
        self.assertAlmostEqual(sum(cfg["weights"].values()), 1.0)
        self.assertEqual(cfg["cost_brake_threshold"], v6.COST_BRAKE_THRESHOLD)
        self.assertFalse(cfg["dashboard_actuates"])

    def test_paired_analysis_from_real_log(self):
        state = DashboardState(log_dir=PROJECT_LOGS)
        data = state.paired_analysis()
        if not list(PROJECT_LOGS.glob("paired_trials_*.json")):
            self.skipTest("no paired_trials logs present")
        rep = data["reports"][-1]
        self.assertTrue({"static-0", "static-default", "static-80", "adaptive"}.issubset(set(rep["arms"])))
        self.assertGreaterEqual(rep["pairs"], 1)
        self.assertTrue(rep["tests"])
        for t in rep["tests"]:
            self.assertTrue(0.0 <= t["p_value"] <= 1.0)
            self.assertEqual(t["baseline"], "static-default")
        self.assertIn("static-default", state.paired_csv(rep))
        self.assertTrue(rep["caveats"])

    def test_paired_pairing_by_index_counts_skips(self):
        from dashboard import summarize_paired_report
        def trial(arm, idx, lat):
            return {"trial_type": arm, "pair_index": idx, "compaction_cpu_seconds": 0.1,
                    "workload_summary": {"thp_allocation_latency_ms": lat, "thp_success_rate": 0.5, "compact_stall": 1},
                    "monitor_summary": {"sample_count": 10, "blocked_missing_samples": 0, "kernel_writes": 0}}
        trials = [trial("static-default", i, 100 + i) for i in range(3)]
        trials += [trial("adaptive", 0, 110), trial("adaptive", 2, 130)]  # pair 1 missing
        rep = summarize_paired_report({"trials": trials, "plan": {}, "comparison": {}}, "x.json")
        t = [x for x in rep["tests"] if x["arm"] == "adaptive" and x["metric"] == "latency_ms"][0]
        self.assertEqual(t["n_pairs"], 2)
        self.assertEqual(t["skipped_pairs"], 1)

    def test_monitor_log_exposes_actuator_fields(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            shutil.copy(next(PROJECT_LOGS.glob("controller_v6_observe_20261122_042936*.csv")), tmp)
            state = DashboardState(log_dir=tmp)
            rows = state.read_monitor_log(state.list_logs()["monitor"][0])["rows"]
            self.assertIn("actuator_status", rows[0])
            self.assertTrue(any(r["kernel_interfaces_written"] for r in rows))
        finally:
            shutil.rmtree(tmp)

    def test_loopback_guard(self):
        self.assertTrue(is_loopback_host("127.0.0.1"))
        self.assertTrue(is_loopback_host("::1"))
        self.assertFalse(is_loopback_host("0.0.0.0"))
        with self.assertRaises(ValueError):
            create_server(host="0.0.0.0", port=0, log_dir=PROJECT_LOGS)

    def test_http_headers_etag_csv_and_healthz(self):
        server, _ = create_server(host="127.0.0.1", port=0, log_dir=PROJECT_LOGS)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{port}"
        try:
            with urlopen(base + "/", timeout=5) as resp:
                self.assertIn("default-src 'none'", resp.headers["Content-Security-Policy"])
                self.assertEqual(resp.headers["X-Content-Type-Options"], "nosniff")
            with urlopen(base + "/healthz", timeout=5) as resp:
                self.assertTrue(json.loads(resp.read())["read_only"])
            with urlopen(base + "/api/config", timeout=5) as resp:
                tag = resp.headers["ETag"]
                self.assertTrue(tag)
            with self.assertRaises(HTTPError) as cm:
                urlopen(Request(base + "/api/config", headers={"If-None-Match": tag}), timeout=5)
            self.assertEqual(cm.exception.code, 304)
            if list(PROJECT_LOGS.glob("paired_trials_*.json")):
                with urlopen(base + "/api/analysis/paired?format=csv", timeout=5) as resp:
                    self.assertIn("text/csv", resp.headers["Content-Type"])
                    self.assertIn("attachment", resp.headers["Content-Disposition"])
                    self.assertIn("static-default", resp.read().decode())
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_frontend_escapes_and_uses_served_config(self):
        html = (Path(__file__).resolve().parent.parent / "src" / "dashboard_static" / "index.html").read_text(encoding="utf-8")
        self.assertIn("const esc =", html)
        self.assertIn("/api/analysis/paired", html)
        self.assertNotIn("<td>0.30</td>", html)  # no stale hard-coded weights
        self.assertIn("sourceBadge", html)
        self.assertIn("adaptive-v7", html)
        self.assertIn("pairedCaveats", html)

    def test_five_arm_paired_summary_and_mixed_workload_mode(self):
        from analyze_policy_comparison import ARMS
        from dashboard import summarize_paired_report

        trials = []
        for idx in range(3):
            for offset, arm in enumerate(ARMS):
                trials.append({
                    "trial_type": arm,
                    "pair_index": idx,
                    "compaction_cpu_seconds": 0.1 + offset * 0.02,
                    "workload_summary": {
                        "thp_allocation_latency_ms": 100.0 + offset * 5.0 + idx,
                        "thp_success_rate": 0.8 + offset * 0.02,
                        "compact_stall": offset,
                    },
                    "monitor_summary": {
                        "sample_count": 10,
                        "blocked_missing_samples": 1 if "adaptive" in arm else 0,
                        "kernel_writes": 2 if "adaptive" in arm else 0,
                    },
                })
        rep = summarize_paired_report(
            {
                "trials": trials,
                "plan": {
                    "workload_mode": "mixed",
                    "stress_fraction": 0.6,
                    "low_floor": 20,
                    "min_change_interval_seconds": 15.0,
                },
                "comparison": {},
            },
            "paired_trials_test.json",
        )
        self.assertEqual(set(rep["arms"].keys()), set(ARMS))
        self.assertEqual(rep["workload_mode"], "mixed")
        self.assertEqual(rep["low_floor"], 20)
        self.assertEqual(len(rep["tests"]), 12)  # 4 non-baseline arms x 3 metrics
        self.assertTrue(all("p_adjusted_holm" in t for t in rep["tests"]))
        self.assertIn("adaptive-v7", DashboardState.paired_csv(rep))
        self.assertTrue(rep["caveats"])


if __name__ == "__main__":
    unittest.main()
