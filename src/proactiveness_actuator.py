"""Guarded actuator for Linux vm.compaction_proactiveness.

The actuator is opt-in, bounded, rate-limited, and restores the value observed
at startup on normal shutdown. Linux may immediately run proactive compaction
after a non-zero write, so transitions are deliberately conservative.
"""

from __future__ import annotations

import logging
import math
import sys
import time
from pathlib import Path
from typing import Callable, Optional


DEFAULT_PATH = Path("/proc/sys/vm/compaction_proactiveness")
DEFAULT_STATE_PATH = Path("/run/fragtune/original_proactiveness")
MAX_POLICY_VALUE = 80
MIN_CHANGE_INTERVAL_SECONDS = 60.0
MODE_NAMES = ("LOW", "MEDIUM", "HIGH")

_LOG = logging.getLogger("fragtune.actuator")


class ActuationError(RuntimeError):
    """Raised when the sysctl cannot be safely read, written, or verified."""


def parse_proactiveness(text: str) -> int:
    """Parse and validate one Linux proactiveness value (0 through 100)."""
    try:
        value = int(text.strip())
    except (AttributeError, TypeError, ValueError) as exc:
        raise ActuationError("invalid compaction_proactiveness value") from exc
    if not 0 <= value <= 100:
        raise ActuationError("compaction_proactiveness must be in [0, 100]")
    return value


class ProactivenessActuator:
    """Apply policy modes while preserving a startup value for rollback."""

    def __init__(
        self,
        path: Path = DEFAULT_PATH,
        *,
        minimum_change_interval: float = MIN_CHANGE_INTERVAL_SECONDS,
        monotonic: Callable[[], float] = time.monotonic,
        low_floor: Optional[int] = None,
        floor_at_original: bool = False,
        state_path: Optional[Path] = DEFAULT_STATE_PATH,
    ):
        if (
            isinstance(minimum_change_interval, bool)
            or not isinstance(minimum_change_interval, (int, float))
            or not math.isfinite(minimum_change_interval)
            or minimum_change_interval < 0
        ):
            raise ValueError("minimum_change_interval must be finite and nonnegative")
        if low_floor is not None:
            if isinstance(low_floor, bool) or not isinstance(low_floor, int) or not 0 <= low_floor <= MAX_POLICY_VALUE:
                raise ValueError(f"low_floor must be an int in [0, {MAX_POLICY_VALUE}]")
        self.path = Path(path)
        self.minimum_change_interval = float(minimum_change_interval)
        self._monotonic = monotonic
        self.low_floor = low_floor
        self.floor_at_original = bool(floor_at_original)
        if state_path is None:
            self.state_path: Optional[Path] = None
        elif Path(state_path) == DEFAULT_STATE_PATH and self.path != DEFAULT_PATH:
            # Custom sysctl path in tests without explicit state_path: avoid /run/fragtune
            self.state_path = None
        else:
            self.state_path = Path(state_path)
        self.original_value: Optional[int] = None
        self.current_value: Optional[int] = None
        self.last_write_at: Optional[float] = None
        self.levels: Optional[dict[str, int]] = None
        self.active = False

    def _read(self) -> int:
        try:
            return parse_proactiveness(self.path.read_text(encoding="ascii"))
        except OSError as exc:
            raise ActuationError(f"cannot read {self.path}: {exc}") from exc

    def _write_and_verify(self, value: int) -> None:
        if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 100:
            raise ActuationError("requested setting is outside [0, 100]")
        try:
            with self.path.open("w", encoding="ascii") as handle:
                handle.write(f"{value}\n")
            observed = self._read()
        except OSError as exc:
            raise ActuationError(f"cannot write {self.path}: {exc}") from exc
        if observed != value:
            raise ActuationError(
                f"setting verification failed: requested {value}, observed {observed}"
            )
        self.current_value = value
        self.last_write_at = self._monotonic()

    @staticmethod
    def _levels(
        original: int,
        *,
        low_floor: Optional[int] = None,
        floor_at_original: bool = False,
    ) -> dict[str, int]:
        """Derive conservative modes relative to the host's original setting."""
        low = max(0, original // 2)
        if floor_at_original:
            low = max(low, original)
        if low_floor is not None:
            low = max(low, low_floor)
        low = min(MAX_POLICY_VALUE, low)
        medium = max(original, low) if low_floor is not None else original
        medium = min(MAX_POLICY_VALUE, medium)
        high = min(MAX_POLICY_VALUE, max(medium + 10, original + 10, original * 2))
        return {"LOW": low, "MEDIUM": medium, "HIGH": high}

    def start(self) -> dict[str, int]:
        """Capture the rollback value; this method never changes the sysctl."""
        if self.active:
            raise ActuationError("actuator is already active")
        original = self._read()
        if original > MAX_POLICY_VALUE:
            raise ActuationError(
                f"original value {original} exceeds policy safety ceiling "
                f"{MAX_POLICY_VALUE}; refusing to actuate"
            )
        self.original_value = original
        self.current_value = original
        self.levels = self._levels(
            original,
            low_floor=self.low_floor,
            floor_at_original=self.floor_at_original,
        )
        self.last_write_at = None
        if self.state_path is not None:
            try:
                self.state_path.parent.mkdir(parents=True, exist_ok=True)
                self.state_path.write_text(f"{original}\n", encoding="ascii")
            except OSError as exc:
                raise ActuationError(
                    f"cannot persist original proactiveness to {self.state_path}: {exc}"
                ) from exc
        self.active = True
        return dict(self.levels)

    def apply_mode(self, mode: str) -> dict[str, object]:
        """Apply one mode, reporting no-op/cooldown outcomes without writing."""
        if not self.active or self.levels is None:
            raise ActuationError("actuator has not been started")
        if mode not in MODE_NAMES:
            raise ValueError(f"unknown mode: {mode}")
        target = self.levels[mode]
        if target == self.current_value:
            return {"status": "UNCHANGED", "mode": mode, "value": target}
        now = self._monotonic()
        if (
            self.last_write_at is not None
            and now - self.last_write_at < self.minimum_change_interval
        ):
            return {
                "status": "COOLDOWN",
                "mode": mode,
                "value": self.current_value,
                "requested_value": target,
            }
        previous = self.current_value
        try:
            self._write_and_verify(target)
        except ActuationError as exc:
            if previous is not None:
                try:
                    self._write_and_verify(previous)
                except ActuationError as rollback_exc:
                    raise ActuationError(
                        f"actuation failed ({exc}); rollback also failed "
                        f"({rollback_exc})"
                    ) from exc
            raise
        return {"status": "APPLIED", "mode": mode, "value": target}

    def _remove_state_file(self) -> None:
        if self.state_path is None:
            return
        try:
            if self.state_path.exists():
                self.state_path.unlink()
        except OSError as exc:
            _LOG.warning("Could not remove state file %s: %s", self.state_path, exc)

    def restore(self) -> dict[str, object]:
        """Restore the startup value (retrying once on error), then deactivate."""
        if not self.active:
            return {"status": "NOT_ACTIVE", "value": self.current_value}
        original = self.original_value
        if original is None:
            raise ActuationError("startup value is missing; refusing blind restore")
        if self.current_value != original:
            last_exc: Optional[ActuationError] = None
            for attempt in range(2):
                try:
                    self._write_and_verify(original)
                    last_exc = None
                    break
                except ActuationError as exc:
                    last_exc = exc
                    _LOG.error(
                        "CRITICAL: restore attempt %d/2 to %s=%d failed: %s",
                        attempt + 1, self.path, original, exc,
                    )
                    print(
                        f"CRITICAL: FragTune restore attempt {attempt + 1}/2 failed ({exc})",
                        file=sys.stderr,
                    )
            if last_exc is not None:
                # Keep self.active = True and keep state file so caller/CLI can retry
                raise last_exc
        self.active = False
        self._remove_state_file()
        return {"status": "RESTORED", "value": original}


def restore_from_state_file(
    sysctl_path: Path = DEFAULT_PATH,
    state_path: Path = DEFAULT_STATE_PATH,
) -> dict[str, object]:
    """Crash-safe restore: read persisted original value and write it back to sysctl."""
    s_path = Path(state_path)
    if not s_path.is_file():
        raise ActuationError(f"restore state file not found: {s_path}")
    try:
        original = parse_proactiveness(s_path.read_text(encoding="ascii"))
    except OSError as exc:
        raise ActuationError(f"cannot read restore state file {s_path}: {exc}") from exc

    act = ProactivenessActuator(path=sysctl_path, minimum_change_interval=0.0, state_path=s_path)
    act.original_value = original
    act.current_value = None  # force write & verify
    act.active = True
    return act.restore()

