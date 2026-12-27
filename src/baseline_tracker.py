"""Baseline-relative high-order free-block tracking for FragTune."""

from dataclasses import dataclass
from statistics import median
from typing import Optional, Sequence


@dataclass(frozen=True)
class BaselineResult:
    ready: bool
    baseline_blocks: Optional[float]
    current_blocks: Optional[int]
    change_pct: Optional[float]
    state: str
    reason: str


class HighOrderBaselineTracker:
    """
    Track aggregate free buddy blocks at order >= target_order across zones.

    A baseline is accepted after window_size consecutive valid samples
    whose range is within stability_pct of their median.

    change_pct = (current - baseline) / baseline * 100.
    Negative values mean fewer high-order blocks than the baseline.
    This is a relative availability indicator, not a fragmentation
    percentage and not proof that compaction is needed.
    """

    def __init__(
        self,
        target_order: int = 9,
        window_size: int = 5,
        stability_pct: float = 10.0,
    ):
        if not isinstance(target_order, int) or target_order < 0:
            raise ValueError("target_order must be a non-negative integer")
        if not isinstance(window_size, int) or window_size < 2:
            raise ValueError("window_size must be at least 2")
        if not isinstance(stability_pct, (int, float)) or not (
            0 <= stability_pct <= 100
        ):
            raise ValueError("stability_pct must be between 0 and 100")

        self.target_order = target_order
        self.window_size = window_size
        self.stability_pct = float(stability_pct)
        self._samples = []
        self._baseline = None

    @property
    def baseline_blocks(self):
        return self._baseline

    def reset(self):
        """Discard the current baseline and all collected samples."""
        self._samples.clear()
        self._baseline = None

    def update(self, blocks: Sequence[int]):
        """Consume one complete aggregate buddy-order sample across zones."""
        if not self._valid_blocks(blocks):
            self.reset()
            return BaselineResult(
                ready=False,
                baseline_blocks=None,
                current_blocks=None,
                change_pct=None,
                state="RESET_INVALID_SAMPLE",
                reason="Buddy-order sample is missing or invalid",
            )

        if len(blocks) <= self.target_order:
            self.reset()
            return BaselineResult(
                ready=False,
                baseline_blocks=None,
                current_blocks=None,
                change_pct=None,
                state="RESET_INVALID_SAMPLE",
                reason="Sample does not contain the target buddy order",
            )

        current = sum(blocks[self.target_order:])

        if self._baseline is None:
            self._samples.append(current)

            if len(self._samples) > self.window_size:
                self._samples.pop(0)

            if len(self._samples) < self.window_size:
                return BaselineResult(
                    False, None, current, None,
                    "WARMING_UP",
                    f"Need {self.window_size - len(self._samples)} more samples",
                )

            center = median(self._samples)
            spread = max(self._samples) - min(self._samples)

            if center <= 0:
                self._samples.clear()
                return BaselineResult(
                    False, None, current, None,
                    "BASELINE_REJECTED",
                    "Cannot establish a positive baseline from zero blocks",
                )

            if spread / center * 100 > self.stability_pct:
                self._samples.clear()
                return BaselineResult(
                    False, None, current, None,
                    "BASELINE_REJECTED",
                    "Sample window exceeds the configured stability range",
                )

            self._baseline = float(center)
            self._samples.clear()

            return BaselineResult(
                True, self._baseline, current, 0.0,
                "BASELINE_ESTABLISHED",
                "Stable baseline established; change is zero at initialization",
            )

        if self._baseline <= 0:
            self.reset()
            return BaselineResult(
                False, None, current, None,
                "RESET_INVALID_BASELINE",
                "Baseline must be positive",
            )

        change = (current - self._baseline) / self._baseline * 100

        return BaselineResult(
            True,
            self._baseline,
            current,
            round(change, 2),
            "TRACKING",
            "Change relative to the established baseline",
        )

    @staticmethod
    def _valid_blocks(blocks):
        if not isinstance(blocks, (list, tuple)) or not blocks:
            return False

        return all(
            isinstance(value, int)
            and not isinstance(value, bool)
            and value >= 0
            for value in blocks
        )
