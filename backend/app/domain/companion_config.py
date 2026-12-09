"""Pure configuration parsing for the Greenlighting Decision Companion.

The optional ``model_versions.guardrail_params["companion"]`` block carries the
values that change reported figures (Requirements 5.4, 5.5, 6.1, 6.2, 6.5, 7.4,
7.5, 7.8): category thresholds, fallback score weights, IRR horizon and
iteration limit, Revenue_Basis selection, routing tiers, an optional fixed
INR-to-USD budget-rate override with an effective date, and ageing buckets.

Behaviour:
    * ``parse_companion_config(raw)`` builds a fully validated new
      :class:`CompanionConfig` or raises :class:`CompanionConfigError`. Nothing
      is applied partially. Keys omitted from the block take the in-code
      defaults. Unknown keys are **rejected** (fail closed, so a misspelt key
      never silently leaves a default in force).
    * ``resolve_companion_config(guardrail_params)`` returns a
      :class:`ResolvedCompanionConfig` with ``source`` of ``MODEL_VERSION`` (a
      ``companion`` block is present) or ``DEFAULTS``. While the source is
      ``DEFAULTS`` the ``label`` is "illustrative, pending business
      confirmation".

Raw block shape (JSON-compatible; numbers may be JSON numbers or strings)::

    {
      "category_thresholds": {"a_plus_min": 85, "a_min": 70, "b_min": 55},
      "fallback_weights": {"CPVH": "0.25", ...},
      "irr_horizon_months": 36,
      "irr_iteration_limit": 200,
      "revenue_basis": "TOTAL_MODELED_VALUE",
      "routing_tiers": [
        {"name": "...", "lower_inr": 0, "upper_inr": 50000000,
         "steps": [{"role_label": "CCO", "kind": "DECIDE"}]}
      ],
      "fx_override": {"inr_to_usd_rate": "0.012", "effective_from": "2025-04-01"} | null,
      "ageing_bucket_days": [7, 30],
      "verdict_category_caps": {"GREENLIGHT": null, "NEGOTIATE_HARD": "B", "PASS": "C"}
    }

Rate convention for ``fx_override``: USD per 1 INR (see ``routing.usd_to_inr``).

This module is pure: no I/O, no database access, no global state.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Literal, get_args

from app.domain.categorisation import (
    DEFAULT_FALLBACK_WEIGHTS,
    DEFAULT_THRESHOLDS,
    DEFAULT_VERDICT_CATEGORY_CAPS,
    VERDICTS,
    CategoryThresholds,
    ConfigError,
    PremiereCategory,
    fallback_score,
    validate_thresholds,
)
from app.domain.reports import DEFAULT_AGEING_BUCKETS, AgeBucketSpec, ageing
from app.domain.routing import (
    ApprovalTier,
    ApproverStep,
    RoutingConfigError,
    StepKind,
    validate_tiers,
)

__all__ = [
    "COMPANION_BLOCK_KEY",
    "ILLUSTRATIVE_LABEL",
    "CONFIG_SOURCE_DEFAULTS",
    "CONFIG_SOURCE_MODEL_VERSION",
    "REVENUE_BASIS_TOTAL_MODELED_VALUE",
    "CRORE",
    "CompanionConfigError",
    "FxOverride",
    "CompanionConfig",
    "ResolvedCompanionConfig",
    "DEFAULT_ROUTING_TIERS",
    "DEFAULT_COMPANION_CONFIG",
    "parse_companion_config",
    "resolve_companion_config",
    "config_to_dict",
]

COMPANION_BLOCK_KEY = "companion"
ILLUSTRATIVE_LABEL = "illustrative, pending business confirmation"
CONFIG_SOURCE_MODEL_VERSION = "MODEL_VERSION"
CONFIG_SOURCE_DEFAULTS = "DEFAULTS"
REVENUE_BASIS_TOTAL_MODELED_VALUE = "TOTAL_MODELED_VALUE"
_ALLOWED_REVENUE_BASES = (REVENUE_BASIS_TOTAL_MODELED_VALUE,)

CRORE = Decimal("10000000")

_MAX_HORIZON_MONTHS = 600
_MAX_ITERATION_LIMIT = 100_000
_STEP_KINDS = frozenset(get_args(StepKind))

_KNOWN_KEYS = frozenset(
    {
        "category_thresholds",
        "fallback_weights",
        "irr_horizon_months",
        "irr_iteration_limit",
        "revenue_basis",
        "routing_tiers",
        "fx_override",
        "ageing_bucket_days",
        "verdict_category_caps",
    }
)


class CompanionConfigError(ValueError):
    """Raised when the companion configuration block is invalid (R5.4, R5.5, R6.5, R7.8)."""


@dataclass(frozen=True)
class FxOverride:
    """Fixed INR-to-USD budget rate (USD per 1 INR) applying from ``effective_from``."""

    inr_to_usd_rate: Decimal
    effective_from: date

    def applies_on(self, on: date) -> bool:
        """True when ``on`` is on or after the effective date."""
        return on >= self.effective_from


@dataclass(frozen=True)
class CompanionConfig:
    category_thresholds: CategoryThresholds
    fallback_weights: Mapping[str, Decimal]
    irr_horizon_months: int
    irr_iteration_limit: int
    revenue_basis: str
    routing_tiers: tuple[ApprovalTier, ...]
    ageing_buckets: tuple[AgeBucketSpec, ...]
    fx_override: FxOverride | None = None
    #: Verdict -> cap category or None (R23.3, R23.6); defaults are illustrative.
    verdict_category_caps: Mapping[str, PremiereCategory | None] = field(
        default_factory=lambda: dict(DEFAULT_VERDICT_CATEGORY_CAPS)
    )


@dataclass(frozen=True)
class ResolvedCompanionConfig:
    config: CompanionConfig
    source: Literal["MODEL_VERSION", "DEFAULTS"]
    label: str | None  # ILLUSTRATIVE_LABEL while source == DEFAULTS, else None


def _tier(name: str, lower_cr: str, upper_cr: str | None, steps: Sequence[tuple[str, str]]):
    return ApprovalTier(
        name=name,
        lower_inr=Decimal(lower_cr) * CRORE,
        upper_inr=None if upper_cr is None else Decimal(upper_cr) * CRORE,
        steps=tuple(ApproverStep(role_label=r, kind=k) for r, k in steps),  # type: ignore[arg-type]
    )


_SENIOR_CHAIN = (
    ("CCO", "RECOMMEND"),
    ("CRO", "AGREE"),
    ("CEO", "DECIDE"),
    ("CFO", "DECIDE"),
)

#: Default routing tiers as data (R7.4); illustrative, advisory only. INR; 1 Cr = 10^7.
DEFAULT_ROUTING_TIERS: tuple[ApprovalTier, ...] = (
    _tier("BELOW_5_CR", "0", "5", (("CCO", "DECIDE"), ("BUSINESS_HEAD", "RECORD"))),
    _tier("5_CR_TO_128_CR", "5", "128", _SENIOR_CHAIN),
    _tier("128_CR_AND_ABOVE", "128", None, (*_SENIOR_CHAIN, ("SPE", "DECIDE"))),
)

DEFAULT_COMPANION_CONFIG = CompanionConfig(
    category_thresholds=DEFAULT_THRESHOLDS,
    fallback_weights=dict(DEFAULT_FALLBACK_WEIGHTS),
    irr_horizon_months=36,
    irr_iteration_limit=200,
    revenue_basis=REVENUE_BASIS_TOTAL_MODELED_VALUE,
    routing_tiers=DEFAULT_ROUTING_TIERS,
    ageing_buckets=DEFAULT_AGEING_BUCKETS,
    fx_override=None,
    verdict_category_caps=dict(DEFAULT_VERDICT_CATEGORY_CAPS),
)


# --------------------------------------------------------------------------- #
# Field coercion helpers
# --------------------------------------------------------------------------- #


def _decimal(value: Any, field: str) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (int, str, float, Decimal)):
        raise CompanionConfigError(f"{field} must be a number, got {type(value).__name__}")
    try:
        d = Decimal(str(value)) if isinstance(value, float) else Decimal(value)
    except (InvalidOperation, ValueError) as exc:
        raise CompanionConfigError(f"{field} is not a valid number: {value!r}") from exc
    if not d.is_finite():
        raise CompanionConfigError(f"{field} must be finite, got {value!r}")
    return d


def _int(value: Any, field: str, *, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise CompanionConfigError(f"{field} must be an integer, got {value!r}")
    if not minimum <= value <= maximum:
        raise CompanionConfigError(f"{field} must be between {minimum} and {maximum}, got {value}")
    return value


def _mapping(value: Any, field: str, allowed: frozenset[str] | None = None) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise CompanionConfigError(f"{field} must be an object, got {type(value).__name__}")
    if allowed is not None:
        unknown = sorted(str(k) for k in value if k not in allowed)
        if unknown:
            raise CompanionConfigError(
                f"{field} has unknown key(s): {', '.join(unknown)}; allowed: "
                f"{', '.join(sorted(allowed))}"
            )
    return value


def _sequence(value: Any, field: str) -> Sequence[Any]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise CompanionConfigError(f"{field} must be a list, got {type(value).__name__}")
    return value


def _parse_thresholds(raw: Any) -> CategoryThresholds:
    keys = frozenset({"a_plus_min", "a_min", "b_min"})
    m = _mapping(raw, "category_thresholds", keys)
    missing = sorted(keys - set(m))
    if missing:
        raise CompanionConfigError(
            f"category_thresholds is missing required key(s): {', '.join(missing)}"
        )
    t = CategoryThresholds(
        a_plus_min=_decimal(m["a_plus_min"], "category_thresholds.a_plus_min"),
        a_min=_decimal(m["a_min"], "category_thresholds.a_min"),
        b_min=_decimal(m["b_min"], "category_thresholds.b_min"),
    )
    try:
        validate_thresholds(t)
    except ConfigError as exc:
        raise CompanionConfigError(f"category_thresholds invalid: {exc}") from exc
    return t


def _parse_weights(raw: Any) -> dict[str, Decimal]:
    m = _mapping(raw, "fallback_weights")
    if not m:
        raise CompanionConfigError("fallback_weights must not be empty")
    weights = {str(k): _decimal(v, f"fallback_weights.{k}") for k, v in m.items()}
    try:
        fallback_score([], weights)  # validates non-negative, finite, sums to 1
    except ConfigError as exc:
        raise CompanionConfigError(f"fallback_weights invalid: {exc}") from exc
    return weights


def _parse_caps(raw: Any) -> dict[str, PremiereCategory | None]:
    m = _mapping(raw, "verdict_category_caps", frozenset(VERDICTS))
    missing = [v for v in VERDICTS if v not in m]
    if missing:
        raise CompanionConfigError(
            f"verdict_category_caps is missing verdict(s): {', '.join(missing)}"
        )
    valid = [c.value for c in PremiereCategory]
    caps: dict[str, PremiereCategory | None] = {}
    for verdict in VERDICTS:
        value = m[verdict]
        if value is None:
            caps[verdict] = None
        elif isinstance(value, PremiereCategory):
            caps[verdict] = value
        elif isinstance(value, str) and value in valid:
            caps[verdict] = PremiereCategory(value)
        else:
            raise CompanionConfigError(
                f"verdict_category_caps.{verdict} must be null or one of {valid}, got {value!r}"
            )
    return caps


def _parse_tiers(raw: Any) -> tuple[ApprovalTier, ...]:
    items = _sequence(raw, "routing_tiers")
    tier_keys = frozenset({"name", "lower_inr", "upper_inr", "steps"})
    step_keys = frozenset({"role_label", "kind"})
    tiers: list[ApprovalTier] = []
    for i, item in enumerate(items):
        where = f"routing_tiers[{i}]"
        m = _mapping(item, where, tier_keys)
        for req in ("name", "lower_inr", "steps"):
            if req not in m:
                raise CompanionConfigError(f"{where} is missing required key: {req}")
        name = m["name"]
        if not isinstance(name, str) or not name.strip():
            raise CompanionConfigError(f"{where}.name must be a non-empty string")
        lower = _decimal(m["lower_inr"], f"{where}.lower_inr")
        upper_raw = m.get("upper_inr")
        upper = None if upper_raw is None else _decimal(upper_raw, f"{where}.upper_inr")
        steps: list[ApproverStep] = []
        for j, s in enumerate(_sequence(m["steps"], f"{where}.steps")):
            sw = f"{where}.steps[{j}]"
            sm = _mapping(s, sw, step_keys)
            role, kind = sm.get("role_label"), sm.get("kind")
            if not isinstance(role, str) or not role.strip():
                raise CompanionConfigError(f"{sw}.role_label must be a non-empty string")
            if kind not in _STEP_KINDS:
                raise CompanionConfigError(
                    f"{sw}.kind must be one of {sorted(_STEP_KINDS)}, got {kind!r}"
                )
            steps.append(ApproverStep(role_label=role, kind=kind))
        tiers.append(ApprovalTier(name=name, lower_inr=lower, upper_inr=upper, steps=tuple(steps)))
    names = [t.name for t in tiers]
    dupes = sorted({n for n in names if names.count(n) > 1})
    if dupes:
        raise CompanionConfigError(f"routing_tiers has duplicate tier name(s): {', '.join(dupes)}")
    if tiers and tiers[0].lower_inr != 0:
        raise CompanionConfigError(
            f"routing_tiers invalid: first tier '{tiers[0].name}' must start at 0 so every "
            f"non-negative cost resolves a tier (lower_inr is {tiers[0].lower_inr})"
        )
    try:
        validate_tiers(tiers)
    except RoutingConfigError as exc:
        raise CompanionConfigError(f"routing_tiers invalid: {exc}") from exc
    return tuple(tiers)


def _parse_fx_override(raw: Any) -> FxOverride | None:
    if raw is None:
        return None
    m = _mapping(raw, "fx_override", frozenset({"inr_to_usd_rate", "effective_from"}))
    for req in ("inr_to_usd_rate", "effective_from"):
        if req not in m:
            raise CompanionConfigError(f"fx_override is missing required key: {req}")
    rate = _decimal(m["inr_to_usd_rate"], "fx_override.inr_to_usd_rate")
    if rate <= 0:
        raise CompanionConfigError(f"fx_override.inr_to_usd_rate must be positive, got {rate}")
    eff = m["effective_from"]
    if isinstance(eff, datetime):
        eff = eff.date()
    elif isinstance(eff, str):
        try:
            eff = date.fromisoformat(eff)
        except ValueError as exc:
            raise CompanionConfigError(
                f"fx_override.effective_from must be an ISO date (YYYY-MM-DD), got {eff!r}"
            ) from exc
    elif not isinstance(eff, date):
        raise CompanionConfigError(
            f"fx_override.effective_from must be an ISO date (YYYY-MM-DD), got {eff!r}"
        )
    return FxOverride(inr_to_usd_rate=rate, effective_from=eff)


def _parse_ageing(raw: Any) -> tuple[AgeBucketSpec, ...]:
    days = [
        _int(d, f"ageing_bucket_days[{i}]", minimum=0, maximum=36_500)
        for i, d in enumerate(_sequence(raw, "ageing_bucket_days"))
    ]
    if not days:
        raise CompanionConfigError("ageing_bucket_days must contain at least one bound")
    specs: list[AgeBucketSpec] = []
    prev: int | None = None
    for d in days:
        label = f"0-{d} days" if prev is None else f"{prev + 1}-{d} days"
        specs.append(AgeBucketSpec(label, d))
        prev = d
    specs.append(AgeBucketSpec(f"over {days[-1]} days", None))
    try:
        ageing([], datetime.now(UTC), specs)  # reuse reports' bucket validation
    except ValueError as exc:
        raise CompanionConfigError(f"ageing_bucket_days invalid: {exc}") from exc
    return tuple(specs)


# --------------------------------------------------------------------------- #
# Public API
# --------------------------------------------------------------------------- #


def parse_companion_config(raw: Mapping[str, Any] | None) -> CompanionConfig:
    """Validate a ``companion`` block into a new :class:`CompanionConfig`.

    ``None`` or an empty mapping yields the defaults. Omitted keys take their
    defaults. Any invalid or unknown value raises :class:`CompanionConfigError`
    naming the offending field; nothing is partially applied.
    """
    if raw is None:
        return DEFAULT_COMPANION_CONFIG
    block = _mapping(raw, COMPANION_BLOCK_KEY, _KNOWN_KEYS)
    d = DEFAULT_COMPANION_CONFIG

    thresholds = (
        _parse_thresholds(block["category_thresholds"])
        if "category_thresholds" in block
        else d.category_thresholds
    )
    weights = (
        _parse_weights(block["fallback_weights"])
        if "fallback_weights" in block
        else dict(d.fallback_weights)
    )
    horizon = (
        _int(
            block["irr_horizon_months"],
            "irr_horizon_months",
            minimum=1,
            maximum=_MAX_HORIZON_MONTHS,
        )
        if "irr_horizon_months" in block
        else d.irr_horizon_months
    )
    limit = (
        _int(
            block["irr_iteration_limit"],
            "irr_iteration_limit",
            minimum=1,
            maximum=_MAX_ITERATION_LIMIT,
        )
        if "irr_iteration_limit" in block
        else d.irr_iteration_limit
    )
    basis = block.get("revenue_basis", d.revenue_basis)
    if basis not in _ALLOWED_REVENUE_BASES:
        raise CompanionConfigError(
            f"revenue_basis must be one of {list(_ALLOWED_REVENUE_BASES)}, got {basis!r}"
        )
    tiers = _parse_tiers(block["routing_tiers"]) if "routing_tiers" in block else d.routing_tiers
    fx = _parse_fx_override(block["fx_override"]) if "fx_override" in block else d.fx_override
    buckets = (
        _parse_ageing(block["ageing_bucket_days"])
        if "ageing_bucket_days" in block
        else d.ageing_buckets
    )
    caps = (
        _parse_caps(block["verdict_category_caps"])
        if "verdict_category_caps" in block
        else dict(d.verdict_category_caps)
    )
    return CompanionConfig(
        category_thresholds=thresholds,
        fallback_weights=weights,
        irr_horizon_months=horizon,
        irr_iteration_limit=limit,
        revenue_basis=basis,
        routing_tiers=tiers,
        ageing_buckets=buckets,
        fx_override=fx,
        verdict_category_caps=caps,
    )


def resolve_companion_config(
    guardrail_params: Mapping[str, Any] | None,
) -> ResolvedCompanionConfig:
    """Resolve the config from a model version's ``guardrail_params``.

    No ``companion`` block (or ``guardrail_params`` is None/empty) gives the
    defaults with ``source="DEFAULTS"`` and the illustrative label. A present
    block is parsed (``source="MODEL_VERSION"``); an invalid block raises
    :class:`CompanionConfigError` and never falls back to defaults (R5.5).
    """
    if guardrail_params is not None and not isinstance(guardrail_params, Mapping):
        raise CompanionConfigError(
            f"guardrail_params must be an object, got {type(guardrail_params).__name__}"
        )
    if not guardrail_params or guardrail_params.get(COMPANION_BLOCK_KEY) is None:
        return ResolvedCompanionConfig(
            config=DEFAULT_COMPANION_CONFIG,
            source=CONFIG_SOURCE_DEFAULTS,
            label=ILLUSTRATIVE_LABEL,
        )
    config = parse_companion_config(guardrail_params[COMPANION_BLOCK_KEY])
    return ResolvedCompanionConfig(config=config, source=CONFIG_SOURCE_MODEL_VERSION, label=None)


def config_to_dict(config: CompanionConfig) -> dict[str, Any]:
    """JSON-compatible form of a config (Decimals as strings) for ``config_applied``.

    The output round-trips through :func:`parse_companion_config`.
    """
    t = config.category_thresholds
    return {
        "category_thresholds": {
            "a_plus_min": str(t.a_plus_min),
            "a_min": str(t.a_min),
            "b_min": str(t.b_min),
        },
        "fallback_weights": {k: str(v) for k, v in config.fallback_weights.items()},
        "irr_horizon_months": config.irr_horizon_months,
        "irr_iteration_limit": config.irr_iteration_limit,
        "revenue_basis": config.revenue_basis,
        "routing_tiers": [
            {
                "name": tier.name,
                "lower_inr": str(tier.lower_inr),
                "upper_inr": None if tier.upper_inr is None else str(tier.upper_inr),
                "steps": [{"role_label": s.role_label, "kind": s.kind} for s in tier.steps],
            }
            for tier in config.routing_tiers
        ],
        "fx_override": (
            None
            if config.fx_override is None
            else {
                "inr_to_usd_rate": str(config.fx_override.inr_to_usd_rate),
                "effective_from": config.fx_override.effective_from.isoformat(),
            }
        ),
        "ageing_bucket_days": [b.max_days for b in config.ageing_buckets if b.max_days is not None],
        "verdict_category_caps": {
            v: (None if c is None else PremiereCategory(c).value)
            for v, c in config.verdict_category_caps.items()
        },
    }
