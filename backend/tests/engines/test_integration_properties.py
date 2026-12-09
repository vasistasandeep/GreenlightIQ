"""Property 31: idempotent submissions and rejected conflicting key reuse (task 5.8).

Runs against the in-memory doubles of ``test_integration_engine``.
"""

from __future__ import annotations

from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app.core.errors import IdempotencyConflictError
from tests.engines.test_integration_engine import Rig, _payload, _settings  # noqa: F401

_costs = st.integers(min_value=1000, max_value=9_000_000).map(str)
_names = st.sampled_from(["Moonrise", "Dusk", "Atlas"])
_types = st.sampled_from(["ORIGINAL_FILM", "LICENSED_LIBRARY"])
_scores = st.sampled_from([None, "40", "70.5"])
_keys = st.text(alphabet="abcdefgh0123456789-", min_size=1, max_size=16)


@st.composite
def _payload_fields(draw: st.DrawFn) -> dict[str, Any]:
    data: dict[str, Any] = {
        "cost": draw(_costs),
        "title_name": draw(_names),
        "asset_type": draw(_types),
    }
    score = draw(_scores)
    if score is not None:
        data["programming_total_score"] = score
    return data


def _counts(rig: Rig) -> tuple[int, int, int, int]:
    return (
        len(rig.titles.created),
        len(rig.versions.rows),
        len(rig.inner_audit.entries),
        len(rig.requests.rows),
    )


# Feature: greenlighting-decision-companion, Property 31: Submissions are idempotent
# and conflicting reuse is rejected
# **Validates: Requirements 17.2, 17.3, 17.7**
@settings(max_examples=100, deadline=None)
@given(fields=_payload_fields(), other=_payload_fields(), key=_keys, n=st.integers(1, 5))
def test_property_31_idempotent_and_conflicting_reuse_rejected(
    fields: dict[str, Any], other: dict[str, Any], key: str, n: int
) -> None:
    rig = Rig()
    first = rig.submit(key, _payload(**fields))
    baseline = _counts(rig)
    writes = list(rig.log.writes)

    for _ in range(n - 1):
        assert rig.submit(key, _payload(**fields)) == first
    assert _counts(rig) == baseline
    assert rig.log.writes == writes
    assert rig.log.count("evaluate") == 1

    if _payload(**other).model_dump() != _payload(**fields).model_dump():
        with pytest.raises(IdempotencyConflictError) as exc:
            rig.submit(key, _payload(**other))
        assert exc.value.status_code == 409
        assert exc.value.error_code == "IDEMPOTENCY_CONFLICT"
        assert _counts(rig) == baseline
        assert rig.log.writes == writes
