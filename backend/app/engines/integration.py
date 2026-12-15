"""Integration_API engine: idempotent submission and read (companion R15, R17, R18).

``submit_evaluation`` runs one request transaction:

1. ``pg_advisory_xact_lock`` on ``caller:external_id`` serializes every
   submission for one External_ID (also protects the next ``version_number``).
2. An unexpired ``integration_requests`` record for ``(caller, external_id,
   request_key)`` is replayed when the payload hash is equal (nothing written,
   R17.2) and raises ``IDEMPOTENCY_CONFLICT`` when it differs (R17.3).
3. Otherwise: map or create the title (reusing the Asset Studio modeled-input
   helpers), append a title version, run ``Guardrails_Engine.evaluate`` when
   modeled inputs were supplied, assemble the bundle, write the audit entries
   (``actor_id`` NULL, service caller in ``after_value``), insert the
   idempotency record and commit.

The unique constraint is the backstop: an ``IntegrityError`` on the record
insert rolls back and replays the winner's stored response.

``get_latest_evaluation`` is the read operation: it returns a stored response
and writes nothing.

Collaborators are injectable (:class:`IntegrationCollaborators`) for tests.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.core.config import get_settings
from app.core.errors import (
    IdempotencyConflictError,
    TitleNotFoundError,
    ValidationFailedError,
)
from app.core.gate import gate_mode
from app.core.service_auth import ServiceCaller
from app.domain import negotiation
from app.domain.verdict_comparison import FinalisedFigures
from app.engines.companion import (
    SNAPSHOT_FINALISED_KEY,
    SNAPSHOT_SCORE_KEY,
    build_bundle,
    merge_companion_inputs,
)
from app.models.title import Title
from app.repositories.integration import (
    IntegrationRequestRepository,
    IntegrationTitleMapRepository,
)
from app.repositories.titles import TitleRepository, TitleVersionRepository
from app.schemas.integration import (
    IntegrationEvaluationRequest,
    IntegrationResponse,
    LinksOut,
    build_integration_response,
)

__all__ = [
    "IntegrationCollaborators",
    "default_collaborators",
    "payload_hash",
    "needs_remodel",
    "modeling_inputs",
    "canonical_modeling_inputs",
    "build_links",
    "submit_evaluation",
    "get_latest_evaluation",
]

SNAPSHOT_INTEGRATION_KEY = "integration"

BundleBuilder = Callable[[uuid.UUID], Awaitable[Any]]
Locker = Callable[[str], Awaitable[None]]


class _ServiceAudit:
    """Audit recorder that writes ``actor_id`` NULL and the service identity.

    Wraps an ``AuditLogService``: every entry carries
    ``{"actor": {"kind": "SERVICE", "service_caller": name}}`` inside
    ``after_value`` (companion R16.6, design Decision 4).
    """

    def __init__(self, inner: Any, caller_name: str) -> None:
        self._inner = inner
        self._actor = {"kind": "SERVICE", "service_caller": caller_name}

    async def record(
        self,
        actor: uuid.UUID | None,
        action: str,
        before: dict[str, Any] | None,
        after: dict[str, Any] | None,
        model_version_id: uuid.UUID | None = None,
        *,
        subject_id: uuid.UUID,
    ) -> Any:
        merged = dict(after) if after else {}
        merged["actor"] = dict(self._actor)
        return await self._inner.record(
            None,
            action,
            before,
            merged,
            model_version_id=model_version_id,
            subject_id=subject_id,
        )


@dataclass
class IntegrationCollaborators:
    """Everything the engine touches besides the session.

    * ``requests`` / ``title_map`` / ``titles`` / ``versions`` / ``rates``:
      repositories.
    * ``guardrails``: object with ``evaluate(title_id)`` (persists the scorecard
      and writes its audit entry through ``audit``).
    * ``audit``: a :class:`_ServiceAudit`-style recorder.
    * ``bundle_builder``: ``await bundle_builder(title_id)`` -> CompanionBundle.
    * ``lock``: ``await lock(key)`` takes the transaction-scoped advisory lock.
    """

    requests: Any
    title_map: Any
    titles: Any
    versions: Any
    rates: Any
    guardrails: Any
    audit: Any
    bundle_builder: BundleBuilder
    lock: Locker


def default_collaborators(session: Any, caller_name: str) -> IntegrationCollaborators:
    """Production collaborators over ``session`` for ``caller_name``."""
    from app.api.deps import get_guardrails_engine, get_input_provider
    from app.engines.audit import AuditLogService
    from app.repositories.exchange_rates import ExchangeRateRepository

    audit = _ServiceAudit(AuditLogService(session), caller_name)
    guardrails = get_guardrails_engine(session, audit, get_input_provider(session))

    async def lock(key: str) -> None:
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": key},
        )

    async def bundle_builder(title_id: uuid.UUID) -> Any:
        return await build_bundle(session, title_id)

    return IntegrationCollaborators(
        requests=IntegrationRequestRepository(session),
        title_map=IntegrationTitleMapRepository(session),
        titles=TitleRepository(session),
        versions=TitleVersionRepository(session),
        rates=ExchangeRateRepository(session),
        guardrails=guardrails,
        audit=audit,
        bundle_builder=bundle_builder,
        lock=lock,
    )


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #


def payload_hash(payload: IntegrationEvaluationRequest) -> str:
    """SHA-256 of the canonical JSON of the validated request."""
    canonical = json.dumps(
        payload.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def build_links(title_id: uuid.UUID, public_base_url: str | None) -> LinksOut:
    """Absolute links to the human routes; both null when no base URL is set."""
    if not public_base_url or not public_base_url.strip():
        return LinksOut()
    base = public_base_url.strip().rstrip("/")
    return LinksOut(
        meeting_pack=f"{base}/api/v1/titles/{title_id}/meeting-pack",
        greenlight_memo=f"{base}/titles/{title_id}",
    )


def _stored(record: Any) -> IntegrationResponse:
    return IntegrationResponse.model_validate(record.response_json)


def _replay(record: Any, digest: str) -> IntegrationResponse:
    if record.payload_hash != digest:
        raise IdempotencyConflictError(
            details={
                "external_id": record.external_id,
                "request_key": record.request_key,
            }
        )
    return _stored(record)


def _viewing_hours(quick: Any, estimate: Callable[[Any], Decimal]) -> Decimal:
    """Normalize the entered viewing hours to hours, or estimate (as quick-evaluate)."""
    if quick.projected_viewing_hours is not None and quick.projected_viewing_hours > 0:
        divisor = {"hours": Decimal(1), "minutes": Decimal(60), "seconds": Decimal(3600)}[
            quick.viewing_hours_unit
        ]
        return quick.projected_viewing_hours / divisor
    return estimate(quick)


async def _rate_date_iso(rates: Any, currency: str) -> str | None:
    """Dated rate for a non-USD cost: today's, else the latest (as quick-evaluate)."""
    if currency == "USD":
        return None
    row = await rates.get_rate(currency, "USD", date.today())
    if row is None:
        row = await rates.get_latest_rate(currency, "USD")
    return row.rate_date.isoformat() if row is not None else None


def _figures_with_score(payload: IntegrationEvaluationRequest) -> FinalisedFigures | None:
    figs = payload.validated_finalised()
    score = payload.programming_total_score
    if score is None:
        return figs
    base = figs if figs is not None else FinalisedFigures()
    return FinalisedFigures(**{**base.__dict__, "programming_total_score": score})


def _target_ceiling(bundle: Any) -> Decimal | None:
    if bundle.finance is None:
        return None
    try:
        return negotiation.target_purchase_ceiling(
            bundle.finance.benchmark.cost_usd, bundle.benchmark.checks
        )
    except (TypeError, ValueError, ArithmeticError):
        return None


# --------------------------------------------------------------------------- #
# Modeling_Inputs comparison (R24)
# --------------------------------------------------------------------------- #

PATH_REMODELED = "REMODELED"
PATH_FIGURES_ONLY = "FIGURES_ONLY"
SNAPSHOT_MODELING_INPUTS_KEY = "modeling_inputs"


def _canonical_value(value: Any) -> Any:
    """Canonical form of one value: numbers become normalized plain-decimal text."""
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (Decimal, int, float)):
        number = value if isinstance(value, Decimal) else Decimal(str(value))
        if not number.is_finite():
            return str(number)
        if number == 0:
            return "0"
        return format(number.normalize(), "f")
    if isinstance(value, (list, tuple)):
        return [_canonical_value(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _canonical_value(v) for k, v in sorted(value.items())}
    return value


def canonical_modeling_inputs(inputs: dict[str, Any]) -> dict[str, Any]:
    """Canonical, ``Decimal``-normalized, JSON-safe copy of Modeling_Inputs.

    ``"128"`` and ``"128.00"`` (and ``Decimal`` / ``int`` equivalents) map to the
    same text, so formatting never produces a false difference. Idempotent.
    """
    return {str(k): _canonical_value(v) for k, v in sorted(inputs.items())}


def modeling_inputs(payload: IntegrationEvaluationRequest) -> dict[str, Any]:
    """Canonical Modeling_Inputs of a submission.

    The title name, asset type, native cost amount and currency, and every
    modeled field shared with Asset Studio (the ``quick_evaluate_payload``
    fields). Finalised figures, the programming score and ``external_id`` are not
    Modeling_Inputs.
    """
    return canonical_modeling_inputs(payload.quick_evaluate_payload())


def needs_remodel(previous_inputs: dict[str, Any] | None, payload_inputs: dict[str, Any]) -> bool:
    """True iff the Modeling_Inputs differ (R24.9). Pure.

    ``previous_inputs`` is what produced the active version; ``None`` (a version
    recorded before ``integration.modeling_inputs`` existed) always differs.
    Both sides are canonicalized, so formatting-only differences are equal.
    """
    if previous_inputs is None:
        return True
    return canonical_modeling_inputs(previous_inputs) != canonical_modeling_inputs(payload_inputs)


def _recorded_modeling_inputs(snapshot: dict[str, Any]) -> dict[str, Any] | None:
    block = snapshot.get(SNAPSHOT_INTEGRATION_KEY)
    if isinstance(block, dict):
        recorded = block.get(SNAPSHOT_MODELING_INPUTS_KEY)
        if isinstance(recorded, dict):
            return recorded
    return None


# --------------------------------------------------------------------------- #
# Submit
# --------------------------------------------------------------------------- #


async def submit_evaluation(
    session: Any,
    caller: ServiceCaller,
    external_id: str,
    request_key: str,
    payload: IntegrationEvaluationRequest,
    *,
    collaborators: IntegrationCollaborators | None = None,
    now: datetime | None = None,
) -> IntegrationResponse:
    """Submit (or replay) an evaluation; one transaction, committed here.

    Raises:
        ValidationFailedError: blank ``request_key`` or ``external_id`` that
            differs from the payload's.
        IdempotencyConflictError: the key was used with a different payload.
    """
    key = (request_key or "").strip()
    if not key:
        raise ValidationFailedError(
            "An Idempotency-Key is required.",
            details={
                "fields": [
                    {
                        "field": "Idempotency-Key",
                        "code": "REQUIRED",
                        "message": "required header",
                    }
                ]
            },
        )
    if external_id != payload.external_id:
        raise ValidationFailedError(
            "external_id in the path and body must match.",
            details={
                "fields": [
                    {
                        "field": "external_id",
                        "code": "MISMATCH",
                        "message": "must equal the path External_ID",
                    }
                ]
            },
        )

    collab = collaborators or default_collaborators(session, caller.name)
    digest = payload_hash(payload)
    current = now or datetime.now(UTC)

    try:
        await collab.lock(f"{caller.name}:{external_id}")
        existing = await collab.requests.get_unexpired(caller.name, external_id, key, now=current)
        if existing is not None:
            replayed = _replay(existing, digest)
            await session.rollback()  # release the lock; nothing was written
            return replayed

        response, record_args = await _create(
            session, collab, caller, external_id, key, digest, payload, current
        )
        try:
            await collab.requests.insert(
                **record_args, response_json=response.model_dump(mode="json")
            )
        except IntegrityError:
            await session.rollback()
            winner = await collab.requests.get_unexpired(caller.name, external_id, key, now=current)
            if winner is None:
                raise
            return _replay(winner, digest)
        await session.commit()
        return response
    except Exception:
        await session.rollback()
        raise


async def _derive_modeled(collab: IntegrationCollaborators, quick: Any) -> dict[str, Any]:
    """Modeled-input snapshot for ``quick``: the first-submission derivation.

    Used by the first submission and by the ``REMODELED`` path, so a re-model
    equals a fresh submission of the same payload (R24.2).
    """
    from app.api.quick_evaluate import _modeled_inputs, usd_rate_for

    rate_date = await _rate_date_iso(collab.rates, quick.native_currency)
    usd_rate = await usd_rate_for(collab.rates, quick.native_currency)
    return _modeled_inputs(quick, rate_date, usd_rate)


async def _create(
    session: Any,
    collab: IntegrationCollaborators,
    caller: ServiceCaller,
    external_id: str,
    key: str,
    digest: str,
    payload: IntegrationEvaluationRequest,
    now: datetime,
) -> tuple[IntegrationResponse, dict[str, Any]]:
    """Map/create the title, append a version, evaluate, bundle and audit."""
    from app.api.quick_evaluate import (
        QuickEvaluateRequest,
        _estimate_viewing_hours,
        usd_rate_for,
    )

    settings = get_settings()
    # An expired record for this key re-opens it; remove it so the unique
    # constraint does not block the new record.
    await collab.requests.delete_expired(now=now)

    mapping = await collab.title_map.get(caller.name, external_id)
    prior_snapshot: dict[str, Any] = {}
    before_version: int | None = None
    title_id: uuid.UUID | None = None
    if mapping is not None:
        title_id = mapping.title_id
        prior = await collab.versions.get_active(title_id)
        if prior is not None:
            prior_snapshot = dict(prior.source_snapshot or {})
            before_version = prior.version_number
    title_created = mapping is None

    quick = QuickEvaluateRequest(**payload.quick_evaluate_payload())
    new_inputs = modeling_inputs(payload)
    previous_inputs = _recorded_modeling_inputs(prior_snapshot)

    # Path: a new title, or a mapped title with no stored snapshot, is modeled
    # from scratch; a later submission re-models only when Modeling_Inputs differ.
    path: str | None = None
    if title_created:
        modeled_supplied = True
    elif not prior_snapshot:
        modeled_supplied = True
        path = PATH_REMODELED
    elif needs_remodel(previous_inputs, new_inputs):
        modeled_supplied = True
        path = PATH_REMODELED
    else:
        modeled_supplied = False
        path = PATH_FIGURES_ONLY

    if modeled_supplied:
        snapshot = await _derive_modeled(collab, quick)
        if title_created:
            usd_rate = await usd_rate_for(collab.rates, quick.native_currency)
            title = Title(
                title_name=quick.title_name,
                asset_type=quick.asset_type,
                acquisition_cost_or_budget=quick.acquisition_cost_or_budget,
                native_currency=quick.native_currency,
                target_territories=quick.target_territories or [],
                genre_tag=quick.genre_tag,
                projected_viewing_hours=_viewing_hours(
                    quick, lambda q: _estimate_viewing_hours(q, usd_rate)
                ),
                is_historical=False,
            )
            await collab.titles.create(title)
            title_id = title.title_id
            await collab.title_map.get_or_create(caller.name, external_id, title_id)
        else:
            # REMODELED: carry forward earlier supplied figures and score unless
            # the payload replaces them (merged below), and refresh the titles row.
            for carried in (SNAPSHOT_FINALISED_KEY, SNAPSHOT_SCORE_KEY):
                if carried in prior_snapshot:
                    snapshot[carried] = prior_snapshot[carried]
            assert title_id is not None
            title_row = await collab.titles.get(title_id)
            if title_row is not None:
                await collab.titles.update(
                    title_row,
                    title_name=quick.title_name,
                    acquisition_cost_or_budget=quick.acquisition_cost_or_budget,
                    native_currency=quick.native_currency,
                    asset_type=quick.asset_type,
                )
    else:
        snapshot = dict(prior_snapshot)

    assert title_id is not None
    figures = _figures_with_score(payload)
    if figures is not None:
        snapshot = merge_companion_inputs(snapshot, figures, now=now)
    snapshot[SNAPSHOT_INTEGRATION_KEY] = {
        "service_caller": caller.name,
        "external_id": external_id,
        "request_key": key,
        SNAPSHOT_MODELING_INPUTS_KEY: new_inputs
        if modeled_supplied
        else (previous_inputs or new_inputs),
    }

    version = await collab.versions.append_version(title_id, snapshot)
    if modeled_supplied:
        await collab.guardrails.evaluate(title_id)
    bundle = await collab.bundle_builder(title_id)

    response = build_integration_response(
        bundle,
        external_id=external_id,
        target_purchase_ceiling_usd=_target_ceiling(bundle),
        links=build_links(title_id, settings.public_base_url),
        gate_mode=gate_mode(),
    )

    stamp = bundle.model_version_stamp
    audit_after: dict[str, Any] = {
        "title_version": version.version_number,
        "external_id": external_id,
        "request_key": key,
        "title_created": title_created,
        "verdict": bundle.benchmark.verdict,
    }
    if path is not None:
        audit_after["path"] = path
        audit_after["modeling_inputs_before"] = previous_inputs
        audit_after["modeling_inputs_after"] = (
            new_inputs if modeled_supplied else (previous_inputs or new_inputs)
        )
    await collab.audit.record(
        None,
        "integration_evaluation",
        {"title_version": before_version},
        audit_after,
        model_version_id=stamp,
        subject_id=title_id,
    )
    if figures is not None:
        await collab.audit.record(
            None,
            "companion_inputs",
            {
                "title_version": before_version,
                SNAPSHOT_FINALISED_KEY: prior_snapshot.get(SNAPSHOT_FINALISED_KEY),
                SNAPSHOT_SCORE_KEY: prior_snapshot.get(SNAPSHOT_SCORE_KEY),
            },
            {
                "title_version": version.version_number,
                SNAPSHOT_FINALISED_KEY: snapshot.get(SNAPSHOT_FINALISED_KEY),
                SNAPSHOT_SCORE_KEY: snapshot.get(SNAPSHOT_SCORE_KEY),
            },
            model_version_id=stamp,
            subject_id=title_id,
        )
    record_args = {
        "service_caller": caller.name,
        "external_id": external_id,
        "request_key": key,
        "payload_hash": digest,
        "expires_at": now + timedelta(days=settings.idempotency_retention_days),
        "title_id": title_id,
        "title_version_id": version.title_version_id,
    }
    return response, record_args


# --------------------------------------------------------------------------- #
# Read
# --------------------------------------------------------------------------- #


async def get_latest_evaluation(
    session: Any,
    caller: ServiceCaller,
    external_id: str,
    *,
    title_version: int | uuid.UUID | None = None,
    collaborators: IntegrationCollaborators | None = None,
) -> IntegrationResponse:
    """Return the latest stored response (or the one for ``title_version``).

    ``title_version`` is a version number or a ``title_version_id``. Creates and
    writes nothing.

    Raises:
        TitleNotFoundError: no stored evaluation for the External_ID (or version).
    """
    collab = collaborators or default_collaborators(session, caller.name)
    version_id: uuid.UUID | None = None
    if isinstance(title_version, uuid.UUID):
        version_id = title_version
    elif title_version is not None:
        mapping = await collab.title_map.get(caller.name, external_id)
        if mapping is not None:
            for row in await collab.versions.list_for_title(mapping.title_id):
                if row.version_number == title_version:
                    version_id = row.title_version_id
                    break
        if version_id is None:
            raise TitleNotFoundError(
                f"No evaluation for External_ID {external_id!r} at version {title_version}.",
                details={"external_id": external_id, "title_version": title_version},
            )
    record = await collab.requests.get_latest(caller.name, external_id, title_version_id=version_id)
    if record is None:
        raise TitleNotFoundError(
            f"No evaluation exists for External_ID {external_id!r}.",
            details={"external_id": external_id},
        )
    return _stored(record)
