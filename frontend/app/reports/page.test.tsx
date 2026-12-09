import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";

const { getFunnel, getAccuracy, getTurnaround } = vi.hoisted(() => ({
  getFunnel: vi.fn(),
  getAccuracy: vi.fn(),
  getTurnaround: vi.fn(),
}));
vi.mock("@/lib/api-client", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api-client")>("@/lib/api-client");
  return { ...actual, api: { getFunnel, getAccuracy, getTurnaround } };
});
vi.mock("@/components/layout/top-nav", () => ({
  AppShell: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
}));

import ReportsPage from "./page";

class ResizeObserverStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}
vi.stubGlobal("ResizeObserver", ResizeObserverStub);

const stamp = { model_version_stamp: "mv-9", config_source: "default", config_applied: {} };

describe("ReportsPage", () => {
  beforeEach(() => {
    getFunnel.mockReset();
    getAccuracy.mockReset();
    getTurnaround.mockReset();
  });

  it("renders the funnel, accuracy and turnaround reports with stamps and coverage note", async () => {
    getFunnel.mockResolvedValue({
      stamp,
      start: null,
      end: null,
      total: 4,
      counts: { GREENLIGHT: { NEGOTIATION: 3 }, REJECT: { NEGOTIATION: 1 } },
      ratios: { GREENLIGHT: 0.75, REJECT: 0.25 },
    });
    getAccuracy.mockResolvedValue({
      stamp,
      granularity: "quarterly",
      periods: [
        {
          period: "2025-Q1",
          count: 2,
          mape: 12.5,
          predicted: 10,
          actual: 9,
          absolute_error: 1,
          model_versions: ["mv-9"],
        },
        {
          period: "2025-Q2",
          count: 1,
          mape: null,
          predicted: 1,
          actual: 0,
          absolute_error: 1,
          model_versions: [],
        },
      ],
    });
    getTurnaround.mockResolvedValue({
      stamp,
      generated_at: "2025-01-01T00:00:00Z",
      transition_count: 5,
      coverage_note: "Turnaround derives from deal_stage_transition entries only.",
      stages: [
        { stage: "NEGOTIATION", count: 2, median_seconds: 7200, p90_seconds: 90000, min_seconds: 30, max_seconds: null },
      ],
      ageing: [{ label: "0-7 days", count: 3, title_ids: [] }],
    });

    render(<ReportsPage />);

    expect(screen.getByText("Assurance reports")).toBeInTheDocument();
    const funnel = await screen.findByRole("table", { name: "Success funnel" });
    expect(funnel).toHaveTextContent("GREENLIGHT");
    expect(funnel).toHaveTextContent("75.0%");

    expect(await screen.findByTestId("accuracy-chart")).toBeInTheDocument();
    const acc = screen.getByRole("table", { name: "Accuracy by period" });
    expect(acc).toHaveTextContent("12.5%");
    expect(acc).toHaveTextContent("(actual zero or missing)");

    const turn = await screen.findByRole("table", { name: "Stage turnaround" });
    expect(turn).toHaveTextContent("2.0h");
    expect(turn).toHaveTextContent("\u2014");
    expect(screen.getByText(/deal_stage_transition entries only/)).toBeInTheDocument();
    expect(screen.getByRole("table", { name: "Ageing buckets" })).toHaveTextContent("0-7 days");

    expect(screen.getAllByTestId("report-stamp")).toHaveLength(3);
    expect(screen.getAllByText("mv-9").length).toBeGreaterThan(0);
  });

  it("shows empty-state messages instead of zeros when there is no data", async () => {
    getFunnel.mockResolvedValue({ stamp, start: null, end: null, total: 0, counts: {}, ratios: {} });
    getAccuracy.mockResolvedValue({ stamp, granularity: "quarterly", periods: [] });
    getTurnaround.mockResolvedValue({
      stamp,
      generated_at: "2025-01-01T00:00:00Z",
      transition_count: 0,
      coverage_note: "note",
      stages: [],
      ageing: [],
    });
    render(<ReportsPage />);
    await waitFor(() => expect(screen.getByText(/nothing to show yet/)).toBeInTheDocument());
    expect(await screen.findByText(/No predicted-versus-actual pairs/)).toBeInTheDocument();
    expect(await screen.findByText(/No stage transitions have been recorded/)).toBeInTheDocument();
    expect(screen.queryByRole("table", { name: "Success funnel" })).toBeNull();
  });

  it("isolates a failing report from the others", async () => {
    getFunnel.mockRejectedValue(new Error("boom"));
    getAccuracy.mockResolvedValue({ stamp, granularity: "quarterly", periods: [] });
    getTurnaround.mockResolvedValue({
      stamp,
      generated_at: "x",
      transition_count: 0,
      coverage_note: "note",
      stages: [],
      ageing: [],
    });
    render(<ReportsPage />);
    expect(await screen.findByRole("alert")).toHaveTextContent(/Something went wrong/);
    expect(await screen.findByText(/No predicted-versus-actual pairs/)).toBeInTheDocument();
  });
});
