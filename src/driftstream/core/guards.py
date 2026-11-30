# src/driftstream/core/guards.py
"""Runtime label-access guard (ARCHITECTURE.md §3.2, §15.4).

Ground truth (``Flow.y``, ``Flow.family``) is readable only inside an
:func:`allow_labels` block. Only the label oracle and the evaluator open
such blocks; ``tests/integration/test_no_label_leak.py`` checks this both
statically (who calls ``allow_labels``) and at run time (a full
simulation must not trip the guard).
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from driftstream.core.errors import LabelLeakError

__all__ = ["allow_labels", "check_label_access", "labels_allowed"]

_ALLOWED: ContextVar[str | None] = ContextVar(
    "driftstream_labels", default=None
)


@contextmanager
def allow_labels(reader: str) -> Iterator[None]:
    """Allow ground-truth reads for the duration of the block.

    Args:
        reader: Who reads the labels (``"oracle"`` or ``"evaluator"``),
            kept for error messages.
    """
    token = _ALLOWED.set(reader)
    try:
        yield
    finally:
        _ALLOWED.reset(token)


def labels_allowed() -> bool:
    """Whether the current context may read ground truth."""
    return _ALLOWED.get() is not None


def check_label_access(attribute: str) -> None:
    """Raise unless the current context may read ground truth.

    Args:
        attribute: Name of the attribute being read (for the message).

    Raises:
        LabelLeakError: Outside an :func:`allow_labels` block.
    """
    if _ALLOWED.get() is None:
        raise LabelLeakError(
            f"Flow.{attribute} read outside the oracle/evaluator "
            "(label leakage)"
        )
