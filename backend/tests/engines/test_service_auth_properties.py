"""Property tests for service credential verification (task 5.3, R16.3, R16.4)."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

import jwt
import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from app.core.security import SERVICE_CLAIM, SERVICE_NAME_CLAIM, AuthError
from app.core.service_auth import ServiceCaller, SignedServiceCredentialVerifier

EPOCH = int(datetime(2025, 1, 1, tzinfo=timezone.utc).timestamp())
MAX_DAYS = 30
MAX_SECONDS = MAX_DAYS * 86400
B64 = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"

VARIANTS = [
    "valid",
    "missing",
    "blank",
    "bad_signature",
    "tampered_flip",
    "truncated",
    "no_exp",
    "no_iat",
    "no_svc",
    "no_name",
    "lifetime_too_long",
    "expired",
    "revoked",
    "not_allow_listed",
    "empty_allow_list",
]

names = st.text(
    alphabet=st.characters(min_codepoint=33, max_codepoint=126), min_size=1, max_size=20
)
secrets_ = st.text(alphabet=B64, min_size=32, max_size=48)
others = st.lists(names, max_size=4)


def _mint(claims: dict, secret: str) -> str:
    return jwt.encode(claims, secret, algorithm="HS256")


@settings(
    max_examples=200,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
@given(
    variant=st.sampled_from(VARIANTS),
    name=names,
    secret=secrets_,
    wrong=secrets_,
    extra_allowed=others,
    extra_revoked=others,
    iat=st.integers(EPOCH, EPOCH + 10_000_000),
    lifetime=st.one_of(
        st.integers(1, MAX_SECONDS),
        st.sampled_from([1, MAX_SECONDS - 1, MAX_SECONDS]),
    ),
    now_offset=st.one_of(st.integers(-1000, 1000), st.sampled_from([0, 1, -1])),
    flip=st.sampled_from(list(B64)),
    cut=st.integers(1, 20),
)
def test_credential_verification_rejects_every_invalid_variant(
    caplog: pytest.LogCaptureFixture,
    variant, name, secret, wrong, extra_allowed, extra_revoked, iat, lifetime,
    now_offset, flip, cut,
) -> None:
    # Feature: greenlighting-decision-companion, Property 30: Credential verification
    # rejects every invalid variant
    # **Validates: Requirements 16.3, 16.4**
    exp = iat + lifetime
    # Clock strictly before exp (valid) unless the variant is "expired".
    now = exp - 1 - abs(now_offset) % lifetime
    if variant == "expired":
        # Includes the exp == now boundary (offset 0) and times past it.
        now = exp + max(now_offset, 0)
    if variant == "lifetime_too_long":
        exp = iat + MAX_SECONDS + 1 + abs(now_offset)
        now = iat

    claims: dict = {
        "iat": iat, "exp": exp, SERVICE_CLAIM: True, SERVICE_NAME_CLAIM: name,
    }
    drop = {"no_exp": "exp", "no_iat": "iat", "no_svc": SERVICE_CLAIM,
            "no_name": SERVICE_NAME_CLAIM}
    if variant in drop:
        del claims[drop[variant]]

    others_allowed = [c for c in extra_allowed if c != name]
    allowed = [name, *others_allowed]
    revoked = [c for c in extra_revoked if c != name]
    sign_secret = wrong if (variant == "bad_signature" and wrong != secret) else secret
    if variant == "bad_signature" and wrong == secret:
        sign_secret = secret + "x"
    token: str | None = _mint(claims, sign_secret)

    expect: str | None = None  # None = accept, else error kind
    if variant == "missing":
        token = None
        expect = "unauth"
    elif variant == "blank":
        token = " \t"
        expect = "unauth"
    elif variant == "tampered_flip":
        head, payload, sig = token.split(".")
        new = flip if flip != sig[0] else B64[(B64.index(flip) + 1) % len(B64)]
        token = f"{head}.{payload}.{new}{sig[1:]}"
        expect = "unauth"
    elif variant == "truncated":
        token = token[: -min(cut, len(token) - 1)]
        expect = "unauth"
    elif variant in ("bad_signature", "no_exp", "no_iat", "no_svc", "no_name",
                     "lifetime_too_long"):
        expect = "unauth"
    elif variant == "expired":
        expect = "expired"
    elif variant == "revoked":
        revoked.append(name)
        expect = "expired"
    elif variant == "not_allow_listed":
        allowed = others_allowed
        expect = "unauth"
    elif variant == "empty_allow_list":
        allowed = []
        expect = "unauth"

    verifier = SignedServiceCredentialVerifier(
        secret=secret,
        max_lifetime=timedelta(days=MAX_DAYS),
        allowed_callers=allowed,
        revoked_callers=revoked,
        clock=lambda: datetime.fromtimestamp(now, tz=timezone.utc),
    )
    caplog.clear()
    with caplog.at_level(logging.DEBUG):
        if expect is None:
            caller = verifier.verify(token)
            assert isinstance(caller, ServiceCaller)
            assert caller.name == name
            assert caller.expires_at == datetime.fromtimestamp(exp, tz=timezone.utc)
            assert caller.issued_at == datetime.fromtimestamp(iat, tz=timezone.utc)
        else:
            with pytest.raises(AuthError) as err:
                verifier.verify(token)
            # revoked_or_expired maps to 401 CREDENTIAL_EXPIRED, else 401 UNAUTHENTICATED.
            assert err.value.revoked_or_expired is (expect == "expired")
    text = caplog.text + repr(verifier)
    if token and token.strip():
        assert token.strip() not in text
    assert secret not in text


@settings(max_examples=100, deadline=None)
@given(
    name=names,
    secret=secrets_,
    iat=st.integers(EPOCH, EPOCH + 10_000_000),
    max_days=st.integers(1, 90),
    over=st.integers(0, 1),
)
def test_lifetime_boundary_inclusive_and_exp_equals_now_expired(
    name: str, secret: str, iat: int, max_days: int, over: int
) -> None:
    # Feature: greenlighting-decision-companion, Property 30: Credential verification
    # rejects every invalid variant
    # **Validates: Requirements 16.3, 16.4**
    exp = iat + max_days * 86400 + over
    token = _mint(
        {"iat": iat, "exp": exp, SERVICE_CLAIM: True, SERVICE_NAME_CLAIM: name}, secret
    )

    def make(now: int) -> SignedServiceCredentialVerifier:
        return SignedServiceCredentialVerifier(
            secret=secret,
            max_lifetime=timedelta(days=max_days),
            allowed_callers=[name],
            clock=lambda: datetime.fromtimestamp(now, tz=timezone.utc),
        )

    if over:
        with pytest.raises(AuthError) as err:
            make(iat).verify(token)
        assert not err.value.revoked_or_expired
    else:
        assert make(exp - 1).verify(token).name == name
        with pytest.raises(AuthError) as err:
            make(exp).verify(token)
        assert err.value.revoked_or_expired
