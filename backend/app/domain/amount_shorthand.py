"""Pure parser for shorthand monetary amounts (``12 Cr``, ``3 Lakh``, ``1.5M``).

Mirrors the frontend ``parseShorthandAmount`` (``frontend/app/studio/_components/
helpers.ts``) semantics but is Decimal-exact (no binary floats):

* suffixes (case-insensitive, optional whitespace before): ``k`` = 1,000;
  ``l`` / ``lakh`` / ``lakhs`` = 100,000; ``m`` / ``mn`` / ``million`` =
  1,000,000; ``cr`` / ``crore`` / ``crores`` = 10,000,000; ``b`` / ``bn`` /
  ``billion`` = 1,000,000,000;
* a bare number passes through; grouping commas are allowed only in proper
  thousands groups (``1,200,000``);
* anything else (empty, signs, exponents, currency symbols, unknown suffixes,
  malformed grouping) raises :class:`AmountShorthandError`.

The Indian units (``cr``/``crore``/``crores``/``l``/``lakh``/``lakhs``) are
flagged so callers can require INR for them.

Requirements: 15.3.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal

__all__ = [
    "INDIAN_SUFFIXES",
    "SUFFIX_FACTORS",
    "AmountShorthandError",
    "ParsedAmount",
    "parse_shorthand_amount",
]

SUFFIX_FACTORS: dict[str, Decimal] = {
    "k": Decimal(1_000),
    "l": Decimal(100_000),
    "lakh": Decimal(100_000),
    "lakhs": Decimal(100_000),
    "m": Decimal(1_000_000),
    "mn": Decimal(1_000_000),
    "million": Decimal(1_000_000),
    "cr": Decimal(10_000_000),
    "crore": Decimal(10_000_000),
    "crores": Decimal(10_000_000),
    "b": Decimal(1_000_000_000),
    "bn": Decimal(1_000_000_000),
    "billion": Decimal(1_000_000_000),
}

#: Suffixes that denote Indian numbering units (the amount is in INR).
INDIAN_SUFFIXES: frozenset[str] = frozenset(
    {"l", "lakh", "lakhs", "cr", "crore", "crores"}
)

_PATTERN = re.compile(
    r"^([0-9]+(?:,[0-9]{3})*(?:\.[0-9]+)?|[0-9]*\.?[0-9]+)\s*"
    r"(cr|crore|crores|l|lakh|lakhs|k|m|mn|million|b|bn|billion)?$"
)


class AmountShorthandError(ValueError):
    """The text is not a recognizable shorthand amount."""


@dataclass(frozen=True)
class ParsedAmount:
    """A parsed amount. ``suffix`` is the lower-cased unit text, or ``None``."""

    amount: Decimal
    suffix: str | None = None

    @property
    def is_indian_unit(self) -> bool:
        return self.suffix in INDIAN_SUFFIXES


def parse_shorthand_amount(raw: str) -> ParsedAmount:
    """Parse ``raw`` into an exact :class:`Decimal` amount.

    Raises:
        AmountShorthandError: ``raw`` is not a string or is not a recognizable
            amount.
    """
    if not isinstance(raw, str):
        raise AmountShorthandError("amount must be text")
    text = raw.strip().lower()
    if not text:
        raise AmountShorthandError("amount must not be empty")
    match = _PATTERN.match(text)
    if match is None:
        raise AmountShorthandError(f"unrecognized amount: {raw!r}")
    base = Decimal(match.group(1).replace(",", ""))
    suffix = match.group(2)
    factor = SUFFIX_FACTORS[suffix] if suffix else Decimal(1)
    return ParsedAmount(amount=base * factor, suffix=suffix)
