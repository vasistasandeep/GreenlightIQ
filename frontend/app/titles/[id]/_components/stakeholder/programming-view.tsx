"use client";

/** Programming view: suggested Premiere_Category with score, thresholds and source (R4, R23.5). */

import type { CompanionBundle } from "@/lib/types";
import { formatNumber } from "../format";
import { Card, FigureValue, SectionErrorNote, sectionError, titleCase } from "./shared";

const fmt = (v: number) => formatNumber(v, 2);

export function ProgrammingView({ bundle }: { bundle: CompanionBundle }) {
  const c = bundle.category;
  return (
    <Card title="Programming view" testId="programming-view">
      {!c ? (
        <p className="text-sm text-slate-400">No category suggestion available.</p>
      ) : (
        <>
          <p className="mb-3 text-xs text-slate-400">{c.label}</p>
          <dl className="grid grid-cols-2 gap-x-6 gap-y-2 text-sm">
            <dt className="text-slate-400">Suggested category (final)</dt>
            <dd className="font-semibold text-slate-100">{titleCase(c.value)}</dd>
            <dt className="text-slate-400">Category score (uncapped)</dt>
            <dd>
              <FigureValue value={c.score} reasonCode="SCORE_UNAVAILABLE" format={fmt} />
            </dd>
            <dt className="text-slate-400">Raw category</dt>
            <dd>{c.raw_category ? titleCase(c.raw_category) : "—"}</dd>
            <dt className="text-slate-400">Applied cap</dt>
            <dd>
              {c.applied_cap ? titleCase(c.applied_cap) : "None"}
              {c.cap_label ? <span className="ml-2 text-xs text-slate-500">{c.cap_label}</span> : null}
            </dd>
            <dt className="text-slate-400">Score source</dt>
            <dd>{c.score_source}</dd>
          </dl>
          <table className="mt-4 w-full text-sm">
            <caption className="sr-only">Category thresholds</caption>
            <thead>
              <tr className="text-left text-xs text-slate-500">
                <th className="py-1">Threshold</th>
                <th className="py-1 text-right">Minimum score</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <th className="py-1 text-left font-normal text-slate-300">A+</th>
                <td className="py-1 text-right"><FigureValue value={c.thresholds.a_plus_min} format={fmt} /></td>
              </tr>
              <tr>
                <th className="py-1 text-left font-normal text-slate-300">A</th>
                <td className="py-1 text-right"><FigureValue value={c.thresholds.a_min} format={fmt} /></td>
              </tr>
              <tr>
                <th className="py-1 text-left font-normal text-slate-300">B</th>
                <td className="py-1 text-right"><FigureValue value={c.thresholds.b_min} format={fmt} /></td>
              </tr>
            </tbody>
          </table>
        </>
      )}
      <SectionErrorNote error={sectionError(bundle, "category")} />
    </Card>
  );
}
