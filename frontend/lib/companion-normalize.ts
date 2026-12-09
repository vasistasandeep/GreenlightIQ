/**
 * Normalisers for Decision Companion and assurance-report payloads.
 *
 * The backend serialises Decimals as strings. These functions convert them with
 * the shared `toNumber()` helper. A null, missing or non-finite value stays
 * `null`; it is never coerced to 0. Non-decimal fields pass through unchanged.
 */

import { toNumber } from "@/app/titles/[id]/_components/format";

import type {
  AccuracyReport,
  CompanionBundle,
  CompanionFinanceSide,
  CompanionSectionError,
  CompanionVariance,
  CompanionVerdictComparison,
  FunnelReport,
  TurnaroundReport,
} from "./types";

type Raw = Record<string, unknown>;
type Dec = number | string | null | undefined;

function rec(value: unknown): Raw {
  return value !== null && typeof value === "object" ? (value as Raw) : {};
}

function num(value: unknown): number | null {
  return toNumber(value as Dec);
}

function numMap(value: unknown): Record<string, number | null> {
  const out: Record<string, number | null> = {};
  for (const [k, v] of Object.entries(rec(value))) out[k] = num(v);
  return out;
}

function str(value: unknown): string | null {
  return typeof value === "string" ? value : null;
}

function sectionError(value: unknown): CompanionSectionError | null {
  if (value === null || value === undefined) return null;
  return value as CompanionSectionError;
}

function financeSide(value: unknown): CompanionFinanceSide | null {
  if (value === null || value === undefined) return null;
  const r = rec(value);
  const gm = rec(r.gross_margin);
  const irr = r.irr === null || r.irr === undefined ? null : rec(r.irr);
  return {
    source: r.source as CompanionFinanceSide["source"],
    cost_usd: num(r.cost_usd),
    revenue_basis_usd: num(r.revenue_basis_usd),
    gross_margin: { value: num(gm.value), reason_code: str(gm.reason_code) },
    irr:
      irr === null
        ? null
        : {
            monthly_rate: num(irr.monthly_rate),
            annual_rate: num(irr.annual_rate),
            reason_code: (irr.reason_code ?? null) as never,
            detail: (irr.detail ?? null) as never,
          },
    irr_error: sectionError(r.irr_error),
    gross_margin_figure_source: r.gross_margin_figure_source as never,
    gross_margin_label: str(r.gross_margin_label),
    irr_figure_source: r.irr_figure_source as never,
    irr_label: str(r.irr_label),
  };
}

function variance(value: unknown): CompanionVariance {
  const r = rec(value);
  return {
    absolute: num(r.absolute),
    percent: num(r.percent),
    reason_code: str(r.reason_code),
  };
}

function comparison(value: unknown): CompanionVerdictComparison {
  const r = rec(value);
  const deltas = Array.isArray(r.deltas) ? (r.deltas as Raw[]) : [];
  return {
    ...(r as unknown as CompanionVerdictComparison),
    deltas: deltas.map((d) => ({
      name: String(d.name),
      benchmark_value: num(d.benchmark_value),
      finalised_value: num(d.finalised_value),
      delta: num(d.delta),
      benchmark_passed: Boolean(d.benchmark_passed),
      finalised_passed:
        d.finalised_passed === null || d.finalised_passed === undefined
          ? null
          : Boolean(d.finalised_passed),
    })),
  };
}

/** Normalise a GET/POST companion response body into a {@link CompanionBundle}. */
export function normalizeCompanionBundle(raw: unknown): CompanionBundle {
  const r = rec(raw);
  const bench = rec(r.benchmark);
  const finance = r.finance === null || r.finance === undefined ? null : rec(r.finance);
  const category = r.category === null || r.category === undefined ? null : rec(r.category);
  const routing =
    r.routing_preview === null || r.routing_preview === undefined
      ? null
      : rec(r.routing_preview);
  const bundle: CompanionBundle = {
    ...(r as unknown as CompanionBundle),
    benchmark: {
      ...(bench as unknown as CompanionBundle["benchmark"]),
      figures: numMap(bench.figures),
    },
    finance:
      finance === null
        ? null
        : {
            revenue_basis: String(finance.revenue_basis),
            benchmark: financeSide(finance.benchmark) as CompanionFinanceSide,
            finalised: financeSide(finance.finalised),
            variance: Object.fromEntries(
              Object.entries(rec(finance.variance)).map(([k, v]) => [k, variance(v)]),
            ),
          },
    category:
      category === null
        ? null
        : {
            ...(category as unknown as NonNullable<CompanionBundle["category"]>),
            score: num(category.score),
            raw_category: (category.raw_category ?? null) as never,
            applied_cap: (category.applied_cap ?? null) as never,
            cap_label: str(category.cap_label),
            thresholds: {
              a_plus_min: num(rec(category.thresholds).a_plus_min),
              a_min: num(rec(category.thresholds).a_min),
              b_min: num(rec(category.thresholds).b_min),
            },
          },
    routing_preview:
      routing === null
        ? null
        : {
            ...(routing as unknown as NonNullable<CompanionBundle["routing_preview"]>),
            inr_amount: num(routing.inr_amount),
            rate: num(routing.rate),
            tier: {
              ...(rec(routing.tier) as unknown as NonNullable<
                CompanionBundle["routing_preview"]
              >["tier"]),
              lower_inr: num(rec(routing.tier).lower_inr),
              upper_inr: num(rec(routing.tier).upper_inr),
            },
          },
    figure_sources: (r.figure_sources ?? {}) as CompanionBundle["figure_sources"],
    section_errors: (r.section_errors ?? {}) as CompanionBundle["section_errors"],
  };
  if (r.verdict_comparison !== undefined && r.verdict_comparison !== null) {
    bundle.verdict_comparison = comparison(r.verdict_comparison);
  } else {
    delete bundle.verdict_comparison;
  }
  return bundle;
}

/** Normalise a funnel report: ratio strings become `number | null`. */
export function normalizeFunnel(raw: unknown): FunnelReport {
  const r = rec(raw);
  return { ...(r as unknown as FunnelReport), ratios: numMap(r.ratios) };
}

/** Normalise an accuracy report: MAPE and value strings become `number | null`. */
export function normalizeAccuracy(raw: unknown): AccuracyReport {
  const r = rec(raw);
  const periods = Array.isArray(r.periods) ? (r.periods as Raw[]) : [];
  return {
    ...(r as unknown as AccuracyReport),
    periods: periods.map((p) => ({
      period: String(p.period),
      count: Number(p.count),
      mape: num(p.mape),
      predicted: num(p.predicted),
      actual: num(p.actual),
      absolute_error: num(p.absolute_error),
      model_versions: Array.isArray(p.model_versions) ? (p.model_versions as string[]) : [],
    })),
  };
}

/** Normalise a turnaround report: seconds strings become `number | null`. */
export function normalizeTurnaround(raw: unknown): TurnaroundReport {
  const r = rec(raw);
  const stages = Array.isArray(r.stages) ? (r.stages as Raw[]) : [];
  return {
    ...(r as unknown as TurnaroundReport),
    stages: stages.map((s) => ({
      stage: String(s.stage),
      count: Number(s.count),
      median_seconds: num(s.median_seconds),
      p90_seconds: num(s.p90_seconds),
      min_seconds: num(s.min_seconds),
      max_seconds: num(s.max_seconds),
    })),
  };
}
