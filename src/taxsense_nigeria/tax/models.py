from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from uuid import UUID


@dataclass(slots=True)
class CanonicalTransaction:
    transaction_id: UUID
    upload_id: UUID
    transaction_hash: str
    transaction_date: date
    description_raw: str
    amount: Decimal
    currency: str
    direction: str
    classification_label: str
    classification_type: str
    tax_tag: str
    vat_flag: bool
    wht_applicable: bool
    requires_user_input: bool

    def identity_key(self) -> tuple[str, date, Decimal, str]:
        return (
            self.transaction_hash,
            self.transaction_date,
            self.amount,
            self.description_raw,
        )


@dataclass(slots=True)
class DuplicateExclusion:
    kept_transaction_id: UUID
    excluded_transaction_id: UUID
    transaction_hash: str
    reason: str

    def to_dict(self) -> dict[str, str]:
        return {
            "kept_transaction_id": str(self.kept_transaction_id),
            "excluded_transaction_id": str(self.excluded_transaction_id),
            "transaction_hash": self.transaction_hash,
            "reason": self.reason,
        }


@dataclass(slots=True)
class MissingInput:
    code: str
    message: str
    transaction_ids: list[UUID] | None = None

    def to_dict(self) -> dict:
        payload = {"code": self.code, "message": self.message}
        if self.transaction_ids:
            payload["transaction_ids"] = [str(transaction_id) for transaction_id in self.transaction_ids]
        return payload


@dataclass(slots=True)
class PolicyTotals:
    total_income: Decimal | None = None
    allowable_expenses: Decimal | None = None
    disallowable_expenses: Decimal | None = None
    net_profit: Decimal | None = None
    pit_payable: Decimal | None = None
    cit_payable: Decimal | None = None
    vat_payable: Decimal | None = None
    cgt_payable: Decimal | None = None
    wht_credit: Decimal | None = None
    total_tax_payable: Decimal | None = None


@dataclass(slots=True)
class PolicyReportItem:
    transaction_id: UUID | None
    source_type: str
    effect_type: str
    included_amount: Decimal
    tax_component: str | None
    explanation: str


@dataclass(slots=True)
class PolicyComputationResult:
    status: str
    totals: PolicyTotals
    missing_inputs: list[MissingInput] = field(default_factory=list)
    breakdown: dict = field(default_factory=dict)
    explanation_markdown: str = ""
    report_items: list[PolicyReportItem] = field(default_factory=list)
