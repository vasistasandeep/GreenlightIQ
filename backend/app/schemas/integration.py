"""Integration_API (v1) request and response schemas.

Pure module: pydantic models and domain helpers only; no database, no FastAPI.
The router and engine (tasks 5.6, 5.7) wire these to persistence.

Request
-------
:class:`IntegrationEvaluationRequest` carries the External_ID, the Asset Studio
fields (same names and validation as ``QuickEvaluateRequest``), a ``cost`` with
a ``currency`` or INR ``Cr`` / ``Lakh`` shorthand (R15.3), and optional
``finalised_figures`` / ``programming_total_score``. Finalised figures are
validated by the same domain function the human inputs route uses
(``validate_finalised_figures``), so both accept the same figures with the same
field-level errors. Use :func:`field_errors` / :func:`validation_envelope` to
render a ``ValidationError`` as the standard ``{error_code, message, details}``
envelope with field-level details (R15.6).

Response
--------
:class:`IntegrationResponse` is the v1 contract (design: Integration_Response
(v1)). Every monetary and percentage value is a JSON string (R15.7), the
``api_version`` is on every response (R15.5), and a JSON round trip
(``model_dump_json`` then ``model_validate_json``) yields an equal object
(R15.8). Within a major version only optional fields are added (R15.9); each is
marked "Optional addition" in its description. :func:`build_integration_response`
maps a read-only ``CompanionBundle`` onto it.

Requirements: 15.1, 15.2, 15.3, 15.5, 15.6, 15.7, 15.9.
"""

from __future__ import annotations

import dataclasses
import uuid
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PlainSerializer,
    PrivateAttr,
    ValidationError,
    field_validator,
    model_serializer,
    model_validator,
)
from pydantic_core import PydanticCustomError

from app.core.errors import ErrorEnvelope
from app.domain import drivers
from app.domain.amount_shorthand import AmountShorthandError, parse_shorthand_amount
from app.domain.currency import (
    BASE_CURRENCY,
    ExchangeRate,
    NormalizedCost,
    normalize_to_usd,
)
from app.domain.momentum import Production_Stage
from app.domain.verdict_comparison import FinalisedFigures, validate_finalised_figures
from app.models.title import ASSET_TYPES

__all__ = [
    "API_VERSION",
    "SUPPORTED_CURRENCIES",
    "MAX_NATIVE_COST",
    "MIN_NATIVE_COST",
    "DecimalStr",
    "FieldErrorOut",
    "FinalisedFiguresIn",
    "IntegrationEvaluationRequest",
    "GuardrailCheckOut",
    "FigureOut",
    "GrossMarginOut",
    "IrrOut",
    "VarianceOut",
    "FinanceSideOut",
    "FinanceOut",
    "BenchmarkVerdictOut",
    "CategoryOut",
    "RoutingStepOut",
    "RoutingPreviewOut",
    "LinksOut",
    "GateOut",
    "SectionErrorOut",
    "IntegrationResponse",
    "build_integration_response",
    "field_errors",
    "validation_envelope",
    "to_wire",
]

API_VERSION = "1"

#: Same set as the Asset Studio request (``QuickEvaluateRequest``).
SUPPORTED_CURRENCIES: tuple[str, ...] = ("USD", "INR", "EUR", "GBP")
#: Native cost range; matches ``ck_titles_acquisition_cost_range``.
MIN_NATIVE_COST = Decimal("0.01")
MAX_NATIVE_COST = Decimal("999999999999.99")

_INR = "INR"
_FINALISED_FIELDS_ERROR = "finalised_figures_invalid"
_FIELD_ERROR = "field_invalid"


def _decimal_str(value: Decimal) -> str:
    """Exact, exponent-free text for a Decimal (lossless round trip)."""
    return format(value, "f")


#: A Decimal that always serializes as a JSON string (R15.7).
DecimalStr = Annotated[
    Decimal, PlainSerializer(_decimal_str, return_type=str, when_used="always")
]


# --------------------------------------------------------------------------- #
# Field-level error rendering (R15.6)
# --------------------------------------------------------------------------- #


class FieldErrorOut(BaseModel):
    """One field-level validation error."""

    field: str = Field(description="Dotted path of the offending request field.")
    code: str = Field(description="Stable machine-readable error code.")
    message: str = Field(description="Human-readable explanation.")


def _field_error(field: str, code: str, message: str) -> PydanticCustomError:
    return PydanticCustomError(_FIELD_ERROR, message, {"field": field, "code": code})


def field_errors(exc: ValidationError) -> list[FieldErrorOut]:
    """Flatten a pydantic ``ValidationError`` into field-level errors.

    Errors raised by this module carry an explicit field (and code) in their
    context; finalised-figure failures are expanded to one entry per figure,
    named ``finalised_figures.<name>``.
    """
    out: list[FieldErrorOut] = []
    for err in exc.errors(include_url=False):
        ctx = err.get("ctx") or {}
        loc = ".".join(str(p) for p in err["loc"])
        if err["type"] == _FINALISED_FIELDS_ERROR:
            for item in ctx.get("errors", []):
                out.append(
                    FieldErrorOut(
                        field=f"finalised_figures.{item['field']}",
                        code=item["code"],
                        message=item["message"],
                    )
                )
        elif err["type"] == _FIELD_ERROR:
            out.append(
                FieldErrorOut(
                    field=str(ctx.get("field") or loc),
                    code=str(ctx.get("code") or "INVALID"),
                    message=err["msg"],
                )
            )
        else:
            out.append(
                FieldErrorOut(
                    field=loc or "body",
                    code=str(err["type"]).upper(),
                    message=err["msg"],
                )
            )
    return out


def validation_envelope(exc: ValidationError) -> ErrorEnvelope:
    """Render ``exc`` as the standard 422 error envelope (R15.6)."""
    return ErrorEnvelope(
        error_code="VALIDATION_FAILED",
        message="The request failed validation.",
        details={"fields": [e.model_dump() for e in field_errors(exc)]},
    )


# --------------------------------------------------------------------------- #
# Request
# --------------------------------------------------------------------------- #


class FinalisedFiguresIn(BaseModel):
    """Finalised figures supplied by the caller (all optional).

    Validated with the same domain function as the human companion inputs route,
    so the same figure yields the same field-level error. Numbers may be sent as
    JSON strings or numbers. ``revenue`` is the Revenue_Basis in USD; ``cost`` is
    in ``currency``.
    """

    cost: Decimal | None = Field(default=None, description="Finalised cost in `currency`.")
    currency: str | None = Field(
        default=None, description="3-letter currency code of `cost`."
    )
    revenue: Decimal | None = Field(
        default=None, description="Finalised Revenue_Basis in USD."
    )
    projected_viewing_hours: Decimal | None = None
    churn_reduction_pct: Decimal | None = None
    monthly_margin: Decimal | None = Field(
        default=None, description="Monthly contribution margin; may be negative."
    )

    @model_validator(mode="before")
    @classmethod
    def _validate_with_domain(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            raise _field_error("finalised_figures", "NON_OBJECT", "must be an object")
        # ``programming_total_score`` is a separate top-level request field.
        raw = {k: v for k, v in data.items() if k != "programming_total_score"}
        figs, errors = validate_finalised_figures(raw)
        if errors:
            raise PydanticCustomError(
                _FINALISED_FIELDS_ERROR,
                "Finalised figures failed validation.",
                {
                    "errors": [
                        {"field": e.field, "code": e.code, "message": e.message}
                        for e in errors
                    ]
                },
            )
        return {
            k: getattr(figs, k)
            for k in (
                "cost",
                "currency",
                "revenue",
                "projected_viewing_hours",
                "churn_reduction_pct",
                "monthly_margin",
            )
        }

    def to_domain(self) -> FinalisedFigures:
        return FinalisedFigures(**self.model_dump())


class IntegrationEvaluationRequest(BaseModel):
    """Submit a title for evaluation (``POST .../titles/{external_id}/evaluations``).

    ``cost`` is a number, a numeric string, or shorthand text (``"12 Cr"``,
    ``"3 Lakh"``, ``"1.5M"``, ``"500k"``). Cr / Lakh shorthand means INR: with
    no ``currency`` it defaults to INR, and any other ``currency`` is rejected.
    Without shorthand units ``currency`` defaults to USD. The modeled fields reuse
    the Asset Studio field names and validation.
    """

    model_config = ConfigDict(extra="forbid")

    external_id: str = Field(
        ..., min_length=1, max_length=200, description="Caller's identifier for the title."
    )
    title_name: str = Field(..., min_length=1, max_length=500)
    asset_type: str = Field(...)
    cost: str | int | float | Decimal = Field(
        ...,
        description=(
            "Acquisition cost or budget. Number, numeric string, or shorthand "
            "(Cr, Lakh, k, M, B)."
        ),
    )
    currency: str | None = Field(
        default=None,
        description="USD, INR, EUR or GBP. Optional addition: defaults to INR for "
        "Cr/Lakh shorthand, else USD.",
    )
    finalised_figures: FinalisedFiguresIn | None = Field(
        default=None,
        description="Optional addition: finalised figures; enables verdict_comparison.",
    )
    programming_total_score: Decimal | None = Field(
        default=None,
        description="Optional addition: Programming Total Score, 0..100.",
    )

    # Optional modeled fields: same names as QuickEvaluateRequest.
    target_territories: list[str] = Field(default_factory=list)
    synopsis: str | None = Field(
        default=None,
        min_length=1,
        description="Optional; the title name is used when omitted.",
    )
    genre_tag: str | None = None
    projected_viewing_hours: Decimal | None = Field(default=None, ge=Decimal("0"))
    viewing_hours_unit: Literal["hours", "minutes", "seconds"] = "hours"
    talent_pedigree_score: Decimal | None = Field(
        default=None, ge=Decimal("0"), le=Decimal("10")
    )
    license_duration_months: int | None = Field(default=None, ge=1)
    is_exclusive: bool = False
    churn_reduction_pct: Decimal | None = Field(
        default=None, ge=Decimal("0"), le=Decimal("100")
    )
    content_format: str | None = Field(default=None, max_length=64)
    is_franchise: bool | None = None
    franchise_order: int | None = Field(default=None, ge=1)
    parent_title_viewing_hours: Decimal | None = Field(default=None, ge=Decimal("0"))
    parent_completion_rate: Decimal | None = Field(
        default=None, ge=Decimal("0"), le=Decimal("1")
    )
    production_stage: str | None = None
    buzz_level: Literal["LOW", "MEDIUM", "HIGH"] | None = None
    source_ip_provenance: str | None = None
    release_window: str | None = None
    release_month: int | None = Field(default=None, ge=1, le=12)
    vernacular_track_count: int | None = Field(default=None, ge=1)

    _cost_amount: Decimal = PrivateAttr(default=Decimal(0))
    _cost_currency: str = PrivateAttr(default=BASE_CURRENCY)

    # -- field validators (mirrors QuickEvaluateRequest) -------------------- #

    @field_validator("asset_type")
    @classmethod
    def _valid_asset_type(cls, v: str) -> str:
        if v not in ASSET_TYPES:
            raise ValueError(f"asset_type must be one of {ASSET_TYPES}")
        return v

    @field_validator("currency")
    @classmethod
    def _valid_currency(cls, v: str | None) -> str | None:
        if v is None:
            return v
        up = v.strip().upper()
        if up not in SUPPORTED_CURRENCIES:
            raise ValueError(f"currency must be one of {SUPPORTED_CURRENCIES}")
        return up

    @field_validator("cost", mode="before")
    @classmethod
    def _cost_not_bool(cls, v: Any) -> Any:
        if isinstance(v, bool):
            raise ValueError("cost must be a number or shorthand text")
        return v

    @field_validator("programming_total_score", mode="before")
    @classmethod
    def _valid_score(cls, v: Any) -> Any:
        if v is None:
            return v
        figs, errors = validate_finalised_figures({"programming_total_score": v})
        if errors:
            raise ValueError(errors[0].message)
        return figs.programming_total_score

    @field_validator("production_stage")
    @classmethod
    def _valid_production_stage(cls, v: str | None) -> str | None:
        if v is None:
            return v
        up = v.strip().upper()
        if up not in Production_Stage.__members__:
            raise ValueError(
                f"production_stage must be one of {sorted(Production_Stage.__members__)}"
            )
        return up

    @field_validator("source_ip_provenance")
    @classmethod
    def _valid_source_ip_provenance(cls, v: str | None) -> str | None:
        if v is None:
            return v
        up = v.strip().upper()
        if up not in drivers.SOURCE_IP_PROVENANCE_SET:
            raise ValueError(
                f"source_ip_provenance must be one of {sorted(drivers.SOURCE_IP_PROVENANCE_SET)}"
            )
        return up

    @field_validator("release_window")
    @classmethod
    def _valid_release_window(cls, v: str | None) -> str | None:
        if v is None:
            return v
        up = v.strip().upper()
        if up not in drivers.RELEASE_WINDOW_SET:
            raise ValueError(
                f"release_window must be one of {sorted(drivers.RELEASE_WINDOW_SET)}"
            )
        return up

    @model_validator(mode="after")
    def _resolve_cost(self) -> IntegrationEvaluationRequest:
        raw = self.cost
        indian = False
        if isinstance(raw, str):
            try:
                parsed = parse_shorthand_amount(raw)
            except AmountShorthandError as exc:
                raise _field_error("cost", "INVALID_AMOUNT", str(exc)) from exc
            amount, indian = parsed.amount, parsed.is_indian_unit
        elif isinstance(raw, Decimal):
            amount = raw
        else:
            amount = Decimal(str(raw))
        if not amount.is_finite():
            raise _field_error("cost", "INVALID_AMOUNT", "cost must be a finite number")

        if indian and self.currency not in (None, _INR):
            raise _field_error(
                "currency",
                "CURRENCY_MISMATCH",
                "Cr and Lakh shorthand denote INR; currency must be INR or omitted.",
            )
        currency = self.currency or (_INR if indian else BASE_CURRENCY)
        if not (MIN_NATIVE_COST <= amount <= MAX_NATIVE_COST):
            raise _field_error(
                "cost",
                "OUT_OF_RANGE",
                f"cost must be {MIN_NATIVE_COST}..{MAX_NATIVE_COST} in {currency}",
            )
        self._cost_amount = amount
        self._cost_currency = currency
        return self

    # -- derived views ------------------------------------------------------ #

    @property
    def cost_amount(self) -> Decimal:
        """Native cost as an exact Decimal (shorthand expanded)."""
        return self._cost_amount

    @property
    def cost_currency(self) -> str:
        """Resolved native currency (USD / INR / EUR / GBP)."""
        return self._cost_currency

    def normalize_cost(self, rate: ExchangeRate | None, *, on: date) -> NormalizedCost:
        """Normalize the native cost to USD with the existing currency layer.

        ``rate`` is the dated native-to-USD ``ExchangeRate`` the caller looked up
        (ignored for USD). A missing rate raises ``MissingExchangeRateError``.
        """
        if self._cost_currency == BASE_CURRENCY:
            rate = ExchangeRate(Decimal(1), on, BASE_CURRENCY)
        return normalize_to_usd(
            self._cost_amount, rate, rate_date=on, from_currency=self._cost_currency
        )

    def validated_finalised(self) -> FinalisedFigures | None:
        """Domain finalised figures, or ``None`` when none were supplied."""
        figs = self.finalised_figures.to_domain() if self.finalised_figures else None
        if figs is None or figs.is_empty():
            return None
        return figs

    def quick_evaluate_payload(self) -> dict[str, Any]:
        """Field values for ``QuickEvaluateRequest`` (the Asset Studio model).

        Returns only the fields that request model defines, with the native cost
        expanded and the synopsis defaulted to the title name.
        """
        payload = self.model_dump(
            exclude={
                "external_id",
                "cost",
                "currency",
                "finalised_figures",
                "programming_total_score",
            },
            exclude_none=True,
        )
        payload["acquisition_cost_or_budget"] = self._cost_amount
        payload["native_currency"] = self._cost_currency
        payload.setdefault("synopsis", self.title_name)
        return payload


# --------------------------------------------------------------------------- #
# Response (v1)
# --------------------------------------------------------------------------- #


class GuardrailCheckOut(BaseModel):
    name: str
    computed_value: DecimalStr | None = None
    threshold: DecimalStr | None = None
    passed: bool
    breached: bool
    shortfall_magnitude: DecimalStr | None = None
    correctable: bool | None = None


class FigureOut(BaseModel):
    """A money figure with its provenance."""

    value: DecimalStr | None = None
    source: Literal["BENCHMARK", "FINALISED"]


class GrossMarginOut(BaseModel):
    """Gross_Margin percentage, or null with the reason it is not computable."""

    value: DecimalStr | None = None
    reason_code: str | None = None
    source: Literal["BENCHMARK", "FINALISED"]
    label: str | None = Field(
        default=None,
        description=(
            "Optional addition: Illustrative_IRR_Label while figure_source is "
            "BENCHMARK; null when SUPPLIED."
        ),
    )
    figure_source: Literal["BENCHMARK", "SUPPLIED"] | None = Field(
        default=None,
        description="Optional addition: BENCHMARK (modeled) or SUPPLIED (finalised figures).",
    )


class IrrOut(BaseModel):
    """IRR (monthly and annual rates as strings), or null with a reason code."""

    monthly: DecimalStr | None = None
    annual: DecimalStr | None = None
    reason_code: str | None = None
    detail: str | None = None
    candidate_rates: list[DecimalStr] = Field(default_factory=list)
    source: Literal["BENCHMARK", "FINALISED"]
    label: str | None = Field(
        default=None,
        description=(
            "Optional addition: Illustrative_IRR_Label while figure_source is "
            "BENCHMARK (also beside a null IRR's reason code); null when SUPPLIED."
        ),
    )
    figure_source: Literal["BENCHMARK", "SUPPLIED"] | None = Field(
        default=None,
        description="Optional addition: BENCHMARK (modeled) or SUPPLIED (finalised figures).",
    )


class VarianceOut(BaseModel):
    """Variance of the Finalised figure against the Benchmark figure."""

    absolute: DecimalStr | None = None
    percent: DecimalStr | None = None
    reason_code: str | None = None


class FinanceSideOut(BaseModel):
    cost_usd: FigureOut
    revenue_basis_usd: FigureOut
    gross_margin_pct: GrossMarginOut
    irr: IrrOut


class FinanceOut(FinanceSideOut):
    """Benchmark figures at the top level, each tagged ``source: BENCHMARK``."""

    revenue_basis: str | None = Field(
        default=None, description="Optional addition: configured Revenue_Basis name."
    )
    variance: dict[str, VarianceOut] = Field(
        default_factory=dict,
        description="Keys: cost, revenue_basis, gross_margin, irr.",
    )
    finalised: FinanceSideOut | None = Field(
        default=None,
        description=(
            "Optional addition: the same figures on the Finalised_Figures side, "
            "each tagged `source: FINALISED`. Absent without finalised figures."
        ),
    )

    @model_serializer(mode="wrap")
    def _omit_absent(self, handler: Any):  # type: ignore[no-untyped-def]
        data = handler(self)
        if data.get("finalised") is None:
            data.pop("finalised", None)
        return data


class BenchmarkVerdictOut(BaseModel):
    verdict: str
    source: Literal["BENCHMARK"] = "BENCHMARK"
    checks: list[GuardrailCheckOut] = Field(default_factory=list)
    target_purchase_ceiling_usd: DecimalStr | None = Field(
        default=None,
        description="Derived renegotiation ceiling; null when not computable.",
    )


class CategoryOut(BaseModel):
    value: str
    suggestion: bool = True
    score: DecimalStr
    score_source: Literal["SUPPLIED", "FALLBACK"]
    thresholds: dict[str, DecimalStr] = Field(default_factory=dict)
    label: str | None = Field(
        default=None, description="Optional addition: 'suggestion only' label."
    )
    raw_category: str | None = Field(
        default=None,
        description="Optional addition: category before the Verdict_Cap (R23.5).",
    )
    applied_cap: str | None = Field(
        default=None,
        description="Optional addition: Verdict_Cap consulted for the verdict, or null.",
    )
    cap_label: str | None = Field(
        default=None,
        description="Optional addition: illustrative label while default caps are in force.",
    )


class RoutingStepOut(BaseModel):
    role_label: str
    kind: str


class RoutingPreviewOut(BaseModel):
    tier: str
    steps: list[RoutingStepOut] = Field(default_factory=list)
    inr_amount: DecimalStr
    rate: DecimalStr = Field(description="USD per 1 INR.")
    rate_date: date
    rate_source: str
    label: str
    lower_inr: DecimalStr | None = Field(
        default=None, description="Optional addition: tier lower bound (inclusive)."
    )
    upper_inr: DecimalStr | None = Field(
        default=None, description="Optional addition: tier upper bound (exclusive)."
    )


class LinksOut(BaseModel):
    """Absolute URLs to human routes (SSO session required); built from
    ``public_base_url`` by the router. Null when not available."""

    meeting_pack: str | None = None
    greenlight_memo: str | None = None


class GateOut(BaseModel):
    mode: str = "BUILT_IN"


class SectionErrorOut(BaseModel):
    code: str
    message: str
    details: dict[str, Any] | None = None


class IntegrationResponse(BaseModel):
    """Integration_Response, API version 1.

    Money and percentage values are JSON strings. Fields marked "Optional
    addition" may be absent or null and are never required of a caller; a
    breaking change requires a new major version path.
    """

    api_version: Literal["1"] = Field(default=API_VERSION, description="Major API version.")
    external_id: str
    title_id: uuid.UUID
    title_version: int | None = Field(default=None, description="Title version number.")
    title_version_id: uuid.UUID | None = Field(
        default=None, description="Optional addition: title version id."
    )
    model_version_stamp: uuid.UUID
    config_applied: dict[str, Any] = Field(default_factory=dict)
    benchmark_verdict: BenchmarkVerdictOut
    verdict_comparison: dict[str, Any] | None = Field(
        default=None,
        description=(
            "Present only when finalised figures were supplied; otherwise the key is absent."
        ),
    )
    finance: FinanceOut | None = None
    category: CategoryOut | None = None
    routing_preview: RoutingPreviewOut | None = None
    figure_sources: dict[str, str] = Field(
        default_factory=dict,
        description="Optional addition: SUPPLIED | FITTED | FALLBACK per modeled input.",
    )
    section_errors: dict[str, SectionErrorOut] = Field(
        default_factory=dict,
        description="Optional addition: per-section failures; other sections are still returned.",
    )
    links: LinksOut = Field(default_factory=LinksOut)
    gate: GateOut = Field(default_factory=GateOut)

    @model_serializer(mode="wrap")
    def _omit_absent(self, handler: Any):  # type: ignore[no-untyped-def]
        data = handler(self)
        if data.get("verdict_comparison") is None:
            data.pop("verdict_comparison", None)
        return data


# --------------------------------------------------------------------------- #
# Bundle -> response
# --------------------------------------------------------------------------- #


def to_wire(value: Any) -> Any:
    """Recursively render ``value`` as JSON-safe data; Decimals become strings."""
    if isinstance(value, Decimal):
        return _decimal_str(value)
    if isinstance(value, bool) or value is None or isinstance(value, (str, int)):
        return value
    if isinstance(value, float):
        return str(value)
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Enum):
        return to_wire(value.value)
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {f.name: to_wire(getattr(value, f.name)) for f in dataclasses.fields(value)}
    if isinstance(value, dict):
        return {str(k): to_wire(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [to_wire(v) for v in value]
    return str(value)


def _enum_str(value: Any) -> str | None:
    return None if value is None else str(getattr(value, "value", value))


def _side(side: Any, source: Literal["BENCHMARK", "FINALISED"]) -> FinanceSideOut:
    irr = side.irr
    irr_reason = irr.reason_code if irr is not None else None
    irr_detail = irr.detail if irr is not None else None
    if irr is None and side.irr_error is not None:
        irr_reason = side.irr_error.code
    return FinanceSideOut(
        cost_usd=FigureOut(value=side.cost_usd, source=source),
        revenue_basis_usd=FigureOut(value=side.revenue_basis_usd, source=source),
        gross_margin_pct=GrossMarginOut(
            value=side.gross_margin.value,
            reason_code=side.gross_margin.reason_code,
            source=source,
            label=getattr(side, "gross_margin_label", None),
            figure_source=getattr(side, "gross_margin_figure_source", None),
        ),
        irr=IrrOut(
            monthly=irr.monthly_rate if irr is not None else None,
            annual=irr.annual_rate if irr is not None else None,
            reason_code=irr_reason,
            detail=irr_detail,
            candidate_rates=list(irr.candidate_rates) if irr is not None else [],
            source=source,
            label=getattr(side, "irr_label", None),
            figure_source=getattr(side, "irr_figure_source", None),
        ),
    )


def _finance(bundle: Any) -> FinanceOut | None:
    fin = bundle.finance
    if fin is None:
        return None
    base = _side(fin.benchmark, "BENCHMARK")
    return FinanceOut(
        **base.model_dump(),
        revenue_basis=fin.revenue_basis,
        variance={
            name: VarianceOut(
                absolute=v.absolute, percent=v.percent, reason_code=v.reason_code
            )
            for name, v in fin.variance.items()
        },
        finalised=_side(fin.finalised, "FINALISED") if fin.finalised is not None else None,
    )


def build_integration_response(
    bundle: Any,
    *,
    external_id: str,
    target_purchase_ceiling_usd: Decimal | None = None,
    links: LinksOut | None = None,
    gate_mode: str = "BUILT_IN",
) -> IntegrationResponse:
    """Map a ``CompanionBundle`` onto :class:`IntegrationResponse` (pure).

    Embeds the same sections the human companion route returns. The
    ``verdict_comparison`` key is absent unless the bundle carries one.
    """
    category = None
    if bundle.category is not None:
        cat = bundle.category
        category = CategoryOut(
            value=str(getattr(cat.value, "value", cat.value)),
            suggestion=cat.suggestion,
            score=cat.score,
            score_source=cat.score_source,
            thresholds={
                f.name: getattr(cat.thresholds, f.name)
                for f in dataclasses.fields(cat.thresholds)
            },
            label=cat.label,
            raw_category=_enum_str(getattr(cat, "raw_category", None)),
            applied_cap=_enum_str(getattr(cat, "applied_cap", None)),
            cap_label=getattr(cat, "cap_label", None),
        )

    routing = None
    if bundle.routing_preview is not None:
        rp = bundle.routing_preview
        routing = RoutingPreviewOut(
            tier=rp.tier.name,
            steps=[RoutingStepOut(role_label=s.role_label, kind=s.kind) for s in rp.tier.steps],
            inr_amount=rp.inr_amount,
            rate=rp.rate,
            rate_date=rp.rate_date,
            rate_source=rp.rate_source,
            label=rp.label,
            lower_inr=rp.tier.lower_inr,
            upper_inr=rp.tier.upper_inr,
        )

    tv = bundle.title_version or {}
    return IntegrationResponse(
        external_id=external_id,
        title_id=bundle.title_id,
        title_version=tv.get("version_number"),
        title_version_id=tv.get("title_version_id"),
        model_version_stamp=bundle.model_version_stamp,
        config_applied=to_wire(bundle.config_applied),
        benchmark_verdict=BenchmarkVerdictOut(
            verdict=bundle.benchmark.verdict,
            checks=[GuardrailCheckOut(**c) for c in bundle.benchmark.checks],
            target_purchase_ceiling_usd=target_purchase_ceiling_usd,
        ),
        verdict_comparison=(
            to_wire(bundle.verdict_comparison) if bundle.verdict_comparison is not None else None
        ),
        finance=_finance(bundle),
        category=category,
        routing_preview=routing,
        figure_sources={k: str(v) for k, v in bundle.figure_sources.items()},
        section_errors={
            k: SectionErrorOut(code=e.code, message=e.message, details=to_wire(e.details))
            for k, e in bundle.section_errors.items()
        },
        links=links or LinksOut(),
        gate=GateOut(mode=gate_mode),
    )
