from __future__ import annotations

from datetime import date
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request

from taxsense_nigeria.api.deps import (
    get_classification_service,
    require_internal_api_key,
    require_roles,
)
from taxsense_nigeria.api.schemas import (
    ClassificationAuditListResponse,
    ClassificationAuditResponse,
    ClassificationPublicResponse,
    ClassificationRequest,
)
from taxsense_nigeria.service.classification_service import ClassificationService


router = APIRouter(
    prefix="/internal",
    tags=["classifications"],
    dependencies=[Depends(require_internal_api_key)],
)


@router.post("/classifications", response_model=ClassificationPublicResponse)
async def create_classification(
    payload: ClassificationRequest,
    request: Request,
    _actor=Depends(require_roles("ingest")),
    service: ClassificationService = Depends(get_classification_service),
) -> ClassificationPublicResponse:
    run = await service.classify_and_persist(
        transaction=payload.to_transaction_input(),
        request_id=getattr(request.state, "request_id", None),
    )
    return ClassificationPublicResponse.from_model(run)


@router.get("/classifications/{run_id}", response_model=ClassificationAuditResponse)
async def get_classification_run(
    run_id: UUID,
    _actor=Depends(require_roles("read")),
    service: ClassificationService = Depends(get_classification_service),
) -> ClassificationAuditResponse:
    run = await service.get_run(run_id)
    return ClassificationAuditResponse.from_model(run)


@router.get("/classifications", response_model=ClassificationAuditListResponse)
async def list_classification_runs(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    direction: str | None = Query(default=None),
    classification_label: str | None = Query(default=None),
    requires_user_input: bool | None = Query(default=None),
    from_date: date | None = Query(default=None),
    to_date: date | None = Query(default=None),
    _actor=Depends(require_roles("read")),
    service: ClassificationService = Depends(get_classification_service),
) -> ClassificationAuditListResponse:
    runs = await service.list_runs(
        limit=limit,
        offset=offset,
        direction=direction,
        classification_label=classification_label,
        requires_user_input=requires_user_input,
        from_date=from_date,
        to_date=to_date,
    )
    return ClassificationAuditListResponse(
        items=[ClassificationAuditResponse.from_model(run) for run in runs],
        limit=limit,
        offset=offset,
    )
