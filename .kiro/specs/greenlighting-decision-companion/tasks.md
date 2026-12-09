# Implementation Plan: Greenlighting_Decision_Companion

## Overview

This plan implements the six companion capabilities in dependency order: (1) the pure domain math and its property tests, (2) the engine layer and human API with the read-only Benchmark/Finalised verdict comparison, (3) the integration contract (service auth, idempotency, versioned REST), (4) reports, and (5) the meeting pack and frontend stakeholder views, ending in a full-suite checkpoint with the demo-invariance guard.

Constraints that apply to every task:

- Additive and inert by default. With default configuration the five canonical verdicts (Aurora Protocol, Monsoon Lanes, Echoes of 2019 → GREENLIGHT; The Ledger → NEGOTIATE_HARD; Vintage Reruns Vol. 7 → PASS) and the dashboard figures (15 titles / $116.9M / 3.48x / 7-3-5) must not change.
- No migration may alter or drop an existing column. Migration `0006` creates two new tables only.
- Layering stays `domain → engines → repositories → api`. New domain modules import nothing from engines, repositories or api.
- Money uses `Decimal` end to end and serializes as JSON strings; costs normalize to USD through `app.domain.currency` with a dated INR rate.
- Audit is append-only; every new output is stamped with the model version and the configuration applied.
- Routing is advisory only: no second approval chain, no new `UserRole`. Gate_Mode defaults to BUILT_IN. No SAP integration.
- Do not copy names, emails or verbatim passages from the source BRDs into any file, and do not touch `Alter_req/`.

Decisions confirmed by the user and built into this plan: service credentials reach only the two integration routes (403 elsewhere); service audit entries keep `actor_id` NULL with the caller name in `after_value`; IRR multiple roots stay a detail under `NO_CONVERGENCE`; companion config is validated at startup when the database is reachable and otherwise on every resolve, failing closed with 500 on companion routes only; stakeholder views are visible to all authenticated roles while entering finalised figures is limited to CONTENT_BUYER, CHIEF_CONTENT_OFFICER and CFO; the optional `monthly_margin` override is approved.

Property-test tasks are marked **(PBT)** and are **required**. They use Hypothesis, at least 100 examples, and a `# Feature: greenlighting-decision-companion, Property {n}: {text}` tag on each test.

## Tasks

- [x] 1. Wave 1 — Pure domain core
  - [x] 1.1 Create `backend/app/domain/finance.py` (IRR, Gross_Margin, Variance)
    - Implement `CashFlowSeries`, `build_cash_flow_series` (period = month - 1, month <= 0 clamps to period 0, non-USD milestones normalized with `normalize_to_usd` at the rate date, horizon = `max(horizon_months, last milestone period + 1)`), `npv`, `compute_irr`, `gross_margin_pct`, `variance`, and the `IrrResult`, `FigureOrNull`, `VarianceResult` dataclasses.
    - `compute_irr`: return `NO_SIGN_CHANGE` when the series lacks a positive or negative flow; otherwise scan a fixed monthly-rate grid from -0.99 to 10, bisect each sign-change bracket within the iteration limit to `|NPV| <= 0.01` USD, and return the single root, or null with `NO_CONVERGENCE` and detail `NO_ROOT_IN_RANGE`, `MULTIPLE_ROOTS` (with sorted `candidate_rates`) or `ITERATION_LIMIT`. Annual rate is `(1 + monthly)^12 - 1` with an exact integer power. Use a 50-digit local `Decimal` context; reject `float` arguments with `TypeError`.
    - `gross_margin_pct` returns null with `NO_REVENUE_BASIS` for a basis at or below zero; `variance` returns `NO_COMPARISON_FIGURE` / `ZERO_REFERENCE` nulls; percentages round half-even to two decimals.
    - _Requirements: 1.1, 1.2, 1.3, 1.4, 1.5, 1.6, 2.1, 2.2, 3.1, 3.4, 3.5_
    - _Properties: 1, 2, 3, 4, 5, 6_

  - [x] 1.2 Create `backend/app/domain/categorisation.py`
    - Implement `PremiereCategory`, `CategoryThresholds` (illustrative defaults 85 / 70 / 55), `validate_thresholds`, `categorise` (each minimum inclusive; score outside 0 to 100 or non-finite raises), and `fallback_score` (per check: 1 when passed, `clamp(1 - shortfall_magnitude, 0, 1)` when breached with a shortfall, 0 when breached and unclassifiable; weighted sum times 100, two decimals).
    - _Requirements: 5.1, 5.2, 5.3, 5.4, 5.7, 5.9, 5.10_
    - _Properties: 13, 14, 15_

  - [x] 1.3 Create `backend/app/domain/routing.py`
    - Implement `ApproverStep`, `ApprovalTier`, `validate_tiers` (gap, overlap, unordered bound, empty step list), `resolve_tier` (lower bound inclusive, upper exclusive, last tier open-ended) and `usd_to_inr` (`usd / inr_to_usd_rate`). No tier bound or role sequence may appear as a constant in this module.
    - _Requirements: 7.1, 7.2, 7.3, 7.5, 7.8, 7.11, 7.12_
    - _Properties: 16, 17, 18_

  - [x] 1.4 Create `backend/app/domain/companion_config.py`
    - Define the `CompanionConfig` dataclass, the in-code illustrative defaults (category thresholds, fallback weights, IRR horizon 36 and iteration limit 200, revenue basis `TOTAL_MODELED_VALUE`, the three default routing tiers expressed as data, ageing buckets 7 and 30 days), and `parse_companion_config(raw)` that validates the optional `guardrail_params["companion"]` block using the categorisation and routing validators and raises a descriptive `CompanionConfigError` for invalid values with no partial application.
    - `resolve_companion_config(guardrail_params)` returns the config plus `source` (`MODEL_VERSION` or `DEFAULTS`) and the label "illustrative, pending business confirmation" when defaults apply.
    - _Requirements: 5.4, 5.5, 6.1, 6.2, 6.5, 7.4, 7.5, 7.8_
    - _Properties: 14, 18_

  - [x] 1.5 Create `backend/app/domain/verdict_comparison.py`
    - Implement `FinalisedFigures`, `validate_finalised_figures` (non-numeric, non-finite and invalidly negative values produce field-level errors), `FinalisedOverrides` (attribute names match what `Guardrails_Engine.evaluate_scenario` reads), `map_finalised_figures` (cost to `cost_usd`; revenue scales `churn_reduction_value` and `ad_impressions` by `revenue / benchmark_total_modeled_value`, falling back to `churn_reduction_value` alone or an `unapplied_figures` entry with `REVENUE_NOT_APPLICABLE`; viewing hours, churn percentage and monthly margin map directly), `label_sources`, and `build_comparison` (per-check benchmark value, finalised value, delta = finalised minus benchmark, `verdict_changed`, the comparison-only label).
    - _Requirements: 4.2, 4.3, 4.4, 4.5, 4.7, 4.12, 4.13_
    - _Properties: 7, 10, 12_

  - [x] 1.6 Create `backend/app/domain/reports.py`
    - Implement `latest_per_title`, `success_funnel` (counts per verdict and deal stage; ratio = reached APPROVED or CLOSED_WON over verdict count, two decimals, null for zero), `bucket_period` (MONTH or QUARTER), `accuracy_series` (reuses `app.domain.mape.compute_mape` per period; null accuracy and count zero when empty), `stage_intervals`, `turnaround_stats` (count, median and 90th percentile by nearest rank, null when no completed transitions) and `ageing` (configurable buckets, terminal stages excluded).
    - _Requirements: 12.1, 12.2, 12.3, 12.4, 12.5, 12.6, 13.2, 13.3, 13.6, 14.1, 14.2, 14.3, 14.4, 14.5, 14.7_
    - _Properties: 24, 25, 26_

  - [x] 1.7 (PBT) Write property tests for IRR in `backend/tests/domain/test_finance_irr_properties.py`
    - **Property 1: IRR is a root of the NPV and annualizes correctly** (Validates 1.1, 1.3, 1.9)
    - **Property 2: IRR is deterministic and scale-invariant** (Validates 1.7, 1.8)
    - **Property 3: IRR returns a defined null result when no unique root exists** (Validates 1.4, 1.5); include generators for multi-sign-change series and a tiny iteration limit
    - **Property 4: Cash-flow series construction preserves milestone totals** (Validates 1.2)
    - Add an example test that `float` arguments raise `TypeError` and outputs are `Decimal` (R1.6).
    - _Properties: 1, 2, 3, 4_
    - _Requirements: 1.1, 1.2, 1.3, 1.4, 1.5, 1.6, 1.7, 1.8, 1.9_

  - [x] 1.8 (PBT) Write property tests for Gross_Margin and Variance in `backend/tests/domain/test_finance_margin_variance_properties.py`
    - **Property 5: Gross margin matches its formula and is bounded** (Validates 2.1, 2.2, 2.5)
    - **Property 6: Variance formula, antisymmetry, identity and null codes** (Validates 3.1, 3.4, 3.5, 3.6, 3.7)
    - _Properties: 5, 6_
    - _Requirements: 2.1, 2.2, 2.5, 3.1, 3.4, 3.5, 3.6, 3.7_

  - [x] 1.9 (PBT) Write property tests for categorisation in `backend/tests/domain/test_categorisation_properties.py`
    - **Property 13: Categorisation is total, inclusive and monotonic** (Validates 5.1, 5.2, 5.3, 5.9, 5.10)
    - **Property 14: Threshold validation accepts exactly the valid orderings** (Validates 5.4, 5.5)
    - **Property 15: Fallback score is deterministic and bounded** (Validates 5.7)
    - _Properties: 13, 14, 15_
    - _Requirements: 5.1, 5.2, 5.3, 5.4, 5.5, 5.7, 5.9, 5.10_

  - [x] 1.10 (PBT) Write property tests for routing in `backend/tests/domain/test_routing_properties.py`
    - **Property 16: Routing resolves exactly one containing tier with correct boundaries** (Validates 7.1, 7.2, 7.3, 7.12)
    - **Property 17: Routing is monotonic in cost** (Validates 7.11)
    - **Property 18: Routing configuration validation and configuration-driven results** (Validates 7.5, 7.8)
    - Add an example test that the default tiers equal the three bands in Requirement 7.4.
    - _Properties: 16, 17, 18_
    - _Requirements: 7.1, 7.2, 7.3, 7.4, 7.5, 7.8, 7.11, 7.12_

  - [x] 1.11 (PBT) Write property tests for verdict comparison in `backend/tests/domain/test_verdict_comparison_properties.py`
    - **Property 7: Source labels are complete and correct** (Validates 4.3, 4.13)
    - **Property 10: Comparison deltas and figure mapping** (Validates 4.2, 4.4)
    - **Property 12: Invalid finalised figures are rejected with field errors and no writes** (Validates 4.12)
    - _Properties: 7, 10, 12_
    - _Requirements: 4.2, 4.3, 4.4, 4.12, 4.13_

  - [x] 1.12 (PBT) Write property tests for report aggregation in `backend/tests/domain/test_reports_properties.py`
    - **Property 24: Funnel conserves titles, uses latest state and computes ratios safely** (Validates 12.1 to 12.6)
    - **Property 25: Accuracy periods bucket correctly and match the existing MAPE** (Validates 13.2, 13.3, 13.6)
    - **Property 26: Turnaround intervals conserve time and statistics are ordered** (Validates 14.1 to 14.5, 14.7)
    - _Properties: 24, 25, 26_
    - _Requirements: 12.1, 12.2, 12.3, 12.4, 12.5, 12.6, 13.2, 13.3, 13.6, 14.1, 14.2, 14.3, 14.4, 14.5, 14.7_

- [x] 2. Wave 1 checkpoint
  - Ensure all tests pass, ask the user if questions arise.

- [x] 3. Wave 2 — Engine layer and human API
  - [x] 3.1 Add the shared gate configuration and Gate_Mode
    - Create `backend/app/core/gate.py` with `high_budget_threshold_usd()` (default 25,000,000) and `gate_mode()` (BUILT_IN default, ADVISORY permitted, anything else raises at startup). Add `gate_mode`, `high_budget_threshold_usd`, `integration_*`, `idempotency_retention_days`, `deck_template_path` and `public_base_url` settings to `backend/app/core/config.py`.
    - In `backend/app/engines/approvals.py` keep the exported `HIGH_BUDGET_THRESHOLD_USD` constant, make `requires_sign_off` read `high_budget_threshold_usd()` (strict greater-than unchanged), add `gate_mode` and `advisory` fields to `FinalizationStatus`, and under ADVISORY make `finalize` never raise while still reporting outstanding roles. In `backend/app/api/quick_evaluate.py` replace `_HIGH_BUDGET_USD` with the shared function. In `backend/app/api/decisions.py` add `gate_mode` and `advisory` as optional response fields.
    - _Requirements: 8.2, 8.3, 8.4, 8.5, 8.6, 8.7, 8.8, 20.3_
    - _Properties: 19, 20_

  - [x] 3.2 Add the optional `monthly_margin` override to `evaluate_scenario` in `backend/app/engines/guardrails.py`
    - Read `monthly_margin` through the existing `_ov` helper; when present use it unscaled (direct wins over cost-ratio scaling); when absent behaviour is byte-identical to today. Do not change `evaluate`, `_compute` or `_persist`.
    - _Requirements: 4.2, 20.7_

  - [x] 3.3 (PBT) Write property tests for the gate in `backend/tests/engines/test_gate_properties.py`
    - **Property 19: Built_In_Gate parity under BUILT_IN** (Validates 8.3)
    - **Property 20: ADVISORY never blocks finalization** (Validates 8.4)
    - Add example tests: one threshold source shared by `approvals.py` and `quick_evaluate.py` (8.5), invalid Gate_Mode rejected (8.7), five seeded titles' gate results unchanged (8.8).
    - _Properties: 19, 20_
    - _Requirements: 8.3, 8.4, 8.5, 8.7, 8.8_

  - [x] 3.4 Create `backend/app/engines/companion.py` with `build_bundle`
    - Read-only assembly of: benchmark checks and figures (no-override `evaluate_scenario`), finance (IRR from the active snapshot's milestone schedule and monthly margin, Gross_Margin on the configured Revenue_Basis, Variance for cost, Revenue_Basis, Gross_Margin and IRR), category (supplied Programming Total Score labelled SUPPLIED, else `fallback_score` labelled FALLBACK, always labelled a suggestion with score, thresholds and source), routing preview (INR rate from `exchange_rates` or the configured fixed override, rate date and source, advisory label, `EXCHANGE_RATE_UNAVAILABLE` returned as a section error), and `verdict_comparison` only when finalised figures exist (second `evaluate_scenario` with `FinalisedOverrides`).
    - Stamp the bundle with the model version, `config_applied`, `config_source` and title version; support `title_version_id` retrieval. The function never calls `_persist`, the audit service, a repository write or `commit`.
    - _Requirements: 1.2, 2.3, 2.4, 3.2, 3.3, 4.1, 4.2, 4.3, 4.4, 4.5, 4.6, 4.7, 5.6, 5.7, 5.8, 6.2, 6.3, 7.6, 7.7, 7.9, 7.10, 18.1, 18.5, 20.7_
    - _Properties: 7, 8, 9, 11, 32_

  - [x] 3.5 (PBT) Write engine property tests in `backend/tests/engines/test_companion_properties.py`
    - **Property 8: Benchmark preservation** (Validates 4.1, 4.5, 4.8, 20.7)
    - **Property 9: Supplying the modeled values yields an identical verdict** (Validates 4.9)
    - **Property 11: Computing the comparison is read-only** (Validates 4.6): use a recording session double and assert zero writes and an unchanged audit count
    - **Property 32: Outputs are reproducible and stamped** (Validates 6.3, 18.1, 18.5)
    - _Properties: 8, 9, 11, 32_
    - _Requirements: 4.1, 4.5, 4.6, 4.8, 4.9, 6.3, 18.1, 18.5, 20.7_

  - [x] 3.6 Add title-version append, the inputs route and the bundle route
    - Add `TitleVersionRepository.append_version(title_id, snapshot)` in `backend/app/repositories/titles.py` (deactivates the prior active row, takes `latest_version_number + 1`, updates `titles.active_version_id`; earlier versions untouched).
    - Create `backend/app/api/companion.py`: `GET /api/v1/titles/{id}/companion` (`Operation.VALUATION`, optional `title_version`) and `POST /api/v1/titles/{id}/companion/inputs` (`Operation.OVERRIDE` roles) that validates figures, stores them under the separate `finalised_figures` and `programming_total_score` snapshot keys in a new version, appends an audit entry with before and after values and the model stamp, and returns the bundle. Register the router in `backend/app/api/api.py`. Field-level 422 on invalid input with nothing persisted.
    - _Requirements: 4.10, 4.11, 4.12, 5.6, 18.2, 18.4, 18.6, 19.7_
    - _Properties: 12_

  - [x] 3.7 Add companion configuration tooling and startup validation
    - Create `backend/scripts/set_companion_config.py` that reads the active model version, validates the new block with `parse_companion_config`, and calls `create_version(..., guardrail_params={**active.guardrail_params, "companion": block})`.
    - In `backend/app/main.py` validate the in-code defaults and Gate_Mode at startup and, when the database is reachable, the active `companion` block; refuse to start on an invalid value. Companion routes fail closed with `500 COMPANION_CONFIG_INVALID` on an invalid block.
    - _Requirements: 5.5, 6.4, 7.8, 8.7_

  - [x] 3.8 Write example and integration tests in `backend/tests/api/test_companion_api.py`
    - Five canonical verdicts identical with and without finalised figures and after calling the companion routes; the comparison route performs no writes and the Built_In_Gate result is unchanged; the `verdict_comparison` key is absent without figures; a new model version with a `companion` block applies to later outputs only (6.4); inputs route appends a version and preserves earlier ones (4.10, 18.4); retrieval by title version reproduces earlier figures (18.6).
    - _Requirements: 4.5, 4.6, 4.10, 4.11, 6.4, 18.4, 18.6, 20.1_

- [x] 4. Wave 2 checkpoint
  - Ensure all tests pass, ask the user if questions arise.

- [x] 5. Wave 3 — Integration contract
  - [x] 5.1 Add migration `0006_companion_integration` with models and repository
    - Create `database/migrations/versions/0006_companion_integration.py` creating only `integration_requests` (unique `(service_caller, external_id, request_key)`, `ix_integration_requests_expires_at`) and `integration_title_map` (primary key `(service_caller, external_id)`); downgrade drops both tables. Add `backend/app/models/integration.py` and `backend/app/repositories/integration.py` (lookup of unexpired record, insert, title map get or create, expired-row cleanup function).
    - _Requirements: 15.4, 17.2, 17.5, 20.5, 20.6_

  - [x] 5.2 Implement service authentication, rate limiting and route separation
    - Create `backend/app/core/service_auth.py` (`ServiceCredentialVerifier` protocol, signed-credential verifier requiring `exp`, a maximum lifetime, allow-list and revocation checks; `ServiceCaller` dataclass) and `backend/app/core/rate_limit.py` (Redis fixed window with in-process fallback and a logged warning; `429 RATE_LIMITED` with `Retry-After`).
    - In `backend/app/api/deps.py` add `ServiceCallerDep` (accepts only `X-Service-Credential`), and make `get_current_user` reject any request presenting `X-Service-Credential` with `403 SERVICE_CREDENTIAL_NOT_PERMITTED`. In `backend/app/core/config.py` extend `production_safety_errors` so production refuses an unset `service_credential_secret` or one equal to `secret_key`. Add `backend/scripts/mint_service_credential.py`. Never log the credential or secret.
    - _Requirements: 16.1, 16.2, 16.3, 16.4, 16.5, 16.7, 16.8, 16.9_
    - _Properties: 30_

  - [x] 5.3 (PBT) Write credential verification property tests in `backend/tests/engines/test_service_auth_properties.py`
    - **Property 30: Credential verification rejects every invalid variant** (Validates 16.3, 16.4): generate missing, bad-signature, no-`exp`, expired, revoked and non-allow-listed credentials, plus the valid case.
    - _Properties: 30_
    - _Requirements: 16.3, 16.4_

  - [x] 5.4 Create the integration schemas in `backend/app/schemas/integration.py`
    - Pydantic request model (`external_id`, `title_name`, `asset_type`, cost with currency or INR Cr/Lakh shorthand, optional modeled fields reusing the Asset Studio field names, optional `finalised_figures`, optional `programming_total_score`) and `IntegrationResponse` v1 as specified in the design, with every money and percentage value serialized as a string, `api_version` set, and optional additions documented in field descriptions. Cost normalization uses the existing currency layer.
    - _Requirements: 15.1, 15.2, 15.3, 15.5, 15.6, 15.7, 15.9_
    - _Properties: 27, 28, 29_

  - [x] 5.5 (PBT) Write contract property tests in `backend/tests/api/test_integration_contract_properties.py`
    - **Property 27: Integration response serialization round-trips with string money** (Validates 15.7, 15.8)
    - **Property 28: Invalid submissions are rejected with field errors and persist nothing** (Validates 15.6)
    - **Property 29: Cost shorthand normalizes to the explicit amount** (Validates 15.3)
    - _Properties: 27, 28, 29_
    - _Requirements: 15.3, 15.6, 15.7, 15.8_

  - [x] 5.6 Implement `submit_evaluation` and the read operation in `backend/app/engines/integration.py`
    - Single transaction: `pg_advisory_xact_lock` on caller plus External_ID; lookup of an unexpired record (identical hash returns the stored response and writes nothing, different hash raises `IDEMPOTENCY_CONFLICT`); create or map the title (build a `QuickEvaluateRequest` and reuse `_modeled_inputs` and `_estimate_viewing_hours`); append the version; run `Guardrails_Engine.evaluate` only when modeled inputs are supplied; build the bundle; write the audit entries with `actor_id` NULL and `{"actor": {"kind": "SERVICE", "service_caller": ...}}` in `after_value`; insert the idempotency record; commit. Include the Meeting_Pack and Greenlight_Memo links built from `public_base_url`. The read operation returns the latest stored response (or the one for a given title version) and creates nothing.
    - _Requirements: 15.2, 15.4, 15.10, 16.6, 17.1, 17.2, 17.3, 17.4, 17.6, 18.2_
    - _Properties: 31_

  - [x] 5.7 Create `backend/app/api/integration.py` and register it
    - `POST /api/v1/integration/v1/titles/{external_id}/evaluations` (required `Idempotency-Key` header) and `GET /api/v1/integration/v1/titles/{external_id}/evaluation`, both using `ServiceCallerDep` and the rate limiter; error mapping through the existing envelope (401, 409, 422, 429). Register the router in `backend/app/api/api.py` and ensure the OpenAPI document carries the request and response schemas.
    - _Requirements: 15.1, 15.5, 16.1, 16.4, 16.5, 16.6, 16.8, 17.1_

  - [x] 5.8 (PBT) Write idempotency tests in `backend/tests/engines/test_integration_properties.py` and `backend/tests/integration/test_integration_db.py`
    - **Property 31: Submissions are idempotent and conflicting reuse is rejected** (Validates 17.2, 17.3, 17.7) against in-memory repository doubles.
    - PostgreSQL integration tests (skipped when unavailable): External_ID maps to one title across submissions (15.4), a new Request_Key appends a version (17.4), two concurrent identical submissions create exactly one version (17.6), retention expiry re-opens a key (17.5), audit entries carry the service identity and the append-only trigger still blocks updates (16.6, 18.3).
    - _Properties: 31_
    - _Requirements: 15.4, 16.6, 17.2, 17.3, 17.4, 17.5, 17.6, 17.7, 18.3_

  - [x] 5.9 Write contract, route-restriction and migration tests in `backend/tests/api/test_integration_security.py`
    - OpenAPI contains the integration paths and an additive-only diff against a committed snapshot (15.1, 15.9, 20.3); a service credential is rejected on every human route and a bearer token is rejected on integration routes (16.5); missing credential gives 401 (16.1); the rate limit returns 429 (16.8); production safety errors for the service secret (16.9); a static test that migration `0006` contains only `create_table` and `create_index` operations (20.6).
    - _Requirements: 15.1, 15.9, 16.1, 16.5, 16.8, 16.9, 20.3, 20.6_

  - [x] 5.10 Raise the native cost cap in the database and backend (Change A; depends on 5.1)
    - Create `database/migrations/versions/0007_native_cost_cap_raise.py` (revision id `0007_native_cost_cap_raise`, `down_revision = "0006_companion_integration"`): `upgrade()` drops and recreates `ck_titles_acquisition_cost_range` with `BETWEEN 0.01 AND 999999999999.99`. `downgrade()` counts rows above 999,999,999.99 and raises a descriptive error without changing anything when any exist, otherwise restores the old bound. No column type change and no data change; this CHECK-only change is the approved exception to the "no column altered or dropped" constraint.
    - Update the mirrored constraint in `backend/app/models/title.py`, `MAX_ACQUISITION_COST` in `backend/app/engines/ingestion.py`, `MAX_NATIVE_COST` in `backend/app/schemas/integration.py`, and the cost validation in `backend/app/api/quick_evaluate.py` to the new cap, with field errors for values above the cap and at or below zero.
    - Update the tests that assert the old boundary: `test_ingestion_batch_properties.py`, `test_currency_properties.py`, `test_integration_schemas.py` (the "100 Cr rejected" case becomes "above the new cap rejected" and a 128 Cr acceptance case).
    - (PBT) **Property 35: Native cost validation accepts exactly the range from 0.01 to the cap** (Validates 22.1, 22.2, 22.12), added beside the ingestion property tests.
    - Add a static test that migration `0007` contains only `drop_constraint` and `create_check_constraint` operations (22.5, 22.7), a PostgreSQL integration test (skipped when unavailable) that upgrade, downgrade and upgrade round-trips on a throwaway database and that the downgrade fails with a descriptive error when a row exceeds the old bound (22.6, 22.11), and an example test that a ₹128 Cr INR deal is accepted by quick evaluate, batch ingest and the integration schema, persists, and resolves its routing preview to `128_CR_AND_ABOVE` (22.3). Confirm seeded data and the demo-invariance guard are unchanged (22.10).
    - _Requirements: 22.1, 22.2, 22.3, 22.4, 22.5, 22.6, 22.7, 22.9, 22.10, 22.11, 22.12_
    - _Properties: 35_

  - [x] 5.11 Raise the native cost cap in the frontend (Change A; depends on 5.10)
    - Update the cost validation rule and message in `frontend/app/studio/_components/asset-form.tsx`, the cap text in `frontend/app/guide/page.tsx`, and the CSV template text in `batch-ingest.tsx` to the new cap.
    - Update the affected Vitest tests and add a test that a 128 Cr INR cost passes validation while a value above the cap and a value at or below zero show the field error.
    - _Requirements: 22.1, 22.2, 22.3, 22.4_

  - [x] 5.12 Add the verdict cap to the FALLBACK category (Change B; depends on 1.2, 1.4, 3.4)
    - In `backend/app/domain/categorisation.py` add `CategoryResult` and the pure `apply_verdict_cap` (final = lower-ranked of the raw category and the cap for a FALLBACK score; SUPPLIED never capped; GREENLIGHT uncapped).
    - In `backend/app/domain/companion_config.py` add `verdict_category_caps` to `CompanionConfig` with the illustrative defaults (GREENLIGHT none, NEGOTIATE_HARD B, PASS C), validation in `parse_companion_config` (all three verdicts present, each none or a valid category, no partial mapping) and the "illustrative, pending business confirmation" label.
    - In `backend/app/engines/companion.py` apply the cap with the Benchmark_Verdict and return `score` (uncapped), `raw_category`, `applied_cap` (or none), `category` (final) and the score source in the category section.
    - Add example tests: The Ledger is suggested as B with raw category A and cap B; a PASS title is C; a GREENLIGHT title is uncapped; a SUPPLIED score is never capped; invalid cap mappings are rejected; the Benchmark_Verdict and the five canonical verdicts are unchanged.
    - _Requirements: 23.1, 23.2, 23.3, 23.4, 23.5, 23.6, 23.7, 23.8_
    - _Properties: 33_

  - [x] 5.13 (PBT) Write the verdict cap property test in `backend/tests/domain/test_categorisation_cap_properties.py` (Change B; depends on 5.12)
    - **Property 33: The verdict cap bounds a FALLBACK category and never touches a SUPPLIED one** (Validates 23.2, 23.3, 23.4, 23.8, 23.9, 23.10): the final category is never better than the verdict cap or the raw category, never differs from the raw category for a SUPPLIED score, equals the raw category for GREENLIGHT, and the uncapped score is unchanged.
    - _Properties: 33_
    - _Requirements: 23.2, 23.3, 23.4, 23.8, 23.9, 23.10_

  - [x] 5.14 Re-model on a changed integration submission (Change C; depends on 5.6)
    - In `backend/app/engines/integration.py` add the pure `needs_remodel` comparison of canonical, `Decimal`-normalized Modeling_Inputs and record `integration.modeling_inputs` in every new version snapshot. After the idempotency lookup, take the `REMODELED` path when inputs differ (re-derive modeled inputs through the first-submission path, append a new version, carry forward previously supplied finalised figures and programming score unless replaced, run `Guardrails_Engine.evaluate`, update the `titles` name, cost, currency and asset type values) and the `FIGURES_ONLY` path when they are equal (today's carry-forward behaviour). Earlier versions stay unchanged and retrievable by title version.
    - Write the audit entry with `path` (`REMODELED` or `FIGURES_ONLY`) and the before and after Modeling_Inputs, keeping `actor_id` NULL and the service identity in `after_value`.
    - (PBT) **Property 34: Re-model happens if and only if the Modeling_Inputs differ, and equals a fresh submission** (Validates 24.1, 24.2, 24.3, 24.9) in `backend/tests/engines/test_integration_remodel_properties.py` against in-memory repository doubles.
    - Add example tests: unchanged inputs produce no re-model and a new version with the new figures; a changed cost produces a new modeled version whose benchmark equals a fresh first submission of the same payload; retrieving the earlier version reproduces the old response; carried-forward figures survive a re-model; the audit entry records the path. Confirm the Property 31 idempotency tests (task 5.8) still pass.
    - _Requirements: 24.1, 24.2, 24.3, 24.4, 24.5, 24.6, 24.7, 24.8, 24.9_
    - _Properties: 34_

  - [x] 5.15 Add the illustrative label to the bundle and the integration response (Rule D; depends on 5.12, 5.14)
    - Add `ILLUSTRATIVE_IRR_LABEL` ("illustrative, based on modeled cash flows") in `backend/app/domain/finance.py`. In `backend/app/engines/companion.py` attach it as `label` to `finance.irr` and `finance.gross_margin_pct` when the Figure_Source is BENCHMARK, and show source SUPPLIED with no label when finalised figures supply the value. Add the optional `label` field to the `IntegrationResponse` in `backend/app/schemas/integration.py` and populate it in `backend/app/engines/integration.py`.
    - Add example tests that the bundle and the integration response carry the label beside BENCHMARK IRR and Gross_Margin, omit it for SUPPLIED values, and that the response stays additive (existing fields and types unchanged).
    - _Requirements: 25.1, 25.2, 25.4, 25.6_

- [x] 6. Wave 3 checkpoint
  - Ensure all tests pass, ask the user if questions arise.
  - Includes tasks 5.10 to 5.15 (native cost cap, verdict cap, re-model, illustrative label).

- [x] 7. Wave 4 — Reports
  - [x] 7.1 Implement the read-only reports queries and engine
    - Create `backend/app/repositories/reports.py` with `SELECT`-only queries for latest projection per title with current deal stage, historical ground truth with prediction pairs (reusing the pair-building path the backtest audit uses), and `deal_stage_transition` audit entries with `created_at`. Create `backend/app/engines/reports.py` composing the queries with `app.domain.reports`, stamping each report with the model version and configuration applied. The engine never writes to the audit trail.
    - _Requirements: 12.1, 12.4, 12.5, 13.1, 13.4, 13.5, 14.1, 14.6, 18.1_

  - [x] 7.2 Create `backend/app/api/reports.py` and register it
    - `GET /api/v1/reports/funnel` (optional date range), `/reports/accuracy` (`granularity` monthly or quarterly, default quarterly), `/reports/turnaround` (optional bucket override), all `Operation.VALUATION`. Include a coverage note that turnaround derives from `deal_stage_transition` entries only.
    - _Requirements: 12.1, 12.2, 12.5, 13.2, 14.4, 19.5, 19.7_

  - [x] 7.3 Write report example and integration tests in `backend/tests/api/test_reports_api.py`
    - Funnel counts on the seeded titles sum to 15 and match the dashboard's verdict split; accuracy MAPE per period equals the existing accuracy function on the same titles; existing backtest, calibration and dashboard outputs are unchanged (13.5); turnaround handlers perform no writes (14.6).
    - _Requirements: 12.6, 13.5, 13.6, 14.6, 20.2_

- [x] 8. Wave 4 checkpoint
  - Ensure all tests pass, ask the user if questions arise.

- [x] 9. Wave 5 — Meeting pack and frontend stakeholder views
  - [x] 9.1 Create the meeting-pack engine and default template
    - Add `python-pptx>=1.0,<2.0` to `backend/pyproject.toml`. Create `backend/app/engines/meeting_pack.py` with `DeckModel` and `FigureCell`, `assemble_deck_model` (built from the same `CompanionBundle` the API returns), `load_template`, `validate_template` (required sections SUMMARY, GUARDRAILS, FINANCE, CATEGORY, ROUTING, DRIVERS, LINEAGE; error names the missing section), and `render_deck` (python-pptx, optional master file for branding, core properties set from the title-version timestamp). Null figures render their reason code. Create the shipped template `backend/app/data/deck_templates/default-v1.json`. Lineage slide lists each figure, its source, the model stamp, the title version, the template id and the generation timestamp. Call `validate_template` on the configured template from the `backend/app/main.py` startup hook so a template missing a required section stops the process with an error naming the section.
    - Illustrative label: render the Illustrative_IRR_Label beside every BENCHMARK IRR and Gross_Margin figure on the finance slide and on the lineage slide, using the `label` carried by the bundle (Requirement 25.3).
    - _Requirements: 9.2, 9.3, 9.4, 9.5, 9.6, 9.7, 9.10, 10.1, 10.2, 10.3, 10.4, 10.5, 25.3_
    - _Properties: 21, 22, 23_

  - [x] 9.2 (PBT) Write deck property tests in `backend/tests/engines/test_meeting_pack_properties.py`
    - **Property 21: Rendered deck contains every section, figure source, reason code and stamp** (Validates 9.2, 9.3, 9.4, 9.5, 9.7, 9.10, 10.2, 10.5)
    - **Property 22: Deck rendering is deterministic** (Validates 9.6)
    - **Property 23: Template validation names the missing section** (Validates 10.4)
    - Add an example test that a second template renders without a code change (10.3) and an import-boundary test that rendering code does not import data-assembly modules (10.1).
    - _Properties: 21, 22, 23_
    - _Requirements: 9.2, 9.3, 9.4, 9.5, 9.6, 9.7, 9.10, 10.1, 10.2, 10.3, 10.4, 10.5_

  - [x] 9.3 Add the meeting-pack download route in `backend/app/api/companion.py`
    - `GET /api/v1/titles/{id}/meeting-pack` (`Operation.VALUATION`) returns the PPTX with the correct media type and attachment header, appends a `meeting_pack_generated` audit entry (actor, title, title version, model stamp), and returns a descriptive error and no file when the title is missing or has no completed valuation (9.9). Verify the file opens with python-pptx in a test.
    - _Requirements: 9.1, 9.8, 9.9, 18.2_

  - [x] 9.4 Add frontend types and API client functions
    - Extend `frontend/lib/types.ts` and `frontend/lib/api-client.ts` with the companion bundle, comparison, routing, category and report types and `getCompanion`, `submitFinalisedInputs`, `downloadMeetingPack`, `getFunnel`, `getAccuracy`, `getTurnaround`. Decimal strings pass through `num()` / `toNumber()`; additive only.
    - _Requirements: 15.7, 19.1, 19.2, 19.3, 19.4, 19.5_

  - [x] 9.5 Build the stakeholder views on the title page
    - Add components under `frontend/app/titles/[id]/_components/stakeholder/`: Programming view (category, score, thresholds, source), FBP view (finalised-figures form, benchmark-versus-finalised table with Variance, side-by-side Benchmark and Finalised verdict comparison with per-check deltas and the comparison-only label, link to the What-If explorer), Business Head view (Benchmark_Verdict, Finalised_Figures_Verdict when present, IRR, Gross_Margin, Variance, target ceiling), Committee view (Routing_Preview with the advisory label, Meeting_Pack download). Wire them into `title-tabs.tsx`. Null figures show the reason code; no approve, reject, send-back or submit-to-ARTHA control exists.
    - Illustrative label: show the Illustrative_IRR_Label beside IRR and Gross_Margin in the Business Head and FBP views whenever the figure source is BENCHMARK, and the source SUPPLIED instead when supplied (Requirement 25.3, 25.4). Show the suggested category with its uncapped score, raw category, applied cap and final category in the Programming view (Requirement 23.5).
    - _Requirements: 4.3, 4.4, 4.5, 4.7, 7.9, 9.1, 19.1, 19.2, 19.3, 19.4, 19.6, 19.7, 23.5, 25.3, 25.4_

  - [x] 9.6 Build the Assurance reports page
    - Create `frontend/app/reports/page.tsx` with the funnel table, accuracy chart (recharts), turnaround table and ageing buckets, the turnaround coverage note, and add a navigation link.
    - _Requirements: 12.1, 12.2, 13.1, 13.2, 14.2, 14.4, 19.5, 19.6_

  - [x] 9.7 Extend the Greenlight Memo in `frontend/app/titles/[id]/_components/greenlight-memo.tsx`
    - Render category, IRR, Gross_Margin, Variance and the Routing_Preview, each with its Figure_Source, only when available; show the advisory label with the preview; leave existing memo content unchanged.
    - Illustrative label: show the Illustrative_IRR_Label beside IRR and Gross_Margin when the figure source is BENCHMARK (Requirement 25.3).
    - _Requirements: 11.1, 11.2, 11.3, 25.3_

  - [x] 9.8 Write Vitest component tests for the new views
    - Each stakeholder view renders its sections; null figures show reason codes and never `0`; the comparison block is absent when no finalised figures exist; no approve, reject, send-back or submit controls are rendered; the memo shows new items only when present and keeps its existing content; the reports page renders funnel, accuracy and turnaround.
    - _Requirements: 4.5, 11.1, 11.2, 11.3, 19.1, 19.2, 19.3, 19.4, 19.5, 19.6_

- [x] 10. Wave 6 — Documentation and in-app guidance
  - [x] 10.1 Update the In_App_Guide `frontend/app/guide/page.tsx`
    - Add Features and How-To recipes (read IRR, Gross Margin and Variance; Premiere Categorisation; the advisory approval-routing preview; the side-by-side Benchmark versus Finalised-Figures verdict; generating the Meeting Pack; reading the funnel, accuracy and turnaround reports). Add glossary terms: IRR, Gross Margin, Variance, Premiere Categorisation, Approval Routing Preview, Benchmark Verdict, Finalised-Figures Verdict, Meeting Pack, Gate Mode, Integration Interface. Keep the existing "illustrative / pending business confirmation" labels beside placeholder thresholds and tiers.
    - Also explain that IRR and Gross_Margin from modeled cash flows are "illustrative, based on modeled cash flows", the verdict-capped suggested category (raw category, cap, final category) and re-modelling on a changed submission (Requirements 23, 24, 25.5).
    - _Requirements: 21.1, 21.2, 21.3, 21.9, 23.5, 25.5_

  - [x] 10.2 Update the guide tests in `frontend/app/guide/page.test.tsx` and `frontend/app/guide/presentations.test.ts`
    - Adjust any tab or content assertions that change, and add assertions that the new recipes, glossary terms and the illustrative labels render.
    - _Requirements: 21.1, 21.2, 21.3_

  - [x] 10.3 Update `CineROI_AI_Calculations_Reference.md`
    - Document the exact formulas, defaults, rounding and null and reason-code behaviour for IRR, Gross_Margin, Variance, categorisation and ₹-tier routing, including the dated INR conversion and the optional fixed override rate.
    - Also document the verdict cap on the FALLBACK category, the native cost cap of 999,999,999,999.99, and the Illustrative_IRR_Label for IRR and Gross_Margin from modeled cash flows.
    - _Requirements: 21.4, 21.9, 22.1, 23.2, 25.5_

  - [x] 10.4 Update `CineROI_AI_Architecture_And_Data_Flow.md`
    - Describe where the companion sits relative to the external greenlighting workflow (ARTHA), the integration flow, service authentication, idempotency, and that routing is advisory with no second approval chain.
    - _Requirements: 21.5, 21.9_

  - [x] 10.5 Update `CineROI_AI_Complete_Knowledge_Base.md`
    - Add a feature section covering IRR, Gross_Margin, Variance, categorisation, routing preview, verdict comparison, Meeting_Pack, reports, the integration interface, Gate_Mode and the stakeholder views.
    - Also state that modeled IRR and Gross_Margin are "illustrative, based on modeled cash flows" (Requirement 25.5).
    - _Requirements: 21.4, 21.5, 21.9, 25.5_

  - [x] 10.6 Create the Integration_Guide `docs/INTEGRATION.md`
    - Cover endpoints, request and response contract with an example payload, authentication (obtaining and rotating the service credential with `mint_service_credential.py`, the allow-list), idempotency semantics, error codes, the versioning policy, and what CineROI does not do (approvals, SAP integration, Deal Memo creation).
    - Also document the `label` field on IRR and Gross_Margin, the category fields (`score`, `raw_category`, `applied_cap`, `category`), the re-model behaviour of later submissions (`REMODELED` versus `FIGURES_ONLY`) and the native cost range.
    - _Requirements: 21.6, 21.9, 22.1, 23.5, 24.1, 24.3, 25.2_

  - [x] 10.7 Update `docs/PRODUCTION.md`
    - List the new settings (Gate_Mode, service signing secret, allow-list, rate limit, idempotency retention, deck template path, public base URL) and the steps to replace the Deck_Template.
    - _Requirements: 21.7_

  - [x] 10.8 Update `docs/OVERVIEW.md` and `README.md`
    - Add short pointers to the companion features and to `docs/INTEGRATION.md`.
    - _Requirements: 21.8, 21.9_

  - [x] 10.9 Regenerate the NotebookLM export
    - Run `scripts/notebooklm-export.ps1` after all documentation edits are complete and confirm it finishes without error.
    - _Requirements: 21.10_

  - [x] 10.10 Add a documentation hygiene test in `backend/tests/docs/test_docs_hygiene.py`
    - Assert the touched documents contain no email addresses, that `docs/INTEGRATION.md` exists and names both integration endpoints, and that nothing under `Alter_req/` differs from version control.
    - _Requirements: 21.6, 21.9_

- [-] 11. Final checkpoint — full backend and frontend suites with the demo-invariance guard
  - Includes tasks 5.10 to 5.15: migration `0007` round-trip, the 128 Cr acceptance example and the new properties 33 to 35.
  - Run the full backend suite (`pytest` in `backend/`, including `backend/tests/domain/test_demo_invariance.py` and the new canonical-verdict guard with finalised figures supplied) and the frontend `typecheck`, `lint` and `vitest run` in `frontend/`. Confirm the dashboard still reports 15 titles / $116.9M / 3.48x / 7-3-5 and the five canonical verdicts are unchanged. Ensure all tests pass, ask the user if questions arise.
  - _Requirements: 8.8, 20.1, 20.2, 20.3, 20.4, 20.5, 20.6, 20.7, 21.10_

## Notes

- Only task 9.8 (frontend component tests) remains optional (`*`). All property tests and the example and integration tests that guard finance math, routing, idempotency, route restriction, read-only behaviour and demo invariance are required.
- Property tests are labelled **(PBT)**, are required, and each implements one or more numbered properties from the design.
- Each task references granular requirement clauses and the design's Correctness Properties for traceability.
- The only change to existing engine code is the optional `monthly_margin` override in `evaluate_scenario` and the shared gate threshold and Gate_Mode in `approvals.py` and `quick_evaluate.py`; both default to unchanged behaviour.
- Checkpoints provide incremental validation at each wave boundary.
- Tasks 5.10 to 5.15 were added after tasks 1 to 5.6 were completed (native cost cap, verdict-capped category, re-model on changed submission, illustrative IRR label). Migration `0007` changes a CHECK constraint only, which is an approved exception to the "no migration may alter or drop an existing column" constraint above. Requirement 22 supersedes the older `cineroi-ai` cost cap.

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1.1", "1.2", "1.3", "1.4", "1.5", "1.6"] },
    { "id": 1, "tasks": ["1.7", "1.8", "1.9", "1.10", "1.11", "1.12"] },
    { "id": 2, "tasks": ["2"] },
    { "id": 3, "tasks": ["3.1", "3.2"] },
    { "id": 4, "tasks": ["3.3", "3.4"] },
    { "id": 5, "tasks": ["3.5", "3.6", "3.7"] },
    { "id": 6, "tasks": ["3.8"] },
    { "id": 7, "tasks": ["4"] },
    { "id": 8, "tasks": ["5.1", "5.2"] },
    { "id": 9, "tasks": ["5.3", "5.4"] },
    { "id": 10, "tasks": ["5.5", "5.6"] },
    { "id": 11, "tasks": ["5.7", "5.10", "5.12", "5.14"] },
    { "id": 12, "tasks": ["5.8", "5.9", "5.11", "5.13", "5.15"] },
    { "id": 13, "tasks": ["6"] },
    { "id": 14, "tasks": ["7.1"] },
    { "id": 15, "tasks": ["7.2"] },
    { "id": 16, "tasks": ["7.3"] },
    { "id": 17, "tasks": ["8"] },
    { "id": 18, "tasks": ["9.1", "9.4"] },
    { "id": 19, "tasks": ["9.2", "9.3", "9.5", "9.6", "9.7"] },
    { "id": 20, "tasks": ["9.8"] },
    { "id": 21, "tasks": ["10.1", "10.3", "10.4", "10.5", "10.6", "10.7", "10.8"] },
    { "id": 22, "tasks": ["10.2", "10.10"] },
    { "id": 23, "tasks": ["10.9"] },
    { "id": 24, "tasks": ["11"] }
  ]
}
```
