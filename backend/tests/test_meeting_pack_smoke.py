"""Smoke tests for the meeting-pack engine (task 9.1)."""

from __future__ import annotations

import io
import uuid
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from pptx import Presentation

from app.domain.categorisation import CategoryThresholds, PremiereCategory
from app.domain.companion_config import ILLUSTRATIVE_LABEL  # noqa: F401
from app.domain.finance import (
    ILLUSTRATIVE_IRR_LABEL,
    FigureOrNull,
    IrrResult,
    VarianceResult,
)
from app.domain.routing import ApprovalTier, ApproverStep
from app.engines.companion import (
    BenchmarkSection,
    CategorySection,
    CompanionBundle,
    FinanceSection,
    FinanceSide,
    RoutingPreview,
)
from app.engines.meeting_pack import (
    REQUIRED_SECTIONS,
    TemplateValidationError,
    assemble_deck_model,
    load_template,
    render_deck,
    validate_template,
)

TV_AT = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
GEN_AT = datetime(2026, 7, 1, 9, 0, 0, tzinfo=UTC)
STAMP = uuid.UUID("00000000-0000-0000-0000-0000000000aa")


def _bundle() -> CompanionBundle:
    checks = [
        {
            "name": "CPVH",
            "computed_value": None,
            "threshold": Decimal("0.5"),
            "passed": False,
            "breached": True,
            "shortfall_magnitude": None,
            "correctable": False,
        },
        {
            "name": "LTV_TO_COST",
            "computed_value": Decimal("2.1"),
            "threshold": Decimal("3.2"),
            "passed": False,
            "breached": True,
            "shortfall_magnitude": Decimal("0.34"),
            "correctable": True,
        },
    ]
    side = FinanceSide(
        source="BENCHMARK",
        cost_usd=Decimal("1000000"),
        revenue_basis_usd=Decimal("2100000"),
        gross_margin=FigureOrNull(Decimal("52.38"), None),
        irr=IrrResult(None, None, "NO_SIGN_CHANGE", None),
        gross_margin_label=ILLUSTRATIVE_IRR_LABEL,
        irr_label=ILLUSTRATIVE_IRR_LABEL,
    )
    nov = VarianceResult(None, None, "NO_COMPARISON_FIGURE")
    return CompanionBundle(
        title_id=uuid.UUID(int=1),
        title_version={
            "title_version_id": uuid.UUID(int=2),
            "version_number": 3,
            "is_active": True,
        },
        model_version_stamp=STAMP,
        config_applied={},
        config_source="DEFAULTS",
        benchmark=BenchmarkSection(
            verdict="NEGOTIATE_HARD",
            checks=checks,
            figures={"cost_usd": Decimal("1000000"), "calculated_cpvh": None},
        ),
        finance=FinanceSection(
            "TOTAL_MODELED_VALUE",
            side,
            None,
            {k: nov for k in ("cost", "revenue_basis", "gross_margin", "irr")},
        ),
        category=CategorySection(
            value=PremiereCategory.B,
            score=Decimal("72"),
            score_source="FALLBACK",
            thresholds=CategoryThresholds(),
            raw_category=PremiereCategory.A,
            applied_cap=PremiereCategory.B,
        ),
        routing_preview=RoutingPreview(
            tier=ApprovalTier(
                "T1", Decimal(0), None, (ApproverStep("Head of Content", "SEQUENTIAL"),)
            ),
            inr_amount=Decimal("83000000"),
            rate=Decimal("0.012"),
            rate_date=GEN_AT.date(),
            rate_source="EXCHANGE_RATES",
        ),
        figure_sources={"cost_usd": "SUPPLIED", "calculated_cpvh": "FALLBACK"},
    )


def _texts(data: bytes) -> list[str]:
    prs = Presentation(io.BytesIO(data))
    out: list[str] = []
    for slide in prs.slides:
        parts: list[str] = []
        for shape in slide.shapes:
            if shape.has_text_frame:
                parts.append(shape.text_frame.text)
            if getattr(shape, "has_table", False) and shape.has_table:
                for row in shape.table.rows:
                    parts.extend(c.text for c in row.cells)
        out.append("\n".join(parts))
    return out


def _model():
    return assemble_deck_model(
        _bundle(),
        "The Ledger",
        title_version_at=TV_AT,
        generated_at=GEN_AT,
        target_ceiling=Decimal("640000"),
    )


def test_default_template_valid_and_deck_renders() -> None:
    tpl = validate_template(load_template())
    assert tpl.template_id == "default-v1"
    data = render_deck(_model(), tpl)
    text = "\n".join(_texts(data))
    for section in REQUIRED_SECTIONS:
        assert f"[{section}]" in text
    assert str(STAMP) in text and "default-v1" in text
    assert "NO_SIGN_CHANGE" in text  # null IRR shows reason code
    assert "CHECK_NOT_COMPUTABLE" in text  # null CPVH value
    assert text.count(ILLUSTRATIVE_IRR_LABEL) >= 4  # finance + lineage (GM and IRR)
    assert "640000" in text and "NEGOTIATE_HARD" in text


def test_render_is_byte_deterministic() -> None:
    tpl = load_template()
    assert render_deck(_model(), tpl) == render_deck(_model(), tpl)


def test_validate_names_missing_section() -> None:
    tpl = load_template()
    slides = [s for s in tpl.slides if s.section != "ROUTING"]
    broken = type(tpl)(tpl.template_id, tpl.version, tpl.master, tuple(slides))
    with pytest.raises(TemplateValidationError, match="ROUTING") as exc:
        validate_template(broken)
    assert exc.value.section == "ROUTING"
