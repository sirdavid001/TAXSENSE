from __future__ import annotations

from datetime import date
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request

from taxsense_nigeria.api.deps import (
    get_review_service,
    require_actor_id,
    require_internal_api_key,
    require_roles,
)
from taxsense_nigeria.api.review_schemas import (
    BulkTransactionReviewRequest,
    BulkTransactionReviewResponse,
    ReviewHistoryEventResponse,
    ReviewHistoryResponse,
    ReviewIssueListResponse,
    ReviewIssueResponse,
    ReviewMutationItemResponse,
    TransactionReviewRequest,
    TransactionReviewResponse,
)
from taxsense_nigeria.api.schemas import ClassificationPublicResponse
from taxsense_nigeria.service.review_service import ReviewOverridePayload, ReviewService


router = APIRouter(
    prefix="/internal",
    tags=["reviews"],
    dependencies=[Depends(require_internal_api_key)],
)


@router.get("/review-issues", response_model=ReviewIssueListResponse)
async def list_review_issues(
    actor_id: str = Depends(require_actor_id),
    _actor=Depends(require_roles("review")),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    upload_id: UUID | None = Query(default=None),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    service: ReviewService = Depends(get_review_service),
) -> ReviewIssueListResponse:
    rows = await service.list_review_issues(
        limit=limit,
        offset=offset,
        upload_id=upload_id,
        date_from=date_from,
        date_to=date_to,
    )
    return ReviewIssueListResponse(
        items=[
            ReviewIssueResponse(
                transaction_id=row.transaction.id,
                upload_id=row.transaction.upload_id,
                transaction_date=row.transaction.transaction_date,
                description_raw=row.transaction.description_raw,
                description_masked=row.transaction.description_masked,
                amount=row.transaction.amount,
                currency=row.transaction.currency,
                direction=row.transaction.direction,
                review_required=row.transaction.review_required,
                classification=ClassificationPublicResponse.from_model(row.classifier_run),
            )
            for row in rows
            if row.classifier_run is not None
        ],
        limit=limit,
        offset=offset,
    )


@router.get("/transactions/{transaction_id}/review-history", response_model=ReviewHistoryResponse)
async def get_review_history(
    transaction_id: UUID,
    actor_id: str = Depends(require_actor_id),
    _actor=Depends(require_roles("review")),
    service: ReviewService = Depends(get_review_service),
) -> ReviewHistoryResponse:
    rows = await service.get_review_history(transaction_id)
    return ReviewHistoryResponse(
        transaction_id=transaction_id,
        items=[
            ReviewHistoryEventResponse(
                id=row.event.id,
                prior_classifier_run_id=row.event.prior_classifier_run_id,
                resulting_classifier_run_id=row.event.resulting_classifier_run_id,
                action=row.event.action,
                actor_id=row.event.actor_id,
                note=row.event.note,
                review_group_id=row.event.review_group_id,
                request_id=row.event.request_id,
                resulting_classification=ClassificationPublicResponse.from_model(row.resulting_classifier_run),
                created_at=row.event.created_at,
            )
            for row in rows
        ],
    )


@router.post("/transactions/{transaction_id}/review", response_model=TransactionReviewResponse)
async def review_transaction(
    transaction_id: UUID,
    payload: TransactionReviewRequest,
    request: Request,
    actor_id: str = Depends(require_actor_id),
    _actor=Depends(require_roles("review")),
    service: ReviewService = Depends(get_review_service),
) -> TransactionReviewResponse:
    result = await service.review_transaction(
        transaction_id=transaction_id,
        action=payload.action.value,
        actor_id=actor_id,
        request_id=getattr(request.state, "request_id", None),
        note=payload.note,
        override=_to_service_override(payload),
    )
    item = result.items[0]
    return TransactionReviewResponse(
        request_id=result.request_id,
        idempotent=result.idempotent,
        item=ReviewMutationItemResponse(
            transaction_id=item.transaction.id,
            upload_id=item.transaction.upload_id,
            review_required=item.transaction.review_required,
            classifier_run_id=item.classifier_run.id,
            action=item.action,
            review_group_id=item.review_group_id,
            classification=ClassificationPublicResponse.from_model(item.classifier_run),
        ),
    )


@router.post("/transactions/reviews/bulk", response_model=BulkTransactionReviewResponse)
async def review_transactions_bulk(
    payload: BulkTransactionReviewRequest,
    request: Request,
    actor_id: str = Depends(require_actor_id),
    _actor=Depends(require_roles("review")),
    service: ReviewService = Depends(get_review_service),
) -> BulkTransactionReviewResponse:
    result = await service.review_transactions_bulk(
        transaction_ids=payload.transaction_ids,
        action=payload.action.value,
        actor_id=actor_id,
        request_id=getattr(request.state, "request_id", None),
        note=payload.note,
        override=_to_service_override(payload),
    )
    return BulkTransactionReviewResponse(
        request_id=result.request_id,
        idempotent=result.idempotent,
        review_group_id=result.review_group_id,
        items=[
            ReviewMutationItemResponse(
                transaction_id=item.transaction.id,
                upload_id=item.transaction.upload_id,
                review_required=item.transaction.review_required,
                classifier_run_id=item.classifier_run.id,
                action=item.action,
                review_group_id=item.review_group_id,
                classification=ClassificationPublicResponse.from_model(item.classifier_run),
            )
            for item in result.items
        ],
    )


def _to_service_override(
    payload: TransactionReviewRequest | BulkTransactionReviewRequest,
) -> ReviewOverridePayload | None:
    if payload.override is None:
        return None
    return ReviewOverridePayload(
        classification_label=payload.override.classification_label,
        classification_type=payload.override.type,
        tax_tag=payload.override.tax_tag,
        vat_flag=payload.override.vat_flag,
        wht_applicable=payload.override.wht_applicable,
        why_classified=payload.override.why_classified,
    )
