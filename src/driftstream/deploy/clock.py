# src/driftstream/deploy/clock.py
"""Event time ↔ wall time (ARCHITECTURE.md §13.5).

Event time (from the dataset) drives every scientific decision; wall
time is used only for performance metrics. The replayer maps one to the
other with a speed factor ``S``: one wall second replays ``S`` seconds of
event time. ``S = None`` ("max") replays as fast as the pipeline accepts.
"""

from __future__ import annotations

import time
from collections.abc import Callable

__all__ = ["Pacer", "parse_speed", "wall_ms"]


def wall_ms() -> int:
    """Current wall-clock time in milliseconds (performance metrics)."""
    return time.time_ns() // 1_000_000


def parse_speed(value: object) -> float | None:
    """Parse ``stream.replay_speed`` (a number or ``"max"``).

    Raises:
        ValueError: For a non-positive speed.
    """
    if value is None or str(value).strip().lower() == "max":
        return None
    speed = float(str(value))
    if speed <= 0:
        raise ValueError(f"replay speed must be > 0 or 'max', got {value!r}")
    return speed


class Pacer:
    """Sleeps so that event time advances ``speed`` times faster than wall.

    Args:
        speed: Event seconds per wall second; ``None`` never sleeps.
        sleep: Sleep function (tests inject a fake).
        now: Monotonic clock (tests inject a fake).
    """

    def __init__(
        self,
        speed: float | None,
        *,
        sleep: Callable[[float], None] = time.sleep,
        now: Callable[[], float] = time.monotonic,
    ) -> None:
        self.speed = speed
        self._sleep = sleep
        self._now = now
        self._origin: tuple[float, float] | None = None

    def wait(self, event_time: float) -> float:
        """Block until ``event_time`` is due; return the seconds slept."""
        if self.speed is None:
            return 0.0
        if self._origin is None:
            self._origin = (event_time, self._now())
            return 0.0
        t0, w0 = self._origin
        due = w0 + (event_time - t0) / self.speed
        delay = due - self._now()
        if delay > 0:
            self._sleep(delay)
            return delay
        return 0.0
