from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from taxsense_nigeria.classifier.models import ClassificationLabel, ClassificationType, TaxTag


NOTE_MAX_LENGTH = 1000

_WHITESPACE_RE = re.compile(r"\s+")


ALLOWED_LABEL_TYPES: dict[ClassificationLabel, set[ClassificationType]] = {
    ClassificationLabel.INCOME: {ClassificationType.INCOME},
    ClassificationLabel.BUSINESS_EXPENSE: {ClassificationType.EXPENSE},
    ClassificationLabel.PERSONAL_EXPENSE: {ClassificationType.EXPENSE},
    ClassificationLabel.RENT: {ClassificationType.EXPENSE},
    ClassificationLabel.PROFESSIONAL_FEES: {ClassificationType.INCOME, ClassificationType.EXPENSE},
    ClassificationLabel.CONSULTANCY: {ClassificationType.INCOME, ClassificationType.EXPENSE},
    ClassificationLabel.TRANSPORT: {ClassificationType.EXPENSE},
    ClassificationLabel.UTILITIES: {ClassificationType.EXPENSE},
    ClassificationLabel.FOOD: {ClassificationType.EXPENSE},
    ClassificationLabel.ENTERTAINMENT: {ClassificationType.EXPENSE},
    ClassificationLabel.TRANSFER_INTERNAL: {ClassificationType.NEUTRAL},
    ClassificationLabel.LOAN: {ClassificationType.NEUTRAL},
    ClassificationLabel.OWNER_DRAWING: {ClassificationType.NEUTRAL},
    ClassificationLabel.OWNER_INJECTION: {ClassificationType.NEUTRAL},
    ClassificationLabel.SALARY: {ClassificationType.INCOME},
    ClassificationLabel.CAPITAL_GAIN: {ClassificationType.INCOME},
    ClassificationLabel.INVESTMENT: {ClassificationType.INCOME},
    ClassificationLabel.TAX_PAYMENT: {ClassificationType.EXPENSE},
    ClassificationLabel.VATABLE_SUPPLY: {ClassificationType.INCOME},
    ClassificationLabel.NON_TAXABLE: {ClassificationType.NEUTRAL},
}


ALLOWED_LABEL_TAX_TAGS: dict[ClassificationLabel, set[TaxTag]] = {
    ClassificationLabel.INCOME: {TaxTag.TAXABLE},
    ClassificationLabel.BUSINESS_EXPENSE: {TaxTag.TAXABLE},
    ClassificationLabel.PERSONAL_EXPENSE: {TaxTag.NON_TAXABLE},
    ClassificationLabel.RENT: {TaxTag.WITHHOLDING_TAX},
    ClassificationLabel.PROFESSIONAL_FEES: {TaxTag.WITHHOLDING_TAX},
    ClassificationLabel.CONSULTANCY: {TaxTag.WITHHOLDING_TAX},
    ClassificationLabel.TRANSPORT: {TaxTag.TAXABLE},
    ClassificationLabel.UTILITIES: {TaxTag.TAXABLE},
    ClassificationLabel.FOOD: {TaxTag.TAXABLE},
    ClassificationLabel.ENTERTAINMENT: {TaxTag.TAXABLE},
    ClassificationLabel.TRANSFER_INTERNAL: {TaxTag.NON_TAXABLE},
    ClassificationLabel.LOAN: {TaxTag.NON_TAXABLE},
    ClassificationLabel.OWNER_DRAWING: {TaxTag.NON_TAXABLE},
    ClassificationLabel.OWNER_INJECTION: {TaxTag.NON_TAXABLE},
    ClassificationLabel.SALARY: {TaxTag.TAXABLE},
    ClassificationLabel.CAPITAL_GAIN: {TaxTag.CAPITAL_GAIN},
    ClassificationLabel.INVESTMENT: {TaxTag.TAXABLE},
    ClassificationLabel.TAX_PAYMENT: {TaxTag.NON_TAXABLE},
    ClassificationLabel.VATABLE_SUPPLY: {TaxTag.VAT_APPLICABLE},
    ClassificationLabel.NON_TAXABLE: {TaxTag.NON_TAXABLE},
}


def collapse_whitespace(value: str) -> str:
    return _WHITESPACE_RE.sub(" ", value.strip())


def normalize_review_note(value: str | None) -> str | None:
    if value is None:
        return None
    normalized = collapse_whitespace(value)
    if not normalized:
        return None
    return normalized.lower()


def normalize_why_classified(value: str) -> str:
    return collapse_whitespace(value)


def build_effective_classification_hash(
    *,
    classification_label: ClassificationLabel | str,
    classification_type: ClassificationType | str,
    tax_tag: TaxTag | str,
    vat_flag: bool,
    wht_applicable: bool,
    why_classified: str,
) -> str:
    label_value = classification_label.value if isinstance(classification_label, ClassificationLabel) else str(classification_label)
    type_value = classification_type.value if isinstance(classification_type, ClassificationType) else str(classification_type)
    tax_tag_value = tax_tag.value if isinstance(tax_tag, TaxTag) else str(tax_tag)
    payload = {
        "classification_label": label_value,
        "classification_type": type_value,
        "tax_tag": tax_tag_value,
        "vat_flag": vat_flag,
        "wht_applicable": wht_applicable,
        "why_classified": normalize_why_classified(why_classified),
    }
    canonical_json = json.dumps(
        payload,
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical_json.encode("utf-8")).hexdigest()


def validate_override_combination(
    *,
    classification_label: ClassificationLabel,
    classification_type: ClassificationType,
    tax_tag: TaxTag,
    vat_flag: bool,
    wht_applicable: bool,
) -> None:
    if classification_label == ClassificationLabel.UNKNOWN:
        raise ValueError("UNKNOWN is not allowed for manual review overrides")

    allowed_types = ALLOWED_LABEL_TYPES.get(classification_label)
    if allowed_types is None or classification_type not in allowed_types:
        raise ValueError("classification_label and type combination is invalid")

    allowed_tax_tags = ALLOWED_LABEL_TAX_TAGS.get(classification_label)
    if allowed_tax_tags is None or tax_tag not in allowed_tax_tags:
        raise ValueError("classification_label and tax_tag combination is invalid")

    if tax_tag == TaxTag.VAT_APPLICABLE and (
        classification_label != ClassificationLabel.VATABLE_SUPPLY or not vat_flag
    ):
        raise ValueError("VAT_APPLICABLE requires VATABLE_SUPPLY with vat_flag=true")

    if wht_applicable and classification_label not in {
        ClassificationLabel.RENT,
        ClassificationLabel.PROFESSIONAL_FEES,
        ClassificationLabel.CONSULTANCY,
    }:
        raise ValueError("wht_applicable=true is only allowed for RENT, PROFESSIONAL_FEES, or CONSULTANCY")


def metric_payload(metric_name: str, **fields: Any) -> dict[str, Any]:
    return {"metric": metric_name, "value": 1, **fields}
