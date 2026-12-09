"use client";

import { useCallback, useEffect, useState, type FormEvent } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import { AppShell } from "@/components/layout/top-nav";
import { api, ApiError } from "@/lib/api-client";
import { validateBuckets } from "@/lib/reports-buckets";
import type {
  AccuracyGranularity,
  AccuracyReport,
  FunnelReport,
  ReportStamp,
  TurnaroundReport,
} from "@/lib/types";

/**
 * Assurance reports (`/reports`, R12, R13, R14, R19.5, R19.6).
 *
 * Three read-only reports, each loaded independently so one failure does not
 * hide the others: the success funnel (verdict x deal stage), the predicted
 * versus actual accuracy trend, and stage turnaround with ageing buckets. Every
 * report shows its model version stamp. Missing values render as an em dash
 * with a reason, never as zero.
 */

const DASH = "\u2014";

function errorMessage(err: unknown): string {
  if (err instanceof ApiError) return err.envelope?.message ?? err.message;
  return "Something went wrong. Please try again.";
}

function formatDuration(seconds: number | null): string {
  if (seconds === null) return DASH;
  if (seconds < 60) return `${Math.round(seconds)}s`;
  if (seconds < 3600) return `${(seconds / 60).toFixed(1)}m`;
  if (seconds < 86400) return `${(seconds / 3600).toFixed(1)}h`;
  return `${(seconds / 86400).toFixed(1)}d`;
}

function formatRatio(value: number | null | undefined): string {
  return value === null || value === undefined ? DASH : `${(value * 100).toFixed(1)}%`;
}

function StampLine({ stamp }: { stamp: ReportStamp }) {
  return (
    <p className="text-xs text-slate-400" data-testid="report-stamp">
      Model version:{" "}
      <span className="font-mono text-slate-200">
        {stamp.model_version_stamp ?? `${DASH} (no model version recorded)`}
      </span>{" "}
      · Config: {stamp.config_source}
    </p>
  );
}

function Section({
  title,
  stamp,
  children,
}: {
  title: string;
  stamp?: ReportStamp;
  children: React.ReactNode;
}) {
  return (
    <section className="rounded-lg border border-slate-800 bg-slate-900/50 p-5">
      <h2 className="text-lg font-semibold text-slate-100">{title}</h2>
      {stamp ? <StampLine stamp={stamp} /> : null}
      <div className="mt-4">{children}</div>
    </section>
  );
}

const inputClass =
  "rounded-md border border-slate-700 bg-slate-950 px-2 py-1 text-sm text-slate-100";
const buttonClass =
  "rounded-md bg-emerald-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-emerald-500 disabled:opacity-50";

function FunnelSection() {
  const [startDate, setStartDate] = useState("");
  const [endDate, setEndDate] = useState("");
  const [report, setReport] = useState<FunnelReport | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  const load = useCallback(async (start: string, end: string) => {
    setLoading(true);
    setError(null);
    try {
      setReport(
        await api.getFunnel({
          ...(start ? { start: `${start}T00:00:00+00:00` } : {}),
          ...(end ? { end: `${end}T23:59:59+00:00` } : {}),
        }),
      );
    } catch (err) {
      setReport(null);
      setError(errorMessage(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load("", "");
  }, [load]);

  function onSubmit(e: FormEvent) {
    e.preventDefault();
    if (startDate && endDate && startDate > endDate) {
      setError("Start date must not be after end date.");
      return;
    }
    void load(startDate, endDate);
  }

  const verdicts = report ? Object.keys(report.counts) : [];
  const stages = report
    ? Array.from(new Set(verdicts.flatMap((v) => Object.keys(report.counts[v]))))
    : [];

  return (
    <Section title="Success funnel" stamp={report?.stamp}>
      <form onSubmit={onSubmit} className="mb-4 flex flex-wrap items-end gap-3">
        <label className="text-xs text-slate-400">
          From
          <input
            type="date"
            className={`${inputClass} ml-2`}
            value={startDate}
            onChange={(e) => setStartDate(e.target.value)}
          />
        </label>
        <label className="text-xs text-slate-400">
          To
          <input
            type="date"
            className={`${inputClass} ml-2`}
            value={endDate}
            onChange={(e) => setEndDate(e.target.value)}
          />
        </label>
        <button type="submit" className={buttonClass} disabled={loading}>
          Apply range
        </button>
      </form>
      {error ? (
        <p role="alert" className="text-sm text-red-400">
          {error}
        </p>
      ) : null}
      {loading ? <p className="text-sm text-slate-400">Loading funnel…</p> : null}
      {!loading && report && report.total === 0 ? (
        <p className="text-sm text-slate-400">
          No titles have a recorded verdict in this period, so there is nothing to show yet.
        </p>
      ) : null}
      {!loading && report && report.total > 0 ? (
        <div className="overflow-x-auto">
          <table className="w-full text-left text-sm" aria-label="Success funnel">
            <thead className="text-slate-400">
              <tr>
                <th className="py-1 pr-4">Verdict</th>
                {stages.map((s) => (
                  <th key={s} className="py-1 pr-4">
                    {s}
                  </th>
                ))}
                <th className="py-1 pr-4">Share of total ({report.total})</th>
              </tr>
            </thead>
            <tbody>
              {verdicts.map((v) => (
                <tr key={v} className="border-t border-slate-800">
                  <td className="py-1 pr-4 font-medium text-slate-200">{v}</td>
                  {stages.map((s) => (
                    <td key={s} className="py-1 pr-4">
                      {report.counts[v][s] ?? 0}
                    </td>
                  ))}
                  <td className="py-1 pr-4">{formatRatio(report.ratios[v])}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
    </Section>
  );
}

function AccuracySection() {
  const [granularity, setGranularity] = useState<AccuracyGranularity>("quarterly");
  const [report, setReport] = useState<AccuracyReport | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError(null);
    api
      .getAccuracy(granularity)
      .then((r) => {
        if (active) setReport(r);
      })
      .catch((err: unknown) => {
        if (!active) return;
        setReport(null);
        setError(errorMessage(err));
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [granularity]);

  const periods = report?.periods ?? [];
  const chartData = periods.map((p) => ({ period: p.period, mape: p.mape }));
  const hasMape = chartData.some((d) => d.mape !== null);

  return (
    <Section title="Prediction accuracy (MAPE)" stamp={report?.stamp}>
      <div className="mb-4 flex gap-2" role="group" aria-label="Granularity">
        {(["monthly", "quarterly"] as const).map((g) => (
          <button
            key={g}
            type="button"
            aria-pressed={granularity === g}
            onClick={() => setGranularity(g)}
            className={`rounded-md border px-3 py-1 text-sm ${
              granularity === g
                ? "border-emerald-500 text-emerald-300"
                : "border-slate-700 text-slate-300"
            }`}
          >
            {g === "monthly" ? "Monthly" : "Quarterly"}
          </button>
        ))}
      </div>
      {error ? (
        <p role="alert" className="text-sm text-red-400">
          {error}
        </p>
      ) : null}
      {loading ? <p className="text-sm text-slate-400">Loading accuracy…</p> : null}
      {!loading && report && periods.length === 0 ? (
        <p className="text-sm text-slate-400">
          No predicted-versus-actual pairs have been recorded yet. Accuracy appears once
          actual outcomes are entered for predicted titles.
        </p>
      ) : null}
      {!loading && periods.length > 0 ? (
        <>
          {hasMape ? (
            <div className="h-64 w-full" data-testid="accuracy-chart">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={chartData}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#334155" />
                  <XAxis dataKey="period" stroke="#94a3b8" />
                  <YAxis stroke="#94a3b8" unit="%" />
                  <Tooltip />
                  <Bar dataKey="mape" name="MAPE %" fill="#10b981" />
                </BarChart>
              </ResponsiveContainer>
            </div>
          ) : (
            <p className="text-sm text-slate-400">
              MAPE is {DASH} for every period because the actual values were zero or missing,
              so no percentage error can be computed.
            </p>
          )}
          <table className="mt-4 w-full text-left text-sm" aria-label="Accuracy by period">
            <thead className="text-slate-400">
              <tr>
                <th className="py-1 pr-4">Period</th>
                <th className="py-1 pr-4">Titles</th>
                <th className="py-1 pr-4">MAPE</th>
                <th className="py-1 pr-4">Model versions</th>
              </tr>
            </thead>
            <tbody>
              {periods.map((p) => (
                <tr key={p.period} className="border-t border-slate-800">
                  <td className="py-1 pr-4">{p.period}</td>
                  <td className="py-1 pr-4">{p.count}</td>
                  <td className="py-1 pr-4">
                    {p.mape === null ? (
                      <span title="Undefined: actual value was zero or missing">
                        {DASH} <span className="text-xs text-slate-500">(actual zero or missing)</span>
                      </span>
                    ) : (
                      `${p.mape.toFixed(1)}%`
                    )}
                  </td>
                  <td className="py-1 pr-4 font-mono text-xs">
                    {p.model_versions.length ? p.model_versions.join(", ") : DASH}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      ) : null}
    </Section>
  );
}

function TurnaroundSection() {
  const [buckets, setBuckets] = useState("");
  const [bucketError, setBucketError] = useState<string | null>(null);
  const [report, setReport] = useState<TurnaroundReport | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  const load = useCallback(async (value: string) => {
    setLoading(true);
    setError(null);
    try {
      setReport(await api.getTurnaround(value.trim() || undefined));
    } catch (err) {
      setReport(null);
      setError(errorMessage(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load("");
  }, [load]);

  function onSubmit(e: FormEvent) {
    e.preventDefault();
    const problem = validateBuckets(buckets);
    setBucketError(problem);
    if (!problem) void load(buckets);
  }

  const hasStages = (report?.stages.length ?? 0) > 0;

  return (
    <Section title="Turnaround and ageing" stamp={report?.stamp}>
      <form onSubmit={onSubmit} className="mb-4 flex flex-wrap items-end gap-3">
        <label className="text-xs text-slate-400">
          Ageing buckets (days)
          <input
            type="text"
            className={`${inputClass} ml-2 w-32`}
            placeholder="7,30"
            value={buckets}
            onChange={(e) => setBuckets(e.target.value)}
            aria-invalid={bucketError ? true : undefined}
          />
        </label>
        <button type="submit" className={buttonClass} disabled={loading}>
          Apply buckets
        </button>
      </form>
      {bucketError ? (
        <p role="alert" className="mb-2 text-sm text-red-400">
          {bucketError}
        </p>
      ) : null}
      {error ? (
        <p role="alert" className="text-sm text-red-400">
          {error}
        </p>
      ) : null}
      {loading ? <p className="text-sm text-slate-400">Loading turnaround…</p> : null}
      {report ? (
        <p className="mb-3 rounded-md border border-slate-700 bg-slate-950 p-3 text-xs text-slate-300">
          {report.coverage_note}
        </p>
      ) : null}
      {!loading && report && !hasStages ? (
        <p className="text-sm text-slate-400">
          No stage transitions have been recorded ({report.transition_count} audit entries), so
          turnaround times are {DASH}. They appear once deal stages change with an audit entry.
        </p>
      ) : null}
      {!loading && report && hasStages ? (
        <table className="w-full text-left text-sm" aria-label="Stage turnaround">
          <thead className="text-slate-400">
            <tr>
              <th className="py-1 pr-4">Stage</th>
              <th className="py-1 pr-4">Count</th>
              <th className="py-1 pr-4">Median</th>
              <th className="py-1 pr-4">P90</th>
              <th className="py-1 pr-4">Min</th>
              <th className="py-1 pr-4">Max</th>
            </tr>
          </thead>
          <tbody>
            {report.stages.map((s) => (
              <tr key={s.stage} className="border-t border-slate-800">
                <td className="py-1 pr-4 font-medium text-slate-200">{s.stage}</td>
                <td className="py-1 pr-4">{s.count}</td>
                <td className="py-1 pr-4">{formatDuration(s.median_seconds)}</td>
                <td className="py-1 pr-4">{formatDuration(s.p90_seconds)}</td>
                <td className="py-1 pr-4">{formatDuration(s.min_seconds)}</td>
                <td className="py-1 pr-4">{formatDuration(s.max_seconds)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : null}
      {!loading && report && report.ageing.length > 0 ? (
        <div className="mt-5">
          <h3 className="mb-2 text-sm font-semibold text-slate-200">Ageing buckets</h3>
          <table className="w-full text-left text-sm" aria-label="Ageing buckets">
            <thead className="text-slate-400">
              <tr>
                <th className="py-1 pr-4">Time in current stage</th>
                <th className="py-1 pr-4">Titles</th>
              </tr>
            </thead>
            <tbody>
              {report.ageing.map((b) => (
                <tr key={b.label} className="border-t border-slate-800">
                  <td className="py-1 pr-4">{b.label}</td>
                  <td className="py-1 pr-4">{b.count}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
    </Section>
  );
}

export default function ReportsPage() {
  return (
    <AppShell>
      <div className="mb-6">
        <h1 className="text-2xl font-semibold text-slate-100">Assurance reports</h1>
        <p className="text-sm text-slate-400">
          Funnel, accuracy and turnaround reports, each stamped with the model version used.
        </p>
      </div>
      <div className="space-y-6">
        <FunnelSection />
        <AccuracySection />
        <TurnaroundSection />
      </div>
    </AppShell>
  );
}
