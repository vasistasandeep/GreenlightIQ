"""Re-model on a changed integration submission (task 5.14, Requirement 24).

Example tests plus Property 34 against the in-memory doubles of
``test_integration_engine``.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from hypothesis import given, settings
from hypothesis import strategies as st

from app.engines import integration as eng
from tests.engines.test_integration_engine import Rig, _payload, _settings  # noqa: F401

# --------------------------------------------------------------------------- #
# Example tests
# --------------------------------------------------------------------------- #


def _modeled_part(snapshot: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in snapshot.items() if k not in ("integration",)}


def test_unchanged_inputs_do_not_remodel_and_append_new_figures_version() -> None:
    rig = Rig()
    rig.submit("k1", _payload())
    resp = rig.submit("k2", _payload(finalised_figures={"cost": "4500000", "currency": "USD"}))

    assert resp.title_version == 2
    assert rig.log.count("evaluate") == 1
    assert rig.log.count("title_update") == 0
    snap = rig.versions.rows[1].source_snapshot
    assert snap["finalised_figures"]["cost"] == "4500000"
    entry = [e for e in rig.inner_audit.entries if e["action"] == "integration_evaluation"][-1]
    assert entry["after"]["path"] == "FIGURES_ONLY"
    assert entry["after"]["modeling_inputs_before"] == entry["after"]["modeling_inputs_after"]


def test_formatting_only_cost_difference_is_not_a_remodel() -> None:
    rig = Rig()
    rig.submit("k1", _payload(cost="5000000"))
    rig.submit("k2", _payload(cost="5000000.00"))
    assert rig.log.count("evaluate") == 1


def test_changed_cost_remodels_and_equals_fresh_first_submission() -> None:
    rig = Rig()
    first = rig.submit("k1", _payload())
    changed = _payload(cost="8000000", title_name="Moonrise II", asset_type="LICENSED_LIBRARY")
    second = rig.submit("k2", changed)

    fresh = Rig()
    fresh.submit("f1", changed)

    assert second.title_version == 2
    assert second.title_id == first.title_id
    assert rig.log.count("evaluate") == 2
    assert _modeled_part(rig.versions.rows[1].source_snapshot) == _modeled_part(
        fresh.versions.rows[0].source_snapshot
    )
    assert second.benchmark_verdict == fresh.submit("f2", changed).benchmark_verdict
    title = rig.titles.created[0]
    assert title.title_name == "Moonrise II"
    assert title.asset_type == "LICENSED_LIBRARY"
    assert title.acquisition_cost_or_budget == Decimal("8000000")
    entry = [e for e in rig.inner_audit.entries if e["action"] == "integration_evaluation"][-1]
    assert entry["after"]["path"] == "REMODELED"
    assert entry["after"]["modeling_inputs_before"]["acquisition_cost_or_budget"] == "5000000"
    assert entry["after"]["modeling_inputs_after"]["acquisition_cost_or_budget"] == "8000000"
    assert entry["actor"] is None
    assert entry["after"]["actor"]["service_caller"] == "workflow-system"


def test_earlier_version_is_retrievable_after_remodel() -> None:
    import asyncio

    from tests.engines.test_integration_engine import CALLER

    rig = Rig()
    first = rig.submit("k1", _payload())
    rig.submit("k2", _payload(cost="8000000"))

    got = asyncio.run(
        eng.get_latest_evaluation(
            rig.session, CALLER, "EXT-1", title_version=1, collaborators=rig.collab
        )
    )
    assert got == first
    assert (
        rig.versions.rows[0].source_snapshot["integration"]["modeling_inputs"][
            "acquisition_cost_or_budget"
        ]
        == "5000000"
    )


def test_carried_forward_figures_survive_a_remodel_unless_replaced() -> None:
    rig = Rig()
    rig.submit(
        "k1",
        _payload(
            finalised_figures={"cost": "4500000", "currency": "USD"},
            programming_total_score="70",
        ),
    )
    rig.submit("k2", _payload(cost="8000000"))
    snap = rig.versions.rows[1].source_snapshot
    assert snap["finalised_figures"]["cost"] == "4500000"
    assert snap["programming_total_score"] == "70"

    rig.submit("k3", _payload(cost="9000000", programming_total_score="55"))
    snap3 = rig.versions.rows[2].source_snapshot
    assert snap3["programming_total_score"] == "55"
    assert snap3["finalised_figures"]["cost"] == "4500000"


def test_replay_never_remodels() -> None:
    rig = Rig()
    rig.submit("k1", _payload())
    rig.submit("k2", _payload(cost="8000000"))
    before = list(rig.log.writes)
    rig.submit("k2", _payload(cost="8000000"))
    assert rig.log.writes == before


def test_needs_remodel_legacy_and_pure() -> None:
    assert eng.needs_remodel(None, {"a": "1"}) is True
    assert eng.needs_remodel({"a": Decimal("128")}, {"a": Decimal("128.00")}) is False
    assert eng.needs_remodel({"a": "128"}, {"a": "129"}) is True


# --------------------------------------------------------------------------- #
# Property 34
# --------------------------------------------------------------------------- #

_costs = st.integers(min_value=1000, max_value=9_000_000).map(str)
_names = st.sampled_from(["Moonrise", "Dusk", "Atlas"])
_types = st.sampled_from(["ORIGINAL_FILM", "LICENSED_LIBRARY"])
_genres = st.sampled_from([None, "drama", "action"])
_pedigree = st.sampled_from([None, "5", "7.5"])


@st.composite
def _submissions(draw: st.DrawFn) -> dict[str, Any]:
    data: dict[str, Any] = {
        "cost": draw(_costs),
        "title_name": draw(_names),
        "asset_type": draw(_types),
    }
    if (g := draw(_genres)) is not None:
        data["genre_tag"] = g
    if (p := draw(_pedigree)) is not None:
        data["talent_pedigree_score"] = p
    return data


def _reformat(data: dict[str, Any]) -> dict[str, Any]:
    """Same values, different decimal formatting."""
    out = dict(data)
    out["cost"] = f"{Decimal(data['cost']):.2f}"
    if "talent_pedigree_score" in out:
        out["talent_pedigree_score"] = f"{Decimal(out['talent_pedigree_score']):.3f}"
    return out


# Feature: greenlighting-decision-companion, Property 34: Re-model iff Modeling_Inputs differ, equals fresh  # noqa: E501
@settings(max_examples=100, deadline=None)
@given(first=_submissions(), second=_submissions(), reformat=st.booleans())
def test_property_remodel_iff_inputs_differ_and_equals_fresh(
    first: dict[str, Any], second: dict[str, Any], reformat: bool
) -> None:
    """**Validates: Requirements 24.1, 24.2, 24.3, 24.9**"""
    later = _reformat(second) if reformat else second
    rig = Rig()
    rig.submit("k1", _payload(**first))
    rig.submit("k2", _payload(**later))

    differ = eng.modeling_inputs(_payload(**first)) != eng.modeling_inputs(_payload(**second))
    assert (rig.log.count("evaluate") == 2) == differ
    assert len(rig.versions.rows) == 2  # a new version either way
    assert rig.versions.rows[0].source_snapshot["integration"]["modeling_inputs"] == (
        eng.modeling_inputs(_payload(**first))
    )

    entry = [e for e in rig.inner_audit.entries if e["action"] == "integration_evaluation"][-1]
    assert entry["after"]["path"] == ("REMODELED" if differ else "FIGURES_ONLY")

    fresh = Rig()
    fresh.submit("f1", _payload(**later))
    if differ:
        assert _modeled_part(rig.versions.rows[1].source_snapshot) == _modeled_part(
            fresh.versions.rows[0].source_snapshot
        )
    else:
        assert _modeled_part(rig.versions.rows[1].source_snapshot) == _modeled_part(
            rig.versions.rows[0].source_snapshot
        )
