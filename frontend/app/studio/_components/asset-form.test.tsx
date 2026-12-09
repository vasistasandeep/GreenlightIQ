import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";

import type { ParsedPitch } from "@/lib/types";

// Mock the typed API client so the pitch-prefill path returns a canned parse.
const { parsePitch } = vi.hoisted(() => ({ parsePitch: vi.fn() }));
vi.mock("@/lib/api-client", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api-client")>(
    "@/lib/api-client",
  );
  return { ...actual, api: { parsePitch }, ApiError: actual.ApiError };
});

import { AssetForm } from "./asset-form";

const emptyParse: ParsedPitch = {
  title_name: null,
  synopsis: null,
  genre_tag: null,
  acquisition_cost_or_budget: null,
  native_currency: null,
  is_exclusive: null,
  source_text_preview: null,
};

describe("AssetForm — Advanced drivers section", () => {
  beforeEach(() => {
    parsePitch.mockReset();
  });

  function renderForm() {
    const onSubmit = vi.fn();
    render(<AssetForm onSubmit={onSubmit} submitting={false} />);
    return { onSubmit };
  }

  const buzz = () => screen.getByLabelText("Buzz Level") as HTMLSelectElement;
  const stage = () => screen.getByLabelText("Production Stage") as HTMLSelectElement;

  it("disables and annotates Buzz_Level for CONCEPT_SCRIPT (STAGE_EXCLUDED)", () => {
    renderForm();
    fireEvent.change(stage(), { target: { value: "CONCEPT_SCRIPT" } });
    expect(buzz()).toBeDisabled();
    expect(screen.getByText(/Inactive in early stage \(STAGE_EXCLUDED\)/i)).toBeInTheDocument();
  });

  it("disables Buzz_Level for IN_PRODUCTION", () => {
    renderForm();
    fireEvent.change(stage(), { target: { value: "IN_PRODUCTION" } });
    expect(buzz()).toBeDisabled();
  });

  it("enables Buzz_Level for FESTIVAL_PREVIEW and ACQUISITION_READY", () => {
    renderForm();
    fireEvent.change(stage(), { target: { value: "FESTIVAL_PREVIEW" } });
    expect(buzz()).not.toBeDisabled();
    expect(
      screen.queryByText(/Inactive in early stage/i),
    ).not.toBeInTheDocument();

    fireEvent.change(stage(), { target: { value: "ACQUISITION_READY" } });
    expect(buzz()).not.toBeDisabled();
  });

  it("reveals lineage parent fields only when is_franchise is on (R1.6)", () => {
    renderForm();
    expect(screen.queryByLabelText("Franchise Order")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Parent Viewing Hours")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Parent Completion (0-1)")).not.toBeInTheDocument();

    fireEvent.click(screen.getByLabelText(/Franchise entry/i));

    expect(screen.getByLabelText("Franchise Order")).toBeInTheDocument();
    expect(screen.getByLabelText("Parent Viewing Hours")).toBeInTheDocument();
    expect(screen.getByLabelText("Parent Completion (0-1)")).toBeInTheDocument();

    // Toggling back off hides them again.
    fireEvent.click(screen.getByLabelText(/Franchise entry/i));
    expect(screen.queryByLabelText("Franchise Order")).not.toBeInTheDocument();
  });

  it("pitch prefill populates the Advanced-drivers controls (R4.6)", async () => {
    parsePitch.mockResolvedValue({
      ...emptyParse,
      title_name: "Apex Horizon II",
      is_franchise: true,
      franchise_order: 2,
      production_stage: "ACQUISITION_READY",
      source_ip_provenance: "BESTSELLER_BOOK",
      release_window: "THEATRICAL_30D",
    } satisfies ParsedPitch);

    const { container } = render(
      <AssetForm onSubmit={vi.fn()} submitting={false} />,
    );
    const fileInput = container.querySelector(
      'input[type="file"]',
    ) as HTMLInputElement;
    const file = new File(["%PDF-1.4"], "pitch.pdf", { type: "application/pdf" });
    fireEvent.change(fileInput, { target: { files: [file] } });

    await waitFor(() => expect(parsePitch).toHaveBeenCalledTimes(1));

    // Franchise toggle flipped on, revealing and populating franchise_order.
    await waitFor(() =>
      expect(screen.getByLabelText("Franchise Order")).toHaveValue(2),
    );
    expect(stage()).toHaveValue("ACQUISITION_READY");
    expect(screen.getByLabelText("Source IP Provenance")).toHaveValue("BESTSELLER_BOOK");
    expect(screen.getByLabelText("Release Window")).toHaveValue("THEATRICAL_30D");
    // The parse note mentions the recognized driver facts.
    expect(
      screen.getByText(/Pre-filled .*franchise.*from the pitch/i),
    ).toBeInTheDocument();
  });

  it("leaves driver controls empty when the pitch recognizes no driver facts (R4.5)", async () => {
    parsePitch.mockResolvedValue({
      ...emptyParse,
      title_name: "Standalone Drama",
    } satisfies ParsedPitch);

    const { container } = render(
      <AssetForm onSubmit={vi.fn()} submitting={false} />,
    );
    const fileInput = container.querySelector(
      'input[type="file"]',
    ) as HTMLInputElement;
    const file = new File(["%PDF-1.4"], "pitch.pdf", { type: "application/pdf" });
    fireEvent.change(fileInput, { target: { files: [file] } });

    await waitFor(() => expect(parsePitch).toHaveBeenCalledTimes(1));
    // No franchise => parent fields stay hidden; selects stay unset.
    expect(screen.queryByLabelText("Franchise Order")).not.toBeInTheDocument();
    expect(stage()).toHaveValue("");
    expect(screen.getByLabelText("Source IP Provenance")).toHaveValue("");
    expect(screen.getByLabelText("Release Window")).toHaveValue("");
  });

  it("a Quick Preset fills the Advanced-drivers controls", () => {
    renderForm();

    // The sequel preset carries full franchise lineage + momentum + macro.
    fireEvent.click(screen.getByRole("button", { name: /Load Bengaluru S2 \(Sequel\)/i }));

    expect(screen.getByLabelText("Franchise Order")).toHaveValue(2);
    expect(screen.getByLabelText("Parent Viewing Hours")).toHaveValue(4200000);
    expect(screen.getByLabelText("Parent Completion (0-1)")).toHaveValue(0.82);
    expect(stage()).toHaveValue("ACQUISITION_READY");
    // Buzz is active at ACQUISITION_READY and carries the preset value.
    expect(buzz()).not.toBeDisabled();
    expect(buzz()).toHaveValue("HIGH");
    expect(screen.getByLabelText("Source IP Provenance")).toHaveValue("ORIGINAL_SCREENPLAY");
    expect(screen.getByLabelText("Release Window")).toHaveValue("DIRECT_TO_STREAMING");
    expect(screen.getByLabelText("Release Month (1-12)")).toHaveValue(10);
    expect(screen.getByLabelText("Vernacular Tracks")).toHaveValue(4);
  });

  it("switching to a non-franchise preset resets stale lineage fields", () => {
    renderForm();

    // Load the sequel (franchise on), then a standalone preset (franchise off).
    fireEvent.click(screen.getByRole("button", { name: /Load Bengaluru S2 \(Sequel\)/i }));
    expect(screen.getByLabelText("Franchise Order")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Load Vintage Reruns \(Library\)/i }));

    // Franchise toggled off => parent fields hidden; a library preset carries
    // no buzz, so the Buzz control falls back to unset.
    expect(screen.queryByLabelText("Franchise Order")).not.toBeInTheDocument();
    expect(buzz()).toHaveValue("");
    expect(screen.getByLabelText("Source IP Provenance")).toHaveValue("PUBLIC_DOMAIN");
    expect(screen.getByLabelText("Release Window")).toHaveValue("DIRECT_TO_STREAMING");
  });
});

describe("AssetForm — native cost cap (R22)", () => {
  const CAP_MESSAGE =
    "Cost must be between 0.01 and 999,999,999,999.99 (e.g. 128 Cr, 1.5M, 500k).";

  function submitWithCost(cost: string, currency = "INR") {
    const onSubmit = vi.fn();
    render(<AssetForm onSubmit={onSubmit} submitting={false} />);
    fireEvent.change(screen.getByLabelText("Title Name"), { target: { value: "Big Deal" } });
    fireEvent.change(screen.getByLabelText("Logline / Synopsis"), {
      target: { value: "A large-denomination deal." },
    });
    fireEvent.change(screen.getByLabelText("Acquisition cost"), { target: { value: cost } });
    fireEvent.change(screen.getByLabelText("Currency"), { target: { value: currency } });
    fireEvent.click(screen.getByRole("button", { name: /RUN ROI VALUATION/i }));
    return onSubmit;
  }

  it("accepts a 128 Cr INR cost", () => {
    const onSubmit = submitWithCost("128 Cr");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(onSubmit).toHaveBeenCalledTimes(1);
    expect(onSubmit.mock.calls[0][0]).toMatchObject({
      acquisition_cost_or_budget: 1_280_000_000,
      native_currency: "INR",
    });
  });

  it("rejects a cost above the cap", () => {
    const onSubmit = submitWithCost("1000000000000");
    expect(screen.getByRole("alert")).toHaveTextContent(CAP_MESSAGE);
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it.each(["0", "-5"])("rejects a cost at or below zero (%s)", (value) => {
    const onSubmit = submitWithCost(value);
    expect(screen.getByRole("alert")).toHaveTextContent(CAP_MESSAGE);
    expect(onSubmit).not.toHaveBeenCalled();
  });
});
