"""Greenlighting Decision Companion bundle assembly (read-only).

``build_bundle`` assembles, for one title (optionally pinned to one stored title
version), everything the companion surfaces show:

* **benchmark**: the Benchmark_Verdict, its guardrail checks and headline figures,
  from a no-override ``Guardrails_Engine.evaluate_scenario`` (identical math to
  ``evaluate`` through the shared ``_compute`` core, so the verdict equals the
  persisted one; demo invariance, R4.1, R20.7).
* **finance**: IRR (from the milestone schedule and monthly margin), Gross_Margin
  on the configured Revenue_Basis, and Variance of the Finalised figures against
  the Benchmark figures for cost, Revenue_Basis, Gross_Margin and IRR (R1-R3).
* **category**: a Premiere_Category *suggestion* from the supplied Programming
  Total Score (labelled ``SUPPLIED``) or the deterministic ``fallback_score``
  (labelled ``FALLBACK``), with score, thresholds and source (R5).
* **routing_preview**: advisory approval tier for the INR-equivalent cost, using
  the dated ``exchange_rates`` INR rate or the configured fixed override (R7).
  An unavailable rate is a *section error* (``EXCHANGE_RATE_UNAVAILABLE``); the
  rest of the bundle is still returned.
* **verdict_comparison**: present only when finalised figures exist; a second
  ``evaluate_scenario`` with :class:`FinalisedOverrides` (R4). The key is absent
  otherwise (``CompanionBundle.to_dict`` omits it).

Read-only guarantee: this module never calls ``Guardrails_Engine._persist``, the
audit service, a repository write or ``commit``. The default collaborators hand
the engine guard objects that raise if a write path is ever touched, and the
session is only used by read repositories.

Collaborators are injectable (:class:`CompanionCollaborators`) so the engine is
testable with in-memory fakes.
"""

from __future__ import annotations

import dataclasses
import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import ROUND_FLOOR, Decimal
from typing import Any, Literal

from app.core.errors import ExchangeRateUnavailableError, TitleNotFoundError
from app.domain.categorisation import (
    CategoryThresholds,
    ConfigError,
    PremiereCategory,
    ScoreOutOfRange,
    apply_verdict_cap,
    categorise,
    fallback_score,
)
from app.domain.companion_config import (
    ILLUSTRATIVE_LABEL,
    REVENUE_BASIS_TOTAL_MODELED_VALUE,
    CompanionConfig,
    ResolvedCompanionConfig,
    config_to_dict,
    resolve_companion_config,
)
from app.domain.currency import (
    BASE_CURRENCY,
    MissingExchangeRateError,
    normalize_to_usd,
)
from app.domain.currency import (
    ExchangeRate as DomainExchangeRate,
)
from app.domain.finance import (
    ILLUSTRATIVE_IRR_LABEL,
    FigureOrNull,
    IrrResult,
    VarianceResult,
    build_cash_flow_series,
    compute_irr,
    gross_margin_pct,
    variance,
)
from app.domain.routing import ApprovalTier, RoutingConfigError, resolve_tier, usd_to_inr
from app.domain.sensitivity import scale_milestones
from app.domain.verdict_comparison import (
    FIGURE_FIELDS,
    FigureSource,
    FinalisedFigures,
    build_comparison,
    label_sources,
    map_finalised_figures,
    validate_finalised_figures,
)

__all__ = [
    "ROUTING_LABEL",
    "SUGGESTION_LABEL",
    "EXCHANGE_RATE_UNAVAILABLE",
    "SectionError",
    "BenchmarkSection",
    "FinanceSide",
    "FinanceSection",
    "CategorySection",
    "RoutingPreview",
    "CompanionBundle",
    "CompanionCollaborators",
    "default_collaborators",
    "build_bundle",
    "GUARDRAIL_FIGURE_FIELDS",
    "merge_companion_inputs",
]

ROUTING_LABEL = "advisory; the approval system is the system of record for approvals"
SUGGESTION_LABEL = "suggestion only; not a decision"
EXCHANGE_RATE_UNAVAILABLE = "EXCHANGE_RATE_UNAVAILABLE"

# Separate snapshot keys the benchmark input provider ignores (design Decision 6).
SNAPSHOT_FINALISED_KEY = "finalised_figures"
SNAPSHOT_SCORE_KEY = "programming_total_score"

_ONE = Decimal(1)
_INR = "INR"


# --------------------------------------------------------------------------- #
# Result types
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class SectionError:
    """A per-section failure; the rest of the bundle is still returned."""

    code: str
    message: str
    details: dict[str, Any] | None = None


@dataclass(frozen=True)
class BenchmarkSection:
    verdict: str
    checks: list[dict[str, Any]]
    figures: dict[str, Any]
    source: Literal["BENCHMARK"] = "BENCHMARK"


@dataclass(frozen=True)
class FinanceSide:
    """Finance figures for one side (BENCHMARK or FINALISED)."""

    source: Literal["BENCHMARK", "FINALISED"]
    cost_usd: Decimal
    revenue_basis_usd: Decimal | None
    gross_margin: FigureOrNull
    irr: IrrResult | None
    irr_error: SectionError | None = None
    #: Figure_Source of the Gross_Margin / IRR figure (R25.1, R25.4): BENCHMARK
    #: for modeled cash flows, SUPPLIED when finalised figures supply the value.
    gross_margin_figure_source: Literal["BENCHMARK", "SUPPLIED"] = "BENCHMARK"
    #: Illustrative_IRR_Label while the source is BENCHMARK, else None (R25.1, R25.4).
    gross_margin_label: str | None = None
    irr_figure_source: Literal["BENCHMARK", "SUPPLIED"] = "BENCHMARK"
    irr_label: str | None = None


@dataclass(frozen=True)
class FinanceSection:
    revenue_basis: str
    benchmark: FinanceSide
    finalised: FinanceSide | None
    #: Variance of the finalised figure against the benchmark figure, keyed
    #: ``cost``, ``revenue_basis``, ``gross_margin``, ``irr`` (null + reason code
    #: ``NO_COMPARISON_FIGURE`` when no finalised figure exists).
    variance: dict[str, VarianceResult]


@dataclass(frozen=True)
class CategorySection:
    value: PremiereCategory
    score: Decimal
    score_source: Literal["SUPPLIED", "FALLBACK"]
    thresholds: CategoryThresholds
    suggestion: bool = True
    label: str = SUGGESTION_LABEL
    #: Category before the verdict cap (R23.5); `value` is the final category.
    raw_category: PremiereCategory | None = None
    #: Verdict_Cap consulted for the Benchmark_Verdict, or None (R23.5).
    applied_cap: PremiereCategory | None = None
    #: Illustrative label while the default cap mapping is in force (R23.6).
    cap_label: str | None = None


@dataclass(frozen=True)
class RoutingPreview:
    tier: ApprovalTier
    inr_amount: Decimal
    rate: Decimal  # USD per 1 INR
    rate_date: date
    rate_source: Literal["EXCHANGE_RATES", "FIXED_OVERRIDE"]
    label: str = ROUTING_LABEL


@dataclass(frozen=True)
class CompanionBundle:
    title_id: uuid.UUID
    title_version: dict[str, Any]
    model_version_stamp: uuid.UUID
    config_applied: dict[str, Any]
    config_source: str
    benchmark: BenchmarkSection
    finance: FinanceSection | None
    category: CategorySection | None
    routing_preview: RoutingPreview | None
    figure_sources: dict[str, FigureSource]
    #: ``None`` when no finalised figures exist; ``to_dict`` then omits the key.
    verdict_comparison: dict[str, Any] | None = None
    section_errors: dict[str, SectionError] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Plain-dict form (Decimals kept as ``Decimal``; the API layer stringifies).

        The ``verdict_comparison`` key is ABSENT (not null/empty) when there are
        no finalised figures (R4.5).
        """
        data = dataclasses.asdict(self)
        if self.verdict_comparison is None:
            data.pop("verdict_comparison", None)
        return data


# --------------------------------------------------------------------------- #
# Collaborators
# --------------------------------------------------------------------------- #


@dataclass
class CompanionCollaborators:
    """Everything the engine reads. All members are read-only.

    * ``guardrails``: object with ``evaluate_scenario`` (a ``Guardrails_Engine``).
    * ``input_provider``: ``get_inputs(title_id)`` (the valuation provider).
    * ``title_versions``: ``get(id)`` and ``get_active(title_id)``.
    * ``model_versions``: ``get(id)`` and ``get_active()``.
    * ``exchange_rates``: ``get_rate(from, to, date)`` and ``get_latest_rate``.
    * ``license_terms``: ``list_for_title(title_id)`` (milestone fallback).
    """

    guardrails: Any
    input_provider: Any
    title_versions: Any
    model_versions: Any
    exchange_rates: Any
    license_terms: Any


class _WriteForbidden:
    """Stand-in for write collaborators; any use is a programming error."""

    def __init__(self, name: str) -> None:
        self._name = name

    def __getattr__(self, attr: str) -> Any:
        raise AssertionError(
            f"companion bundle is read-only; {self._name}.{attr} must not be used"
        )


def default_collaborators(
    session: Any, *, title_id: uuid.UUID, title_version_id: uuid.UUID | None
) -> CompanionCollaborators:
    """Build production collaborators over ``session`` (read repositories only).

    The provider import is deferred: the input providers live in the API
    dependency module, and importing it at module load would invert the
    domain -> engines -> repositories -> api layering.
    """
    from app.api.deps import SnapshotValuationInputProvider, get_input_provider
    from app.engines.guardrails import Guardrails_Engine
    from app.engines.model_versioning import ModelVersioningEngine
    from app.repositories.exchange_rates import ExchangeRateRepository
    from app.repositories.license_terms import LicenseTermRepository
    from app.repositories.metadata_vectors import MetadataVectorRepository
    from app.repositories.model_versions import ModelVersionRepository
    from app.repositories.telemetry import TelemetryRepository
    from app.repositories.titles import TitleRepository, TitleVersionRepository

    title_versions = TitleVersionRepository(session)
    # The active version uses the full provider chain (identical to evaluate); a
    # pinned non-active version reads that version's snapshot directly.
    provider: Any = get_input_provider(session)
    if title_version_id is not None:
        provider = _PinnedProvider(
            title_versions=title_versions,
            title_id=title_id,
            title_version_id=title_version_id,
            active_provider=provider,
            pinned_provider=SnapshotValuationInputProvider(
                session, title_version_id=title_version_id
            ),
        )

    exchange_rates = ExchangeRateRepository(session)
    license_terms = LicenseTermRepository(session)
    guardrails = Guardrails_Engine(
        title_repository=TitleRepository(session),
        projection_repository=_WriteForbidden("projection_repository"),
        exchange_rate_repository=exchange_rates,
        license_term_repository=license_terms,
        telemetry_repository=TelemetryRepository(session),
        model_versioning_engine=ModelVersioningEngine(ModelVersionRepository(session)),
        audit_service=_WriteForbidden("audit_service"),
        input_provider=provider,
        metadata_vector_repo=MetadataVectorRepository(session),
    )
    return CompanionCollaborators(
        guardrails=guardrails,
        input_provider=provider,
        title_versions=title_versions,
        model_versions=ModelVersionRepository(session),
        exchange_rates=exchange_rates,
        license_terms=license_terms,
    )


@dataclass
class _PinnedProvider:
    """Uses the full provider chain when the pinned version is the active one."""

    title_versions: Any
    title_id: uuid.UUID
    title_version_id: uuid.UUID
    active_provider: Any
    pinned_provider: Any

    async def get_inputs(self, title_id: uuid.UUID) -> Any:
        active = await self.title_versions.get_active(self.title_id)
        if active is not None and active.title_version_id == self.title_version_id:
            return await self.active_provider.get_inputs(title_id)
        return await self.pinned_provider.get_inputs(title_id)


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #


def _checks_view(result: Any) -> dict[str, Any]:
    return {
        "verdict": result["recommendation_status"],
        "checks": list(result["explanation"]["checks"]),
    }


def _figures(result: Any, inputs: Any) -> dict[str, Any]:
    snap = result.get("inputs_snapshot", {})
    return {
        "cost_usd": result["normalized_cost_usd"],
        "revenue_basis_usd": result["ltv_total_modeled_value"],
        "projected_viewing_hours": snap.get("projected_viewing_hours"),
        "churn_reduction_pct": result["churn_reduction_pct"],
        "monthly_margin": inputs.monthly_margin,
        "calculated_cpvh": result["calculated_cpvh"],
        "ltv_to_cost_multiple": result["ltv_to_cost_multiple"],
        "payback_horizon_months": result["payback_horizon_months"],
    }


def _revenue_basis(config: CompanionConfig, result: Any) -> Decimal | None:
    if config.revenue_basis == REVENUE_BASIS_TOTAL_MODELED_VALUE:
        return result["ltv_total_modeled_value"]
    raise ValueError(f"unsupported revenue_basis {config.revenue_basis!r}")


async def _lookup_rate(
    rates: Any, currency: str, on: date
) -> Any | None:
    row = await rates.get_rate(currency, BASE_CURRENCY, on)
    if row is None:
        row = await rates.get_latest_rate(currency, BASE_CURRENCY)
    return row


def _finance_side(
    *,
    source: Literal["BENCHMARK", "FINALISED"],
    cost_usd: Decimal,
    revenue: Decimal | None,
    milestones: list[dict[str, Any]],
    monthly_margin: Decimal,
    config: CompanionConfig,
    rate_date: date,
    rate_table: dict[str, DomainExchangeRate],
    gm_supplied: bool = False,
    irr_supplied: bool = False,
) -> FinanceSide:
    gm = (
        gross_margin_pct(revenue, cost_usd)
        if revenue is not None
        else FigureOrNull(None, "NO_REVENUE_BASIS")
    )
    irr: IrrResult | None = None
    irr_error: SectionError | None = None
    try:
        series = build_cash_flow_series(
            milestones,
            monthly_margin,
            config.irr_horizon_months,
            rate_date,
            lambda currency, _on: rate_table.get(currency),
        )
        irr = compute_irr(series.flows, iteration_limit=config.irr_iteration_limit)
    except MissingExchangeRateError as exc:
        irr_error = SectionError(
            EXCHANGE_RATE_UNAVAILABLE,
            str(exc),
            {"from_currency": exc.from_currency, "to_currency": exc.to_currency},
        )
    return FinanceSide(
        source=source,
        cost_usd=cost_usd,
        revenue_basis_usd=revenue,
        gross_margin=gm,
        irr=irr,
        irr_error=irr_error,
        gross_margin_figure_source="SUPPLIED" if gm_supplied else "BENCHMARK",
        gross_margin_label=None if gm_supplied else ILLUSTRATIVE_IRR_LABEL,
        irr_figure_source="SUPPLIED" if irr_supplied else "BENCHMARK",
        irr_label=None if irr_supplied else ILLUSTRATIVE_IRR_LABEL,
    )


def _annual(side: FinanceSide | None) -> Decimal | None:
    return side.irr.annual_rate if side is not None and side.irr is not None else None


async def _routing_preview(
    collab: CompanionCollaborators,
    config: CompanionConfig,
    cost_usd: Decimal,
    rate_date: date,
) -> RoutingPreview:
    override = config.fx_override
    if override is not None and override.applies_on(rate_date):
        rate = override.inr_to_usd_rate
        used_date = rate_date
        source: Literal["EXCHANGE_RATES", "FIXED_OVERRIDE"] = "FIXED_OVERRIDE"
    else:
        row = await _lookup_rate(collab.exchange_rates, _INR, rate_date)
        if row is None:
            raise ExchangeRateUnavailableError(
                f"No exchange rate available to convert {_INR} to {BASE_CURRENCY} "
                f"on {rate_date.isoformat()}.",
                details={
                    "from_currency": _INR,
                    "to_currency": BASE_CURRENCY,
                    "rate_date": rate_date.isoformat(),
                },
            )
        rate = Decimal(row.rate)
        used_date = row.rate_date
        source = "EXCHANGE_RATES"
    inr = usd_to_inr(cost_usd, rate)
    tier = resolve_tier(inr, config.routing_tiers)
    # Report to 2 dp, rounded down so the shown amount can never sit in a
    # different tier than the one resolved on the unrounded value (tier bounds
    # are whole rupees). Also avoids the exponent form ("5.0E+7") on the wire.
    inr = inr.quantize(Decimal("0.01"), rounding=ROUND_FLOOR)
    return RoutingPreview(
        tier=tier, inr_amount=inr, rate=rate, rate_date=used_date, rate_source=source
    )


def _stored_supplied(
    snapshot: dict[str, Any],
) -> tuple[FinalisedFigures | None, Decimal | None, SectionError | None]:
    """Read finalised figures and the Programming Total Score from a snapshot."""
    figs: FinalisedFigures | None = None
    score: Decimal | None = None
    error: SectionError | None = None
    raw = snapshot.get(SNAPSHOT_FINALISED_KEY)
    if isinstance(raw, dict) and raw:
        parsed, errors = validate_finalised_figures(raw)
        if errors:
            error = SectionError(
                "FINALISED_FIGURES_INVALID",
                "Stored finalised figures are invalid.",
                {"fields": [e.field for e in errors]},
            )
        elif not parsed.is_empty():
            figs = parsed
    raw_score = snapshot.get(SNAPSHOT_SCORE_KEY)
    if raw_score is not None:
        parsed_score, errors = validate_finalised_figures({SNAPSHOT_SCORE_KEY: raw_score})
        if errors:
            error = error or SectionError(
                "PROGRAMMING_SCORE_INVALID", "Stored Programming Total Score is invalid."
            )
        else:
            score = parsed_score.programming_total_score
    return figs, score, error


# --------------------------------------------------------------------------- #
# Public API
# --------------------------------------------------------------------------- #


async def build_bundle(
    session: Any,
    title_id: uuid.UUID,
    *,
    title_version_id: uuid.UUID | None = None,
    finalised: FinalisedFigures | None = None,
    programming_score: Decimal | None = None,
    model_version_id: uuid.UUID | None = None,
    collaborators: CompanionCollaborators | None = None,
    today: date | None = None,
) -> CompanionBundle:
    """Assemble the read-only :class:`CompanionBundle` for a title.

    Args:
        session: Database session (read-only use). Ignored when ``collaborators``
            is supplied.
        title_id: The title.
        title_version_id: Recompute from this stored version's snapshot (R18.6);
            default is the active version.
        finalised: Explicit validated finalised figures; override anything stored
            in the version snapshot (``finalised_figures`` key).
        programming_score: Explicit Programming Total Score (0..100); overrides a
            stored one (``programming_total_score`` key).
        model_version_id: Resolve the configuration and stamp from this model
            version (retrieval by version); default is the active model version.
        collaborators: Injectable read collaborators (tests).
        today: Rate-date fallback when the inputs carry none (tests).

    Raises:
        TitleNotFoundError: Unknown title, or the version belongs to another title.
        ExchangeRateUnavailableError: The title's own cost cannot be normalized
            (the benchmark cannot be computed at all).
        CompanionConfigError: The model version's companion block is invalid.
    """
    collab = collaborators or default_collaborators(
        session, title_id=title_id, title_version_id=title_version_id
    )

    # -- title version + snapshot ----------------------------------------- #
    if title_version_id is not None:
        tv = await collab.title_versions.get(title_version_id)
        if tv is None or tv.title_id != title_id:
            raise TitleNotFoundError(
                f"No title version {title_version_id!r} exists for title {title_id!r}.",
                details={"title_id": str(title_id), "title_version_id": str(title_version_id)},
            )
    else:
        tv = await collab.title_versions.get_active(title_id)
    snapshot: dict[str, Any] = (
        dict(tv.source_snapshot) if tv is not None and tv.source_snapshot else {}
    )
    title_version_info = {
        "title_version_id": getattr(tv, "title_version_id", None),
        "version_number": getattr(tv, "version_number", None),
        "is_active": getattr(tv, "is_active", None),
    }

    # -- configuration + model stamp -------------------------------------- #
    if model_version_id is not None:
        mv = await collab.model_versions.get(model_version_id)
    else:
        mv = await collab.model_versions.get_active()
    resolved: ResolvedCompanionConfig = resolve_companion_config(
        getattr(mv, "guardrail_params", None)
    )
    config = resolved.config
    config_applied = {
        "source": resolved.source,
        "label": resolved.label,
        "values": config_to_dict(config),
    }

    # -- benchmark (no overrides; identical math to evaluate) -------------- #
    inputs = await collab.input_provider.get_inputs(title_id)
    one = Decimal(1)
    bench = await collab.guardrails.evaluate_scenario(
        title_id,
        cost_multiplier=one,
        viewership_multiplier=one,
        churn_multiplier=one,
    )
    stamp = model_version_id or getattr(mv, "model_version_id", None) or bench["model_version_id"]
    benchmark = BenchmarkSection(
        verdict=bench["recommendation_status"],
        checks=[dict(c) for c in bench["explanation"]["checks"]],
        figures=_figures(bench, inputs),
    )
    bench_view = _checks_view(bench)

    # -- supplied inputs (explicit > stored) ------------------------------- #
    section_errors: dict[str, SectionError] = {}
    stored_figs, stored_score, stored_error = _stored_supplied(snapshot)
    if stored_error is not None:
        section_errors["verdict_comparison"] = stored_error
    figs = finalised if finalised is not None else stored_figs
    if figs is not None and figs.is_empty():
        figs = None
    score_supplied = (
        programming_score
        if programming_score is not None
        else (figs.programming_total_score if figs is not None else None)
    )
    if score_supplied is None:
        score_supplied = stored_score

    # -- rate date, milestones, rate table --------------------------------- #
    rate_date = inputs.rate_date or today or date.today()
    milestones = inputs.milestone_schedule
    if milestones is None:
        milestones = []
        for term in await collab.license_terms.list_for_title(title_id):
            schedule = getattr(term, "milestone_schedule", None)
            if schedule:
                milestones = list(schedule)
                break
    milestones = list(milestones)
    rate_table: dict[str, DomainExchangeRate] = {}
    for currency in {str(m.get("currency") or "USD") for m in milestones} - {BASE_CURRENCY}:
        row = await _lookup_rate(collab.exchange_rates, currency, rate_date)
        if row is not None:
            rate_table[currency] = DomainExchangeRate(
                rate=Decimal(row.rate),
                rate_date=row.rate_date,
                from_currency=currency,
                to_currency=BASE_CURRENCY,
                exchange_rate_id=str(getattr(row, "exchange_rate_id", "")) or None,
            )

    bench_cost = bench["normalized_cost_usd"]
    bench_side = _finance_side(
        source="BENCHMARK",
        cost_usd=bench_cost,
        revenue=_revenue_basis(config, bench),
        milestones=milestones,
        monthly_margin=Decimal(inputs.monthly_margin),
        config=config,
        rate_date=rate_date,
        rate_table=rate_table,
    )

    # -- finalised verdict (comparison only) ------------------------------- #
    verdict_comparison: dict[str, Any] | None = None
    fin_side: FinanceSide | None = None
    guardrail_figs = (figs.supplied_fields() - {"programming_total_score"}) if figs else set()
    if figs is not None and guardrail_figs:
        cost_usd: Decimal | None = None
        if figs.cost is not None and figs.currency not in (None, BASE_CURRENCY):
            row = await _lookup_rate(collab.exchange_rates, figs.currency, rate_date)
            if row is not None:
                cost_usd = normalize_to_usd(
                    figs.cost,
                    DomainExchangeRate(
                        rate=Decimal(row.rate),
                        rate_date=row.rate_date,
                        from_currency=figs.currency,
                    ),
                ).amount_usd
        overrides, unapplied = map_finalised_figures(
            figs, inputs, bench["ltv_total_modeled_value"], cost_usd=cost_usd
        )
        fin = await collab.guardrails.evaluate_scenario(
            title_id,
            cost_multiplier=one,
            viewership_multiplier=one,
            churn_multiplier=one,
            input_overrides=overrides,
        )
        verdict_comparison = build_comparison(bench_view, _checks_view(fin), unapplied)
        fin_cost = fin["normalized_cost_usd"]
        ratio = fin_cost / bench_cost if bench_cost else _ONE
        fin_margin = (
            overrides.monthly_margin
            if overrides.monthly_margin is not None
            else Decimal(inputs.monthly_margin) * ratio
        )
        fin_revenue = figs.revenue if figs.revenue is not None else _revenue_basis(config, fin)
        fin_side = _finance_side(
            source="FINALISED",
            cost_usd=fin_cost,
            revenue=fin_revenue,
            milestones=scale_milestones(milestones, ratio) or [],
            monthly_margin=fin_margin,
            config=config,
            rate_date=rate_date,
            rate_table=rate_table,
            gm_supplied=figs.revenue is not None or figs.cost is not None,
            irr_supplied=figs.monthly_margin is not None or figs.cost is not None,
        )

    finance = FinanceSection(
        revenue_basis=config.revenue_basis,
        benchmark=bench_side,
        finalised=fin_side,
        variance={
            "cost": variance(fin_side.cost_usd if fin_side else None, bench_side.cost_usd),
            "revenue_basis": variance(
                fin_side.revenue_basis_usd if fin_side else None, bench_side.revenue_basis_usd
            ),
            "gross_margin": variance(
                fin_side.gross_margin.value if fin_side else None, bench_side.gross_margin.value
            ),
            "irr": variance(_annual(fin_side), _annual(bench_side)),
        },
    )

    # -- category (always a suggestion) ------------------------------------ #
    category: CategorySection | None = None
    try:
        if score_supplied is not None:
            score, score_source = score_supplied, "SUPPLIED"
        else:
            score = fallback_score(bench["explanation"]["checks"], config.fallback_weights)
            score_source = "FALLBACK"
        raw_category = categorise(score, config.category_thresholds)
        capped = apply_verdict_cap(
            raw_category,
            benchmark.verdict,
            config.verdict_category_caps,
            score_source,  # type: ignore[arg-type]
            score,
        )
        category = CategorySection(
            value=capped.final_category,
            raw_category=capped.raw_category,
            applied_cap=capped.applied_cap,
            cap_label=ILLUSTRATIVE_LABEL if resolved.source == "DEFAULTS" else None,
            score=score,
            score_source=score_source,  # type: ignore[arg-type]
            thresholds=config.category_thresholds,
        )
    except ScoreOutOfRange as exc:
        section_errors["category"] = SectionError("SCORE_OUT_OF_RANGE", str(exc))
    except ConfigError as exc:
        section_errors["category"] = SectionError("CATEGORY_CONFIG_INVALID", str(exc))

    # -- routing preview (advisory) ----------------------------------------- #
    routing: RoutingPreview | None = None
    try:
        routing = await _routing_preview(collab, config, bench_cost, rate_date)
    except ExchangeRateUnavailableError as exc:
        section_errors["routing_preview"] = SectionError(
            EXCHANGE_RATE_UNAVAILABLE, str(exc), getattr(exc, "details", None)
        )
    except RoutingConfigError as exc:
        section_errors["routing_preview"] = SectionError("ROUTING_CONFIG_INVALID", str(exc))

    # -- figure sources ------------------------------------------------------ #
    supplied_fields = set(figs.supplied_fields()) if figs is not None else set()
    if score_supplied is not None:
        supplied_fields.add("programming_total_score")
    fitted_fields = {
        k for k in (getattr(inputs, "driver_explanations", None) or {}) if k in FIGURE_FIELDS
    }
    churn_detail = bench.get("churn_detail")
    method = getattr(churn_detail, "method", None)
    if str(getattr(method, "value", method)).upper() == "CALCULATED":
        fitted_fields.add("churn_reduction_pct")

    return CompanionBundle(
        title_id=title_id,
        title_version=title_version_info,
        model_version_stamp=stamp,
        config_applied=config_applied,
        config_source=resolved.source,
        benchmark=benchmark,
        finance=finance,
        category=category,
        routing_preview=routing,
        figure_sources=label_sources(supplied_fields, fitted_fields),
        verdict_comparison=verdict_comparison,
        section_errors=section_errors,
    )

#: Guardrail-affecting figure names stored under ``finalised_figures``.
GUARDRAIL_FIGURE_FIELDS = (
    "cost",
    "revenue",
    "projected_viewing_hours",
    "churn_reduction_pct",
    "monthly_margin",
)


def merge_companion_inputs(
    prior_snapshot: dict[str, Any],
    figures: FinalisedFigures,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Return a new snapshot: ``prior_snapshot`` copied forward plus the figures.

    Shared by the human ``POST /titles/{id}/companion/inputs`` route and the
    Integration_API so both store ``finalised_figures`` and
    ``programming_total_score`` identically. The prior snapshot is not mutated.
    """
    snapshot = dict(prior_snapshot)
    guardrail_values = {
        name: str(getattr(figures, name))
        for name in GUARDRAIL_FIGURE_FIELDS
        if getattr(figures, name) is not None
    }
    if guardrail_values:
        stored: dict[str, Any] = dict(guardrail_values)
        if figures.currency is not None:
            stored["currency"] = figures.currency
        stored["received_at"] = (now or datetime.now(UTC)).isoformat()
        snapshot[SNAPSHOT_FINALISED_KEY] = stored
    if figures.programming_total_score is not None:
        snapshot[SNAPSHOT_SCORE_KEY] = str(figures.programming_total_score)
    return snapshot