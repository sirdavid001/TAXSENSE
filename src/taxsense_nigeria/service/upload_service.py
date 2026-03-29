from __future__ import annotations

import hashlib
from dataclasses import dataclass
from uuid import UUID, uuid4

from fastapi import HTTPException, UploadFile, status

from taxsense_nigeria.api.logging import log_event
from taxsense_nigeria.api.schemas import ClassificationPublicResponse
from taxsense_nigeria.api.storage import StorageClient
from taxsense_nigeria.api.upload_schemas import (
    IngestionJobResponse,
    IngestionJobListResponse,
    ReprocessResponse,
    UploadCreateResponse,
    UploadDetailResponse,
    UploadListItemResponse,
    UploadListResponse,
    UploadTransactionListResponse,
    UploadTransactionResponse,
)
from taxsense_nigeria.config import Settings
from taxsense_nigeria.db.models import ClassifierRun, IngestionJob, JobStatus, SourceFormat, StatementUpload
from taxsense_nigeria.db.upload_repository import UploadRepository
from taxsense_nigeria.workers.queue import QueueClient


ALLOWED_EXTENSIONS = {".csv": SourceFormat.CSV.value, ".pdf": SourceFormat.PDF.value}
ALLOWED_CONTENT_TYPES = {
    "text/csv": SourceFormat.CSV.value,
    "application/vnd.ms-excel": SourceFormat.CSV.value,
    "application/pdf": SourceFormat.PDF.value,
}


@dataclass(slots=True)
class UploadCreationResult:
    upload: StatementUpload
    job: IngestionJob


class UploadService:
    def __init__(
        self,
        *,
        repository: UploadRepository,
        storage_client: StorageClient,
        queue_client: QueueClient,
        settings: Settings,
        classifier_version: str = "spec-v4",
    ) -> None:
        self.repository = repository
        self.storage_client = storage_client
        self.queue_client = queue_client
        self.settings = settings
        self.classifier_version = classifier_version

    async def create_upload(
        self,
        *,
        upload_file: UploadFile,
        source_format: str,
        statement_reference: str | None,
        account_hint: str | None,
        request_id: str | None = None,
    ) -> UploadCreateResponse:
        file_name = upload_file.filename or "upload"
        detected_by_extension = self._format_from_file_name(file_name)
        detected_by_mime = self._format_from_content_type(upload_file.content_type or "")
        if detected_by_extension is None and detected_by_mime is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"error": "unsupported_file_type", "message": "Unsupported file type"},
            )

        file_bytes = await upload_file.read()
        max_size_bytes = self.settings.max_upload_size_mb * 1024 * 1024
        if len(file_bytes) > max_size_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail={"error": "payload_too_large", "message": "Upload exceeds maximum allowed size"},
            )

        actual_source_format = source_format
        if source_format == SourceFormat.AUTO.value:
            actual_source_format = detected_by_extension or detected_by_mime or SourceFormat.AUTO.value

        file_hash = hashlib.sha256(file_bytes).hexdigest()
        duplicate = await self.repository.find_duplicate_upload(file_hash)
        upload_id = uuid4()
        job_id = uuid4()
        storage_key = f"raw/{upload_id}/{file_name}"
        await self.storage_client.upload_bytes(
            key=storage_key,
            data=file_bytes,
            content_type=upload_file.content_type or "application/octet-stream",
        )
        upload, job = await self.repository.create_upload_with_job(
            upload_id=upload_id,
            job_id=job_id,
            file_name=file_name,
            content_type=upload_file.content_type or "application/octet-stream",
            source_format=actual_source_format,
            storage_key=storage_key,
            file_size_bytes=len(file_bytes),
            sha256=file_hash,
            statement_reference=statement_reference,
            account_hint=account_hint,
            classifier_version=self.classifier_version,
            duplicate_of_upload_id=duplicate.id if duplicate else None,
        )
        await self.queue_client.enqueue_statement_ingest(
            upload_id=str(upload.id),
            job_id=str(job.id),
        )
        log_event(
            "taxsense.runtime",
            "upload.accepted",
            request_id=request_id,
            upload_id=str(upload.id),
            job_id=str(job.id),
            file_name=upload.file_name,
            source_format=upload.source_format,
        )
        return UploadCreateResponse(
            upload_id=upload.id,
            job_id=job.id,
            status=upload.status,
            file_name=upload.file_name,
            source_format=upload.source_format,
            is_possible_duplicate=upload.is_possible_duplicate,
            duplicate_of_upload_id=upload.duplicate_of_upload_id,
        )

    async def get_upload_detail(self, upload_id: UUID) -> UploadDetailResponse:
        upload = await self.repository.get_upload(upload_id)
        if upload is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"error": "upload_not_found", "message": "Upload not found"},
            )
        review_required_rows_count = await self.repository.count_review_required_rows(upload_id)
        return UploadDetailResponse.from_model(
            upload,
            review_required_rows_count=review_required_rows_count,
        )

    async def list_uploads(
        self,
        *,
        limit: int,
        offset: int,
        status: str | None,
    ) -> UploadListResponse:
        uploads = await self.repository.list_uploads(limit=limit, offset=offset, status=status)
        return UploadListResponse(
            items=[UploadListItemResponse.from_model(upload) for upload in uploads],
            limit=limit,
            offset=offset,
        )

    async def get_job_detail(self, job_id: UUID) -> IngestionJobResponse:
        job = await self.repository.get_job(job_id)
        if job is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"error": "job_not_found", "message": "Ingestion job not found"},
            )
        return IngestionJobResponse.from_model(job)

    async def list_jobs(
        self,
        *,
        limit: int,
        offset: int,
        status: str | None,
        upload_id: UUID | None,
    ) -> IngestionJobListResponse:
        jobs = await self.repository.list_jobs(
            limit=limit,
            offset=offset,
            status=status,
            upload_id=upload_id,
        )
        return IngestionJobListResponse(
            items=[IngestionJobResponse.from_model(job) for job in jobs],
            limit=limit,
            offset=offset,
        )

    async def list_transactions(
        self,
        *,
        upload_id: UUID,
        limit: int,
        offset: int,
        include_inactive: bool,
        debug_partial: bool,
        classification_label: str | None,
        requires_user_input: bool | None,
        date_from,
        date_to,
    ) -> UploadTransactionListResponse:
        latest_job = await self.repository.get_latest_job_for_upload(upload_id)
        if latest_job is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"error": "upload_not_found", "message": "Upload not found"},
            )
        if not debug_partial and latest_job.status not in {
            JobStatus.COMPLETED.value,
            JobStatus.COMPLETED_WITH_ERRORS.value,
        }:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "error": "partial_visibility_blocked",
                    "message": "Transactions are not available until the latest job reaches a terminal state",
                },
            )

        transactions = await self.repository.list_transactions(
            upload_id=upload_id,
            limit=limit,
            offset=offset,
            include_inactive=include_inactive or debug_partial,
            classification_label=classification_label,
            requires_user_input=requires_user_input,
            date_from=date_from,
            date_to=date_to,
        )
        items = []
        for transaction in transactions:
            classification = None
            if transaction.classifier_run_id is not None:
                classifier_run = await self.repository.get_classifier_run(transaction.classifier_run_id)
                if classifier_run is not None:
                    classification = ClassificationPublicResponse.from_model(classifier_run)
            items.append(UploadTransactionResponse.from_model(transaction, classification))
        return UploadTransactionListResponse(items=items, limit=limit, offset=offset)

    async def reprocess_upload(self, upload_id: UUID) -> ReprocessResponse:
        upload = await self.repository.get_upload(upload_id)
        if upload is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"error": "upload_not_found", "message": "Upload not found"},
            )
        job = await self.repository.create_reprocess_job(
            upload=upload,
            classifier_version=self.classifier_version,
        )
        await self.queue_client.enqueue_statement_ingest(upload_id=str(upload_id), job_id=str(job.id))
        return ReprocessResponse(upload_id=upload_id, job_id=job.id, status=job.status)

    def _format_from_file_name(self, file_name: str) -> str | None:
        lower_name = file_name.lower()
        for extension, format_value in ALLOWED_EXTENSIONS.items():
            if lower_name.endswith(extension):
                return format_value
        return None

    def _format_from_content_type(self, content_type: str) -> str | None:
        return ALLOWED_CONTENT_TYPES.get(content_type.lower())
