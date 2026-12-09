"""Property tests for the meeting-pack deck (Properties 21-23).

Feature: greenlighting-decision-companion.
"""

from __future__ import annotations

import ast
import io
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from pptx import Presentation

from app.domain.finance import ILLUSTRATIVE_IRR_LABEL
from app.engines import meeting_pack
from app.engines.meeting_pack import (
    REQUIRED_SECTIONS,
    DeckModel,
    FigureCell,
    SlideSpec,
    TemplateValidationError,
    load_template,
    render_deck,
    validate_template,
)

_SETTINGS = settings(max_examples=30, deadline=None)

_word = st.text(alphabet="ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_.", min_size=1, max_size=14)
_source = st.sampled_from(["BENCHMARK", "SUPPLIED", "FINALISED", "FALLBACK"])
_MODEL_SECTIONS = ("SUMMARY", "GUARDRAILS", "FINANCE", "CATEGORY", "ROUTING", "DRIVERS")


@st.composite
def _cells(draw):
    label = draw(st.sampled_from(["Fig", "IRR (annual)", "Gross_Margin"])) + draw(_word)
    value = draw(st.one_of(st.none(), _word))
    source = draw(_source)
    reason = draw(_word) if value is None else None
    note = ILLUSTRATIVE_IRR_LABEL if source == "BENCHMARK" and "IRR" in label else None
    return FigureCell(label, value, source, reason, note)


@st.composite
def _models(draw):
    sections = {
        s: tuple(draw(st.lists(_cells(), min_size=0, max_size=14))) for s in _MODEL_SECTIONS
    }
    return DeckModel(
        title_name=draw(_word),
        title_id="tid-" + draw(_word),
        title_version=str(draw(st.integers(1, 99))),
        title_version_at=datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC),
        generated_at=datetime(2026, 7, 1, 9, 0, 0, tzinfo=UTC),
        model_version_stamp="stamp-" + draw(_word),
        sections=sections,
    )


def _read(data: bytes) -> tuple[str, set[tuple[str, ...]]]:
    prs = Presentation(io.BytesIO(data))
    parts: list[str] = []
    rows: set[tuple[str, ...]] = set()
    for slide in prs.slides:
        for shape in slide.shapes:
            if shape.has_text_frame:
                parts.append(shape.text_frame.text)
            if getattr(shape, "has_table", False) and shape.has_table:
                for row in shape.table.rows:
                    t = tuple(c.text for c in row.cells)
                    rows.add(t)
                    parts.extend(t)
    return "\n".join(parts), rows


@_SETTINGS
@given(model=_models())
def test_property_21_deck_contains_sections_sources_reasons_stamps(model: DeckModel) -> None:
    """Property 21. **Validates: Requirements 9.2, 9.3, 9.4, 9.5, 9.7, 9.10, 10.2, 10.5**"""
    tpl = validate_template(load_template())
    text, rows = _read(render_deck(model, tpl))
    for section in REQUIRED_SECTIONS:
        assert f"[{section}]" in text
    for cells in model.sections.values():
        for c in cells:
            assert (c.label, c.display(), c.source, c.note or "") in rows
            if c.value_text is None:
                assert c.reason_code in text
            if c.note:
                assert c.note in text
    assert model.model_version_stamp in text
    assert f"title version {model.title_version}" in text
    assert tpl.template_id in text


@_SETTINGS
@given(model=_models())
def test_property_22_render_is_deterministic(model: DeckModel) -> None:
    """Property 22. **Validates: Requirements 9.6**"""
    tpl = load_template()
    assert render_deck(model, tpl) == render_deck(model, tpl)


@_SETTINGS
@given(section=st.sampled_from(REQUIRED_SECTIONS))
def test_property_23_missing_section_is_named(section: str) -> None:
    """Property 23. **Validates: Requirements 10.4**"""
    tpl = load_template()
    broken = replace(tpl, slides=tuple(s for s in tpl.slides if s.section != section))
    with pytest.raises(TemplateValidationError) as exc:
        validate_template(broken)
    assert exc.value.section == section
    assert section in str(exc.value)


def test_second_template_renders_without_code_change() -> None:
    """R10.3: a different template (reordered, retitled) renders as-is."""
    base = load_template()
    slides = tuple(
        SlideSpec(s.section, "Title Only", f"Custom {s.section}") for s in reversed(base.slides)
    )
    other = validate_template(replace(base, template_id="alt-v2", version="2", slides=slides))
    model = DeckModel(
        "T", "id", "1", datetime(2026, 1, 1, tzinfo=UTC), datetime(2026, 1, 2, tzinfo=UTC),
        "stamp-x",
        {s: (FigureCell("Fig", None, "SUPPLIED", "WHY"),) for s in _MODEL_SECTIONS},
    )
    text, _ = _read(render_deck(model, other))
    assert "alt-v2" in text and "Custom SUMMARY" in text and "WHY" in text
    for section in REQUIRED_SECTIONS:
        assert f"[{section}]" in text


def test_rendering_module_import_boundary() -> None:
    """R10.1: the module does not import data-assembly modules."""
    tree = ast.parse(Path(meeting_pack.__file__).read_text(encoding="utf-8"))
    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.append(node.module)
    forbidden = ("app.engines", "app.repositories", "app.api", "sqlalchemy")
    bad = [m for m in imported if any(m == f or m.startswith(f + ".") for f in forbidden)]
    assert not bad
