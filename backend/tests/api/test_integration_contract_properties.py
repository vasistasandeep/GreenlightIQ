"""Property tests for the Integration_API contract (schema / engine level).

Properties 27-29 of ``greenlighting-decision-companion``. The route layer
(task 5.7) does not exist yet, so Property 28 is exercised at the schema level:
an invalid payload raises ``ValidationError`` before anything could be written,
and ``field_errors`` names each offending field. "Persists nothing" follows
because validation is a pure function of the payload; the route-level count
assertions belong with task 5.7.
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from pydantic import ValidationError

from app.domain.currency import ExchangeRate
from app.domain.verdict_comparison import FinalisedFigures
from app.models.title import ASSET_TYPES
from app.schemas.integration import (
    MAX_NATIVE_COST,
    IntegrationEvaluationRequest,
    IntegrationResponse,
    build_integration_response,
    field_errors,
    validation_envelope,
)
from tests.engines.test_companion_engine import _bundle, _setup

ON = date(2026, 1, 1)
_SETTINGS = settings(max_examples=100, deadline=None)


def _no_float(text: str) -> Any:
    """Parse JSON, failing on any non-string number with a fractional part."""

    def _bad(tok: str) -> Any:
        raise AssertionError(f"float in wire JSON: {tok}")

    return json.loads(text, parse_float=_bad)


# --------------------------------------------------------------------------- #
# Property 27
# --------------------------------------------------------------------------- #

_money = st.decimals(
    min_value=Decimal("0.01"),
    max_value=MAX_NATIVE_COST,
    places=2,
    allow_nan=False,
    allow_infinity=False,
)


@st.composite
def _responses(draw: st.DrawFn) -> IntegrationResponse:
    inr_rate = draw(
        st.one_of(
            st.none(),
            st.decimals(
                min_value=Decimal("0.001"), max_value=Decimal("0.5"), places=6
            ),
        )
    )
    collab, tid, _, _ = _setup(inr_rate=inr_rate)
    finalised = None
    if draw(st.booleans()):
        finalised = FinalisedFigures(
            cost=draw(_money),
            currency="USD",
            revenue=draw(st.one_of(st.none(), _money)),
            monthly_margin=draw(
                st.one_of(
                    st.none(),
                    st.decimals(
                        min_value=Decimal("-1000000"),
                        max_value=Decimal("1000000"),
                        places=2,
                    ),
                )
            ),
        )
    bundle = _bundle(collab, tid, finalised=finalised)
    ceiling = draw(st.one_of(st.none(), _money))
    return build_integration_response(
        bundle,
        external_id=draw(st.text(min_size=1, max_size=40)),
        target_purchase_ceiling_usd=ceiling,
    )


# Feature: greenlighting-decision-companion, Property 27: Integration response
# serialization round-trips with string money
# **Validates: Requirements 15.7, 15.8**
@_SETTINGS
@given(resp=_responses())
def test_response_round_trips_with_string_money(resp: IntegrationResponse) -> None:
    text = resp.model_dump_json()
    wire = _no_float(text)  # no JSON number may carry a fractional value

    again = IntegrationResponse.model_validate_json(text)
    assert again == resp
    assert again.model_dump_json() == text

    def _strings(v: Any) -> None:
        if isinstance(v, dict):
            for item in v.values():
                _strings(item)
        elif isinstance(v, list):
            for item in v:
                _strings(item)
        else:
            assert not isinstance(v, float)

    _strings(wire)
    finance = wire["finance"]
    assert isinstance(finance["cost_usd"]["value"], str)
    assert isinstance(finance["revenue_basis_usd"]["value"], str)
    ceiling = wire["benchmark_verdict"]["target_purchase_ceiling_usd"]
    assert ceiling is None or isinstance(ceiling, str)
    for check in wire["benchmark_verdict"]["checks"]:
        for key in ("computed_value", "threshold", "shortfall_magnitude"):
            assert check[key] is None or isinstance(check[key], str)
    assert isinstance(wire["category"]["score"], str)
    if wire["routing_preview"] is not None:
        assert isinstance(wire["routing_preview"]["inr_amount"], str)
        assert isinstance(wire["routing_preview"]["rate"], str)
    assert ("verdict_comparison" in wire) == (resp.verdict_comparison is not None)


# --------------------------------------------------------------------------- #
# Property 28
# --------------------------------------------------------------------------- #


def _base() -> dict[str, Any]:
    return {
        "external_id": "EXT-1",
        "title_name": "Some Title",
        "asset_type": ASSET_TYPES[0],
        "cost": "5000000",
    }


def _drop(key: str):
    def apply(p: dict[str, Any]) -> None:
        p.pop(key, None)

    return apply


def _set(key: str, value: Any):
    def apply(p: dict[str, Any]) -> None:
        p[key] = value

    return apply


def _merge_fig(key: str, value: Any):
    def apply(p: dict[str, Any]) -> None:
        p.setdefault("finalised_figures", {})[key] = value

    return apply


# Field-stage failures: reported together with each other.
_FIELD_MUTATIONS: list[tuple[str, Any]] = [
    ("external_id", _drop("external_id")),
    ("external_id", _set("external_id", "")),
    ("title_name", _drop("title_name")),
    ("title_name", _set("title_name", "")),
    ("asset_type", _drop("asset_type")),
    ("asset_type", _set("asset_type", "NOT_A_TYPE")),
    ("cost", _drop("cost")),
    ("currency", _set("currency", "XYZ")),
    ("talent_pedigree_score", _set("talent_pedigree_score", 11)),
    ("churn_reduction_pct", _set("churn_reduction_pct", 101)),
    ("release_month", _set("release_month", 13)),
    ("production_stage", _set("production_stage", "NOPE")),
    ("bogus_field", _set("bogus_field", 1)),
    ("programming_total_score", _set("programming_total_score", 101)),
    ("finalised_figures.cost", _merge_fig("cost", "abc")),
    ("finalised_figures.revenue", _merge_fig("revenue", -1)),
]
_FIELD_BY_NAME = {}
for _name, _fn in _FIELD_MUTATIONS:
    _FIELD_BY_NAME.setdefault(_name, []).append(_fn)

# Cost-semantic failures run in the model-level validator, so they are reported
# only when no field-stage error exists; each is checked on its own.
_COST_MUTATIONS: list[tuple[str, Any]] = [
    ("cost", _set("cost", "0")),
    ("cost", _set("cost", "-5")),
    ("cost", _set("cost", "abc")),
    ("cost", _set("cost", True)),
    ("cost", _set("cost", str(MAX_NATIVE_COST + Decimal("0.01")))),
    ("cost", _set("cost", "1" + "0" * 15)),
]


def _cr_with_usd(p: dict[str, Any]) -> None:
    p["cost"] = "12 Cr"
    p["currency"] = "USD"


_COST_MUTATIONS.append(("currency", _cr_with_usd))


# Feature: greenlighting-decision-companion, Property 28: Invalid submissions are
# rejected with field errors and persist nothing (schema level; route in task 5.7)
# **Validates: Requirements 15.6**
@_SETTINGS
@given(
    names=st.lists(
        st.sampled_from(sorted(_FIELD_BY_NAME)), min_size=1, max_size=4, unique=True
    ),
    pick=st.integers(min_value=0, max_value=5),
)
def test_invalid_field_payloads_name_every_bad_field(names: list[str], pick: int) -> None:
    payload = _base()
    for name in names:
        fns = _FIELD_BY_NAME[name]
        fns[pick % len(fns)](payload)
    with pytest.raises(ValidationError) as exc:
        IntegrationEvaluationRequest.model_validate(payload)
    errors = field_errors(exc.value)
    reported = {e.field for e in errors}
    assert set(names) <= reported
    assert all(e.code and e.message for e in errors)
    env = validation_envelope(exc.value).model_dump()
    assert env["error_code"] == "VALIDATION_FAILED"
    assert {f["field"] for f in env["details"]["fields"]} == reported


@_SETTINGS
@given(case=st.sampled_from(_COST_MUTATIONS))
def test_invalid_cost_payloads_name_the_cost_or_currency_field(
    case: tuple[str, Any],
) -> None:
    expected, apply = case
    payload = _base()
    apply(payload)
    with pytest.raises(ValidationError) as exc:
        IntegrationEvaluationRequest.model_validate(payload)
    assert {e.field for e in field_errors(exc.value)} == {expected}


# --------------------------------------------------------------------------- #
# Property 29
# --------------------------------------------------------------------------- #

# (unit spellings, multiplier, currency to pass explicitly, max whole units)
_UNITS: list[tuple[list[str], int, str, int]] = [
    (["Cr", "cr", "CR", "crore", "Crore", "crores"], 10**7, "INR", 99),
    (["Lakh", "lakh", "LAKH", "lakhs", "L", "l"], 10**5, "INR", 9999),
    (["k", "K"], 10**3, "USD", 999_999),
    (["M", "m", "mn", "million", "Million"], 10**6, "USD", 999),
    (["B", "b", "bn", "billion"], 10**9, "USD", 0),  # fractional only (< 1)
]


@st.composite
def _shorthand(draw: st.DrawFn) -> tuple[str, Decimal, str]:
    spellings, mult, cur, max_whole = draw(st.sampled_from(_UNITS))
    unit = draw(st.sampled_from(spellings))
    space = draw(st.sampled_from(["", " ", "  "]))
    pad = draw(st.sampled_from(["", " "]))
    if max_whole == 0:
        number = Decimal(draw(st.integers(min_value=1, max_value=99))) / Decimal(100)
    else:
        whole = draw(st.integers(min_value=1, max_value=max_whole))
        frac = draw(st.sampled_from([Decimal(0), Decimal("0.5"), Decimal("0.25")]))
        number = Decimal(whole) - frac if whole > 1 and frac else Decimal(whole)
    text = f"{pad}{format(number, 'f')}{space}{unit}{pad}"
    return text, number * Decimal(mult), cur


# Feature: greenlighting-decision-companion, Property 29: Cost shorthand normalizes
# to the explicit amount
# **Validates: Requirements 15.3**
@_SETTINGS
@given(
    case=_shorthand(),
    rate=st.decimals(min_value=Decimal("0.001"), max_value=Decimal("2"), places=6),
)
def test_shorthand_equals_explicit_cost(
    case: tuple[str, Decimal, str], rate: Decimal
) -> None:
    text, amount, currency = case
    short = IntegrationEvaluationRequest.model_validate({**_base(), "cost": text})
    explicit = IntegrationEvaluationRequest.model_validate(
        {**_base(), "cost": format(amount, "f"), "currency": currency}
    )
    assert short.cost_amount == amount == explicit.cost_amount
    # Cr/Lakh default to INR without a currency; k/M/B default to USD.
    assert short.cost_currency == explicit.cost_currency == currency

    fx = ExchangeRate(rate, ON, currency)
    assert short.normalize_cost(fx, on=ON) == explicit.normalize_cost(fx, on=ON)
