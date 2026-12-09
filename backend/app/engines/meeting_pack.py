"""Meeting pack: DeckModel assembly, Deck_Template handling and PPTX rendering.

Two stages with a plain-data boundary (design Decision 2):

1. :func:`assemble_deck_model` turns the :class:`~app.engines.companion.CompanionBundle`
   (the same object the API serialises, R9.10) into a frozen :class:`DeckModel`
   of :class:`FigureCell` values. It reads the bundle by attribute only.
2. :func:`render_deck` reads **only** a ``DeckModel`` and a ``DeckTemplate``. It
   never touches repositories, engines or the companion module. This module
   therefore imports nothing from ``app.repositories``, ``app.engines`` or
   ``app.api``; the bundle type is duck-typed.

Determinism (R9.6): slide text depends only on the model and template; core
properties come from the title-version timestamp and the zip entries are
re-written with a fixed timestamp, so two renders of the same input are
byte-identical. The generation timestamp is data on the lineage slide only.
"""

from __future__ import annotations

import io
import json
import uuid
import zipfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from pptx import Presentation
from pptx.util import Emu, Inches, Pt

from app.domain.finance import ILLUSTRATIVE_IRR_LABEL

__all__ = [
    "REQUIRED_SECTIONS",
    "DEFAULT_TEMPLATE_PATH",
    "NULL_REASON_FALLBACK",
    "PPTX_MEDIA_TYPE",
    "FigureCell",
    "DeckModel",
    "SlideSpec",
    "DeckTemplate",
    "TemplateValidationError",
    "assemble_deck_model",
    "parse_template",
    "load_template",
    "validate_template",
    "render_deck",
]

#: Sections every Deck_Template must render (R9.2, R10.2, R10.4).
REQUIRED_SECTIONS: tuple[str, ...] = (
    "SUMMARY",
    "GUARDRAILS",
    "FINANCE",
    "CATEGORY",
    "ROUTING",
    "DRIVERS",
    "LINEAGE",
)

DEFAULT_TEMPLATE_PATH = (
    Path(__file__).resolve().parent.parent / "data" / "deck_templates" / "default-v1.json"
)
PPTX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.presentationml.presentation"

#: Reason code shown when a figure is null and no specific code was carried.
NULL_REASON_FALLBACK = "NOT_AVAILABLE"
CHECK_NOT_COMPUTABLE = "CHECK_NOT_COMPUTABLE"

_ROWS_PER_SLIDE = 11
_ZIP_EPOCH = (1980, 1, 1, 0, 0, 0)

_SECTION_HEADINGS = {
    "SUMMARY": "Summary",
    "GUARDRAILS": "Guardrail checks",
    "FINANCE": "Finance: IRR, Gross_Margin, Variance",
    "CATEGORY": "Premiere category (suggestion)",
    "ROUTING": "Routing preview (advisory)",
    "DRIVERS": "Key drivers",
    "LINEAGE": "Data lineage",
}


# --------------------------------------------------------------------------- #
# Data model
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class FigureCell:
    """One figure on the deck.

    ``value_text`` is ``None`` for a null figure; ``reason_code`` then says why
    (it is never rendered as zero or blank, R9.5). ``note`` carries the
    Illustrative_IRR_Label for a BENCHMARK IRR / Gross_Margin (R25.3).
    """

    label: str
    value_text: str | None
    source: str
    reason_code: str | None = None
    note: str | None = None

    def display(self) -> str:
        """Text shown for the value: the value, or the reason code when null."""
        if self.value_text is not None and self.value_text != "":
            return self.value_text
        return self.reason_code or NULL_REASON_FALLBACK


@dataclass(frozen=True)
class DeckModel:
    title_name: str
    title_id: str
    title_version: str
    title_version_at: datetime
    generated_at: datetime
    model_version_stamp: str
    sections: dict[str, tuple[FigureCell, ...]]


@dataclass(frozen=True)
class SlideSpec:
    section: str
    layout: str
    title: str | None = None


@dataclass(frozen=True)
class DeckTemplate:
    template_id: str
    version: str
    master: str | None
    slides: tuple[SlideSpec, ...]


class TemplateValidationError(ValueError):
    """A Deck_Template is invalid; ``section`` names the missing section if any."""

    def __init__(self, message: str, section: str | None = None) -> None:
        super().__init__(message)
        self.section = section


# --------------------------------------------------------------------------- #
# Assembly (reads the CompanionBundle by attribute only)
# --------------------------------------------------------------------------- #


def _fmt(value: Any) -> str | None:
    """Text form matching the API's JSON form (Decimals as strings)."""
    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (Decimal, int, float, str, uuid.UUID)):
        return str(getattr(value, "value", value))
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return str(getattr(value, "value", value))


def _cell(
    label: str,
    value: Any,
    source: str,
    reason: str | None = None,
    note: str | None = None,
) -> FigureCell:
    text = _fmt(value)
    if text is None or text == "":
        return FigureCell(label, None, source, reason or NULL_REASON_FALLBACK, note)
    return FigureCell(label, text, source, None, note)


def _err(bundle: Any, key: str) -> str | None:
    err = (getattr(bundle, "section_errors", None) or {}).get(key)
    return getattr(err, "code", None)


def _summary_cells(bundle: Any, title_name: str, ceiling: Decimal | None) -> list[FigureCell]:
    cells = [
        _cell("Title", title_name, "BENCHMARK"),
        _cell("Benchmark verdict", bundle.benchmark.verdict, "BENCHMARK"),
    ]
    comparison = getattr(bundle, "verdict_comparison", None)
    if comparison:
        cells.append(_cell("Finalised verdict", comparison["finalised"]["verdict"], "FINALISED"))
        cells.append(_cell("Verdict changed", comparison["verdict_changed"], "FINALISED"))
    cells.append(
        _cell("Target purchase ceiling (USD)", ceiling, "BENCHMARK", "CEILING_NOT_COMPUTABLE")
    )
    return cells


def _guardrail_cells(bundle: Any) -> list[FigureCell]:
    cells: list[FigureCell] = []
    for check in bundle.benchmark.checks:
        name = check["name"]
        cells.append(
            _cell(
                f"{name} computed value",
                check.get("computed_value"),
                "BENCHMARK",
                CHECK_NOT_COMPUTABLE,
            )
        )
        cells.append(_cell(f"{name} threshold", check.get("threshold"), "BENCHMARK"))
        cells.append(
            _cell(f"{name} result", "PASS" if check.get("passed") else "BREACH", "BENCHMARK")
        )
    comparison = getattr(bundle, "verdict_comparison", None)
    if comparison:
        for d in comparison["deltas"]:
            n = d["name"]
            cells.append(
                _cell(
                    f"{n} finalised value", d["finalised_value"], "FINALISED", CHECK_NOT_COMPUTABLE
                )
            )
            cells.append(
                _cell(f"{n} delta (finalised - benchmark)", d["delta"], "FINALISED", "NO_DELTA")
            )
        for u in comparison.get("unapplied_figures", []):
            cells.append(
                _cell(f"Unapplied figure {u['field']}", None, "FINALISED", u["reason_code"])
            )
    return cells


def _side_cells(side: Any, prefix: str) -> list[FigureCell]:
    cells = [
        _cell(f"{prefix} cost (USD)", side.cost_usd, side.source),
        _cell(
            f"{prefix} revenue basis (USD)", side.revenue_basis_usd, side.source, "NO_REVENUE_BASIS"
        ),
    ]
    gm_note = None
    if side.gross_margin_figure_source == "BENCHMARK":
        gm_note = side.gross_margin_label or ILLUSTRATIVE_IRR_LABEL
    cells.append(
        _cell(
            f"{prefix} Gross_Margin",
            side.gross_margin.value,
            side.gross_margin_figure_source,
            side.gross_margin.reason_code,
            gm_note,
        )
    )
    irr = side.irr
    irr_reason = (irr.reason_code if irr is not None else None) or (
        getattr(side.irr_error, "code", None)
    )
    irr_note = None
    if side.irr_figure_source == "BENCHMARK":
        irr_note = side.irr_label or ILLUSTRATIVE_IRR_LABEL
    cells.append(
        _cell(
            f"{prefix} IRR (annual)",
            irr.annual_rate if irr is not None else None,
            side.irr_figure_source,
            irr_reason,
            irr_note,
        )
    )
    cells.append(
        _cell(
            f"{prefix} IRR (monthly)",
            irr.monthly_rate if irr is not None else None,
            side.irr_figure_source,
            irr_reason,
            irr_note,
        )
    )
    return cells


def _finance_cells(bundle: Any) -> list[FigureCell]:
    finance = bundle.finance
    if finance is None:
        return [_cell("Finance", None, "BENCHMARK", _err(bundle, "finance"))]
    cells = _side_cells(finance.benchmark, "Benchmark")
    if finance.finalised is not None:
        cells += _side_cells(finance.finalised, "Finalised")
    for key, var in finance.variance.items():
        cells.append(_cell(f"Variance {key} (absolute)", var.absolute, "VARIANCE", var.reason_code))
        cells.append(_cell(f"Variance {key} (percent)", var.percent, "VARIANCE", var.reason_code))
    return cells


def _category_cells(bundle: Any) -> list[FigureCell]:
    cat = bundle.category
    if cat is None:
        return [_cell("Premiere category", None, "SUGGESTION", _err(bundle, "category"))]
    src = cat.score_source
    cells = [
        _cell("Premiere category", cat.value, src),
        _cell("Category raw (before verdict cap)", cat.raw_category, src),
        _cell(
            "Category verdict cap applied", cat.applied_cap, src, "NO_CAP_APPLIED", cat.cap_label
        ),
        _cell("Category score", cat.score, src),
        _cell("Category score source", src, src),
        _cell("Threshold A_PLUS minimum", cat.thresholds.a_plus_min, "CONFIG"),
        _cell("Threshold A minimum", cat.thresholds.a_min, "CONFIG"),
        _cell("Threshold B minimum", cat.thresholds.b_min, "CONFIG"),
        _cell("Category note", cat.label, src),
    ]
    return cells


def _routing_cells(bundle: Any) -> list[FigureCell]:
    r = bundle.routing_preview
    if r is None:
        return [_cell("Routing tier", None, "ROUTING", _err(bundle, "routing_preview"))]
    src = r.rate_source
    steps = " > ".join(s.role_label for s in r.tier.steps)
    return [
        _cell("Routing tier", r.tier.name, src),
        _cell("Approver sequence", steps, src),
        _cell("Cost in INR", r.inr_amount, src),
        _cell("USD per INR rate", r.rate, src),
        _cell("Rate date", r.rate_date, src),
        _cell("Routing note", r.label, src),
    ]


def _driver_cells(bundle: Any) -> list[FigureCell]:
    sources = getattr(bundle, "figure_sources", None) or {}
    cells: list[FigureCell] = []
    for key, value in bundle.benchmark.figures.items():
        cells.append(_cell(f"Driver {key}", value, sources.get(key, "FALLBACK"), "NOT_COMPUTED"))
    for check in bundle.benchmark.checks:
        if check.get("breached"):
            cells.append(
                _cell(
                    f"Breached check {check['name']} shortfall",
                    check.get("shortfall_magnitude"),
                    "BENCHMARK",
                    "NO_SHORTFALL_FIGURE",
                )
            )
    return cells


def assemble_deck_model(
    bundle: Any,
    title_name: str,
    *,
    title_version_at: datetime,
    generated_at: datetime,
    target_ceiling: Decimal | None = None,
) -> DeckModel:
    """Build the :class:`DeckModel` from the API's ``CompanionBundle``.

    ``target_ceiling`` is the derived purchase ceiling the caller computes with
    the same ``negotiation.target_purchase_ceiling`` call the API uses.
    """
    version = bundle.title_version or {}
    number = version.get("version_number")
    sections = {
        "SUMMARY": _summary_cells(bundle, title_name, target_ceiling),
        "GUARDRAILS": _guardrail_cells(bundle),
        "FINANCE": _finance_cells(bundle),
        "CATEGORY": _category_cells(bundle),
        "ROUTING": _routing_cells(bundle),
        "DRIVERS": _driver_cells(bundle),
    }
    return DeckModel(
        title_name=title_name,
        title_id=str(bundle.title_id),
        title_version=str(number) if number is not None else str(version.get("title_version_id")),
        title_version_at=title_version_at,
        generated_at=generated_at,
        model_version_stamp=str(bundle.model_version_stamp),
        sections={k: tuple(v) for k, v in sections.items()},
    )


# --------------------------------------------------------------------------- #
# Template loading and validation
# --------------------------------------------------------------------------- #


def parse_template(data: Mapping[str, Any]) -> DeckTemplate:
    """Parse and schema-check a template document (raises TemplateValidationError)."""
    if not isinstance(data, Mapping):
        raise TemplateValidationError("Deck template must be a JSON object.")
    for key in ("template_id", "version"):
        if not isinstance(data.get(key), str) or not data[key]:
            raise TemplateValidationError(
                f"Deck template field {key!r} must be a non-empty string."
            )
    master = data.get("master")
    if master is not None and not isinstance(master, str):
        raise TemplateValidationError("Deck template field 'master' must be a path string or null.")
    raw_slides = data.get("slides")
    if not isinstance(raw_slides, Sequence) or isinstance(raw_slides, (str, bytes)):
        raise TemplateValidationError("Deck template field 'slides' must be a list.")
    slides: list[SlideSpec] = []
    for i, s in enumerate(raw_slides):
        if not isinstance(s, Mapping) or not isinstance(s.get("section"), str):
            raise TemplateValidationError(f"Deck template slide {i} needs a string 'section'.")
        layout = s.get("layout", "Title and Content")
        title = s.get("title")
        if not isinstance(layout, str) or (title is not None and not isinstance(title, str)):
            raise TemplateValidationError(
                f"Deck template slide {i} has an invalid layout or title."
            )
        slides.append(SlideSpec(s["section"], layout, title))
    return DeckTemplate(data["template_id"], data["version"], master, tuple(slides))


def load_template(path: str | Path | None = None) -> DeckTemplate:
    """Load a Deck_Template JSON file (default: the shipped template).

    A relative ``master`` path resolves against the template file's directory.
    """
    p = Path(path) if path else DEFAULT_TEMPLATE_PATH
    with p.open(encoding="utf-8") as fh:
        template = parse_template(json.load(fh))
    if template.master and not Path(template.master).is_absolute():
        template = DeckTemplate(
            template.template_id,
            template.version,
            str((p.parent / template.master).resolve()),
            template.slides,
        )
    return template


def _layout_names(master: str | None) -> set[str]:
    prs = Presentation(master) if master else Presentation()
    return {layout.name for layout in prs.slide_layouts}


def validate_template(template: DeckTemplate | Mapping[str, Any]) -> DeckTemplate:
    """Validate a template; raise :class:`TemplateValidationError` naming a missing section.

    Checks the schema, that every required section appears at least once (the
    first missing one in ``REQUIRED_SECTIONS`` order is named) and that each
    ``layout`` exists in the master (or the built-in default master).
    """
    tpl = parse_template(template) if isinstance(template, Mapping) else template
    present = {s.section for s in tpl.slides}
    for section in REQUIRED_SECTIONS:
        if section not in present:
            raise TemplateValidationError(
                f"Deck template {tpl.template_id!r} is missing required section {section!r}.",
                section=section,
            )
    unknown = sorted(present - set(REQUIRED_SECTIONS))
    if unknown:
        raise TemplateValidationError(
            f"Deck template {tpl.template_id!r} has unknown section {unknown[0]!r}."
        )
    try:
        layouts = _layout_names(tpl.master)
    except Exception as exc:  # unreadable master
        raise TemplateValidationError(
            f"Deck template master {tpl.master!r} cannot be opened: {exc}"
        ) from exc
    for s in tpl.slides:
        if s.layout not in layouts:
            raise TemplateValidationError(
                f"Deck template slide for section {s.section!r} uses layout {s.layout!r} "
                "which does not exist in the master."
            )
    return tpl


# --------------------------------------------------------------------------- #
# Rendering (reads only DeckModel + DeckTemplate)
# --------------------------------------------------------------------------- #


def _section_rows(model: DeckModel, template: DeckTemplate, section: str) -> list[FigureCell]:
    if section != "LINEAGE":
        return list(model.sections.get(section, ()))
    rows = [
        FigureCell("Model_Version_Stamp", model.model_version_stamp, "SYSTEM"),
        FigureCell("Title version", model.title_version, "SYSTEM"),
        FigureCell("Deck template id", template.template_id, "SYSTEM"),
        FigureCell("Generation timestamp", model.generated_at.isoformat(), "SYSTEM"),
    ]
    for name, cells in model.sections.items():
        for c in cells:
            rows.append(
                FigureCell(f"{name}: {c.label}", c.value_text, c.source, c.reason_code, c.note)
            )
    return rows


def _slide_title(spec: SlideSpec, model: DeckModel) -> str:
    if spec.title:
        return spec.title.replace("{{title_name}}", model.title_name)
    return _SECTION_HEADINGS.get(spec.section, spec.section.title())


def _add_table(slide: Any, rows: list[FigureCell], font_pt: int) -> None:
    left, top, width = Inches(0.4), Inches(1.5), Inches(12.5)
    shape = slide.shapes.add_table(len(rows) + 1, 4, left, top, width, Emu(0))
    table = shape.table
    for col, w in enumerate((4.6, 3.4, 1.8, 2.7)):
        table.columns[col].width = Inches(w)
    for col, head in enumerate(("Figure", "Value", "Source", "Note")):
        table.cell(0, col).text = head
    for r, cell in enumerate(rows, start=1):
        values = (cell.label, cell.display(), cell.source, cell.note or "")
        for col, text in enumerate(values):
            table.cell(r, col).text = text
    for row in table.rows:
        row.height = Inches(0.36)
        for c in row.cells:
            for p in c.text_frame.paragraphs:
                for run in p.runs:
                    run.font.size = Pt(font_pt)


def _render_slide(
    prs: Any,
    spec: SlideSpec,
    layout: Any,
    title: str,
    rows: list[FigureCell],
    footer: str,
    section: str,
) -> None:
    slide = prs.slides.add_slide(layout)
    for ph in list(slide.placeholders):
        if ph.placeholder_format.idx != 0:
            ph._element.getparent().remove(ph._element)
    if slide.shapes.title is not None:
        slide.shapes.title.text = title
    else:
        box = slide.shapes.add_textbox(Inches(0.4), Inches(0.3), Inches(12.5), Inches(0.9))
        box.text_frame.text = title
    _add_table(slide, rows, 10)
    foot = slide.shapes.add_textbox(Inches(0.4), Inches(7.0), Inches(12.5), Inches(0.4))
    foot.text_frame.text = f"[{section}] {footer}"
    for p in foot.text_frame.paragraphs:
        for run in p.runs:
            run.font.size = Pt(9)


def _naive_utc(ts: datetime) -> datetime:
    return ts.astimezone(UTC).replace(tzinfo=None) if ts.tzinfo else ts


def _normalise_zip(raw: bytes) -> bytes:
    """Re-write the package with a fixed entry timestamp (byte-identical output)."""
    out = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(raw)) as src,
        zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst,
    ):
        for info in src.infolist():
            zi = zipfile.ZipInfo(info.filename, date_time=_ZIP_EPOCH)
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.external_attr = 0o600 << 16
            dst.writestr(zi, src.read(info.filename))
    return out.getvalue()


def render_deck(model: DeckModel, template: DeckTemplate) -> bytes:
    """Render the Meeting_Pack PPTX bytes from ``model`` and ``template`` only."""
    prs = Presentation(template.master) if template.master else Presentation()
    if not template.master:
        prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
    layouts = {layout.name: layout for layout in prs.slide_layouts}
    footer = (
        f"Model_Version_Stamp {model.model_version_stamp} | title version {model.title_version} "
        f"| template {template.template_id}"
    )
    for spec in template.slides:
        rows = _section_rows(model, template, spec.section)
        title = _slide_title(spec, model)
        pages = [rows[i : i + _ROWS_PER_SLIDE] for i in range(0, len(rows), _ROWS_PER_SLIDE)] or [
            []
        ]
        for n, page in enumerate(pages):
            heading = title if n == 0 else f"{title} (cont. {n + 1})"
            _render_slide(prs, spec, layouts[spec.layout], heading, page, footer, spec.section)

    stamp = _naive_utc(model.title_version_at)
    props = prs.core_properties
    props.title = f"{model.title_name} meeting pack"
    props.author = "CineROI AI"
    props.last_modified_by = "CineROI AI"
    props.created = stamp
    props.modified = stamp
    props.revision = 1
    buf = io.BytesIO()
    prs.save(buf)
    return _normalise_zip(buf.getvalue())
