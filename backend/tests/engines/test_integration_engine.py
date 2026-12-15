"""Example tests for ``engines.integration`` (task 5.6), using in-memory fakes.

Property and real-database concurrency tests belong to task 5.8.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.errors import IdempotencyConflictError, TitleNotFoundError
from app.core.service_auth import ServiceCaller
from app.engines import integration as eng
from app.schemas.integration import IntegrationEvaluationRequest

NOW = datetime(2026, 1, 1, tzinfo=UTC)
CALLER = ServiceCaller(name="workflow-system", issued_at=NOW, expires_at=NOW)
STAMP = uuid.uuid4()


class Log:
    """Shared write log: every mutating fake call appends a tag."""

    def __init__(self) -> None:
        self.writes: list[str] = []

    def count(self, tag: str) -> int:
        return self.writes.count(tag)


class FakeSession:
    def __init__(self, log: Log) -> None:
        self.log = log
        self.commits = 0
        self.rollbacks = 0

    async def commit(self) -> None:
        self.commits += 1

    async def rollback(self) -> None:
        self.rollbacks += 1


class FakeRequests:
    def __init__(self, log: Log) -> None:
        self.log = log
        self.rows: list[Any] = []

    async def get_unexpired(self, caller, ext, key, *, now=None):
        for r in self.rows:
            if (r.service_caller, r.external_id, r.request_key) == (caller, ext, key):
                if r.expires_at > now:
                    return r
        return None

    async def get_latest(self, caller, ext, *, title_version_id=None):
        rows = [
            r
            for r in self.rows
            if (r.service_caller, r.external_id) == (caller, ext)
            and (title_version_id is None or r.title_version_id == title_version_id)
        ]
        return rows[-1] if rows else None

    async def delete_expired(self, *, now=None):
        return 0

    async def insert(self, **kw):
        self.log.writes.append("request")
        row = SimpleNamespace(**kw)
        self.rows.append(row)
        return row


class FakeTitleMap:
    def __init__(self, log: Log) -> None:
        self.log = log
        self.rows: dict[tuple[str, str], Any] = {}

    async def get(self, caller, ext):
        return self.rows.get((caller, ext))

    async def get_or_create(self, caller, ext, title_id):
        self.log.writes.append("map")
        row = SimpleNamespace(service_caller=caller, external_id=ext, title_id=title_id)
        self.rows[(caller, ext)] = row
        return row, True


class FakeTitles:
    def __init__(self, log: Log) -> None:
        self.log = log
        self.created: list[Any] = []

    async def create(self, title):
        self.log.writes.append("title")
        title.title_id = uuid.uuid4()
        self.created.append(title)
        return title

    async def get(self, title_id):
        for t in self.created:
            if t.title_id == title_id:
                return t
        return None

    async def update(self, title, **values):
        self.log.writes.append("title_update")
        for key, value in values.items():
            setattr(title, key, value)
        return title


class FakeVersions:
    def __init__(self, log: Log) -> None:
        self.log = log
        self.rows: list[Any] = []

    async def get_active(self, title_id):
        active = [r for r in self.rows if r.title_id == title_id and r.is_active]
        return active[-1] if active else None

    async def list_for_title(self, title_id):
        return [r for r in self.rows if r.title_id == title_id]

    async def append_version(self, title_id, snapshot):
        self.log.writes.append("version")
        for r in self.rows:
            if r.title_id == title_id:
                r.is_active = False
        n = len([r for r in self.rows if r.title_id == title_id]) + 1
        row = SimpleNamespace(
            title_version_id=uuid.uuid4(),
            title_id=title_id,
            version_number=n,
            source_snapshot=snapshot,
            is_active=True,
        )
        self.rows.append(row)
        return row


class FakeInnerAudit:
    def __init__(self, log: Log) -> None:
        self.log = log
        self.entries: list[dict[str, Any]] = []

    async def record(self, actor, action, before, after, model_version_id=None, *, subject_id):
        self.log.writes.append("audit")
        self.entries.append({"actor": actor, "action": action, "before": before, "after": after})


class FakeGuardrails:
    def __init__(self, log: Log, audit: Any) -> None:
        self.log = log
        self.audit = audit
        self.calls = 0

    async def evaluate(self, title_id):
        self.calls += 1
        self.log.writes.append("evaluate")
        await self.audit.record(None, "valuation", None, {"x": 1}, STAMP, subject_id=title_id)


def _bundle_builder(versions: FakeVersions):
    async def build(title_id):
        tv = await versions.get_active(title_id)
        check = {
            "name": "CPVH",
            "computed_value": Decimal("0.1"),
            "threshold": Decimal("0.18"),
            "passed": True,
            "breached": False,
            "shortfall_magnitude": None,
            "correctable": None,
        }
        return SimpleNamespace(
            title_id=title_id,
            title_version={
                "title_version_id": tv.title_version_id,
                "version_number": tv.version_number,
            },
            model_version_stamp=STAMP,
            config_applied={},
            benchmark=SimpleNamespace(verdict="GREENLIGHT", checks=[check]),
            verdict_comparison=None,
            finance=None,
            category=None,
            routing_preview=None,
            figure_sources={},
            section_errors={},
        )

    return build


class Rig:
    def __init__(self) -> None:
        self.log = Log()
        self.session = FakeSession(self.log)
        self.requests = FakeRequests(self.log)
        self.versions = FakeVersions(self.log)
        self.inner_audit = FakeInnerAudit(self.log)
        audit = eng._ServiceAudit(self.inner_audit, CALLER.name)
        self.guardrails = FakeGuardrails(self.log, audit)
        self.titles = FakeTitles(self.log)
        self.locks: list[str] = []

        async def lock(key: str) -> None:
            self.locks.append(key)

        self.collab = eng.IntegrationCollaborators(
            requests=self.requests,
            title_map=FakeTitleMap(self.log),
            titles=self.titles,
            versions=self.versions,
            rates=None,
            guardrails=self.guardrails,
            audit=audit,
            bundle_builder=_bundle_builder(self.versions),
            lock=lock,
        )

    def submit(self, key: str, payload: IntegrationEvaluationRequest):
        return asyncio.run(
            eng.submit_evaluation(
                self.session,
                CALLER,
                payload.external_id,
                key,
                payload,
                collaborators=self.collab,
                now=NOW,
            )
        )


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    monkeypatch.setattr(
        eng,
        "get_settings",
        lambda: SimpleNamespace(
            public_base_url="https://cineroi.example/", idempotency_retention_days=30
        ),
    )


def _payload(**over: Any) -> IntegrationEvaluationRequest:
    data: dict[str, Any] = {
        "external_id": "EXT-1",
        "title_name": "Moonrise",
        "asset_type": "ORIGINAL_FILM",
        "cost": "5000000",
        "currency": "USD",
    }
    data.update(over)
    return IntegrationEvaluationRequest(**data)


def test_first_submit_creates_title_version_audit_and_record() -> None:
    rig = Rig()
    resp = rig.submit("k1", _payload())

    assert rig.log.count("title") == 1
    assert rig.log.count("version") == 1
    assert rig.log.count("evaluate") == 1
    assert rig.log.count("request") == 1
    assert rig.session.commits == 1
    assert rig.locks == ["workflow-system:EXT-1"]
    assert resp.external_id == "EXT-1"
    assert resp.title_version == 1
    assert resp.benchmark_verdict.verdict == "GREENLIGHT"
    tid = resp.title_id
    assert resp.links.meeting_pack == f"https://cineroi.example/api/v1/titles/{tid}/meeting-pack"
    assert resp.links.greenlight_memo == f"https://cineroi.example/titles/{tid}"
    snap = rig.versions.rows[0].source_snapshot
    integration = dict(snap["integration"])
    assert integration.pop("modeling_inputs") == eng.modeling_inputs(_payload())
    assert integration == {
        "service_caller": "workflow-system",
        "external_id": "EXT-1",
        "request_key": "k1",
    }
    assert rig.requests.rows[0].expires_at == datetime(2026, 1, 31, tzinfo=UTC)


def test_audit_entries_have_null_actor_and_service_caller() -> None:
    rig = Rig()
    rig.submit("k1", _payload(programming_total_score="70"))

    actions = [e["action"] for e in rig.inner_audit.entries]
    assert actions == ["valuation", "integration_evaluation", "companion_inputs"]
    for entry in rig.inner_audit.entries:
        assert entry["actor"] is None
        assert entry["after"]["actor"] == {"kind": "SERVICE", "service_caller": "workflow-system"}


def test_replay_same_key_same_payload_returns_stored_and_writes_nothing() -> None:
    rig = Rig()
    first = rig.submit("k1", _payload())
    before = list(rig.log.writes)

    again = rig.submit("k1", _payload())

    assert again == first
    assert rig.log.writes == before
    assert rig.session.commits == 1


def test_same_key_different_payload_conflicts_without_writes() -> None:
    rig = Rig()
    rig.submit("k1", _payload())
    before = list(rig.log.writes)

    with pytest.raises(IdempotencyConflictError) as exc:
        rig.submit("k1", _payload(cost="6000000"))

    assert exc.value.error_code == "IDEMPOTENCY_CONFLICT"
    assert exc.value.status_code == 409
    assert rig.log.writes == before


def test_new_key_same_external_id_appends_version_to_same_title() -> None:
    rig = Rig()
    first = rig.submit("k1", _payload())
    second = rig.submit(
        "k2",
        _payload(finalised_figures={"cost": "4500000", "currency": "USD"}),
    )

    assert second.title_id == first.title_id
    assert second.title_version == 2
    assert rig.log.count("title") == 1
    assert rig.log.count("version") == 2
    # Modeled inputs are carried forward: no second evaluation.
    assert rig.log.count("evaluate") == 1
    snap = rig.versions.rows[1].source_snapshot
    assert snap["finalised_figures"]["cost"] == "4500000"
    assert snap["ltv"] == rig.versions.rows[0].source_snapshot["ltv"]


def test_read_returns_latest_and_by_version_and_writes_nothing() -> None:
    rig = Rig()
    first = rig.submit("k1", _payload())
    second = rig.submit("k2", _payload(programming_total_score="55"))
    before = list(rig.log.writes)

    def read(**kw: Any):
        return asyncio.run(
            eng.get_latest_evaluation(rig.session, CALLER, "EXT-1", collaborators=rig.collab, **kw)
        )

    assert read() == second
    assert read(title_version=1) == first
    assert rig.log.writes == before
    with pytest.raises(TitleNotFoundError):
        read(title_version=9)
    with pytest.raises(TitleNotFoundError):
        asyncio.run(
            eng.get_latest_evaluation(rig.session, CALLER, "NOPE", collaborators=rig.collab)
        )


def test_blank_key_and_external_id_mismatch_are_rejected() -> None:
    rig = Rig()
    from app.core.errors import ValidationFailedError

    with pytest.raises(ValidationFailedError):
        rig.submit("  ", _payload())
    with pytest.raises(ValidationFailedError):
        asyncio.run(
            eng.submit_evaluation(
                rig.session, CALLER, "OTHER", "k", _payload(), collaborators=rig.collab
            )
        )
    assert rig.log.writes == []


def test_links_null_without_public_base_url() -> None:
    assert eng.build_links(uuid.uuid4(), None).meeting_pack is None
    assert eng.build_links(uuid.uuid4(), " ").greenlight_memo is None


class _FakeRates:
    """Dated INR/EUR rates; USD never reaches the lookup."""

    _RATES = {"INR": Decimal("0.012"), "EUR": Decimal("1.08")}

    async def get_rate(self, frm, to, on):
        rate = self._RATES.get(frm)
        return SimpleNamespace(rate=rate, rate_date=on) if rate else None

    async def get_latest_rate(self, frm, to):
        return None


def _created_hours(currency: str, cost: str) -> Decimal:
    rig = Rig()
    rig.collab.rates = _FakeRates()
    rig.submit(
        "k1",
        _payload(
            cost=cost,
            currency=currency,
            asset_type="ORIGINAL_FILM",
        ),
    )
    return rig.titles.created[0].projected_viewing_hours


def _created_snapshot(currency: str, cost: str) -> dict[str, Any]:
    rig = Rig()
    rig.collab.rates = _FakeRates()
    rig.submit("k1", _payload(cost=cost, currency=currency, asset_type="ORIGINAL_FILM"))
    return dict(rig.versions.rows[0].source_snapshot)


def test_modeled_drivers_use_usd_normalised_cost() -> None:
    from app.domain.ltv import compute_ltv_to_cost
    from app.domain.windowing import compute_payback_horizon

    def figures(currency: str, cost: str) -> tuple[Decimal, int, Decimal]:
        s = _created_snapshot(currency, cost)
        multiple = compute_ltv_to_cost(
            s["churn_reduction_value"],
            s["ltv"],
            s["watch_time_elasticity"],
            s["cpm"],
            s["ad_impressions"],
            Decimal("10000000"),
        )
        payback = compute_payback_horizon(s["milestone_schedule"], Decimal(s["monthly_margin"]))
        return multiple, payback, Decimal(s["milestone_schedule"][0]["amount"])

    usd = figures("USD", "10000000")
    inr = figures("INR", "833333333")
    eur = figures("EUR", "9259259.26")
    for other in (inr, eur):
        assert abs(other[0] - usd[0]) < Decimal("0.001")
        assert other[1] == usd[1]
        assert abs(other[2] - usd[2]) <= Decimal("1")  # milestone is USD, not native
    assert round(usd[0], 2) == Decimal("3.70")


def test_blank_viewing_hours_estimate_uses_usd_normalised_cost() -> None:
    usd = _created_hours("USD", "10000000")
    inr = _created_hours("INR", "833333333")
    eur = _created_hours("EUR", "9259259.26")
    assert abs(inr - usd) <= 1
    assert abs(eur - usd) <= 1
    assert abs(Decimal("10000000") / inr - Decimal("0.1485")) < Decimal("0.0001")
