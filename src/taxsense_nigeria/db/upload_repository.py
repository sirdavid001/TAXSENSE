from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import and_, delete, func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from taxsense_nigeria.db.models import (
    ClassifierRun,
    IngestionJob,
    JobStatus,
    StatementUpload,
    Transaction,
    UploadStatus,
)


@dataclass(slots=True)
class TransactionInsertPayload:
    upload_id: UUID
    ingestion_job_id: UUID
    classifier_run_id: UUID | None
    row_index: int
    transaction_hash: str
    transaction_date: date
    description_raw: str
    description_masked: str
    amount: Decimal
    currency: str
    direction: str
    debit_credit_marker: str | None
    parser_confidence: Decimal
    normalization_notes: list[str]
    review_required: bool


class UploadRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def find_duplicate_upload(self, sha256: str) -> StatementUpload | None:
        statement = (
            select(StatementUpload)
            .where(StatementUpload.sha256 == sha256)
            .order_by(StatementUpload.created_at.desc())
            .limit(1)
        )
        result = await self.session.execute(statement)
        return result.scalar_one_or_none()

    async def create_upload_with_job(
        self,
        *,
        upload_id: UUID,
        job_id: UUID,
        file_name: str,
        content_type: str,
        source_format: str,
        storage_key: str,
        file_size_bytes: int,
        sha256: str,
        statement_reference: str | None,
        account_hint: str | None,
        classifier_version: str,
        duplicate_of_upload_id: UUID | None,
    ) -> tuple[StatementUpload, IngestionJob]:
        upload = StatementUpload(
            id=upload_id,
            file_name=file_name,
            content_type=content_type,
            source_format=source_format,
            storage_key=storage_key,
            file_size_bytes=file_size_bytes,
            sha256=sha256,
            is_possible_duplicate=duplicate_of_upload_id is not None,
            duplicate_of_upload_id=duplicate_of_upload_id,
            statement_reference=statement_reference,
            account_hint=account_hint,
            status=UploadStatus.QUEUED.value,
        )
        job = IngestionJob(
            id=job_id,
            upload=upload,
            status=JobStatus.QUEUED.value,
            current_step="queued",
            classifier_version=classifier_version,
        )
        self.session.add_all([upload, job])
        await self.session.commit()
        await self.session.refresh(upload)
        await self.session.refresh(job)
        return upload, job

    async def get_upload(self, upload_id: UUID) -> StatementUpload | None:
        return await self.session.get(StatementUpload, upload_id)

    async def list_uploads(
        self,
        *,
        limit: int,
        offset: int,
        status: str | None,
    ) -> list[StatementUpload]:
        statement = select(StatementUpload).order_by(StatementUpload.created_at.desc()).limit(limit).offset(offset)
        if status is not None:
            statement = statement.where(StatementUpload.status == status)
        result = await self.session.execute(statement)
        return list(result.scalars())

    async def count_review_required_rows(self, upload_id: UUID) -> int:
        statement = (
            select(func.count())
            .select_from(Transaction)
            .where(
                Transaction.upload_id == upload_id,
                Transaction.is_active.is_(True),
                Transaction.review_required.is_(True),
            )
        )
        result = await self.session.execute(statement)
        return int(result.scalar_one())

    async def get_job(self, job_id: UUID) -> IngestionJob | None:
        return await self.session.get(IngestionJob, job_id)

    async def list_jobs(
        self,
        *,
        limit: int,
        offset: int,
        status: str | None,
        upload_id: UUID | None,
    ) -> list[IngestionJob]:
        statement = select(IngestionJob).order_by(IngestionJob.created_at.desc()).limit(limit).offset(offset)
        if status is not None:
            statement = statement.where(IngestionJob.status == status)
        if upload_id is not None:
            statement = statement.where(IngestionJob.upload_id == upload_id)
        result = await self.session.execute(statement)
        return list(result.scalars())

    async def get_upload_with_job(self, upload_id: UUID, job_id: UUID) -> tuple[StatementUpload, IngestionJob] | None:
        upload = await self.get_upload(upload_id)
        if upload is None:
            return None
        job = await self.get_job(job_id)
        if job is None or job.upload_id != upload_id:
            return None
        return upload, job

    async def get_latest_job_for_upload(self, upload_id: UUID) -> IngestionJob | None:
        statement = (
            select(IngestionJob)
            .where(IngestionJob.upload_id == upload_id)
            .order_by(IngestionJob.created_at.desc())
            .limit(1)
        )
        result = await self.session.execute(statement)
        return result.scalar_one_or_none()

    async def get_classifier_run(self, classifier_run_id: UUID) -> ClassifierRun | None:
        return await self.session.get(ClassifierRun, classifier_run_id)

    async def create_reprocess_job(
        self,
        *,
        upload: StatementUpload,
        classifier_version: str,
    ) -> IngestionJob:
        latest_job = await self.get_latest_job_for_upload(upload.id)
        if latest_job and latest_job.status == JobStatus.RUNNING.value:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "error": "concurrency_conflict",
                    "message": "A fresh running job already exists for this upload",
                },
            )
        job = IngestionJob(
            upload_id=upload.id,
            status=JobStatus.QUEUED.value,
            current_step="queued",
            classifier_version=classifier_version,
        )
        upload.status = UploadStatus.QUEUED.value
        upload.error_code = None
        upload.error_message = None
        self.session.add(job)
        await self.session.commit()
        await self.session.refresh(job)
        await self.session.refresh(upload)
        return job

    async def acquire_job(
        self,
        *,
        job_id: UUID,
        worker_id: str,
        lock_timeout_minutes: int,
    ) -> tuple[IngestionJob | None, StatementUpload | None]:
        now = datetime.now(UTC)
        timeout_cutoff = now - timedelta(minutes=lock_timeout_minutes)

        statement = select(IngestionJob).where(IngestionJob.id == job_id).with_for_update()
        result = await self.session.execute(statement)
        job = result.scalar_one_or_none()
        if job is None:
            return None, None

        upload = await self.session.get(StatementUpload, job.upload_id)
        if upload is None:
            return None, None

        if job.status in {JobStatus.COMPLETED.value, JobStatus.COMPLETED_WITH_ERRORS.value}:
            return job, upload

        if job.status == JobStatus.RUNNING.value and job.locked_at and job.locked_at >= timeout_cutoff:
            return job, upload

        if job.status == JobStatus.RUNNING.value and job.locked_at and job.locked_at < timeout_cutoff:
            job.recovered_from_orphan = True
            job.retry_count += 1

        job.status = JobStatus.RUNNING.value
        job.current_step = "running"
        job.locked_at = now
        job.worker_id = worker_id
        job.started_at = job.started_at or now
        upload.status = UploadStatus.PROCESSING.value
        await self.session.commit()
        await self.session.refresh(job)
        await self.session.refresh(upload)
        return job, upload

    async def update_job_totals(
        self,
        *,
        job_id: UUID,
        upload_id: UUID,
        total_rows: int,
        parsed_rows: int,
        failed_rows: int,
        warning_count: int,
        detected_format: str,
    ) -> None:
        upload = await self.session.get(StatementUpload, upload_id)
        job = await self.session.get(IngestionJob, job_id)
        if upload is None or job is None:
            return
        upload.total_rows = total_rows
        upload.parsed_rows = parsed_rows
        upload.classified_rows = 0
        upload.failed_rows = failed_rows
        upload.warning_count = warning_count
        upload.detected_format = detected_format
        upload.status = UploadStatus.PROCESSING.value
        job.total_rows = total_rows
        job.current_step = "parsed"
        await self.session.commit()

    async def increment_chunk_progress(
        self,
        *,
        job_id: UUID,
        upload_id: UUID,
        processed_rows: int,
        classified_rows: int,
        failed_rows: int,
    ) -> None:
        await self.session.execute(
            update(IngestionJob)
            .where(IngestionJob.id == job_id)
            .values(
                processed_rows=IngestionJob.processed_rows + processed_rows,
                current_step="classifying",
            )
        )
        await self.session.execute(
            update(StatementUpload)
            .where(StatementUpload.id == upload_id)
            .values(
                classified_rows=StatementUpload.classified_rows + classified_rows,
                failed_rows=StatementUpload.failed_rows + failed_rows,
                status=UploadStatus.PROCESSING.value,
            )
        )
        await self.session.commit()

    async def record_failure(
        self,
        *,
        job_id: UUID,
        upload_id: UUID,
        error_code: str,
        error_message: str,
    ) -> None:
        now = datetime.now(UTC)
        upload = await self.session.get(StatementUpload, upload_id)
        job = await self.session.get(IngestionJob, job_id)
        if upload is None or job is None:
            return
        job.status = JobStatus.FAILED.value
        job.error_code = error_code
        job.error_message = error_message
        job.current_step = "failed"
        job.completed_at = now
        upload.status = UploadStatus.FAILED.value
        upload.error_code = error_code
        upload.error_message = error_message
        await self.session.commit()

    async def insert_staged_transactions(
        self,
        payloads: list[TransactionInsertPayload],
    ) -> list[Transaction]:
        transactions = [
            Transaction(
                upload_id=payload.upload_id,
                ingestion_job_id=payload.ingestion_job_id,
                classifier_run_id=payload.classifier_run_id,
                row_index=payload.row_index,
                transaction_hash=payload.transaction_hash,
                transaction_date=payload.transaction_date,
                description_raw=payload.description_raw,
                description_masked=payload.description_masked,
                amount=payload.amount,
                currency=payload.currency,
                direction=payload.direction,
                debit_credit_marker=payload.debit_credit_marker,
                parser_confidence=payload.parser_confidence,
                normalization_notes=payload.normalization_notes,
                review_required=payload.review_required,
                is_active=False,
            )
            for payload in payloads
        ]
        self.session.add_all(transactions)
        await self.session.flush()
        return transactions

    async def get_staged_hashes(self, job_id: UUID) -> set[str]:
        statement = select(Transaction.transaction_hash).where(Transaction.ingestion_job_id == job_id)
        result = await self.session.execute(statement)
        return set(result.scalars().all())

    async def count_staged_rows(self, job_id: UUID) -> int:
        statement = select(func.count()).select_from(Transaction).where(Transaction.ingestion_job_id == job_id)
        result = await self.session.execute(statement)
        return int(result.scalar_one())

    async def list_transactions(
        self,
        *,
        upload_id: UUID,
        limit: int,
        offset: int,
        include_inactive: bool,
        classification_label: str | None,
        requires_user_input: bool | None,
        date_from: date | None,
        date_to: date | None,
    ) -> list[Transaction]:
        statement = select(Transaction).where(Transaction.upload_id == upload_id)
        joined_classifier = False
        if not include_inactive:
            statement = statement.where(Transaction.is_active.is_(True))
        if classification_label is not None:
            statement = statement.join(ClassifierRun, Transaction.classifier_run_id == ClassifierRun.id).where(
                ClassifierRun.classification_label == classification_label
            )
            joined_classifier = True
        if requires_user_input is not None:
            if not joined_classifier:
                statement = statement.join(ClassifierRun, Transaction.classifier_run_id == ClassifierRun.id)
            statement = statement.where(
                ClassifierRun.requires_user_input == requires_user_input
            )
        if date_from is not None:
            statement = statement.where(Transaction.transaction_date >= date_from)
        if date_to is not None:
            statement = statement.where(Transaction.transaction_date <= date_to)
        statement = statement.order_by(Transaction.transaction_date, Transaction.row_index).offset(offset).limit(limit)
        result = await self.session.execute(statement)
        return list(result.scalars().all())

    async def explain_review_issues_query_plan(self) -> list[str]:
        statement = text(
            "EXPLAIN QUERY PLAN SELECT id FROM transactions "
            "WHERE is_active = 1 AND review_required = 1 "
            "ORDER BY transaction_date"
        )
        result = await self.session.execute(statement)
        return [str(row[3]) for row in result.all()]

    async def finalization_counts_match(self, job_id: UUID, expected_rows: int) -> bool:
        return await self.count_staged_rows(job_id) == expected_rows

    async def finalize_job(
        self,
        *,
        job_id: UUID,
        upload_id: UUID,
        expected_rows: int,
        final_status: str,
    ) -> bool:
        statement = select(IngestionJob).where(IngestionJob.id == job_id).with_for_update()
        result = await self.session.execute(statement)
        job = result.scalar_one_or_none()
        if job is None:
            return False

        if job.status in {JobStatus.COMPLETED.value, JobStatus.COMPLETED_WITH_ERRORS.value}:
            return False

        actual_rows = await self.count_staged_rows(job_id)
        if actual_rows != expected_rows:
            raise RuntimeError("classifier_error: staged transaction completeness check failed")

        now = datetime.now(UTC)
        await self.session.execute(
            update(Transaction)
            .where(and_(Transaction.upload_id == upload_id, Transaction.is_active.is_(True)))
            .values(
                is_active=False,
                superseded_at=now,
                superseded_by_job_id=job_id,
            )
        )
        await self.session.execute(
            update(Transaction)
            .where(Transaction.ingestion_job_id == job_id)
            .values(is_active=True)
        )

        upload = await self.session.get(StatementUpload, upload_id)
        if upload is None:
            return False

        job.status = final_status
        job.current_step = "finalized"
        job.completed_at = now
        upload.status = (
            UploadStatus.COMPLETED_WITH_ERRORS.value
            if final_status == JobStatus.COMPLETED_WITH_ERRORS.value
            else UploadStatus.COMPLETED.value
        )
        upload.error_code = None
        upload.error_message = None
        await self.session.commit()
        return True

    async def delete_staged_transactions_for_job(self, job_id: UUID) -> None:
        await self.session.execute(
            delete(Transaction).where(
                Transaction.ingestion_job_id == job_id,
                Transaction.is_active.is_(False),
            )
        )
        await self.session.commit()
