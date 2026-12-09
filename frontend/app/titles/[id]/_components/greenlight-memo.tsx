/**
 * GreenlightMemo (Deal Decision Support, Investment Committee one-pager).
 *
 * A print-targeted executive brief rendered off-screen in normal viewing and
 * revealed by the browser's print dialog (see the `@media print` rules keyed on
 * `#greenlight-memo` in globals.css). It composes the recommendation, the four
 * guardrail checks, the dominant factor, the negotiation playbook, and a sign-off
 * block into a clean, paper-friendly layout a buyer can take into a Greenlight /
 * Investment Committee meeting.
 *
 * Decimal values arrive as JSON strings and are coerced before formatting.
 */

"use client";

import { useEffect, useState } from "react";

import { api } from "@/lib/api-client";
import type {
  CompanionBundle,
  CompanionFinanceSide,
  ValuationScorecard,
} from "@/lib/types";
import { recommendationLabel } from "@/components/recommendation-badge";
import {
  formatMultiple,
  formatNumber,
  formatPercent,
  formatUsd,
  guardrailLabel,
  toNumber,
} from "./format";

export interface GreenlightMemoProps {

  titleId: string;
  scorecard: ValuationScorecard;
  /**
   * Optional Decision Companion bundle. When omitted the memo fetches it itself;
   * if that fails the companion section is simply left out.
   */
  companion?: CompanionBundle | null;
}

const CATEGORY_LABEL: Record<string, string> = { A_PLUS: "A+", A: "A", B: "B", C: "C" };

function pct(value: number | null | undefined): string | null {
  return value === null || value === undefined ? null : `${(value * 100).toFixed(1)}%`;
}

interface CompanionRow {
  key: string;
  label: string;
  value: string;
  source: string;
  note?: string | null;
}

/** Build the companion rows; items that are not available are omitted (never shown as 0). */
export function companionRows(bundle: CompanionBundle | null | undefined): CompanionRow[] {
  const rows: CompanionRow[] = [];
  if (!bundle) return rows;
  const cat = bundle.category;
  if (cat?.value) {
    rows.push({
      key: "category",
      label: "Premiere category",
      value: CATEGORY_LABEL[cat.value] ?? cat.value,
      source: cat.score_source,
    });
  }
  const fin = bundle.finance;
  const side: CompanionFinanceSide | null = fin ? (fin.finalised ?? fin.benchmark) : null;
  if (side) {
    const irr = pct(side.irr?.annual_rate);
    if (irr !== null) {
      rows.push({
        key: "irr",
        label: "IRR",
        value: irr,
        source: side.irr_figure_source,
        note: side.irr_figure_source === "BENCHMARK" ? side.irr_label : null,
      });
    }
    const gm = pct(side.gross_margin?.value);
    if (gm !== null) {
      rows.push({
        key: "gm",
        label: "Gross margin",
        value: gm,
        source: side.gross_margin_figure_source,
        note: side.gross_margin_figure_source === "BENCHMARK" ? side.gross_margin_label : null,
      });
    }
  }
  if (fin?.finalised) {
    for (const [name, label] of [
      ["cost", "Cost variance"],
      ["revenue_basis", "Revenue variance"],
      ["gross_margin", "Gross margin variance"],
      ["irr", "IRR variance"],
    ] as const) {
      const v = fin.variance?.[name];
      const p = pct(v?.percent);
      const abs = v?.absolute;
      if (p !== null) {
        rows.push({ key: `var-${name}`, label, value: p, source: "FINALISED vs BENCHMARK" });
      } else if (abs !== null && abs !== undefined) {
        rows.push({
          key: `var-${name}`,
          label,
          value: formatNumber(abs),
          source: "FINALISED vs BENCHMARK",
        });
      }
    }
  }
  return rows;
}

export function GreenlightMemo({ titleId, scorecard, companion }: GreenlightMemoProps) {
  const [fetched, setFetched] = useState<CompanionBundle | null>(null);
  useEffect(() => {
    if (companion !== undefined) return;
    let cancelled = false;
    api
      .getCompanion(titleId)
      .then((b) => {
        if (!cancelled) setFetched(b);
      })
      .catch(() => {
        if (!cancelled) setFetched(null);
      });
    return () => {
      cancelled = true;
    };
  }, [titleId, companion]);
  const bundle = companion !== undefined ? companion : fetched;
  const rows = companionRows(bundle);
  const routing = bundle?.routing_preview ?? null;
  const checks = scorecard.explanation?.checks ?? [];
  const levers = scorecard.counter_proposal_levers ?? [];
  const isGreenlight = scorecard.recommendation_status === "GREENLIGHT";
  const generated = new Date().toISOString().slice(0, 10);

  return (
    <div
      id="greenlight-memo"
      aria-hidden="true"
      className="pointer-events-none absolute left-[-9999px] top-0"
    >
      <h1 style={{ fontSize: "20px", fontWeight: 700, marginBottom: "2px" }}>
        Greenlight Memo
      </h1>
      <p style={{ fontSize: "12px", marginBottom: "12px" }}>
        Title ID {titleId} &bull; Generated {generated} &bull; Recommendation:{" "}
        <strong>{recommendationLabel(scorecard.recommendation_status)}</strong>
      </p>

      <h2 style={{ fontSize: "13px", fontWeight: 700, margin: "10px 0 4px" }}>
        Financial Summary
      </h2>
      <table style={{ width: "100%", fontSize: "12px", borderCollapse: "collapse" }}>
        <tbody>
          <tr>
            <td>CPVH</td>
            <td style={{ textAlign: "right" }}>{formatNumber(scorecard.calculated_cpvh)}</td>
            <td>LTV-to-Cost</td>
            <td style={{ textAlign: "right" }}>{formatMultiple(scorecard.ltv_to_cost_multiple)}</td>
          </tr>
          <tr>
            <td>Churn reduction</td>
            <td style={{ textAlign: "right" }}>{formatPercent(scorecard.churn_reduction_pct)}</td>
            <td>Payback horizon</td>
            <td style={{ textAlign: "right" }}>
              {scorecard.payback_horizon_months ?? "-"} mo
            </td>
          </tr>
          <tr>
            <td>Normalized cost</td>
            <td style={{ textAlign: "right" }}>{formatUsd(scorecard.normalized_cost_usd)}</td>
            <td>Dominant factor</td>
            <td style={{ textAlign: "right" }}>
              {guardrailLabel(scorecard.explanation?.dominant_factor ?? null)}
            </td>
          </tr>
        </tbody>
      </table>

      <h2 style={{ fontSize: "13px", fontWeight: 700, margin: "12px 0 4px" }}>
        Guardrail Checks
      </h2>
      <table style={{ width: "100%", fontSize: "12px", borderCollapse: "collapse" }}>
        <thead>
          <tr style={{ borderBottom: "1px solid #cbd5e1", textAlign: "left" }}>
            <th>Check</th>
            <th style={{ textAlign: "right" }}>Computed</th>
            <th style={{ textAlign: "right" }}>Threshold</th>
            <th style={{ textAlign: "right" }}>Status</th>
          </tr>
        </thead>
        <tbody>
          {checks.map((c) => (
            <tr key={c.name} style={{ borderBottom: "1px solid #e2e8f0" }}>
              <td>{guardrailLabel(c.name)}</td>
              <td style={{ textAlign: "right" }}>{formatNumber(c.computed_value)}</td>
              <td style={{ textAlign: "right" }}>{formatNumber(c.threshold)}</td>
              <td style={{ textAlign: "right" }}>{c.passed ? "Passed" : "Breached"}</td>
            </tr>
          ))}
        </tbody>
      </table>

      {!isGreenlight && toNumber(scorecard.target_purchase_ceiling_usd) !== null ? (
        <>
          <h2 style={{ fontSize: "13px", fontWeight: 700, margin: "12px 0 4px" }}>
            Negotiation Playbook
          </h2>
          <p style={{ fontSize: "12px", margin: "0 0 4px" }}>
            Target purchase ceiling{" "}
            <strong>{formatUsd(scorecard.target_purchase_ceiling_usd)}</strong>
            {toNumber(scorecard.implied_discount_pct) !== null ? (
              <>
                {" "}
                (implied discount {formatPercent(scorecard.implied_discount_pct)})
              </>
            ) : null}
          </p>
          {levers.length > 0 ? (
            <ul style={{ fontSize: "12px", margin: "4px 0", paddingLeft: "18px" }}>
              {levers.map((lv) => (
                <li key={lv.name}>
                  <strong>{guardrailLabel(lv.name)}:</strong> {lv.message}
                </li>
              ))}
            </ul>
          ) : null}
        </>
      ) : null}

      {rows.length > 0 || routing ? (
        <>
          <h2 style={{ fontSize: "13px", fontWeight: 700, margin: "12px 0 4px" }}>
            Decision Companion
          </h2>
          {rows.length > 0 ? (
            <table style={{ width: "100%", fontSize: "12px", borderCollapse: "collapse" }}>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.key} style={{ borderBottom: "1px solid #e2e8f0" }}>
                    <td>{r.label}</td>
                    <td style={{ textAlign: "right" }}>
                      {r.value}
                      {r.note ? <em> ({r.note})</em> : null}
                    </td>
                    <td style={{ textAlign: "right", color: "#64748b" }}>Source: {r.source}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : null}
          {routing ? (
            <p style={{ fontSize: "12px", margin: "6px 0 0" }}>
              Routing preview: <strong>{routing.tier.name}</strong>
              {routing.inr_amount !== null ? (
                <> ({formatNumber(routing.inr_amount, 0)} INR)</>
              ) : null}{" "}
              <span style={{ color: "#64748b" }}>Source: {routing.rate_source}</span>
              <br />
              <em>{routing.label}</em>
            </p>
          ) : null}
        </>
      ) : null}

      <h2 style={{ fontSize: "13px", fontWeight: 700, margin: "12px 0 4px" }}>
        Executive Sign-Off
      </h2>
      <table style={{ width: "100%", fontSize: "12px", borderCollapse: "collapse" }}>
        <tbody>
          <tr style={{ borderBottom: "1px solid #e2e8f0" }}>
            <td style={{ padding: "16px 0 4px" }}>Chief Content Officer</td>
            <td style={{ textAlign: "right" }}>Signature / Date</td>
          </tr>
          <tr style={{ borderBottom: "1px solid #e2e8f0" }}>
            <td style={{ padding: "16px 0 4px" }}>Chief Financial Officer</td>
            <td style={{ textAlign: "right" }}>Signature / Date</td>
          </tr>
        </tbody>
      </table>

      <p style={{ fontSize: "10px", marginTop: "12px", color: "#64748b" }}>
        Generated by CineROI AI. Modeled figures are decision-support estimates,
        not a guarantee of outcome.
      </p>
    </div>
  );
}