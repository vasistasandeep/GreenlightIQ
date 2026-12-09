"""Shared gate configuration: the high-budget threshold and Gate_Mode (R8.2-R8.8, R20.3).

Single source of truth read by ``engines/approvals.py`` and ``api/quick_evaluate.py``.
Values come from :func:`app.core.config.get_settings`, so tests override them via
environment variables plus ``get_settings.cache_clear()``.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Literal

from app.core.config import get_settings

__all__ = [
    "DEFAULT_HIGH_BUDGET_THRESHOLD_USD",
    "GATE_MODES",
    "GateMode",
    "gate_mode",
    "high_budget_threshold_usd",
]

GateMode = Literal["BUILT_IN", "ADVISORY"]

GATE_MODES: tuple[str, ...] = ("BUILT_IN", "ADVISORY")

#: Default high-budget threshold in Base_Currency (USD).
DEFAULT_HIGH_BUDGET_THRESHOLD_USD: Decimal = Decimal("25000000")


def high_budget_threshold_usd() -> Decimal:
    """Return the high-budget sign-off threshold in USD (default 25,000,000)."""
    return Decimal(get_settings().high_budget_threshold_usd)


def gate_mode() -> GateMode:
    """Return the configured Gate_Mode (default ``BUILT_IN``).

    Raises:
        ValueError: The configured value is neither ``BUILT_IN`` nor ``ADVISORY``.
            (Settings validation already rejects this at load; this is a guard.)
    """
    value = get_settings().gate_mode
    if value not in GATE_MODES:
        raise ValueError(
            f"Invalid Gate_Mode {value!r}; expected one of {list(GATE_MODES)}."
        )
    return value  # type: ignore[return-value]
