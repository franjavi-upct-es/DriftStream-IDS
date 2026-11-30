# src/driftstream/selection/budget.py
"""Token-bucket labelling budget with burst support (ADR-006, §3.3).

Each arriving flow adds ``B`` tokens, up to the capacity ``C``; a query
costs one token. Hence, for every prefix of ``i`` flows,

    queries <= B * i + initial            (initial <= C)

which is the hard budget constraint (property-tested) and, read over any
interval of ``n`` flows, the ``B * n + C`` bound behind the recovery floor
of docs/theory.md §5.2. A burst raises the *query rate* of a selector; it
can only spend tokens the bucket holds.
"""

from __future__ import annotations

__all__ = ["BurstState", "TokenBucket"]


class TokenBucket:
    """Token bucket for one budget share.

    Args:
        budget: Tokens added per flow (``B``, a fraction in [0, 1]).
        capacity: Maximum tokens (``C``), >= 1 for any query to happen.
        initial: Tokens at the start (default: full, the conservative
            choice for the recovery floor).
    """

    __slots__ = ("budget", "capacity", "spent", "tokens")

    def __init__(
        self, budget: float, capacity: float, initial: float | None = None
    ) -> None:
        if not 0.0 <= budget <= 1.0:
            raise ValueError(f"budget must be in [0, 1], got {budget}")
        if capacity < 0:
            raise ValueError(f"capacity must be >= 0, got {capacity}")
        self.budget = budget
        self.capacity = float(capacity)
        start = self.capacity if initial is None else float(initial)
        if not 0.0 <= start <= self.capacity:
            raise ValueError("initial tokens must be in [0, capacity]")
        self.tokens = start
        self.spent = 0

    def accrue(self) -> None:
        """Add the per-flow allowance (call once per arriving flow)."""
        self.tokens = min(self.capacity, self.tokens + self.budget)

    def can_spend(self) -> bool:
        """Whether a query is affordable now."""
        return self.tokens >= 1.0

    def try_spend(self) -> bool:
        """Spend one token if possible.

        Returns:
            Whether the query is allowed.
        """
        if self.tokens >= 1.0:
            self.tokens -= 1.0
            self.spent += 1
            return True
        return False


class BurstState:
    """Query-rate multiplier active until an event time."""

    __slots__ = ("factor", "until")

    def __init__(self) -> None:
        self.factor = 1.0
        self.until = float("-inf")

    def set(self, factor: float, until: float) -> None:
        """Activate a burst (``factor >= 1``) until ``until``."""
        if factor < 1.0:
            raise ValueError(f"burst factor must be >= 1, got {factor}")
        self.factor, self.until = float(factor), float(until)

    def multiplier(self, now: float) -> float:
        """Current multiplier (1 outside a burst)."""
        return self.factor if now < self.until else 1.0
