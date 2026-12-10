# CineROI Integration Guide

This guide is for developers of an external greenlighting workflow system that calls CineROI at its decision steps. It describes the Integration_API: its two endpoints, the request and response contract, service authentication, idempotency, error codes, versioning, and what CineROI does not do.

The external system is referred to generically. All example data is fictional.

The generated OpenAPI document is the machine-readable contract. It is served at `/api/v1/openapi.json`. The integration operations carry the tag `integration`.

---

## 1. What the Integration_API does

Given a title identified by your own identifier (the **External_ID**), CineROI returns an **Integration_Response** containing:

- the Benchmark_Verdict (`GREENLIGHT`, `NEGOTIATE_HARD` or `PASS`), its four guardrail checks and the target purchase ceiling;
- IRR, Gross_Margin and Variance, each with its source;
- a suggested Premiere_Category;
- an advisory Routing_Preview;
- the side-by-side Verdict_Comparison, only when you supplied finalised figures;
- the Model_Version_Stamp, the title version, and links to the human Meeting_Pack and Greenlight_Memo.

CineROI maps each External_ID (per service caller) to one CineROI title. The first submission creates the title. Later submissions append a new title version. Earlier versions are never changed.

---

## 2. Endpoints

Base path: `/api/v1/integration/v1`. The second `v1` is the integration major version (see section 9).

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/api/v1/integration/v1/titles/{external_id}/evaluations` | Submit a title for evaluation, or replay an earlier submission. |
| `GET` | `/api/v1/integration/v1/titles/{external_id}/evaluation` | Read the latest stored evaluation. Writes nothing. |

Those are the only two operations. Both accept only the service credential (section 4). A bearer token is refused.

### POST: submit an evaluation

Headers:

| Header | Required | Notes |
|---|---|---|
| `X-Service-Credential` | yes | The signed service credential. |
| `Idempotency-Key` | yes | A unique key for this submission (section 5). A missing or blank key returns 422. |
| `Content-Type` | yes | `application/json`. |

`external_id` in the path must equal `external_id` in the body, otherwise the call returns 422 with code `MISMATCH`.

### GET: read the latest evaluation

Headers: `X-Service-Credential`.

Query parameter `title_version` (optional): a version number (digits, for example `2`) or a title version id (UUID). Without it, the latest stored evaluation is returned. A value that is neither returns 422 with field `title_version`. An unknown External_ID or version returns 404 `TITLE_NOT_FOUND`.

GET returns the response that the requested version produced, exactly as stored. After a later submission re-models the title, an earlier version still returns the response it originally produced.

---

## 3. Request and response contract

### Request body

Unknown fields are rejected (422). Only the first four fields are required.

| Field | Type | Notes |
|---|---|---|
| `external_id` | string, 1 to 200 chars | Your identifier for the title. Must match the path. |
| `title_name` | string, 1 to 500 chars | |
| `asset_type` | string | One of `ORIGINAL_SERIES`, `ORIGINAL_FILM`, `LICENSED_LIBRARY`, `CO_PRODUCTION`. |
| `cost` | number, numeric string or shorthand string | Native acquisition cost or budget. Shorthand: `"12 Cr"`, `"3 Lakh"`, `"1.5M"`, `"500k"`, `"2B"`. |
| `currency` | string, optional | `USD`, `INR`, `EUR` or `GBP`. Defaults to `INR` for Cr or Lakh shorthand, otherwise `USD`. Cr and Lakh shorthand with any currency other than `INR` returns `CURRENCY_MISMATCH`. |
| `finalised_figures` | object, optional | Finalised figures (below). Enables `verdict_comparison`. |
| `programming_total_score` | number 0 to 100, optional | Supplied score used for the category (below). |
| `target_territories` | list of strings, optional | |
| `synopsis` | string, optional | The title name is used when omitted. |
| `genre_tag`, `content_format` | string, optional | |
| `projected_viewing_hours` | number >= 0, optional | With `viewing_hours_unit` (`hours`, `minutes` or `seconds`; default `hours`). |
| `talent_pedigree_score` | number 0 to 10, optional | |
| `license_duration_months` | integer >= 1, optional | |
| `is_exclusive` | boolean, default `false` | |
| `churn_reduction_pct` | number 0 to 100, optional | |
| `is_franchise`, `franchise_order`, `parent_title_viewing_hours`, `parent_completion_rate` | optional | `franchise_order` >= 1; `parent_completion_rate` 0 to 1. |
| `production_stage`, `buzz_level`, `source_ip_provenance`, `release_window`, `release_month`, `vernacular_track_count` | optional | `buzz_level` is `LOW`, `MEDIUM` or `HIGH`; `release_month` is 1 to 12. The enumerated values are listed in the OpenAPI document and in the Asset Studio form. |

`finalised_figures` fields (all optional, numbers may be JSON numbers or strings): `cost` (in `currency`), `currency`, `revenue` (Revenue_Basis, USD), `projected_viewing_hours`, `churn_reduction_pct`, `monthly_margin` (may be negative). The same validation applies as on the human route, so the same figure produces the same field-level error.

### Native cost range

A native cost is accepted from `0.01` up to and including `999,999,999,999.99`, in the submitted currency. A value that is zero, negative, non-numeric, not finite or above the cap returns 422 with field `cost` and code `OUT_OF_RANGE` or `INVALID_AMOUNT`, and nothing is stored. This allows large INR deals: an INR 128 Cr submission resolves to the routing tier `128_CR_AND_ABOVE`.

### Example request

```bash
curl -sS -X POST "https://cineroi.example.internal/api/v1/integration/v1/titles/EXT-2025-0417/evaluations" \
  -H "X-Service-Credential: $CINEROI_SERVICE_CREDENTIAL" \
  -H "Idempotency-Key: 6f1d3c0e-9b7a-4e55-8a52-2d0f4b1c7a90" \
  -H "Content-Type: application/json" \
  -d '{
    "external_id": "EXT-2025-0417",
    "title_name": "Harbour Lights",
    "asset_type": "ORIGINAL_SERIES",
    "cost": "12 Cr",
    "target_territories": ["IN", "AE"],
    "genre_tag": "drama",
    "projected_viewing_hours": "48000000",
    "talent_pedigree_score": "7.5",
    "is_exclusive": true,
    "finalised_figures": {
      "cost": "118000000",
      "currency": "INR",
      "revenue": "2100000",
      "monthly_margin": "42000"
    },
    "programming_total_score": "72"
  }'
```

```powershell
$headers = @{
  "X-Service-Credential" = $env:CINEROI_SERVICE_CREDENTIAL
  "Idempotency-Key"      = [guid]::NewGuid().ToString()
}
$body = @{
  external_id   = "EXT-2025-0417"
  title_name    = "Harbour Lights"
  asset_type    = "ORIGINAL_SERIES"
  cost          = "12 Cr"
  genre_tag     = "drama"
  finalised_figures = @{ cost = "118000000"; currency = "INR"; revenue = "2100000" }
} | ConvertTo-Json -Depth 5

Invoke-RestMethod -Method Post `
  -Uri "https://cineroi.example.internal/api/v1/integration/v1/titles/EXT-2025-0417/evaluations" `
  -Headers $headers -ContentType "application/json" -Body $body
```

Reading the latest evaluation:

```bash
curl -sS "https://cineroi.example.internal/api/v1/integration/v1/titles/EXT-2025-0417/evaluation" \
  -H "X-Service-Credential: $CINEROI_SERVICE_CREDENTIAL"
```

```powershell
Invoke-RestMethod -Uri "https://cineroi.example.internal/api/v1/integration/v1/titles/EXT-2025-0417/evaluation?title_version=2" `
  -Headers @{ "X-Service-Credential" = $env:CINEROI_SERVICE_CREDENTIAL }
```

### Example response (abridged)

The numbers below are fictional and only show the shape. Both POST and GET return HTTP 200 with this body.

```json
{
  "api_version": "1",
  "external_id": "EXT-2025-0417",
  "title_id": "0b8f1c52-3a6e-4b0a-9d6e-5c1d7e2a9f10",
  "title_version": 1,
  "title_version_id": "c4a7d9e1-52b3-4f68-8e0b-1a2f3c4d5e6f",
  "model_version_stamp": "7e3b2a10-6c4d-4f5a-b8e9-0d1c2b3a4f5e",
  "config_applied": {},
  "benchmark_verdict": {
    "verdict": "NEGOTIATE_HARD",
    "source": "BENCHMARK",
    "checks": [
      {
        "name": "CPVH",
        "computed_value": "0.31",
        "threshold": "0.25",
        "passed": false,
        "breached": true,
        "shortfall_magnitude": "0.24",
        "correctable": true
      }
    ],
    "target_purchase_ceiling_usd": "1180000.00"
  },
  "verdict_comparison": {
    "label": "comparison only; the Benchmark_Verdict remains the CineROI recommendation",
    "benchmark": { "verdict": "NEGOTIATE_HARD", "source": "BENCHMARK", "checks": [] },
    "finalised": { "verdict": "GREENLIGHT", "source": "FINALISED", "checks": [] },
    "deltas": [],
    "verdict_changed": true,
    "unapplied_figures": []
  },
  "finance": {
    "cost_usd": { "value": "1420000.00", "source": "BENCHMARK" },
    "revenue_basis_usd": { "value": "2100000.00", "source": "BENCHMARK" },
    "gross_margin_pct": {
      "value": "32.40",
      "reason_code": null,
      "source": "BENCHMARK",
      "label": "illustrative, based on modeled cash flows",
      "figure_source": "BENCHMARK"
    },
    "irr": {
      "monthly": "0.0210",
      "annual": "0.2824",
      "reason_code": null,
      "detail": null,
      "candidate_rates": [],
      "source": "BENCHMARK",
      "label": "illustrative, based on modeled cash flows",
      "figure_source": "BENCHMARK"
    },
    "variance": {},
    "finalised": { "cost_usd": { "value": "1416000.00", "source": "FINALISED" } }
  },
  "category": {
    "value": "B",
    "suggestion": true,
    "score": "68.5",
    "score_source": "SUPPLIED",
    "thresholds": {},
    "label": "suggestion only; not a decision",
    "raw_category": "B",
    "applied_cap": null,
    "cap_label": "illustrative, pending business confirmation"
  },
  "routing_preview": {
    "tier": "5_CR_TO_128_CR",
    "steps": [{ "role_label": "CCO", "kind": "DECIDE" }],
    "inr_amount": "120000000",
    "rate": "0.012",
    "rate_date": "2025-06-30",
    "rate_source": "EXCHANGE_RATES",
    "label": "advisory; the external workflow is the system of record for approvals",
    "lower_inr": "50000000",
    "upper_inr": "1280000000"
  },
  "figure_sources": {},
  "section_errors": {},
  "links": {
    "meeting_pack": "https://cineroi.example.internal/api/v1/titles/0b8f1c52-3a6e-4b0a-9d6e-5c1d7e2a9f10/meeting-pack",
    "greenlight_memo": "https://cineroi.example.internal/titles/0b8f1c52-3a6e-4b0a-9d6e-5c1d7e2a9f10"
  },
  "gate": { "mode": "BUILT_IN" }
}
```

Several sections are shortened (`checks`, `thresholds`, `variance`, `finalised`). The OpenAPI document lists every field.

### Response rules

- **Strings for numbers.** Every monetary and percentage value is a JSON string (for example `"1420000.00"`), so no precision is lost. Parse with a decimal type, not a float. A response serialised to JSON and parsed back is equal to the original.
- **`api_version`** is on every response (currently `"1"`).
- **`verdict_comparison`** is absent when you supplied no finalised figures. Do not expect a `null`.
- **`finance.finalised`** is absent unless finalised figures were supplied. When present, its figures are tagged `"source": "FINALISED"`; benchmark figures at the top level are tagged `"source": "BENCHMARK"`.
- **`links`** are absolute URLs to human routes that require an SSO session. A service credential does not open them. Both are `null` when the service has no public base URL configured.
- **`section_errors`** holds per-section failures (code, message, optional details). The other sections are still returned.
- **`figure_sources`** labels each modeled input as `SUPPLIED`, `FITTED` or `FALLBACK`.
- A null IRR carries a `reason_code` (for example `NO_SIGN_CHANGE` or `NO_CONVERGENCE`, with candidate rates in `detail` and `candidate_rates` when there are multiple roots).
- Fields marked "Optional addition" in the OpenAPI document may be absent or null. Never require them.

### The `label` field on IRR and Gross_Margin

`finance.irr` and `finance.gross_margin_pct` carry two additive fields:

- `figure_source`: `BENCHMARK` when the figure comes from modeled cash flows, or `SUPPLIED` when finalised figures supplied the value.
- `label`: the text `illustrative, based on modeled cash flows` while `figure_source` is `BENCHMARK`, and also beside a null IRR's `reason_code`. It is `null` when `figure_source` is `SUPPLIED`.

Treat a labelled figure as illustrative. It is not an FBP-finalised figure. Show the label wherever you display the figure. When `figure_source` is `SUPPLIED`, show `SUPPLIED` instead.

### The category fields

The `category` object is a suggestion. The wire key for the final category is **`value`** (not `category`), with one of `A_PLUS`, `A`, `B`, `C`.

| Field | Meaning |
|---|---|
| `value` | The Final_Category: the Raw_Category after the Verdict_Cap. |
| `suggestion` | Always `true`. The category is a suggestion only. |
| `score` | The uncapped Category_Score. |
| `score_source` | `SUPPLIED` when you sent `programming_total_score` (or an earlier version did), otherwise `FALLBACK`. |
| `thresholds` | The category thresholds in force. |
| `raw_category` | The category derived from `score` before the cap (optional addition). |
| `applied_cap` | The Verdict_Cap consulted for the verdict, or `null` when none applied (optional addition). |
| `label` | The "suggestion only; not a decision" label (optional addition). |
| `cap_label` | `illustrative, pending business confirmation` while the default cap mapping is in force (optional addition). |

With a `FALLBACK` score, `value` ranks no higher than the cap for the verdict and no higher than `raw_category`. Default caps: `NEGOTIATE_HARD` is capped at `B`, `PASS` at `C`, and `GREENLIGHT` has no cap. The defaults are illustrative, pending business confirmation. With a `SUPPLIED` score, `value` equals `raw_category`. The cap never changes the Benchmark_Verdict or the uncapped score.

### Verdicts, comparison and routing

- The Benchmark_Verdict is the CineROI recommendation. The finalised-figures verdict inside `verdict_comparison` is **comparison only**: it shows what the verdict would be on your finalised figures and never replaces the Benchmark_Verdict. A supplied figure that could not be applied is listed under `unapplied_figures`.
- The Routing_Preview is **advisory**. It converts the cost to INR at the dated rate shown and names the approval tier and role chain that would apply. `rate_source` is `EXCHANGE_RATES` (dated rate) or `FIXED_OVERRIDE` (a configured fixed rate). The `label` states that the external workflow remains the system of record for approvals. It adds no second approval chain and decides nothing. Default tiers are illustrative: `BELOW_5_CR`, `5_CR_TO_128_CR`, `128_CR_AND_ABOVE`.

---

## 4. Authentication

Integration calls are authenticated with a signed, expiring **service credential**, separate from human sign-in.

- Send it in the `X-Service-Credential` header. Do not send an `Authorization` header: a request that carries one is refused with 401.
- The credential is a signed token that names the caller and carries an issue time and an expiry. CineROI checks, in order: the signature, the service marker and caller name, that issue and expiry are present, that the lifetime does not exceed `CINEROI_SERVICE_CREDENTIAL_MAX_DAYS` (default 90), that it has not expired, that the caller is on the allow-list, and that the caller is not revoked.
- Service credentials are accepted on the two integration routes only. Presenting one on any human or other route returns **403 `SERVICE_CREDENTIAL_NOT_PERMITTED`**.
- Audit entries written by an integration call have no human actor. The service caller name is recorded inside the entry's `after_value`.
- The credential and the signing secret are never written to logs.

### Server settings

| Variable | Default | Purpose |
|---|---|---|
| `CINEROI_SERVICE_CREDENTIAL_SECRET` | none | Signing secret for service credentials. Must be set in production and must differ from `CINEROI_SECRET_KEY`; startup fails otherwise. |
| `CINEROI_SERVICE_CREDENTIAL_MAX_DAYS` | `90` | Longest credential lifetime accepted. |
| `CINEROI_INTEGRATION_ALLOWED_CALLERS` | empty | The allow-list. An empty list allows nobody. |
| `CINEROI_INTEGRATION_REVOKED_CALLERS` | empty | Callers whose credentials are refused, checked after the allow-list. |
| `CINEROI_INTEGRATION_RATE_LIMIT_PER_MINUTE` | `60` | Request budget per caller per minute. |
| `CINEROI_IDEMPOTENCY_RETENTION_DAYS` | `30` | Days an idempotency record is kept. |

The two caller lists are lists of strings, written as a JSON array, for example `CINEROI_INTEGRATION_ALLOWED_CALLERS=["greenlight-workflow"]`.

### Obtaining a credential

An operator with the signing secret mints the credential from the `backend/` directory:

```bash
export CINEROI_SERVICE_CREDENTIAL_SECRET="<signing secret from your secret store>"
python scripts/mint_service_credential.py --caller greenlight-workflow --days 30
```

```powershell
$env:CINEROI_SERVICE_CREDENTIAL_SECRET = "<signing secret from your secret store>"
python scripts/mint_service_credential.py --caller greenlight-workflow --days 30
```

Arguments:

| Argument | Required | Meaning |
|---|---|---|
| `--caller` | yes | The service caller name. It must be non-empty. |
| `--days` | no | Validity in days, from 1 to `CINEROI_SERVICE_CREDENTIAL_MAX_DAYS`. Defaults to the maximum. |

The script prints the credential, and nothing else, to standard output, so you can capture it straight into a secret store. It exits `0` on success and `1` on invalid arguments or missing configuration (including an unset `CINEROI_SERVICE_CREDENTIAL_SECRET`). If the caller is not on the allow-list, it prints a warning to standard error and still mints the credential, but requests are rejected until the caller is added.

Hand the credential to the calling system through your secret channel. Do not put it in source control, tickets or chat.

### Allow-list

1. Add the caller name to `CINEROI_INTEGRATION_ALLOWED_CALLERS`.
2. Restart the service so the setting is read.
3. Call with a credential minted for that exact name.

### Rotating a credential

1. Mint a new credential for the same caller with the shortest lifetime that suits your rotation schedule.
2. Store it in the calling system's secret store and switch the caller to it. The old credential keeps working until it expires, so there is no outage window.
3. Let the old credential expire.

To cut off a caller immediately, add its name to `CINEROI_INTEGRATION_REVOKED_CALLERS` (or remove it from the allow-list) and restart. Revocation is by caller name, so it ends every credential for that caller. Remove the name from the revoked list before reissuing.

To rotate the signing secret itself, change `CINEROI_SERVICE_CREDENTIAL_SECRET` and mint new credentials for every caller. Credentials signed with the old secret are rejected as invalid from the restart onward.

### Rate limiting

Each caller has a budget of `CINEROI_INTEGRATION_RATE_LIMIT_PER_MINUTE` requests per minute. Requests that fail authentication do not use budget. An over-budget request returns 429 `RATE_LIMITED` with a `Retry-After` header (seconds, 1 to 60). Wait that long before retrying.

---

## 5. Idempotency

`POST` requires an `Idempotency-Key`. The key is scoped to the service caller and the External_ID.

- **Same key, same payload:** CineROI returns the stored response from the first call. Nothing is written: no title, version, audit entry or re-evaluation. Use this for safe retries after a timeout or a dropped connection.
- **Same key, different payload:** 409 `IDEMPOTENCY_CONFLICT`. Nothing is written. Use a new key for a genuinely new submission.
- **New key:** a new submission, which appends a title version (section 6).
- **Concurrent duplicates:** submissions for one External_ID are serialised. A duplicate that arrives while the first is in progress waits, then receives the first call's stored response.
- **Retention:** a record is kept for `CINEROI_IDEMPOTENCY_RETENTION_DAYS` days (default 30). After that, the key can be used again as a new submission.

"Same payload" means the validated request body is equal. Reordering JSON properties does not change it.

Choose a fresh unique key per logical submission, for example a UUID, and reuse it only for retries of that same submission.

---

## 6. Later submissions: `REMODELED` versus `FIGURES_ONLY`

When you submit again for an existing External_ID with a new key, CineROI compares the **Modeling_Inputs** of the new submission with those that produced the active title version. Modeling_Inputs are the title name, asset type, native cost amount and currency, and every modeled field shared with Asset Studio (territories, genre, viewing hours, talent score, license term, exclusivity, churn, format, franchise fields, production stage, buzz, IP provenance, release window and month, vernacular track count). Finalised figures, `programming_total_score` and `external_id` are not Modeling_Inputs. Numbers compare by value, so `"128"` and `"128.00"` are equal.

| Path | When | What happens |
|---|---|---|
| `REMODELED` | The Modeling_Inputs differ from the active version (also when the stored version predates this check). | The modeled inputs are re-derived exactly as for a first submission, a new title version is appended, and the guardrail evaluation runs on it. The benchmark verdict and figures equal those of a first submission of the same payload. The title's name, cost, currency and asset type are updated to the latest submission. |
| `FIGURES_ONLY` | The Modeling_Inputs equal those of the active version. | The active snapshot is carried forward, the new finalised figures or score are appended as a new version, and modeled inputs are not re-derived. |

In both cases:

- A finalised figure or `programming_total_score` that an earlier version supplied is carried forward unless the new payload replaces it.
- Earlier versions are preserved and can be read with `GET ...?title_version=<n>`.
- The path taken and the before and after Modeling_Inputs are recorded in the audit entry. The path is not returned in the response.

So a corrected cost or title field in a later submission refreshes the benchmark, and a submission that only adds finalised figures does not.

---

## 7. Error codes

Every error uses one envelope:

```json
{
  "error_code": "VALIDATION_FAILED",
  "message": "The request failed validation.",
  "details": {
    "fields": [
      { "field": "cost", "code": "OUT_OF_RANGE", "message": "cost must be 0.01..999999999999.99 in INR" }
    ]
  }
}
```

| HTTP | `error_code` | When |
|---|---|---|
| 401 | `UNAUTHENTICATED` | Credential missing, malformed, wrongly signed, longer-lived than the maximum, not on the allow-list, or an `Authorization` header was sent. |
| 401 | `CREDENTIAL_EXPIRED` | Credential expired or revoked. Mint a new one, or have the caller reinstated. |
| 403 | `SERVICE_CREDENTIAL_NOT_PERMITTED` | A service credential was presented on a human or non-integration route. |
| 404 | `TITLE_NOT_FOUND` | GET found no evaluation for the External_ID or version. |
| 409 | `IDEMPOTENCY_CONFLICT` | The `Idempotency-Key` was already used for this External_ID with a different payload. |
| 422 | `VALIDATION_FAILED` | A required field or header is missing or a value is invalid. See `details.fields`; nothing is stored. |
| 422 | `EXCHANGE_RATE_UNAVAILABLE` | No exchange rate is available to normalise a non-USD cost to USD. |
| 429 | `RATE_LIMITED` | Over the per-minute budget. Honour `Retry-After`. |
| 500 | `INTERNAL_ERROR` | Unexpected server fault. Details are not exposed. Retrying with the same `Idempotency-Key` is safe. |

Field-level errors in `details.fields` have `field`, `code` and `message`. Common field codes: `REQUIRED` (missing header such as `Idempotency-Key`), `MISMATCH` (path and body `external_id` differ), `JSON_INVALID`, `INVALID_AMOUNT`, `OUT_OF_RANGE`, `CURRENCY_MISMATCH`, and, for finalised figures, `NON_NUMERIC`, `NON_FINITE`, `NEGATIVE`, `OUT_OF_RANGE` and `INVALID_CURRENCY` (field named `finalised_figures.<name>`). Other body errors use the upper-cased validation type, for example `LITERAL_ERROR` or `EXTRA_FORBIDDEN`.

A 4xx response persists nothing. Retry 429 and 5xx responses with the same `Idempotency-Key`; correct and resend 4xx responses.

---

## 8. What CineROI does not do

CineROI is a decision-support companion. It does not:

- **Approve anything.** Its verdict, category and routing are advice. It records no approval on behalf of your workflow, adds no second approval chain, and the Routing_Preview names who would decide without asking them to.
- **Integrate with an ERP.** There is no ERP interface, posting or lookup.
- **Create a Deal Memo.** It produces a Meeting_Pack and a Greenlight_Memo for people to read, not a contract document.

Calls to the Integration_API return figures and links. What your workflow does with them is your decision.

---

## 9. Versioning policy

- The major version is in the path (`/integration/v1`) and in `api_version` on every response (currently `"1"`).
- Within a major version there are no breaking changes. Changes are additions only, and every addition is an **optional field**, marked "Optional addition" in the OpenAPI document. Write your client to ignore unknown fields and to tolerate optional fields being absent or null.
- Removing or renaming a field, changing a type, or changing the meaning of a value requires a new major version at a new path. The old version is not altered.
- The published OpenAPI document is checked against a stored snapshot of the v1 contract, so an unplanned change to the contract is caught before release.

The credential check sits behind a small verifier interface. An OAuth2 client-credentials verifier is the planned upgrade once the platform identity provider is confirmed. This guide will be updated if that changes how callers authenticate.
