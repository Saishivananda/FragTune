#!/usr/bin/env python3
"""FragTune V7: fast-up / slow-down adaptive policy with cost brake and fail-closed safety.

Reuses V6's weighted benefit/pressure score and fail-closed validation, but replaces
symmetric 3-sample dwell with asymmetric fast-up (1 sample on score, compact_stall
rate, THP-fallback rate, or high memory pressure) and slow-down (5-sample quiet
period before de-escalating). Paired with ProactivenessActuator(floor_at_original=True)
so LOW never drops below the host's default proactiveness.
"""

from __future__ import annotations

from typing import Optional

from controller_v6 import (
    COST_BRAKE_THRESHOLD,
    DOWN_HIGH,
    DOWN_MEDIUM,
    Telemetry,
    UP_HIGH,
    UP_MEDIUM,
    WEIGHTS,
    calculate_score,
)

UP_DWELL_SAMPLES = 1
DOWN_DWELL_SAMPLES = 5
HIGH_PRESSURE_TRIGGER = 70.0
THP_DEMAND_TRIGGER = 50.0
COMPACT_STALL_RATE_TRIGGER = 0.5
THP_FALLBACK_RATE_TRIGGER = 0.5


class AdaptivePolicyV7:
    """Asymmetric fast-up / slow-down policy with cost brake and fail-closed guard."""

    MODES = ("LOW", "MEDIUM", "HIGH")
    _ORDER = {"LOW": 0, "MEDIUM": 1, "HIGH": 2}

    def __init__(
        self,
        *,
        weights: Optional[dict[str, float]] = None,
        up_medium: float = UP_MEDIUM,
        down_medium: float = DOWN_MEDIUM,
        up_high: float = UP_HIGH,
        down_high: float = DOWN_HIGH,
        cost_brake_threshold: float = COST_BRAKE_THRESHOLD,
        up_dwell_samples: int = UP_DWELL_SAMPLES,
        down_dwell_samples: int = DOWN_DWELL_SAMPLES,
        high_pressure_trigger: float = HIGH_PRESSURE_TRIGGER,
        thp_demand_trigger: float = THP_DEMAND_TRIGGER,
        compact_stall_rate_trigger: float = COMPACT_STALL_RATE_TRIGGER,
        thp_fallback_rate_trigger: float = THP_FALLBACK_RATE_TRIGGER,
        initial_mode: str = "MEDIUM",
    ):
        if initial_mode not in self.MODES:
            raise ValueError(f"invalid initial_mode: {initial_mode}")
        if up_dwell_samples < 1 or down_dwell_samples < 1:
            raise ValueError("dwell sample counts must be >= 1")
        self.mode = initial_mode
        self.transition_streak = 0
        self.pending_mode: Optional[str] = None
        self.weights = dict(weights) if weights is not None else dict(WEIGHTS)
        self.up_medium = float(up_medium)
        self.down_medium = float(down_medium)
        self.up_high = float(up_high)
        self.down_high = float(down_high)
        self.cost_brake_threshold = float(cost_brake_threshold)
        self.up_dwell_samples = int(up_dwell_samples)
        self.down_dwell_samples = int(down_dwell_samples)
        self.high_pressure_trigger = float(high_pressure_trigger)
        self.thp_demand_trigger = float(thp_demand_trigger)
        self.compact_stall_rate_trigger = float(compact_stall_rate_trigger)
        self.thp_fallback_rate_trigger = float(thp_fallback_rate_trigger)

    def _burst_trigger(
        self,
        sample: Telemetry,
        compact_stall_rate: Optional[float],
        thp_fallback_rate: Optional[float],
    ) -> Optional[str]:
        if compact_stall_rate is not None and compact_stall_rate >= self.compact_stall_rate_trigger:
            return f"compact_stall_rate={compact_stall_rate:.2f}/s"
        if thp_fallback_rate is not None and thp_fallback_rate >= self.thp_fallback_rate_trigger:
            return f"thp_fallback_rate={thp_fallback_rate:.2f}/s"
        if sample.thp_demand_score is not None and sample.thp_demand_score >= self.thp_demand_trigger:
            return f"thp_demand={sample.thp_demand_score:.1f}"
        if sample.pressure_pct is not None and sample.pressure_pct >= self.high_pressure_trigger:
            return f"high_pressure={sample.pressure_pct:.1f}%"
        return None

    def _requested_mode(
        self,
        score: float,
        cost_score: float,
        burst_reason: Optional[str],
    ) -> str:
        cost_braked = cost_score >= self.cost_brake_threshold

        if burst_reason is not None:
            return "MEDIUM" if cost_braked else "HIGH"

        if self.mode == "LOW":
            if score >= self.up_high:
                return "MEDIUM" if cost_braked else "HIGH"
            if score >= self.up_medium:
                return "MEDIUM"
        elif self.mode == "MEDIUM":
            if score >= self.up_high and not cost_braked:
                return "HIGH"
            if score < self.down_medium:
                return "LOW"
        elif self.mode == "HIGH":
            if cost_braked or score < self.down_high:
                return "MEDIUM"

        return self.mode

    def update(
        self,
        sample: Telemetry,
        *,
        compact_stall_rate: Optional[float] = None,
        thp_fallback_rate: Optional[float] = None,
    ) -> dict[str, object]:
        score, reason = calculate_score(sample, weights=self.weights)
        if score is None:
            self.transition_streak = 0
            self.pending_mode = None
            return {
                "score": None,
                "mode": self.mode,
                "state": "OBSERVE_ONLY",
                "reason": reason,
                "transition_streak": 0,
                "action": "NO_KERNEL_WRITE",
            }

        cost_score = float(sample.compaction_cost_score)
        cost_braked = cost_score >= self.cost_brake_threshold
        burst_reason = self._burst_trigger(sample, compact_stall_rate, thp_fallback_rate)
        desired = self._requested_mode(score, cost_score, burst_reason)

        if desired == self.mode:
            self.transition_streak = 0
            self.pending_mode = None
            state = "OBSERVE_ONLY"
            if cost_braked and self.mode == "MEDIUM" and (score >= self.up_high or burst_reason is not None):
                reason = (
                    f"{reason}; cost brake active (compaction_cost={cost_score:.1f} >= "
                    f"{self.cost_brake_threshold:.1f}, capped at MEDIUM)"
                )
        else:
            is_escalation = self._ORDER[desired] > self._ORDER[self.mode]
            if is_escalation or (cost_braked and self.mode == "HIGH"):
                required_dwell = self.up_dwell_samples
            else:
                required_dwell = self.down_dwell_samples

            if desired == self.pending_mode:
                self.transition_streak += 1
            else:
                self.pending_mode = desired
                self.transition_streak = 1

            if self.transition_streak >= required_dwell:
                previous_mode = self.mode
                self.mode = desired
                self.transition_streak = 0
                self.pending_mode = None
                state = "MODE_CHANGED"
                reason = f"{previous_mode} -> {self.mode}; {reason}"
                if burst_reason is not None and is_escalation:
                    reason = f"{reason}; fast-up ({burst_reason})"
                if cost_braked and previous_mode == "HIGH":
                    reason = f"{reason}; cost brake triggered"
            else:
                state = "TRANSITION_PENDING"

        return {
            "score": score,
            "mode": self.mode,
            "state": state,
            "reason": reason,
            "transition_streak": self.transition_streak,
            "action": "NO_KERNEL_WRITE",
        }
