from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from uuid import UUID

from fastapi import HTTPException, status

from taxsense_nigeria.api.logging import log_event
from taxsense_nigeria.classifier import classify_transaction_with_audit
from taxsense_nigeria.classifier.models import PipelineClassificationRecord, TransactionInput
from taxsense_nigeria.db.models import ClassifierRun
from taxsense_nigeria.db.repository import ClassifierRunRepository


@dataclass(slots=True)
class BatchClassificationFailure:
    index: int
    transaction: TransactionInput
    error_message: str


@dataclass(slots=True)
class BatchClassificationPersistResult:
    persisted_runs: list[ClassifierRun]
    persisted_indices: list[int]
    failures: list[BatchClassificationFailure]


class ClassificationService:
    def __init__(self, repository: ClassifierRunRepository) -> None:
        self.repository = repository

    async def classify_and_persist(
        self,
        *,
        transaction: TransactionInput,
        request_id: str | None = None,
    ) -> ClassifierRun:
        pipeline_record = classify_transaction_with_audit(transaction)
        log_event(
            "taxsense.service",
            "classification.success",
            request_id=request_id,
            classification_label=pipeline_record.result.classification_label.value,
            confidence=round(pipeline_record.result.confidence, 2),
            requires_user_input=pipeline_record.result.requires_user_input,
        )
        persisted = await self.repository.create_from_record(pipeline_record)
        log_event(
            "taxsense.service",
            "classification.persisted",
            request_id=request_id,
            run_id=str(persisted.id),
            classification_label=persisted.classification_label,
        )
        return persisted

    async def classify_many_and_persist(
        self,
        *,
        transactions: list[TransactionInput],
        request_id: str | None = None,
        chunk_size: int = 50,
        commit: bool = True,
    ) -> BatchClassificationPersistResult:
        pipeline_records: list[PipelineClassificationRecord] = []
        persisted_indices: list[int] = []
        failures: list[BatchClassificationFailure] = []

        for index, transaction in enumerate(transactions[:chunk_size]):
            try:
                record = classify_transaction_with_audit(transaction)
            except Exception as exc:  # pragma: no cover - defensive
                failures.append(
                    BatchClassificationFailure(
                        index=index,
                        transaction=transaction,
                        error_message=str(exc),
                    )
                )
                continue
            pipeline_records.append(record)
            persisted_indices.append(index)

        for record in pipeline_records:
            log_event(
                "taxsense.service",
                "classification.success",
                request_id=request_id,
                classification_label=record.result.classification_label.value,
                confidence=round(record.result.confidence, 2),
                requires_user_input=record.result.requires_user_input,
            )

        persisted_runs = await self.repository.create_from_records(pipeline_records, commit=commit)
        for persisted in persisted_runs:
            log_event(
                "taxsense.service",
                "classification.persisted",
                request_id=request_id,
                run_id=str(persisted.id),
                classification_label=persisted.classification_label,
            )

        return BatchClassificationPersistResult(
            persisted_runs=persisted_runs,
            persisted_indices=persisted_indices,
            failures=failures,
        )

    async def get_run(self, run_id: UUID) -> ClassifierRun:
        run = await self.repository.get_by_id(run_id)
        if run is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"error": "classification_not_found", "message": "Classification run not found"},
            )
        return run

    async def list_runs(
        self,
        *,
        limit: int,
        offset: int,
        direction: str | None = None,
        classification_label: str | None = None,
        requires_user_input: bool | None = None,
        from_date: date | None = None,
        to_date: date | None = None,
    ) -> list[ClassifierRun]:
        return await self.repository.list_runs(
            limit=limit,
            offset=offset,
            direction=direction,
            classification_label=classification_label,
            requires_user_input=requires_user_input,
            from_date=from_date,
            to_date=to_date,
        )
