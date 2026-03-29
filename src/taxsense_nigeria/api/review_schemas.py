from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator, field_validator

from taxsense_nigeria.api.schemas import ClassificationPublicResponse
from taxsense_nigeria.classifier.models import ClassificationLabel, ClassificationType, TaxTag
from taxsense_nigeria.db.models import ReviewAction


class ReviewOverrideRequest(BaseModel):
    classification_label: ClassificationLabel
    type: ClassificationType
    tax_tag: TaxTag
    vat_flag: bool
    wht_applicable: bool
    why_classified: str = Field(min_length=1, max_length=4000)

    @field_validator("why_classified")
    @classmethod
    def validate_why_classified(cls, value: str) -> str:
        normalized = " ".join(value.strip().split())
        if not normalized:
            raise ValueError("why_classified must not be empty")
        return normalized


class TransactionReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: ReviewAction
    note: str | None = Field(default=None, max_length=1000)
    override: ReviewOverrideRequest | None = None

    @model_validator(mode="after")
    def validate_payload(self) -> "TransactionReviewRequest":
        if self.action == ReviewAction.OVERRIDE:
            if self.override is None:
                raise ValueError("override is required for OVERRIDE actions")
            if self.note is None or not self.note.strip():
                raise ValueError("note is required for OVERRIDE actions")
        if self.action == ReviewAction.APPROVE_AS_IS and self.override is not None:
            raise ValueError("override is not allowed for APPROVE_AS_IS")
        return self


class BulkTransactionReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    transaction_ids: list[UUID]
    action: ReviewAction
    note: str | None = Field(default=None, max_length=1000)
    override: ReviewOverrideRequest | None = None

    @model_validator(mode="after")
    def validate_payload(self) -> "BulkTransactionReviewRequest":
        if self.action == ReviewAction.OVERRIDE:
            if self.override is None:
                raise ValueError("override is required for OVERRIDE actions")
            if self.note is None or not self.note.strip():
                raise ValueError("note is required for OVERRIDE actions")
        if self.action == ReviewAction.APPROVE_AS_IS and self.override is not None:
            raise ValueError("override is not allowed for APPROVE_AS_IS")
        return self


class ReviewIssueResponse(BaseModel):
    transaction_id: UUID
    upload_id: UUID
    transaction_date: date
    description_raw: str
    description_masked: str
    amount: Decimal
    currency: str
    direction: str
    review_required: bool
    classification: ClassificationPublicResponse


class ReviewIssueListResponse(BaseModel):
    items: list[ReviewIssueResponse]
    limit: int
    offset: int


class ReviewHistoryEventResponse(BaseModel):
    id: UUID
    prior_classifier_run_id: UUID
    resulting_classifier_run_id: UUID
    action: str
    actor_id: str
    note: str | None
    review_group_id: UUID | None
    request_id: str | None
    resulting_classification: ClassificationPublicResponse
    created_at: datetime


class ReviewHistoryResponse(BaseModel):
    transaction_id: UUID
    items: list[ReviewHistoryEventResponse]


class ReviewMutationItemResponse(BaseModel):
    transaction_id: UUID
    upload_id: UUID
    review_required: bool
    classifier_run_id: UUID
    action: str
    review_group_id: UUID | None
    classification: ClassificationPublicResponse


class TransactionReviewResponse(BaseModel):
    request_id: str | None
    idempotent: bool
    item: ReviewMutationItemResponse


class BulkTransactionReviewResponse(BaseModel):
    request_id: str | None
    idempotent: bool
    review_group_id: UUID | None
    items: list[ReviewMutationItemResponse]
