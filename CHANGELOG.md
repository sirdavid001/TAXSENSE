# Changelog

## Unreleased

Internal operator UI served by FastAPI.

- Added a packaged `/ui` operator console for uploads, review, reports, supplemental inputs, and exports.
- Added browser-local connection settings, recent activity tracking, raw JSON debug toggles, environment bannering, and copy-ID actions.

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
