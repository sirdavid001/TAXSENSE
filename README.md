# TaxSense Nigeria

TaxSense Nigeria is a deterministic, audit-safe backend for bank-statement ingestion and Nigerian tax transaction classification.

## What’s in place

- Internal FastAPI service for single-transaction classification
- Async ingestion pipeline for CSV and text-based PDF statements
- Private object storage integration for raw uploads and parse artifacts
- Redis-backed worker queue
- PostgreSQL persistence for uploads, jobs, transactions, and classifier audit runs
- Internal tax-report workflows for classification review and supplemental operator inputs
- Internal tax-report export workflow for async ZIP bundles with JSON, CSV, and PDF artifacts
- Internal operator UI served by FastAPI at `/ui`
- Optional bearer JWT auth mode for internal operators alongside the original API-key flow
- Tax report computation for both `COMPANY` and `INDIVIDUAL` taxpayers
- Deployable container/runtime assets for non-local environments
- Playwright browser E2E coverage for the packaged operator UI
- Finalization barrier so partial transaction sets never become visible truth

Release tracking:

- `CHANGELOG.md` records repo-level release history
- `RELEASE_HANDOFF_RUNTIME_SIGNOFF.md` captures the accepted runtime sign-off baseline
- `RELEASE_WORKFLOW.md` documents the reusable internal artifact release path

## Local Quick Start

1. Copy the environment file:

```bash
cp .env.example .env
```

2. Install the project:

```bash
python3 -m pip install --user -e '.[dev]'
```

3. Start local infrastructure:

```bash
docker compose up -d postgres redis minio minio-setup
```

4. Apply database migrations:

```bash
python3 -m alembic upgrade head
```

5. Start the API:

```bash
python3 -m taxsense_nigeria.api
```

6. Start the worker in a second terminal:

```bash
python3 -m taxsense_nigeria.workers
```

7. Open the internal operator console:

```bash
http://localhost:8000/ui
```

## Convenience Commands

```bash
make install-dev
make build-package
make check-package
make release-validate
make release-bundle
make release-internal
make verify-release
make backup-local
make restore-local
make prune-backups
make deploy-up
make deploy-down
make infra-up
make db-upgrade
make api
make worker
make smoke-runtime
make explain-review-issues
make acceptance-reset
make live-acceptance
make test
```

## Default Local Services

- API: `http://localhost:8000`
- Postgres: `localhost:5432`
- Redis: `localhost:6379`
- MinIO S3 API: `http://localhost:9000`
- MinIO console: `http://localhost:9001`

## Upload Flow

1. `POST /internal/uploads`
2. API stores the raw file in S3-compatible storage
3. API enqueues an ingestion job in Redis
4. Worker parses and normalizes rows
5. Worker batch-classifies rows and stages transactions
6. Finalization atomically activates the new transaction set

Browse endpoints:

- `GET /internal/uploads` returns recent upload summaries with optional status filtering
- `GET /internal/jobs` returns recent ingestion job summaries with optional status and upload filtering

## Authentication and Role Enforcement

The service now supports three auth modes through `AUTH_MODE`:

- `internal_api_key`
- `bearer_jwt`
- `dual`

`internal_api_key` keeps the original header model:

- `X-Internal-API-Key`
- `X-Actor-ID` where required

`bearer_jwt` accepts `Authorization: Bearer <token>` and reads actor identity and roles from configured claims. `dual` allows either mode.

Relevant settings:

- `JWT_SECRET`
- `JWT_ALGORITHM`
- `JWT_ISSUER`
- `JWT_AUDIENCE`
- `JWT_ACTOR_ID_CLAIM`
- `JWT_ROLES_CLAIM`

Generate a local operator token with:

```bash
python3 scripts/generate_operator_token.py \
  --actor-id tax-operator-1 \
  --roles tax export review
```

The packaged operator UI at `/ui` supports both auth modes and stores the chosen connection mode locally in the browser.

## Actor Role Enforcement

By default, the internal API continues to accept any non-empty `X-Actor-ID` on the endpoints that already require one.

If you want server-side actor allowlisting and role enforcement, set `INTERNAL_ACTOR_ROLES_JSON` to a JSON object that maps actor IDs to roles. Example:

```json
{
  "operator-1": ["read", "ingest", "tax", "review", "export"],
  "reviewer-1": ["review"],
  "exporter-1": ["export"],
  "admin-1": ["admin"]
}
```

Supported roles:

- `read`
- `ingest`
- `review`
- `tax`
- `export`
- `admin`

Route families use the following role gates when enforcement is enabled:

- classifications: `ingest` for create, `read` for browse
- uploads and jobs: `ingest` for create/reprocess, `read` for browse
- reviews: `review`
- taxpayer profiles, reports, supplemental inputs, recompute: `tax`
- exports: `export`
- `admin` bypasses all specific role checks

## Tax Report Coverage

Supported taxpayer types in the current baseline:

- `COMPANY`
- `INDIVIDUAL`

`COMPANY` reports continue to compute company income tax, VAT, capital gains tax, and withholding-tax credit handling.

`INDIVIDUAL` reports now compute progressive personal income tax on taxable profit while reusing the same VAT, capital-gains, supplemental-input, export, and lineage workflows.

## Classification Review Flow

All review endpoints require both:

- `X-Internal-API-Key`
- `X-Actor-ID`

Optional but recommended:

- `X-Request-ID`

Core endpoints:

- `GET /internal/review-issues`
- `GET /internal/transactions/{transaction_id}/review-history`
- `POST /internal/transactions/{transaction_id}/review`
- `POST /internal/transactions/reviews/bulk`

Example single review:

```bash
curl -X POST http://localhost:8000/internal/transactions/<transaction_id>/review \
  -H 'Content-Type: application/json' \
  -H 'X-Internal-API-Key: dev-internal-key' \
  -H 'X-Actor-ID: reviewer-1' \
  -H 'X-Request-ID: review-001' \
  -d '{
    "action": "APPROVE_AS_IS",
    "note": "Confirmed transfer classification"
  }'
```

Example override:

```bash
curl -X POST http://localhost:8000/internal/transactions/<transaction_id>/review \
  -H 'Content-Type: application/json' \
  -H 'X-Internal-API-Key: dev-internal-key' \
  -H 'X-Actor-ID: reviewer-1' \
  -H 'X-Request-ID: review-002' \
  -d '{
    "action": "OVERRIDE",
    "note": "Confirmed customer receipt",
    "override": {
      "classification_label": "INCOME",
      "type": "INCOME",
      "tax_tag": "TAXABLE",
      "vat_flag": false,
      "wht_applicable": false,
      "why_classified": "Confirmed customer receipt"
    }
  }'
```

Successful reviews clear the transaction from `/internal/review-issues`, reduce `review_required_rows_count` on upload detail, and mark affected latest tax reports stale. Recompute stays explicit through `POST /internal/tax-reports/{id}/recompute`.

## Supplemental Tax Inputs Flow

Core endpoints:

- `GET /internal/tax-reports/{report_id}/supplemental-inputs`
- `POST /internal/tax-reports/{report_id}/supplemental-inputs`

Supported v1 operator inputs:

- `wht_credit_amount`
- `vat_taxable_base_amount`
- `capital_gains_taxable_amount`

Submit behavior:

- `currency` is required and must match the report base currency
- money values are normalized to canonical 2dp strings
- identical effective input submissions return `idempotent = true` and do not create a new snapshot
- non-supplemental blockers such as `classification_review`, `currency_mismatch`, and `no_transactions_for_tax_year` still block submission

Example supplemental submit:

```bash
curl -X POST http://localhost:8000/internal/tax-reports/<report_id>/supplemental-inputs \
  -H 'Content-Type: application/json' \
  -H 'X-Internal-API-Key: dev-internal-key' \
  -d '{
    "currency": "NGN",
    "vat_taxable_base_amount": "200000.00"
  }'
```

## Tax Report Export Flow

All export endpoints require both:

- `X-Internal-API-Key`
- `X-Actor-ID`

Optional but recommended:

- `X-Request-ID`

Core endpoints:

- `POST /internal/tax-reports/{report_id}/exports`
- `GET /internal/tax-report-exports/{export_id}`
- `GET /internal/tax-report-exports/{export_id}/download`

Export behavior:

- exports are allowed only for `complete`, non-stale report snapshots
- output is one async ZIP bundle per report snapshot
- repeated create requests reuse the current active/completed export for `report-export-v1`
- download responses include `Content-Length` and `ETag` headers from persisted bundle metadata

ZIP contents:

- `manifest.json`
- `report.json`
- `report_items.csv`
- `report.pdf`

## Deployment and Operations

Local deployment-oriented assets now ship in the repo:

- `Dockerfile`
- `deploy/docker-compose.production.yml`
- `deploy/env.production.example`

Useful operator commands:

```bash
make deploy-up
make deploy-down
make backup-local
make restore-local
make prune-backups
```

`deploy/docker-compose.production.yml` is intended as a repo-owned starting point for non-local environments. Real hosted deployments should still supply their own secret management, storage, monitoring, and alert routing.

## Browser E2E

The packaged operator UI now has Playwright browser coverage:

```bash
python3 -m playwright install chromium
python3 -m pytest -q tests/e2e/test_operator_ui_playwright.py
```

The current signed baseline includes:

- API and worker regression coverage
- live acceptance
- browser-level UI certification for the core operator connection and profile flow

Example export request:

```bash
curl -X POST http://localhost:8000/internal/tax-reports/<report_id>/exports \
  -H 'X-Internal-API-Key: dev-internal-key' \
  -H 'X-Actor-ID: exporter-1' \
  -H 'X-Request-ID: export-001'
```

## Runtime Readiness

- `GET /health` is liveness only and always returns `{"status":"ok"}` when the API process is up.
- `GET /ready` is dependency-aware and checks:
  - database connectivity
  - Redis connectivity
  - S3-compatible bucket accessibility
- Successful readiness returns `200` with:

```json
{
  "status": "ready",
  "checks": {
    "database": {"status": "ok"},
    "redis": {"status": "ok"},
    "storage": {"status": "ok"}
  }
}
```

- Any failed dependency returns `503` with `status = "not_ready"` and a component-specific error payload.

## Runtime Validation Runbook

Accepted runtime sign-off baseline:

- Canonical bundle: `logs/live_acceptance_20260329T114716Z/acceptance_summary.json`
- Handoff note: `RELEASE_HANDOFF_RUNTIME_SIGNOFF.md`

Recommended local startup order:

1. `make infra-up`
2. `make db-upgrade`
3. `make api`
4. `make worker`
5. `make smoke-runtime`
6. `make explain-review-issues`

Smoke runtime validation:

```bash
INTERNAL_API_KEY=dev-internal-key make smoke-runtime
```

The smoke script uses:

- `scripts/fixtures/runtime_smoke_statement.csv`
- `scripts/fixtures/runtime_supplemental_statement.csv`

It creates timestamped records, uploads real CSV fixtures, validates the existing classification-review and recompute path, validates the VAT-based supplemental-input discovery and submit flow including an idempotent replay on the completed report, then requests and downloads an async tax-report export bundle for the completed report.

Smoke runtime expectation:

- a normal local run should usually finish in roughly `10-20 seconds`
- if it spikes materially above that range, treat it as an early performance warning and inspect API and worker logs before sign-off

Query-plan validation:

```bash
DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/taxsense \
make explain-review-issues
```

This helper runs a live Postgres `EXPLAIN (ANALYZE, BUFFERS)` for the review-issues query shape and fails if the partial index `idx_review_issues_active` is not used.

One-shot clean reset before reruns:

```bash
make acceptance-reset
```

This runs:

1. `make infra-down`
2. `make infra-up`
3. `make db-upgrade`

Docker preflight behavior:

- `make infra-up`, `make infra-down`, `make acceptance-reset`, and `make live-acceptance` now fail immediately if `docker` or `docker compose` is unavailable
- the live acceptance runner also records this preflight result in `docker_preflight.log` before attempting any reset step

Full live acceptance runner:

```bash
INTERNAL_API_KEY=dev-internal-key \
DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/taxsense \
make live-acceptance
```

The acceptance runner:

- creates a timestamped log bundle under `logs/live_acceptance_<timestamp>/`
- captures `api.log`, `worker.log`, `smoke_run.log`, `explain_review_issues.log`, and `acceptance_summary.json`
- starts from a clean stack reset
- starts the API and worker
- verifies `/health` and `/ready`
- performs an intentional Redis outage check against `/ready`
- recycles the worker after Redis recovery so smoke starts from a healthy queue consumer
- validates `/ui`, `/ui/meta.json`, and the packaged UI assets as part of the signed baseline
- runs the smoke flow for review, supplemental-input, and export scenarios
- runs the Postgres query-plan validation

No partial success rule:

- sign-off requires one full clean acceptance pass
- if readiness, smoke, explain, or log review fails, the run is failed
- if smoke succeeds but exceeds the expected runtime threshold, the acceptance runner exits non-zero and records a warning so the run is not silently accepted

## Operator Notes

- `/ready` fails with `database_unavailable`:
  - verify Postgres is running
  - confirm `DATABASE_URL`
  - run `make db-upgrade`
- `/ready` fails with `redis_unavailable`:
  - verify Redis is running
  - confirm `REDIS_URL`
- `/ready` fails with `storage_unavailable`:
  - verify MinIO is running
  - confirm `S3_*` settings and that the bucket exists
- Ingestion jobs stay in `queued` or `running`:
  - verify the worker is running
  - inspect API and worker logs for `ingestion.started`, `ingestion.completed`, or `ingestion.failed`
- Review returns `409 review_lock_timeout`:
  - retry the request with the same `X-Request-ID`
  - check for overlapping review operations
- Tax reports stay stale after review:
  - this is expected until `POST /internal/tax-reports/{id}/recompute` is called
  - verify `stale_reason = CLASSIFICATION_CHANGED`
- Live acceptance logs:
  - inspect the timestamped bundle under `logs/live_acceptance_<timestamp>/`
  - keep the log snapshot for successful and failed smoke runs
- Docker missing before acceptance:
  - install or fix Docker first
  - rerun from `make acceptance-reset`
  - inspect `docker_preflight.log` when the acceptance runner fails before the reset steps

## Local Backup and Restore

Create a timestamped local backup of Postgres and the configured object bucket:

```bash
make backup-local
```

This writes a directory under `backups/<timestamp>/` with:

- `postgres.sql`
- `s3/`
- `manifest.json`

Restore a backup into the running local Docker stack:

```bash
BACKUP_DIR=backups/<timestamp> \
make restore-local
```

Restore is intentionally destructive:

- it replaces the current local Postgres schema
- it clears and reuploads the configured object bucket
- it requires an explicit `BACKUP_DIR`

## Running Tests

```bash
python3 -m pytest -q
```

The automated test suite uses SQLite and in-memory test doubles for storage and queueing. That keeps unit and API tests fast while the runtime stack stays aligned with PostgreSQL, Redis, and S3-compatible storage.

If you do prefer installed console scripts, `taxsense-api` and `taxsense-worker` are also published by the package. The module-based commands above are the most reliable default because they do not depend on your user-site bin directory being on `PATH`.

## Package Build

Install the dev extras first so `build` and `twine` are available:

```bash
make install-dev
```

Build distributable artifacts:

```bash
make build-package
```

Validate the generated artifacts:

```bash
make check-package
```

## Internal Release Workflow

Use the internal release workflow when you want a reusable handoff bundle for a signed-off version without publishing to PyPI.

Release prerequisites:

- `pyproject.toml` version is correct
- `CHANGELOG.md` includes the matching entry
- an accepted live-acceptance bundle already exists

Validate the release inputs:

```bash
make release-validate
```

Assemble a release bundle from a specific accepted runtime bundle:

```bash
ACCEPTANCE_BUNDLE=logs/live_acceptance_20260329T114716Z \
make release-bundle
```

Run the full internal release workflow in one step:

```bash
ACCEPTANCE_BUNDLE=logs/live_acceptance_20260329T114716Z \
make release-internal
```

Verify an already assembled internal release bundle:

```bash
RELEASE_DIR=releases/0.1.5 \
make verify-release
```

This creates `releases/<version>/` with:

- `release_manifest.json`
- `dist/`
- `acceptance/`
- `CHANGELOG.md`
- `RELEASE_HANDOFF_RUNTIME_SIGNOFF.md`

The workflow fails closed if:

- `ACCEPTANCE_BUNDLE` is missing
- the acceptance bundle is incomplete or not fully passed
- for `0.1.3+`, the acceptance bundle is missing the captured UI smoke artifacts or `ui_summary`
- the built wheel or sdist does not match the version in `pyproject.toml`
- `releases/<version>/` already exists

The release verifier fails closed if:

- `RELEASE_DIR` is missing
- `release_manifest.json` is missing
- copied acceptance evidence is incomplete or not fully passed
- for `0.1.3+`, copied UI smoke artifacts or `ui_summary` are missing from the acceptance evidence
- manifest/runtime evidence values do not match
- the bundled wheel cannot be installed cleanly into a throwaway virtualenv with the expected package version and console entrypoints

See `RELEASE_WORKFLOW.md` for the full operator runbook.

## GitHub Actions

The repo now includes two built-in GitHub Actions workflows:

- `.github/workflows/ci.yml`
  - runs `python -m pytest -q`
  - builds the wheel and sdist
  - validates packages with `twine check`
- `.github/workflows/live-acceptance.yml`
  - manual `workflow_dispatch`
  - runs the Docker-backed live acceptance flow
  - uploads the generated `logs/` bundle as a workflow artifact
