"""Example tests for the Integration_API v1 schemas (task 5.4).

Property tests (27, 28, 29) are task 5.5.
"""

from __future__ import annotations

import json
import uuid
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from app.api.quick_evaluate import _SUPPORTED_CURRENCIES, QuickEvaluateRequest
from app.domain.amount_shorthand import AmountShorthandError, parse_shorthand_amount
from app.domain.currency import ExchangeRate, MissingExchangeRateError
from app.domain.verdict_comparison import FIGURE_FIELDS, FinalisedFigures
from app.schemas.integration import (
    API_VERSION,
    SUPPORTED_CURRENCIES,
    IntegrationEvaluationRequest,
    IntegrationResponse,
    build_integration_response,
    field_errors,
    validation_envelope,
)
from tests.engines.test_companion_engine import TODAY, _bundle, _scenario, _setup

ON = date(2026, 1, 1)


def _req(**over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "external_id": "ARTHA-1",
        "title_name": "Night Train",
        "asset_type": "Series",
        "cost": "5000000",
    }
    base.update(over)
    return base


def _asset_type() -> str:
    from app.models.title import ASSET_TYPES

    return sorted(ASSET_TYPES)[0]


def _valid(**over: Any) -> IntegrationEvaluationRequest:
    return IntegrationEvaluationRequest.model_validate(_req(asset_type=_asset_type(), **over))


# --- request ------------------------------------------------------------- #


def test_minimal_request_parses_with_usd_default() -> None:
    req = _valid()
    assert req.cost_amount == Decimal("5000000")
    assert req.cost_currency == "USD"
    assert req.finalised_figures is None and req.validated_finalised() is None
    assert req.normalize_cost(None, on=ON).amount_usd == Decimal("5000000.00")


def test_inr_crore_shorthand_normalizes_through_currency_layer() -> None:
    req = _valid(cost="12 Cr")
    assert req.cost_amount == Decimal("120000000")
    assert req.cost_currency == "INR"
    rate = ExchangeRate(Decimal("0.012"), ON, "INR")
    norm = req.normalize_cost(rate, on=ON)
    assert norm.amount_usd == Decimal("1440000.00")
    assert norm.rate == Decimal("0.012") and norm.from_currency == "INR"
    with pytest.raises(MissingExchangeRateError):
        req.normalize_cost(None, on=ON)


def test_lakh_and_explicit_currency_numbers() -> None:
    assert _valid(cost="3 Lakh", currency="inr").cost_amount == Decimal("300000")
    eur = _valid(cost=1500.5, currency="EUR")
    assert eur.cost_amount == Decimal("1500.5") and eur.cost_currency == "EUR"


def test_shorthand_parser_rules() -> None:
    assert parse_shorthand_amount("1.5M").amount == Decimal("1500000.0")
    assert parse_shorthand_amount("500k").amount == Decimal("500000")
    assert parse_shorthand_amount("1,200,000").amount == Decimal("1200000")
    assert parse_shorthand_amount(" 2 crore ").is_indian_unit
    for bad in ("", "abc", "12 xx", "-5", "1e3", "1,2", "$5"):
        with pytest.raises(AmountShorthandError):
            parse_shorthand_amount(bad)


def test_invalid_fields_give_field_level_errors() -> None:
    with pytest.raises(ValidationError) as exc:
        IntegrationEvaluationRequest.model_validate(
            {
                "title_name": "x",
                "asset_type": "Nope",
                "cost": "12 Cr",
                "currency": "USD",
                "talent_pedigree_score": 11,
                "finalised_figures": {"cost": "abc", "revenue": -1},
                "programming_total_score": 101,
            }
        )
    fields = {e.field: e.code for e in field_errors(exc.value)}
    assert "external_id" in fields and "asset_type" in fields
    assert "talent_pedigree_score" in fields
    assert fields["finalised_figures.cost"] == "NON_NUMERIC"
    assert fields["finalised_figures.revenue"] == "NEGATIVE"
    assert "programming_total_score" in fields

    with pytest.raises(ValidationError) as exc2:
        _valid(cost="12 Cr", currency="USD")
    assert [e.field for e in field_errors(exc2.value)] == ["currency"]

    env = validation_envelope(exc.value).model_dump()
    assert env["error_code"] == "VALIDATION_FAILED"
    assert {f["field"] for f in env["details"]["fields"]} >= {"external_id", "asset_type"}


@pytest.mark.parametrize(
    "cost", ["0", "-5", "abc", True, "1000000000000", "100000 Cr", "999999999999.991"]
)
def test_bad_cost_rejected(cost: Any) -> None:
    with pytest.raises(ValidationError) as exc:
        _valid(cost=cost)
    assert field_errors(exc.value)[0].field == "cost"


def test_cost_at_old_boundary_and_128_cr_accepted() -> None:
    assert _valid(cost="1000000000").cost_amount == Decimal("1000000000")
    assert _valid(cost="100 Cr").cost_amount == Decimal("1000000000")
    req = _valid(cost="128 Cr")
    assert req.cost_amount == Decimal("1280000000")
    assert req.cost_currency == "INR"
    assert _valid(cost="999999999999.99").cost_amount == Decimal("999999999999.99")


def test_finalised_figures_match_human_route_validation() -> None:
    req = _valid(finalised_figures={"cost": "100", "currency": "usd", "monthly_margin": "-5"})
    figs = req.validated_finalised()
    assert isinstance(figs, FinalisedFigures)
    assert figs.cost == Decimal("100") and figs.currency == "USD"
    assert figs.monthly_margin == Decimal("-5")
    assert _valid(finalised_figures={}).validated_finalised() is None
    assert _valid(programming_total_score="88.5").programming_total_score == Decimal("88.5")


def test_unknown_field_rejected_and_names_match_asset_studio() -> None:
    with pytest.raises(ValidationError):
        _valid(finalized_figures={})
    assert set(SUPPORTED_CURRENCIES) == set(_SUPPORTED_CURRENCIES)
    qe_fields = set(QuickEvaluateRequest.model_fields)
    shared = set(IntegrationEvaluationRequest.model_fields) - {
        "external_id",
        "cost",
        "currency",
        "finalised_figures",
        "programming_total_score",
    }
    assert shared <= qe_fields
    assert set(FIGURE_FIELDS) >= {"cost", "revenue", "monthly_margin"}


def test_quick_evaluate_payload_builds_asset_studio_request() -> None:
    req = _valid(
        cost="12 Cr", genre_tag="Drama", production_stage="in_production", is_exclusive=True
    )
    qe = QuickEvaluateRequest(**req.quick_evaluate_payload())
    assert qe.acquisition_cost_or_budget == Decimal("120000000")
    assert qe.native_currency == "INR" and qe.synopsis == "Night Train"
    assert qe.is_exclusive is True


# --- response ------------------------------------------------------------ #


def _walk(value: Any) -> None:
    assert not isinstance(value, (float, Decimal)), value
    if isinstance(value, dict):
        for v in value.values():
            _walk(v)
    elif isinstance(value, list):
        for v in value:
            _walk(v)


def test_response_from_bundle_has_string_money_version_and_round_trips() -> None:
    collab, tid, _, _ = _setup()
    bundle = _bundle(collab, tid)
    resp = build_integration_response(
        bundle, external_id="ARTHA-1", target_purchase_ceiling_usd=Decimal("7500000.50")
    )
    wire = json.loads(resp.model_dump_json())
    assert wire["api_version"] == API_VERSION == "1"
    assert "verdict_comparison" not in wire
    assert wire["external_id"] == "ARTHA-1" and wire["title_version"] == 1
    assert wire["benchmark_verdict"]["target_purchase_ceiling_usd"] == "7500000.50"
    assert len(wire["benchmark_verdict"]["checks"]) == 4
    assert isinstance(wire["finance"]["cost_usd"]["value"], str)
    assert wire["finance"]["cost_usd"]["source"] == "BENCHMARK"
    assert "finalised" not in wire["finance"]
    assert isinstance(wire["routing_preview"]["inr_amount"], str)
    assert wire["category"]["suggestion"] is True
    assert isinstance(wire["category"]["score"], str)
    assert wire["gate"] == {"mode": "BUILT_IN"}
    _walk(wire)

    again = IntegrationResponse.model_validate_json(resp.model_dump_json())
    assert again == resp
    assert json.loads(again.model_dump_json()) == wire


def test_response_with_finalised_figures_includes_comparison() -> None:
    collab, tid, _, _ = _setup()
    direct = _scenario(collab, tid)
    figs = FinalisedFigures(
        cost=direct["normalized_cost_usd"] * 2, currency="USD", monthly_margin=Decimal("900000")
    )
    bundle = _bundle(collab, tid, finalised=figs)
    resp = build_integration_response(bundle, external_id="X")
    wire = json.loads(resp.model_dump_json())
    assert "verdict_comparison" in wire and wire["verdict_comparison"]["label"]
    assert wire["finance"]["finalised"]["cost_usd"]["source"] == "FINALISED"
    _walk(wire)
    assert IntegrationResponse.model_validate_json(resp.model_dump_json()) == resp


def test_section_error_is_carried_and_ids_are_uuid_strings() -> None:
    collab, tid, _, _ = _setup(inr_rate=None)
    resp = build_integration_response(_bundle(collab, tid), external_id="X")
    wire = json.loads(resp.model_dump_json())
    assert wire["routing_preview"] is None
    assert wire["section_errors"]["routing_preview"]["code"] == "EXCHANGE_RATE_UNAVAILABLE"
    assert uuid.UUID(wire["title_id"]) == tid
    assert TODAY == ON
