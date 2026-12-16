# CineROI AI - Presentation Decks (Speaker Notes)

Two self-contained HTML decks. Each is one file with no assets, so it opens in any browser with no install, login or internet.

| Deck | File | Slides | Use it to |
|---|---|---|---|
| **The short pitch** | `presentation/index.html` | 13 | Sell the idea: one memorable interactive moment (drag the price, watch the verdict flip). |
| **The full capabilities tour** | `presentation/capabilities.html` | 21 | Walk someone through the whole product, screen by screen, with real screenshots. |

**Where to open them**
- **Inside the app:** How It Works > **Presentations** tab. Play a deck inline or open it full screen. In the app the portal button opens the app's own dashboard.
- **Public (GitHub Pages):** <https://vasistasandeep.github.io/GreenlightIQ/presentation/> (pitch) and <https://vasistasandeep.github.io/GreenlightIQ/presentation/capabilities.html> (tour).
- **As a file:** attach the `.html` to email / Slack / Teams; the recipient double-clicks it.

## Controls (both decks)
- **Navigate:** the bottom nav bar (Home / prev / next / click any dot to jump / slide counter). Also arrow keys, clicking the far-left or far-right of the screen, or swiping on a phone or tablet.
- **Expand cards:** click any card with a > chevron to reveal more. Clicking a card does not advance the slide.
- **Full screen:** press **F**.
- Sliders and buttons (pitch deck slide 5) are fully interactive; arrow keys there move the slider, not the slide.

## The figures in the decks (all from the demo sample slate, not production data)
These match what a freshly started demo shows on the dashboard.

| Figure | Value |
|---|---|
| Titles in the pipeline | 15 |
| Active pipeline value | $113.6M (shown as $114M on the slides; exchange rates as of 2026-12-16) |
| Average LTV-to-Cost | 3.48x |
| GREENLIGHT / NEGOTIATE HARD / PASS | 7 / 3 / 5 |
| The Ledger (verdict-machine title) | $9.5M asking: CPVH 0.2375 vs 0.18, LTV-to-Cost 2.90x vs 3.2x, churn 1.60% vs 1.5%, payback 15 vs 12 months |
| The Ledger's negotiation target | $7.2M ceiling, a 24.2% implied discount |
| Viewing-hours model, before -> after fitting | WAPE 0.99 -> 0.39 (about 60% lower), MAPE 99% -> 33%, false greenlights 0 -> 0 (source: `database/kpi_dataset/fit_report.md`) |
| High-budget sign-off line | GREENLIGHTs above $25M need CCO and CFO approval |

If the dashboard shows different numbers (for example after you evaluate extra titles in Asset Studio), reset to the clean seed with `docker compose down -v` then `docker compose up -d --build` before presenting.

# The short pitch (`presentation/index.html`)

## The interactive moments
- **Slide 5 - Verdict Machine (the star).** Hand someone the mouse. Drag the price of *The Ledger* down from $9.5M. The four checks recompute live and the badges flip. At **$7.2M it turns GREENLIGHT**, its negotiation ceiling in the demo. Use "Jump to target deal" to show it instantly. This one slide teaches the whole product.
- **Slides 2, 3, 4, 8, 10, 11 - click-to-reveal cards.** Do not read them aloud; click one and let the reveal do the talking.

## Flow (13 slides)
1. Title - the hook. "In two slides you'll run a verdict yourself."
2. Problem - click the three pain cards.
3. Big idea - the credit-check analogy; click the three verdicts.
4. Four checks - click each. Punchline: three are about price, one is the title itself.
5. **Verdict Machine** - DRAG THE PRICE. Let them play.
6. Explainable AI - the trust pillars (consistent / explainable / auditable / reproducible).
7. The demo at a glance - stat cards count up (15 titles / $114M / 3.48x / 7-3-5).
8. What-If - the negotiation-room sandbox; click the three cards.
9. Keeps itself honest - backtest, recalibrate, govern.
10. The learning layer, measured - WAPE 0.99 -> 0.39, MAPE 99% -> 33%, false greenlights stay at 0. Be upfront: a synthetic open-data proxy dataset, and the fitted version is left inactive by default. The point: the learning layer helps but never becomes the gate.
11. The AI stack - Perception, Learning, Decision, Conversational. The AI understands the content and explains the call; the decision stays transparent and auditable.
12. **Open the live demo portal** - the call to action: stop reading, go click it.
13. Close - repeat the one-liner. Links to the capabilities tour.

## If someone asks "is this really AI?"
Yes, and the best kind for betting millions: **explainable, decision-grade AI**. The AI reads and understands the content (Perception AI), and the Copilot explains every call in plain English (Conversational AI). What sets it apart is that the decision layer is transparent and auditable: you can trace any verdict to the exact number and reproduce it on demand.

## The two lines to leave in the room
- "It's a credit check for content deals - buy, haggle, or walk away, with the receipts."
- "Explainable, decision-grade AI - it understands the content, explains the call, and shows its work every time."

# The full capabilities tour (`presentation/capabilities.html`)

For future users and prospects who want to see *everything* the product does. Same controls and look as the pitch deck.

## Flow (21 slides)
1. Title - "Everything it can do, one screen at a time." Sets the demo-build expectation.
2. What it is - the credit-check one-liner and the three verdicts.
3. The journey - four stations (Ingest -> Understand -> Decide -> Defend).
4. Three ways in - single title, whole slate (CSV/JSON), drop a pitch PDF. Click each.
5. Advanced drivers - optional sequel/franchise, buzz-level momentum (stage-gated) and macro facts; plus the five one-click Quick Presets that fill the whole form. Click each.
6. **Live screen: Asset Studio** - the intake form.
7. Dashboard - portfolio at a glance; stat cards count up; search / filter / sort / shareable URL.
8. **Live screen: the dashboard** - the real KPIs and pipeline grid.
9. The four checks - efficiency, return, stickiness, payback. Click each.
10. Title deep-dive - scorecard, deal stage, one-page PDF, history, what-if, explain. Click each.
11. **Live screen: title deep-dive** - The Ledger: NEGOTIATE HARD, radar, negotiation playbook ($7.2M ceiling, 24.2% discount).
12. What-If Explorer - bear/bull, target deal, shareable link.
13. Backtest Studio - backtest, recalibrate into an immutable version, version catalog. Click each.
14. **Live screen: Backtest Studio** - ground truth, calibration, version catalog, sign-off.
15. Governance - the $25M two-signature sign-off gate and the audit trail.
16. CineROI Copilot - the grounded assistant across the app.
17. The AI stack - Perception / Learning / Decision / Conversational. Click each layer.
18. Trust - consistent, explainable, auditable, reproducible, honest.
19. Works everywhere - responsive, keyboard / accessibility, link-native.
20. Open the live demo portal - the call to action.
21. Close - "One engine, from pitch to sign-off." Links to the short pitch.

## Presenting tips
- Let the **click-to-reveal cards** carry slides 4, 5, 9, 10, 12, 13, 17: click, do not read.
- Be upfront on slides 1 and 7: this is a **demo build on a sample slate**; figures are illustrative.
- The four "Live screen" slides are real captures of the running app on the clean seed. If the product UI changes materially, recapture them.

# Setting the "Open the live demo portal" link
Each deck reads its target from one constant near the top of the inline `<script>`:
```js
// currently set to a live ngrok tunnel for demos:
const PORTAL_URL = "https://overlabor-stumbling-praising.ngrok-free.dev";
```
- **Inside the app** (`?app=1`, set automatically by the Presentations tab): the button opens the app's own dashboard and `PORTAL_URL` is ignored.
- **On GitHub Pages or as a file:** the button uses `PORTAL_URL`. A temporary tunnel only works while a demo is running, and an ngrok URL changes whenever the tunnel restarts, so re-paste it and push before each live demo. The slide shows an amber note under temporary (ngrok/localhost) links.
- **Sharing for later reading:** set `PORTAL_URL` to `""`. The button then shows "Portal opens during a live demo" instead of a dead link.

# Keeping the in-app copies in sync
The decks live in `presentation/` (source of truth, published on Pages). The app serves copies from `frontend/public/presentations/`. After editing a deck, run `npm run sync:presentations` in `frontend/`. A test fails if a copy drifts from its source, if the slide counts on the Presentations tab are wrong, or if the two decks quote different dashboard figures.

# PDF fallback
Browser Print -> Save as PDF loses all interactivity; use it only for read-only recipients.