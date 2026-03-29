# Runtime, Supplemental Inputs, and Export Sign-off Handoff

This repo is release-ready for the `0.1.2` baseline based on the accepted live validation bundle at:

- `logs/live_acceptance_20260329T090450Z/`

Treat the following files in that bundle as the canonical sign-off evidence for this machine and environment:

- `logs/live_acceptance_20260329T090450Z/acceptance_summary.json`
- `logs/live_acceptance_20260329T090450Z/smoke_summary.json`
- `logs/live_acceptance_20260329T090450Z/review_issues_plan.txt`
- `logs/live_acceptance_20260329T090450Z/api.log`
- `logs/live_acceptance_20260329T090450Z/worker.log`

## Accepted Validation Record

- Live acceptance status: `passed`
- Live acceptance warnings: none
- Smoke runtime: `5.37s`
- Review flow:
  - reviewed transaction: `485e59a5-8804-4f3a-9aa1-2df3a3d26ad0`
  - upload: `1e3b5fa9-e223-4466-bbf5-5da27a003e8b`
  - initial report: `2cbd4ace-d3d2-419d-9d7b-f5f740fd7e29`
  - recomputed report: `2485c6ac-2fe8-4700-a31c-c9c09a0caf3a`
- Supplemental-input flow:
  - upload: `3d202868-0cd8-4484-b697-3d1b824fc31f`
  - initial report: `3079c219-4cfe-460a-a075-69fda3694c4c`
  - completed report: `1aa49dc4-9e40-4fa7-9492-961c0666fe01`
  - idempotent replay returned the same completed report
  - submitted VAT taxable base amount: `200000.00`
- Export flow:
  - exported report: `2485c6ac-2fe8-4700-a31c-c9c09a0caf3a`
  - export id: `77ff8a34-bb67-4450-a119-7d781254b101`
  - downloaded files:
    - `manifest.json`
    - `report.json`
    - `report_items.csv`
    - `report.pdf`
- Explain result: `idx_review_issues_active` confirmed
- Test suite: `python3 -m pytest -q` passed with `116 passed`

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
- `src/taxsense_nigeria/service/tax_export.py`
  - builds deterministic ZIP export bundles with manifest hashing, UTF-8 + LF normalization, fixed member ordering, CSV schema versioning, and PDF summary generation
- `src/taxsense_nigeria/workers/tasks.py`
  - adds async export job execution, bundle upload, export failure handling, and duration metrics
- `src/taxsense_nigeria/workers/run.py`
  - creates and sets an event loop explicitly for Python 3.14 worker startup
- `src/taxsense_nigeria/db/review_repository.py`
  - avoids `FOR UPDATE` on the nullable side of an outer join during review locking
- `scripts/smoke_runtime.py`
  - validates the classification-review flow, the VAT-based supplemental-input flow, and the async export/download flow in one accepted smoke bundle
- `docker-compose.yml`
  - uses valid MinIO image tags for the accepted local stack

## Defaults and Assumptions

- Package version is `0.1.2` for this handoff.
- This handoff is artifact-driven, not git-tag driven, because this directory is not currently a git worktree.
- README remains the runtime runbook source of truth; this file is the sign-off summary that points to the accepted evidence.
- The next implementation slice should begin from this accepted baseline and preserve the bundle externally if longer-term retention is needed.
