import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiError, api, filenameFromContentDisposition } from "./api-client";

function mockFetch(response: Response) {
  const fn = vi.fn().mockResolvedValue(response);
  vi.stubGlobal("fetch", fn);
  return fn;
}

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("getCompanion", () => {
  it("normalises decimals and keeps null figures null", async () => {
    const fetchFn = mockFetch(
      json({
        title_id: "t1",
        benchmark: { verdict: "GREENLIGHT", source: "BENCHMARK", checks: [], figures: { cost_usd: "1000.50", ltv: null } },
        finance: {
          revenue_basis: "TOTAL_MODELED_VALUE",
          benchmark: {
            source: "BENCHMARK",
            cost_usd: "1000.50",
            revenue_basis_usd: null,
            gross_margin: { value: null, reason_code: "NO_REVENUE_BASIS" },
            irr: { monthly_rate: null, annual_rate: null, reason_code: "NO_SIGN_CHANGE", detail: null },
            irr_error: null,
            gross_margin_figure_source: "BENCHMARK",
            gross_margin_label: "illustrative, based on modeled cash flows",
            irr_figure_source: "BENCHMARK",
            irr_label: "illustrative, based on modeled cash flows",
          },
          finalised: null,
          variance: { cost: { absolute: null, percent: null, reason_code: "NO_COMPARISON_FIGURE" } },
        },
        category: { value: "A", raw_category: "A_PLUS", applied_cap: "A", score: "72.5", thresholds: { a_plus_min: "85", a_min: "70", b_min: "55" } },
        routing_preview: { tier: { name: "T1", lower_inr: "0", upper_inr: null, steps: [] }, inr_amount: "5000000", rate: "0.012", label: "advisory" },
        figure_sources: {},
        section_errors: {},
      }),
    );
    const bundle = await api.getCompanion("t1", 2, { token: "tok" });

    expect(fetchFn.mock.calls[0][0]).toContain("/api/v1/titles/t1/companion?title_version=2");
    expect(fetchFn.mock.calls[0][1].headers.Authorization).toBe("Bearer tok");
    expect(bundle.benchmark.figures).toEqual({ cost_usd: 1000.5, ltv: null });
    expect(bundle.finance?.benchmark.revenue_basis_usd).toBeNull();
    expect(bundle.finance?.benchmark.gross_margin).toEqual({ value: null, reason_code: "NO_REVENUE_BASIS" });
    expect(bundle.finance?.benchmark.irr?.annual_rate).toBeNull();
    expect(bundle.finance?.benchmark.irr_label).toBe("illustrative, based on modeled cash flows");
    expect(bundle.finance?.variance.cost.absolute).toBeNull();
    expect(bundle.category?.score).toBe(72.5);
    expect(bundle.category?.thresholds.a_min).toBe(70);
    expect(bundle.routing_preview?.tier.upper_inr).toBeNull();
    expect(bundle.routing_preview?.inr_amount).toBe(5000000);
    expect("verdict_comparison" in bundle).toBe(false);
  });

  it("throws ApiError carrying the error envelope", async () => {
    mockFetch(json({ error_code: "TITLE_NOT_FOUND", message: "nope", details: {} }, 404));
    await expect(api.getCompanion("x", undefined, { token: "t" })).rejects.toMatchObject({
      status: 404,
      errorCode: "TITLE_NOT_FOUND",
    });
  });
});

describe("submitFinalisedInputs", () => {
  it("POSTs the body as JSON", async () => {
    const fetchFn = mockFetch(json({ title_id: "t1", benchmark: { figures: {} } }));
    await api.submitFinalisedInputs("t1", { cost: "10", currency: "USD" }, { token: "t" });
    const [url, init] = fetchFn.mock.calls[0];
    expect(url).toContain("/titles/t1/companion/inputs");
    expect(init.method).toBe("POST");
    expect(JSON.parse(init.body)).toEqual({ cost: "10", currency: "USD" });
  });
});

describe("downloadMeetingPack", () => {
  it("returns the blob and the Content-Disposition filename", async () => {
    mockFetch(
      new Response(new Uint8Array([1, 2, 3]), {
        status: 200,
        headers: { "Content-Disposition": 'attachment; filename="Pack Alpha.pptx"' },
      }),
    );
    const result = await api.downloadMeetingPack("t1", { token: "t" });
    expect(result.filename).toBe("Pack Alpha.pptx");
    expect(result.blob.size).toBe(3);
  });

  it("parses the error envelope on failure", async () => {
    mockFetch(json({ error_code: "FORBIDDEN", message: "denied" }, 403));
    const err = await api.downloadMeetingPack("t1", { token: "t" }).catch((e) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err.message).toBe("denied");
    expect(err.status).toBe(403);
  });

  it("parses RFC 5987 filenames", () => {
    expect(filenameFromContentDisposition("attachment; filename*=UTF-8''a%20b.pptx")).toBe("a b.pptx");
    expect(filenameFromContentDisposition(null)).toBeNull();
  });
});

describe("report clients", () => {
  it("getFunnel sends params and normalises ratios", async () => {
    const fetchFn = mockFetch(json({ total: 3, counts: {}, ratios: { GREENLIGHT: "0.5", PASS: null } }));
    const r = await api.getFunnel({ start: "2025-01-01T00:00:00+00:00" }, { token: "t" });
    expect(fetchFn.mock.calls[0][0]).toContain("/reports/funnel?start=2025-01-01T00%3A00%3A00%2B00%3A00");
    expect(r.ratios).toEqual({ GREENLIGHT: 0.5, PASS: null });
  });

  it("getAccuracy normalises period values", async () => {
    const fetchFn = mockFetch(
      json({ granularity: "monthly", periods: [{ period: "2025-01", count: 2, mape: "12.5", predicted: null, actual: "3", absolute_error: null, model_versions: ["v1"] }] }),
    );
    const r = await api.getAccuracy("monthly", { token: "t" });
    expect(fetchFn.mock.calls[0][0]).toContain("/reports/accuracy?granularity=monthly");
    expect(r.periods[0]).toMatchObject({ mape: 12.5, predicted: null, actual: 3, absolute_error: null });
  });

  it("getTurnaround sends buckets and normalises seconds", async () => {
    const fetchFn = mockFetch(
      json({ coverage_note: "n", stages: [{ stage: "SCREENING", count: 1, median_seconds: "60", p90_seconds: null, min_seconds: "1", max_seconds: "90" }], ageing: [] }),
    );
    const r = await api.getTurnaround("7,30", { token: "t" });
    expect(fetchFn.mock.calls[0][0]).toContain("/reports/turnaround?buckets=7%2C30");
    expect(r.stages[0].median_seconds).toBe(60);
    expect(r.stages[0].p90_seconds).toBeNull();
  });
});
