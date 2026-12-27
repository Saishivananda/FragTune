"""Unit and HTTP integration tests for the FragTune closed-loop simulator."""

import json
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from dashboard import create_server
from simulator import FragTuneSimulator


PROJECT_LOGS = Path(__file__).resolve().parent.parent / "logs"


class TestFragTuneSimulator(unittest.TestCase):
    def test_initial_state_is_ready_and_has_comparison(self):
        sim = FragTuneSimulator()
        st = sim.state()
        self.assertEqual(st["mode"], "simulation")
        self.assertTrue(st["readiness"]["score_inputs_ready"])
        self.assertEqual(st["telemetry"]["baseline"]["state"], "TRACKING")
        self.assertEqual(len(st["telemetry"]["free_blocks_by_order"]), 11)
        self.assertIn("baseline_comparison", st["simulation"])
        self.assertEqual(st["simulation"]["tick"], 1)

    def test_mixed_pressure_escalates_and_updates_proactiveness(self):
        sim = FragTuneSimulator()
        sim.configure({"scenario": "mixed_pressure", "policy": "adaptive_v6", "cooldown_seconds": 5.0})
        st = sim.step(12)
        self.assertIn(st["policy"]["mode"], ("MEDIUM", "HIGH"))
        self.assertGreaterEqual(st["simulation"]["proactiveness"], 40)
        self.assertGreater(st["simulation"]["metrics"]["mode_changes"], 0)
        self.assertGreater(st["simulation"]["metrics"]["kernel_writes"], 0)

    def test_cost_brake_caps_or_steps_down_high_mode(self):
        sim = FragTuneSimulator()
        sim.configure({"scenario": "mixed_pressure", "policy": "adaptive_v6", "cooldown_seconds": 5.0})
        sim.step(12)
        # Now inject high compaction cost >= 60
        st = sim.configure({"overrides": {"compaction_cost_score": 82.0}, "action": "step", "steps": 4})
        self.assertTrue(st["policy_detail"]["cost_brake_active"])
        self.assertNotEqual(st["policy"]["mode"], "HIGH")
        self.assertLessEqual(st["simulation"]["proactiveness"], 40)

    def test_static_policies_hold_fixed_proactiveness(self):
        sim = FragTuneSimulator()
        sim.configure({"scenario": "fragmentation", "policy": "static_0"})
        st0 = sim.step(6)
        self.assertEqual(st0["simulation"]["proactiveness"], 0)

        sim.configure({"policy": "static_80"})
        st80 = sim.step(6)
        self.assertEqual(st80["simulation"]["proactiveness"], 80)
        self.assertGreater(
            st80["telemetry"]["high_order_blocks"],
            st0["telemetry"]["high_order_blocks"],
        )

    def test_cooldown_blocks_rapid_rewrite(self):
        sim = FragTuneSimulator()
        sim.configure({"scenario": "mixed_pressure", "policy": "adaptive_v6", "cooldown_seconds": 60.0})
        # Escalate LOW -> MEDIUM (applies 40), then continue toward HIGH within 60s
        saw_cooldown = False
        for _ in range(12):
            st = sim.step(1)
            if st["policy_detail"]["actuator_status"] == "SIM_COOLDOWN":
                saw_cooldown = True
                break
        self.assertTrue(saw_cooldown)

    def test_http_sim_endpoints_and_validation(self):
        server, _ = create_server(host="127.0.0.1", port=0, log_dir=PROJECT_LOGS)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{port}"
        try:
            with urlopen(f"{base}/api/sim/state", timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                s1 = json.loads(resp.read())
            with urlopen(f"{base}/api/sim/state", timeout=5) as resp:
                s2 = json.loads(resp.read())
            self.assertEqual(s1["simulation"]["tick"], s2["simulation"]["tick"])

            with urlopen(f"{base}/api/sim/state?advance=1", timeout=5) as resp:
                s3 = json.loads(resp.read())
            self.assertGreater(s3["simulation"]["tick"], s2["simulation"]["tick"])

            req = Request(
                f"{base}/api/sim/control",
                data=json.dumps({"action": "inject", "inject_kind": "frag_spike"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urlopen(req, timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                s4 = json.loads(resp.read())
            self.assertGreater(s4["simulation"]["tick"], s3["simulation"]["tick"])

            bad_req = Request(
                f"{base}/api/sim/control",
                data=b"[]",
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with self.assertRaises(HTTPError) as cm:
                urlopen(bad_req, timeout=5)
            self.assertEqual(cm.exception.code, 400)

            # Live /api/overview remains read-only and fail-closed
            with urlopen(f"{base}/api/overview", timeout=5) as resp:
                ov = json.loads(resp.read())
            self.assertEqual(ov["policy"]["action"], "NO_KERNEL_WRITE")
            self.assertIsNone(ov["telemetry"]["thp_demand_score"])
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_adaptive_v7_asymmetric_dwell_in_simulator(self):
        sim = FragTuneSimulator()
        st = sim.configure({"scenario": "thp_burst", "policy": "adaptive_v7", "cooldown_seconds": 5.0, "action": "step", "steps": 2})
        self.assertEqual(st["policy_detail"]["v7_up_dwell_samples"], 1)
        self.assertEqual(st["policy_detail"]["v7_down_dwell_samples"], 5)
        self.assertEqual(st["policy"]["mode"], "HIGH")

        # Brief idle period (2 samples) must not drop below HIGH because down dwell is 5
        st_idle = sim.configure({"scenario": "idle", "action": "step", "steps": 2})
        self.assertEqual(st_idle["policy"]["mode"], "HIGH")
        self.assertEqual(st_idle["policy_detail"]["min_dwell_samples"], 5)


if __name__ == "__main__":
    unittest.main()
