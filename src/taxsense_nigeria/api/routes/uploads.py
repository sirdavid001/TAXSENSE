from __future__ import annotations

from datetime import date
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile

from taxsense_nigeria.api.deps import get_upload_service, require_internal_api_key, require_roles
from taxsense_nigeria.api.upload_schemas import (
    IngestionJobResponse,
    IngestionJobListResponse,
    ReprocessResponse,
    UploadCreateResponse,
    UploadDetailResponse,
    UploadListResponse,
    UploadSourceFormat,
    UploadTransactionListResponse,
)
from taxsense_nigeria.service.upload_service import UploadService


router = APIRouter(
    prefix="/internal",
    tags=["uploads"],
    dependencies=[Depends(require_internal_api_key)],
)


@router.post("/uploads", response_model=UploadCreateResponse)
async def create_upload(
    request: Request,
    file: UploadFile = File(...),
    source_format: UploadSourceFormat = Form(default=UploadSourceFormat.AUTO),
    statement_reference: str | None = Form(default=None),
    account_hint: str | None = Form(default=None),
    _actor=Depends(require_roles("ingest")),
    service: UploadService = Depends(get_upload_service),
) -> UploadCreateResponse:
    return await service.create_upload(
        upload_file=file,
        source_format=source_format.value,
        statement_reference=statement_reference,
        account_hint=account_hint,
        request_id=getattr(request.state, "request_id", None),
    )


@router.get("/uploads", response_model=UploadListResponse)
async def list_uploads(
    limit: int = Query(default=20, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    status: str | None = Query(default=None),
    _actor=Depends(require_roles("read")),
    service: UploadService = Depends(get_upload_service),
) -> UploadListResponse:
    return await service.list_uploads(limit=limit, offset=offset, status=status)


@router.get("/uploads/{upload_id}", response_model=UploadDetailResponse)
async def get_upload(
    upload_id: UUID,
    _actor=Depends(require_roles("read")),
    service: UploadService = Depends(get_upload_service),
) -> UploadDetailResponse:
    return await service.get_upload_detail(upload_id)


@router.get("/jobs", response_model=IngestionJobListResponse)
async def list_jobs(
    limit: int = Query(default=20, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    status: str | None = Query(default=None),
    upload_id: UUID | None = Query(default=None),
    _actor=Depends(require_roles("read")),
    service: UploadService = Depends(get_upload_service),
) -> IngestionJobListResponse:
    return await service.list_jobs(limit=limit, offset=offset, status=status, upload_id=upload_id)


@router.get("/jobs/{job_id}", response_model=IngestionJobResponse)
async def get_job(
    job_id: UUID,
    _actor=Depends(require_roles("read")),
    service: UploadService = Depends(get_upload_service),
) -> IngestionJobResponse:
    return await service.get_job_detail(job_id)


@router.get("/uploads/{upload_id}/transactions", response_model=UploadTransactionListResponse)
async def list_upload_transactions(
    upload_id: UUID,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    classification_label: str | None = Query(default=None),
    requires_user_input: bool | None = Query(default=None),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    include_inactive: bool = Query(default=False),
    debug_partial: bool = Query(default=False),
    _actor=Depends(require_roles("read")),
    service: UploadService = Depends(get_upload_service),
) -> UploadTransactionListResponse:
    return await service.list_transactions(
        upload_id=upload_id,
        limit=limit,
        offset=offset,
        include_inactive=include_inactive,
        debug_partial=debug_partial,
        classification_label=classification_label,
        requires_user_input=requires_user_input,
        date_from=date_from,
        date_to=date_to,
    )


@router.post("/uploads/{upload_id}/reprocess", response_model=ReprocessResponse)
async def reprocess_upload(
    upload_id: UUID,
    _actor=Depends(require_roles("ingest")),
    service: UploadService = Depends(get_upload_service),
) -> ReprocessResponse:
    return await service.reprocess_upload(upload_id)
