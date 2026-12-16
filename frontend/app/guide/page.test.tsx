import { fireEvent, render, screen } from "@testing-library/react";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import GuidePage from "@/app/guide/page";

/**
 * Guide tablist arrow-key navigation test (mobile-ux-improvements, Req 5.4).
 *
 * The guide tabs use a roving-tabindex tablist: the selected tab is tabIndex=0,
 * the rest tabIndex=-1, and ArrowRight/ArrowLeft move the selection (with
 * wrap-around). This mirrors the design's Decision 2 (scroll-snap strip +
 * roving tabindex + arrow keys). We only assert the keyboard selection moves
 * aria-selected to the adjacent tab; the strip/scroll behavior is visual.
 *
 * GuidePage renders TopNav (which calls usePathname), so next/navigation is
 * mocked as elsewhere in the suite. The active-tab effect calls scrollIntoView,
 * which jsdom does not implement, so it is stubbed.
 */

vi.mock("next/navigation", () => ({
  usePathname: () => "/guide",
}));

beforeAll(() => {
  // jsdom has no layout engine; scrollIntoView is undefined there.
  Element.prototype.scrollIntoView = vi.fn();
});

beforeEach(() => {
  vi.clearAllMocks();
});

/** The seven guide tabs in order, matching TABS in guide/page.tsx. */
const TAB_NAMES = [
  "Overview",
  "Presentations",
  "Features & How-To",
  "The 4 Guardrails",
  "How Numbers Are Calculated",
  "Worked Examples",
  "Glossary",
];

function tab(name: string) {
  return screen.getByRole("tab", { name });
}

describe("Guide tablist arrow-key navigation (Req 5.4)", () => {
  it("starts with the first tab selected", () => {
    render(<GuidePage />);
    expect(tab("Overview")).toHaveAttribute("aria-selected", "true");
    expect(tab("Presentations")).toHaveAttribute("aria-selected", "false");
  });

  it("ArrowRight moves the active tab to the next tab", () => {
    render(<GuidePage />);
    const first = tab("Overview");
    first.focus();
    fireEvent.keyDown(first, { key: "ArrowRight" });

    expect(tab("Overview")).toHaveAttribute("aria-selected", "false");
    expect(tab("Presentations")).toHaveAttribute("aria-selected", "true");
  });

  it("ArrowLeft moves the active tab to the previous tab", () => {
    render(<GuidePage />);
    // Move right once first so there is a previous tab to return to.
    const first = tab("Overview");
    first.focus();
    fireEvent.keyDown(first, { key: "ArrowRight" });

    const second = tab("Presentations");
    fireEvent.keyDown(second, { key: "ArrowLeft" });
    expect(tab("Overview")).toHaveAttribute("aria-selected", "true");
  });

  it("ArrowLeft from the first tab wraps around to the last tab", () => {
    render(<GuidePage />);
    const first = tab("Overview");
    first.focus();
    fireEvent.keyDown(first, { key: "ArrowLeft" });

    expect(tab("Overview")).toHaveAttribute("aria-selected", "false");
    expect(tab(TAB_NAMES[TAB_NAMES.length - 1])).toHaveAttribute(
      "aria-selected",
      "true",
    );
  });

  it("ArrowRight from the last tab wraps around to the first tab", () => {
    render(<GuidePage />);
    // Wrap left to land on the last tab, then press right to wrap forward.
    const first = tab("Overview");
    first.focus();
    fireEvent.keyDown(first, { key: "ArrowLeft" });

    const last = tab(TAB_NAMES[TAB_NAMES.length - 1]);
    fireEvent.keyDown(last, { key: "ArrowRight" });
    expect(tab("Overview")).toHaveAttribute("aria-selected", "true");
  });
});

describe("Guide Presentations tab", () => {
  function openPresentations() {
    render(<GuidePage />);
    fireEvent.click(tab("Presentations"));
  }

  it("lists both decks with their slide counts", () => {
    openPresentations();
    expect(screen.getByRole("heading", { name: "The short pitch" })).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: "The full capabilities tour" }),
    ).toBeInTheDocument();
    expect(screen.getByText(/13 slides/)).toBeInTheDocument();
    expect(screen.getByText(/21 slides/)).toBeInTheDocument();
  });

  it("links each deck to its full-screen page in app mode", () => {
    openPresentations();
    const links = screen.getAllByRole("link", { name: "Open full screen" });
    expect(links.map((a) => a.getAttribute("href"))).toEqual([
      "/presentations/index.html?app=1",
      "/presentations/capabilities.html?app=1",
    ]);
    links.forEach((a) => expect(a).toHaveAttribute("target", "_blank"));
  });

  it("plays a deck inline and closes it again", () => {
    openPresentations();
    expect(document.querySelector("iframe")).toBeNull();

    fireEvent.click(screen.getAllByRole("button", { name: "Play here" })[0]);
    const frame = document.querySelector("iframe");
    expect(frame).not.toBeNull();
    expect(frame).toHaveAttribute("src", "/presentations/index.html?app=1");

    fireEvent.click(screen.getByRole("button", { name: "Close preview" }));
    expect(document.querySelector("iframe")).toBeNull();
  });

  it("switches the inline player when the other deck is played", () => {
    openPresentations();
    fireEvent.click(screen.getAllByRole("button", { name: "Play here" })[0]);
    fireEvent.click(screen.getByRole("button", { name: "Play here" }));
    expect(document.querySelector("iframe")).toHaveAttribute(
      "src",
      "/presentations/capabilities.html?app=1",
    );
  });
});

describe("Guide Decision Companion content (R21.1-21.3)", () => {
  it("renders the Decision Companion section and all 8 recipes in Features & How-To", () => {
    render(<GuidePage />);
    fireEvent.click(tab("Features & How-To"));

    expect(screen.getByText("Decision Companion: Stakeholder Views")).toBeInTheDocument();
    [
      "Read IRR, Gross Margin and Variance",
      "Read the suggested Premiere Categorisation",
      "See the advisory approval-routing preview",
      "Compare the Benchmark Verdict with the Finalised-Figures Verdict",
      "Generate the Meeting Pack",
      "Read the Decision Companion section in the Greenlight Memo",
      "Read the funnel, accuracy and turnaround reports",
      "Understand re-modelling on a changed submission",
    ].forEach((title) => expect(screen.getByText(title)).toBeInTheDocument());
  });

  it("shows the illustrative labels and the re-modelling / Gate Mode content", () => {
    render(<GuidePage />);
    fireEvent.click(tab("Features & How-To"));

    expect(
      screen.getAllByText(/illustrative, based on modeled cash flows/).length,
    ).toBeGreaterThan(0);
    expect(
      screen.getAllByText(/illustrative, pending business confirmation/).length,
    ).toBeGreaterThan(0);
    expect(screen.getAllByText("REMODELED").length).toBeGreaterThan(0);
    expect(screen.getAllByText("FIGURES_ONLY").length).toBeGreaterThan(0);
    expect(screen.getByText(/Gate Mode defaults to BUILT_IN/)).toBeInTheDocument();
  });

  it("labels the demo exchange rates with their as-of date", () => {
    render(<GuidePage />);
    fireEvent.click(tab("How Numbers Are Calculated"));
    expect(screen.getByText(/1,290,686\.40/)).toBeInTheDocument();
    expect(screen.getAllByText(/as of 2026-12-16/).length).toBeGreaterThan(0);
    fireEvent.click(tab("Glossary"));
    expect(screen.getByText(/INR 0\.010860, EUR 1\.075572, GBP 1\.283929/)).toBeInTheDocument();
  });

  it("keeps the Presentations tab available", () => {
    render(<GuidePage />);
    expect(tab("Presentations")).toBeInTheDocument();
  });

  it("lists the Decision Companion glossary group and its terms", () => {
    render(<GuidePage />);
    fireEvent.click(tab("Glossary"));

    expect(
      screen.getByRole("heading", { name: "Decision Companion" }),
    ).toBeInTheDocument();
    [
      "IRR",
      "Gross Margin",
      "Variance",
      "Premiere Categorisation",
      "Approval Routing Preview",
      "Benchmark Verdict",
      "Finalised-Figures Verdict",
      "Meeting Pack",
      "Gate Mode",
      "Integration Interface",
      "REMODELED / FIGURES_ONLY",
      "Illustrative label",
    ].forEach((term) =>
      expect(screen.getByText(term, { selector: "dt" })).toBeInTheDocument(),
    );
  });
});
