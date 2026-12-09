# Requirements Document

## Introduction

CineROI AI (this repository, "GreenlightIQ") is a standalone OTT content-acquisition decision engine. It values a title against four guardrails (CPVH, LTV-to-Cost, churn mitigation, payback), returns GREENLIGHT / NEGOTIATE_HARD / PASS with a target purchase ceiling, and offers a What-If explorer, backtesting and calibration, a printable one-page Greenlight Memo, an append-only audit trail, and a Copilot.

The organisation is separately building **ARTHA**, a movie greenlighting WORKFLOW on SAP BTP: multi-team input forms, MPM ID governance, FBP finalisation, a CCO, CRO, CEO and CFO approval chain, and Deal Memo / Vendor Contract creation in SAP S/4HANA Content Financials. The agreed positioning is that CineROI **complements** ARTHA and does not duplicate it. ARTHA remains the system of record and owns the approval chain. CineROI becomes the decision-support and intelligence layer that feeds four ARTHA steps and supports the stakeholders at each step.

The **Greenlighting_Decision_Companion** feature adds six additive capabilities:

1. **Finance additions** (complements ARTHA FR-04a and FR-08): IRR, Gross Margin and Variance for a title, plus Premiere Categorisation (A+/A/B/C) derived from a score against configurable thresholds.
2. **Advisory approval-routing preview** (complements ARTHA FR-11 without duplicating the chain): the cost tier a deal falls in and the ordered approver roles for that tier.
3. **Meeting pack** (complements ARTHA FR-09): a downloadable PPTX generated from system data, alongside the existing Greenlight Memo.
4. **Reports** (complements the Greenlighting Process BRD sections 9 and 11, and the TAT report): success-ratio funnel, predicted-versus-actual accuracy over time, and decision turnaround and ageing.
5. **Integration interface** (the handoff into ARTHA): a versioned, documented REST contract keyed by an external ID, with service authentication and idempotency.
6. **Stakeholder-tailored views**: sections over the outputs above for Programming, FBP, Business Head, Greenlighting Committee and Assurance. These are views, not new approval workflows.

All six capabilities are additive and inert by default where they could change an existing verdict. With default configuration, the five canonical seeded titles keep their verdicts and the dashboard keeps its 15 titles / $116.9M / 3.48x / 7-3-5 figures.

### Scope

**In scope:** items 1 to 6 above.

**Out of scope:** multi-team input forms; Gates 1, 2 and 3; the MPM / Content ID workflow; send-back, freeze, delegation and re-trigger; email notifications and reminders; an enforced approval chain; any SAP integration (BTP, Datasphere, SAC, S/4HANA, MPM, BARC); Deal Memo and Vendor Contract creation; and the non-content COFA BRD. This feature also does not redesign the user and role model.

### Source references

Requirement IDs below refer to two internal, confidential documents held outside this specification (the ARTHA BRD v3.3 and the Greenlighting Process BRD v1.6). Only requirement IDs and business concepts are referenced here.

- ARTHA FR-04a: Premiere Categorisation derived from a Total Score against Business-defined thresholds.
- ARTHA FR-07: FBP marks consolidated numbers Finalised, locking the dataset.
- ARTHA FR-08: Variance, Gross Margin and IRR calculated from FBP-finalised data for Business Head review.
- ARTHA FR-09: Greenlighting meeting presentation generated from finalised system data.
- ARTHA FR-10: Every data point in the presentation is traceable in an audit log.
- ARTHA FR-11: Approval routing CCO, CRO, CFO, CEO with timestamped decision records.
- Greenlighting Process BRD: cost thresholds below ₹5 Cr, at or above ₹5 Cr, and at or above ₹128 Cr (SPE); section 9 success-ratio funnel; section 11 future scope (predictive analytics, AI-based decision insights); TAT report.

### Grounding (verified against the current codebase)

- **Layering.** Pure `backend/app/domain/*` functions feed `engines`, then `repositories`, then `api` (FastAPI under `/api/v1`). The frontend is Next.js App Router with TypeScript, `frontend/lib/api-client.ts`, the title page at `frontend/app/titles/[id]`, and `/dashboard`, `/backtest`, `/guide` pages.
- **Currency.** All money is normalized to USD before comparison through `backend/app/domain/currency.py` (`normalize_to_usd`, `MissingExchangeRateError`) and the `exchange_rates` table with a rate date. INR and "Cr/Lakh" shorthand are accepted on input.
- **Input precedence.** `backend/app/api/deps.py` implements `SUPPLIED > FITTED > FALLBACK` in `ContentEvalValuationInputProvider`, wrapping `SnapshotValuationInputProvider`, which reads modeling facts from the active `title_versions.source_snapshot`. The snapshot already carries `monthly_margin` and `milestone_schedule`.
- **Existing sign-off gate.** `backend/app/engines/approvals.py` defines `HIGH_BUDGET_THRESHOLD_USD = 25000000` and `REQUIRED_SIGN_OFF_ROLES` (CHIEF_CONTENT_OFFICER, CFO). `backend/app/api/quick_evaluate.py` duplicates the threshold as `_HIGH_BUDGET_USD`.
- **Roles.** `backend/app/core/security.py` `UserRole` has DATA_ANALYST, CONTENT_BUYER, CHIEF_CONTENT_OFFICER, CFO, one role per user (`backend/app/engines/rbac.py`, R20.1).
- **Service credentials.** `backend/app/core/security.py` already mints and verifies signed service credentials (`encode_service_credential`, `decode_service_credential`, `SERVICE_CLAIM`), accepted through the `X-Service-Credential` header in `backend/app/api/deps.py` (R19.5). Whether a service principal can reach title evaluation routes today is to be settled in design.
- **Audit and versioning.** `audit_log` is append-only with `subject_id`, `actor_id`, `action`, `before_value`, `after_value`, `model_version_id`, `created_at`. Deal-stage changes are recorded with action `deal_stage_transition` (`backend/app/api/titles.py`). Model versions and title versions are immutable.
- **Deal stages.** `DealStage` has SCREENING, EVALUATED, IN_NEGOTIATION, APPROVED, CLOSED_WON, CLOSED_LOST, PASSED.
- **Demo invariance.** Guard tests such as `backend/tests/domain/test_demo_invariance.py` fix the seeded verdicts and dashboard figures.
- **Memo.** The Greenlight Memo is a browser-print view on the title page; no PPTX generation exists today.

## Glossary

- **Greenlighting_Decision_Companion**: The feature described by this document.
- **CineROI**: This application, the decision-support and intelligence layer.
- **ARTHA**: The external greenlighting workflow system and system of record. ARTHA owns the approval chain.
- **Guardrails_Engine**: The existing engine (`backend/app/engines/guardrails.py`) producing the four checks, the verdict and the explanation.
- **Verdict**: The recommendation status GREENLIGHT, NEGOTIATE_HARD or PASS.
- **Benchmark_Verdict**: The Verdict the Guardrails_Engine computes from CineROI's own modeled inputs. It is the Verdict persisted and shown today and the Verdict guarded by Demo_Invariance.
- **Finalised_Figures_Verdict**: The Verdict and four checks obtained by re-running the Guardrails_Engine with the supplied Finalised_Figures taking precedence for the mapped inputs. It is a derived, read-only comparison and is never persisted as the title's recommendation.
- **Verdict_Comparison**: The block returned only when Finalised_Figures are supplied. It holds the Benchmark_Verdict, the Finalised_Figures_Verdict and the per-check deltas between them.
- **Finance_Metrics_Module**: The new pure domain module computing IRR, Gross_Margin and Variance.
- **Categorisation_Module**: The new pure domain module deriving Premiere_Category from a Category_Score and Category_Thresholds.
- **Routing_Module**: The new pure domain module resolving an Approval_Tier and Approver_Sequence from a cost and Routing_Configuration.
- **Meeting_Pack_Generator**: The component that builds the Meeting_Pack PPTX from system data and a Deck_Template.
- **Reports_Module**: The component computing the Success_Funnel, Accuracy_Series and Turnaround_Report.
- **Integration_API**: The versioned REST interface through which an external system submits a title and receives an Integration_Response.
- **Service_Caller**: A non-human external system authenticated to the Integration_API.
- **External_ID**: The caller's identifier for a title (the ARTHA MPM ID), unique per Service_Caller.
- **Request_Key**: A caller-supplied token identifying one logical submission, used for idempotency.
- **Benchmark_Figure**: A figure computed by CineROI from its own modeled inputs.
- **Finalised_Figure**: A figure supplied by FBP through the Integration_API or an input form, representing the ARTHA-finalised value.
- **Figure_Source**: The label stating where a figure came from: SUPPLIED (a Finalised_Figure), FITTED (a model fitted value), or FALLBACK (a modeled default). The labels follow the existing `SUPPLIED > FITTED > FALLBACK` precedence.
- **IRR**: Internal rate of return of a title's Cash_Flow_Series, the periodic rate at which the net present value is zero.
- **Cash_Flow_Series**: The ordered per-period net cash flows used for IRR: acquisition outflows from the milestone schedule and contribution inflows from the monthly margin.
- **Gross_Margin**: `(Revenue_Basis - normalized_cost_usd) / Revenue_Basis`, expressed as a percentage.
- **Revenue_Basis**: The revenue figure used as the Gross_Margin denominator.
- **Variance**: The signed difference, absolute and percentage, between a Comparison_Figure and a Reference_Figure for the same metric.
- **Premiere_Category**: One of A_PLUS, A, B, C.
- **Category_Score**: The numeric score, on a 0 to 100 scale, that Category_Thresholds are applied to.
- **Category_Thresholds**: The configurable minimum Category_Score for each of A_PLUS, A and B; a score below the B minimum yields C.
- **Approval_Tier**: A configured band of deal cost with a name, bounds, and an ordered Approver_Sequence.
- **Approver_Sequence**: The ordered list of Approver_Steps for a tier. Each step has a role label and a step kind (RECOMMEND, AGREE, DECIDE, RECORD).
- **Role_Label**: A configuration string naming an ARTHA role: CCO, CRO, CEO, CFO, SPE or BUSINESS_HEAD. A Role_Label is not a CineROI `UserRole`.
- **Routing_Preview**: The advisory output naming the Approval_Tier, the Approver_Sequence, the INR amount compared, and the conversion rate and date used.
- **Crore**: 10,000,000 (INR). **Lakh**: 100,000 (INR).
- **Built_In_Gate**: The existing high-budget CCO and CFO sign-off gate in `approvals.py` and `quick_evaluate.py`.
- **Gate_Mode**: The configuration switch with values BUILT_IN (default) and ADVISORY controlling whether the Built_In_Gate blocks finalization.
- **Meeting_Pack**: The generated PPTX presentation for one title.
- **Deck_Template**: The replaceable layout definition the Meeting_Pack_Generator renders against.
- **Greenlight_Memo**: The existing printable one-page memo on the title page.
- **Success_Funnel**: Counts and ratios of titles by Verdict and by DealStage.
- **Accuracy_Series**: Predicted-versus-actual accuracy over time derived from backtest data.
- **Turnaround_Report**: Decision turnaround and ageing computed from audit-trail timestamps.
- **Stakeholder_View**: A section of the existing title page, reports, or meeting pack tailored to one stakeholder.
- **Model_Version_Stamp**: The model version identifier attached to a generated output so the output is reproducible.
- **In_App_Guide**: The existing frontend guide page (`frontend/app/guide/page.tsx`), which carries feature explanations, how-to recipes and a glossary for end users.
- **Reference_Docs**: The existing repository documents `CineROI_AI_Calculations_Reference.md`, `CineROI_AI_Architecture_And_Data_Flow.md` and `CineROI_AI_Complete_Knowledge_Base.md`, plus `docs/OVERVIEW.md`, `docs/PRODUCTION.md` and `README.md`.
- **Integration_Guide**: The new document `docs/INTEGRATION.md`, written for the team that owns the external greenlighting workflow.
- **Demo_Invariance**: The rule that default configuration leaves the five canonical seeded verdicts and the dashboard figures 15 titles / $116.9M / 3.48x / 7-3-5 unchanged.
- **Native_Cost**: The acquisition cost of a title expressed in the deal currency, before normalization to USD.
- **Native_Cost_Cap**: The largest accepted Native_Cost, 999,999,999,999.99. The smallest accepted Native_Cost is 0.01.
- **Cost_Range_Constraint**: The database CHECK constraint `ck_titles_acquisition_cost_range` on `titles.acquisition_cost`.
- **Raw_Category**: The Premiere_Category derived from the uncapped FALLBACK Category_Score before any Verdict_Cap is applied.
- **Verdict_Cap**: The best Premiere_Category a FALLBACK-derived category may take for a given Benchmark_Verdict. Defaults (illustrative, pending business confirmation): NEGOTIATE_HARD is capped at B, PASS is capped at C, GREENLIGHT is uncapped.
- **Final_Category**: The Premiere_Category after the Verdict_Cap is applied. For a SUPPLIED score it equals the Raw_Category.
- **Modeling_Inputs**: The Native_Cost amount, the cost currency, the asset type and the modeled fields shared with Asset Studio that determine a title's modeled valuation inputs.
- **REMODELED**: The integration path label for a later submission whose Modeling_Inputs differ from those of the active title version.
- **FIGURES_ONLY**: The integration path label for a later submission whose Modeling_Inputs equal those of the active title version.
- **Illustrative_IRR_Label**: The exact text "illustrative, based on modeled cash flows".

## Requirements

### Requirement 1: IRR computation

**User Story:** As a Business Head, I want an IRR for a title, so that I can judge the return profile before the Greenlighting meeting.

#### Acceptance Criteria

1. WHEN a title has a Cash_Flow_Series containing at least one negative and at least one positive net cash flow, THE Finance_Metrics_Module SHALL return the IRR as the periodic rate at which the net present value of the Cash_Flow_Series equals zero, within an absolute net-present-value tolerance of 0.01 USD.
2. THE Finance_Metrics_Module SHALL build the Cash_Flow_Series with period 0 as the first calendar month of the milestone schedule, acquisition outflows taken from the milestone schedule amounts at their months, and contribution inflows equal to the monthly margin in each month through the horizon.
3. THE Finance_Metrics_Module SHALL report IRR as an annualized rate computed as `(1 + monthly_rate)^12 - 1`, alongside the monthly rate.
4. IF the Cash_Flow_Series contains no sign change, THEN THE Finance_Metrics_Module SHALL return a null IRR and a reason code NO_SIGN_CHANGE.
5. IF the IRR solver does not converge within its configured iteration limit, THEN THE Finance_Metrics_Module SHALL return a null IRR and a reason code NO_CONVERGENCE.
6. THE Finance_Metrics_Module SHALL compute every monetary value using decimal arithmetic.
7. WHEN the same Cash_Flow_Series is supplied twice, THE Finance_Metrics_Module SHALL return identical IRR results.
8. FOR ALL Cash_Flow_Series with a defined IRR, scaling every cash flow by the same positive factor SHALL produce the same IRR (scale-invariance property).
9. FOR ALL Cash_Flow_Series with a defined IRR, discounting the Cash_Flow_Series at the returned monthly rate SHALL produce a net present value within the 0.01 USD tolerance of zero (round-trip property).

### Requirement 2: Gross Margin computation

**User Story:** As a Business Head, I want Gross Margin for a title, so that I can check profitability before the meeting.

#### Acceptance Criteria

1. WHEN a Revenue_Basis greater than zero and a normalized cost in USD are supplied, THE Finance_Metrics_Module SHALL return Gross_Margin as `(Revenue_Basis - normalized_cost_usd) / Revenue_Basis * 100`, rounded to two decimal places.
2. IF the Revenue_Basis is less than or equal to zero, THEN THE Finance_Metrics_Module SHALL return a null Gross_Margin and a reason code NO_REVENUE_BASIS.
3. THE Finance_Metrics_Module SHALL use as the default Revenue_Basis the Total_Modeled_Value that the Guardrails_Engine computes for the LTV-to-Cost multiple.
4. WHERE a Finalised_Figure for revenue is supplied, THE Finance_Metrics_Module SHALL use the Finalised_Figure as the Revenue_Basis.
5. FOR ALL pairs of a positive Revenue_Basis and a non-negative cost, THE Finance_Metrics_Module SHALL return a Gross_Margin less than or equal to 100.

### Requirement 3: Variance computation

**User Story:** As a Business Head, I want Variance between benchmark and finalised figures, so that I can see how far the finalised case departs from the CineROI benchmark.

#### Acceptance Criteria

1. WHEN a Comparison_Figure and a non-zero Reference_Figure are supplied for a metric, THE Finance_Metrics_Module SHALL return the absolute Variance as `Comparison_Figure - Reference_Figure` and the percentage Variance as `(Comparison_Figure - Reference_Figure) / Reference_Figure * 100`, rounded to two decimal places.
2. THE Finance_Metrics_Module SHALL use the Benchmark_Figure as the default Reference_Figure and the Finalised_Figure as the default Comparison_Figure.
3. THE Finance_Metrics_Module SHALL compute Variance for cost, Revenue_Basis, Gross_Margin and IRR.
4. IF no Finalised_Figure is supplied for a metric, THEN THE Finance_Metrics_Module SHALL return a null Variance for that metric and a reason code NO_COMPARISON_FIGURE.
5. IF the Reference_Figure is zero, THEN THE Finance_Metrics_Module SHALL return a null percentage Variance and a reason code ZERO_REFERENCE.
6. FOR ALL metric pairs, swapping the Comparison_Figure and the Reference_Figure SHALL negate the absolute Variance (antisymmetry property).
7. FOR ALL metrics where the Comparison_Figure equals the Reference_Figure, THE Finance_Metrics_Module SHALL return an absolute Variance of zero.

### Requirement 4: Source-of-truth precedence and source labelling

**User Story:** As an FBP analyst, I want CineROI to show its benchmark verdict next to a verdict re-run on my finalised figures, so that I can see whether the numbers ARTHA locked change the recommendation.

#### Acceptance Criteria

1. THE Greenlighting_Decision_Companion SHALL always compute the Benchmark_Verdict from CineROI's modeled inputs, unchanged from the behaviour before this feature.
2. WHERE a Finalised_Figure is supplied for cost, revenue or a metric input, THE Greenlighting_Decision_Companion SHALL additionally compute a Finalised_Figures_Verdict by re-running the four guardrails with the Finalised_Figure in place of the modeled value for the mapped input, following the existing precedence `SUPPLIED > FITTED > FALLBACK`.
3. THE Greenlighting_Decision_Companion SHALL label every figure in its output (cost, Revenue_Basis, IRR, Gross_Margin, Variance inputs, Category_Score) with its Figure_Source, and SHALL label each figure in the Verdict_Comparison BENCHMARK or FINALISED.
4. WHEN Finalised_Figures are supplied, THE Greenlighting_Decision_Companion SHALL return a Verdict_Comparison containing the Benchmark_Verdict, the Finalised_Figures_Verdict, and for each of the four checks the benchmark value, the finalised value, and the delta (finalised minus benchmark).
5. WHEN no Finalised_Figure is supplied, THE Greenlighting_Decision_Companion SHALL return only the Benchmark_Verdict and SHALL omit the Verdict_Comparison block from the response, rather than return an empty block.
6. THE Greenlighting_Decision_Companion SHALL compute the Finalised_Figures_Verdict without writing to stored state, without replacing or overwriting the persisted Benchmark_Verdict, without changing the title's recommendation_status or DealStage, and without triggering the Built_In_Gate.
7. THE Greenlighting_Decision_Companion SHALL label the Finalised_Figures_Verdict "comparison only; the Benchmark_Verdict remains the CineROI recommendation".
8. FOR ALL titles with no supplied Finalised_Figures, THE Greenlighting_Decision_Companion SHALL return a Benchmark_Verdict equal to the Verdict produced before this feature and SHALL emit no Verdict_Comparison (benchmark-preservation property).
9. FOR ALL titles where the supplied Finalised_Figures equal the modeled values, THE Greenlighting_Decision_Companion SHALL return a Finalised_Figures_Verdict identical to the Benchmark_Verdict, with every per-check delta equal to zero (identity property).
10. WHEN a Finalised_Figure is received for a title, THE Greenlighting_Decision_Companion SHALL record the Finalised_Figure, kept apart from the modeled inputs that produce the Benchmark_Verdict, in a new immutable title version and preserve all earlier versions.
11. WHEN a Finalised_Figure is received for a title, THE Greenlighting_Decision_Companion SHALL retain the Benchmark_Figure computed before the Finalised_Figure was applied, so that Variance and the Verdict_Comparison can be reproduced.
12. IF a supplied Finalised_Figure is non-numeric, negative where a negative is invalid, or non-finite, THEN THE Greenlighting_Decision_Companion SHALL reject the submission with a field-level validation error and persist nothing.
13. FOR ALL titles and all subsets of supplied Finalised_Figures, THE Greenlighting_Decision_Companion SHALL label supplied fields SUPPLIED and every other figure FITTED or FALLBACK (source-label completeness property).

### Requirement 5: Premiere Categorisation

**User Story:** As a Programming user, I want a suggested Premiere Categorisation, so that I have a consistent A+/A/B/C starting point.

#### Acceptance Criteria

1. WHEN a Category_Score in the range 0 to 100 is supplied, THE Categorisation_Module SHALL return A_PLUS if the score is at least the A_PLUS minimum, otherwise A if at least the A minimum, otherwise B if at least the B minimum, otherwise C.
2. THE Categorisation_Module SHALL treat each Category_Thresholds minimum as inclusive.
3. IF a Category_Score is outside the range 0 to 100 or is non-finite, THEN THE Categorisation_Module SHALL return a validation error and no Premiere_Category.
4. THE Categorisation_Module SHALL validate that the A_PLUS minimum is greater than the A minimum, the A minimum is greater than the B minimum, and the B minimum is at least 0 and at most 100.
5. IF the configured Category_Thresholds fail validation, THEN THE Categorisation_Module SHALL reject the configuration at startup with a descriptive error and SHALL NOT use partial thresholds.
6. WHERE a Programming Total Score is supplied through the Integration_API or an input form, THE Greenlighting_Decision_Companion SHALL use the supplied score as the Category_Score and label it SUPPLIED.
7. WHERE no Programming Total Score is supplied, THE Greenlighting_Decision_Companion SHALL derive a Category_Score from CineROI guardrail results by a deterministic documented rule and label it FALLBACK.
8. THE Greenlighting_Decision_Companion SHALL label every returned Premiere_Category as a suggestion, and SHALL attach the Category_Score, the thresholds applied, and the Figure_Source of the score.
9. FOR ALL pairs of Category_Scores s1 <= s2 under the same thresholds, THE Categorisation_Module SHALL return a Premiere_Category for s2 that ranks at least as high as the category for s1 (monotonicity property).
10. FOR ALL valid Category_Scores and valid thresholds, THE Categorisation_Module SHALL return exactly one Premiere_Category (totality property).

### Requirement 6: Categorisation and finance configuration

**User Story:** As a platform administrator, I want thresholds and finance conventions in configuration, so that the Business can set real values without a code change.

#### Acceptance Criteria

1. THE Greenlighting_Decision_Companion SHALL read Category_Thresholds, the IRR horizon in months, the IRR iteration limit, and the Revenue_Basis selection from configuration.
2. THE Greenlighting_Decision_Companion SHALL ship illustrative default values for every item in criterion 1 and SHALL label each default "illustrative, pending business confirmation" in the configuration reference and in every output that applies the default.
3. THE Greenlighting_Decision_Companion SHALL stamp every output that uses a configured value with the configuration values applied.
4. WHEN a configuration value is changed, THE Greenlighting_Decision_Companion SHALL apply the new value to outputs generated after the change and SHALL leave previously stored outputs unchanged.
5. THE Greenlighting_Decision_Companion SHALL read the Category_Thresholds from the active model version parameters when present, and from the environment-level default otherwise.

### Requirement 7: Approval-routing preview

**User Story:** As a Greenlighting Committee member, I want to see which approval tier a deal falls in and who approves, so that I can prepare for the right decision path.

#### Acceptance Criteria

1. WHEN a deal cost in any supported currency is supplied, THE Routing_Module SHALL normalize the cost to USD with the existing currency layer and convert the USD amount to INR at the configured conversion rate before comparing with tier bounds.
2. THE Routing_Module SHALL resolve exactly one Approval_Tier for every non-negative cost.
3. THE Routing_Module SHALL treat each tier lower bound as inclusive and each tier upper bound as exclusive.
4. THE Routing_Module SHALL ship default Routing_Configuration with three tiers: below ₹5 Crore with Approver_Sequence CCO (DECIDE at the pre-greenlight meeting) followed by BUSINESS_HEAD (RECORD); at or above ₹5 Crore and below ₹128 Crore with CCO (RECOMMEND), CRO (AGREE), then CEO and CFO (DECIDE); and at or above ₹128 Crore with the same sequence followed by SPE (DECIDE).
5. THE Routing_Module SHALL read tier bounds, tier names, role labels, step kinds and step order from configuration and SHALL contain no tier bound or role sequence as a hard-coded constant.
6. THE Routing_Module SHALL return, with every Routing_Preview, the INR amount compared, the conversion rate, the rate date, and the rate source.
7. IF no conversion rate is available for the cost's currency or for INR on the rate date, THEN THE Routing_Module SHALL return a descriptive EXCHANGE_RATE_UNAVAILABLE error and no Approval_Tier.
8. IF the configured tiers contain a gap, an overlap, an unordered bound, or an empty Approver_Sequence, THEN THE Routing_Module SHALL reject the configuration at startup with a descriptive error.
9. THE Greenlighting_Decision_Companion SHALL label every Routing_Preview "advisory; ARTHA is the system of record for approvals".
10. THE Greenlighting_Decision_Companion SHALL limit Role_Labels in a Routing_Preview to labels; the Routing_Module SHALL NOT create, assign, or require CineROI users or `UserRole` values for those labels.
11. FOR ALL non-negative costs c1 <= c2 under the same configuration and conversion rate, THE Routing_Module SHALL return a tier for c2 whose lower bound is at least the lower bound of the tier for c1 (monotonicity property).
12. FOR ALL non-negative costs, THE Routing_Module SHALL return a tier whose bounds contain the INR amount compared (containment property).

### Requirement 8: Advisory-only routing and the existing high-budget gate

**User Story:** As a platform operator deploying CineROI alongside ARTHA, I want the built-in sign-off gate to be switchable to advisory, so that CineROI does not run a second approval chain.

#### Acceptance Criteria

1. THE Greenlighting_Decision_Companion SHALL NOT record, enforce, block on, or advance any approval step based on a Routing_Preview.
2. THE Greenlighting_Decision_Companion SHALL provide a Gate_Mode configuration value with permitted values BUILT_IN and ADVISORY, defaulting to BUILT_IN.
3. WHILE Gate_Mode is BUILT_IN, THE Greenlighting_Decision_Companion SHALL behave exactly as before this feature for the Built_In_Gate, including the strict greater-than comparison against 25,000,000 USD and the required CHIEF_CONTENT_OFFICER and CFO sign-offs.
4. WHILE Gate_Mode is ADVISORY, THE Greenlighting_Decision_Companion SHALL report the Built_In_Gate requirement as advisory information and SHALL NOT block finalization on missing Built_In_Gate sign-offs.
5. THE Greenlighting_Decision_Companion SHALL read the Built_In_Gate threshold from one configuration source shared by `approvals.py` and `quick_evaluate.py`, with the default value 25,000,000 USD.
6. THE Greenlighting_Decision_Companion SHALL return the current Gate_Mode with every response that reports the Built_In_Gate requirement.
7. IF the Gate_Mode value is not BUILT_IN or ADVISORY, THEN THE Greenlighting_Decision_Companion SHALL reject the configuration at startup with a descriptive error.
8. WHILE Gate_Mode is BUILT_IN, THE Greenlighting_Decision_Companion SHALL produce the same Built_In_Gate results for the five canonical seeded titles as before this feature (Demo_Invariance).

### Requirement 9: Meeting pack generation

**User Story:** As a Greenlighting Committee member, I want a presentation generated from system data, so that nobody builds the deck by hand.

#### Acceptance Criteria

1. WHEN an authorized user requests a Meeting_Pack for a title, THE Meeting_Pack_Generator SHALL return a PPTX file for download.
2. THE Meeting_Pack_Generator SHALL include in the Meeting_Pack the Benchmark_Verdict, the Verdict_Comparison when Finalised_Figures exist, the four guardrail checks with computed values and thresholds, the target purchase ceiling, the Premiere_Category with its Category_Score, IRR, Gross_Margin, Variance, the Routing_Preview, and the key drivers.
3. THE Meeting_Pack_Generator SHALL include the Figure_Source for every figure shown.
4. THE Meeting_Pack_Generator SHALL include a data-lineage slide listing each figure, its Figure_Source, the Model_Version_Stamp, the title version, and the generation timestamp.
5. WHEN a figure is null, THE Meeting_Pack_Generator SHALL show the reason code for that figure and SHALL NOT show a zero or blank in its place.
6. WHEN the same title version, model version, configuration and Deck_Template are supplied twice, THE Meeting_Pack_Generator SHALL produce a Meeting_Pack with identical slide text and figure values.
7. THE Meeting_Pack_Generator SHALL stamp the Meeting_Pack with the Model_Version_Stamp.
8. WHEN a Meeting_Pack is generated, THE Greenlighting_Decision_Companion SHALL append an audit-log entry recording the actor, the title, the title version, and the Model_Version_Stamp.
9. IF the title does not exist or has no completed valuation, THEN THE Meeting_Pack_Generator SHALL return a descriptive error and no file.
10. FOR ALL figures shown in a Meeting_Pack, THE Meeting_Pack_Generator SHALL show a value equal to the figure returned by the corresponding API response for the same title version (consistency property).

### Requirement 10: Replaceable deck template

**User Story:** As a platform administrator, I want the deck layout to be replaceable, so that the organisation's official template can be adopted once it exists.

#### Acceptance Criteria

1. THE Meeting_Pack_Generator SHALL render slides from a Deck_Template separate from the data-assembly code.
2. THE Greenlighting_Decision_Companion SHALL ship a default Deck_Template that renders every section listed in Requirement 9 criterion 2.
3. WHERE a replacement Deck_Template is configured, THE Meeting_Pack_Generator SHALL render the Meeting_Pack with the replacement Deck_Template without a code change to data assembly.
4. THE Meeting_Pack_Generator SHALL validate a configured Deck_Template at startup and SHALL reject a template that omits a required section with a descriptive error naming the section.
5. THE Meeting_Pack_Generator SHALL record the Deck_Template identifier in the data-lineage slide.

### Requirement 11: Greenlight Memo extension

**User Story:** As a content buyer, I want the existing Greenlight Memo to carry the new figures, so that the one-page brief stays complete.

#### Acceptance Criteria

1. THE Greenlight_Memo SHALL continue to print the existing content (financial summary, guardrail checks, negotiation playbook, sign-off block) unchanged when Gate_Mode is BUILT_IN.
2. WHERE categorisation, IRR, Gross_Margin, Variance or a Routing_Preview is available for the title, THE Greenlight_Memo SHALL include each available item with its Figure_Source.
3. WHERE the Routing_Preview is shown, THE Greenlight_Memo SHALL show the advisory label from Requirement 7 criterion 9.

### Requirement 12: Success-ratio funnel report

**User Story:** As an Assurance reviewer, I want a success-ratio funnel, so that I can see how titles progress by verdict and deal stage.

#### Acceptance Criteria

1. WHEN a Success_Funnel is requested, THE Reports_Module SHALL return the count of titles for every combination of Verdict and DealStage.
2. WHEN a Success_Funnel is requested, THE Reports_Module SHALL return for each Verdict the ratio of titles that reached APPROVED or CLOSED_WON to the titles with that Verdict, rounded to two decimal places.
3. IF a Verdict has zero titles, THEN THE Reports_Module SHALL return a null ratio for that Verdict and SHALL NOT divide by zero.
4. THE Reports_Module SHALL include only each title's latest Verdict and current DealStage.
5. WHERE a date range is supplied, THE Reports_Module SHALL include only titles whose latest valuation falls in the range.
6. FOR ALL title sets, THE Reports_Module SHALL return funnel counts whose sum equals the number of titles in scope (conservation property).

### Requirement 13: Predicted-versus-actual accuracy over time

**User Story:** As an Assurance reviewer, I want accuracy over time, so that I can see whether CineROI predictions track outcomes.

#### Acceptance Criteria

1. WHEN an Accuracy_Series is requested, THE Reports_Module SHALL return, per time period, the predicted value, the actual value, the absolute error and the MAPE for titles with backtest ground truth, reusing the existing backtest data and accuracy functions.
2. THE Reports_Module SHALL support monthly and quarterly periods, defaulting to quarterly.
3. IF a period has no titles with ground truth, THEN THE Reports_Module SHALL return a null accuracy for the period and the title count zero.
4. THE Reports_Module SHALL label each period with the Model_Version_Stamp of the model versions used.
5. THE Reports_Module SHALL leave existing backtest, calibration, and dashboard outputs unchanged.
6. FOR ALL periods, THE Reports_Module SHALL return a MAPE equal to the MAPE the existing accuracy function returns for the same titles (consistency property).

### Requirement 14: Decision turnaround and ageing

**User Story:** As an Assurance reviewer, I want turnaround and ageing from the audit trail, so that I can see how long decisions take and which titles are stale.

#### Acceptance Criteria

1. WHEN a Turnaround_Report is requested, THE Reports_Module SHALL compute, per title, the elapsed time between consecutive `deal_stage_transition` audit entries using the audit entry `created_at` timestamps.
2. THE Reports_Module SHALL compute, per DealStage, the count, median, and 90th-percentile elapsed time of titles that left that stage.
3. THE Reports_Module SHALL compute the ageing of each title that is not in CLOSED_WON, CLOSED_LOST or PASSED as the time between the latest transition (or title creation when none exists) and the report time.
4. THE Reports_Module SHALL group ageing into configurable buckets, defaulting to 0 to 7 days, 8 to 30 days, and over 30 days.
5. IF a stage has no completed transitions, THEN THE Reports_Module SHALL return null statistics for the stage and a count of zero.
6. THE Reports_Module SHALL compute the Turnaround_Report from the audit trail only and SHALL NOT write to the audit trail.
7. FOR ALL title histories, the per-title elapsed times SHALL sum to the elapsed time between the first and latest recorded transition (conservation property).

### Requirement 15: Integration interface contract

**User Story:** As an ARTHA integration developer, I want a documented, versioned REST contract, so that ARTHA can call CineROI at each of the four steps.

#### Acceptance Criteria

1. THE Integration_API SHALL expose a versioned path under `/api/v1/integration/` and SHALL publish its request and response schemas in the generated OpenAPI document.
2. WHEN a Service_Caller submits a title with an External_ID and optional Finalised_Figures, THE Integration_API SHALL return an Integration_Response containing the Benchmark_Verdict, the four checks, the target purchase ceiling, the Premiere_Category, IRR, Gross_Margin and Variance each with its Figure_Source, the Verdict_Comparison (only when Finalised_Figures were supplied, otherwise the field is absent), the Routing_Preview, a Meeting_Pack link, a Greenlight_Memo link, the Model_Version_Stamp, and the title version.
3. WHEN a Service_Caller submits a cost in a supported currency or in INR with Cr or Lakh shorthand, THE Integration_API SHALL normalize the cost with the existing currency layer.
4. THE Integration_API SHALL map each External_ID to one CineROI title, creating the title on first submission and appending a new title version on later submissions.
5. THE Integration_API SHALL carry the API version in every Integration_Response.
6. IF a request omits a required field or contains an invalid value, THEN THE Integration_API SHALL return HTTP 422 with a field-level error list and persist nothing.
7. THE Integration_API SHALL serialize every monetary and percentage value as a JSON string.
8. WHEN an Integration_Response is serialized to JSON and parsed back, THE Integration_API SHALL produce an object equal to the original (round-trip property).
9. THE Integration_API SHALL avoid breaking changes within a major API version and SHALL document additions as optional fields.
10. THE Integration_API SHALL provide a read operation returning the latest Integration_Response for an External_ID without creating a new title version.

### Requirement 16: Service-to-service authentication

**User Story:** As a platform operator, I want service callers authenticated separately from human users, so that ARTHA can call CineROI without an interactive SSO session.

#### Acceptance Criteria

1. THE Integration_API SHALL authenticate every request using a Service_Caller credential and SHALL accept no unauthenticated request.
2. THE Integration_API SHALL accept a signed, expiring service credential identifying the Service_Caller, building on the existing service-credential mechanism (R19.5).
3. THE Integration_API SHALL verify the credential signature, expiry, and an allow-list of permitted Service_Callers before processing the request.
4. IF the credential is missing, invalid, expired, revoked, or not on the allow-list, THEN THE Integration_API SHALL return HTTP 401 with the standard error envelope and persist nothing.
5. THE Integration_API SHALL restrict a Service_Caller to the Integration_API routes and SHALL reject a Service_Caller credential on human-user routes.
6. THE Integration_API SHALL record the Service_Caller identity as the actor on every audit-log entry the call creates.
7. THE Integration_API SHALL read the service signing secret from configuration distinct from the user-session secret and SHALL NOT write it to logs.
8. THE Integration_API SHALL apply a per-Service_Caller rate limit from configuration and return HTTP 429 when the limit is exceeded.
9. WHERE the deployment environment is production, THE Greenlighting_Decision_Companion SHALL reject startup when the service signing secret is unset or equals the user-session secret.

### Requirement 17: Idempotency

**User Story:** As an ARTHA integration developer, I want retried calls to be safe, so that network retries never create duplicate titles, versions, or audit entries.

#### Acceptance Criteria

1. THE Integration_API SHALL require a Request_Key on every submission.
2. WHEN a submission arrives with an External_ID and Request_Key already processed with an identical payload, THE Integration_API SHALL return the stored Integration_Response and SHALL NOT create a title, a title version, or an audit entry.
3. IF a submission arrives with an External_ID and Request_Key already processed with a different payload, THEN THE Integration_API SHALL return HTTP 409 with an IDEMPOTENCY_CONFLICT error and persist nothing.
4. WHEN a submission arrives with a new Request_Key for a known External_ID, THE Integration_API SHALL append a new title version and return a new Integration_Response.
5. THE Integration_API SHALL retain Request_Key records for a configurable retention period, defaulting to 30 days.
6. WHEN two submissions with the same External_ID and Request_Key arrive concurrently, THE Integration_API SHALL process exactly one and return the stored response for the other.
7. FOR ALL payloads, submitting the same External_ID, Request_Key and payload N >= 1 times SHALL leave the same number of title versions and audit entries as submitting once (idempotence property).

### Requirement 18: Reproducibility, audit and model-version stamping

**User Story:** As an Assurance reviewer, I want every new output reproducible and traceable, so that I can explain any figure after the fact.

#### Acceptance Criteria

1. THE Greenlighting_Decision_Companion SHALL stamp each Integration_Response, Meeting_Pack and report with the Model_Version_Stamp and the configuration values applied.
2. WHEN a Meeting_Pack, Integration_Response, or Finalised_Figure submission is created, THE Greenlighting_Decision_Companion SHALL append an audit-log entry with the actor, subject, action, before and after values, and model version.
3. THE Greenlighting_Decision_Companion SHALL write audit entries append-only and SHALL NOT update or delete an existing audit entry.
4. THE Greenlighting_Decision_Companion SHALL preserve all earlier model versions and title versions.
5. WHEN the same title version, model version, and configuration are evaluated twice, THE Greenlighting_Decision_Companion SHALL return identical figures.
6. THE Greenlighting_Decision_Companion SHALL allow retrieval of the exact figures an earlier output reported, by title version and model version.

### Requirement 19: Stakeholder-tailored views

**User Story:** As a stakeholder in the greenlighting process, I want the outputs shaped for my role in the process, so that I can act without a new workflow screen.

#### Acceptance Criteria

1. THE Greenlighting_Decision_Companion SHALL present the suggested Premiere_Category with its Category_Score and thresholds as the Programming view.
2. THE Greenlighting_Decision_Companion SHALL present a benchmark-versus-finalised comparison with Variance and the side-by-side Verdict_Comparison (Benchmark_Verdict, Finalised_Figures_Verdict and per-check deltas, shown only when Finalised_Figures exist), and sensitivity of the four checks to the Finalised_Figures through the existing What-If explorer, as the FBP view.
3. THE Greenlighting_Decision_Companion SHALL present the pre-meeting financial check (Benchmark_Verdict, the Finalised_Figures_Verdict when Finalised_Figures exist, IRR, Gross_Margin, Variance, target ceiling) as the Business Head view.
4. THE Greenlighting_Decision_Companion SHALL present the Meeting_Pack download and Routing_Preview as the Greenlighting Committee view.
5. THE Greenlighting_Decision_Companion SHALL present the Success_Funnel, Accuracy_Series and Turnaround_Report as the Assurance view.
6. THE Greenlighting_Decision_Companion SHALL implement each Stakeholder_View as a section of an existing page or API response, and SHALL NOT add an approve, reject, send-back, or submit action for any ARTHA step.
7. THE Greenlighting_Decision_Companion SHALL apply the existing role-based access checks to every Stakeholder_View.

### Requirement 20: Demo invariance and inert defaults

**User Story:** As a maintainer, I want the new features additive and inert by default, so that existing verdicts, dashboard figures and tests do not change.

#### Acceptance Criteria

1. WHILE Gate_Mode is BUILT_IN, THE Greenlighting_Decision_Companion SHALL produce Benchmark_Verdicts for the five canonical seeded titles identical to the Verdicts before this feature, whether or not a Finalised_Figure is supplied, because the Finalised_Figures_Verdict never alters the Benchmark_Verdict.
2. WHILE default configuration applies, THE Greenlighting_Decision_Companion SHALL leave the dashboard figures at 15 titles, $116.9M, 3.48x and 7-3-5.
3. THE Greenlighting_Decision_Companion SHALL add new response fields as additive optional fields to existing responses and SHALL leave existing field names and types unchanged.
4. THE Greenlighting_Decision_Companion SHALL pass the existing demo-invariance guard tests (such as `backend/tests/domain/test_demo_invariance.py`) with default configuration.
5. THE Greenlighting_Decision_Companion SHALL keep the new capabilities available without any change to the stored data of existing titles.
6. THE Greenlighting_Decision_Companion SHALL require no database migration that alters or drops an existing column.
7. THE Greenlighting_Decision_Companion SHALL compute IRR, Gross_Margin, Variance, categorisation, the Routing_Preview and the Verdict_Comparison as pure additive outputs that do not alter the Benchmark_Verdict.

### Requirement 21: Documentation and in-app guidance

**User Story:** As a CineROI user, operator or integration developer, I want the new features documented where I look for help, so that I can read the figures, operate the service and integrate without reading the code.

#### Acceptance Criteria

1. THE In_App_Guide SHALL describe how to read IRR, Gross_Margin and Variance, Premiere_Category, the Routing_Preview, the side-by-side Verdict_Comparison, the Meeting_Pack and the new reports, as step-by-step how-to recipes.
2. THE In_App_Guide SHALL define the terms IRR, Gross Margin, Variance, Premiere Categorisation, Approval Routing Preview, Benchmark Verdict, Finalised-Figures Verdict, Meeting Pack, Gate Mode and Integration Interface in its glossary.
3. WHILE a threshold, tier or default is illustrative and pending business confirmation, THE In_App_Guide SHALL carry the existing "illustrative / pending business confirmation" label next to that value.
4. THE Reference_Docs SHALL state the formulas, defaults, rounding rules and null and reason-code behaviour for IRR, Gross_Margin, Variance, categorisation and the INR-tier routing, including the dated INR conversion and the optional fixed override rate.
5. THE Reference_Docs SHALL describe where the Greenlighting_Decision_Companion sits relative to the external greenlighting workflow, the integration flow, service authentication and idempotency, and SHALL state that routing is advisory and adds no second approval chain.
6. THE Integration_Guide SHALL document the endpoints, the request and response contract with an example payload, how to obtain and rotate the service credential, the allow-list, idempotency semantics, error codes, the versioning policy, and the functions CineROI does not perform (approvals, SAP integration, Deal Memo creation).
7. THE `docs/PRODUCTION.md` document SHALL list the new environment settings (Gate_Mode, service signing secret, allow-list, rate limit, idempotency retention, deck template path) and the steps to replace the Deck_Template.
8. THE `docs/OVERVIEW.md` document and `README.md` SHALL point to the companion features and to the Integration_Guide.
9. THE documentation SHALL refer to the external system generically and by requirement ID only, and SHALL contain no person names, email addresses or verbatim passages from the source documents.
10. THE NotebookLM export SHALL be regenerated after the documentation changes.

### Requirement 22: Native cost cap for large-denomination deals

**User Story:** As a content buyer, I want to enter INR deals of ₹100 Cr and above, so that high-value deals, including the ₹128 Cr and above routing tier, can be evaluated in every entry path.

#### Acceptance Criteria

1. THE Greenlighting_Decision_Companion SHALL accept a Native_Cost from 0.01 up to and including the Native_Cost_Cap through Asset Studio, batch ingest, quick evaluate and the Integration_API.
2. IF a Native_Cost is greater than the Native_Cost_Cap, is zero or negative, or is not numeric, THEN THE Greenlighting_Decision_Companion SHALL reject the submission with a field-level error naming the cost field and SHALL persist nothing.
3. WHEN an INR deal of ₹128 Cr is submitted through Asset Studio, batch ingest or the Integration_API, THE Greenlighting_Decision_Companion SHALL persist the title and SHALL resolve its Routing_Preview to the tier `128_CR_AND_ABOVE`.
4. THE Cost_Range_Constraint SHALL enforce the same lower and upper bound as the validation applied at the API, ingestion, integration and frontend layers.
5. THE Greenlighting_Decision_Companion SHALL change the Cost_Range_Constraint through a new migration that drops and recreates the constraint with the Native_Cost_Cap as its upper bound, with no change to any column type and no change to any stored data.
6. IF a downgrade of that migration finds a title whose Native_Cost exceeds the previous upper bound of 999,999,999.99, THEN THE migration SHALL stop with a descriptive error and SHALL leave the stored data and the constraint unchanged.
7. THE Greenlighting_Decision_Companion SHALL treat the replacement of the Cost_Range_Constraint as an approved exception to Requirement 20 criterion 6, because the migration alters a CHECK constraint and alters or drops no column.
8. THE Greenlighting_Decision_Companion SHALL supersede the native cost upper bound stated in criterion 1.8 of the earlier `cineroi-ai` specification with the Native_Cost_Cap.
9. WHEN a cost within the Native_Cost_Cap is normalized to USD, THE Greenlighting_Decision_Companion SHALL produce a normalized cost that fits the `financial_projections.normalized_cost_usd` column.
10. THE Greenlighting_Decision_Companion SHALL leave the seeded data, the five canonical Verdicts and the dashboard figures unchanged by the cap change (Demo_Invariance).
11. WHEN the migration is applied, reverted and applied again on a database that holds no cost above the previous upper bound, THE migration SHALL complete each step and leave the Cost_Range_Constraint at the Native_Cost_Cap bound.
12. FOR ALL Native_Cost values, THE cost validation SHALL accept a value if and only if the value is at least 0.01 and at most the Native_Cost_Cap (boundary property).

### Requirement 23: Verdict-capped suggested category

**User Story:** As a Programming user, I want the suggested category to respect the benchmark verdict, so that a title the engine tells us to negotiate hard or pass on is not suggested as an A.

#### Acceptance Criteria

1. WHILE the Category_Score source is FALLBACK, THE Categorisation_Module SHALL derive the Raw_Category from the uncapped Category_Score under the configured Category_Thresholds.
2. WHILE the Category_Score source is FALLBACK, THE Greenlighting_Decision_Companion SHALL set the Final_Category to the lower-ranked of the Raw_Category and the Verdict_Cap for the Benchmark_Verdict.
3. THE Verdict_Cap SHALL default to B for NEGOTIATE_HARD, C for PASS and no cap for GREENLIGHT.
4. WHILE the Category_Score source is SUPPLIED, THE Greenlighting_Decision_Companion SHALL set the Final_Category equal to the Raw_Category.
5. THE Greenlighting_Decision_Companion SHALL return the uncapped Category_Score, the Raw_Category, the applied Verdict_Cap or the value none, and the Final_Category with every suggested category.
6. THE Greenlighting_Decision_Companion SHALL read the Verdict_Cap mapping from the companion configuration block and SHALL label the default mapping "illustrative, pending business confirmation".
7. IF the configured Verdict_Cap mapping names a Verdict or a Premiere_Category that does not exist, or omits a Verdict, THEN THE Greenlighting_Decision_Companion SHALL reject the configuration with a descriptive error and SHALL NOT use a partial mapping.
8. THE Greenlighting_Decision_Companion SHALL leave the Benchmark_Verdict and the uncapped Category_Score unchanged by the Verdict_Cap.
9. FOR ALL FALLBACK Category_Scores, thresholds and Verdicts, THE Final_Category SHALL rank no higher than the Verdict_Cap and no higher than the Raw_Category, and SHALL equal the Raw_Category when the Verdict is GREENLIGHT (cap property).
10. FOR ALL SUPPLIED Category_Scores and Verdicts, THE Final_Category SHALL equal the Raw_Category (supplied-score invariance property).

### Requirement 24: Re-model on a changed integration submission

**User Story:** As an ARTHA integration developer, I want a corrected cost or title field in a later submission to refresh the benchmark, so that CineROI never reports a verdict on stale inputs.

#### Acceptance Criteria

1. WHEN a later submission for an existing External_ID carries Modeling_Inputs that differ from those that produced the active title version, THE Integration_API SHALL re-derive the modeled inputs by the same path as a first submission, append a new title version with earlier versions preserved, and run the Guardrails_Engine evaluation on the new version.
2. WHEN a submission is REMODELED, THE Integration_API SHALL return a Benchmark_Verdict and benchmark figures equal to those of a first submission of the same payload (equivalence property).
3. WHEN a later submission for an existing External_ID carries Modeling_Inputs equal to those of the active title version, THE Integration_API SHALL carry the active snapshot forward, append the new finalised figures or Programming Total Score, and SHALL NOT re-derive modeled inputs.
4. WHEN a later submission omits Finalised_Figures or a Programming Total Score that an earlier version supplied, THE Integration_API SHALL carry the earlier value forward unless the new payload replaces it.
5. WHEN a submission is REMODELED, THE Integration_API SHALL update the descriptive fields of the title record (name, cost, currency and asset type) to the latest submission and SHALL leave every earlier title version unchanged and retrievable.
6. THE Integration_API SHALL record the path taken, REMODELED or FIGURES_ONLY, and the before and after Modeling_Inputs in the audit entry of each later submission.
7. WHEN a submission repeats an External_ID, Request_Key and payload already stored, THE Integration_API SHALL return the stored response and SHALL NOT re-model (Requirement 17 is preserved).
8. WHEN an earlier title version is retrieved after a REMODELED submission, THE Integration_API SHALL return the response that version produced.
9. FOR ALL submissions, THE Integration_API SHALL re-model if and only if the Modeling_Inputs differ from those of the active version (re-model decision property).

### Requirement 25: Illustrative label for IRR based on modeled cash flows

**User Story:** As a Business Head, I want IRR and Gross_Margin from modeled cash flows labelled as illustrative, so that nobody mistakes them for FBP-finalised figures.

#### Acceptance Criteria

1. WHILE the Figure_Source of an IRR or Gross_Margin figure is BENCHMARK, THE Greenlighting_Decision_Companion SHALL attach the Illustrative_IRR_Label to that figure.
2. THE Greenlighting_Decision_Companion SHALL carry the Illustrative_IRR_Label in the companion bundle and in the Integration_Response as an additive optional field next to each IRR and Gross_Margin figure.
3. THE Greenlighting_Decision_Companion SHALL show the Illustrative_IRR_Label next to every IRR and Gross_Margin figure in the Stakeholder_Views, the Greenlight_Memo and the Meeting_Pack, including the Meeting_Pack lineage slide.
4. WHILE the Figure_Source of an IRR or Gross_Margin figure is SUPPLIED, THE Greenlighting_Decision_Companion SHALL show the source SUPPLIED in place of the Illustrative_IRR_Label.
5. THE In_App_Guide and the Reference_Docs SHALL state that IRR and Gross_Margin computed from modeled cash flows are illustrative, using the Illustrative_IRR_Label.
6. WHEN an IRR is null with a reason code, THE Greenlighting_Decision_Companion SHALL show the reason code and the Illustrative_IRR_Label only when the Figure_Source is BENCHMARK.

## Resolved Decisions

The following were confirmed by the user and are decided, not open. They override any contrary default in the Open Questions table.

1. **Service credential scope.** A Service_Caller credential is rejected with HTTP 403 on every human and non-integration route and reaches only the two Integration_API routes (Requirement 16 criterion 5).
2. **Service audit actor.** Audit entries created by a service call keep `audit_log.actor_id` NULL and record the Service_Caller name inside `after_value`. No service rows are added to `users`.
3. **IRR multiple roots.** Multiple roots remain a detail under the `NO_CONVERGENCE` reason code, with the candidate rates listed in the detail. No new reason code is added.
4. **Companion configuration validation.** The model-version companion block is validated at startup when the database is reachable, and otherwise on every resolve. An invalid block fails closed with HTTP 500 on companion routes only.
5. **Stakeholder access.** Every Stakeholder_View is visible to all authenticated roles. Entering Finalised_Figures is limited to the existing override-capable roles (CONTENT_BUYER, CHIEF_CONTENT_OFFICER, CFO). This specification adds no roles.
6. **Monthly margin override.** The small additive optional `monthly_margin` override on `evaluate_scenario` is approved. Behaviour is unchanged when the override is absent.
7. **Native cost cap.** The Native_Cost_Cap is raised to 999,999,999,999.99 by a CHECK-constraint-only migration (Requirement 22). This is an approved exception to Requirement 20 criterion 6.
8. **Verdict-capped category.** A FALLBACK category is capped by the Benchmark_Verdict; a SUPPLIED category is never capped (Requirement 23).
9. **Re-model on change.** A later integration submission with changed Modeling_Inputs re-models and appends a new version (Requirement 24).
10. **Illustrative IRR.** IRR and Gross_Margin from modeled cash flows carry the Illustrative_IRR_Label on every surface (Requirement 25).

## Open Questions for Business Confirmation

Each item carries a labelled default so design and implementation can proceed. All defaults are **illustrative, pending business confirmation**. Each default lives in configuration (Requirement 6), so an answer changes a value and needs no redesign.

| # | Question | Labelled default used in this document |
|---|----------|----------------------------------------|
| 1 | Categorisation threshold values, and which score drives them. The BRD says the Business defines thresholds but does not give values. | Category_Score on a 0 to 100 scale. Illustrative minimums: A_PLUS 85, A 70, B 55, C below 55. Score source: the Programming Total Score when supplied (SUPPLIED), otherwise a CineROI-derived score from guardrail results (FALLBACK). |
| 2 | IRR cash-flow basis, period, and discount convention. | Monthly periods. Outflows from the milestone schedule, inflows equal to the monthly margin through a horizon of 36 months (illustrative), or the license term when known. IRR solves for zero NPV with no external discount rate. Annualized as `(1 + monthly)^12 - 1`. |
| 3 | Gross Margin definition (revenue basis). | `(Revenue_Basis - cost) / Revenue_Basis`, with Revenue_Basis = Total_Modeled_Value from the LTV-to-Cost calculation, or the FBP-finalised revenue when supplied. |
| 4 | What Variance is measured against. | Reference = CineROI benchmark, Comparison = FBP-finalised. Null when no finalised figure exists. |
| 5 | **Resolved.** Should supplied Finalised_Figures also drive the four-guardrail Verdict, or only the new finance outputs? | **Decision: show both verdicts side by side.** The Benchmark_Verdict is always computed from modeled inputs and stays the persisted, shown and demo-guarded verdict. When Finalised_Figures are supplied, a read-only Finalised_Figures_Verdict is also computed (supplied figures take precedence for the mapped inputs) and returned in a Verdict_Comparison with per-check deltas. It never overwrites the persisted verdict, never changes recommendation_status or DealStage, and never triggers the Built_In_Gate. With no supplied figures, no comparison block is returned. Design confirms the field mapping. |
| 6 | ₹ tier conversion rate: source, date, and whether ARTHA uses a fixed budget rate. | Existing `exchange_rates` table, INR rate on the valuation date, returned with the preview. A configured fixed override rate with its own effective date is available if the Business prefers a budget rate. |
| 7 | Meeting-pack template ownership. | Platform administrators own the Deck_Template. A default template ships; the official one replaces it by configuration when designed. |
| 8 | **Resolved by design.** Service-to-service authentication the ARTHA/BTP side can use. | Signed, expiring service credential (existing mechanism) with an allow-list, restricted to the integration routes (Resolved Decisions 1 and 2). OAuth2 client-credentials remains a documented future upgrade behind the verifier seam. |
| 9 | **Resolved by design.** Behaviour of the existing 25,000,000 USD CCO and CFO gate when deployed alongside ARTHA. | Gate_Mode BUILT_IN by default. ADVISORY available for ARTHA deployments; it reports outstanding roles without blocking. |
| 10 | **Resolved by design.** Audit coverage for turnaround. | Turnaround is computed from `deal_stage_transition` entries only, with a coverage note on the report. No additional audit events are added. |
