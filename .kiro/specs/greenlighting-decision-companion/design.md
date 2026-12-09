# Design Document

## Overview

The **Greenlighting_Decision_Companion** adds six additive capabilities on top of the existing Guardrails_Engine without changing any existing verdict, column, or route behaviour under default configuration:

1. **Finance additions.** Pure domain modules for IRR, Gross_Margin, Variance and Premiere_Category.
2. **Advisory routing preview.** A configuration-driven tier lookup (INR cost bands) that returns role labels only.
3. **Meeting pack.** A PPTX generated from one assembled `DeckModel` and a replaceable Deck_Template.
4. **Reports.** Success funnel, accuracy over time, and turnaround/ageing.
5. **Integration interface.** A versioned, service-authenticated, idempotent REST contract keyed by External_ID.
6. **Stakeholder views.** Sections on the existing title page, a new `/reports` page, and the memo, with no approval actions.

The approved resolution of Open Question 5 shapes the core of the design: CineROI **always** computes a **Benchmark_Verdict** from its own modeled inputs (the persisted, shown, demo-guarded verdict, unchanged). When FBP-finalised figures are supplied it **additionally** computes a read-only **Finalised_Figures_Verdict** and returns both side by side in a `verdict_comparison` block. With no finalised figures the block is absent.

### Design grounding (verified against the current codebase)

- **A stateless scenario path already exists.** `Guardrails_Engine.evaluate_scenario` (`backend/app/engines/guardrails.py`) recomputes the four checks over direct input overrides (`cost_usd`, `projected_viewing_hours`, `churn_reduction_pct`, `ltv`, `churn_reduction_value`, `cpm`, `ad_impressions`, `watch_time_elasticity`) through the same `_compute` core as `evaluate`, and never calls `_persist` or the audit service. It reads overrides with `getattr`, so any object exposing those attribute names works. This is the mechanism for the Finalised_Figures_Verdict.
- **Persisted verdict source.** `evaluate` persists to `financial_projections` and writes a `valuation` audit entry. The Built_In_Gate reads `financial_projections.recommendation_status` and `normalized_cost_usd` (`approvals.py`, `decisions.py`).
- **Snapshot-driven inputs.** `SnapshotValuationInputProvider` reads only named keys from the active `title_versions.source_snapshot` and ignores unknown keys. A `finalised_figures` key therefore cannot influence the Benchmark_Verdict.
- **Version sub-objects.** `model_versions.guardrail_params` already carries sub-objects (`churn_model`, `content_eval`) that `calibration.py` forks forward unchanged. A `companion` sub-object follows that pattern.
- **Audit FK.** `audit_log.actor_id` is a foreign key to `users.user_id`. A service caller has no `users` row, so the service identity must travel in the audit payload with `actor_id` NULL (see Decision 4).
- **Service credential today.** `get_current_user` accepts `X-Service-Credential` and maps it to a synthetic `DATA_ANALYST` principal on every route. Nothing in `backend/app` mints or uses it besides tests of `AuthService.authenticate_service`.
- **Milestone shape.** `{month: int (1-based), amount, currency}`; `compute_payback_horizon` clamps month <= 0 to month 1 and credits `monthly_margin` from month 1.
- **Dependencies.** `pyproject.toml` has no `numpy`, `scipy` or PPTX library. Redis is already a dependency (Celery broker).
- **Latest migration.** `database/migrations/versions/0005_advanced_content_eval_drivers.py`.

## Architecture

```mermaid
flowchart TD
    subgraph Pure domain (no I/O)
        FIN[domain/finance.py<br/>IRR, gross margin, variance]
        CAT[domain/categorisation.py]
        ROU[domain/routing.py]
        CMP[domain/verdict_comparison.py<br/>deltas, figure mapping]
        REP[domain/reports.py<br/>funnel, buckets, percentiles]
        CFG[domain/companion_config.py<br/>parse + validate companion block]
    end

    subgraph Engines
        COMP[engines/companion.py<br/>assemble bundle, read-only]
        SUB[engines/integration.py<br/>submit, idempotency, version append]
        GE[Guardrails_Engine<br/>evaluate / evaluate_scenario]
        DECK[engines/meeting_pack.py<br/>DeckModel + renderer]
        GATE[engines/approvals.py<br/>Gate_Mode aware]
    end

    subgraph Repositories
        IR[repositories/integration.py<br/>requests, title map]
        TV[TitleVersionRepository]
        AR[AuditLogRepository]
        RR[reports repository<br/>read-only queries]
    end

    subgraph API /api/v1
        HUM[companion.py, reports.py<br/>human routes, SSO]
        INT[integration.py<br/>service routes only]
    end

    FIN --> COMP
    CAT --> COMP
    ROU --> COMP
    CMP --> COMP
    CFG --> COMP
    COMP --> GE
    COMP --> DECK
    SUB --> COMP
    SUB --> IR
    SUB --> TV
    SUB --> AR
    REP --> RR
    HUM --> COMP
    HUM --> DECK
    HUM --> RR
    INT --> SUB
    GE -->|evaluate: persists Benchmark_Verdict| DB[(PostgreSQL)]
    GE -.evaluate_scenario: no writes.-> COMP
```

Layering is unchanged: `domain` → `engines` → `repositories` → `api`. New domain modules import nothing from `engines`, `repositories` or `api`.

### New and changed files

| Layer | File | Change |
|---|---|---|
| domain | `finance.py`, `categorisation.py`, `routing.py`, `verdict_comparison.py`, `reports.py`, `companion_config.py` | new, pure |
| engines | `companion.py`, `integration.py`, `meeting_pack.py` | new |
| engines | `guardrails.py` | additive: `evaluate_scenario` honours an optional `monthly_margin` override attribute (default absent, behaviour unchanged) |
| engines | `approvals.py` | read threshold and Gate_Mode from one source; additive `FinalizationStatus` fields |
| api | `companion.py`, `reports.py`, `integration.py` | new routers |
| api | `quick_evaluate.py`, `decisions.py`, `deps.py` | read shared gate threshold; additive `gate_mode` field; reject service credentials on human routes |
| core | `config.py` | new settings, new production safety checks |
| core | `gate.py` | single source for threshold and Gate_Mode |
| core | `service_auth.py`, `rate_limit.py` | service-caller verification and limiter |
| models/repositories | `integration_request.py`, `integration_title_map.py` | two new tables |
| migrations | `0006_companion_integration.py` | creates two tables and their indexes only |
| frontend | `lib/types.ts`, `lib/api-client.ts`, `app/titles/[id]/_components/stakeholder/*`, `app/reports/*`, `greenlight-memo.tsx` | additive |

## Key Design Decisions

### Confirmed decisions

The user accepted all six recommendations. They are decided, not open (see Resolved Decisions in the requirements).

1. Service credentials are rejected with 403 on every human and non-integration route and reach only the two integration routes (Decision 4, R16.5).
2. Service-call audit entries keep `audit_log.actor_id` NULL and record the service caller name in `after_value`. No service rows are added to `users` (Decision 4).
3. IRR multiple roots stay a detail under `NO_CONVERGENCE`, with candidate rates listed. No new reason code (Decision 1).
4. The model-version companion block is validated at startup when the database is reachable, otherwise on every resolve, failing closed with 500 on companion routes only (Decision 3).
5. Stakeholder views are visible to all authenticated roles. Entering finalised figures is limited to the override-capable roles CONTENT_BUYER, CHIEF_CONTENT_OFFICER and CFO. No new roles.
6. The optional `monthly_margin` override on `evaluate_scenario` is approved. When absent, behaviour is unchanged (Decision 6).

### Decision 1: IRR solver

**Choice.** A pure-`Decimal` bracketing solver: scan, then bisect each bracket. No SciPy, no floats.

**Cash-flow series** (`build_cash_flow_series`). Period `t = month - 1` for each milestone (month <= 0 clamps to period 0, matching the payback walk). Milestone amounts in a non-USD currency are normalized with `normalize_to_usd` at the valuation `rate_date`. Outflow at `t` is `-amount`. Inflow of `monthly_margin` in each period `0 .. H-1`, where `H = max(horizon_months, last_milestone_period + 1)` and `horizon_months` comes from config (default 36). Net flow at each `t` is inflow plus outflow. This mirrors the payback convention (margin credited from month 1) so IRR and payback describe the same cash profile.

**Algorithm.**

1. If the series has no strictly positive value or no strictly negative value, return `irr=None`, reason `NO_SIGN_CHANGE`.
2. Define `npv(r) = Σ cf_t / (1+r)^t` using integer powers in a local `Decimal` context of 50 digits.
3. Scan a fixed monthly-rate grid from -0.99 to `R_MAX = 10` (log-spaced above 0, uniform below, about 400 points). Record every adjacent pair where `npv` changes sign, and every grid point where `|npv| <= tolerance`.
4. Refine each bracket by bisection until `|npv(mid)| <= 0.01 USD` or the bracket width is below `1e-14`, within `iteration_limit` (config default 200) iterations per bracket. Bisection always converges on a valid bracket, which is why it is preferred over Newton or secant steps that can diverge on flat or non-monotone NPV curves.
5. Collect distinct roots (merge roots closer than `1e-9`).
6. **Exactly one root:** return it.
7. **Zero roots, or more than one root, or iteration limit hit:** return `irr=None`, reason `NO_CONVERGENCE`, and a `detail` code of `NO_ROOT_IN_RANGE`, `MULTIPLE_ROOTS` or `ITERATION_LIMIT`. For `MULTIPLE_ROOTS` the sorted candidate roots are returned in `candidate_rates` for transparency. The solver never picks one root silently, because an ambiguous IRR presented as a single number would mislead a Business Head.

**Result shape.** `IrrResult(monthly_rate, annual_rate, reason_code, detail, candidate_rates, converged_npv)`. `annual_rate = (1 + monthly)^12 - 1` computed with an exact integer power. Rates are quantized to 8 decimal places for output.

**Why not alternatives.** Newton-Raphson needs a good start and can leave the domain (`1+r <= 0`). Brent is faster but adds a hand-written dependency-free implementation with no accuracy benefit at 400 grid points. NumPy-financial and SciPy are float-based and would violate R1.6 and add a large dependency.

**Reason codes.** The requirement set (`NO_SIGN_CHANGE`, `NO_CONVERGENCE`) is preserved. `MULTIPLE_ROOTS` is a `detail` under `NO_CONVERGENCE`, not a new top-level code.

### Decision 2: PPTX library and template mechanism

**Library: `python-pptx` (`>=1.0,<2.0`).** MIT-licensed, pure Python plus `lxml` and `Pillow`, reads and writes `.pptx` including slide layouts from a master file, and is the de facto standard for server-side PPTX. Alternatives rejected: Aspose.Slides (commercial licence), `pptxgenjs` (Node runtime in the Python service), LibreOffice templating (heavy headless dependency and non-deterministic rendering).

**Separation.** Two stages with a plain-data boundary:

1. `assemble_deck_model(bundle, title, versions, stamp, config) -> DeckModel`. A frozen dataclass tree holding every figure as a `FigureCell(label, value_text, source, reason_code)`. This is the only code that touches system data. `DeckModel` is built from the same `CompanionBundle` the API returns, so deck figures and API figures cannot diverge (R9.10).
2. `render_deck(model, template) -> bytes`. Reads only `DeckModel` and `DeckTemplate`.

**Deck_Template.** A JSON document plus an optional master file:

```json
{
  "template_id": "default-v1",
  "version": "1",
  "master": null,
  "slides": [
    {"section": "SUMMARY",     "layout": "Title and Content", "title": "{{title_name}}"},
    {"section": "GUARDRAILS",  "layout": "Title and Content"},
    {"section": "FINANCE",     "layout": "Title and Content"},
    {"section": "CATEGORY",    "layout": "Title and Content"},
    {"section": "ROUTING",     "layout": "Title and Content"},
    {"section": "DRIVERS",     "layout": "Title and Content"},
    {"section": "LINEAGE",     "layout": "Title Only"}
  ]
}
```

`master` is an optional path to a `.pptx` whose slide layouts supply branding; `null` uses python-pptx's built-in 16:9 default. `layout` is a layout name looked up in the master. `REQUIRED_SECTIONS` is a constant in `meeting_pack.py`. The template is selected by `CINEROI_DECK_TEMPLATE_PATH` (default: the shipped file). Startup validation loads the template, checks JSON schema, that every required section appears at least once, that each `layout` exists in the master, and raises an error naming the first missing section (R10.4). Swapping in the official template is a file change with no code change.

**Determinism.** Slide text and figure values depend only on `DeckModel` and the template. Core properties (`created`, `modified`, `last_modified_by`) are set from the title-version timestamp, not `now()`. The generation timestamp appears only on the lineage slide as data, and the tests compare slide text with that single cell excluded when comparing two generations.

**Download.** The route returns `Response(content=bytes, media_type="application/vnd.openxmlformats-officedocument.presentationml.presentation")` with `Content-Disposition: attachment`. The PPTX is built in memory; nothing is written to disk.

### Decision 3: Where configuration lives

| Setting | Location | Reason |
|---|---|---|
| Category_Thresholds, IRR horizon, IRR iteration limit, Revenue_Basis selection, Routing tiers and role sequences, FX override rate with effective date, ageing buckets, fallback score weights | `model_versions.guardrail_params["companion"]`, with in-code illustrative defaults when absent | These change figures an output reports. A model version is immutable and already stamped on every output, so "the same title version, model version and configuration" (R18.5) is recoverable by one id. This matches R6.5 and the `churn_model` / `content_eval` precedent, and `calibration.py` carries the block forward unchanged. |
| Gate_Mode, gate threshold, service signing secret, allow-list, revoked callers, rate limit, idempotency retention, deck template path, public base URL | `Settings` environment (`CINEROI_*`) | Operational and deployment-specific, not a function of the model. They are validated at process start and changed by a deploy. |
| Tier or threshold values in a new DB table | rejected | A mutable table is not reproducible unless fully versioned, which re-implements `model_versions`, and it needs an admin UI that is out of scope. |
| Everything in env | rejected | A restart-bound value is not tied to a stamped output unless echoed; the model-version route gives provenance for free. |

**Resolution.** `resolve_companion_config(active_model_version) -> CompanionConfig` returns the parsed, validated block and a `source` of `MODEL_VERSION` or `DEFAULTS`. Every output carries `config_applied` (the resolved values), `config_source`, the Model_Version_Stamp, and the label "illustrative, pending business confirmation" while `source == DEFAULTS` (R6.2, R6.3).

**Changing values.** A script `backend/scripts/set_companion_config.py` reads the active version, validates the new block with `parse_companion_config`, and calls the existing `create_version(..., guardrail_params={**active.guardrail_params, "companion": block})`. Old outputs keep their old stamp (R6.4). The script is the only write path, so an invalid block never reaches a version.

**Validation timing.** Environment settings and in-code defaults are validated at process start (R5.5, R7.8, R8.7). The active model-version block is validated by the fork script on write, and again on every resolve; an invalid block makes the companion endpoints fail closed with `500 COMPANION_CONFIG_INVALID` and a descriptive message, and never falls back to partial values. The lifespan hook also resolves the active block when the database is reachable and refuses to start on an invalid block. Seed data carries no `companion` block, so the default path is exercised for demo invariance.

### Decision 4: Service authentication and reachable routes

**Choice: the existing signed, expiring service credential, hardened, with a `ServiceCredentialVerifier` seam.**

Reasons:

- It is already implemented (`encode_service_credential`, `decode_service_credential`, `AuthService.authenticate_service`) and tested, so the change is small and the risk to existing flows is low.
- OAuth2 client-credentials needs an external authorization server and JWKS endpoint that the ARTHA/BTP team has not confirmed. Making that a hard dependency would block the integration on an unanswered question.
- The verifier is behind a small Protocol (`verify(credential) -> ServiceCaller`). An OAuth2 verifier that validates a bearer JWT against a JWKS URL can be added later without touching routes. It is documented as the planned upgrade when BTP identity is confirmed.

**Hardening** (`core/service_auth.py`):

1. The credential must carry `exp`. Credentials without it, or with a lifetime over `CINEROI_SERVICE_CREDENTIAL_MAX_DAYS` (default 90), are rejected.
2. The caller name must be in `CINEROI_INTEGRATION_ALLOWED_CALLERS` and not in `CINEROI_INTEGRATION_REVOKED_CALLERS`.
3. The secret is `service_credential_secret`. In production, startup fails when it is unset or equal to `secret_key` (extends `production_safety_errors`, R16.9). Logging never includes the credential or secret.
4. Failures map to `401 UNAUTHENTICATED` or `401 CREDENTIAL_EXPIRED` through the existing error envelope.
5. A per-caller fixed-window limiter (Redis `INCR` + `EXPIRE`, key `rl:{caller}:{minute}`; in-process fallback when Redis is unreachable, with a logged warning) returns `429 RATE_LIMITED` with `Retry-After`. Default 60 requests per minute.
6. A script `backend/scripts/mint_service_credential.py` mints credentials for operators.

**Reachable routes.** A new dependency `ServiceCallerDep` is used only by `api/integration.py`. It accepts only `X-Service-Credential` and rejects a bearer token. Conversely, `get_current_user` now rejects any request that presents `X-Service-Credential` with `403 SERVICE_CREDENTIAL_NOT_PERMITTED`, so a service credential never reaches human routes (R16.5). This tightens a path that today maps to a synthetic `DATA_ANALYST`; no in-repo caller uses it, and the `AuthService` unit tests are unaffected.

The integration router exposes exactly two operations: `POST` submit and `GET` latest evaluation. The Meeting_Pack and Greenlight_Memo links in the response point at human routes, which require an SSO session.

**Audit actor.** Because `audit_log.actor_id` is an FK to `users` and no column may change, entries written by an integration call set `actor_id = NULL` and carry `{"actor": {"kind": "SERVICE", "service_caller": "<name>"}}` inside `after_value`. This records the service identity on every entry the call creates, in a queryable JSON field.

### Decision 5: Idempotency storage

**Choice: a PostgreSQL table written in the same transaction as the work, serialized by an advisory lock.**

```
integration_requests
  request_id        uuid pk
  service_caller    text not null
  external_id       text not null
  request_key       text not null
  payload_hash      text not null          -- sha256 of canonical JSON
  title_id          uuid null fk titles
  title_version_id  uuid null fk title_versions
  response_json     jsonb not null         -- stored Integration_Response
  created_at        timestamptz not null default now()
  expires_at        timestamptz not null
  unique (service_caller, external_id, request_key)

integration_title_map
  service_caller text, external_id text, title_id uuid fk titles
  primary key (service_caller, external_id)
```

**Flow** (`engines/integration.submit_evaluation`), all in one request transaction:

1. `SELECT pg_advisory_xact_lock(hashtextextended(service_caller || ':' || external_id, 0))`. This serializes every submission for one External_ID, which also prevents two concurrent calls from picking the same next `version_number`.
2. Look up `(caller, external_id, request_key)` where `expires_at > now()`.
   - Found and `payload_hash` equal: return the stored response; write nothing (R17.2).
   - Found and hash differs: `409 IDEMPOTENCY_CONFLICT`, write nothing (R17.3).
3. Not found: validate, map or create the title, append the version, evaluate, assemble the bundle, write the audit entries, insert the `integration_requests` row, commit.

A concurrent duplicate blocks on the lock until the first commits, then takes the "found" branch (R17.6). Because the record is inserted in the same transaction as the writes, a crash leaves neither a record without work nor work without a record.

**Retention.** `expires_at = created_at + CINEROI_IDEMPOTENCY_RETENTION_DAYS` (default 30). Expired rows are ignored by lookup and deleted by a periodic cleanup function (the table is not audit data). Expiry re-opens the key, which is the documented meaning of retention.

**Why not Redis.** It cannot commit atomically with the title version and audit rows, so a failure between the two stores would create duplicates or lose the stored response.

### Decision 6: Side-by-side verdict without touching persisted state

```mermaid
sequenceDiagram
    participant API
    participant C as engines/companion
    participant GE as Guardrails_Engine
    participant DB as Persisted state
    API->>GE: evaluate(title_id)   [only on a modeled-input submission]
    GE->>DB: persist Benchmark_Verdict + valuation audit (existing behaviour)
    API->>C: build_bundle(title_id, finalised_figures?)
    C->>GE: evaluate_scenario(multipliers=1, input_overrides=none)  [benchmark values, read-only]
    alt finalised figures supplied
        C->>C: map figures to overrides (domain/verdict_comparison)
        C->>GE: evaluate_scenario(multipliers=1, input_overrides=mapped)
        GE-->>C: finalised ValuationResult (no persist, no audit)
        C->>C: build verdict_comparison (deltas)
    end
    C-->>API: CompanionBundle (no writes)
```

1. The Benchmark_Verdict is whatever `evaluate()` persisted for the active version. The companion reads benchmark figures from a no-override `evaluate_scenario` call (identical math through `_compute`), and a test asserts it equals the persisted projection for the seeded titles.
2. The Finalised_Figures_Verdict is `evaluate_scenario(..., input_overrides=FinalisedOverrides(...))`. `FinalisedOverrides` is a plain frozen dataclass with the attribute names the method reads, so the `ScenarioInputOverrides` API schema is not touched.
3. Nothing in this path calls `_persist`, `AuditLogService.record`, a repository `create`/`update`, or `session.commit`. The route handler for the read-only bundle does not commit at all.
4. Finalised figures are stored under a separate `finalised_figures` key in the new version snapshot, which `SnapshotValuationInputProvider` ignores, so a later `evaluate()` still produces the Benchmark_Verdict from modeled inputs only.
5. `recommendation_status`, `deal_stage`, `financial_projections` and approval rows are never written by the comparison, so the Built_In_Gate (which reads the persisted projection) cannot be triggered by it.

**Field mapping** (settles the Q5 follow-up):

| Finalised_Figure | Applied as | Notes |
|---|---|---|
| `cost` (+ `currency`) | `cost_usd` override after `normalize_to_usd` at the rate date | The engine then scales the milestone schedule and margin by the cost ratio (existing behaviour). |
| `revenue` (Revenue_Basis, USD) | Scale `churn_reduction_value` and `ad_impressions` by `k = revenue / benchmark_total_modeled_value` | Total value is linear in both terms, so the multiple becomes exactly `revenue / cost` and the SVOD/AVOD split is preserved. If the benchmark total is 0, the figure is applied to `churn_reduction_value` alone when the weighted LTV is positive, otherwise it is listed in `unapplied_figures` with reason `REVENUE_NOT_APPLICABLE`. |
| `projected_viewing_hours` | `projected_viewing_hours` override | Drives CPVH. |
| `churn_reduction_pct` | `churn_reduction_pct` override | Becomes SUPPLIED. |
| `monthly_margin` | New optional `monthly_margin` override (applied unscaled; direct wins over cost-ratio scaling) | The one additive engine change. Absent attribute leaves behaviour unchanged. |
| `programming_total_score` | Not a guardrail input | Feeds Premiere_Category only. |

**Comparison block.**

```
verdict_comparison: {
  label: "comparison only; the Benchmark_Verdict remains the CineROI recommendation",
  benchmark: {verdict, source: "BENCHMARK", checks: [...]},
  finalised: {verdict, source: "FINALISED", checks: [...]},
  deltas: [{name, benchmark_value, finalised_value, delta, benchmark_passed, finalised_passed}],
  verdict_changed: bool,
  unapplied_figures: [...]
}
```

The key is omitted when no finalised figure was supplied (R4.5).

### Decision 7: Native cost cap (Requirement 22)

**Problem.** The CHECK constraint `ck_titles_acquisition_cost_range` (`BETWEEN 0.01 AND 999999999.99`, created in `database/migrations/versions/0001_core_tables.py` and mirrored in `backend/app/models/title.py`) rejects any native cost of about 100 Cr or more, so INR deals at or above the 128 Cr tier cannot be entered. The column is `Numeric(14,2)` (maximum 999,999,999,999.99) and `financial_projections.normalized_cost_usd` is `Numeric(16,2)`, so both already hold larger values. The cap predates this specification and supersedes the older `cineroi-ai` specification cap (its requirement 1.8, referenced and not edited).

**Choice.** New migration `0007_native_cost_cap_raise` (revision id under 32 characters, `down_revision = "0006_companion_integration"`). `upgrade()` runs `drop_constraint("ck_titles_acquisition_cost_range", "titles", type_="check")` and `create_check_constraint` with upper bound 999,999,999,999.99. `downgrade()` first counts rows above 999,999,999.99; when any exist it raises a descriptive `RuntimeError` naming the count and does nothing else, otherwise it restores the old bound. The failing downgrade is chosen over clamping or deleting because either would alter stored data. No column type and no data change.

**Approved exception.** Requirement 20 criterion 6 (and the plan constraint that no migration may alter or drop an existing column) stays true: the migration changes a CHECK constraint only. This is the approved exception recorded in Requirement 22 criterion 7.

**Cap in one place per layer.** The new value replaces the old one in `backend/app/models/title.py`, `MAX_ACQUISITION_COST` in `backend/app/engines/ingestion.py`, `MAX_NATIVE_COST` in `backend/app/schemas/integration.py`, the validation in `backend/app/api/quick_evaluate.py`, `frontend/app/studio/_components/asset-form.tsx` (rule and message), `frontend/app/guide/page.tsx`, and the CSV template text in `batch-ingest.tsx`. Tests that assert the old boundary are updated (`test_ingestion_batch_properties.py`, `test_currency_properties.py`, `test_integration_schemas.py`).

**Fit check.** At the largest accepted native cost and the largest plausible rate, the normalized USD cost stays below `Numeric(16,2)` (10^14), so no column change is needed (R22.9). Seeded titles are all below the old cap, so Demo_Invariance is untouched (R22.10).

### Decision 8: Verdict cap on the FALLBACK category (Requirement 23)

**Problem.** The FALLBACK score is a weighted average of per-check closeness, so a title that narrowly misses three checks can score 83.42 and be suggested as A even though the Benchmark_Verdict is NEGOTIATE_HARD.

**Choice.** A pure function in `backend/app/domain/categorisation.py`:

```python
VERDICT_ORDER = ("C", "B", "A", "A_PLUS")   # lowest to highest rank

@dataclass(frozen=True)
class CategoryResult:
    uncapped_score: Decimal
    raw_category: PremiereCategory
    applied_cap: PremiereCategory | None
    final_category: PremiereCategory
    score_source: Literal["SUPPLIED", "FALLBACK"]

def apply_verdict_cap(raw, verdict, caps: Mapping[str, PremiereCategory | None], source) -> CategoryResult: ...
```

`final = min_rank(raw, cap)` when the source is FALLBACK and the cap for the verdict is not none; otherwise `final = raw`. A SUPPLIED score is never capped. The cap mapping lives in the companion block as `verdict_category_caps` (`{"GREENLIGHT": null, "NEGOTIATE_HARD": "B", "PASS": "C"}`, labelled illustrative) and `parse_companion_config` validates it: all three verdicts present, each value null or a valid category, otherwise `CompanionConfigError` and no partial mapping. `build_bundle` in `backend/app/engines/companion.py` passes the Benchmark_Verdict into the function and returns `score`, `raw_category`, `applied_cap`, `category` (the final) and the score source in the `category` section, so the cap is transparent. The cap never changes the score or the Benchmark_Verdict (R23.8).

**Alternative rejected.** Down-weighting failed checks in the score itself would change the documented score rule and hide the effect. A visible cap keeps the score and the raw category inspectable.

### Decision 9: Re-model on changed integration inputs (Requirement 24)

**Problem.** `submit_evaluation` currently carries the prior snapshot forward on a later submission and ignores changed cost or title fields, so the benchmark can describe inputs the caller has since corrected.

**Choice.** After the idempotency lookup and under the same advisory lock, compare the Modeling_Inputs of the payload with those recorded in the active version's snapshot (`integration.modeling_inputs`, written on every version; for versions created before this change the comparison reads the snapshot's cost, currency, asset type and modeled fields, and treats a missing key as unchanged-equal only when the payload omits it). A canonical, `Decimal`-normalized comparison avoids false differences from formatting (`"128"` versus `"128.00"`).

| Comparison | Path | Behaviour |
|---|---|---|
| Different | `REMODELED` | Re-derive modeled inputs through the same `_modeled_inputs` / `_estimate_viewing_hours` path as a first submission, append a new version, carry forward previously supplied `finalised_figures` and `programming_total_score` unless the payload replaces them, run `Guardrails_Engine.evaluate`, then build the bundle. |
| Equal | `FIGURES_ONLY` | Today's behaviour: carry the snapshot forward and append the new figures. No modeled-input derivation. |

**Titles row.** On `REMODELED` the `titles` descriptive fields (name, `acquisition_cost`, currency, asset type) are updated to the latest submission. Decision: yes, update. Reason: Asset Studio lists, the title page header and the Built_In_Gate read the `titles` row, and leaving a stale cost there would show the corrected deal under the old cost. This is a value update inside the existing columns, subject to the Cost_Range_Constraint, not a schema change. Earlier versions stay reproducible because each version's `source_snapshot` and the `financial_projections` row linked to that version hold their own cost, and retrieval by title version reads those, not the `titles` row. An example test confirms that retrieving version N after version N+1 returns the original response.

**Audit.** The later-submission audit entry carries `path: "REMODELED" | "FIGURES_ONLY"` and `before` / `after` Modeling_Inputs in `after_value`, together with the service identity (Decision 4).

**Idempotency.** An identical Request_Key and payload still returns the stored response before any comparison, so a replay never re-models (R24.7, R17). A new Request_Key with an unchanged payload takes `FIGURES_ONLY`.

**Equivalence.** The re-model path calls the same code as a first submission, so the benchmark equals a fresh first submission of the same payload (R24.2). The decision function `needs_remodel(previous_inputs, payload_inputs) -> bool` is pure and is the target of the property test.

### Decision 10: Illustrative label for modeled IRR (Requirement 25)

The text "illustrative, based on modeled cash flows" is a constant `ILLUSTRATIVE_IRR_LABEL` in `backend/app/domain/finance.py`. `build_bundle` attaches it as `label` to the `irr` and `gross_margin_pct` figures when their Figure_Source is BENCHMARK, and the `IntegrationResponse` carries the same optional field (additive, R15.9). The frontend stakeholder views, the Greenlight_Memo and the Meeting_Pack (including the lineage slide) render `label` beside the figure; they never invent the text. When finalised figures supply the margin or revenue, the figure shows source SUPPLIED and no label. The In_App_Guide and the reference documents use the same wording.

## Components and Interfaces

### Domain: `finance.py`

```python
@dataclass(frozen=True)
class CashFlowSeries:
    flows: tuple[Decimal, ...]          # net flow per monthly period, index 0 = first milestone month
    horizon_months: int

def build_cash_flow_series(milestones, monthly_margin: Decimal, horizon_months: int,
                           rate_date, to_usd) -> CashFlowSeries: ...

@dataclass(frozen=True)
class IrrResult:
    monthly_rate: Decimal | None
    annual_rate: Decimal | None
    reason_code: Literal["NO_SIGN_CHANGE", "NO_CONVERGENCE"] | None
    detail: Literal["NO_ROOT_IN_RANGE", "MULTIPLE_ROOTS", "ITERATION_LIMIT"] | None
    candidate_rates: tuple[Decimal, ...]

def npv(flows: Sequence[Decimal], monthly_rate: Decimal) -> Decimal: ...
def compute_irr(flows: Sequence[Decimal], *, iteration_limit: int = 200,
                npv_tolerance: Decimal = Decimal("0.01")) -> IrrResult: ...

@dataclass(frozen=True)
class FigureOrNull:
    value: Decimal | None
    reason_code: str | None

def gross_margin_pct(revenue_basis: Decimal, cost_usd: Decimal) -> FigureOrNull: ...   # NO_REVENUE_BASIS

@dataclass(frozen=True)
class VarianceResult:
    absolute: Decimal | None
    percent: Decimal | None
    reason_code: str | None             # NO_COMPARISON_FIGURE | ZERO_REFERENCE

def variance(comparison: Decimal | None, reference: Decimal | None) -> VarianceResult: ...
```

All functions raise `TypeError` for `float` arguments (same convention as the deal-decision-support helpers). Percentages are rounded half-even to two decimal places.

### Domain: `categorisation.py`

```python
class PremiereCategory(str, Enum): A_PLUS="A_PLUS"; A="A"; B="B"; C="C"

@dataclass(frozen=True)
class CategoryThresholds:
    a_plus_min: Decimal; a_min: Decimal; b_min: Decimal   # defaults 85, 70, 55 (illustrative)

def validate_thresholds(t: CategoryThresholds) -> None: ...      # raises ConfigError
def categorise(score: Decimal, t: CategoryThresholds) -> PremiereCategory: ...  # raises ScoreOutOfRange
def fallback_score(checks: Sequence[GuardrailCheck], weights: Mapping[str, Decimal]) -> Decimal: ...
```

**Fallback score rule** (documented, deterministic, labelled FALLBACK): per check, `s = 1` when passed; `s = clamp(1 - shortfall_magnitude, 0, 1)` when breached with a shortfall; `s = 0` when breached and unclassifiable. Score = `100 * Σ w_i * s_i`, equal weights 0.25 by default, rounded to two decimals. Weights live in the `companion` block and must sum to 1.

### Domain: `routing.py`

```python
@dataclass(frozen=True)
class ApproverStep: role_label: str; kind: Literal["RECOMMEND","AGREE","DECIDE","RECORD"]

@dataclass(frozen=True)
class ApprovalTier: name: str; lower_inr: Decimal; upper_inr: Decimal | None; steps: tuple[ApproverStep, ...]

def validate_tiers(tiers: Sequence[ApprovalTier]) -> None: ...   # gap, overlap, order, empty steps
def resolve_tier(inr_amount: Decimal, tiers: Sequence[ApprovalTier]) -> ApprovalTier: ...
def usd_to_inr(usd: Decimal, inr_to_usd_rate: Decimal) -> Decimal: ...
```

Lower bound inclusive, upper bound exclusive. The last tier has `upper_inr = None`. The engine-side `build_routing_preview` obtains the INR-to-USD rate from `exchange_rates` for the valuation date (the existing table stores native-to-USD, so INR amount = `usd / rate`), or the configured fixed override when one is set and its effective date applies, and returns `{tier, steps, inr_amount, rate, rate_date, rate_source, label}`. Missing rate raises `EXCHANGE_RATE_UNAVAILABLE`. Default tiers are the three bands from Requirement 7.4 expressed as data in `companion_config.py`.

### Domain: `verdict_comparison.py`

```python
@dataclass(frozen=True)
class FinalisedOverrides:        # attribute names match what evaluate_scenario reads
    cost_usd: Decimal | None = None
    projected_viewing_hours: Decimal | None = None
    churn_reduction_pct: Decimal | None = None
    churn_reduction_value: Decimal | None = None
    ad_impressions: Decimal | None = None
    monthly_margin: Decimal | None = None
    ltv: None = None; cpm: None = None; watch_time_elasticity: None = None

def map_finalised_figures(figs, benchmark_inputs, benchmark_total_value) -> tuple[FinalisedOverrides, list[Unapplied]]: ...
def build_comparison(benchmark: ChecksView, finalised: ChecksView, unapplied) -> dict: ...
def validate_finalised_figures(raw: Mapping) -> tuple[FinalisedFigures, list[FieldError]]: ...
def label_sources(supplied_fields: set[str], fitted_fields: set[str]) -> dict[str, FigureSource]: ...
```

### Domain: `reports.py`

```python
def latest_per_title(rows) -> list[Row]: ...
def success_funnel(rows) -> Funnel: ...                       # counts[verdict][stage], ratio[verdict]
def bucket_period(ts: datetime, granularity: Literal["MONTH","QUARTER"]) -> str: ...
def accuracy_series(pairs_with_dates, granularity) -> list[PeriodAccuracy]: ...   # uses compute_mape
def stage_intervals(transitions) -> list[Interval]: ...
def turnaround_stats(intervals) -> dict[DealStage, StageStats]: ...   # count, median, p90
def ageing(titles, now, buckets) -> list[AgeBucket]: ...
```

Median and 90th percentile use the nearest-rank method on sorted `Decimal` seconds, documented in the module docstring. Dependent repository code is read-only (`SELECT` only).

### Engine: `companion.py`

```python
async def build_bundle(session, title_id, *, title_version_id=None, finalised=None,
                       programming_score=None) -> CompanionBundle: ...
```

Assembles: benchmark checks and figures, finance (IRR, Gross_Margin, Variance), category, routing preview, `verdict_comparison` (only with finalised figures), `figure_sources`, `model_version_stamp`, `config_applied`, `title_version`. Read-only; never commits. When `title_version_id` is given, figures are recomputed from that version's snapshot and the model version stamped on its latest stored response, for retrieval by version (R18.6).

### Engine: `integration.py`

`submit_evaluation(session, caller, external_id, request_key, payload) -> IntegrationResponse` implements Decision 5. Creating the title reuses the existing quick-evaluate field handling by building a `QuickEvaluateRequest` from the payload and calling the existing `_modeled_inputs` and `_estimate_viewing_hours` helpers, so the modeled inputs of an integration title are produced by the same code as the Asset Studio path (no refactor of `quick_evaluate.py`). Later submissions that omit the `modeled` block carry the previous snapshot forward and append `finalised_figures` / `programming_total_score`. Appending a version deactivates the prior active row, creates the next `version_number`, and updates `titles.active_version_id`, in the same transaction.

### Engine: `meeting_pack.py`

`assemble_deck_model`, `render_deck`, `load_template`, `validate_template` as described in Decision 2. Generation writes one audit entry `meeting_pack_generated` with actor, title, title version and model stamp in the payload.

### Gate configuration (`core/gate.py`)

```python
def high_budget_threshold_usd() -> Decimal          # default 25000000, from Settings
def gate_mode() -> Literal["BUILT_IN", "ADVISORY"]  # default BUILT_IN, validated at startup
```

`approvals.py` keeps the exported `HIGH_BUDGET_THRESHOLD_USD` constant (default) for compatibility, but `requires_sign_off` calls `high_budget_threshold_usd()`; the strict greater-than comparison is unchanged. `quick_evaluate.py` replaces `_HIGH_BUDGET_USD` with the same function. `FinalizationStatus` gains `gate_mode: str = "BUILT_IN"` and `advisory: bool = False`. Under ADVISORY, `finalize()` never raises `ApprovalsPendingError`, `can_finalize` reports `True`, `outstanding_roles` still lists the roles that would have been required, and the `decisions` and `quick_evaluate` responses carry `gate_mode` and `advisory`. Under BUILT_IN every existing result is identical.

### API surface

Human routes (SSO session, existing RBAC):

| Method and path | Purpose | Access |
|---|---|---|
| `GET /api/v1/titles/{id}/companion` | Finance, category, routing, comparison bundle; optional `title_version` | `Operation.VALUATION` |
| `POST /api/v1/titles/{id}/companion/inputs` | Record Finalised_Figures and/or Programming Total Score (appends version) | `Operation.OVERRIDE` roles |
| `GET /api/v1/titles/{id}/meeting-pack` | Download PPTX | `Operation.VALUATION` |
| `GET /api/v1/reports/funnel`, `/reports/accuracy`, `/reports/turnaround` | Assurance reports | `Operation.VALUATION` |

Service routes (service credential only):

| Method and path | Purpose |
|---|---|
| `POST /api/v1/integration/v1/titles/{external_id}/evaluations` | Submit; requires header `Idempotency-Key` (the Request_Key) |
| `GET /api/v1/integration/v1/titles/{external_id}/evaluation` | Latest stored response; optional `title_version` |

`Operation.VALUATION` and `Operation.OVERRIDE` already exist, so no role or operation is added. The existing roles carry no FBP, Business Head, Programming or Assurance distinction; the stakeholder views are therefore sections available to all authenticated roles, with the input form limited to the existing override-capable roles.

### Integration_Response (v1)

All money and percentage values are JSON strings (R15.7). Every optional addition is documented as optional (R15.9).

```json
{
  "api_version": "1",
  "external_id": "…",
  "title_id": "…",
  "title_version": 3,
  "model_version_stamp": "…",
  "config_applied": {"source": "DEFAULTS", "label": "illustrative, pending business confirmation", "values": {}},
  "benchmark_verdict": {"verdict": "GREENLIGHT", "source": "BENCHMARK", "checks": [], "target_purchase_ceiling_usd": "…"},
  "verdict_comparison": null,
  "finance": {
    "cost_usd": {"value": "…", "source": "BENCHMARK"},
    "revenue_basis_usd": {"value": "…", "source": "BENCHMARK"},
    "gross_margin_pct": {"value": "…", "reason_code": null, "source": "BENCHMARK"},
    "irr": {"monthly": "…", "annual": "…", "reason_code": null, "detail": null, "source": "BENCHMARK"},
    "variance": {"cost": {}, "revenue_basis": {}, "gross_margin": {}, "irr": {}}
  },
  "category": {"value": "A", "suggestion": true, "score": "…", "score_source": "FALLBACK", "thresholds": {}},
  "routing_preview": {"tier": "…", "steps": [], "inr_amount": "…", "rate": "…", "rate_date": "…", "rate_source": "…", "label": "advisory; ARTHA is the system of record for approvals"},
  "links": {"meeting_pack": "…", "greenlight_memo": "…"},
  "gate": {"mode": "BUILT_IN"}
}
```

`verdict_comparison` is omitted (the key is absent) when no finalised figure exists; it appears above as `null` only to show its position. `Figure_Source` values are `SUPPLIED | FITTED | FALLBACK` for modeled inputs, and the comparison block labels each side `BENCHMARK | FINALISED`.

### Frontend

- `lib/types.ts` and `lib/api-client.ts`: additive types and functions (`getCompanion`, `submitFinalisedInputs`, `downloadMeetingPack`, `getFunnel`, `getAccuracy`, `getTurnaround`). Decimal strings go through the existing `num()` / `toNumber()` helpers; null figures render the reason code, never `0` or blank.
- Title page, new tab group in `title-tabs.tsx`: **Programming** (category, score, thresholds), **FBP** (finalised-figures form, benchmark-versus-finalised table, side-by-side verdict comparison, link into the What-If explorer), **Business Head** (benchmark verdict, finalised verdict when present, IRR, Gross_Margin, Variance, ceiling), **Committee** (routing preview with advisory label, Meeting_Pack download). None of these views has an approve, reject, send-back or submit-to-ARTHA control.
- `app/reports/page.tsx` (Assurance): funnel table, accuracy chart (recharts), turnaround table and ageing buckets, with a stated coverage note that turnaround derives from `deal_stage_transition` entries only. A navigation link is added.
- `greenlight-memo.tsx`: renders the new items and the advisory label only when present; existing content is untouched under BUILT_IN.

## Data Models

Additive only. Migration `0006_companion_integration.py` creates `integration_requests` and `integration_title_map` and their indexes (`ix_integration_requests_expires_at`, unique constraint above). It does not alter or drop any column and does not backfill existing rows. Downgrade drops the two new tables.

Snapshot keys written to a new `title_versions.source_snapshot`: `finalised_figures` (object of stringified decimals plus `currency` and `received_at`), `programming_total_score` (string decimal), `integration` (`{service_caller, external_id, request_key}`). Existing keys are copied forward unchanged. No snapshot of an existing title is modified.

`guardrail_params["companion"]` shape (all fields optional; absent means the labelled default):

```json
{
  "category_thresholds": {"a_plus_min": "85", "a_min": "70", "b_min": "55"},
  "fallback_score_weights": {"CPVH": "0.25", "LTV_TO_COST": "0.25", "CHURN_MITIGATION": "0.25", "PAYBACK_HORIZON": "0.25"},
  "irr": {"horizon_months": 36, "iteration_limit": 200},
  "revenue_basis": "TOTAL_MODELED_VALUE",
  "routing": {"tiers": [], "fixed_inr_rate": null, "fixed_inr_rate_effective": null},
  "ageing_buckets_days": [7, 30]
}
```

`Settings` additions: `gate_mode`, `high_budget_threshold_usd`, `integration_allowed_callers`, `integration_revoked_callers`, `integration_rate_limit_per_minute`, `service_credential_max_days`, `idempotency_retention_days`, `deck_template_path`, `public_base_url`.

**Addendum: migration `0007_native_cost_cap_raise` and new fields.** Migration `0007` drops and recreates the CHECK constraint `ck_titles_acquisition_cost_range` with upper bound 999,999,999,999.99 (Decision 7). It creates no table, alters no column and changes no data. The downgrade restores the old bound and stops with a descriptive error when any row exceeds it. A static test asserts the migration contains only `drop_constraint` and `create_check_constraint` operations.

New optional fields, all additive: `category.raw_category`, `category.applied_cap`, `category.uncapped_score` (the existing `category.score` keeps the uncapped score and `category.value` becomes the Final_Category); `verdict_category_caps` inside `guardrail_params["companion"]` (defaults `{"GREENLIGHT": null, "NEGOTIATE_HARD": "B", "PASS": "C"}`, illustrative); `label` on `finance.irr` and `finance.gross_margin_pct`; `integration.modeling_inputs` in the version snapshot; `path` and before/after Modeling_Inputs in the later-submission audit `after_value`.

## Documentation Deliverables

Documentation is an acceptance criterion (Requirement 21). It is written after the features exist and uses only generic references to the external system ("the external greenlighting workflow (ARTHA)") and requirement IDs.

| Document | Content |
|----------|---------|
| `frontend/app/guide/page.tsx` | Feature explanations and how-to recipes, new glossary terms, existing "illustrative / pending business confirmation" labels kept for placeholder thresholds |
| `CineROI_AI_Calculations_Reference.md` | Formulas, defaults, rounding, null and reason-code behaviour, dated INR conversion and fixed override rate |
| `CineROI_AI_Architecture_And_Data_Flow.md` | Companion placement, integration flow, service auth, idempotency, advisory-only routing |
| `CineROI_AI_Complete_Knowledge_Base.md` | New feature section covering all capabilities, stakeholder views and reports |
| `docs/INTEGRATION.md` (new) | Endpoints, contract with example payload, credential issue and rotation, allow-list, idempotency, error codes, versioning policy, out-of-scope functions |
| `docs/PRODUCTION.md` | New environment settings and template-replacement steps |
| `docs/OVERVIEW.md`, `README.md` | Short pointers to the companion and `docs/INTEGRATION.md` |

The NotebookLM export is regenerated with `scripts/notebooklm-export.ps1` after these edits. The existing guide tests are updated when tab or content assertions change. `Alter_req/` is not touched.

## Correctness Properties

*A property is a characteristic or behavior that should hold true across all valid executions of a system-essentially, a formal statement about what the system should do. Properties serve as the bridge between human-readable specifications and machine-verifiable correctness guarantees.*

The prework classified each criterion. Pure functions (IRR, margin, variance, categorisation, routing, reports aggregation, deck rendering over a model, serialization) are property-tested. Wiring, UI, startup configuration, DB concurrency and static schema checks use example, integration or smoke tests (see Testing Strategy). Reflection merged overlapping items: the IRR round-trip subsumes annualization; the benchmark-preservation property subsumes "no comparison without figures" and "verdict unaffected by companion outputs"; categorisation totality, inclusivity and monotonicity are separate because they fail independently.

### Property 1: IRR is a root of the NPV and annualizes correctly

*For any* cash-flow series for which `compute_irr` returns a non-null monthly rate, the absolute NPV of the series at that rate is within 0.01 USD of zero, and the annual rate equals `(1 + monthly_rate)^12 - 1`.

**Validates: Requirements 1.1, 1.3, 1.9**

### Property 2: IRR is deterministic and scale-invariant

*For any* cash-flow series with a defined IRR and any positive factor, computing the IRR twice yields identical results, and the IRR of the series with every flow multiplied by the factor equals the original IRR within the solver tolerance.

**Validates: Requirements 1.7, 1.8**

### Property 3: IRR returns a defined null result when no unique root exists

*For any* cash-flow series with no strictly positive or no strictly negative element, the result is null with reason `NO_SIGN_CHANGE`; and *for any* series that has two or more distinct roots, no root in range, or exhausts the iteration limit, the result is null with reason `NO_CONVERGENCE` and never a non-null rate that fails Property 1.

**Validates: Requirements 1.4, 1.5**

### Property 4: Cash-flow series construction preserves milestone totals

*For any* milestone schedule, monthly margin and horizon, the sum of the negative contributions equals the negative of the sum of milestone amounts in USD, every positive contribution equals the monthly margin, months at or below zero land in period 0, and the series length equals `max(horizon, last milestone period + 1)`.

**Validates: Requirements 1.2**

### Property 5: Gross margin matches its formula and is bounded

*For any* positive revenue basis and non-negative cost, `gross_margin_pct` equals `(basis - cost) / basis * 100` rounded to two decimals and is at most 100; *for any* revenue basis at or below zero the result is null with reason `NO_REVENUE_BASIS`.

**Validates: Requirements 2.1, 2.2, 2.5**

### Property 6: Variance formula, antisymmetry, identity and null codes

*For any* comparison and non-zero reference figure, absolute variance equals `comparison - reference` and percent variance equals that difference over the reference times 100, both rounded to two decimals; swapping the two figures negates the absolute variance; equal figures give zero; a missing comparison gives null with `NO_COMPARISON_FIGURE`; a zero reference gives a null percentage with `ZERO_REFERENCE`.

**Validates: Requirements 3.1, 3.4, 3.5, 3.6, 3.7**

### Property 7: Source labels are complete and correct

*For any* title and any subset of supplied Finalised_Figures, every figure in the output carries a label; fields in the subset are labelled `SUPPLIED` and every other figure is labelled `FITTED` or `FALLBACK`.

**Validates: Requirements 4.3, 4.13**

### Property 8: Benchmark preservation

*For any* title and configuration with no supplied Finalised_Figures, the Benchmark_Verdict equals the verdict the engine produced before this feature and the response contains no `verdict_comparison` key; and *for any* title and any supplied Finalised_Figures, the Benchmark_Verdict is unchanged from the no-figures case.

**Validates: Requirements 4.1, 4.5, 4.8, 20.7**

### Property 9: Supplying the modeled values yields an identical verdict

*For any* title, when the supplied Finalised_Figures equal the title's own modeled values, the Finalised_Figures_Verdict equals the Benchmark_Verdict, every check passes or fails identically, and every per-check delta is zero.

**Validates: Requirements 4.9**

### Property 10: Comparison deltas and figure mapping

*For any* benchmark and finalised check lists, each delta equals the finalised computed value minus the benchmark computed value for the same check name; and *for any* supplied revenue figure and positive benchmark total value, the mapped overrides make the recomputed total modeled value equal the supplied revenue.

**Validates: Requirements 4.2, 4.4**

### Property 11: Computing the comparison is read-only

*For any* title and any supplied Finalised_Figures, computing the bundle leaves the persisted projections, title versions, title row, audit entries, approval rows and deal stage identical to their state before the call.

**Validates: Requirements 4.6**

### Property 12: Invalid finalised figures are rejected with field errors and no writes

*For any* finalised-figure payload containing a non-numeric, non-finite, or invalidly negative value, validation returns a field-level error naming the field and the submission persists nothing.

**Validates: Requirements 4.12**

### Property 13: Categorisation is total, inclusive and monotonic

*For any* valid thresholds and score in 0 to 100, `categorise` returns exactly one category equal to the reference rule with each minimum inclusive, and *for any* two scores `s1 <= s2` the category rank for `s2` is at least the rank for `s1`; *for any* score outside 0 to 100 or non-finite, it returns an error and no category.

**Validates: Requirements 5.1, 5.2, 5.3, 5.9, 5.10**

### Property 14: Threshold validation accepts exactly the valid orderings

*For any* triple of thresholds, `validate_thresholds` accepts it if and only if `a_plus_min > a_min > b_min` and `0 <= b_min <= 100`, and a rejected set is never partially applied.

**Validates: Requirements 5.4, 5.5**

### Property 15: Fallback score is deterministic and bounded

*For any* list of guardrail checks and weights summing to one, `fallback_score` is deterministic, lies in 0 to 100, equals 100 when every check passes, and does not increase when a check changes from passed to breached.

**Validates: Requirements 5.7**

### Property 16: Routing resolves exactly one containing tier with correct boundaries

*For any* valid tier configuration and non-negative USD cost with a positive rate, the INR amount equals `usd / rate`, exactly one tier is returned, its lower bound is at most the INR amount, and its upper bound (when present) is strictly greater, so a cost exactly at a bound falls in the higher tier.

**Validates: Requirements 7.1, 7.2, 7.3, 7.12**

### Property 17: Routing is monotonic in cost

*For any* valid configuration, rate and costs `c1 <= c2`, the tier for `c2` has a lower bound at least that of the tier for `c1`.

**Validates: Requirements 7.11**

### Property 18: Routing configuration validation and configuration-driven results

*For any* valid tier configuration, `validate_tiers` accepts it and `resolve_tier` follows its bounds and step order; *for any* configuration mutated to contain a gap, an overlap, an unordered bound or an empty step list, `validate_tiers` rejects it.

**Validates: Requirements 7.5, 7.8**

### Property 19: Built_In_Gate parity under BUILT_IN

*For any* recommendation status and normalized cost, `requires_sign_off` under BUILT_IN equals the legacy rule (GREENLIGHT and cost strictly greater than 25,000,000 USD).

**Validates: Requirements 8.3**

### Property 20: ADVISORY never blocks finalization

*For any* approval state (including any set of outstanding roles), `finalize` under ADVISORY does not raise, `can_finalize` is true, and the outstanding roles are still reported as advisory information.

**Validates: Requirements 8.4**

### Property 21: Rendered deck contains every section, figure source, reason code and stamp

*For any* `DeckModel`, the rendered deck's text contains each required section, every figure's value and its Figure_Source, a reason code (and no bare zero or blank) for every null figure, the Model_Version_Stamp, the Deck_Template identifier, and values equal to the corresponding bundle values.

**Validates: Requirements 9.2, 9.3, 9.4, 9.5, 9.7, 9.10, 10.2, 10.5**

### Property 22: Deck rendering is deterministic

*For any* `DeckModel` and template, rendering twice yields identical slide text and figure values (excluding the generation-timestamp cell).

**Validates: Requirements 9.6**

### Property 23: Template validation names the missing section

*For any* template from which one or more required sections are removed, validation fails with an error naming a missing section, and a template containing all required sections passes.

**Validates: Requirements 10.4**

### Property 24: Funnel conserves titles, uses latest state and computes ratios safely

*For any* set of titles with one or more projections each, the funnel counts sum to the number of titles in scope, each title is counted once using its latest verdict and current stage, each verdict's success ratio equals reached-APPROVED-or-CLOSED_WON over verdict count rounded to two decimals, a verdict with zero titles has a null ratio, and a date range includes exactly the titles whose latest valuation falls inside it.

**Validates: Requirements 12.1, 12.2, 12.3, 12.4, 12.5, 12.6**

### Property 25: Accuracy periods bucket correctly and match the existing MAPE

*For any* set of dated prediction and actual pairs, each pair lands in exactly one monthly or quarterly bucket, and each period's MAPE equals `compute_mape` over that period's pairs, with a null accuracy and count zero for an empty period.

**Validates: Requirements 13.2, 13.3, 13.6**

### Property 26: Turnaround intervals conserve time and statistics are ordered

*For any* title history of transition timestamps, the per-title intervals sum to the last timestamp minus the first, each stage's median is at most its 90th percentile and both lie within the stage's minimum and maximum, a stage with no completed transitions has null statistics and count zero, and each non-terminal title falls in exactly one ageing bucket.

**Validates: Requirements 14.1, 14.2, 14.3, 14.4, 14.5, 14.7**

### Property 27: Integration response serialization round-trips with string money

*For any* `IntegrationResponse`, serializing to JSON and parsing back yields an equal object, and every monetary or percentage value in the JSON is a string.

**Validates: Requirements 15.7, 15.8**

### Property 28: Invalid submissions are rejected with field errors and persist nothing

*For any* payload missing a required field or containing an invalid value, the Integration_API returns 422 with a field-level error list and the count of titles, versions, audit entries and idempotency records is unchanged.

**Validates: Requirements 15.6**

### Property 29: Cost shorthand normalizes to the explicit amount

*For any* INR amount expressed in Cr or Lakh shorthand, the normalized USD cost equals the value obtained from the equivalent explicit INR amount at the same rate and date.

**Validates: Requirements 15.3**

### Property 30: Credential verification rejects every invalid variant

*For any* credential that is missing, has a bad signature, lacks `exp`, is expired, names a revoked caller, or names a caller not on the allow-list, verification fails and the response is 401; a correctly signed, unexpired, allow-listed credential passes.

**Validates: Requirements 16.3, 16.4**

### Property 31: Submissions are idempotent and conflicting reuse is rejected

*For any* payload and `N >= 1`, submitting the same External_ID, Request_Key and payload `N` times leaves the same number of titles, title versions, audit entries and idempotency records as submitting once and returns an identical stored response each time; *for any* second payload that differs under the same key, the result is 409 `IDEMPOTENCY_CONFLICT` and nothing is written.

**Validates: Requirements 17.2, 17.3, 17.7**

### Property 32: Outputs are reproducible and stamped

*For any* title version, model version and configuration, computing the bundle twice yields identical figures, and every output carries the Model_Version_Stamp and the `config_applied` values.

**Validates: Requirements 6.3, 18.1, 18.5**

### Property 33: The verdict cap bounds a FALLBACK category and never touches a SUPPLIED one

*For any* score in 0 to 100, valid thresholds, Benchmark_Verdict and score source, the Final_Category ranks no higher than the Raw_Category; when the source is FALLBACK and the verdict has a cap, the Final_Category ranks no higher than that cap; when the verdict is GREENLIGHT the Final_Category equals the Raw_Category; when the source is SUPPLIED the Final_Category equals the Raw_Category; and the uncapped score is returned unchanged.

**Validates: Requirements 23.2, 23.3, 23.4, 23.8, 23.9, 23.10**

### Property 34: Re-model happens if and only if the Modeling_Inputs differ, and equals a fresh submission

*For any* pair of Modeling_Inputs, `needs_remodel` is true exactly when the pair differs after canonical decimal normalization; *for any* payload whose inputs differ from the active version, the REMODELED benchmark equals the benchmark of a first submission of the same payload; and *for any* payload whose inputs are equal, no modeled-input derivation runs and the version count grows by one.

**Validates: Requirements 24.1, 24.2, 24.3, 24.9**

### Property 35: Native cost validation accepts exactly the range from 0.01 to the cap

*For any* decimal value, the native cost validator accepts the value if and only if it is at least 0.01 and at most 999,999,999,999.99, and a rejected value produces a field-level error naming the cost field.

**Validates: Requirements 22.1, 22.2, 22.12**

## Error Handling

All errors use the existing error envelope.

| Condition | Response |
|---|---|
| Missing or invalid field in an integration or input-form payload | `422` with field-level error list; nothing persisted |
| Missing `Idempotency-Key` | `422` naming the header |
| Same key, different payload | `409 IDEMPOTENCY_CONFLICT` |
| Missing, invalid, expired, revoked or non-allow-listed service credential | `401 UNAUTHENTICATED` or `401 CREDENTIAL_EXPIRED` |
| Service credential on a human route | `403 SERVICE_CREDENTIAL_NOT_PERMITTED` |
| Rate limit exceeded | `429 RATE_LIMITED` with `Retry-After` |
| No INR or currency rate | `422 EXCHANGE_RATE_UNAVAILABLE`; no tier returned |
| Title missing, or no completed valuation (meeting pack, bundle) | `404` or `409 NO_VALUATION` with a descriptive message; no file |
| Invalid active `companion` block | `500 COMPANION_CONFIG_INVALID`; companion routes fail closed, existing routes are unaffected |
| IRR cannot be determined | `200` with null IRR and a reason code (not an error) |
| Revenue basis not positive | `200` with null Gross_Margin and `NO_REVENUE_BASIS` |
| Finalised figure cannot be mapped | `200`; figure listed in `unapplied_figures` with a reason |
| Invalid startup configuration (Gate_Mode, thresholds, tiers, template, production secret) | Process refuses to start with a descriptive message |

Additional cases: a native cost above 999,999,999,999.99, zero, negative or non-numeric returns `422` with a field error naming the cost field at every entry path; an invalid `verdict_category_caps` mapping fails closed as `500 COMPANION_CONFIG_INVALID` on companion routes; downgrading migration `0007` with a row above the old bound stops with a descriptive error and changes nothing.

The companion bundle degrades by section: a failure to resolve routing (for example a missing rate) returns that section as an error object while finance, category and the verdicts still return, so one missing rate does not hide the Benchmark_Verdict.

## Testing Strategy

**Property-based tests (Hypothesis).** Used for Properties 1 to 32 where the code under test is pure or runs against in-memory doubles. Each property is one test, at least 100 examples (`@settings(max_examples=200)` following `backend/tests/domain/test_ltv_properties.py`), tagged `# Feature: greenlighting-decision-companion, Property N: <text>`, using `Decimal`-only strategies (`st.decimals(allow_nan=False, allow_infinity=False, places=...)`). Library: Hypothesis, as already used in the repository. Frontend: `fast-check` (already in `package.json`) for the deck-independent formatting helpers where applicable.

**Property-test placement.**

- Domain properties: `backend/tests/domain/test_finance_properties.py`, `test_categorisation_properties.py`, `test_routing_properties.py`, `test_verdict_comparison_properties.py`, `test_reports_properties.py`.
- Engine properties with in-memory repository doubles: `backend/tests/engines/test_companion_properties.py`, `test_gate_properties.py`, `test_meeting_pack_properties.py`, `test_integration_properties.py`.
- Deck properties extract text with `python-pptx` from the rendered bytes.

**Unit and example tests.**

- Configuration: default load, model-version precedence, invalid blocks refused, Gate_Mode values, production secret checks.
- Seeded examples: five canonical titles keep their verdicts and gate results with default configuration and with finalised figures supplied (the Benchmark_Verdict never moves).
- Contract: OpenAPI contains the integration paths and schemas, response includes `api_version`, additive-only diff against the previous OpenAPI snapshot.
- Route restriction: parameterised test that a service credential is rejected on every human route and a bearer token is rejected on integration routes.
- Frontend (Vitest and Testing Library): each stakeholder view renders its sections, null figures show reason codes, no approve/reject/send-back controls exist, the memo shows new items only when present.

**Integration tests (real PostgreSQL via the existing testcontainers fixture; skipped when unavailable).** External_ID to title mapping, version append and active flip, idempotency replay and conflict, concurrent duplicate submission (two parallel requests, exactly one version), audit entries with the service identity in the payload, retention expiry, append-only audit trigger still blocks updates, migration `0006` creates only two tables and alters nothing (static check over the migration operations).

**Documentation checks.** Documentation has no "for all inputs" statement, so Property tests do not apply. The In_App_Guide gets a Vitest assertion that the new recipes, glossary terms and illustrative labels render. A small repository check confirms the documents contain no email addresses and no `Alter_req/` change.

**Smoke tests.** Template validation at startup, `python-pptx` can open a generated file, OpenAPI generation.

**Demo-invariance guard.** `backend/tests/domain/test_demo_invariance.py` and the dashboard figures (15 titles, $116.9M, 3.48x, 7-3-5) run unchanged in the final checkpoint, together with a new guard asserting that the five canonical verdicts are identical when finalised figures are supplied and when the companion endpoints are called.

**Addendum for Requirements 22 to 25.** Properties 33 to 35 are Hypothesis tests with the same configuration and tag format as above. Property 33 goes in `backend/tests/domain/test_categorisation_cap_properties.py`, Property 34 in `backend/tests/engines/test_integration_remodel_properties.py` (in-memory repository doubles), and Property 35 with the ingestion and currency property tests. Example and integration tests: The Ledger (NEGOTIATE_HARD, FALLBACK score about 83.42) is suggested as B with raw category A and cap B; a PASS title is C; a ₹128 Cr INR deal is accepted by Asset Studio, batch ingest and the integration contract and routes to `128_CR_AND_ABOVE`; values above the cap and at or below zero are rejected with field errors; migration `0007` upgrades, downgrades and upgrades again on a throwaway PostgreSQL database and the downgrade fails with a descriptive error when a row exceeds the old bound; retrieving an earlier version after a REMODELED submission reproduces the old response; the audit entry records `REMODELED` or `FIGURES_ONLY`; the existing idempotency tests (Property 31) still pass; the seeded verdicts and dashboard figures are unchanged. Label tests assert that the bundle, Integration_Response, deck text, memo and stakeholder views carry the Illustrative_IRR_Label beside BENCHMARK IRR and Gross_Margin and show SUPPLIED instead when supplied.

**Why property tests do not cover everything.** IaC-like wiring, startup configuration, concurrency, UI rendering and static migration checks have no meaningful "for all inputs" statement or involve external systems, so they use example, integration and smoke tests above.
