from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from taxsense_nigeria.api.schemas import ClassificationPublicResponse
from taxsense_nigeria.db.models import IngestionJob, StatementUpload, Transaction


class UploadSourceFormat(StrEnum):
    AUTO = "AUTO"
    CSV = "CSV"
    PDF = "PDF"


class UploadCreateResponse(BaseModel):
    upload_id: UUID
    job_id: UUID
    status: str
    file_name: str
    source_format: str
    is_possible_duplicate: bool
    duplicate_of_upload_id: UUID | None


class UploadDetailResponse(BaseModel):
    id: UUID
    file_name: str
    content_type: str
    source_format: str
    detected_format: str | None
    file_size_bytes: int
    is_possible_duplicate: bool
    duplicate_of_upload_id: UUID | None
    statement_reference: str | None
    account_hint: str | None
    status: str
    total_rows: int
    parsed_rows: int
    classified_rows: int
    failed_rows: int
    warning_count: int
    review_required_rows_count: int
    error_code: str | None
    error_message: str | None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_model(
        cls,
        model: StatementUpload,
        *,
        review_required_rows_count: int,
    ) -> "UploadDetailResponse":
        return cls(
            id=model.id,
            file_name=model.file_name,
            content_type=model.content_type,
            source_format=model.source_format,
            detected_format=model.detected_format,
            file_size_bytes=model.file_size_bytes,
            is_possible_duplicate=model.is_possible_duplicate,
            duplicate_of_upload_id=model.duplicate_of_upload_id,
            statement_reference=model.statement_reference,
            account_hint=model.account_hint,
            status=model.status,
            total_rows=model.total_rows,
            parsed_rows=model.parsed_rows,
            classified_rows=model.classified_rows,
            failed_rows=model.failed_rows,
            warning_count=model.warning_count,
            review_required_rows_count=review_required_rows_count,
            error_code=model.error_code,
            error_message=model.error_message,
            created_at=model.created_at,
            updated_at=model.updated_at,
        )


class UploadListItemResponse(BaseModel):
    id: UUID
    file_name: str
    source_format: str
    status: str
    total_rows: int
    classified_rows: int
    warning_count: int
    statement_reference: str | None
    created_at: datetime

    @classmethod
    def from_model(cls, model: StatementUpload) -> "UploadListItemResponse":
        return cls(
            id=model.id,
            file_name=model.file_name,
            source_format=model.source_format,
            status=model.status,
            total_rows=model.total_rows,
            classified_rows=model.classified_rows,
            warning_count=model.warning_count,
            statement_reference=model.statement_reference,
            created_at=model.created_at,
        )


class UploadListResponse(BaseModel):
    items: list[UploadListItemResponse]
    limit: int
    offset: int


class IngestionJobResponse(BaseModel):
    id: UUID
    upload_id: UUID
    status: str
    current_step: str | None
    processed_rows: int
    total_rows: int
    retry_count: int
    locked_at: datetime | None
    worker_id: str | None
    classifier_version: str
    recovered_from_orphan: bool
    error_code: str | None
    error_message: str | None
    started_at: datetime | None
    completed_at: datetime | None
    created_at: datetime

    @classmethod
    def from_model(cls, model: IngestionJob) -> "IngestionJobResponse":
        return cls(
            id=model.id,
            upload_id=model.upload_id,
            status=model.status,
            current_step=model.current_step,
            processed_rows=model.processed_rows,
            total_rows=model.total_rows,
            retry_count=model.retry_count,
            locked_at=model.locked_at,
            worker_id=model.worker_id,
            classifier_version=model.classifier_version,
            recovered_from_orphan=model.recovered_from_orphan,
            error_code=model.error_code,
            error_message=model.error_message,
            started_at=model.started_at,
            completed_at=model.completed_at,
            created_at=model.created_at,
        )


class IngestionJobListResponse(BaseModel):
    items: list[IngestionJobResponse]
    limit: int
    offset: int


class UploadTransactionResponse(BaseModel):
    id: UUID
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
    parser_confidence: float
    normalization_notes: list[str]
    is_active: bool
    review_required: bool
    classification: ClassificationPublicResponse | None = None

    model_config = ConfigDict(arbitrary_types_allowed=True)

    @classmethod
    def from_model(
        cls,
        model: Transaction,
        classification: ClassificationPublicResponse | None,
    ) -> "UploadTransactionResponse":
        return cls(
            id=model.id,
            classifier_run_id=model.classifier_run_id,
            row_index=model.row_index,
            transaction_hash=model.transaction_hash,
            transaction_date=model.transaction_date,
            description_raw=model.description_raw,
            description_masked=model.description_masked,
            amount=model.amount,
            currency=model.currency,
            direction=model.direction,
            debit_credit_marker=model.debit_credit_marker,
            parser_confidence=float(model.parser_confidence),
            normalization_notes=list(model.normalization_notes),
            is_active=model.is_active,
            review_required=model.review_required,
            classification=classification,
        )


class UploadTransactionListResponse(BaseModel):
    items: list[UploadTransactionResponse]
    limit: int
    offset: int


class ReprocessResponse(BaseModel):
    upload_id: UUID
    job_id: UUID
    status: str
