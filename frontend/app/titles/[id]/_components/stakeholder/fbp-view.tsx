"use client";

/**
 * FBP view: finalised-figures form, benchmark-versus-finalised table with
 * Variance, and the side-by-side Verdict_Comparison (R4, R25.3, R25.4).
 */

import Link from "next/link";
import { useState, type FormEvent } from "react";

import { RecommendationBadge } from "@/components/recommendation-badge";
import { ApiError, api } from "@/lib/api-client";
import type { CompanionBundle, FinalisedInputsRequest } from "@/lib/types";
import { formatNumber, formatUsd, guardrailLabel } from "../format";
import { Card, FigureValue, SectionErrorNote, SourceTag, irrAnnual, irrReason, pct, sectionError } from "./shared";

const FIELDS: { name: keyof FinalisedInputsRequest; label: string }[] = [
  { name: "cost", label: "Finalised cost" },
  { name: "currency", label: "Currency" },
  { name: "revenue", label: "Revenue (basis, USD)" },
  { name: "projected_viewing_hours", label: "Projected viewing hours" },
  { name: "churn_reduction_pct", label: "Churn reduction %" },
  { name: "monthly_margin", label: "Monthly margin" },
  { name: "programming_total_score", label: "Programming total score (0-100)" },
];

function FinalisedForm({
  titleId,
  onSaved,
}: {
  titleId: string;
  onSaved: (b: CompanionBundle) => void;
}) {
  const [values, setValues] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function save(e: FormEvent) {
    e.preventDefault();
    const body: Record<string, string> = {};
    for (const f of FIELDS) {
      const v = (values[f.name] ?? "").trim();
      if (v) body[f.name] = v;
    }
    if (Object.keys(body).length === 0) {
      setError("Enter at least one finalised figure.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      onSaved(await api.submitFinalisedInputs(titleId, body as FinalisedInputsRequest));
      setValues({});
    } catch (err) {
      setError(
        err instanceof ApiError
          ? (err.envelope?.message ?? err.message)
          : err instanceof Error
            ? err.message
            : "Could not save finalised figures.",
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={(e) => void save(e)} className="mb-5 grid grid-cols-1 gap-3 sm:grid-cols-2" aria-label="Finalised figures">
      {FIELDS.map((f) => (
        <label key={f.name} className="flex flex-col gap-1 text-xs text-slate-400">
          {f.label}
          <input
            name={f.name}
            value={values[f.name] ?? ""}
            onChange={(e) => setValues((p) => ({ ...p, [f.name]: e.target.value }))}
            inputMode={f.name === "currency" ? "text" : "decimal"}
            className="rounded border border-slate-700 bg-slate-950 px-2 py-1.5 text-sm text-slate-100"
          />
        </label>
      ))}
      <div className="sm:col-span-2">
        <button
          type="submit"
          disabled={busy}
          className="rounded-lg bg-emerald-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-emerald-500 disabled:opacity-50"
        >
          {busy ? "Saving…" : "Save finalised figures"}
        </button>
        {error ? (
          <p role="alert" className="mt-2 text-sm text-red-400">
            {error}
          </p>
        ) : null}
      </div>
    </form>
  );
}

export function FbpView({
  bundle,
  titleId,
  canEdit,
  onSaved,
}: {
  bundle: CompanionBundle;
  titleId: string;
  canEdit: boolean;
  onSaved: (b: CompanionBundle) => void;
}) {
  const fin = bundle.finance;
  const cmp = bundle.verdict_comparison;
  const usd = (v: number) => formatUsd(v);
  const num = (v: number) => formatNumber(v, 2);

  return (
    <Card title="FBP view" testId="fbp-view">
      {canEdit ? (
        <FinalisedForm titleId={titleId} onSaved={onSaved} />
      ) : (
        <p className="mb-4 text-xs text-slate-500">
          Your role cannot record finalised figures. The comparison below is read-only.
        </p>
      )}

      {fin ? (
        <table className="w-full text-sm">
          <caption className="sr-only">Benchmark versus finalised figures</caption>
          <thead>
            <tr className="text-left text-xs text-slate-500">
              <th className="py-1">Figure</th>
              <th className="py-1 text-right">Benchmark</th>
              <th className="py-1 text-right">Finalised</th>
              <th className="py-1 text-right">Variance</th>
              <th className="py-1 text-right">Variance %</th>
            </tr>
          </thead>
          <tbody>
            {(
              [
                ["cost", "Cost", fin.benchmark.cost_usd, fin.finalised?.cost_usd, usd],
                ["revenue_basis", "Revenue basis", fin.benchmark.revenue_basis_usd, fin.finalised?.revenue_basis_usd, usd],
              ] as const
            ).map(([key, label, b, f, fmt]) => (
              <tr key={key}>
                <th className="py-1 text-left font-normal text-slate-300">{label}</th>
                <td className="py-1 text-right"><FigureValue value={b} format={fmt} /></td>
                <td className="py-1 text-right"><FigureValue value={f} format={fmt} /></td>
                <VarianceCells bundle={bundle} k={key} />
              </tr>
            ))}
            <tr>
              <th className="py-1 text-left font-normal text-slate-300">Gross margin</th>
              <td className="py-1 text-right">
                <FigureValue value={fin.benchmark.gross_margin.value} reasonCode={fin.benchmark.gross_margin.reason_code} format={pct} />
                <SourceTag source={fin.benchmark.gross_margin_figure_source} label={fin.benchmark.gross_margin_label} />
              </td>
              <td className="py-1 text-right">
                {fin.finalised ? (
                  <>
                    <FigureValue value={fin.finalised.gross_margin.value} reasonCode={fin.finalised.gross_margin.reason_code} format={pct} />
                    <SourceTag source={fin.finalised.gross_margin_figure_source} label={fin.finalised.gross_margin_label} />
                  </>
                ) : (
                  "—"
                )}
              </td>
              <VarianceCells bundle={bundle} k="gross_margin" />
            </tr>
            <tr>
              <th className="py-1 text-left font-normal text-slate-300">IRR (annual)</th>
              <td className="py-1 text-right">
                <FigureValue value={irrAnnual(fin.benchmark)} reasonCode={irrReason(fin.benchmark)} format={pct} />
                <SourceTag source={fin.benchmark.irr_figure_source} label={fin.benchmark.irr_label} />
              </td>
              <td className="py-1 text-right">
                {fin.finalised ? (
                  <>
                    <FigureValue value={irrAnnual(fin.finalised)} reasonCode={irrReason(fin.finalised)} format={pct} />
                    <SourceTag source={fin.finalised.irr_figure_source} label={fin.finalised.irr_label} />
                  </>
                ) : (
                  "—"
                )}
              </td>
              <VarianceCells bundle={bundle} k="irr" />
            </tr>
          </tbody>
        </table>
      ) : (
        <p className="text-sm text-slate-400">No finance figures available.</p>
      )}
      <SectionErrorNote error={sectionError(bundle, "finance")} />

      {cmp ? (
        <div className="mt-6" data-testid="verdict-comparison">
          <p className="mb-2 rounded border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs text-amber-200">
            {cmp.label}
          </p>
          <div className="mb-3 grid grid-cols-2 gap-4 text-sm">
            <div>
              <p className="mb-1 text-xs text-slate-500">Benchmark verdict</p>
              <RecommendationBadge status={cmp.benchmark.verdict} />
            </div>
            <div>
              <p className="mb-1 text-xs text-slate-500">Finalised-figures verdict</p>
              <RecommendationBadge status={cmp.finalised.verdict} />
            </div>
          </div>
          <table className="w-full text-sm">
            <caption className="sr-only">Per-check deltas</caption>
            <thead>
              <tr className="text-left text-xs text-slate-500">
                <th className="py-1">Check</th>
                <th className="py-1 text-right">Benchmark</th>
                <th className="py-1 text-right">Finalised</th>
                <th className="py-1 text-right">Delta</th>
              </tr>
            </thead>
            <tbody>
              {cmp.deltas.map((d) => (
                <tr key={d.name}>
                  <th className="py-1 text-left font-normal text-slate-300">{guardrailLabel(d.name)}</th>
                  <td className="py-1 text-right">
                    <FigureValue value={d.benchmark_value} format={num} />{" "}
                    <span className="text-xs text-slate-500">{d.benchmark_passed ? "pass" : "breach"}</span>
                  </td>
                  <td className="py-1 text-right">
                    <FigureValue value={d.finalised_value} format={num} />{" "}
                    <span className="text-xs text-slate-500">
                      {d.finalised_passed === null ? "" : d.finalised_passed ? "pass" : "breach"}
                    </span>
                  </td>
                  <td className="py-1 text-right"><FigureValue value={d.delta} format={num} /></td>
                </tr>
              ))}
            </tbody>
          </table>
          {cmp.unapplied_figures.length > 0 ? (
            <ul className="mt-2 text-xs text-slate-400">
              {cmp.unapplied_figures.map((u) => (
                <li key={u.field}>
                  {u.field}: not applied ({u.reason_code})
                </li>
              ))}
            </ul>
          ) : null}
        </div>
      ) : null}

      <p className="no-print mt-5 text-sm">
        <Link href={`/titles/${titleId}?tab=what-if`} className="text-emerald-300 underline hover:text-emerald-200">
          Explore sensitivity in the What-If explorer
        </Link>
      </p>
    </Card>
  );
}

function VarianceCells({ bundle, k }: { bundle: CompanionBundle; k: string }) {
  const v = bundle.finance?.variance?.[k];
  return (
    <>
      <td className="py-1 text-right">
        <FigureValue value={v?.absolute} reasonCode={v?.reason_code} format={(n) => formatNumber(n, 2)} />
      </td>
      <td className="py-1 text-right">
        <FigureValue value={v?.percent} reasonCode={v?.reason_code} format={(n) => `${n.toFixed(2)}%`} />
      </td>
    </>
  );
}
