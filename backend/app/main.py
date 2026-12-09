"""ASGI application factory for the CineROI AI backend.

Builds and configures the FastAPI application. Heavy wiring (routers, auth
middleware, DB session lifecycle, task queue) is added in later tasks; this
factory establishes the bootable shell with configuration, logging, and a
health endpoint.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.api import get_core_router
from app.api.support_routers import register_support_routers
from app.core.config import Settings, get_settings
from app.core.errors import register_exception_handlers
from app.core.gate import gate_mode
from app.core.logging import configure_logging, get_logger
from app.domain.companion_config import resolve_companion_config

#: Seconds to wait for the startup database check before treating the DB as unreachable.
STARTUP_DB_TIMEOUT_SECONDS = 2.0


async def _fetch_active_guardrail_params() -> dict[str, Any] | None:
    """Read the active model version's ``guardrail_params`` (opens its own session)."""
    # A throwaway engine keeps the shared pool from being bound to the startup
    # event loop (tests and servers may run the lifespan on a different loop).
    from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

    from app.repositories.model_versions import ModelVersionRepository

    engine = create_async_engine(
        get_settings().database_url,
        connect_args={"connect_timeout": max(1, int(STARTUP_DB_TIMEOUT_SECONDS))},
    )
    try:
        async with AsyncSession(engine) as session:
            active = await ModelVersionRepository(session).get_active()
            return None if active is None else dict(active.guardrail_params or {})
    finally:
        await engine.dispose()


async def validate_companion_startup_config(
    fetch_params: Callable[[], Awaitable[dict[str, Any] | None]] | None = None,
    *,
    timeout: float = STARTUP_DB_TIMEOUT_SECONDS,
) -> None:
    """Validate companion configuration at startup (R5.5, R6.4, R7.8, R8.7).

    * In-code defaults and Gate_Mode are always validated; a bad value raises.
    * The active ``companion`` block is validated when the DB answers within
      ``timeout``. An invalid block raises :class:`CompanionConfigError`, so the
      process refuses to start.
    * An unreachable DB logs a warning and returns; validation then happens on
      every resolve, failing closed.
    """
    log = get_logger("startup")
    # Defaults must parse and round-trip; Gate_Mode must be valid.
    resolve_companion_config(None)
    gate_mode()

    fetch = fetch_params or _fetch_active_guardrail_params
    try:
        params = await asyncio.wait_for(fetch(), timeout=timeout)
    except Exception as exc:  # DB unreachable / unconfigured / timed out
        log.warning("companion_config_startup_check_skipped", reason=type(exc).__name__)
        return
    # Raises CompanionConfigError on an invalid block (never falls back to defaults).
    resolved = resolve_companion_config(params)
    log.info("companion_config_validated", source=resolved.source)


def validate_deck_template_startup(path: str | None = None) -> None:
    """Validate the configured Deck_Template (R10.4).

    Raises :class:`TemplateValidationError` naming the first missing required
    section, which stops the process at startup.
    """
    from app.engines.meeting_pack import load_template, validate_template

    template_path = path if path is not None else get_settings().deck_template_path
    validate_template(load_template(template_path))


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Application startup/shutdown lifecycle hook."""
    log = get_logger("lifespan")
    await validate_companion_startup_config()
    validate_deck_template_startup()
    log.info("startup", app=app.title)
    yield
    log.info("shutdown", app=app.title)


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure a FastAPI application instance.

    Args:
        settings: Optional settings override (useful for tests). Defaults to the
            cached application settings.

    Returns:
        A configured :class:`FastAPI` app.
    """
    configure_logging()
    settings = settings or get_settings()

    # Fail fast: never boot a production process with insecure dev defaults.
    safety_errors = settings.production_safety_errors()
    if safety_errors:
        log = get_logger("startup")
        for problem in safety_errors:
            log.error("insecure_production_config", problem=problem)
        raise RuntimeError(
            "Refusing to start in production with insecure configuration: "
            + "; ".join(safety_errors)
        )

    app = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        debug=settings.debug,
        openapi_url=f"{settings.api_v1_prefix}/openapi.json",
        lifespan=lifespan,
    )

    # Shared error-envelope handlers: every AppError, request-validation error,
    # and uncaught exception renders the canonical {error_code, message, details}
    # envelope (task 6.2). Registered here so the core routers (task 16.1) and the
    # supporting routers (task 16.2) share one error contract.
    # Host-header allowlist: rejects requests with an unexpected Host (defense
    # against host-header injection). "*" (dev default) accepts any host.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.trusted_hosts)

    # CORS: a browser frontend on a different origin can only call the API when
    # its origin is allow-listed. Empty list (dev default) = same-origin only.
    if settings.cors_allow_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_allow_origins,
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )

    register_exception_handlers(app)

    # Core API routers (task 16.1): titles ingestion, valuation, backtest audit,
    # and market telemetry, mounted under the configured /api/v1 prefix.
    app.include_router(get_core_router(), prefix=settings.api_v1_prefix)

    # Supporting routers (task 16.2): jobs, auth, decisions (override / approve /
    # reject / finalization), model-version catalog + calibration apply, audit
    # lineage, and title versions under the API prefix, plus the expanded
    # /health probe (DB / queue / telemetry status) at the app root (R29.4).
    register_support_routers(app, prefix=settings.api_v1_prefix)

    return app


app = create_app()
