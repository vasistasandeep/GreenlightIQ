"""Property and example tests for the shared gate (Gate_Mode + threshold).

Covers Property 19 (Built_In_Gate parity under BUILT_IN, R8.3), Property 20
(ADVISORY never blocks finalization, R8.4), and examples for the single threshold
source (R8.5), invalid Gate_Mode rejection (R8.7) and unchanged gate results for the
five seeded demo titles (R8.8).

Settings are overridden through ``CINEROI_*`` environment variables plus
``get_settings.cache_clear()``; :func:`_gate_env` restores both on exit so other
tests are not polluted.
"""

from __future__ import annotations

import asyncio
import importlib.util
import os
import sys
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from pydantic import ValidationError

from app.core.config import get_settings
from app.core.errors import ApprovalsPendingError
from app.core.gate import gate_mode, high_budget_threshold_usd
from app.core.security import UserContext, UserRole
from app.engines.approvals import (
    GREENLIGHT_STATUS,
    HIGH_BUDGET_THRESHOLD_USD,
    REQUIRED_SIGN_OFF_ROLES,
    Approval_Workflow,
    ApprovalActionType,
)

_MODE_VAR = "CINEROI_GATE_MODE"
_THRESHOLD_VAR = "CINEROI_HIGH_BUDGET_THRESHOLD_USD"


@contextmanager
def _gate_env(mode: str | None = None, threshold: str | None = None) -> Iterator[None]:
    """Temporarily set gate env vars and reset the settings cache before and after."""
    saved = {k: os.environ.get(k) for k in (_MODE_VAR, _THRESHOLD_VAR)}
    try:
        for key, value in ((_MODE_VAR, mode), (_THRESHOLD_VAR, threshold)):
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        get_settings.cache_clear()
        yield
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        get_settings.cache_clear()


# ---------------------------------------------------------------------------
# In-memory fakes for the Approval_Workflow repositories
# ---------------------------------------------------------------------------


class _Decision:
    def __init__(self, status: str | None, cost: Decimal | None) -> None:
        self.projection_id = uuid.uuid4()
        self.recommendation_status = status
        self.normalized_cost_usd = cost


class _User:
    def __init__(self, role: UserRole) -> None:
        self.user_id = uuid.uuid4()
        self.user_role = role.value


class _Workflow:
    def __init__(self, decision_id: uuid.UUID, required_roles: list[str]) -> None:
        self.workflow_id = uuid.uuid4()
        self.decision_id = decision_id
        self.required_roles = required_roles
        self.finalized = False


class _Action:
    def __init__(self, workflow_id: uuid.UUID, actor_id: uuid.UUID, action: str) -> None:
        self.action_id = uuid.uuid4()
        self.workflow_id = workflow_id
        self.actor_id = actor_id
        self.action = action
        self.acted_at = datetime.now(timezone.utc)


class _WorkflowRepo:
    def __init__(self) -> None:
        self.by_decision: dict[uuid.UUID, _Workflow] = {}

    async def get_for_decision(self, decision_id: uuid.UUID) -> _Workflow | None:
        return self.by_decision.get(decision_id)

    async def create(self, instance: _Workflow) -> _Workflow:
        self.by_decision[instance.decision_id] = instance
        return instance

    async def update(self, instance: _Workflow, **values: object) -> _Workflow:
        for key, value in values.items():
            setattr(instance, key, value)
        return instance


class _ActionRepo:
    def __init__(self) -> None:
        self.rows: list[_Action] = []

    async def create(self, instance: _Action) -> _Action:
        self.rows.append(instance)
        return instance

    async def list_for_workflow(self, workflow_id: uuid.UUID) -> list[_Action]:
        return [a for a in self.rows if a.workflow_id == workflow_id]


class _ProjectionRepo:
    def __init__(self) -> None:
        self.rows: dict[uuid.UUID, _Decision] = {}

    async def get(self, entity_id: uuid.UUID) -> _Decision | None:
        return self.rows.get(entity_id)


class _UserRepo:
    def __init__(self) -> None:
        self.rows: dict[uuid.UUID, _User] = {}

    async def get(self, entity_id: uuid.UUID) -> _User | None:
        return self.rows.get(entity_id)


def _ctx(user: _User, role: UserRole) -> UserContext:
    return UserContext(user_id=user.user_id, display_name="t", role=role)


async def _scenario(
    status: str | None,
    cost: Decimal | None,
    approve_cco: bool,
    approve_cfo: bool,
):
    """Build a decision, record the chosen approvals, return (engine, decision_id, workflow)."""
    workflows, actions = _WorkflowRepo(), _ActionRepo()
    projections, users = _ProjectionRepo(), _UserRepo()
    engine = Approval_Workflow(
        workflows=workflows, actions=actions, projections=projections, users=users
    )
    decision = _Decision(status, cost)
    projections.rows[decision.projection_id] = decision
    cco, cfo = _User(UserRole.CHIEF_CONTENT_OFFICER), _User(UserRole.CFO)
    users.rows[cco.user_id] = cco
    users.rows[cfo.user_id] = cfo

    workflow = await engine.ensure_workflow(decision.projection_id)
    if workflow is not None:
        if approve_cco:
            await engine.record_action(
                decision.projection_id,
                ApprovalActionType.APPROVE,
                _ctx(cco, UserRole.CHIEF_CONTENT_OFFICER),
            )
        if approve_cfo:
            await engine.record_action(
                decision.projection_id, ApprovalActionType.APPROVE, _ctx(cfo, UserRole.CFO)
            )
    return engine, decision.projection_id, workflow


_STATUSES = (GREENLIGHT_STATUS, "NEGOTIATE_HARD", "PASS", None)

_THRESHOLD = HIGH_BUDGET_THRESHOLD_USD
_costs = st.one_of(
    st.none(),
    st.sampled_from(
        [_THRESHOLD - 1, _THRESHOLD, _THRESHOLD + 1, _THRESHOLD + Decimal("0.01"), Decimal(0)]
    ),
    st.decimals(
        min_value=Decimal("0"),
        max_value=Decimal("100000000"),
        allow_nan=False,
        allow_infinity=False,
        places=2,
    ),
)


# ===========================================================================
# Property 19 - Built_In_Gate parity under BUILT_IN (R8.3)
# ===========================================================================


# Feature: greenlighting-decision-companion, Property 19: Built_In_Gate parity under BUILT_IN
@given(
    status=st.sampled_from(_STATUSES),
    cost=_costs,
    approve_cco=st.booleans(),
    approve_cfo=st.booleans(),
)
@settings(max_examples=150, deadline=None)
def test_built_in_gate_matches_pre_change_rule(
    status: str | None, cost: Decimal | None, approve_cco: bool, approve_cfo: bool
) -> None:
    """Validates: Requirements 8.3

    Under BUILT_IN, sign-off is required iff GREENLIGHT and cost > 25,000,000 USD
    (strict), and finalization needs both CCO and CFO APPROVE.
    """
    legacy_required = (
        status == "GREENLIGHT" and cost is not None and cost > Decimal("25000000")
    )
    with _gate_env(mode="BUILT_IN"):
        assert Approval_Workflow.requires_sign_off(status, cost) is legacy_required

        engine, decision_id, workflow = asyncio.run(
            _scenario(status, cost, approve_cco, approve_cfo)
        )
        assert (workflow is not None) is legacy_required

        gate = asyncio.run(engine.can_finalize(decision_id))
        assert gate.gate_mode == "BUILT_IN"
        assert gate.advisory is False

        if not legacy_required:
            assert gate.can_finalize is True
            assert gate.required_roles == ()
            return

        both = approve_cco and approve_cfo
        assert gate.can_finalize is both
        expected_missing = {
            role
            for role, ok in (
                (UserRole.CHIEF_CONTENT_OFFICER, approve_cco),
                (UserRole.CFO, approve_cfo),
            )
            if not ok
        }
        assert set(gate.outstanding_roles) == expected_missing

        if both:
            finalized = asyncio.run(engine.finalize(decision_id))
            assert finalized is not None and finalized.finalized is True
        else:
            with pytest.raises(ApprovalsPendingError):
                asyncio.run(engine.finalize(decision_id))
            assert workflow is not None and workflow.finalized is False


# ===========================================================================
# Property 20 - ADVISORY never blocks finalization (R8.4)
# ===========================================================================


# Feature: greenlighting-decision-companion, Property 20: ADVISORY never blocks finalization
@given(approve_cco=st.booleans(), approve_cfo=st.booleans(), over_by=st.integers(1, 10**8))
@settings(max_examples=150, deadline=None)
def test_advisory_never_blocks_but_reports_outstanding(
    approve_cco: bool, approve_cfo: bool, over_by: int
) -> None:
    """Validates: Requirements 8.4

    Under ADVISORY, can_finalize/finalize never block for any approval set, while
    outstanding_roles lists exactly the required roles that have not approved.
    """
    cost = _THRESHOLD + over_by
    with _gate_env(mode="ADVISORY"):
        engine, decision_id, workflow = asyncio.run(
            _scenario(GREENLIGHT_STATUS, cost, approve_cco, approve_cfo)
        )
        assert workflow is not None

        gate = asyncio.run(engine.can_finalize(decision_id))
        assert gate.gate_mode == "ADVISORY"
        assert gate.advisory is True
        assert gate.can_finalize is True
        assert set(gate.required_roles) == set(REQUIRED_SIGN_OFF_ROLES)

        expected_missing = {
            role
            for role, ok in (
                (UserRole.CHIEF_CONTENT_OFFICER, approve_cco),
                (UserRole.CFO, approve_cfo),
            )
            if not ok
        }
        assert set(gate.outstanding_roles) == expected_missing

        finalized = asyncio.run(engine.finalize(decision_id))  # must not raise
        assert finalized is not None and finalized.finalized is True


# ===========================================================================
# Examples
# ===========================================================================


def test_defaults_are_built_in_and_25m() -> None:
    with _gate_env():
        assert gate_mode() == "BUILT_IN"
        assert high_budget_threshold_usd() == Decimal("25000000")


def test_threshold_has_single_source_shared_by_approvals_and_quick_evaluate() -> None:
    """Validates: Requirements 8.5 - one env-driven threshold feeds both consumers."""
    import app.api.quick_evaluate as quick_evaluate
    import app.engines.approvals as approvals

    # Both modules resolve the threshold through the same gate function.
    assert approvals.high_budget_threshold_usd is quick_evaluate.high_budget_threshold_usd

    with _gate_env(threshold="1000"):
        assert approvals.high_budget_threshold_usd() == Decimal("1000")
        assert quick_evaluate.high_budget_threshold_usd() == Decimal("1000")
        assert Approval_Workflow.requires_sign_off("GREENLIGHT", Decimal("1001")) is True
        assert Approval_Workflow.requires_sign_off("GREENLIGHT", Decimal("1000")) is False
    with _gate_env():
        assert quick_evaluate.high_budget_threshold_usd() == Decimal("25000000")
        assert Approval_Workflow.requires_sign_off("GREENLIGHT", Decimal("1001")) is False


@pytest.mark.parametrize("bad", ["built_in", "Advisory", "OFF", "", " BUILT_IN"])
def test_invalid_gate_mode_is_rejected(bad: str) -> None:
    """Validates: Requirements 8.7 - settings load fails for an unknown Gate_Mode."""
    with _gate_env(mode=bad):
        with pytest.raises(ValidationError):
            get_settings()


def _load_seed_titles() -> list[tuple]:
    path = Path(__file__).resolve().parents[3] / "database" / "seed" / "generate_seed_sql.py"
    spec = importlib.util.spec_from_file_location("_seed_generator_for_gate_test", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    saved_path = list(sys.path)
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path[:] = saved_path
    return list(module.TITLES)


def test_five_seeded_titles_gate_results_unchanged() -> None:
    """Validates: Requirements 8.8 - canonical titles keep their sign-off outcome."""
    rates = {"USD": Decimal("1"), "INR": Decimal("0.012"), "EUR": Decimal("1.09")}
    canonical = {
        "title-aurora": True,   # $42M GREENLIGHT
        "title-monsoon": False,  # INR 18M ~ $216k GREENLIGHT
        "title-ledger": False,  # NEGOTIATE_HARD
        "title-reruns": False,  # PASS
        "title-echoes": True,   # $30M GREENLIGHT
    }
    by_label = {t[0]: t for t in _load_seed_titles()}
    with _gate_env(mode="BUILT_IN"):
        for label, expected in canonical.items():
            _, _, _, cost, currency, *_rest, recommendation = by_label[label]
            normalized = Decimal(cost) * rates[currency]
            assert (
                Approval_Workflow.requires_sign_off(recommendation, normalized) is expected
            ), label
