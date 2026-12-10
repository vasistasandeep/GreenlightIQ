import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen, within } from "@testing-library/react";

const { getCompanion, getSession } = vi.hoisted(() => ({ getCompanion: vi.fn(), getSession: vi.fn() }));
vi.mock("@/lib/api-client", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api-client")>("@/lib/api-client");
  return {
    ...actual,
    api: { getCompanion, getSession, submitFinalisedInputs: vi.fn(), downloadMeetingPack: vi.fn() },
  };
});

import type { CompanionBundle, CompanionFinanceSide } from "@/lib/types";
import { StakeholderViews } from "./stakeholder-views";

const LABEL = "Illustrative IRR label";

function side(
  source: "BENCHMARK" | "FINALISED",
  fig: "BENCHMARK" | "SUPPLIED",
  over: Partial<CompanionFinanceSide> = {},
): CompanionFinanceSide {
  return {
    source,
    cost_usd: 100,
    revenue_basis_usd: 300,
    gross_margin: { value: 0.25, reason_code: null },
    irr: { monthly_rate: 0.01, annual_rate: 0.125, reason_code: null, detail: null },
    irr_error: null,
    gross_margin_figure_source: fig,
    gross_margin_label: fig === "BENCHMARK" ? LABEL : null,
    irr_figure_source: fig,
    irr_label: fig === "BENCHMARK" ? LABEL : null,
    ...over,
  } as CompanionFinanceSide;
}

function bundle(over: Partial<CompanionBundle> = {}): CompanionBundle {
  return {
    title_id: "t1",
    title_version: { title_version_id: null, version_number: 1, is_active: true },
    model_version_stamp: "m1",
    config_applied: { source: "default", label: null, values: {} },
    config_source: "default",
    benchmark: { verdict: "NEGOTIATE_HARD", source: "BENCHMARK", checks: [], figures: {} },
    finance: {
      revenue_basis: "TOTAL_MODELED_VALUE",
      benchmark: side("BENCHMARK", "BENCHMARK"),
      finalised: null,
      variance: {},
    },
    category: null,
    routing_preview: {
      tier: { name: "Tier 2", lower_inr: 0, upper_inr: 10, steps: [{ role_label: "CCO", kind: "DECIDE" }] },
      inr_amount: 5,
      rate: 83,
      rate_date: "2025-01-01",
      rate_source: "EXCHANGE_RATES",
      label: "Advisory only; the approval system is the system of record.",
    },
    figure_sources: {},
    section_errors: {},
    ...over,
  } as CompanionBundle;
}

const comparison = {
  label: "Comparison only; the benchmark verdict is unchanged.",
  benchmark: { verdict: "NEGOTIATE_HARD", source: "BENCHMARK", checks: [] },
  finalised: { verdict: "GREENLIGHT", source: "FINALISED", checks: [] },
  deltas: [
    {
      name: "CPVH",
      benchmark_value: 0.25,
      finalised_value: 0.15,
      delta: -0.1,
      benchmark_passed: false,
      finalised_passed: true,
    },
  ],
  verdict_changed: true,
  unapplied_figures: [],
} as unknown as CompanionBundle["verdict_comparison"];

describe("StakeholderViews: comparison, Business Head, Committee", () => {
  beforeEach(() => {
    getCompanion.mockReset();
    getSession.mockReset();
    getSession.mockResolvedValue({ role: "CFO" });
  });

  it("omits the comparison block and finalised verdict when no finalised figures exist", async () => {
    getCompanion.mockResolvedValue(bundle());
    render(<StakeholderViews titleId="t1" />);
    expect(await screen.findByTestId("business-head-view")).toBeInTheDocument();
    expect(screen.queryByTestId("verdict-comparison")).toBeNull();
    expect(screen.queryByText("Finalised-figures verdict")).toBeNull();
    // Benchmark IRR and Gross_Margin carry the illustrative label.
    const bh = screen.getByTestId("business-head-view");
    expect(within(bh).getAllByText(LABEL)).toHaveLength(2);
    expect(within(bh).getByText("12.50%")).toBeInTheDocument();
  });

  it("renders the side-by-side comparison with deltas and the comparison-only label", async () => {
    getCompanion.mockResolvedValue(
      bundle({
        finance: {
          revenue_basis: "TOTAL_MODELED_VALUE",
          benchmark: side("BENCHMARK", "BENCHMARK"),
          finalised: side("FINALISED", "SUPPLIED"),
          variance: { cost: { absolute: 5, percent: 5, reason_code: null } },
        },
        verdict_comparison: comparison,
      }),
    );
    render(<StakeholderViews titleId="t1" />);
    const cmp = await screen.findByTestId("verdict-comparison");
    expect(within(cmp).getByText(/Comparison only/)).toBeInTheDocument();
    expect(within(cmp).getByText("Benchmark verdict")).toBeInTheDocument();
    expect(within(cmp).getByText("Finalised-figures verdict")).toBeInTheDocument();
    expect(within(cmp).getByText("-0.10")).toBeInTheDocument();
    // Business Head view now shows the finalised verdict; supplied figures drop the illustrative label.
    const bh = screen.getByTestId("business-head-view");
    expect(within(bh).getByText("Finalised-figures verdict")).toBeInTheDocument();
    expect(within(bh).queryByText(LABEL)).toBeNull();
    expect(within(bh).getAllByText(/SUPPLIED/).length).toBeGreaterThan(0);
    // What-If link present.
    expect(screen.getByRole("link", { name: /What-If explorer/i })).toHaveAttribute(
      "href",
      "/titles/t1?tab=what-if",
    );
  });

  it("shows reason codes and never zero for null variance and null ceiling", async () => {
    getCompanion.mockResolvedValue(
      bundle({
        finance: {
          revenue_basis: "TOTAL_MODELED_VALUE",
          benchmark: side("BENCHMARK", "BENCHMARK"),
          finalised: side("FINALISED", "SUPPLIED"),
          variance: { irr: { absolute: null, percent: null, reason_code: "BASE_ZERO" } },
        },
      }),
    );
    render(<StakeholderViews titleId="t1" targetCeilingUsd={null} />);
    const bh = await screen.findByTestId("business-head-view");
    expect(within(bh).getAllByText("BASE_ZERO").length).toBeGreaterThan(0);
    expect(within(bh).getByText("CEILING_UNAVAILABLE")).toBeInTheDocument();
    expect(within(bh).queryByText("0.00")).toBeNull();
    expect(within(bh).queryByText("$0")).toBeNull();
  });

  it("renders the Committee view routing preview with advisory label and download only", async () => {
    getCompanion.mockResolvedValue(bundle());
    render(<StakeholderViews titleId="t1" />);
    const cv = await screen.findByTestId("committee-view");
    expect(within(cv).getByText("Tier 2")).toBeInTheDocument();
    expect(within(cv).getByText(/the approval system is the system of record/)).toBeInTheDocument();
    expect(within(cv).getByRole("button", { name: /Download Meeting Pack/ })).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: /approve|reject|send.?back|submit/i }),
    ).toBeNull();
  });

  it("shows the INR reason code when the routing amount is null", async () => {
    const b = bundle();
    b.routing_preview = { ...b.routing_preview!, inr_amount: null };
    getCompanion.mockResolvedValue(b);
    render(<StakeholderViews titleId="t1" />);
    const cv = await screen.findByTestId("committee-view");
    expect(within(cv).getByText("INR_AMOUNT_UNAVAILABLE")).toBeInTheDocument();
  });
});
