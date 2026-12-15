# CineROI AI - Production Readiness Runbook

This document covers deploying CineROI AI beyond the local demo. The application
code is complete and verified; the items below are the deployment, credential,
and infrastructure steps that only you can finish because they need real secrets
and managed infrastructure.

## 1. One-time setup

1. **Generate secrets**

   ```bash
   ./scripts/generate-secrets.sh
   ```

   Paste the three values into `.env.prod` (copy from `.env.prod.example`).

2. **Fill in `.env.prod`.** Every value is required. The backend refuses to
   boot in a production environment if any are left at a dev default - see
   `Settings.production_safety_errors()` in `backend/app/core/config.py`. The
   guard checks: debug off, strong 32+ char secret key, encryption key present
   and required, non-default database URL, pinned trusted hosts, and a set SSO
   audience.

3. **Provision managed infrastructure.** Point `CINEROI_DATABASE_URL` at a
   managed PostgreSQL 16 with the `pgvector` extension available, and the broker
   URLs at a managed Redis. The bundled `db`/`redis` containers are convenient
   defaults; a managed service is recommended for production durability.

4. **TLS certificates.** Place `fullchain.pem` and `privkey.pem` in
   `nginx/certs/` (from Let's Encrypt / your cert manager). Nginx terminates TLS
   and is the only public ingress.

## 2. Deploy

```bash
docker compose --env-file .env.prod \
  -f docker-compose.yml -f docker-compose.prod.yml up -d --build
```

The production overlay: loads everything from `.env.prod`, keeps `db`/`redis`
off the public network, runs an nginx TLS proxy on 80/443, sets
`restart: always`, and applies resource limits.

Verify: `curl -fsS https://<your-host>/health` returns `"status":"ok"` with all
three components (`database`, `task_queue`, `telemetry`) up.

## 3. Integration wiring points (require your credentials)

These are deliberately abstracted so they plug in without touching core logic:

- **Embedding provider (Narrative_DNA, R2.1).** Default is a deterministic,
  dependency-free provider (dev/demo only - not semantic). For production set
  `CINEROI_EMBEDDING_PROVIDER=openai` and supply `CINEROI_EMBEDDING_API_KEY`.
  Implement the vendor call in `backend/app/engines/embedding_provider.py` as a
  thin `BaseEmbeddingProvider` subclass returning a 1536-length vector with each
  component in `[-1.0, 1.0]`. It plugs in behind the `EmbeddingProvider`
  protocol with no caller changes.
- **SSO (R19.1).** Set `CINEROI_SSO_AUDIENCE` to the audience/issuer your IdP
  stamps on OIDC/SAML assertions; the Auth_Service validates against it.
- **Secrets management.** Inject `.env.prod` values from your secrets manager
  (AWS Secrets Manager, Vault, etc.) rather than a file on disk where possible.

## 3a. Greenlighting Decision Companion settings

All names carry the `CINEROI_` prefix; defaults are from
`backend/app/core/config.py`. Integration detail (endpoints, headers, error
codes) is in [INTEGRATION.md](INTEGRATION.md).

| Variable | Default | Purpose |
|---|---|---|
| `CINEROI_GATE_MODE` | `BUILT_IN` | `BUILT_IN` blocks finalization on missing CCO/CFO sign-off; `ADVISORY` reports outstanding roles without blocking. Any other value stops startup. |
| `CINEROI_HIGH_BUDGET_THRESHOLD_USD` | `25000000` | Budget above which (strictly greater) extra sign-off applies. |
| `CINEROI_SERVICE_CREDENTIAL_SECRET` | unset | Signing secret for service credentials. **Required in production** and must differ from `CINEROI_SECRET_KEY`; boot is refused otherwise. |
| `CINEROI_SERVICE_CREDENTIAL_MAX_DAYS` | `90` | Maximum lifetime of a service credential. |
| `CINEROI_INTEGRATION_ALLOWED_CALLERS` | `[]` | JSON array of caller names allowed on integration routes. Empty means none. |
| `CINEROI_INTEGRATION_REVOKED_CALLERS` | `[]` | JSON array of revoked caller names (checked after the allow-list). |
| `CINEROI_INTEGRATION_RATE_LIMIT_PER_MINUTE` | `60` | Per-caller request budget. Counters live in Redis database 2 on the broker's Redis host. |
| `CINEROI_IDEMPOTENCY_RETENTION_DAYS` | `30` | Days an idempotency record is kept before its key re-opens. |
| `CINEROI_DECK_TEMPLATE_PATH` | unset | Path to the Deck_Template JSON. Unset uses the shipped `backend/app/data/deck_templates/default-v1.json`. |
| `CINEROI_PUBLIC_BASE_URL` | unset | Base URL used for absolute links such as report downloads. Set to the public HTTPS origin. |

Example:

```bash
CINEROI_GATE_MODE=BUILT_IN
CINEROI_INTEGRATION_ALLOWED_CALLERS=["workflow-system"]
CINEROI_INTEGRATION_REVOKED_CALLERS=[]
CINEROI_PUBLIC_BASE_URL=https://app.example.com
```

### Migrations

The companion needs migrations `0006` (companion/integration tables) and `0007`
(native cost cap raise). `db-init` applies them on boot; to run manually, from
`database/` use `alembic upgrade head`.

### Service credentials

From `backend/`, with `CINEROI_SERVICE_CREDENTIAL_SECRET` set:

```bash
python scripts/mint_service_credential.py --caller <name> [--days N]
```

The credential is printed to stdout only; store it in your secrets manager. The
caller sends it in the `X-Service-Credential` header. `--days` defaults to and
may not exceed `CINEROI_SERVICE_CREDENTIAL_MAX_DAYS`. A warning is printed if
the caller is not in the allow-list. Exit code 1 means invalid arguments or
missing secret. To revoke, add the caller to
`CINEROI_INTEGRATION_REVOKED_CALLERS` and restart.

### Companion configuration (model version)

Thresholds, weights, IRR horizon, routing tiers and similar settings live in
`model_versions.guardrail_params["companion"]`. Model versions are immutable;
the script forks a new active version and leaves the old one on disk:

```bash
python scripts/set_companion_config.py block.json --dry-run   # validate, show diff, write nothing
python scripts/set_companion_config.py block.json             # create the new active version
```

Exit codes: 0 success, 1 invalid block or file, 2 database or state error.
Companion config fails closed: an invalid active block never falls back to
defaults. Affected requests return HTTP 500 with `COMPANION_CONFIG_INVALID`,
and startup validation reports it. Fix by writing a valid block with the script.

### Replacing the Deck_Template

1. Copy `backend/app/data/deck_templates/default-v1.json` and give the copy a
   new `template_id` and `version`.
2. Keep one or more slides for every required section: `SUMMARY`, `GUARDRAILS`,
   `FINANCE`, `CATEGORY`, `ROUTING`, `DRIVERS`, `LINEAGE`. Unknown section names
   are rejected.
3. Optionally set `master` to a `.pptx` file. A relative path resolves against
   the template file's directory; `null` uses the built-in master. Every slide
   `layout` must exist in that master.
4. Place the files on the backend host or in a mounted volume and set
   `CINEROI_DECK_TEMPLATE_PATH` to the JSON file.
5. Restart the backend. Startup validates the template and the process stops
   with an error naming the first missing section (or bad layout) if it is
   invalid. Fix the template and restart; to roll back, unset the variable.

## Reference exchange rates

The demo engine uses the seeded 2024-01-02 rates (INR 0.012, EUR 1.09, GBP 1.27 USD per 1 native unit). For reference, mid-market rates on 2026-12-15 (open.er-api.com) were INR 0.010837, EUR 1.075387, GBP 1.285964. They are illustrative and not loaded. To use real rates, insert a dated row into `exchange_rates` (see Section 2 of `CineROI_AI_Calculations_Reference.md`); a newer row changes valuations of all non-USD titles.
## 4. Pre-launch checklist

- [ ] `.env.prod` complete; `generate-secrets.sh` run; no dev defaults left
- [ ] Managed PostgreSQL 16 + pgvector reachable; migrations applied by `db-init`
- [ ] Managed Redis reachable
- [ ] TLS certs in `nginx/certs/`; HTTPS reachable; HTTP redirects to HTTPS
- [ ] `CINEROI_TRUSTED_HOSTS` and `CINEROI_CORS_ALLOW_ORIGINS` pinned to real host
- [ ] Real embedding provider configured and smoke-tested
- [ ] SSO audience set and a real login tested end to end
- [ ] `GET /health` returns ok for all three components
- [ ] Backups configured for the database; retention policy reviewed (R28.3)
- [ ] Companion: `CINEROI_SERVICE_CREDENTIAL_SECRET` set (distinct), allow-list and `CINEROI_PUBLIC_BASE_URL` set, `CINEROI_GATE_MODE` chosen, migrations through `0007` applied, Deck_Template validated at startup
- [ ] Log aggregation collecting the structured JSON logs (`CINEROI_LOG_JSON=true`)

## 5. What is NOT included (future infra work)

CI/CD pipeline, Kubernetes/managed-orchestration manifests, autoscaling,
centralized metrics/alerting dashboards, and DR/backup automation. The compose
overlay is production-shaped and sufficient for a single-host deployment; the
above are environment-specific and left to your platform team.