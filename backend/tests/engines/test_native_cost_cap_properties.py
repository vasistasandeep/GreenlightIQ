"""Native cost cap tests (Requirement 22, design Decision 7).

# Feature: greenlighting-decision-companion, Property 35: Native cost validation
# accepts exactly the range from 0.01 to the cap

Property 35 -- Validates: Requirements 22.1, 22.2, 22.12.

The three Python validation layers (batch ingestion, quick evaluate and the
Integration_API schema) accept a native cost if and only if it is at least 0.01
and at most the Native_Cost_Cap (999,999,999,999.99). The example tests cover
the 128 Cr INR deal (22.3) and the static shape of migration 0007 (22.5, 22.7).
"""

from __future__ import annotations

import ast
import re
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from pydantic import ValidationError

from app.api.quick_evaluate import QuickEvaluateRequest
from app.domain.companion_config import CRORE, DEFAULT_ROUTING_TIERS
from app.domain.routing import resolve_tier
from app.engines.ingestion import (
    MAX_ACQUISITION_COST,
    MIN_ACQUISITION_COST,
    IngestionService,
    _ParsedRecord,
)
from app.models.title import ASSET_TYPES
from app.schemas.integration import (
    MAX_NATIVE_COST,
    MIN_NATIVE_COST,
    IntegrationEvaluationRequest,
    field_errors,
)

CAP = Decimal("999999999999.99")
_ASSET_TYPE = sorted(ASSET_TYPES)[0]
_MIGRATION = (
    Path(__file__).resolve().parents[3]
    / "database"
    / "migrations"
    / "versions"
    / "0007_native_cost_cap_raise.py"
)


def _ingestion_accepts(cost: Decimal) -> bool:
    service = IngestionService.__new__(IngestionService)
    record = _ParsedRecord(
        row_index=0,
        raw={"title_name": "T", "acquisition_cost_or_budget": str(cost)},
    )
    return service._validate(record) is None


def _quick_accepts(cost: Decimal) -> bool:
    try:
        QuickEvaluateRequest.model_validate(
            {
                "title_name": "T",
                "asset_type": _ASSET_TYPE,
                "acquisition_cost_or_budget": str(cost),
                "synopsis": "A synopsis.",
            }
        )
    except ValidationError as exc:
        assert any("acquisition_cost_or_budget" in e["loc"] for e in exc.errors())
        return False
    return True


def _integration_accepts(cost: Decimal) -> bool:
    try:
        IntegrationEvaluationRequest.model_validate(
            {
                "external_id": "X-1",
                "title_name": "T",
                "asset_type": _ASSET_TYPE,
                "cost": str(cost),
            }
        )
    except ValidationError as exc:
        assert field_errors(exc)[0].field == "cost"
        return False
    return True


# Cents grid around both boundaries plus the wide interior and exterior.
_cents = st.one_of(
    st.integers(min_value=-5, max_value=5),
    st.integers(min_value=10**14 - 5, max_value=10**14 + 5),
    st.integers(min_value=-(10**15), max_value=10**15),
)


# Feature: greenlighting-decision-companion, Property 35: Native cost validation accepts
# exactly the range from 0.01 to the cap
@settings(max_examples=200, deadline=None)
@given(cents=_cents)
def test_native_cost_accepted_iff_in_range(cents: int) -> None:
    """Validates: Requirements 22.1, 22.2, 22.12"""
    cost = Decimal(cents) / 100
    expected = MIN_ACQUISITION_COST <= cost <= CAP
    assert _ingestion_accepts(cost) is expected
    assert _quick_accepts(cost) is expected
    assert _integration_accepts(cost) is expected


def test_cap_constants_agree() -> None:
    assert MAX_ACQUISITION_COST == MAX_NATIVE_COST == CAP
    assert MIN_ACQUISITION_COST == MIN_NATIVE_COST == Decimal("0.01")


# --- 22.3: a 128 Cr INR deal ---------------------------------------------- #
def test_inr_128_cr_deal_is_accepted_in_every_python_layer() -> None:
    inr = Decimal("128") * CRORE  # 1,280,000,000 INR, above the old cap
    assert inr > Decimal("999999999.99")
    assert _ingestion_accepts(inr)
    assert _integration_accepts(inr)
    body = {
        "title_name": "T",
        "asset_type": _ASSET_TYPE,
        "acquisition_cost_or_budget": str(inr),
        "native_currency": "INR",
        "synopsis": "A synopsis.",
    }
    assert QuickEvaluateRequest.model_validate(body).native_currency == "INR"
    req = IntegrationEvaluationRequest.model_validate(
        {
            "external_id": "X-128",
            "title_name": "T",
            "asset_type": _ASSET_TYPE,
            "cost": "128 Cr",
        }
    )
    assert req.cost_amount == inr
    assert req.cost_currency == "INR"
    assert resolve_tier(req.cost_amount, DEFAULT_ROUTING_TIERS).name == "128_CR_AND_ABOVE"


# --- 22.5 / 22.7: migration shape ------------------------------------------ #
def test_migration_0007_only_swaps_the_check_constraint() -> None:
    src = _MIGRATION.read_text(encoding="utf-8")
    tree = ast.parse(src)
    ops: set[str] = set()
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "op"
        ):
            ops.add(node.func.attr)
    # drop/create the CHECK, plus get_bind for the downgrade guard query.
    assert ops == {"drop_constraint", "create_check_constraint", "get_bind"}
    for forbidden in ("alter_column", "add_column", "drop_column", "create_table",
                      "drop_table", "UPDATE ", "DELETE ", "INSERT "):
        assert forbidden not in src
    # The only SQL is the downgrade guard (a read-only count).
    sql = re.findall(r'"(SELECT[^"]*)"', src)
    assert sql and all(s.startswith("SELECT count(*) FROM titles") for s in sql)
    assert "999999999999.99" in src and "ck_titles_acquisition_cost_range" in src


@pytest.mark.parametrize("bad", [Decimal("0"), Decimal("-1"), CAP + Decimal("0.01")])
def test_out_of_range_costs_name_the_cost_field(bad: Decimal) -> None:
    assert not _quick_accepts(bad)
    assert not _integration_accepts(bad)
    assert not _ingestion_accepts(bad)
    detail: Any = IngestionService.__new__(IngestionService)._validate(
        _ParsedRecord(0, {"title_name": "T", "acquisition_cost_or_budget": str(bad)})
    )
    assert detail["field"] == "acquisition_cost_or_budget"
