"""Service-to-service authentication for the Integration_API (companion R16).

A :class:`ServiceCredentialVerifier` turns an ``X-Service-Credential`` value
into a :class:`ServiceCaller` or raises :class:`~app.core.security.AuthError`
(mapped to ``401`` by the API layer). The shipped implementation,
:class:`SignedServiceCredentialVerifier`, verifies a signed JWT minted by
:func:`app.core.security.encode_service_credential` and enforces:

* signature, service marker and caller name claims;
* a mandatory ``exp`` (checked against an injectable clock) and ``iat``;
* a maximum lifetime (``exp - iat``) of ``service_credential_max_days``;
* the caller is on the allow-list (an empty list allows nobody);
* the caller is not on the revocation list.

The verifier is pure apart from the injected clock, so it is directly testable.
A different verifier (e.g. OAuth2/JWKS) can replace it behind the Protocol.

Neither the credential nor the signing secret is ever logged; failures log only
a reason code.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Collection
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Protocol, runtime_checkable

import jwt

from app.core.config import Settings, get_settings
from app.core.security import (
    SERVICE_CLAIM,
    SERVICE_NAME_CLAIM,
    AuthError,
)

__all__ = [
    "ServiceCaller",
    "ServiceCredentialVerifier",
    "SignedServiceCredentialVerifier",
    "build_service_verifier",
]

logger = logging.getLogger("cineroi.service_auth")

Clock = Callable[[], datetime]


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class ServiceCaller:
    """An authenticated service caller (no ``users`` row; never a human actor)."""

    name: str
    issued_at: datetime
    expires_at: datetime


@runtime_checkable
class ServiceCredentialVerifier(Protocol):
    """Verifies a presented service credential."""

    def verify(self, credential: str | None) -> ServiceCaller:
        """Return the caller, or raise :class:`AuthError` when not acceptable."""
        ...


class SignedServiceCredentialVerifier:
    """Verifier for HMAC-signed JWT service credentials (R16.2, R16.3, R16.4)."""

    def __init__(
        self,
        *,
        secret: str,
        algorithm: str = "HS256",
        max_lifetime: timedelta = timedelta(days=90),
        allowed_callers: Collection[str] = (),
        revoked_callers: Collection[str] = (),
        clock: Clock = _utcnow,
    ) -> None:
        if not secret:
            raise ValueError("A service credential signing secret is required.")
        self._secret = secret
        self._algorithm = algorithm
        self._max_lifetime = max_lifetime
        self._allowed = frozenset(allowed_callers)
        self._revoked = frozenset(revoked_callers)
        self._clock = clock

    def __repr__(self) -> str:  # never expose the secret
        return "SignedServiceCredentialVerifier(...)"

    def _reject(self, reason: str, message: str, *, expired: bool = False) -> AuthError:
        # Log only a reason code: never the credential, secret or claims.
        logger.warning("service credential rejected: %s", reason)
        return AuthError(message, revoked_or_expired=expired)

    def verify(self, credential: str | None) -> ServiceCaller:
        if not credential or not credential.strip():
            raise self._reject("missing", "Missing service credential.")
        try:
            claims = jwt.decode(
                credential.strip(),
                self._secret,
                algorithms=[self._algorithm],
                # exp is enforced below against the injected clock.
                options={"verify_exp": False, "verify_iat": False},
            )
        except jwt.PyJWTError:
            raise self._reject("invalid", "Invalid service credential.") from None

        if not claims.get(SERVICE_CLAIM):
            raise self._reject("not_service", "Invalid service credential.")
        name = claims.get(SERVICE_NAME_CLAIM)
        if not isinstance(name, str) or not name:
            raise self._reject("no_name", "Invalid service credential.")
        exp, iat = claims.get("exp"), claims.get("iat")
        if (
            isinstance(exp, bool)
            or isinstance(iat, bool)
            or not isinstance(exp, (int, float))
            or not isinstance(iat, (int, float))
        ):
            raise self._reject("missing_exp_or_iat", "Invalid service credential.")

        issued_at = datetime.fromtimestamp(iat, tz=timezone.utc)
        expires_at = datetime.fromtimestamp(exp, tz=timezone.utc)
        now = self._clock()
        if expires_at - issued_at > self._max_lifetime:
            raise self._reject("lifetime_too_long", "Invalid service credential.")
        if now >= expires_at:
            raise self._reject(
                "expired", "Service credential has expired.", expired=True
            )
        if name not in self._allowed:
            raise self._reject("not_allow_listed", "Invalid service credential.")
        if name in self._revoked:
            raise self._reject(
                "revoked", "Service credential has been revoked.", expired=True
            )
        return ServiceCaller(name=name, issued_at=issued_at, expires_at=expires_at)


def build_service_verifier(
    settings: Settings | None = None, *, clock: Clock = _utcnow
) -> SignedServiceCredentialVerifier:
    """Build the verifier from settings (secret falls back to ``secret_key`` in dev).

    Production startup refuses an unset or session-equal secret
    (``Settings.production_safety_errors``), so the fallback is dev-only.
    """
    s = settings or get_settings()
    return SignedServiceCredentialVerifier(
        secret=s.service_credential_secret or s.secret_key,
        algorithm=s.access_token_algorithm,
        max_lifetime=timedelta(days=s.service_credential_max_days),
        allowed_callers=s.integration_allowed_callers,
        revoked_callers=s.integration_revoked_callers,
        clock=clock,
    )
