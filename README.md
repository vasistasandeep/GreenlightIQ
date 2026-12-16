# CineROI AI

Internal decision-support platform for OTT programming executives, content
buyers, and data science teams. CineROI AI ingests content manifests, extracts
semantic metadata vectors, evaluates titles against quantitative financial
guardrails, produces greenlight recommendations, and backtests predictions
against historical ground truth to auto-calibrate the model.

## Monorepo layout

```
/
├── backend/            # FastAPI (async) service — API, engines, pure domain functions
│   └── Dockerfile      #   API + Celery worker image
├── frontend/           # Next.js (App Router) + TypeScript UI
│   └── Dockerfile      #   standalone production image
├── database/           # Alembic migrations + schema init / seed scripts
├── docker-compose.yml  # orchestrates Postgres+pgvector, Redis, backend, worker, frontend
├── presentation/       # self-contained interactive overview deck (index.html)
└── README.md
```

See `backend/README.md`, `frontend/README.md`, and `database/README.md` for
deeper per-service detail.

## Greenlighting decision companion

CineROI also acts as decision support alongside the external greenlighting
workflow. It adds modeled IRR / Gross Margin / Variance (illustrative,
based on modeled cash flows), a suggested Premiere Categorisation (A+/A/B/C),
an advisory approval-routing preview (5 Cr / 128 Cr), a Benchmark vs Finalised
Figures comparison, a Stakeholder Views tab, a Meeting Pack PPTX download, a
Reports page (`/reports`), an Integration REST interface v1, and Gate Mode. It
records no approvals and has no ERP integration.

- Native cost cap: asking price / budget now accepts up to 999,999,999,999.99
  in native currency (migration 0007, constraint-only).
- Categorisation: a FALLBACK score (derived from guardrails) is capped by the
  verdict (NEGOTIATE HARD at most B, PASS is C); a SUPPLIED score is never capped.
  Category minimums and caps are illustrative, pending business confirmation.
- Re-model: a later integration submission whose modeling inputs changed is
  REMODELED (new title version); unchanged inputs are FIGURES_ONLY.

- Integration interface and Gate Mode: `docs/INTEGRATION.md`
- New settings: `docs/PRODUCTION.md`
- Feature walkthrough: the in-app guide at `/guide`

## Architecture at a glance

Three deployable units plus an async worker fleet:

| Service    | Image / build        | Port | Role |
|------------|----------------------|------|------|
| `db`       | `pgvector/pgvector:pg16` | 5432 | PostgreSQL 16 + pgvector (1536-dim embeddings, cosine search) |
| `redis`    | `redis:7-alpine`     | 6379 | Celery broker (db 0) + result backend (db 1) |
| `db-init`  | `backend/Dockerfile` | —    | One-shot: `alembic upgrade head` + seed scripts, then exits |
| `backend`  | `backend/Dockerfile` | 8000 | FastAPI API; `GET /health` reports DB / queue / telemetry status |
| `worker`   | `backend/Dockerfile` | —    | Celery worker across `ingest`, `extract`, `audit`, `telemetry` queues |
| `frontend` | `frontend/Dockerfile`| 3000 | Next.js executive decision-support UI |

Heavy operations (batch ingestion, feature extraction, backtest audits,
telemetry polling) run asynchronously on the Celery workers; interactive reads
and single-title valuations run synchronously in the API.

## Prerequisites

- [Docker](https://docs.docker.com/get-docker/) 24+ and the Docker Compose v2
  plugin (`docker compose`).
- Ports `3000`, `5432`, `6379`, and `8000` free on the host (adjust the
  `ports` mappings in `docker-compose.yml` if any are taken).

## Quick start (Docker Compose)

From the repo root:

```bash
docker compose up --build
```

On first boot the stack:

1. Starts **PostgreSQL + pgvector** and **Redis**, waiting until both report
   healthy.
2. Runs the **`db-init`** one-shot job, which executes
   `python /database/seed/seed.py` — `alembic upgrade head` to build the schema,
   then `database/seed/01_schema.sql` (pgvector + subscriber clusters) and the
   generated `database/seed/02_seed_data.sql` (users per role, an active model
   version, exchange rates, titles with vectors / projections / license terms,
   and subscriber-cluster preference vectors).
3. Starts the **backend** API and the **Celery worker**, each waiting for
   `db-init` to complete successfully.
4. Starts the **frontend**.

Once healthy:

- Frontend UI: <http://localhost:3000>
- Backend API: <http://localhost:8000>
- Health probe: <http://localhost:8000/health>
- OpenAPI docs: <http://localhost:8000/docs>

Verify readiness:

```bash
curl http://localhost:8000/health
```

A healthy response reports `status: "ok"` with per-component `database`,
`task_queue`, and `telemetry` detail.

### Common operations

```bash
# Rebuild images after dependency changes
docker compose build

# Follow logs for one service
docker compose logs -f backend

# Re-run DB initialization / re-seed (idempotent SQL)
docker compose run --rm db-init

# Stop the stack (keeps the database volume)
docker compose down

# Stop and wipe the database volume for a clean re-init
docker compose down -v
```

The PostgreSQL data lives in the named volume `pgdata`; because the seed SQL is
idempotent (`CREATE ... IF NOT EXISTS`, deterministic PKs with
`ON CONFLICT DO NOTHING`), re-running `db-init` against an existing database is
safe. Because existing rows are never overwritten, a database seeded with older rates keeps them until you run `scripts/demo-reset` (which truncates and re-applies the seed).

Exchange rates as of 2026-12-16 (source: open.er-api.com, https://open.er-api.com/v6/latest/USD): INR 0.010860, EUR 1.075572, GBP 1.283929 USD per 1 native unit. The seeded pipeline is $113,611,366.40 across 15 titles.

## Environment configuration

Compose supplies in-cluster defaults, so no `.env` file is required to boot
locally. Override any value by creating a root `.env` file (read automatically
by `docker compose`) or by exporting variables in your shell. Templates live at
`backend/.env.example` and `frontend/.env.example`.

| Variable | Default (compose) | Purpose |
|----------|-------------------|---------|
| `CINEROI_ENVIRONMENT` | `development` | Deployment environment label |
| `CINEROI_DEBUG` | `false` | FastAPI debug mode |
| `CINEROI_DATABASE_URL` | `postgresql+psycopg://cineroi:cineroi@db:5432/cineroi` | Async Postgres DSN (points at the `db` service) |
| `CINEROI_BROKER_URL` | `redis://redis:6379/0` | Celery broker |
| `CINEROI_RESULT_BACKEND_URL` | `redis://redis:6379/1` | Celery result backend |
| `CINEROI_SECRET_KEY` | `change-me-in-production` | Session / token signing secret — **set a real value in production** |
| `CINEROI_SESSION_IDLE_TIMEOUT_MINUTES` | `30` | Session idle expiry |
| `CINEROI_ENCRYPTION_KEY` | _(unset)_ | Fernet key for encryption at rest; generate with the command below |
| `CINEROI_ENCRYPTION_REQUIRED` | `false` (dev) | When `true`, using an encrypted column without a key is a hard error — **set `true` in production** |
| `CINEROI_LOG_LEVEL` | `INFO` | Log level |
| `CINEROI_LOG_JSON` | `true` | Emit structured JSON logs |
| `NEXT_PUBLIC_API_BASE_URL` | `http://localhost:8000` | Backend base URL baked into the frontend at build time |

Generate an encryption key:

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

> **Production notes.** Replace `CINEROI_SECRET_KEY`, set
> `CINEROI_ENCRYPTION_REQUIRED=true` with a real `CINEROI_ENCRYPTION_KEY`,
> change the PostgreSQL credentials in `docker-compose.yml`, and front the stack
> with TLS termination. The `NEXT_PUBLIC_API_BASE_URL` build arg must point at
> the browser-reachable backend URL (it is embedded in the client bundle, not
> read at runtime).

## Local development without Docker

Run the services directly for a faster edit loop. You still need a reachable
PostgreSQL 16 + pgvector and Redis (the `db` and `redis` compose services work
well for this: `docker compose up db redis`).

```bash
# Backend
cd backend
pip install -e ".[dev]"
export CINEROI_DATABASE_URL=postgresql+psycopg://cineroi:cineroi@localhost:5432/cineroi
python ../database/seed/seed.py          # migrate + seed
uvicorn app.main:app --reload

# Celery worker (separate shell)
cd backend
celery -A app.tasks.celery_app:get_celery_app worker \
  --loglevel=info --queues=ingest,extract,audit,telemetry

# Frontend (separate shell)
cd frontend
npm install
npm run dev
```

## Tests

```bash
# Backend: unit + property-based (Hypothesis) tests
cd backend && pytest

# Frontend: type check + lint
cd frontend && npm run typecheck && npm run lint
```

Integration tests marked `@pytest.mark.integration` require a reachable
PostgreSQL 16 + pgvector instance (via Docker/testcontainers or
`CINEROI_DATABASE_URL`) and skip cleanly when none is available.

## Documentation & demo deck

- **Presentation decks**: two self-contained HTML decks, both using the demo's
  sample data rather than production figures.
  - `presentation/index.html`: the short pitch (13 slides), including a draggable
    live verdict demo. <https://vasistasandeep.github.io/GreenlightIQ/presentation/>
  - `presentation/capabilities.html`: the full capabilities tour (21 slides) with
    real product screenshots.
    <https://vasistasandeep.github.io/GreenlightIQ/presentation/capabilities.html>

  Both are also playable inside the app under **How It Works > Presentations**
  (served from `frontend/public/presentations/`; run `npm run sync:presentations`
  in `frontend/` after editing a deck, a test fails if the copies drift). Push to
  `main` to update the published pages. See `presentation/SPEAKER_NOTES.md` for
  controls and the live-portal link setup.
- **Knowledge base**: `CineROI_AI_Complete_Knowledge_Base.md` (full reference).
- **Architecture & data flow**: `CineROI_AI_Architecture_And_Data_Flow.md`.
- **Calculations reference**: `CineROI_AI_Calculations_Reference.md` (every
  formula, threshold, and worked example). Mirrored in the in-portal **How It
  Works** guide (`/guide`).