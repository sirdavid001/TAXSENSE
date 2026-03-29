from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from taxsense_nigeria.classifier.models import (
    ClassificationLabel,
    ClassificationOrigin,
    ClassificationResult,
    ClassificationType,
    Direction,
    MerchantPatternHint,
    TaxTag,
    TransactionInput,
)
from taxsense_nigeria.db.models import ClassifierRun


class ClassificationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    description_masked: str = Field(min_length=1)
    amount: Decimal
    direction: Direction
    currency: str = Field(min_length=1, max_length=8)
    date: date
    self_transfer_hint: bool | None = None
    business_context_hint: bool | None = None
    merchant_pattern_hint: MerchantPatternHint | None = None

    @field_validator("description_masked")
    @classmethod
    def validate_description(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("description_masked must not be empty")
        return normalized

    @field_validator("currency")
    @classmethod
    def normalize_currency(cls, value: str) -> str:
        normalized = value.strip().upper()
        if not normalized:
            raise ValueError("currency must not be empty")
        return normalized

    def to_transaction_input(self) -> TransactionInput:
        return TransactionInput(
            description_masked=self.description_masked,
            amount=float(self.amount),
            direction=self.direction,
            currency=self.currency,
            date=self.date.isoformat(),
            self_transfer_hint=self.self_transfer_hint,
            business_context_hint=self.business_context_hint,
            merchant_pattern_hint=self.merchant_pattern_hint,
        )


class ClassificationPublicResponse(BaseModel):
    classification_origin: ClassificationOrigin
    classification_label: ClassificationLabel
    type: ClassificationType
    tax_tag: TaxTag
    vat_flag: bool
    wht_applicable: bool
    confidence: float
    why_classified: str
    requires_user_input: bool

    @classmethod
    def from_result(cls, result: ClassificationResult) -> "ClassificationPublicResponse":
        return cls(classification_origin=ClassificationOrigin.AUTO, **result.to_dict())

    @classmethod
    def from_model(cls, model: ClassifierRun) -> "ClassificationPublicResponse":
        return cls(
            classification_origin=ClassificationOrigin(getattr(model, "origin", ClassificationOrigin.AUTO.value)),
            classification_label=ClassificationLabel(model.classification_label),
            type=ClassificationType(model.classification_type),
            tax_tag=TaxTag(model.tax_tag),
            vat_flag=model.vat_flag,
            wht_applicable=model.wht_applicable,
            confidence=float(model.confidence),
            why_classified=model.why_classified,
            requires_user_input=model.requires_user_input,
        )


class StoredTransactionPayload(BaseModel):
    description_masked: str
    amount: float
    direction: Direction
    currency: str
    date: date
    self_transfer_hint: bool | None = None
    business_context_hint: bool | None = None
    merchant_pattern_hint: MerchantPatternHint | None = None

    @classmethod
    def from_model(cls, model: ClassifierRun) -> "StoredTransactionPayload":
        return cls(
            description_masked=model.description_masked,
            amount=float(model.amount),
            direction=Direction(model.direction),
            currency=model.currency,
            date=model.transaction_date,
            self_transfer_hint=model.self_transfer_hint,
            business_context_hint=model.business_context_hint,
            merchant_pattern_hint=MerchantPatternHint(model.merchant_pattern_hint)
            if model.merchant_pattern_hint
            else None,
        )


class ClassificationAuditResponse(BaseModel):
    id: UUID
    request_payload: StoredTransactionPayload
    public_result: ClassificationPublicResponse
    decision_trace: list[str]
    classifier_version: str
    prompt_version: str
    classified_at: datetime
    created_at: datetime

    @classmethod
    def from_model(cls, model: ClassifierRun) -> "ClassificationAuditResponse":
        return cls(
            id=model.id,
            request_payload=StoredTransactionPayload.from_model(model),
            public_result=ClassificationPublicResponse.from_model(model),
            decision_trace=list(model.decision_trace),
            classifier_version=model.classifier_version,
            prompt_version=model.prompt_version,
            classified_at=model.classified_at,
            created_at=model.created_at,
        )


class ClassificationAuditListResponse(BaseModel):
    items: list[ClassificationAuditResponse]
    limit: int
    offset: int


class HealthResponse(BaseModel):
    status: str


class DependencyErrorResponse(BaseModel):
    code: str
    message: str


class DependencyCheckResponse(BaseModel):
    status: str
    error: DependencyErrorResponse | None = None


class ReadinessChecksResponse(BaseModel):
    database: DependencyCheckResponse
    redis: DependencyCheckResponse
    storage: DependencyCheckResponse


class ReadinessResponse(BaseModel):
    status: str
    checks: ReadinessChecksResponse


class ErrorResponse(BaseModel):
    error: str
    message: str
