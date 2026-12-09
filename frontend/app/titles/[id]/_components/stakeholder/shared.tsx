/**
 * Shared presentational helpers for the stakeholder views. Null figures never
 * render as 0: they show the backend reason code (or an em dash when none).
 */

import type { ReactNode } from "react";

import type {
  CompanionBundle,
  CompanionFinanceSide,
  CompanionSectionError,
  FigureSourceKind,
} from "@/lib/types";

export const CARD = "rounded-xl border border-slate-800 bg-slate-900/60 p-5";

export function Card({
  title,
  children,
  testId,
}: {
  title: string;
  children: ReactNode;
  testId?: string;
}) {
  return (
    <section className={CARD} data-testid={testId} aria-label={title}>
      <h2 className="mb-3 text-sm font-semibold uppercase tracking-wider text-slate-300">{title}</h2>
      {children}
    </section>
  );
}

export function titleCase(code: string): string {
  return code.replace(/_/g, " ");
}

/** A figure, or its reason code when the value is null (never 0). */
export function FigureValue({
  value,
  reasonCode,
  format,
}: {
  value: number | null | undefined;
  reasonCode?: string | null;
  format: (v: number) => string;
}) {
  if (value === null || value === undefined) {
    return (
      <span className="text-slate-500" data-testid="null-figure">
        {reasonCode ? reasonCode : "—"}
      </span>
    );
  }
  return <span className="tabular-nums">{format(value)}</span>;
}

/** Illustrative label for BENCHMARK figures, or the SUPPLIED source otherwise (25.3, 25.4). */
export function SourceTag({
  source,
  label,
}: {
  source: FigureSourceKind;
  label: string | null | undefined;
}) {
  if (source === "BENCHMARK") {
    return (
      <span className="ml-2 rounded border border-amber-500/40 bg-amber-500/10 px-1.5 py-0.5 text-[10px] font-medium text-amber-300">
        {label ?? "Illustrative"}
      </span>
    );
  }
  return (
    <span className="ml-2 rounded border border-sky-500/40 bg-sky-500/10 px-1.5 py-0.5 text-[10px] font-medium text-sky-300">
      SUPPLIED
    </span>
  );
}

/** IRR annual rate as a percentage (null stays null). */
export function irrAnnual(side: CompanionFinanceSide | null | undefined): number | null {
  return side?.irr?.annual_rate ?? null;
}

export function irrReason(side: CompanionFinanceSide | null | undefined): string | null {
  if (!side) return null;
  return side.irr?.reason_code ?? side.irr_error?.code ?? null;
}

export function pct(v: number): string {
  const p = Math.abs(v) <= 1 ? v * 100 : v;
  return `${p.toFixed(2)}%`;
}

export function SectionErrorNote({ error }: { error: CompanionSectionError | undefined }) {
  if (!error) return null;
  return (
    <p role="alert" className="mt-2 text-xs text-amber-300">
      {error.code}: {error.message}
    </p>
  );
}

export function sectionError(bundle: CompanionBundle, key: string) {
  return bundle.section_errors?.[key];
}
