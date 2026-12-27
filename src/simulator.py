#!/usr/bin/env python3
"""Closed-loop Linux memory fragmentation & proactive compaction simulator.

Drives real FragTune components (HighOrderBaselineTracker, fragmentation_metrics,
AdaptivePolicy V6, and AdaptivePolicyV7) against a simulated Linux buddy allocator
and kcompactd compaction model so every controller transition, dwell streak,
cost-brake activation, and sysctl actuation is visibly reflected in the dashboard
without touching host kernel interfaces.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from baseline_tracker import HighOrderBaselineTracker
import controller_v6 as v6
from controller_v6 import AdaptivePolicy, Telemetry
from controller_v7 import AdaptivePolicyV7
from fragmentation_metrics import blocks_at_or_above_order, low_order_free_pages_pct


TOTAL_PAGES = 450_000  # ~1.72 GiB modeled zone capacity (4 KiB pages)
SIM_INTERVAL_SECONDS = 5.0
BASELINE_BLOCKS = [1800, 1400, 1100, 850, 620, 440, 310, 220, 160, 260, 75]
PROACTIVENESS_LEVELS = {"LOW": 10, "MEDIUM": 40, "HIGH": 80}

SCENARIOS: dict[str, dict[str, Any]] = {
    "cycle": {
        "label": "Auto Demo Cycle (All Phases)",
        "description": "Cycles through Idle -> Frag & THP Burst -> Compaction Cost Spike -> Recovery.",
    },
    "idle": {
        "label": "Low-Pressure Idle",
        "description": "Minimal allocation/free churn and low THP demand; controller settles to LOW.",
    },
    "fragmentation": {
        "label": "Repeated Alloc/Free Fragmentation",
        "description": "Alternating page alloc/free scatters order-9/10 blocks into orders 0-3.",
    },
    "thp_burst": {
        "label": "THP / Large-Allocation Burst",
        "description": "Heavy MADV_HUGEPAGE demand consuming 2 MiB order-9+ blocks.",
    },
    "mixed_pressure": {
        "label": "Mixed Lifetimes + High Pressure",
        "description": "High memory pressure + fragmentation + THP demand driving LOW -> MEDIUM -> HIGH.",
    },
    "cost_thrash": {
        "label": "Compaction Thrashing (Cost Brake)",
        "description": "Unmovable/pinned pages spike compaction cost >= 60, triggering the cost brake.",
    },
}

POLICIES: dict[str, dict[str, Any]] = {
    "adaptive_v6": {"label": "FragTune V6 (Adaptive + 3-Sample Dwell + Cost Brake)", "static_value": None},
    "adaptive_v7": {"label": "FragTune V7 (Fast-Up / Slow-Down + Cost Brake)", "static_value": None},
    "static_0": {"label": "Baseline: Static 0 (Proactive Compaction Off)", "static_value": 0},
    "static_20": {"label": "Baseline: Static Default (20)", "static_value": 20},
    "static_80": {"label": "Baseline: Static Aggressive (80)", "static_value": 80},
}


def _clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, val))


def _scenario_drivers(scenario: str, tick: int) -> dict[str, Any]:
    """Return target workload drivers for the given scenario and simulation tick."""
    if scenario == "cycle":
        phase = tick % 24
        if phase < 5:
            return {
                "phase_name": "Phase 1: Low-Pressure Idle",
                "pressure_pct": 25.0,
                "frag_intensity": 8.0,
                "thp_demand": 8.0,
                "unmovable_ratio": 0.08,
            }
        if phase < 12:
            return {
                "phase_name": "Phase 2: Fragmentation + THP Burst",
                "pressure_pct": 74.0,
                "frag_intensity": 76.0,
                "thp_demand": 82.0,
                "unmovable_ratio": 0.14,
            }
        if phase < 18:
            return {
                "phase_name": "Phase 3: High Compaction Cost (Brake Test)",
                "pressure_pct": 76.0,
                "frag_intensity": 78.0,
                "thp_demand": 80.0,
                "unmovable_ratio": 0.86,
            }
        return {
            "phase_name": "Phase 4: Recovery & Cooldown",
            "pressure_pct": 24.0,
            "frag_intensity": 6.0,
            "thp_demand": 8.0,
            "unmovable_ratio": 0.08,
        }

    presets = {
        "idle": {
            "phase_name": "Low-Pressure Idle",
            "pressure_pct": 24.0,
            "frag_intensity": 8.0,
            "thp_demand": 6.0,
            "unmovable_ratio": 0.08,
        },
        "fragmentation": {
            "phase_name": "Alloc/Free Fragmentation Stress",
            "pressure_pct": 52.0,
            "frag_intensity": 78.0,
            "thp_demand": 42.0,
            "unmovable_ratio": 0.18,
        },
        "thp_burst": {
            "phase_name": "THP Allocation Burst",
            "pressure_pct": 58.0,
            "frag_intensity": 55.0,
            "thp_demand": 88.0,
            "unmovable_ratio": 0.14,
        },
        "mixed_pressure": {
            "phase_name": "Mixed Lifetimes + High Pressure",
            "pressure_pct": 79.0,
            "frag_intensity": 80.0,
            "thp_demand": 84.0,
            "unmovable_ratio": 0.15,
        },
        "cost_thrash": {
            "phase_name": "Pinned Pages / Compaction Thrashing",
            "pressure_pct": 74.0,
            "frag_intensity": 78.0,
            "thp_demand": 80.0,
            "unmovable_ratio": 0.88,
        },
    }
    return dict(presets.get(scenario, presets["idle"]))


def _synthesize_buddy_blocks(
    prev_blocks: list[int],
    target_pressure_pct: float,
    frag_intensity: float,
    proactiveness: int,
    unmovable_ratio: float,
) -> list[int]:
    """Compute next buddy-order counts (orders 0..10) under workload vs compaction.

    Fragmentation shifts free pages from orders 9-10 into orders 0-4.
    Proactive compaction (vm.compaction_proactiveness) coalesces orders 0-4
    back toward orders 7-10, attenuated by unmovable/pinned page ratio.
    """
    target_free_pages = max(20_000, int(TOTAL_PAGES * (1.0 - _clamp(target_pressure_pct, 5.0, 95.0) / 100.0)))
    compaction_power = (proactiveness / 80.0) * (1.0 - 0.62 * _clamp(unmovable_ratio, 0.0, 1.0))

    # Desired fraction of free pages residing in low orders (< order 9).
    frag_norm = _clamp(frag_intensity, 0.0, 100.0) / 100.0
    target_low_frac = _clamp(0.28 + 0.64 * frag_norm - 0.36 * compaction_power, 0.18, 0.96)

    prev_pages = [c * (2 ** o) for o, c in enumerate(prev_blocks)]
    prev_total = max(1, sum(prev_pages))
    prev_low_frac = sum(prev_pages[:9]) / prev_total

    # Smooth inertia so transitions are visibly gradual across ticks.
    alpha = 0.45
    next_total_pages = int(round(prev_total + alpha * (target_free_pages - prev_total)))
    next_low_frac = prev_low_frac + alpha * (target_low_frac - prev_low_frac)

    low_pages = int(round(next_total_pages * next_low_frac))
    high_pages = max(0, next_total_pages - low_pages)

    # Distribute low_pages across orders 0..8; higher fragmentation concentrates in orders 0..3.
    low_weights = [
        1.0 + 3.2 * frag_norm,
        1.0 + 2.8 * frag_norm,
        1.0 + 2.1 * frag_norm,
        1.0 + 1.4 * frag_norm,
        1.0 + 0.6 * frag_norm,
        1.0,
        0.95,
        0.9,
        0.85,
    ]
    w_sum = sum(low_weights)
    blocks = []
    for order, w in enumerate(low_weights):
        pages_for_order = low_pages * (w / w_sum)
        blocks.append(max(0, int(round(pages_for_order / (2 ** order)))))

    # Distribute high_pages across orders 9 (512 pages) and 10 (1024 pages).
    order9_pages = high_pages * 0.65
    order10_pages = high_pages * 0.35
    blocks.append(max(0, int(round(order9_pages / 512))))
    blocks.append(max(0, int(round(order10_pages / 1024))))
    return blocks


@dataclass
class _ArmState:
    """Internal state for one simulated controller arm."""

    tracker: HighOrderBaselineTracker = field(default_factory=lambda: HighOrderBaselineTracker(window_size=5))
    policy_v6: AdaptivePolicy = field(default_factory=AdaptivePolicy)
    policy_v7: AdaptivePolicyV7 = field(default_factory=AdaptivePolicyV7)
    blocks: list[int] = field(default_factory=lambda: list(BASELINE_BLOCKS))
    proactiveness: int = 10
    last_write_sim_time: Optional[float] = None
    actuator_status: str = "SIMULATED_INIT"
    compaction_cpu_total_s: float = 0.0
    compact_stalls_total: int = 0
    thp_alloc_total: int = 0
    thp_fallback_total: int = 0
    mode_changes: int = 0
    kernel_writes: int = 0
    last_latency_ms: float = 14.0
    last_thp_success_pct: float = 96.0
    last_score: Optional[float] = 18.0
    last_mode: str = "LOW"


class FragTuneSimulator:
    """Thread-safe closed-loop simulator backing the FragTune dashboard."""

    def __init__(self, history_limit: int = 120):
        self.history_limit = history_limit
        self.scenario: str = "cycle"
        self.policy_name: str = "adaptive_v6"
        self.running: bool = True
        self.speed: int = 1
        self.cooldown_seconds: float = 10.0
        self.tick: int = 0
        self.sim_time_s: float = 0.0
        self.overrides: dict[str, Optional[float]] = {
            "pressure_pct": None,
            "frag_intensity": None,
            "thp_demand_score": None,
            "compaction_cost_score": None,
        }
        self._pulse: Optional[dict[str, Any]] = None
        self._base_wall = datetime.now(timezone.utc).astimezone()
        self.history: list[dict[str, Any]] = []
        self.decision_log: list[dict[str, Any]] = []
        self.active: _ArmState = _ArmState()
        self.baseline: _ArmState = _ArmState(proactiveness=20)
        self._latest_payload: dict[str, Any] = {}
        self.reset()

    def _init_arm(self, arm: _ArmState, initial_proactiveness: int) -> None:
        arm.tracker = HighOrderBaselineTracker(window_size=5)
        arm.policy_v6 = AdaptivePolicy()
        arm.policy_v7 = AdaptivePolicyV7()
        arm.blocks = list(BASELINE_BLOCKS)
        arm.proactiveness = initial_proactiveness
        arm.last_write_sim_time = None
        arm.actuator_status = "SIMULATED_INIT"
        arm.compaction_cpu_total_s = 0.0
        arm.compact_stalls_total = 0
        arm.thp_alloc_total = 0
        arm.thp_fallback_total = 0
        arm.mode_changes = 0
        arm.kernel_writes = 0
        arm.last_latency_ms = 14.0
        arm.last_thp_success_pct = 96.0
        arm.last_score = 18.0
        arm.last_mode = "LOW"
        # Warm baseline tracker with 5 stable healthy samples so READY state is immediate.
        for _ in range(5):
            arm.tracker.update(list(BASELINE_BLOCKS))

    def reset(self) -> dict[str, Any]:
        self.tick = 0
        self.sim_time_s = 0.0
        self._pulse = None
        self._base_wall = datetime.now(timezone.utc).astimezone()
        self.history.clear()
        self.decision_log.clear()
        static_val = POLICIES[self.policy_name]["static_value"]
        init_pro = static_val if static_val is not None else PROACTIVENESS_LEVELS["LOW"]
        self.active = _ArmState()
        self.baseline = _ArmState()
        self._init_arm(self.active, init_pro)
        self._init_arm(self.baseline, 20)
        self._append_log("SIM_RESET", f"Simulator reset (scenario={self.scenario}, policy={self.policy_name})")
        return self.step(1)

    def _append_log(self, kind: str, message: str) -> None:
        ts = (self._base_wall + timedelta(seconds=self.sim_time_s)).isoformat(timespec="seconds")
        self.decision_log.append({
            "tick": self.tick,
            "timestamp": ts,
            "kind": kind,
            "message": message,
        })
        if len(self.decision_log) > 40:
            self.decision_log = self.decision_log[-40:]

    def configure(self, payload: dict[str, Any]) -> dict[str, Any]:
        action = payload.get("action")
        if "scenario" in payload and payload["scenario"] in SCENARIOS:
            new_scen = payload["scenario"]
            if new_scen != self.scenario:
                self.scenario = new_scen
                self._append_log("SCENARIO", f"Scenario switched to {SCENARIOS[new_scen]['label']}")
        if "policy" in payload and payload["policy"] in POLICIES:
            new_pol = payload["policy"]
            if new_pol != self.policy_name:
                self.policy_name = new_pol
                static_val = POLICIES[new_pol]["static_value"]
                if static_val is not None:
                    self.active.proactiveness = static_val
                    self.active.actuator_status = f"STATIC_{static_val}"
                self._append_log("POLICY", f"Controller switched to {POLICIES[new_pol]['label']}")
        if "speed" in payload and payload["speed"] in (1, 2, 5):
            self.speed = int(payload["speed"])
        if "cooldown_seconds" in payload:
            try:
                cd = float(payload["cooldown_seconds"])
                self.cooldown_seconds = _clamp(cd, 0.0, 120.0)
            except (TypeError, ValueError):
                pass
        if "overrides" in payload and isinstance(payload["overrides"], dict):
            for key in self.overrides:
                if key in payload["overrides"]:
                    val = payload["overrides"][key]
                    if val is None or val == "":
                        self.overrides[key] = None
                    else:
                        self.overrides[key] = round(_clamp(float(val), 0.0, 100.0), 1)

        if action == "start":
            self.running = True
        elif action == "pause":
            self.running = False
        elif action == "reset":
            return self.reset()
        elif action == "inject":
            kind = payload.get("inject_kind")
            self._apply_inject(str(kind))
            return self.step(1)
        elif action == "step":
            steps = int(payload.get("steps", 1) or 1)
            return self.step(max(1, min(20, steps)))

        return self.state()

    def _apply_inject(self, kind: str) -> None:
        if kind == "thp_burst":
            self._pulse = {"ticks_left": 5, "pressure_pct": 62.0, "frag_intensity": 65.0, "thp_demand": 92.0, "unmovable_ratio": 0.12}
            self._append_log("INJECT", "Injected 5-tick THP Allocation Burst (thp_demand=92)")
        elif kind == "frag_spike":
            # Immediately shatter half of order-9/10 blocks into orders 0-3 so buddy chart drops sharply.
            o9, o10 = self.active.blocks[9], self.active.blocks[10]
            split_pages = (o9 // 2) * 512 + (o10 // 2) * 1024
            self.active.blocks[9] -= o9 // 2
            self.active.blocks[10] -= o10 // 2
            self.active.blocks[0] += int(split_pages * 0.40)
            self.active.blocks[1] += int(split_pages * 0.30 / 2)
            self.active.blocks[2] += int(split_pages * 0.20 / 4)
            self.active.blocks[3] += int(split_pages * 0.10 / 8)
            self._pulse = {"ticks_left": 5, "pressure_pct": 66.0, "frag_intensity": 88.0, "thp_demand": 74.0, "unmovable_ratio": 0.15}
            self._append_log("INJECT", "Injected Fragmentation Spike (shattered 50% of order-9/10 blocks)")
        elif kind == "cost_spike":
            self._pulse = {"ticks_left": 5, "pressure_pct": 74.0, "frag_intensity": 76.0, "thp_demand": 80.0, "unmovable_ratio": 0.90, "force_cost": 78.0}
            self._append_log("INJECT", "Injected Compaction Thrashing Spike (cost >= 60 brake test)")
        elif kind == "recover":
            self._pulse = None
            for key in self.overrides:
                self.overrides[key] = None
            self.scenario = "idle"
            self._append_log("INJECT", "Cleared overrides & switched to Low-Pressure Idle recovery")

    def _effective_drivers(self) -> dict[str, Any]:
        drv = _scenario_drivers(self.scenario, self.tick)
        if self._pulse and self._pulse.get("ticks_left", 0) > 0:
            drv = dict(drv)
            for k in ("pressure_pct", "frag_intensity", "thp_demand", "unmovable_ratio", "force_cost"):
                if k in self._pulse:
                    drv[k] = self._pulse[k]
            drv["phase_name"] = "Injected Workload Pulse"
            self._pulse["ticks_left"] -= 1
            if self._pulse["ticks_left"] <= 0:
                self._pulse = None

        if self.overrides["pressure_pct"] is not None:
            drv["pressure_pct"] = self.overrides["pressure_pct"]
        if self.overrides["frag_intensity"] is not None:
            drv["frag_intensity"] = self.overrides["frag_intensity"]
        if self.overrides["thp_demand_score"] is not None:
            drv["thp_demand"] = self.overrides["thp_demand_score"]
        if self.overrides["compaction_cost_score"] is not None:
            drv["force_cost"] = self.overrides["compaction_cost_score"]
        return drv

    def _step_one_arm(
        self,
        arm: _ArmState,
        policy_kind: str,
        drv: dict[str, Any],
        is_primary: bool,
    ) -> dict[str, Any]:
        pressure_target = float(drv["pressure_pct"])
        frag_intensity = float(drv["frag_intensity"])
        thp_demand = round(_clamp(float(drv["thp_demand"]), 0.0, 100.0), 2)
        unmovable_ratio = float(drv["unmovable_ratio"])

        # 1. Update buddy allocator given current vm.compaction_proactiveness.
        arm.blocks = _synthesize_buddy_blocks(
            arm.blocks,
            target_pressure_pct=pressure_target,
            frag_intensity=frag_intensity,
            proactiveness=arm.proactiveness,
            unmovable_ratio=unmovable_ratio,
        )
        baseline_res = arm.tracker.update(arm.blocks)
        high_blocks = blocks_at_or_above_order(arm.blocks, 9)
        low_share = low_order_free_pages_pct(arm.blocks, 9)

        total_free_pages = sum(c * (2 ** o) for o, c in enumerate(arm.blocks))
        pressure_pct = round(_clamp((TOTAL_PAGES - total_free_pages) / TOTAL_PAGES * 100.0, 0.0, 99.0), 2)

        loss_pct = 0.0
        if baseline_res.ready and baseline_res.baseline_blocks and baseline_res.baseline_blocks > 0:
            loss_pct = round(_clamp((baseline_res.baseline_blocks - high_blocks) / baseline_res.baseline_blocks * 100.0, 0.0, 100.0), 2)

        # 2. Compute compaction work, cost, THP success, latency, and stalls.
        high_ratio = _clamp(high_blocks / 280.0, 0.0, 1.0)
        pro_norm = arm.proactiveness / 80.0
        frag_norm = frag_intensity / 100.0
        thp_norm = thp_demand / 100.0

        # Direct stalls occur when THP demand is active while high-order blocks are scarce and proactiveness is low.
        scarcity = max(0.0, 1.0 - high_ratio)
        stalls_delta = int(round(max(0.0, thp_norm * scarcity * (1.2 - 0.7 * pro_norm) * 8.0)))
        arm.compact_stalls_total += stalls_delta

        # THP allocation success vs fallback.
        thp_events = max(1, int(round(4 + 36 * thp_norm)))
        success_prob = _clamp(0.32 + 0.56 * high_ratio + 0.14 * pro_norm - 0.18 * frag_norm * (1.0 - pro_norm), 0.12, 0.99)
        succ_cnt = int(round(thp_events * success_prob))
        fail_cnt = max(0, thp_events - succ_cnt)
        arm.thp_alloc_total += succ_cnt
        arm.thp_fallback_total += fail_cnt
        arm.last_thp_success_pct = round(success_prob * 100.0, 1)

        # Compaction cost & CPU overhead.
        compaction_work = pro_norm * (0.28 + 0.72 * frag_norm) * (0.30 + 1.15 * unmovable_ratio)
        if "force_cost" in drv:
            cost_score = round(_clamp(float(drv["force_cost"]), 0.0, 100.0), 2)
        else:
            cost_score = round(_clamp(compaction_work * 84.0 + stalls_delta * 2.5, 0.0, 100.0), 2)

        cpu_delta = round(0.01 + 0.42 * compaction_work + 0.03 * stalls_delta, 4)
        arm.compaction_cpu_total_s = round(arm.compaction_cpu_total_s + cpu_delta, 3)

        # THP allocation latency (ms): high when direct compaction / fallbacks happen; slight overhead when thrashing.
        latency_ms = 12.0 + 260.0 * (scarcity ** 1.3) * (0.35 + 0.65 * thp_norm) + 18.0 * stalls_delta + 12.0 * (compaction_work if unmovable_ratio > 0.6 else 0.0)
        arm.last_latency_ms = round(latency_ms, 1)

        # 3. Feed real controller policies.
        sample = Telemetry(
            pressure_pct=pressure_pct,
            high_order_loss_pct=loss_pct,
            low_order_share_pct=low_share,
            thp_demand_score=thp_demand,
            compaction_cost_score=cost_score,
        )
        stall_rate = stalls_delta / SIM_INTERVAL_SECONDS
        fallback_rate = fail_cnt / SIM_INTERVAL_SECONDS

        res_v6 = arm.policy_v6.update(sample)
        res_v7 = arm.policy_v7.update(sample, compact_stall_rate=stall_rate, thp_fallback_rate=fallback_rate)

        static_val = POLICIES[policy_kind]["static_value"]
        if static_val is not None:
            active_res = {
                "score": res_v6["score"],
                "mode": f"STATIC({static_val})",
                "state": "STATIC_BASELINE",
                "reason": f"Fixed static vm.compaction_proactiveness={static_val}",
                "transition_streak": 0,
                "action": "SIMULATED_STATIC",
            }
            arm.proactiveness = static_val
            arm.actuator_status = f"STATIC_{static_val}"
        else:
            active_res = res_v7 if policy_kind == "adaptive_v7" else res_v6
            target_mode = str(active_res["mode"])
            target_val = PROACTIVENESS_LEVELS[target_mode]
            if active_res["state"] == "MODE_CHANGED":
                arm.mode_changes += 1
                if is_primary:
                    self._append_log("MODE_CHANGE", f"{active_res['reason']} (target proactiveness={target_val})")

            if target_val == arm.proactiveness:
                arm.actuator_status = "UNCHANGED"
            elif arm.last_write_sim_time is not None and (self.sim_time_s - arm.last_write_sim_time) < self.cooldown_seconds:
                arm.actuator_status = "COOLDOWN"
                if is_primary:
                    rem = round(self.cooldown_seconds - (self.sim_time_s - arm.last_write_sim_time), 1)
                    self._append_log("COOLDOWN", f"Actuator held at {arm.proactiveness} (target {target_val}, {rem}s cooldown left)")
            else:
                old_pro = arm.proactiveness
                arm.proactiveness = target_val
                arm.last_write_sim_time = self.sim_time_s
                arm.actuator_status = "APPLIED"
                arm.kernel_writes += 1
                if is_primary:
                    self._append_log("ACTUATE", f"Simulated sysctl vm.compaction_proactiveness: {old_pro} -> {target_val} ({target_mode})")

        arm.last_score = active_res["score"]
        arm.last_mode = str(active_res["mode"])

        return {
            "pressure_pct": pressure_pct,
            "low_order_share_pct": low_share,
            "high_order_blocks": high_blocks,
            "high_order_loss_pct": loss_pct,
            "thp_demand_score": thp_demand,
            "compaction_cost_score": cost_score,
            "free_blocks_by_order": list(arm.blocks),
            "baseline_res": baseline_res,
            "res_v6": res_v6,
            "res_v7": res_v7,
            "active_res": active_res,
            "stalls_delta": stalls_delta,
        }

    def step(self, count: int = 1) -> dict[str, Any]:
        for _ in range(max(1, count)):
            self.tick += 1
            self.sim_time_s += SIM_INTERVAL_SECONDS
            drv = self._effective_drivers()
            primary = self._step_one_arm(self.active, self.policy_name, drv, is_primary=True)
            self._step_one_arm(self.baseline, "static_20", drv, is_primary=False)

            ts = (self._base_wall + timedelta(seconds=self.sim_time_s)).isoformat(timespec="seconds")
            active_res = primary["active_res"]
            baseline_res = primary["baseline_res"]
            point = {
                "timestamp": ts,
                "tick": self.tick,
                "pressure_pct": primary["pressure_pct"],
                "low_order_share_pct": primary["low_order_share_pct"],
                "high_order_blocks": primary["high_order_blocks"],
                "high_order_loss_pct": primary["high_order_loss_pct"],
                "baseline_state": baseline_res.state,
                "baseline_blocks": baseline_res.baseline_blocks,
                "score": active_res["score"],
                "mode": active_res["mode"],
                "state": active_res["state"],
                "action": f"SIM_{self.active.actuator_status}",
                "actuator_value": self.active.proactiveness,
                "actuator_status": self.active.actuator_status,
            }
            self.history.append(point)
            if len(self.history) > self.history_limit:
                self.history = self.history[-self.history_limit:]

            self._latest_payload = self._build_payload(ts, drv, primary)
        return self._latest_payload

    def _build_payload(self, ts: str, drv: dict[str, Any], primary: dict[str, Any]) -> dict[str, Any]:
        is_v7 = self.policy_name == "adaptive_v7"
        is_static = POLICIES[self.policy_name]["static_value"] is not None
        pol_obj = self.active.policy_v7 if is_v7 else self.active.policy_v6
        res_v6 = dict(primary["res_v6"])
        res_v7 = dict(primary["res_v7"])
        chosen_pol = dict(primary["active_res"] if is_static else (res_v7 if is_v7 else res_v6))
        chosen_pol["action"] = f"SIMULATED ({self.active.actuator_status})"
        baseline_res = primary["baseline_res"]

        cost_brake_active = (
            primary["compaction_cost_score"] >= pol_obj.cost_brake_threshold
            and POLICIES[self.policy_name]["static_value"] is None
        )
        cum_thp_total = self.active.thp_alloc_total + self.active.thp_fallback_total
        cum_thp_pct = round(self.active.thp_alloc_total / cum_thp_total * 100.0, 1) if cum_thp_total else 100.0
        base_thp_total = self.baseline.thp_alloc_total + self.baseline.thp_fallback_total
        base_thp_pct = round(self.baseline.thp_alloc_total / base_thp_total * 100.0, 1) if base_thp_total else 100.0

        return {
            "generated_at": ts,
            "mode": "simulation",
            "environment": {
                "kernel_release": "simulated-linux-6.8-fragtune",
                "system": "Simulator",
                "is_root": True,
                "thp_enabled": "always [madvise] never",
                "thp_defrag": "always defer [defer+madvise] madvise never",
                "compaction_proactiveness": {
                    "preview": str(self.active.proactiveness),
                    "writable_by_process": True,
                },
                "pagetypeinfo": {"path": "/proc/pagetypeinfo (simulated)", "exists": True, "readable_by_process": True},
                "vmstat_compact_thp_counter_count": 33,
            },
            "readiness": {
                "telemetry_ready": True,
                "missing_proc_files": [],
                "vmstat_counters_available": True,
                "vmstat_counter_count": 33,
                "score_inputs_ready": True,
                "missing_score_signals": [],
                "controller_mode": "SIMULATION_CLOSED_LOOP",
                "kernel_actuation_ready": True,
                "kernel_actuation_enabled": False,
            },
            "interval_signals": {"enabled": True, "tracefs_active": True},
            "telemetry": {
                "pressure_pct": primary["pressure_pct"],
                "low_order_share_pct": primary["low_order_share_pct"],
                "high_order_blocks": primary["high_order_blocks"],
                "high_order_loss_pct": primary["high_order_loss_pct"],
                "thp_demand_score": primary["thp_demand_score"],
                "compaction_cost_score": primary["compaction_cost_score"],
                "free_blocks_by_order": primary["free_blocks_by_order"],
                "baseline": {
                    "state": baseline_res.state,
                    "baseline_blocks": baseline_res.baseline_blocks,
                    "change_pct": baseline_res.change_pct,
                    "samples_collected": 5,
                },
                "errors": [],
            },
            "policy": chosen_pol,
            "policy_v7": res_v7,
            "policy_detail": {
                "pending_mode": pol_obj.pending_mode if POLICIES[self.policy_name]["static_value"] is None else None,
                "dwell_progress": pol_obj.transition_streak if POLICIES[self.policy_name]["static_value"] is None else 0,
                "min_dwell_samples": (
                    (
                        self.active.policy_v7.down_dwell_samples
                        if (
                            pol_obj.pending_mode is not None
                            and AdaptivePolicyV7._ORDER[pol_obj.pending_mode] < AdaptivePolicyV7._ORDER[pol_obj.mode]
                            and not (cost_brake_active and pol_obj.mode == "HIGH")
                        )
                        else self.active.policy_v7.up_dwell_samples
                    )
                    if is_v7
                    else self.active.policy_v6.min_dwell_samples
                ),
                "v7_pending_mode": self.active.policy_v7.pending_mode,
                "v7_dwell_progress": self.active.policy_v7.transition_streak,
                "v7_up_dwell_samples": self.active.policy_v7.up_dwell_samples,
                "v7_down_dwell_samples": self.active.policy_v7.down_dwell_samples,
                "cost_brake_active": cost_brake_active,
                "cost_brake_threshold": v6.COST_BRAKE_THRESHOLD,
                "actuator_status": f"SIM_{self.active.actuator_status}",
                "actuator_value": self.active.proactiveness,
            },
            "live_history": list(self.history),
            "simulation": {
                "running": self.running,
                "tick": self.tick,
                "sim_time_s": self.sim_time_s,
                "speed": self.speed,
                "cooldown_seconds": self.cooldown_seconds,
                "scenario": self.scenario,
                "scenario_label": SCENARIOS[self.scenario]["label"],
                "phase_name": drv["phase_name"],
                "policy_name": self.policy_name,
                "policy_label": POLICIES[self.policy_name]["label"],
                "proactiveness": self.active.proactiveness,
                "proactiveness_levels": dict(PROACTIVENESS_LEVELS),
                "overrides": dict(self.overrides),
                "drivers": {
                    "pressure_pct": round(float(drv["pressure_pct"]), 1),
                    "frag_intensity": round(float(drv["frag_intensity"]), 1),
                    "thp_demand": round(float(drv["thp_demand"]), 1),
                    "unmovable_ratio": round(float(drv["unmovable_ratio"]), 2),
                },
                "metrics": {
                    "thp_success_rate_pct": self.active.last_thp_success_pct,
                    "cum_thp_success_rate_pct": cum_thp_pct,
                    "alloc_latency_ms": self.active.last_latency_ms,
                    "compact_stalls_total": self.active.compact_stalls_total,
                    "compaction_cpu_total_s": self.active.compaction_cpu_total_s,
                    "mode_changes": self.active.mode_changes,
                    "kernel_writes": self.active.kernel_writes,
                },
                "baseline_comparison": {
                    "label": "Static Default (20)",
                    "proactiveness": self.baseline.proactiveness,
                    "high_order_blocks": blocks_at_or_above_order(self.baseline.blocks, 9),
                    "thp_success_rate_pct": self.baseline.last_thp_success_pct,
                    "cum_thp_success_rate_pct": base_thp_pct,
                    "alloc_latency_ms": self.baseline.last_latency_ms,
                    "compact_stalls_total": self.baseline.compact_stalls_total,
                    "compaction_cpu_total_s": self.baseline.compaction_cpu_total_s,
                },
                "scenarios": {k: dict(v) for k, v in SCENARIOS.items()},
                "policies": {k: dict(v) for k, v in POLICIES.items()},
                "decision_log": list(reversed(self.decision_log[-15:])),
            },
        }

    def state(self) -> dict[str, Any]:
        payload = dict(self._latest_payload)
        simulation = dict(payload.get("simulation", {}))
        simulation.update({
            "running": self.running,
            "speed": self.speed,
            "cooldown_seconds": self.cooldown_seconds,
            "scenario": self.scenario,
            "scenario_label": SCENARIOS[self.scenario]["label"],
            "policy_name": self.policy_name,
            "policy_label": POLICIES[self.policy_name]["label"],
            "overrides": dict(self.overrides),
            "decision_log": list(reversed(self.decision_log[-15:])),
        })
        payload["simulation"] = simulation
        return payload
