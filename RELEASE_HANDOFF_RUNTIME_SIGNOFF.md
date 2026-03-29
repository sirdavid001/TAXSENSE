# Runtime, Supplemental Inputs, Export, UI, and Operator Browse Sign-off Handoff

This repo is release-ready for the `0.1.4` baseline based on the accepted live validation bundle at:

- `logs/live_acceptance_20260329T113006Z/`

Treat the following files in that bundle as the canonical sign-off evidence for this machine and environment:

- `logs/live_acceptance_20260329T113006Z/acceptance_summary.json`
- `logs/live_acceptance_20260329T113006Z/smoke_summary.json`
- `logs/live_acceptance_20260329T113006Z/review_issues_plan.txt`
- `logs/live_acceptance_20260329T113006Z/api.log`
- `logs/live_acceptance_20260329T113006Z/worker.log`
- `logs/live_acceptance_20260329T113006Z/ui_index.html`
- `logs/live_acceptance_20260329T113006Z/ui_meta.json`
- `logs/live_acceptance_20260329T113006Z/ui_styles.css`
- `logs/live_acceptance_20260329T113006Z/ui_app.js`

## Accepted Validation Record

- Live acceptance status: `passed`
- Live acceptance warnings: none
- Smoke runtime: `5.08s`
- UI smoke:
  - `/ui` passed and returned the operator shell markers
  - `/ui/meta.json` passed with `app_env = development`
  - `/ui/meta.json` default API base URL: `http://127.0.0.1:8000`
  - `/ui/assets/styles.css` passed
  - `/ui/assets/app.js` passed
- Worker recovery drill:
  - worker was recycled after the intentional Redis outage before smoke began
- Review flow:
  - reviewed transaction: `1ca8c008-5161-41a2-b70d-850f9f094055`
  - upload: `d2405553-191e-4186-aace-b3dde6242220`
  - initial report: `90e1275c-3497-491e-877a-6a0811e992d3`
  - recomputed report: `b323c541-ad4e-47d4-8721-f177fc01a76b`
- Supplemental-input flow:
  - upload: `ef4cc094-854a-4340-8017-4c3875c51f2f`
  - initial report: `758b01a6-a141-40f2-acab-75f29057499c`
  - completed report: `41ff3fcf-f17b-49a8-9bca-6b9e70c24184`
  - idempotent replay returned the same completed report
  - submitted VAT taxable base amount: `200000.00`
- Export flow:
  - exported report: `b323c541-ad4e-47d4-8721-f177fc01a76b`
  - export id: `a4a98613-440c-4d2d-aeca-cb1914babb29`
  - downloaded files:
    - `manifest.json`
    - `report.json`
    - `report_items.csv`
    - `report.pdf`
- Explain result: `idx_review_issues_active` confirmed
- Test suite: `python3 -m pytest -q` passed before release bundling with `129 passed in 28.68s`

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
- `scripts/live_acceptance.py`
  - validates `/ui`, `/ui/meta.json`, and the packaged UI assets as part of the accepted sign-off bundle
  - recycles the worker after the intentional Redis outage before smoke begins
- `src/taxsense_nigeria/api/routes/ui.py`
  - serves the packaged operator console at `/ui` and `/ui/meta.json`
- `src/taxsense_nigeria/api/ui/`
  - ships the UI shell, styles, and request-wrapper JS inside the Python package
- `src/taxsense_nigeria/api/routes/uploads.py`
  - adds browse endpoints for upload and job summaries to support direct operator history lookup
- `src/taxsense_nigeria/api/ui/assets/app.js`
  - adds uploads/jobs browse panels and aligns the profile-create taxpayer type selector with the currently supported `COMPANY` tax-report flow
- `docker-compose.yml`
  - uses valid MinIO image tags for the accepted local stack

## Defaults and Assumptions

- Package version is `0.1.4` for this handoff.
- This handoff is artifact-driven, not git-tag driven, because this directory is not currently a git worktree.
- README remains the runtime runbook source of truth; this file is the sign-off summary that points to the accepted evidence.
- The next implementation slice should begin from this accepted baseline and preserve the bundle externally if longer-term retention is needed.
