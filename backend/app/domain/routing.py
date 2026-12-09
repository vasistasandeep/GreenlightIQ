"""Pure advisory approval-routing domain functions (PBT target).

Resolves which configured approval tier an INR amount falls in and returns the
tier with its ordered approver steps. Routing is advisory only: role labels are
data, not ``UserRole`` members, and nothing here approves, rejects or submits.

No tier bound or role sequence is defined in this module. Tiers are supplied by
the caller (defaults live in ``companion_config``).

Rate direction: the rate is *INR to USD*, i.e. USD per 1 INR, matching the
``exchange_rates`` convention in ``currency.py`` (native -> USD, so
``usd = inr * rate``). Therefore ``inr = usd / inr_to_usd_rate``.

Bounds: ``lower_inr`` inclusive, ``upper_inr`` exclusive. The last tier has
``upper_inr = None`` (open-ended).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

__all__ = [
    "StepKind",
    "ApproverStep",
    "ApprovalTier",
    "RoutingConfigError",
    "validate_tiers",
    "resolve_tier",
    "usd_to_inr",
]

StepKind = Literal["RECOMMEND", "AGREE", "DECIDE", "RECORD"]


class RoutingConfigError(ValueError):
    """Raised when the tier configuration is invalid or cannot resolve an amount."""


@dataclass(frozen=True)
class ApproverStep:
    role_label: str
    kind: StepKind


@dataclass(frozen=True)
class ApprovalTier:
    name: str
    lower_inr: Decimal
    upper_inr: Decimal | None
    steps: tuple[ApproverStep, ...]


def validate_tiers(tiers: Sequence[ApprovalTier]) -> None:
    """Validate a tier configuration; raise :class:`RoutingConfigError` if bad.

    Rejects: no tiers, an empty step list, an unordered bound (upper <= lower),
    a gap or overlap between consecutive tiers, a non-final tier without an
    upper bound, and a final tier that is not open-ended.
    """
    if not tiers:
        raise RoutingConfigError("at least one approval tier is required")

    for i, tier in enumerate(tiers):
        if not tier.steps:
            raise RoutingConfigError(f"tier '{tier.name}' has no approver steps")
        if tier.upper_inr is not None and tier.upper_inr <= tier.lower_inr:
            raise RoutingConfigError(
                f"tier '{tier.name}' has unordered bounds: "
                f"upper {tier.upper_inr} <= lower {tier.lower_inr}"
            )
        if i < len(tiers) - 1:
            if tier.upper_inr is None:
                raise RoutingConfigError(
                    f"tier '{tier.name}' is open-ended but is not the last tier"
                )
            nxt = tiers[i + 1]
            if nxt.lower_inr > tier.upper_inr:
                raise RoutingConfigError(
                    f"gap between tier '{tier.name}' and '{nxt.name}': "
                    f"{tier.upper_inr} to {nxt.lower_inr}"
                )
            if nxt.lower_inr < tier.upper_inr:
                raise RoutingConfigError(
                    f"overlap between tier '{tier.name}' and '{nxt.name}': "
                    f"{nxt.lower_inr} to {tier.upper_inr}"
                )
        elif tier.upper_inr is not None:
            raise RoutingConfigError(f"last tier '{tier.name}' must be open-ended")


def resolve_tier(inr_amount: Decimal, tiers: Sequence[ApprovalTier]) -> ApprovalTier:
    """Return the single tier containing ``inr_amount`` (lower incl., upper excl.).

    Validates the configuration first. Raises :class:`RoutingConfigError` when
    the configuration is invalid or the amount lies below the first tier.
    """
    validate_tiers(tiers)
    for tier in tiers:
        if inr_amount >= tier.lower_inr and (
            tier.upper_inr is None or inr_amount < tier.upper_inr
        ):
            return tier
    raise RoutingConfigError(f"no approval tier contains INR amount {inr_amount}")


def usd_to_inr(usd: Decimal, inr_to_usd_rate: Decimal) -> Decimal:
    """Convert USD to INR as ``usd / inr_to_usd_rate`` (rate is USD per 1 INR)."""
    if inr_to_usd_rate <= 0:
        raise RoutingConfigError("inr_to_usd_rate must be positive")
    return usd / inr_to_usd_rate
