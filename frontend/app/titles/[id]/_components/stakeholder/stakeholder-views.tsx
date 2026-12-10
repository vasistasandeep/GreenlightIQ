"use client";

/**
 * StakeholderViews: loads the companion bundle and the session role, then
 * renders the Programming, FBP, Business Head and Committee views. Views are
 * open to all roles; only the finalised-figures form is role-gated. Read-only
 * decision support: no approve / reject / send-back / external-submit control.
 */

import { useCallback, useEffect, useState } from "react";

import { ApiError, api } from "@/lib/api-client";
import type { CompanionBundle } from "@/lib/types";
import { BusinessHeadView } from "./business-head-view";
import { CommitteeView } from "./committee-view";
import { FbpView } from "./fbp-view";
import { ProgrammingView } from "./programming-view";

/** Roles allowed to record finalised figures (backend Operation.OVERRIDE). */
export const FINALISED_INPUT_ROLES = ["CONTENT_BUYER", "CHIEF_CONTENT_OFFICER", "CFO"];

export function StakeholderViews({
  titleId,
  targetCeilingUsd,
}: {
  titleId: string;
  targetCeilingUsd?: number | string | null;
}) {
  const [bundle, setBundle] = useState<CompanionBundle | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [role, setRole] = useState<string | null>(null);

  const load = useCallback(async () => {
    setError(null);
    try {
      setBundle(await api.getCompanion(titleId));
    } catch (err) {
      setError(
        err instanceof ApiError
          ? (err.envelope?.message ?? err.message)
          : err instanceof Error
            ? err.message
            : "Failed to load the stakeholder views.",
      );
    }
  }, [titleId]);

  useEffect(() => {
    void load();
    api
      .getSession()
      .then((s) => setRole(s.role))
      .catch(() => setRole(null));
  }, [load]);

  if (error) {
    return (
      <div role="alert" className="rounded-lg border border-red-900/60 bg-red-950/40 p-6 text-center">
        <p className="text-sm text-red-300">{error}</p>
        <button
          type="button"
          onClick={() => void load()}
          className="mt-3 rounded-md border border-red-800 px-3 py-1.5 text-sm text-red-300 hover:bg-slate-800"
        >
          Retry
        </button>
      </div>
    );
  }
  if (!bundle) {
    return (
      <div role="status" className="rounded-lg border border-slate-800 bg-slate-900/60 p-10 text-center text-sm text-slate-400">
        Loading stakeholder views...
      </div>
    );
  }

  const canEdit = role !== null && FINALISED_INPUT_ROLES.includes(role);
  return (
    <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
      <ProgrammingView bundle={bundle} />
      <BusinessHeadView bundle={bundle} targetCeilingUsd={targetCeilingUsd} />
      <div className="lg:col-span-2">
        <FbpView bundle={bundle} titleId={titleId} canEdit={canEdit} onSaved={setBundle} />
      </div>
      <div className="lg:col-span-2">
        <CommitteeView bundle={bundle} titleId={titleId} />
      </div>
    </div>
  );
}
