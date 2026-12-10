import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";

const { getCompanion, getSession } = vi.hoisted(() => ({ getCompanion: vi.fn(), getSession: vi.fn() }));
vi.mock("@/lib/api-client", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api-client")>("@/lib/api-client");
  return {
    ...actual,
    api: { getCompanion, getSession, submitFinalisedInputs: vi.fn(), downloadMeetingPack: vi.fn() },
  };
});

import type { CompanionBundle } from "@/lib/types";
import { StakeholderViews } from "./stakeholder-views";

const side = (source: "BENCHMARK" | "FINALISED", fig: "BENCHMARK" | "SUPPLIED") => ({
  source,
  cost_usd: 100,
  revenue_basis_usd: 300,
  gross_margin: { value: null, reason_code: "REVENUE_ZERO" },
  irr: null,
  irr_error: { code: "NO_CASH_FLOWS", message: "none" },
  gross_margin_figure_source: fig,
  gross_margin_label: fig === "BENCHMARK" ? "Illustrative IRR" : null,
  irr_figure_source: fig,
  irr_label: fig === "BENCHMARK" ? "Illustrative IRR" : null,
});

function bundle(): CompanionBundle {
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
    category: {
      value: "B",
      raw_category: "A",
      applied_cap: "B",
      cap_label: "Capped by verdict",
      score: 82,
      score_source: "SUPPLIED",
      thresholds: { a_plus_min: 90, a_min: 75, b_min: 50 },
      suggestion: true,
      label: "Suggestion only",
    },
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
  };
}

describe("StakeholderViews", () => {
  beforeEach(() => {
    getCompanion.mockReset();
    getSession.mockReset();
  });

  it("renders views, null reason codes, labels, and no approval controls", async () => {
    getCompanion.mockResolvedValue(bundle());
    getSession.mockResolvedValue({ role: "DATA_ANALYST" });
    render(<StakeholderViews titleId="t1" />);
    await waitFor(() => expect(screen.getByTestId("programming-view")).toBeInTheDocument());
    expect(screen.getByText("82.00")).toBeInTheDocument();
    expect(screen.getByText(/Advisory only/)).toBeInTheDocument();
    expect(screen.getAllByText("Illustrative IRR").length).toBeGreaterThan(0);
    expect(screen.getAllByText("REVENUE_ZERO").length).toBeGreaterThan(0);
    expect(screen.getAllByText("NO_CASH_FLOWS").length).toBeGreaterThan(0);
    expect(screen.queryByRole("button", { name: /approve|reject|send back|workflow-system/i })).toBeNull();
    // DATA_ANALYST cannot record finalised figures.
    await waitFor(() => expect(screen.getByText(/cannot record finalised figures/i)).toBeInTheDocument());
    expect(screen.queryByRole("form", { name: /finalised figures/i })).toBeNull();
  });

  it("shows the finalised-figures form for a permitted role", async () => {
    getCompanion.mockResolvedValue(bundle());
    getSession.mockResolvedValue({ role: "CFO" });
    render(<StakeholderViews titleId="t1" />);
    expect(await screen.findByRole("form", { name: /finalised figures/i })).toBeInTheDocument();
  });
});
