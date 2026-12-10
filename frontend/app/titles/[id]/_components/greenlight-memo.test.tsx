import { describe, it, expect, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";

import { api } from "@/lib/api-client";
import { GreenlightMemo } from "./greenlight-memo";
import type {
  CompanionBundle,
  CompanionFinanceSide,
  Explanation,
  ValuationScorecard,
} from "@/lib/types";

/**
 * GreenlightMemo tests (Deal Decision Support - Investment Committee one-pager).
 *
 * The memo composes the financial summary, guardrail checks, negotiation
 * playbook (for non-GREENLIGHT), and sign-off block into a printable brief.
 */

function explanation(): Explanation {
  return {
    checks: [
      {
        name: "CPVH",
        computed_value: "0.25",
        threshold: "0.18",
        passed: false,
        breached: true,
        shortfall_magnitude: "0.07",
        correctable: true,
      },
    ],
    dominant_factor: "CPVH",
    unclassifiable: false,
  };
}

function scorecard(overrides: Partial<ValuationScorecard> = {}): ValuationScorecard {
  return {
    title_id: "t-1",
    calculated_cpvh: "0.25",
    ltv_to_cost_multiple: "3.7",
    churn_reduction_pct: "2.0",
    payback_horizon_months: 14,
    recommendation_status: "NEGOTIATE_HARD",
    normalized_cost_usd: "5000000",
    model_version_id: "mv-1",
    explanation: explanation(),
    metadata_breakdown: null,
    target_purchase_ceiling_usd: "180000",
    implied_discount_pct: "96.4",
    counter_proposal_levers: [
      { name: "CPVH", correctable: true, message: "Renegotiate the acquisition cost." },
    ],
    ltv_attribution: null,
    churn_cohort: null,
    ...overrides,
  };
}

describe("GreenlightMemo", () => {
  it("renders the memo heading and the recommendation", () => {
    render(<GreenlightMemo titleId="t-1" scorecard={scorecard()} />);
    expect(screen.getByText("Greenlight Memo")).toBeInTheDocument();
    expect(screen.getByText(/NEGOTIATE HARD/)).toBeInTheDocument();
  });

  it("renders the guardrail checks and sign-off block", () => {
    render(<GreenlightMemo titleId="t-1" scorecard={scorecard()} />);
    expect(screen.getByText("Guardrail Checks")).toBeInTheDocument();
    expect(screen.getByText("Executive Sign-Off")).toBeInTheDocument();
    expect(screen.getByText("Chief Content Officer")).toBeInTheDocument();
    expect(screen.getByText("Chief Financial Officer")).toBeInTheDocument();
  });

  it("includes the negotiation playbook for a non-GREENLIGHT title", () => {
    render(<GreenlightMemo titleId="t-1" scorecard={scorecard()} />);
    expect(screen.getByText("Negotiation Playbook")).toBeInTheDocument();
    expect(screen.getByText(/\$180,000/)).toBeInTheDocument();
    expect(screen.getByText(/Renegotiate the acquisition cost/)).toBeInTheDocument();
  });

  it("omits the playbook for a GREENLIGHT title", () => {
    render(
      <GreenlightMemo
        titleId="t-1"
        scorecard={scorecard({
          recommendation_status: "GREENLIGHT",
          target_purchase_ceiling_usd: null,
        })}
      />,
    );
    expect(screen.queryByText("Negotiation Playbook")).not.toBeInTheDocument();
  });
});

function side(over: Partial<CompanionFinanceSide> = {}): CompanionFinanceSide {
  return {
    source: "BENCHMARK",
    cost_usd: 100,
    revenue_basis_usd: 150,
    gross_margin: { value: 0.3, reason_code: null },
    irr: { monthly_rate: 0.01, annual_rate: 0.125, reason_code: null, detail: null },
    irr_error: null,
    gross_margin_figure_source: "BENCHMARK",
    gross_margin_label: "illustrative, based on modeled cash flows",
    irr_figure_source: "BENCHMARK",
    irr_label: "illustrative, based on modeled cash flows",
    ...over,
  };
}

function bundle(over: Partial<CompanionBundle> = {}): CompanionBundle {
  return {
    category: {
      value: "A",
      raw_category: "A_PLUS",
      applied_cap: "A",
      cap_label: null,
      score: 80,
      score_source: "SUPPLIED",
      thresholds: { a_plus_min: 90, a_min: 75, b_min: 60 },
      suggestion: true,
      label: "Suggestion",
    },
    finance: { revenue_basis: "x", benchmark: side(), finalised: null, variance: {} },
    routing_preview: {
      tier: { name: "Tier 2", lower_inr: 0, upper_inr: null, steps: [] },
      inr_amount: 8300000,
      rate: 83,
      rate_date: "2025-01-01",
      rate_source: "EXCHANGE_RATES",
      label: "Advisory: the approval system is the system of record",
    },
    section_errors: {},
    figure_sources: {},
    ...over,
  } as CompanionBundle;
}

describe("GreenlightMemo companion section", () => {
  it("shows category, IRR, margin, routing with sources and labels when present", () => {
    render(<GreenlightMemo titleId="t-1" scorecard={scorecard()} companion={bundle()} />);
    expect(screen.getByText("Decision Companion")).toBeInTheDocument();
    expect(screen.getByText("12.5%")).toBeInTheDocument();
    expect(screen.getAllByText(/illustrative, based on modeled cash flows/)).toHaveLength(2);
    expect(screen.getByText("Tier 2")).toBeInTheDocument();
    expect(screen.getByText(/Advisory: the approval system/)).toBeInTheDocument();
    expect(screen.getByText("Greenlight Memo")).toBeInTheDocument();
  });

  it("omits unavailable items and never renders null as zero", () => {
    const b = bundle({
      category: null,
      routing_preview: null,
      finance: {
        revenue_basis: "x",
        benchmark: side({
          irr: null,
          gross_margin: { value: null, reason_code: "NO_REVENUE" },
        }),
        finalised: null,
        variance: {},
      },
    });
    render(<GreenlightMemo titleId="t-1" scorecard={scorecard()} companion={b} />);
    expect(screen.queryByText("Decision Companion")).not.toBeInTheDocument();
    expect(screen.queryByText("0.0%")).not.toBeInTheDocument();
  });

  it("omits the illustrative label when the source is not BENCHMARK", () => {
    const b = bundle({
      finance: {
        revenue_basis: "x",
        benchmark: side(),
        finalised: side({
          source: "FINALISED",
          irr_figure_source: "SUPPLIED",
          gross_margin_figure_source: "SUPPLIED",
          irr_label: null,
          gross_margin_label: null,
        }),
        variance: { irr: { absolute: 0.01, percent: 0.05, reason_code: null } },
      },
    });
    render(<GreenlightMemo titleId="t-1" scorecard={scorecard()} companion={b} />);
    expect(screen.queryByText(/illustrative/)).not.toBeInTheDocument();
    expect(screen.getByText("IRR variance")).toBeInTheDocument();
  });

  it("renders existing content unchanged when the companion fetch fails", async () => {
    vi.spyOn(api, "getCompanion").mockRejectedValue(new Error("boom"));
    render(<GreenlightMemo titleId="t-1" scorecard={scorecard()} />);
    await waitFor(() => expect(api.getCompanion).toHaveBeenCalled());
    expect(screen.getByText("Guardrail Checks")).toBeInTheDocument();
    expect(screen.queryByText("Decision Companion")).not.toBeInTheDocument();
  });
});