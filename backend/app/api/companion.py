"""Greenlighting Decision Companion routes (human, SSO session).

* ``GET /titles/{id}/companion`` returns the read-only companion bundle
  (benchmark, finance, category, routing preview and, only when finalised figures
  exist, the verdict comparison). It performs no writes. An optional
  ``title_version`` query (a version number or a ``title_version_id``) recomputes
  the bundle from that stored version's snapshot (R18.6).
* ``POST /titles/{id}/companion/inputs`` records Finalised_Figures and/or a
  Programming Total Score in a NEW title version (R4.10), kept under the
  ``finalised_figures`` and ``programming_total_score`` snapshot keys that the
  benchmark input provider ignores, validates BEFORE any write (R4.12), appends
  an audit entry with before/after values and the model stamp (R18.2), and
  returns the bundle.

* ``GET /titles/{id}/meeting-pack`` renders the Meeting_Pack PPTX from the same
  bundle and appends a ``meeting_pack_generated`` audit entry (R9.1, R9.8, R9.9).

Neither route changes a verdict, ``recommendation_status`` or deal stage; the
finalised verdict is a derived comparison only (R4.6).
"""

from __future__ import annotations

import dataclasses
import re
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import Enum
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Response

from app.api.deps import (
    AuditServiceDep,
    CurrentUser,
    SessionDep,
    require_operation,
)
from app.core.config import get_settings
from app.core.errors import TitleNotFoundError, ValidationFailedError, ValuationNotCompletedError
from app.domain.verdict_comparison import validate_finalised_figures
from app.engines.companion import (
    GUARDRAIL_FIGURE_FIELDS,
    SNAPSHOT_FINALISED_KEY,
    SNAPSHOT_SCORE_KEY,
    build_bundle,
    merge_companion_inputs,
)
from app.engines.integration import _target_ceiling
from app.engines.meeting_pack import assemble_deck_model, load_template, render_deck
from app.engines.rbac import Operation
from app.models.title_version import TitleVersion
from app.repositories.titles import TitleRepository, TitleVersionRepository

router = APIRouter(prefix="/titles", tags=["companion"])

_GUARDRAIL_FIGURE_FIELDS = GUARDRAIL_FIGURE_FIELDS


def to_json(value: Any) -> Any:
    """Recursively render a bundle value as JSON-safe data (money as strings)."""
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, bool) or value is None or isinstance(value, (str, int)):
        return value
    if isinstance(value, float):
        return str(value)
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Enum):
        return to_json(value.value)
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {f.name: to_json(getattr(value, f.name)) for f in dataclasses.fields(value)}
    if isinstance(value, dict):
        return {str(k): to_json(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [to_json(v) for v in value]
    return str(value)


async def _resolve_version_id(
    versions: TitleVersionRepository, title_id: uuid.UUID, raw: str | None
) -> uuid.UUID | None:
    """Map the ``title_version`` query (version number or id) to a version id."""
    if raw is None or raw == "":
        return None
    token = raw.strip()
    if token.isdigit():
        number = int(token)
        for row in await versions.list_for_title(title_id):
            if row.version_number == number:
                return row.title_version_id
        raise TitleNotFoundError(
            f"Title {title_id} has no version {number}.",
            details={"title_id": str(title_id), "title_version": number},
        )
    try:
        return uuid.UUID(token)
    except ValueError as exc:
        raise ValidationFailedError(
            "title_version must be a version number or a title version id.",
            details={
                "fields": [
                    {"field": "title_version", "code": "INVALID", "message": "invalid"}
                ]
            },
        ) from exc


async def _require_title(session: Any, title_id: uuid.UUID) -> None:
    if await TitleRepository(session).get(title_id) is None:
        raise TitleNotFoundError(
            f"Title {title_id} was not found.", details={"title_id": str(title_id)}
        )


@router.get(
    "/{title_id}/companion",
    dependencies=[Depends(require_operation(Operation.VALUATION))],
    summary="Companion bundle: benchmark, finance, category, routing, comparison.",
)
async def get_companion(
    title_id: uuid.UUID,
    session: SessionDep,
    title_version: Annotated[str | None, Query()] = None,
) -> dict[str, Any]:
    """Return the read-only companion bundle (no writes, R4.6, R18.6)."""
    await _require_title(session, title_id)
    version_id = await _resolve_version_id(
        TitleVersionRepository(session), title_id, title_version
    )
    bundle = await build_bundle(session, title_id, title_version_id=version_id)
    return to_json(bundle.to_dict())


@router.post(
    "/{title_id}/companion/inputs",
    dependencies=[Depends(require_operation(Operation.OVERRIDE))],
    summary="Record finalised figures and/or a Programming Total Score (new version).",
)
async def post_companion_inputs(
    title_id: uuid.UUID,
    body: dict[str, Any],
    session: SessionDep,
    actor: CurrentUser,
    audit: AuditServiceDep,
) -> dict[str, Any]:
    """Validate, append a new title version, audit, and return the bundle."""
    # Validate BEFORE any write (R4.12): a failure persists nothing.
    figures, errors = validate_finalised_figures(body)
    if errors:
        raise ValidationFailedError(
            "Finalised figures failed validation.",
            details={
                "fields": [
                    {"field": e.field, "code": e.code, "message": e.message} for e in errors
                ]
            },
        )
    if figures.is_empty():
        raise ValidationFailedError(
            "Supply at least one finalised figure or a programming_total_score.",
            details={
                "fields": [
                    {
                        "field": name,
                        "code": "REQUIRED",
                        "message": "at least one figure is required",
                    }
                    for name in (*_GUARDRAIL_FIGURE_FIELDS, SNAPSHOT_SCORE_KEY)
                ]
            },
        )

    await _require_title(session, title_id)
    versions = TitleVersionRepository(session)
    prior = await versions.get_active(title_id)
    prior_snapshot: dict[str, Any] = (
        dict(prior.source_snapshot) if prior is not None and prior.source_snapshot else {}
    )

    # Copy the active snapshot forward unchanged and add the separate keys.
    snapshot = merge_companion_inputs(prior_snapshot, figures)

    version: TitleVersion = await versions.append_version(title_id, snapshot)
    bundle = await build_bundle(session, title_id)

    await audit.record(
        actor=actor.user_id,
        action="companion_inputs",
        before={
            "title_version": prior.version_number if prior is not None else None,
            SNAPSHOT_FINALISED_KEY: prior_snapshot.get(SNAPSHOT_FINALISED_KEY),
            SNAPSHOT_SCORE_KEY: prior_snapshot.get(SNAPSHOT_SCORE_KEY),
        },
        after={
            "title_version": version.version_number,
            SNAPSHOT_FINALISED_KEY: snapshot.get(SNAPSHOT_FINALISED_KEY),
            SNAPSHOT_SCORE_KEY: snapshot.get(SNAPSHOT_SCORE_KEY),
        },
        model_version_id=bundle.model_version_stamp,
        subject_id=title_id,
    )
    await session.commit()
    return to_json(bundle.to_dict())


_PPTX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.presentationml.presentation"


def _safe_filename(title_name: str, title_id: uuid.UUID) -> str:
    """ASCII-only, header-safe attachment filename."""
    slug = re.sub(r"[^A-Za-z0-9]+", "-", title_name).strip("-")[:60] or str(title_id)
    return f"meeting-pack-{slug}.pptx"


@router.get(
    "/{title_id}/meeting-pack",
    dependencies=[Depends(require_operation(Operation.VALUATION))],
    summary="Download the Meeting_Pack PPTX for a title.",
)
async def get_meeting_pack(
    title_id: uuid.UUID,
    session: SessionDep,
    actor: CurrentUser,
    audit: AuditServiceDep,
) -> Response:
    """Render the deck from the companion bundle and audit the generation (R9)."""
    title = await TitleRepository(session).get(title_id)
    if title is None:
        raise TitleNotFoundError(
            f"Title {title_id} was not found.", details={"title_id": str(title_id)}
        )
    versions = TitleVersionRepository(session)
    active = await versions.get_active(title_id)
    if active is None:
        raise ValuationNotCompletedError(
            f"Title {title_id} has no completed valuation; no Meeting_Pack was generated.",
            details={"title_id": str(title_id)},
        )

    bundle = await build_bundle(session, title_id)
    if bundle.finance is None:
        raise ValuationNotCompletedError(
            f"Title {title_id} has no completed valuation; no Meeting_Pack was generated.",
            details={"title_id": str(title_id)},
        )

    generated_at = datetime.now(UTC)
    version_row = await versions.get(bundle.title_version["title_version_id"])
    version_at = getattr(version_row, "created_at", None) or generated_at
    title_name = getattr(title, "title_name", None) or str(title_id)

    model = assemble_deck_model(
        bundle,
        title_name,
        title_version_at=version_at,
        generated_at=generated_at,
        target_ceiling=_target_ceiling(bundle),
    )
    template = load_template(get_settings().deck_template_path)
    content = render_deck(model, template)

    await audit.record(
        actor=actor.user_id,
        action="meeting_pack_generated",
        before=None,
        after={
            "title_id": str(title_id),
            "title_version": bundle.title_version.get("version_number"),
            "title_version_id": to_json(bundle.title_version.get("title_version_id")),
            "model_version_stamp": str(bundle.model_version_stamp),
        },
        model_version_id=bundle.model_version_stamp,
        subject_id=title_id,
    )
    await session.commit()
    return Response(
        content=content,
        media_type=_PPTX_MEDIA_TYPE,
        headers={
            "Content-Disposition": f'attachment; filename="{_safe_filename(title_name, title_id)}"'
        },
    )


__all__ = ["router", "to_json"]
