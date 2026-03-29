from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
from uuid import UUID

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from taxsense_nigeria.db.models import (
    ClassifierRun,
    IngestionJob,
    JobStatus,
    StatementUpload,
    TaxReportStaleReason,
    Transaction,
    TransactionReviewEvent,
    UploadStatus,
)


TERMINAL_UPLOAD_STATUSES = {
    UploadStatus.COMPLETED.value,
    UploadStatus.COMPLETED_WITH_ERRORS.value,
}
TERMINAL_JOB_STATUSES = {
    JobStatus.COMPLETED.value,
    JobStatus.COMPLETED_WITH_ERRORS.value,
}


@dataclass(slots=True)
class TransactionStateRow:
    transaction: Transaction
    classifier_run: ClassifierRun | None
    upload: StatementUpload


@dataclass(slots=True)
class ReviewHistoryRow:
    event: TransactionReviewEvent
    prior_classifier_run: ClassifierRun
    resulting_classifier_run: ClassifierRun


class ReviewRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list_review_issues(
        self,
        *,
        limit: int,
        offset: int,
        upload_id: UUID | None = None,
        date_from: date | None = None,
        date_to: date | None = None,
    ) -> list[TransactionStateRow]:
        statement: Select[tuple[Transaction, ClassifierRun, StatementUpload]] = (
            select(Transaction, ClassifierRun, StatementUpload)
            .join(ClassifierRun, Transaction.classifier_run_id == ClassifierRun.id)
            .join(StatementUpload, Transaction.upload_id == StatementUpload.id)
            .where(
                Transaction.is_active.is_(True),
                Transaction.review_required.is_(True),
                StatementUpload.status.in_(TERMINAL_UPLOAD_STATUSES),
            )
        )
        if upload_id is not None:
            statement = statement.where(Transaction.upload_id == upload_id)
        if date_from is not None:
            statement = statement.where(Transaction.transaction_date >= date_from)
        if date_to is not None:
            statement = statement.where(Transaction.transaction_date <= date_to)
        statement = statement.order_by(Transaction.transaction_date, Transaction.id).offset(offset).limit(limit)
        result = await self.session.execute(statement)
        return [
            TransactionStateRow(transaction=transaction, classifier_run=classifier_run, upload=upload)
            for transaction, classifier_run, upload in result.all()
        ]

    async def get_transaction_states(
        self,
        transaction_ids: list[UUID],
        *,
        for_update: bool = False,
    ) -> list[TransactionStateRow]:
        if not transaction_ids:
            return []
        if for_update:
            statement: Select[tuple[Transaction, StatementUpload]] = (
                select(Transaction, StatementUpload)
                .join(StatementUpload, Transaction.upload_id == StatementUpload.id)
                .where(Transaction.id.in_(transaction_ids))
                .order_by(Transaction.id)
                .with_for_update(of=Transaction)
            )
            result = await self.session.execute(statement)
            locked_rows = result.all()
            classifier_runs = await self.get_classifier_runs_by_ids(
                [transaction.classifier_run_id for transaction, _upload in locked_rows if transaction.classifier_run_id]
            )
            return [
                TransactionStateRow(
                    transaction=transaction,
                    classifier_run=classifier_runs.get(transaction.classifier_run_id) if transaction.classifier_run_id else None,
                    upload=upload,
                )
                for transaction, upload in locked_rows
            ]

        statement = (
            select(Transaction, ClassifierRun, StatementUpload)
            .join(ClassifierRun, Transaction.classifier_run_id == ClassifierRun.id, isouter=True)
            .join(StatementUpload, Transaction.upload_id == StatementUpload.id)
            .where(Transaction.id.in_(transaction_ids))
            .order_by(Transaction.id)
        )
        result = await self.session.execute(statement)
        return [
            TransactionStateRow(transaction=transaction, classifier_run=classifier_run, upload=upload)
            for transaction, classifier_run, upload in result.all()
        ]

    async def get_latest_jobs_by_upload_ids(self, upload_ids: list[UUID]) -> dict[UUID, IngestionJob]:
        if not upload_ids:
            return {}
        statement = (
            select(IngestionJob)
            .where(IngestionJob.upload_id.in_(upload_ids))
            .order_by(IngestionJob.upload_id, IngestionJob.created_at.desc())
        )
        result = await self.session.execute(statement)
        latest_by_upload: dict[UUID, IngestionJob] = {}
        for job in result.scalars().all():
            latest_by_upload.setdefault(job.upload_id, job)
        return latest_by_upload

    async def get_review_history(self, transaction_id: UUID) -> list[ReviewHistoryRow]:
        prior_run = aliased(ClassifierRun)
        resulting_run = aliased(ClassifierRun)
        statement = (
            select(TransactionReviewEvent, prior_run, resulting_run)
            .join(prior_run, TransactionReviewEvent.prior_classifier_run_id == prior_run.id)
            .join(resulting_run, TransactionReviewEvent.resulting_classifier_run_id == resulting_run.id)
            .where(TransactionReviewEvent.transaction_id == transaction_id)
            .order_by(TransactionReviewEvent.created_at, TransactionReviewEvent.id)
        )
        result = await self.session.execute(statement)
        return [
            ReviewHistoryRow(
                event=event,
                prior_classifier_run=prior_classifier_run,
                resulting_classifier_run=resulting_classifier_run,
            )
            for event, prior_classifier_run, resulting_classifier_run in result.all()
        ]

    async def get_review_events_by_request(
        self,
        *,
        actor_id: str,
        request_id: str,
    ) -> list[TransactionReviewEvent]:
        statement = (
            select(TransactionReviewEvent)
            .where(
                TransactionReviewEvent.actor_id == actor_id,
                TransactionReviewEvent.request_id == request_id,
            )
            .order_by(TransactionReviewEvent.created_at, TransactionReviewEvent.transaction_id)
        )
        result = await self.session.execute(statement)
        return list(result.scalars().all())

    async def get_latest_review_events(
        self,
        transaction_ids: list[UUID],
    ) -> dict[UUID, TransactionReviewEvent]:
        if not transaction_ids:
            return {}
        statement = (
            select(TransactionReviewEvent)
            .where(TransactionReviewEvent.transaction_id.in_(transaction_ids))
            .order_by(TransactionReviewEvent.transaction_id, TransactionReviewEvent.created_at.desc())
        )
        result = await self.session.execute(statement)
        latest: dict[UUID, TransactionReviewEvent] = {}
        for event in result.scalars().all():
            latest.setdefault(event.transaction_id, event)
        return latest

    async def get_classifier_runs_by_ids(self, run_ids: list[UUID]) -> dict[UUID, ClassifierRun]:
        if not run_ids:
            return {}
        statement = select(ClassifierRun).where(ClassifierRun.id.in_(run_ids))
        result = await self.session.execute(statement)
        return {run.id: run for run in result.scalars().all()}

    async def get_classifier_run(self, run_id: UUID) -> ClassifierRun | None:
        return await self.session.get(ClassifierRun, run_id)

    async def create_manual_classifier_run(
        self,
        *,
        source_classifier_run: ClassifierRun,
        classification_label: str,
        classification_type: str,
        tax_tag: str,
        vat_flag: bool,
        wht_applicable: bool,
        why_classified: str,
        decision_trace: list[str],
        effective_classification_hash: str,
        confidence: Decimal,
        classified_at: datetime,
    ) -> ClassifierRun:
        manual_run = ClassifierRun(
            description_masked=source_classifier_run.description_masked,
            amount=source_classifier_run.amount,
            direction=source_classifier_run.direction,
            currency=source_classifier_run.currency,
            transaction_date=source_classifier_run.transaction_date,
            self_transfer_hint=source_classifier_run.self_transfer_hint,
            business_context_hint=source_classifier_run.business_context_hint,
            merchant_pattern_hint=source_classifier_run.merchant_pattern_hint,
            classification_label=classification_label,
            classification_type=classification_type,
            tax_tag=tax_tag,
            vat_flag=vat_flag,
            wht_applicable=wht_applicable,
            confidence=confidence,
            why_classified=why_classified,
            requires_user_input=False,
            decision_trace=decision_trace,
            origin="MANUAL",
            source_classifier_run_id=source_classifier_run.id,
            effective_classification_hash=effective_classification_hash,
            classifier_version="manual-review-v1",
            prompt_version="manual-review-v1",
            classified_at=classified_at,
        )
        self.session.add(manual_run)
        await self.session.flush()
        return manual_run

    async def create_review_event(
        self,
        *,
        transaction_id: UUID,
        prior_classifier_run_id: UUID,
        resulting_classifier_run_id: UUID,
        action: str,
        actor_id: str,
        note: str | None,
        review_group_id: UUID | None,
        request_id: str | None,
    ) -> TransactionReviewEvent:
        event = TransactionReviewEvent(
            transaction_id=transaction_id,
            prior_classifier_run_id=prior_classifier_run_id,
            resulting_classifier_run_id=resulting_classifier_run_id,
            action=action,
            actor_id=actor_id,
            note=note,
            review_group_id=review_group_id,
            request_id=request_id,
        )
        self.session.add(event)
        await self.session.flush()
        return event

    async def resolve_transaction_review(
        self,
        *,
        transaction: Transaction,
        classifier_run_id: UUID,
    ) -> None:
        transaction.classifier_run_id = classifier_run_id
        transaction.review_required = False
        await self.session.flush()

    async def mark_latest_reports_stale_for_transaction(
        self,
        *,
        transaction: Transaction,
    ) -> int:
        from taxsense_nigeria.db.tax_repository import TaxRepository

        repository = TaxRepository(self.session)
        return await repository.mark_latest_reports_stale_for_upload_year(
            upload_id=transaction.upload_id,
            tax_year=transaction.transaction_date.year,
            stale_reason=TaxReportStaleReason.CLASSIFICATION_CHANGED.value,
            stale_marked_at=datetime.now(timezone.utc),
        )

    async def get_manual_chain_depth(self, classifier_run_id: UUID | None) -> int:
        depth = 0
        current_run_id = classifier_run_id
        while current_run_id is not None:
            current_run = await self.get_classifier_run(current_run_id)
            if current_run is None:
                break
            if current_run.origin == "MANUAL":
                depth += 1
            current_run_id = current_run.source_classifier_run_id
        return depth
