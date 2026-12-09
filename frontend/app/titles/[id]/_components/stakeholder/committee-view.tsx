"use client";

/** Committee view: Routing_Preview (advisory) and Meeting_Pack download (R7, R9.1). */

import { useState } from "react";

import { ApiError, api } from "@/lib/api-client";
import type { CompanionBundle } from "@/lib/types";
import { formatNumber } from "../format";
import { Card, FigureValue, SectionErrorNote, sectionError } from "./shared";

export function CommitteeView({ bundle, titleId }: { bundle: CompanionBundle; titleId: string }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const r = bundle.routing_preview;

  async function download() {
    setBusy(true);
    setError(null);
    try {
      const { blob, filename } = await api.downloadMeetingPack(titleId);
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    } catch (err) {
      setError(
        err instanceof ApiError
          ? (err.envelope?.message ?? err.message)
          : err instanceof Error
            ? err.message
            : "Meeting pack download failed.",
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card title="Committee view" testId="committee-view">
      {r ? (
        <>
          <p className="mb-3 rounded border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs text-amber-200">
            {r.label}
          </p>
          <dl className="grid grid-cols-2 gap-x-6 gap-y-2 text-sm">
            <dt className="text-slate-400">Approval tier</dt>
            <dd className="font-semibold text-slate-100">{r.tier.name}</dd>
            <dt className="text-slate-400">Amount (INR)</dt>
            <dd>
              <FigureValue value={r.inr_amount} reasonCode="INR_AMOUNT_UNAVAILABLE" format={(v) => formatNumber(v, 0)} />
            </dd>
            <dt className="text-slate-400">Exchange rate</dt>
            <dd>
              <FigureValue value={r.rate} format={(v) => formatNumber(v, 4)} />
              <span className="ml-2 text-xs text-slate-500">
                {r.rate_source} · {r.rate_date}
              </span>
            </dd>
          </dl>
          <ol className="mt-3 list-decimal space-y-1 pl-5 text-sm text-slate-200">
            {r.tier.steps.map((s, i) => (
              <li key={i}>
                {s.role_label} <span className="text-xs text-slate-500">({s.kind})</span>
              </li>
            ))}
          </ol>
        </>
      ) : (
        <p className="text-sm text-slate-400">No routing preview available.</p>
      )}
      <SectionErrorNote error={sectionError(bundle, "routing_preview")} />
      <div className="no-print mt-4">
        <button
          type="button"
          onClick={() => void download()}
          disabled={busy}
          className="rounded-lg border border-slate-700 px-3 py-1.5 text-sm font-medium text-slate-200 hover:bg-slate-800 disabled:opacity-50"
        >
          {busy ? "Preparing…" : "Download Meeting Pack"}
        </button>
        {error ? (
          <p role="alert" className="mt-2 text-sm text-red-400">
            {error}
          </p>
        ) : null}
      </div>
    </Card>
  );
}
