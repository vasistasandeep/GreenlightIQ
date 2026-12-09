"""Property-based tests for the verdict comparison domain module.

Covers design Properties 7, 10 and 12 for ``app.domain.verdict_comparison``,
plus the user-approved identity invariant (supplied figures equal to the
modeled values give identical verdict views, all-zero deltas and
``verdict_changed`` False).
"""

from __future__ import annotations

import math
from decimal import Decimal
from types import SimpleNamespace

from hypothesis import given, settings
from hypothesis import strategies as st

from app.domain.verdict_comparison import (
    FIGURE_FIELDS,
    build_comparison,
    label_sources,
    map_finalised_figures,
    validate_finalised_figures,
)

_SETTINGS = settings(max_examples=100, deadline=None)

_NEGATIVE_ALLOWED = {"monthly_margin"}

_money = st.decimals(
    min_value=Decimal("0.01"),
    max_value=Decimal("1000000"),
    places=2,
    allow_nan=False,
    allow_infinity=False,
)
_signed = st.decimals(
    min_value=Decimal("-1000000"),
    max_value=Decimal("1000000"),
    places=2,
    allow_nan=False,
    allow_infinity=False,
)
_score = st.decimals(
    min_value=Decimal("0"),
    max_value=Decimal("100"),
    places=2,
    allow_nan=False,
    allow_infinity=False,
)


def _valid_value(field: str) -> st.SearchStrategy:
    if field == "programming_total_score":
        return _score
    if field in _NEGATIVE_ALLOWED:
        return _signed
    return _money


_VERDICTS = st.sampled_from(["GREENLIGHT", "NEGOTIATE", "PASS"])
_NAMES = ["CPVH", "ROI", "PAYBACK", "MARGIN", "RETENTION"]


@st.composite
def _check(draw, name: str):
    value = draw(st.one_of(st.none(), _signed))
    return {
        "name": name,
        "computed_value": value,
        "threshold": Decimal("1"),
        "passed": draw(st.booleans()),
        "breached": draw(st.booleans()),
        "shortfall_magnitude": None,
        "correctable": None,
    }


@st.composite
def _view(draw, names=tuple(_NAMES)):
    return {
        "verdict": draw(_VERDICTS),
        "checks": [draw(_check(n)) for n in names],
    }


# Feature: greenlighting-decision-companion, Property 7: Source labels are complete and correct
# **Validates: Requirements 4.3, 4.13**
@_SETTINGS
@given(
    supplied=st.sets(st.sampled_from(FIGURE_FIELDS)),
    fitted=st.sets(st.sampled_from(FIGURE_FIELDS)),
)
def test_property_7_source_labels_complete_and_correct(supplied, fitted):
    labels = label_sources(set(supplied), set(fitted))
    # Every figure carries a label.
    assert set(FIGURE_FIELDS) <= set(labels)
    for name in FIGURE_FIELDS:
        if name in supplied:
            assert labels[name] == "SUPPLIED"
        else:
            assert labels[name] in ("FITTED", "FALLBACK")
            assert labels[name] == ("FITTED" if name in fitted else "FALLBACK")


# Feature: greenlighting-decision-companion, Property 7: Source labels are complete and correct
# **Validates: Requirements 4.3, 4.13**
@_SETTINGS
@given(
    data=st.data(),
    fields=st.sets(st.sampled_from(FIGURE_FIELDS)),
    fitted=st.sets(st.sampled_from(FIGURE_FIELDS)),
)
def test_property_7_labels_follow_validated_supplied_subset(data, fields, fitted):
    raw = {f: str(data.draw(_valid_value(f))) for f in fields}
    figs, errors = validate_finalised_figures(raw)
    assert errors == []
    assert figs.supplied_fields() == set(fields)
    labels = label_sources(figs.supplied_fields(), set(fitted))
    assert {f for f, s in labels.items() if s == "SUPPLIED"} == set(fields)
    assert all(labels[f] in ("SUPPLIED", "FITTED", "FALLBACK") for f in FIGURE_FIELDS)


# Feature: greenlighting-decision-companion, Property 10: Comparison deltas and figure mapping
# **Validates: Requirements 4.2, 4.4**
@_SETTINGS
@given(benchmark=_view(), finalised=_view())
def test_property_10_delta_is_finalised_minus_benchmark(benchmark, finalised):
    comparison = build_comparison(benchmark, finalised)
    b = {c["name"]: c for c in benchmark["checks"]}
    f = {c["name"]: c for c in finalised["checks"]}
    assert [d["name"] for d in comparison["deltas"]] == list(b)
    for d in comparison["deltas"]:
        bv = b[d["name"]]["computed_value"]
        fv = f[d["name"]]["computed_value"]
        if bv is None or fv is None:
            assert d["delta"] is None
        else:
            assert d["delta"] == Decimal(fv) - Decimal(bv)
    assert comparison["verdict_changed"] == (benchmark["verdict"] != finalised["verdict"])


# Feature: greenlighting-decision-companion, Property 10: Comparison deltas and figure mapping
# **Validates: Requirements 4.2, 4.4**
@_SETTINGS
@given(
    revenue=_money,
    churn=st.decimals(Decimal("0"), Decimal("1000000"), places=2),
    imps=st.decimals(Decimal("0"), Decimal("1000000"), places=2),
    cpm=st.decimals(Decimal("1"), Decimal("50"), places=2),
)
def test_property_10_revenue_mapping_recomputes_to_revenue(revenue, churn, imps, cpm):
    inputs = SimpleNamespace(
        churn_reduction_value=churn, ad_impressions=imps, ltv=Decimal("100")
    )

    def total(c, i):
        return c + i * cpm / Decimal(1000)

    benchmark_total = total(churn, imps)
    figs, errors = validate_finalised_figures({"revenue": str(revenue)})
    assert errors == []
    overrides, unapplied = map_finalised_figures(figs, inputs, benchmark_total)
    if benchmark_total > 0:
        assert unapplied == []
        recomputed = total(overrides.churn_reduction_value, overrides.ad_impressions)
        assert abs(recomputed - revenue) <= Decimal("1e-6") * max(Decimal(1), revenue)
    else:
        # Zero benchmark total: revenue goes to churn_reduction_value (ltv > 0).
        assert overrides.churn_reduction_value == revenue


# Feature: greenlighting-decision-companion, Property 10: Comparison deltas and figure mapping
# **Validates: Requirements 4.2, 4.4**
@_SETTINGS
@given(
    cost=_money,
    hours=_money,
    pct=_money,
    margin=_signed,
    score=_score,
)
def test_property_10_direct_figures_map_unchanged(cost, hours, pct, margin, score):
    figs, errors = validate_finalised_figures(
        {
            "cost": str(cost),
            "projected_viewing_hours": str(hours),
            "churn_reduction_pct": str(pct),
            "monthly_margin": str(margin),
            "programming_total_score": str(score),
        }
    )
    assert errors == []
    overrides, unapplied = map_finalised_figures(
        figs, SimpleNamespace(), Decimal("1")
    )
    assert unapplied == []
    assert overrides.cost_usd == cost
    assert overrides.projected_viewing_hours == hours
    assert overrides.churn_reduction_pct == pct
    assert overrides.monthly_margin == margin


# Feature: greenlighting-decision-companion, Property 10: Comparison deltas and figure mapping
# **Validates: Requirements 4.2, 4.4**
@_SETTINGS
@given(
    cost=_money,
    currency=st.sampled_from(["EUR", "GBP", "INR", "JPY"]),
    cost_usd=_money,
)
def test_property_10_non_usd_cost_requires_normalized_amount(cost, currency, cost_usd):
    figs, errors = validate_finalised_figures({"cost": str(cost), "currency": currency})
    assert errors == []
    overrides, unapplied = map_finalised_figures(figs, SimpleNamespace(), None)
    assert overrides.cost_usd is None
    assert [(u.field, u.reason_code) for u in unapplied] == [
        ("cost", "COST_NOT_NORMALIZED")
    ]
    overrides, unapplied = map_finalised_figures(
        figs, SimpleNamespace(), None, cost_usd=cost_usd
    )
    assert unapplied == []
    assert overrides.cost_usd == cost_usd


# Feature: greenlighting-decision-companion, Property 10: Comparison deltas and figure mapping
# **Validates: Requirements 4.2, 4.4**
@_SETTINGS
@given(revenue=_money)
def test_property_10_revenue_not_applicable_without_ltv_or_total(revenue):
    figs, _ = validate_finalised_figures({"revenue": str(revenue)})
    inputs = SimpleNamespace(
        churn_reduction_value=Decimal(0), ad_impressions=Decimal(0), ltv=Decimal(0)
    )
    overrides, unapplied = map_finalised_figures(figs, inputs, Decimal(0))
    assert overrides.churn_reduction_value is None
    assert [(u.field, u.reason_code) for u in unapplied] == [
        ("revenue", "REVENUE_NOT_APPLICABLE")
    ]


# Identity invariant (user-approved): supplied figures equal to the modeled
# values give identical views, all-zero deltas and verdict_changed False.
# Feature: greenlighting-decision-companion, Property 10: Comparison deltas and figure mapping
# **Validates: Requirements 4.2, 4.4**
@_SETTINGS
@given(
    view=_view(),
    inputs=st.fixed_dictionaries(
        {
            "cost": _money,
            "projected_viewing_hours": _money,
            "churn_reduction_pct": _money,
            "monthly_margin": _signed,
        }
    ),
)
def test_property_10_identity_when_supplied_equals_modeled(view, inputs):
    figs, errors = validate_finalised_figures({k: str(v) for k, v in inputs.items()})
    assert errors == []
    overrides, unapplied = map_finalised_figures(figs, SimpleNamespace(), None)
    assert unapplied == []
    # Overrides reproduce the modeled inputs exactly.
    assert overrides.cost_usd == inputs["cost"]
    assert overrides.projected_viewing_hours == inputs["projected_viewing_hours"]
    assert overrides.churn_reduction_pct == inputs["churn_reduction_pct"]
    assert overrides.monthly_margin == inputs["monthly_margin"]
    # A deterministic engine fed identical inputs yields the identical view.
    comparison = build_comparison(view, {"verdict": view["verdict"], "checks": list(view["checks"])})
    assert comparison["benchmark"]["checks"] == comparison["finalised"]["checks"]
    assert comparison["benchmark"]["verdict"] == comparison["finalised"]["verdict"]
    assert comparison["verdict_changed"] is False
    for d in comparison["deltas"]:
        assert d["delta"] is None or d["delta"] == 0


# Feature: greenlighting-decision-companion, Property 10: Comparison deltas and figure mapping
# **Validates: Requirements 4.2, 4.4**
@_SETTINGS
@given(
    revenue=_money,
    churn=st.decimals(Decimal("1"), Decimal("1000000"), places=2),
    imps=st.decimals(Decimal("1"), Decimal("1000000"), places=2),
    cpm=st.decimals(Decimal("1"), Decimal("50"), places=2),
)
def test_property_10_revenue_equal_to_modeled_total_is_identity(revenue, churn, imps, cpm):
    inputs = SimpleNamespace(churn_reduction_value=churn, ad_impressions=imps, ltv=Decimal(1))
    total = churn + imps * cpm / Decimal(1000)
    figs, _ = validate_finalised_figures({"revenue": str(total)})
    overrides, unapplied = map_finalised_figures(figs, inputs, total)
    assert unapplied == []
    assert overrides.churn_reduction_value == churn
    assert overrides.ad_impressions == imps


# --- Property 12 ----------------------------------------------------------
# The module is pure: "no writes" at the domain level means validation returns
# field errors and produces no usable figure (no FinalisedFigures value, hence
# no overrides) for each rejected field. Persisting nothing is the caller's
# responsibility when errors exist.

_NON_NUMERIC = st.one_of(
    st.text(alphabet="abcdefghjklmopqrstuvwxyz", min_size=1, max_size=8).map(lambda s: "x" + s),
    st.just(True),
    st.just(False),
    st.lists(st.integers(), max_size=2),
    st.just({"a": 1}),
)
_NON_FINITE = st.sampled_from(
    ["nan", "NaN", "inf", "-inf", "Infinity", "-Infinity", float("nan"), float("inf"), float("-inf")]
)


def _expected_code_for_bad(kind: str) -> str:
    return {"non_numeric": "NON_NUMERIC", "non_finite": "NON_FINITE"}[kind]


# Feature: greenlighting-decision-companion, Property 12: Invalid finalised figures are rejected with field errors and no writes
# **Validates: Requirements 4.12**
@_SETTINGS
@given(
    data=st.data(),
    field=st.sampled_from(FIGURE_FIELDS),
    kind=st.sampled_from(["non_numeric", "non_finite"]),
)
def test_property_12_non_numeric_and_non_finite_rejected(data, field, kind):
    bad = data.draw(_NON_NUMERIC if kind == "non_numeric" else _NON_FINITE)
    others = {
        f: str(data.draw(_valid_value(f)))
        for f in data.draw(st.sets(st.sampled_from([x for x in FIGURE_FIELDS if x != field])))
    }
    figs, errors = validate_finalised_figures({**others, field: bad})
    named = [e for e in errors if e.field == field]
    assert len(named) == 1
    assert named[0].code == _expected_code_for_bad(kind)
    assert named[0].message
    # No usable value is produced for the rejected field.
    assert getattr(figs, field) is None
    assert field not in figs.supplied_fields()
    assert len(errors) == 1


# Feature: greenlighting-decision-companion, Property 12: Invalid finalised figures are rejected with field errors and no writes
# **Validates: Requirements 4.12**
@_SETTINGS
@given(
    field=st.sampled_from([f for f in FIGURE_FIELDS if f not in _NEGATIVE_ALLOWED and f != "programming_total_score"]),
    value=st.decimals(
        min_value=Decimal("-1000000"),
        max_value=Decimal("-0.01"),
        places=2,
        allow_nan=False,
        allow_infinity=False,
    ),
    as_str=st.booleans(),
)
def test_property_12_negative_rejected(field, value, as_str):
    raw_value = str(value) if as_str else float(value)
    figs, errors = validate_finalised_figures({field: raw_value})
    assert [(e.field, e.code) for e in errors] == [(field, "NEGATIVE")]
    assert getattr(figs, field) is None
    assert figs.is_empty()


# Feature: greenlighting-decision-companion, Property 12: Invalid finalised figures are rejected with field errors and no writes
# **Validates: Requirements 4.12**
@_SETTINGS
@given(
    value=st.one_of(
        st.decimals(Decimal("-1000"), Decimal("-0.01"), places=2),
        st.decimals(Decimal("100.01"), Decimal("1000"), places=2),
    )
)
def test_property_12_score_out_of_range_rejected(value):
    figs, errors = validate_finalised_figures({"programming_total_score": str(value)})
    assert [(e.field, e.code) for e in errors] == [
        ("programming_total_score", "OUT_OF_RANGE")
    ]
    assert figs.programming_total_score is None


# Feature: greenlighting-decision-companion, Property 12: Invalid finalised figures are rejected with field errors and no writes
# **Validates: Requirements 4.12**
@_SETTINGS
@given(
    currency=st.one_of(
        st.text(max_size=2),
        st.text(alphabet="abcdefgh", min_size=4, max_size=6),
        st.just("U1D"),
        st.integers(),
    )
)
def test_property_12_invalid_currency_rejected(currency):
    figs, errors = validate_finalised_figures({"cost": "10", "currency": currency})
    if isinstance(currency, str) and len(currency.strip()) == 3 and currency.strip().isalpha():
        return  # a valid code; covered by other tests
    assert [(e.field, e.code) for e in errors] == [("currency", "INVALID_CURRENCY")]
    assert figs.currency is None


# Feature: greenlighting-decision-companion, Property 12: Invalid finalised figures are rejected with field errors and no writes
# **Validates: Requirements 4.12**
@_SETTINGS
@given(
    data=st.data(),
    fields=st.sets(st.sampled_from(FIGURE_FIELDS)),
)
def test_property_12_valid_payload_has_no_errors_and_absent_is_not_supplied(data, fields):
    raw = {f: data.draw(st.sampled_from(["str", "int", "float"])) and None for f in FIGURE_FIELDS}
    for f in fields:
        v = data.draw(_valid_value(f))
        raw[f] = str(v)
    raw["unknown_key"] = "garbage"
    figs, errors = validate_finalised_figures(raw)
    assert errors == []
    assert figs.supplied_fields() == set(fields)
    for f in fields:
        assert math.isfinite(float(getattr(figs, f)))
