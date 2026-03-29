from __future__ import annotations

import argparse
import asyncio
import os
import sys
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from taxsense_nigeria.db.models import (  # noqa: E402
    ClassifierRun,
    ClassifierRunOrigin,
    IngestionJob,
    JobStatus,
    StatementUpload,
    Transaction,
    UploadStatus,
)
from taxsense_nigeria.service.review_utils import build_effective_classification_hash  # noqa: E402


DEFAULT_DATABASE_URL_ENV = "DATABASE_URL"


class ExplainReviewIssuesError(RuntimeError):
    pass


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Validate Postgres index usage for the review-issues query.")
    parser.add_argument("--database-url", default=None)
    parser.add_argument("--output-file", default=None)
    return parser.parse_args(argv)


def require_database_url(database_url: str | None) -> str:
    resolved = database_url or os.getenv(DEFAULT_DATABASE_URL_ENV)
    if not resolved:
        raise ExplainReviewIssuesError("DATABASE_URL is required. Pass --database-url or export DATABASE_URL.")
    return resolved


def ensure_postgres_url(database_url: str) -> str:
    normalized = database_url.strip()
    if not normalized.startswith("postgresql"):
        raise ExplainReviewIssuesError("The review-issues explain helper only supports PostgreSQL.")
    return normalized


def plan_uses_review_issues_index(plan_output: str) -> bool:
    lowered = plan_output.lower()
    return "idx_review_issues_active" in lowered and "index" in lowered


def assert_index_usage(plan_output: str) -> None:
    if not plan_uses_review_issues_index(plan_output):
        raise ExplainReviewIssuesError(
            "Expected EXPLAIN output to use idx_review_issues_active.\n\n"
            f"{plan_output}"
        )


def write_plan_output(output_file: str | None, plan_output: str) -> None:
    if output_file is None:
        return
    output_path = Path(output_file)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(plan_output + "\n", encoding="utf-8")


async def run_explain(database_url: str) -> str:
    engine = create_async_engine(database_url, future=True)
    try:
        async with engine.connect() as connection:
            transaction = await connection.begin()
            session = AsyncSession(bind=connection, expire_on_commit=False)
            try:
                target_upload = StatementUpload(
                    file_name=f"runtime-plan-{uuid4().hex}.csv",
                    content_type="text/csv",
                    source_format="CSV",
                    detected_format="CSV",
                    storage_key=f"raw/{uuid4().hex}.csv",
                    file_size_bytes=128,
                    sha256=uuid4().hex + uuid4().hex,
                    status=UploadStatus.COMPLETED.value,
                )
                noise_upload = StatementUpload(
                    file_name=f"runtime-plan-noise-{uuid4().hex}.csv",
                    content_type="text/csv",
                    source_format="CSV",
                    detected_format="CSV",
                    storage_key=f"raw/{uuid4().hex}.csv",
                    file_size_bytes=128,
                    sha256=uuid4().hex + uuid4().hex,
                    status=UploadStatus.COMPLETED.value,
                )
                target_job = IngestionJob(
                    upload=target_upload,
                    status=JobStatus.COMPLETED.value,
                    current_step="finalized",
                    classifier_version="manual-review-v1",
                )
                noise_job = IngestionJob(
                    upload=noise_upload,
                    status=JobStatus.COMPLETED.value,
                    current_step="finalized",
                    classifier_version="manual-review-v1",
                )
                classifier_run = ClassifierRun(
                    description_masked="runtime explain seed",
                    amount=Decimal("1000.00"),
                    direction="INFLOW",
                    currency="NGN",
                    transaction_date=date(2026, 3, 28),
                    self_transfer_hint=None,
                    business_context_hint=None,
                    merchant_pattern_hint=None,
                    classification_label="UNKNOWN",
                    classification_type="NEUTRAL",
                    tax_tag="UNKNOWN",
                    vat_flag=False,
                    wht_applicable=False,
                    confidence=Decimal("0.50"),
                    why_classified="runtime explain seed",
                    requires_user_input=True,
                    decision_trace=["runtime explain seed"],
                    origin=ClassifierRunOrigin.AUTO.value,
                    source_classifier_run_id=None,
                    effective_classification_hash=build_effective_classification_hash(
                        classification_label="UNKNOWN",
                        classification_type="NEUTRAL",
                        tax_tag="UNKNOWN",
                        vat_flag=False,
                        wht_applicable=False,
                        why_classified="runtime explain seed",
                    ),
                    classifier_version="manual-review-v1",
                    prompt_version="manual-review-v1",
                    classified_at=datetime.now(UTC),
                )
                session.add_all([target_upload, noise_upload, target_job, noise_job, classifier_run])
                await session.flush()

                seed_transactions: list[Transaction] = []
                for index in range(250):
                    seed_transactions.append(
                        Transaction(
                            upload_id=target_upload.id,
                            ingestion_job_id=target_job.id,
                            classifier_run_id=classifier_run.id,
                            row_index=index,
                            transaction_hash=f"{index:064x}",
                            transaction_date=date(2026, 3, 1 + (index % 28)),
                            description_raw=f"review issue target {index}",
                            description_masked=f"review issue target {index}",
                            amount=Decimal("1000.00"),
                            currency="NGN",
                            direction="INFLOW",
                            debit_credit_marker="CREDIT",
                            parser_confidence=Decimal("0.95"),
                            normalization_notes=[],
                            is_active=True,
                            review_required=True,
                        )
                    )
                for index in range(500):
                    seed_transactions.append(
                        Transaction(
                            upload_id=noise_upload.id,
                            ingestion_job_id=noise_job.id,
                            classifier_run_id=classifier_run.id,
                            row_index=index,
                            transaction_hash=f"{1000 + index:064x}",
                            transaction_date=date(2026, 2, 1 + (index % 28)),
                            description_raw=f"review issue noise {index}",
                            description_masked=f"review issue noise {index}",
                            amount=Decimal("500.00"),
                            currency="NGN",
                            direction="INFLOW",
                            debit_credit_marker="CREDIT",
                            parser_confidence=Decimal("0.95"),
                            normalization_notes=[],
                            is_active=True,
                            review_required=False,
                        )
                    )
                session.add_all(seed_transactions)
                await session.flush()

                statement = text(
                    "EXPLAIN (ANALYZE, BUFFERS) "
                    "SELECT id FROM transactions "
                    "WHERE upload_id = :upload_id "
                    "AND is_active = true "
                    "AND review_required = true "
                    "ORDER BY transaction_date, id "
                    "LIMIT 100"
                )
                result = await session.execute(statement, {"upload_id": target_upload.id})
                plan_output = "\n".join(str(row[0]) for row in result.all())
                assert_index_usage(plan_output)
                return plan_output
            finally:
                await session.close()
                await transaction.rollback()
    finally:
        await engine.dispose()


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        database_url = ensure_postgres_url(require_database_url(args.database_url))
        plan_output = asyncio.run(run_explain(database_url))
        write_plan_output(args.output_file, plan_output)
    except ExplainReviewIssuesError as exc:
        print(f"review-issues explain failed: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # pragma: no cover - runtime-only failure path
        print(f"review-issues explain failed: {exc}", file=sys.stderr)
        return 1

    print(plan_output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
