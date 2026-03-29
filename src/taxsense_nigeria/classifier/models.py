from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
from typing import Any


class Direction(StrEnum):
    INFLOW = "INFLOW"
    OUTFLOW = "OUTFLOW"


class MerchantPatternHint(StrEnum):
    PERSONAL = "PERSONAL"
    BUSINESS = "BUSINESS"


class ClassificationLabel(StrEnum):
    INCOME = "INCOME"
    BUSINESS_EXPENSE = "BUSINESS_EXPENSE"
    PERSONAL_EXPENSE = "PERSONAL_EXPENSE"
    RENT = "RENT"
    PROFESSIONAL_FEES = "PROFESSIONAL_FEES"
    CONSULTANCY = "CONSULTANCY"
    TRANSPORT = "TRANSPORT"
    UTILITIES = "UTILITIES"
    FOOD = "FOOD"
    ENTERTAINMENT = "ENTERTAINMENT"
    TRANSFER_INTERNAL = "TRANSFER_INTERNAL"
    LOAN = "LOAN"
    OWNER_DRAWING = "OWNER_DRAWING"
    OWNER_INJECTION = "OWNER_INJECTION"
    SALARY = "SALARY"
    CAPITAL_GAIN = "CAPITAL_GAIN"
    INVESTMENT = "INVESTMENT"
    TAX_PAYMENT = "TAX_PAYMENT"
    VATABLE_SUPPLY = "VATABLE_SUPPLY"
    NON_TAXABLE = "NON_TAXABLE"
    UNKNOWN = "UNKNOWN"


class ClassificationType(StrEnum):
    INCOME = "INCOME"
    EXPENSE = "EXPENSE"
    NEUTRAL = "NEUTRAL"


class TaxTag(StrEnum):
    TAXABLE = "TAXABLE"
    NON_TAXABLE = "NON_TAXABLE"
    WITHHOLDING_TAX = "WITHHOLDING_TAX"
    VAT_APPLICABLE = "VAT_APPLICABLE"
    CAPITAL_GAIN = "CAPITAL_GAIN"
    UNKNOWN = "UNKNOWN"


class ClassificationOrigin(StrEnum):
    AUTO = "AUTO"
    MANUAL = "MANUAL"


@dataclass(slots=True)
class TransactionInput:
    description_masked: str
    amount: float
    direction: Direction
    currency: str
    date: str
    self_transfer_hint: bool | None = None
    business_context_hint: bool | None = None
    merchant_pattern_hint: MerchantPatternHint | None = None

    def __post_init__(self) -> None:
        if isinstance(self.direction, str):
            self.direction = Direction(self.direction)
        if isinstance(self.merchant_pattern_hint, str):
            self.merchant_pattern_hint = MerchantPatternHint(self.merchant_pattern_hint)

    def normalized_currency(self) -> str:
        return self.currency.upper().strip()

    def normalized_description(self) -> str:
        return " ".join(self.description_masked.lower().strip().split())


@dataclass(slots=True)
class ClassificationResult:
    classification_label: ClassificationLabel
    type: ClassificationType
    tax_tag: TaxTag
    vat_flag: bool
    wht_applicable: bool
    confidence: float
    why_classified: str
    requires_user_input: bool

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["confidence"] = round(self.confidence, 2)
        return data


@dataclass(slots=True)
class PipelineClassificationRecord:
    transaction: TransactionInput
    result: ClassificationResult
    decision_trace: list[str] = field(default_factory=list)
    classifier_version: str = "spec-v4"
    prompt_version: str = "spec-v4"
    classified_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def public_result(self) -> ClassificationResult:
        return self.result

    def to_internal_dict(self) -> dict[str, Any]:
        payload = {
            "transaction": asdict(self.transaction),
            "result": self.result.to_dict(),
            "decision_trace": list(self.decision_trace),
            "classifier_version": self.classifier_version,
            "prompt_version": self.prompt_version,
            "classified_at": self.classified_at.isoformat(),
        }
        return payload
