"use client";

/** Business Head view: pre-meeting financial check (R4, R25.3, R25.4). */

import { RecommendationBadge } from "@/components/recommendation-badge";
import type { CompanionBundle } from "@/lib/types";
import { formatNumber, formatUsd } from "../format";
import {
  Card,
  FigureValue,
  SectionErrorNote,
  SourceTag,
  irrAnnual,
  irrReason,
  pct,
  sectionError,
} from "./shared";

export function BusinessHeadView({
  bundle,
  targetCeilingUsd,
}: {
  bundle: CompanionBundle;
  targetCeilingUsd?: number | string | null;
}) {
  const fin = bundle.finance;
  const side = fin?.finalised ?? fin?.benchmark ?? null;
  const finalisedVerdict = bundle.verdict_comparison?.finalised.verdict ?? null;
  const ceiling =
    targetCeilingUsd === null || targetCeilingUsd === undefined || targetCeilingUsd === ""
      ? null
      : Number(targetCeilingUsd);
  return (
    <Card title="Business Head view" testId="business-head-view">
      <dl className="grid grid-cols-2 gap-x-6 gap-y-2 text-sm">
        <dt className="text-slate-400">Benchmark verdict</dt>
        <dd>
          <RecommendationBadge status={bundle.benchmark.verdict} />
        </dd>
        {finalisedVerdict ? (
          <>
            <dt className="text-slate-400">Finalised-figures verdict</dt>
            <dd>
              <RecommendationBadge status={finalisedVerdict} />
            </dd>
          </>
        ) : null}
        <dt className="text-slate-400">IRR (annual)</dt>
        <dd>
          <FigureValue value={irrAnnual(side)} reasonCode={irrReason(side)} format={pct} />
          {side ? <SourceTag source={side.irr_figure_source} label={side.irr_label} /> : null}
        </dd>
        <dt className="text-slate-400">Gross margin</dt>
        <dd>
          <FigureValue
            value={side?.gross_margin.value}
            reasonCode={side?.gross_margin.reason_code}
            format={pct}
          />
          {side ? (
            <SourceTag source={side.gross_margin_figure_source} label={side.gross_margin_label} />
          ) : null}
        </dd>
        <dt className="text-slate-400">Target purchase ceiling</dt>
        <dd>
          <FigureValue
            value={ceiling !== null && Number.isFinite(ceiling) ? ceiling : null}
            reasonCode="CEILING_UNAVAILABLE"
            format={(v) => formatUsd(v)}
          />
        </dd>
      </dl>
      {fin ? (
        <table className="mt-4 w-full text-sm">
          <caption className="sr-only">Variance of finalised against benchmark</caption>
          <thead>
            <tr className="text-left text-xs text-slate-500">
              <th className="py-1">Variance</th>
              <th className="py-1 text-right">Absolute</th>
              <th className="py-1 text-right">Percent</th>
            </tr>
          </thead>
          <tbody>
            {Object.entries(fin.variance).map(([key, v]) => (
              <tr key={key}>
                <th className="py-1 text-left font-normal text-slate-300">{key.replace(/_/g, " ")}</th>
                <td className="py-1 text-right">
                  <FigureValue value={v.absolute} reasonCode={v.reason_code} format={(n) => formatNumber(n, 2)} />
                </td>
                <td className="py-1 text-right">
                  <FigureValue value={v.percent} reasonCode={v.reason_code} format={(n) => `${n.toFixed(2)}%`} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : null}
      <SectionErrorNote error={sectionError(bundle, "finance")} />
    </Card>
  );
}
