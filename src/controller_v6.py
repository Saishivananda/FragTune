#!/usr/bin/env python3
"""FragTune V6: adaptive weighted-score policy with compaction-cost brake, dry-run only."""

from dataclasses import dataclass
from typing import Optional

# Benefit / pressure weights (sum = 1.00). Experimental; not yet calibrated
# against live privileged compaction-stall benchmarks.
WEIGHTS = {
    "pressure": 0.35,
    "high_order_loss": 0.35,
    "low_order_share": 0.15,
    "thp_demand": 0.15,
}

# Hysteresis thresholds on the 0..100 weighted benefit/pressure score.
UP_MEDIUM = 40.0
DOWN_MEDIUM = 30.0
UP_HIGH = 75.0
DOWN_HIGH = 60.0

# Cost-brake threshold on compaction_cost_score (0..100).
# High compaction cost relative to benefit acts as a brake: when
# compaction_cost_score >= COST_BRAKE_THRESHOLD, escalation above MEDIUM is
# blocked (and HIGH steps down to MEDIUM).
COST_BRAKE_THRESHOLD = 60.0

MIN_DWELL_SAMPLES = 3


@dataclass
class Telemetry:
    pressure_pct: Optional[float]
    high_order_loss_pct: Optional[float]
    low_order_share_pct: Optional[float]
    thp_demand_score: Optional[float]
    compaction_cost_score: Optional[float]


def _valid_score(value):
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and 0.0 <= value <= 100.0
    )


def calculate_score(sample: Telemetry, weights: Optional[dict[str, float]] = None):
    """Return (weighted score, explanation); reject invalid signals.

    compaction_cost_score is validated as a required input (fail-closed if
    missing/invalid) but is not added to the upward score; it acts as a
    mode-escalation brake in AdaptivePolicy.
    """
    active_weights = weights if weights is not None else WEIGHTS
    values = {
        "pressure": sample.pressure_pct,
        "high_order_loss": sample.high_order_loss_pct,
        "low_order_share": sample.low_order_share_pct,
        "thp_demand": sample.thp_demand_score,
        "compaction_cost": sample.compaction_cost_score,
    }

    invalid = [
        name for name, value in values.items()
        if not _valid_score(value)
    ]
    if invalid:
        return None, "Missing or invalid signals: " + ", ".join(invalid)

    score = sum(active_weights[name] * values[name] for name in active_weights)
    return round(score, 2), "All five signals valid"


class AdaptivePolicy:
    """Three-mode policy with hysteresis, cost brake, and consecutive-sample dwell."""

    MODES = ("LOW", "MEDIUM", "HIGH")

    def __init__(
        self,
        *,
        weights: Optional[dict[str, float]] = None,
        up_medium: float = UP_MEDIUM,
        down_medium: float = DOWN_MEDIUM,
        up_high: float = UP_HIGH,
        down_high: float = DOWN_HIGH,
        cost_brake_threshold: float = COST_BRAKE_THRESHOLD,
        min_dwell_samples: int = MIN_DWELL_SAMPLES,
        initial_mode: str = "LOW",
    ):
        if initial_mode not in self.MODES:
            raise ValueError(f"invalid initial_mode: {initial_mode}")
        self.mode = initial_mode
        self.transition_streak = 0
        self.pending_mode = None
        self.weights = dict(weights) if weights is not None else dict(WEIGHTS)
        self.up_medium = float(up_medium)
        self.down_medium = float(down_medium)
        self.up_high = float(up_high)
        self.down_high = float(down_high)
        self.cost_brake_threshold = float(cost_brake_threshold)
        self.min_dwell_samples = int(min_dwell_samples)

    def _requested_mode(self, score: float, cost_score: float) -> str:
        cost_braked = cost_score >= self.cost_brake_threshold

        if self.mode == "LOW":
            if score >= self.up_medium:
                return "MEDIUM"

        elif self.mode == "MEDIUM":
            if score >= self.up_high and not cost_braked:
                return "HIGH"
            if score < self.down_medium:
                return "LOW"

        elif self.mode == "HIGH":
            if score < self.down_high or cost_braked:
                return "MEDIUM"

        return self.mode

    def update(self, sample: Telemetry):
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
        desired = self._requested_mode(score, cost_score)

        if desired == self.mode:
            self.transition_streak = 0
            self.pending_mode = None
            state = "OBSERVE_ONLY"
            if cost_braked and self.mode == "MEDIUM" and score >= self.up_high:
                reason = f"{reason}; cost brake active (compaction_cost={cost_score:.1f} >= {self.cost_brake_threshold:.1f}, capped at MEDIUM)"

        else:
            if desired == self.pending_mode:
                self.transition_streak += 1
            else:
                self.pending_mode = desired
                self.transition_streak = 1

            if self.transition_streak >= self.min_dwell_samples:
                previous_mode = self.mode
                self.mode = desired
                self.transition_streak = 0
                self.pending_mode = None
                state = "MODE_CHANGED"
                reason = f"{previous_mode} -> {self.mode}; {reason}"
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
