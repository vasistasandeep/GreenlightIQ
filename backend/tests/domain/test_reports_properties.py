"""Property-based tests for the pure Assurance report functions (Requirements 12-14).

Targets ``app.domain.reports``: ``success_funnel``, ``accuracy_series`` and
``stage_intervals`` / ``turnaround_stats`` / ``ageing``.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

from hypothesis import given, settings
from hypothesis import strategies as st

from app.domain.deal_stage import TERMINAL_STAGES, DealStage
from app.domain.mape import compute_mape
from app.domain.reports import (
    DEFAULT_AGEING_BUCKETS,
    REACHED_STAGES,
    AgeingTitle,
    PredictionPair,
    StageTransition,
    TitleProjection,
    accuracy_series,
    ageing,
    bucket_period,
    stage_intervals,
    success_funnel,
    turnaround_stats,
)

_BASE = datetime(2024, 1, 1, tzinfo=UTC)
_stages = st.sampled_from(list(DealStage))

# --------------------------------------------------------------------------- #
# Property 24: Funnel
# --------------------------------------------------------------------------- #

_verdicts = st.sampled_from(["GREENLIGHT", "NEGOTIATE_HARD", "PASS"])
_projection = st.builds(
    TitleProjection,
    title_id=st.sampled_from([f"t{i}" for i in range(8)]),
    verdict=_verdicts,
    stage=_stages,
    valued_at=st.integers(min_value=0, max_value=60).map(lambda d: _BASE + timedelta(days=d)),
)
_projections = st.lists(_projection, max_size=30)


def _reference_latest(rows: list[TitleProjection]) -> dict[str, TitleProjection]:
    best: dict[str, TitleProjection] = {}
    for row in rows:
        cur = best.get(row.title_id)
        if cur is None or row.valued_at >= cur.valued_at:
            best[row.title_id] = row
    return best


@settings(max_examples=100, deadline=None)
@given(
    rows=_projections,
    start_day=st.one_of(st.none(), st.integers(0, 60)),
    end_day=st.one_of(st.none(), st.integers(0, 60)),
)
def test_funnel_conserves_titles_uses_latest_and_safe_ratios(rows, start_day, end_day):
    # Feature: greenlighting-decision-companion, Property 24: Funnel conserves titles, uses latest state and computes ratios safely
    # **Validates: Requirements 12.1, 12.2, 12.3, 12.4, 12.5, 12.6**
    start = None if start_day is None else _BASE + timedelta(days=start_day)
    end = None if end_day is None else _BASE + timedelta(days=end_day)
    funnel = success_funnel(rows, start=start, end=end)

    in_scope = [
        r
        for r in _reference_latest(rows).values()
        if (start is None or r.valued_at >= start) and (end is None or r.valued_at <= end)
    ]

    # Conservation: counts sum to titles in scope, each title counted once.
    assert funnel.total == len(in_scope)
    assert sum(sum(by_stage.values()) for by_stage in funnel.counts.values()) == len(in_scope)

    # Latest verdict/stage per title decide the cell.
    expected: dict[str, dict[DealStage, int]] = {
        v: {s: 0 for s in DealStage} for v in ("GREENLIGHT", "NEGOTIATE_HARD", "PASS")
    }
    for r in in_scope:
        expected[r.verdict][r.stage] += 1
    assert funnel.counts == expected

    # Ratios: reached / verdict count at 2dp, None when zero titles.
    for verdict, by_stage in expected.items():
        total = sum(by_stage.values())
        if total == 0:
            assert funnel.ratios[verdict] is None
        else:
            reached = sum(by_stage[s] for s in REACHED_STAGES)
            want = (Decimal(reached) / Decimal(total)).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
            assert funnel.ratios[verdict] == want
            assert Decimal(0) <= funnel.ratios[verdict] <= Decimal(1)


# --------------------------------------------------------------------------- #
# Property 25: Accuracy periods
# --------------------------------------------------------------------------- #

_money = st.decimals(
    min_value=Decimal("-10000"),
    max_value=Decimal("10000"),
    allow_nan=False,
    allow_infinity=False,
    places=2,
)
_pair = st.builds(
    PredictionPair,
    title_id=st.text(alphabet="abc", min_size=1, max_size=3),
    observed_at=st.integers(min_value=0, max_value=1500).map(
        lambda d: _BASE + timedelta(days=d, hours=5)
    ),
    actual=st.one_of(st.just(Decimal("0")), _money),
    predicted=_money,
)


@settings(max_examples=100, deadline=None)
@given(pairs=st.lists(_pair, max_size=30), granularity=st.sampled_from(["MONTH", "QUARTER"]))
def test_accuracy_periods_bucket_correctly_and_match_mape(pairs, granularity):
    # Feature: greenlighting-decision-companion, Property 25: Accuracy periods bucket correctly and match the existing MAPE
    # **Validates: Requirements 13.2, 13.3, 13.6**
    series = accuracy_series(pairs, granularity)

    if not pairs:
        assert series == []
        return

    labels = [p.period for p in series]
    assert labels == sorted(labels)
    assert len(set(labels)) == len(labels)

    # Each pair lands in exactly one period; counts conserve the input.
    assert sum(p.count for p in series) == len(pairs)
    by_label = {p.period: p for p in series}
    expected_members: dict[str, list[PredictionPair]] = {}
    for pair in pairs:
        expected_members.setdefault(bucket_period(pair.observed_at, granularity), []).append(pair)
    assert set(expected_members) <= set(by_label)

    for label, period in by_label.items():
        members = expected_members.get(label, [])
        assert period.count == len(members)
        if not members:
            # Empty gap period: count zero and null accuracy.
            assert period.mape is None
        else:
            assert period.mape == compute_mape([(p.actual, p.predicted) for p in members])


# --------------------------------------------------------------------------- #
# Property 26: Turnaround and ageing
# --------------------------------------------------------------------------- #


@st.composite
def _histories(draw):
    """Transition histories for several titles with arbitrary (sorted) times."""
    out: list[StageTransition] = []
    for tid in draw(st.lists(st.sampled_from(list("ABCDE")), unique=True, max_size=5)):
        offsets = draw(st.lists(st.integers(0, 10_000_000), min_size=1, max_size=8))
        for off in offsets:
            out.append(
                StageTransition(
                    title_id=tid,
                    from_stage=draw(_stages),
                    to_stage=draw(_stages),
                    at=_BASE + timedelta(seconds=off),
                )
            )
    return draw(st.permutations(out))


_ageing_title = st.builds(
    AgeingTitle,
    title_id=st.uuids().map(str),
    stage=_stages,
    since=st.integers(-100_000, 10_000_000).map(lambda s: _BASE + timedelta(seconds=s)),
)


@settings(max_examples=100, deadline=None)
@given(
    transitions=_histories(),
    titles=st.lists(_ageing_title, max_size=20, unique_by=lambda t: t.title_id),
    now_offset=st.integers(0, 10_000_000),
)
def test_turnaround_intervals_conserve_time_and_stats_ordered(transitions, titles, now_offset):
    # Feature: greenlighting-decision-companion, Property 26: Turnaround intervals conserve time and statistics are ordered
    # **Validates: Requirements 14.1, 14.2, 14.3, 14.4, 14.5, 14.7**
    intervals = stage_intervals(transitions)

    # Per-title intervals sum to last - first.
    times: dict[str, list[datetime]] = {}
    for t in transitions:
        times.setdefault(t.title_id, []).append(t.at)
    for tid, ts in times.items():
        mine = [i for i in intervals if i.title_id == tid]
        assert len(mine) == len(ts) - 1
        assert sum((i.seconds for i in mine), Decimal(0)) == Decimal(
            str((max(ts) - min(ts)).total_seconds())
        )
        assert all(i.seconds >= 0 for i in mine)

    # Stats: every stage present, ordered, null when empty.
    stats = turnaround_stats(intervals)
    assert set(stats) == set(DealStage)
    for stage, s in stats.items():
        count = sum(1 for i in intervals if i.stage == stage)
        assert s.count == count
        if count == 0:
            assert s.median_seconds is None
            assert s.p90_seconds is None
            assert s.min_seconds is None
            assert s.max_seconds is None
        else:
            assert s.min_seconds <= s.median_seconds <= s.p90_seconds <= s.max_seconds

    # Ageing: each non-terminal title falls in exactly one bucket; terminal excluded.
    now = _BASE + timedelta(seconds=now_offset)
    buckets = ageing(titles, now, DEFAULT_AGEING_BUCKETS)
    placed = [tid for b in buckets for tid in b.title_ids]
    assert sorted(placed) == sorted(t.title_id for t in titles if t.stage not in TERMINAL_STAGES)
    assert len(set(placed)) == len(placed)
    assert all(b.count == len(b.title_ids) for b in buckets)
