"""Integration_API routes (service credential only, companion R15-R17).

Two operations under ``/api/v1/integration/v1``:

* ``POST /titles/{external_id}/evaluations`` submits (or idempotently replays)
  an evaluation. ``Idempotency-Key`` is required.
* ``GET /titles/{external_id}/evaluation`` returns the latest stored evaluation,
  or the one for ``title_version`` (a version number or a title version id).

Both depend on :data:`ServiceCallerDep`, which authenticates the
``X-Service-Credential`` header and applies the per-caller rate limiter, so the
handlers hold no auth or limiting logic. Request validation failures render as
the standard ``VALIDATION_FAILED`` envelope with field-level ``details.fields``.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Coroutine
from typing import Annotated, Any

from fastapi import APIRouter, Header, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import ValidationError

from app.api.deps import ServiceCallerDep, SessionDep
from app.core.errors import ErrorEnvelope, ValidationFailedError
from app.engines.integration import get_latest_evaluation, submit_evaluation
from app.schemas.integration import (
    IntegrationEvaluationRequest,
    IntegrationResponse,
    field_errors,
)

_IDEMPOTENCY_HEADER = "Idempotency-Key"


def _fields_error(fields: list[dict[str, str]]) -> ValidationFailedError:
    return ValidationFailedError("The request failed validation.", details={"fields": fields})


class _IntegrationRoute(APIRoute):
    """Render request-shape failures as field-level ``VALIDATION_FAILED``."""

    def get_route_handler(
        self,
    ) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        original = super().get_route_handler()

        async def handler(request: Request) -> Response:
            try:
                return await original(request)
            except RequestValidationError as exc:
                raise await _to_field_error(request, exc) from exc

        return handler


async def _to_field_error(request: Request, exc: RequestValidationError) -> ValidationFailedError:
    fields: list[dict[str, str]] = []
    body_failed = False
    for err in exc.errors():
        loc = tuple(err.get("loc", ()))
        if loc and loc[0] == "body":
            body_failed = True
        elif loc and loc[0] == "header":
            name = _IDEMPOTENCY_HEADER if loc[-1] == "idempotency_key" else str(loc[-1])
            fields.append(
                {
                    "field": name,
                    "code": "REQUIRED" if err.get("type") == "missing" else "INVALID",
                    "message": str(err.get("msg", "invalid header")),
                }
            )
        else:
            fields.append(
                {
                    "field": ".".join(str(p) for p in loc[1:]) or str(loc[0] if loc else ""),
                    "code": str(err.get("type", "invalid")).upper(),
                    "message": str(err.get("msg", "invalid")),
                }
            )
    if body_failed:
        raw = await request.body()
        try:
            IntegrationEvaluationRequest.model_validate(json.loads(raw))
        except json.JSONDecodeError:
            fields.append(
                {"field": "body", "code": "JSON_INVALID", "message": "body is not valid JSON"}
            )
        except ValidationError as verr:
            fields.extend(e.model_dump() for e in field_errors(verr))
        else:  # pragma: no cover - FastAPI rejected what the model accepts
            fields.append({"field": "body", "code": "INVALID", "message": "invalid request body"})
    return _fields_error(fields)


router = APIRouter(
    prefix="/integration/v1",
    tags=["integration"],
    route_class=_IntegrationRoute,
)

_ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    401: {
        "model": ErrorEnvelope,
        "description": "Missing, invalid or expired service credential.",
    },
    422: {"model": ErrorEnvelope, "description": "VALIDATION_FAILED; see details.fields."},
    429: {"model": ErrorEnvelope, "description": "RATE_LIMITED; see the Retry-After header."},
}


@router.post(
    "/titles/{external_id}/evaluations",
    response_model=IntegrationResponse,
    summary="Submit (or replay) a title evaluation.",
    responses={
        **_ERROR_RESPONSES,
        409: {
            "model": ErrorEnvelope,
            "description": "IDEMPOTENCY_CONFLICT: the key was used with a different payload.",
        },
    },
)
async def submit(
    external_id: str,
    payload: IntegrationEvaluationRequest,
    caller: ServiceCallerDep,
    session: SessionDep,
    idempotency_key: Annotated[
        str,
        Header(alias=_IDEMPOTENCY_HEADER, description="Unique key for this submission."),
    ],
) -> IntegrationResponse:
    """Evaluate a title; replaying the same key and payload returns the stored response."""
    return await submit_evaluation(session, caller, external_id, idempotency_key, payload)


@router.get(
    "/titles/{external_id}/evaluation",
    response_model=IntegrationResponse,
    summary="Latest stored evaluation for an External_ID.",
    responses={
        **_ERROR_RESPONSES,
        404: {"model": ErrorEnvelope, "description": "No evaluation for the External_ID."},
    },
)
async def get_latest(
    external_id: str,
    caller: ServiceCallerDep,
    session: SessionDep,
    title_version: Annotated[
        str | None,
        Query(description="A version number or a title version id."),
    ] = None,
) -> IntegrationResponse:
    """Return the latest stored evaluation (read-only, nothing is written)."""
    version: int | uuid.UUID | None = None
    token = (title_version or "").strip()
    if token:
        if token.isdigit():
            version = int(token)
        else:
            try:
                version = uuid.UUID(token)
            except ValueError as exc:
                raise _fields_error(
                    [
                        {
                            "field": "title_version",
                            "code": "INVALID",
                            "message": "must be a version number or a title version id",
                        }
                    ]
                ) from exc
    return await get_latest_evaluation(session, caller, external_id, title_version=version)
