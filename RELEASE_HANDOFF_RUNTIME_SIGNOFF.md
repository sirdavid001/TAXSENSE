# Runtime, Auth, Individual Tax, Export, UI, Deploy, and E2E Sign-off Handoff

This repo is release-ready for the `0.1.6` baseline based on the accepted live validation bundle at:

- `logs/live_acceptance_20260329T121625Z/`

Treat the following files in that bundle as the canonical sign-off evidence for this machine and environment:

- `logs/live_acceptance_20260329T121625Z/acceptance_summary.json`
- `logs/live_acceptance_20260329T121625Z/smoke_summary.json`
- `logs/live_acceptance_20260329T121625Z/review_issues_plan.txt`
- `logs/live_acceptance_20260329T121625Z/api.log`
- `logs/live_acceptance_20260329T121625Z/worker.log`
- `logs/live_acceptance_20260329T121625Z/ui_index.html`
- `logs/live_acceptance_20260329T121625Z/ui_meta.json`
- `logs/live_acceptance_20260329T121625Z/ui_styles.css`
- `logs/live_acceptance_20260329T121625Z/ui_app.js`

## Accepted Validation Record

- Live acceptance status: `passed`
- Live acceptance warnings: none
- Smoke runtime: `5.10s`
- UI smoke:
  - `/ui` passed and returned the operator shell markers
  - `/ui/meta.json` passed with `app_env = production`
  - `/ui/meta.json` default API base URL: `http://127.0.0.1:8000`
  - `/ui/assets/styles.css` passed
  - `/ui/assets/app.js` passed
- Browser E2E:
  - Playwright operator UI test passed for connection save, `/health`, and `INDIVIDUAL` profile creation/listing
- Auth:
  - pytest coverage passed for API key mode, bearer JWT mode, actor identity mismatch handling, and role-scoped access control
- Worker recovery drill:
  - worker was recycled after the intentional Redis outage before smoke began
- Review flow:
  - reviewed transaction: `7123a007-b1fb-41b6-9947-33794848e7bd`
  - upload: `6308bc3b-0ce4-47ea-9f83-005e593bdd25`
  - initial report: `d98eeee1-81fa-4fb0-b5e7-66d23eeffde6`
  - recomputed report: `55c4acec-8c15-4fcc-953c-af0e0dc22e55`
- Supplemental-input flow:
  - upload: `e13841a6-116f-4062-bf2f-7d43af97c61f`
  - initial report: `56a2e016-cb72-4fd0-896e-b9357c5d6069`
  - completed report: `1a386a8c-55cf-473a-bbf8-6fcc12cbb41d`
  - idempotent replay returned the same completed report
  - submitted VAT taxable base amount: `200000.00`
- Export flow:
  - exported report: `37657b98-a498-442f-b414-91e4dd76564d`
  - export id: `17ab13a2-b040-45b7-90ba-205443ace845`
  - downloaded files:
    - `manifest.json`
    - `report.json`
    - `report_items.csv`
    - `report.pdf`
- Individual taxpayer flow:
  - profile: `39e5dbbd-ca3d-4e19-9356-0aa8ba429875`
  - report: `5cb795ad-633e-4c7e-8493-a1b044b568d6`
  - PIT payable: `14000.00`
  - total tax payable: `14000.00`
- Explain result: `idx_review_issues_active` confirmed
- Test suite: `python3 -m pytest -q` passed before release bundling with `143 passed in 38.16s`

## Operator Entry Points

Use these commands as the supported runtime validation path:

- `make acceptance-reset`
- `make live-acceptance`
- `make smoke-runtime`
- `make explain-review-issues`

If runtime needs to be revalidated later, require a full rerun from clean state:

```bash
make acceptance-reset
INTERNAL_API_KEY=dev-internal-key \
DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/taxsense \
make live-acceptance
```

Do not call the slice signed off if only partial checks pass. Require a full all-green acceptance bundle again.

## Runtime-critical Repo Changes in the Accepted Baseline

- `Makefile`
  - loads `.env` for Python-based operator commands
  - uses `python3 -m alembic upgrade head`
  - waits for Postgres and Redis health before returning from `infra-up`
- `alembic/env.py`
  - supports the async `DATABASE_URL` path used by the application
- `src/taxsense_nigeria/service/tax_service.py`
  - adds the supplemental-input discovery and submit-and-recompute workflow with explicit money normalization, input currency matching, and idempotent no-op handling
  - adds export creation, export reuse, stale-running requeue logic, and safe bundle download validation
  - supports both `COMPANY` and `INDIVIDUAL` taxpayer report generation
- `src/taxsense_nigeria/tax/policies.py`
  - adds progressive personal income tax computation for `INDIVIDUAL` taxpayers while keeping the existing company tax path intact
- `src/taxsense_nigeria/service/tax_export.py`
  - builds deterministic ZIP export bundles with manifest hashing, UTF-8 + LF normalization, fixed member ordering, CSV schema versioning, and PDF summary generation
- `src/taxsense_nigeria/workers/tasks.py`
  - adds async export job execution, bundle upload, export failure handling, and duration metrics
- `src/taxsense_nigeria/workers/run.py`
  - creates and sets an event loop explicitly for Python 3.14 worker startup
- `src/taxsense_nigeria/db/review_repository.py`
  - avoids `FOR UPDATE` on the nullable side of an outer join during review locking
- `scripts/smoke_runtime.py`
  - validates the classification-review flow, the VAT-based supplemental-input flow, the `INDIVIDUAL` taxpayer flow, and the async export/download flow in one accepted smoke bundle
- `scripts/live_acceptance.py`
  - validates `/ui`, `/ui/meta.json`, and the packaged UI assets as part of the accepted sign-off bundle
  - recycles the worker after the intentional Redis outage before smoke begins
- `scripts/e2e_ui_server.py`
  - provides a disposable real-server harness for Playwright UI certification without Docker dependencies
- `src/taxsense_nigeria/api/routes/ui.py`
  - serves the packaged operator console at `/ui` and `/ui/meta.json`
- `src/taxsense_nigeria/api/ui/`
  - ships the UI shell, styles, and request-wrapper JS inside the Python package
- `src/taxsense_nigeria/api/routes/uploads.py`
  - adds browse endpoints for upload and job summaries to support direct operator history lookup
- `src/taxsense_nigeria/api/ui/assets/app.js`
  - adds uploads/jobs browse panels and supports both API-key and bearer-token operator auth in the console
- `src/taxsense_nigeria/api/deps.py`
  - adds optional actor allowlisting and role enforcement through `INTERNAL_ACTOR_ROLES_JSON`
  - adds optional bearer JWT auth with actor and roles claims while keeping the unconfigured local API-key flow backward-compatible
- `scripts/generate_operator_token.py`
  - mints local operator bearer tokens against the configured JWT settings for testing and internal use
- `scripts/local_backup.py`
  - creates timestamped local Postgres and object-storage backups under `backups/<timestamp>/`
- `scripts/local_restore.py`
  - restores a recorded backup into the current Docker-backed local stack behind an explicit destructive confirmation flag
- `scripts/prune_backups.py`
  - prunes old local backup directories while retaining the newest N snapshots
- `Dockerfile`
  - packages the API into a deployable container image
- `deploy/docker-compose.production.yml`
  - provides a repo-owned production-style compose baseline with health checks and restart policies
- `deploy/env.production.example`
  - documents the expected environment contract for the deploy baseline
- `.github/workflows/ci.yml`
  - automates the pytest, package-validation, and Playwright browser-certification path on push and pull request
- `.github/workflows/live-acceptance.yml`
  - adds a manual GitHub Actions path for Docker-backed live acceptance with artifact upload
- `docker-compose.yml`
  - uses valid MinIO image tags for the accepted local stack

## Defaults and Assumptions

- Package version is `0.1.6` for this handoff.
- This handoff is artifact-driven, not git-tag driven, because this directory is not currently a git worktree.
- README remains the runtime runbook source of truth; this file is the sign-off summary that points to the accepted evidence.
- The next implementation slice should begin from this accepted baseline and preserve the bundle externally if longer-term retention is needed.
