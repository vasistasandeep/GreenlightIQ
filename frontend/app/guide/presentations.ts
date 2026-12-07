/**
 * The presentation decks shown on the guide's "Presentations" tab.
 *
 * The decks are self-contained HTML files authored in the repo's top-level
 * `presentation/` folder (also published on GitHub Pages). Copies are served
 * from `public/presentations/` so they load same-origin inside the app, behind
 * any tunnel or proxy. `npm run sync:presentations` refreshes the copies, and a
 * test fails if a copy drifts from its source or if `slides` is out of date.
 */

export const PRESENTATION_BASE = "/presentations";

export interface DeckInfo {
  id: "pitch" | "tour";
  title: string;
  /** File name under /presentations (and under the repo's presentation/ folder). */
  file: string;
  /** Number of slides in the deck; verified against the file by a test. */
  slides: number;
  audience: string;
  length: string;
  blurb: string;
}

export const DECKS: DeckInfo[] = [
  {
    id: "pitch",
    title: "The short pitch",
    file: "index.html",
    slides: 13,
    audience: "Start here",
    length: "Quick and interactive",
    blurb:
      "The idea in a few minutes: why content deals need a credit check, the four money checks, and a live demo where you drag a price and watch the verdict flip.",
  },
  {
    id: "tour",
    title: "The full capabilities tour",
    file: "capabilities.html",
    slides: 21,
    audience: "Go deeper",
    length: "Self-paced walkthrough",
    blurb:
      "Everything the product does, screen by screen: intake, advanced drivers, the dashboard, the title deep-dive, the What-If Explorer, backtesting, governance and the Copilot, with real product screenshots.",
  },
];

/** Deck URL inside the app. `?app=1` tells the deck it is running in the portal. */
export function deckHref(deck: DeckInfo): string {
  return `${PRESENTATION_BASE}/${deck.file}?app=1`;
}