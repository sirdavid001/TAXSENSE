# Changelog

## Unreleased

No unreleased entries.

## 0.1.6 - 2026-03-29

Bearer auth, individual taxpayer support, deployment assets, and browser UI certification.

- Added configurable auth modes:
  - `internal_api_key`
  - `bearer_jwt`
  - `dual`
- Added JWT-backed operator auth support with actor and role claims plus a local token helper:
  - `scripts/generate_operator_token.py`
- Added `INDIVIDUAL` taxpayer report support with progressive personal income tax computation alongside the existing `COMPANY` flow.
- Extended smoke runtime and live acceptance to validate the individual taxpayer path in the accepted bundle.
- Added deploy-oriented runtime assets:
  - root `Dockerfile`
  - `deploy/docker-compose.production.yml`
  - `deploy/env.production.example`
  - `make deploy-up`
  - `make deploy-down`
  - `make prune-backups`
- Added Playwright-based browser E2E coverage for the packaged operator UI and wired it into CI.
- Accepted `0.1.6` baseline evidence is captured in `logs/live_acceptance_20260329T121625Z/`.

## 0.1.5 - 2026-03-29

Actor-role enforcement, local backup tooling, and built-in CI automation.

- Added optional server-side actor allowlisting and role enforcement through `INTERNAL_ACTOR_ROLES_JSON`.
- Added role-gated route protection for uploads, classifications, reviews, tax-report operations, and exports while keeping the default unconfigured dev flow backward-compatible.
- Added local backup and restore tooling for the Docker-backed Postgres and object-storage stack:
  - `make backup-local`
  - `make restore-local`
- Added built-in GitHub Actions workflows for:
  - test + package validation
  - manual Docker-backed live acceptance
- Accepted `0.1.5` baseline evidence is captured in `logs/live_acceptance_20260329T114716Z/`.

## 0.1.4 - 2026-03-29

Operator browse APIs, UI scope alignment, and hardened runtime acceptance.

- Added internal browse endpoints for uploads and ingestion jobs:
  - `GET /internal/uploads`
  - `GET /internal/jobs`
- Extended the packaged operator UI so uploads and jobs can be browsed directly from the console instead of relying only on browser-local recent activity.
- Aligned the operator console with the current tax-report support boundary by limiting the UI taxpayer type selector to `COMPANY`.
- Hardened the live acceptance runner so it always recycles the worker after the intentional Redis outage drill before smoke begins.
- Hardened internal release bundle assembly and verification so `0.1.3+` bundles must include the UI smoke artifacts and `ui_summary` alongside the runtime evidence set.
- Accepted `0.1.4` baseline evidence is captured in `logs/live_acceptance_20260329T113006Z/`.

## 0.1.3 - 2026-03-29

Internal operator UI baseline and UI-aware runtime sign-off.

- Added a packaged `/ui` operator console for uploads, review, reports, supplemental inputs, and exports.
- Added browser-local connection settings, recent activity tracking, raw JSON debug toggles, environment bannering, and copy-ID actions.
- Extended Docker-backed live acceptance to validate `/ui`, `/ui/meta.json`, and the packaged UI assets in the accepted runtime bundle.
- Accepted `0.1.3` baseline evidence is captured in `logs/live_acceptance_20260329T110547Z/`.

## 0.1.2 - 2026-03-29

Tax report export workflow and export-aware runtime validation.

- Added internal async tax report export endpoints for queued export creation, export status inspection, and ZIP bundle download.
- Added deterministic export bundles with:
  - `manifest.json`
  - `report.json`
  - `report_items.csv`
  - `report.pdf`
- Added export integrity and safety guards:
  - persisted report profile snapshots
  - stable content hashing and ZIP ordering
  - UTF-8 + LF normalization for JSON and CSV
  - bundle size limits
  - retry-safe worker rebuild behavior
  - `Content-Length` and `ETag` download headers
- Extended live smoke and Docker-backed acceptance to validate the export workflow end to end.
- Accepted `0.1.2` baseline evidence is captured in `logs/live_acceptance_20260329T090450Z/`.

## 0.1.1 - 2026-03-29

Supplemental-input operator workflow and refreshed signed-off release baseline.

- Added internal supplemental tax-input discovery and submit-and-recompute endpoints for:
  - `wht_credit_amount`
  - `vat_taxable_base_amount`
  - `capital_gains_taxable_amount`
- Added explicit supplemental-input validation behavior:
  - `ROUND_HALF_UP` 2dp money normalization
  - max value bounds
  - input currency matching
  - idempotent no-op submit handling
  - explicit coded validation and conflict responses
- Extended runtime smoke and live acceptance to validate:
  - the existing classification-review and recompute path
  - a VAT-based supplemental-input discovery, submit, and idempotent replay path
- Accepted `0.1.1` baseline evidence is captured in `logs/live_acceptance_20260329T080155Z/`.

## 0.1.0 - 2026-03-28

Initial signed-off runtime baseline for TaxSense Nigeria.

- Added dependency-aware readiness checks for database, Redis, and storage.
- Added package build metadata and build/check entrypoints for release hygiene.
- Added reusable internal release bundling for validated artifacts and accepted runtime evidence.
- Added live runtime validation tooling:
  - `make smoke-runtime`
  - `make explain-review-issues`
  - `make acceptance-reset`
  - `make live-acceptance`
- Added Docker-aware acceptance preflight and timestamped runtime evidence bundles.
- Added classification review workflow support, report staleness handling, and runtime audit/metric logging.
- Hardened local runtime behavior for:
  - async Alembic migrations
  - Python 3.14 worker startup
  - review locking on PostgreSQL
  - MinIO image compatibility in Docker Compose
- Accepted baseline evidence is captured in `logs/live_acceptance_20260328T203021Z/`.
