from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from taxsense_nigeria.classifier.models import TransactionInput
from taxsense_nigeria.service.masking import mask_sensitive_description
from taxsense_nigeria.service.parsers.base import ParsedRow


def _normalize_decimal(value: object) -> Decimal | None:
    if value is None:
        return None
    if isinstance(value, Decimal):
        if value.is_nan():
            return None
        return value.quantize(Decimal("0.01"))
    if isinstance(value, (int, float)):
        if isinstance(value, float) and math.isnan(value):
            return None
        return Decimal(str(value)).quantize(Decimal("0.01"))
    text_value = str(value).strip().replace(",", "")
    if not text_value or text_value.lower() in {"nan", "nat", "none"}:
        return None
    try:
        decimal_value = Decimal(text_value)
        if decimal_value.is_nan():
            return None
        return decimal_value.quantize(Decimal("0.01"))
    except InvalidOperation:
        return None


def _normalize_date(value: object) -> date | None:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if value is None:
        return None
    text_value = str(value).strip()
    if not text_value or text_value.lower() in {"nan", "nat", "none"}:
        return None
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(text_value, fmt).date()
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text_value).date()
    except ValueError:
        return None


def normalize_description_for_hash(description: str) -> str:
    return " ".join(description.strip().split())


def compute_transaction_hash(
    *,
    transaction_date: date,
    amount: Decimal,
    description_raw: str,
) -> str:
    normalized = f"{transaction_date.isoformat()}|{amount.quantize(Decimal('0.01'))}|{normalize_description_for_hash(description_raw)}"
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


@dataclass(slots=True)
class NormalizedTransactionRow:
    row_index: int
    transaction_date: date
    description_raw: str
    description_masked: str
    amount: Decimal
    currency: str
    direction: str
    debit_credit_marker: str | None
    parser_confidence: Decimal
    normalization_notes: list[str]
    transaction_hash: str

    def to_transaction_input(self) -> TransactionInput:
        return TransactionInput(
            description_masked=self.description_masked,
            amount=float(self.amount),
            direction=self.direction,
            currency=self.currency,
            date=self.transaction_date.isoformat(),
        )


@dataclass(slots=True)
class NormalizationOutcome:
    rows: list[NormalizedTransactionRow]
    failed_rows: int
    warnings: list[str]


def normalize_parsed_rows(
    parsed_rows: list[ParsedRow],
    *,
    currency: str,
) -> NormalizationOutcome:
    normalized_rows: list[NormalizedTransactionRow] = []
    warnings: list[str] = []
    failed_rows = 0

    for parsed_row in parsed_rows:
        transaction_date = _normalize_date(parsed_row.date_value)
        description = str(parsed_row.description or "").strip()
        debit = _normalize_decimal(parsed_row.debit)
        credit = _normalize_decimal(parsed_row.credit)
        amount = _normalize_decimal(parsed_row.amount)

        if transaction_date is None or not description:
            failed_rows += 1
            warnings.append(f"row {parsed_row.row_index} missing date or description")
            continue

        direction: str | None = None
        normalized_amount: Decimal | None = None
        marker = parsed_row.debit_credit_marker
        notes = list(parsed_row.notes)

        if debit is not None and credit is not None:
            failed_rows += 1
            warnings.append(f"row {parsed_row.row_index} has both debit and credit values")
            continue
        if debit is not None:
            direction = "OUTFLOW"
            normalized_amount = debit
            marker = marker or "DEBIT"
        elif credit is not None:
            direction = "INFLOW"
            normalized_amount = credit
            marker = marker or "CREDIT"
        elif amount is not None:
            if amount < 0:
                direction = "OUTFLOW"
                normalized_amount = abs(amount)
                marker = marker or "SIGNED"
            else:
                direction = "INFLOW"
                normalized_amount = amount
                marker = marker or "SIGNED"
        else:
            failed_rows += 1
            warnings.append(f"row {parsed_row.row_index} missing amount information")
            continue

        masked_description = mask_sensitive_description(description)
        parser_confidence = Decimal(str(parsed_row.parser_confidence)).quantize(Decimal("0.01"))
        transaction_hash = compute_transaction_hash(
            transaction_date=transaction_date,
            amount=normalized_amount,
            description_raw=description,
        )

        normalized_rows.append(
            NormalizedTransactionRow(
                row_index=parsed_row.row_index,
                transaction_date=transaction_date,
                description_raw=description,
                description_masked=masked_description,
                amount=normalized_amount,
                currency=currency,
                direction=direction,
                debit_credit_marker=marker,
                parser_confidence=parser_confidence,
                normalization_notes=notes,
                transaction_hash=transaction_hash,
            )
        )

    return NormalizationOutcome(rows=normalized_rows, failed_rows=failed_rows, warnings=warnings)
