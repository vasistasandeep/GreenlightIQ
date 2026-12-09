"""Illustrative IRR label (R25) and category cap fields (R23.5) on the bundle and
the Integration_Response (additive optional fields)."""

from __future__ import annotations

import json
from decimal import Decimal

from app.domain.finance import ILLUSTRATIVE_IRR_LABEL
from app.domain.verdict_comparison import FinalisedFigures
from app.schemas.integration import IntegrationResponse, build_integration_response
from tests.engines.test_companion_engine import _bundle, _scenario, _setup


def test_label_constant_text() -> None:
    assert ILLUSTRATIVE_IRR_LABEL == "illustrative, based on modeled cash flows"


def test_bundle_labels_benchmark_irr_and_gross_margin() -> None:
    collab, tid, _, _ = _setup()
    bench = _bundle(collab, tid).to_dict()["finance"]["benchmark"]
    assert bench["irr_label"] == ILLUSTRATIVE_IRR_LABEL
    assert bench["gross_margin_label"] == ILLUSTRATIVE_IRR_LABEL
    assert bench["irr_figure_source"] == bench["gross_margin_figure_source"] == "BENCHMARK"


def test_response_carries_label_for_benchmark_and_omits_it_when_supplied() -> None:
    collab, tid, _, _ = _setup()
    direct = _scenario(collab, tid)
    figs = FinalisedFigures(
        cost=direct["normalized_cost_usd"] * 2,
        currency="USD",
        revenue=Decimal("20000000"),
        monthly_margin=Decimal("900000"),
    )
    resp = build_integration_response(_bundle(collab, tid, finalised=figs), external_id="X")
    wire = json.loads(resp.model_dump_json())
    fin = wire["finance"]
    assert fin["irr"]["label"] == fin["gross_margin_pct"]["label"] == ILLUSTRATIVE_IRR_LABEL
    assert fin["irr"]["figure_source"] == "BENCHMARK"
    sup = fin["finalised"]
    assert sup["irr"]["label"] is None and sup["gross_margin_pct"]["label"] is None
    assert sup["irr"]["figure_source"] == sup["gross_margin_pct"]["figure_source"] == "SUPPLIED"
    assert IntegrationResponse.model_validate_json(resp.model_dump_json()) == resp


def test_label_present_beside_null_benchmark_irr_reason_code() -> None:
    collab, tid, _, _ = _setup(inr_rate=None)
    resp = build_integration_response(_bundle(collab, tid), external_id="X")
    irr = json.loads(resp.model_dump_json())["finance"]["irr"]
    if irr["annual"] is None:
        assert irr["reason_code"] and irr["label"] == ILLUSTRATIVE_IRR_LABEL


def test_category_cap_fields_in_response() -> None:
    collab, tid, _, _ = _setup()
    bundle = _bundle(collab, tid)
    cat = bundle.category
    assert cat is not None
    wire = json.loads(build_integration_response(bundle, external_id="X").model_dump_json())
    out = wire["category"]
    assert out["value"] == str(cat.value.value)
    assert out["raw_category"] == str(cat.raw_category.value)
    expected_cap = None if cat.applied_cap is None else str(cat.applied_cap.value)
    assert out["applied_cap"] == expected_cap
    assert out["cap_label"] == cat.cap_label
