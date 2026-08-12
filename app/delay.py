"""Sleep helpers with light random jitter for less metronomic timing."""

from __future__ import annotations

import random
import time


def jittered_delay_ms(base_ms: int, *, fraction: float = 0.25) -> int:
    """Return base delay with uniform ±fraction jitter, never below 0."""
    base = max(0, int(base_ms))
    if base <= 0:
        return 0
    span = max(1, int(round(base * fraction)))
    return max(0, base + random.randint(-span, span))


def sleep_ms(base_ms: int, *, fraction: float = 0.25) -> None:
    delay_ms = jittered_delay_ms(base_ms, fraction=fraction)
    if delay_ms > 0:
        time.sleep(delay_ms / 1000.0)
