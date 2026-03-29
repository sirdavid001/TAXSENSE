from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable

from .models import (
    ClassificationLabel,
    ClassificationResult,
    ClassificationType,
    Direction,
    MerchantPatternHint,
    PipelineClassificationRecord,
    TaxTag,
    TransactionInput,
)


PRIORITY_ORDER: dict[ClassificationLabel, int] = {
    ClassificationLabel.RENT: 0,
    ClassificationLabel.PROFESSIONAL_FEES: 1,
    ClassificationLabel.CONSULTANCY: 2,
    ClassificationLabel.SALARY: 3,
    ClassificationLabel.VATABLE_SUPPLY: 4,
    ClassificationLabel.TRANSPORT: 5,
    ClassificationLabel.UTILITIES: 6,
    ClassificationLabel.TAX_PAYMENT: 7,
    ClassificationLabel.LOAN: 8,
    ClassificationLabel.OWNER_INJECTION: 9,
    ClassificationLabel.OWNER_DRAWING: 10,
    ClassificationLabel.BUSINESS_EXPENSE: 11,
    ClassificationLabel.PERSONAL_EXPENSE: 12,
    ClassificationLabel.INCOME: 13,
    ClassificationLabel.UNKNOWN: 14,
}

GENERIC_ONLY_TERMS = {"payment", "transfer", "credit", "debit"}
MEANINGLESS_TERMS = {"", "credit", "debit", "payment", "transfer", "pos"}

CONSUMER_KEYWORDS = {
    "pos",
    "shoprite",
    "spar",
    "supermarket",
    "grocery",
    "restaurant",
    "eatery",
    "kfc",
    "dominos",
    "mall",
    "cinema",
}

BUSINESS_KEYWORDS = {
    "office",
    "supplier",
    "vendor",
    "inventory",
    "software",
    "subscription",
    "stationery",
    "hosting",
    "domain",
    "marketing",
    "advert",
    "advertising",
    "printing",
    "maintenance",
    "repair",
}

GOODS_SERVICE_KEYWORDS = {
    "service",
    "services",
    "sale",
    "sales",
    "subscription",
    "internet",
    "data",
    "software",
    "design",
    "legal",
    "consult",
    "consultancy",
    "advisory",
    "delivery",
    "logistics",
    "rent",
    "lease",
}

VATABLE_STRONG_TERMS = {
    "sale",
    "sales",
    "service",
    "services",
    "invoice",
    "subscription",
    "consultancy",
    "consulting",
    "design",
    "development",
    "software",
}


@dataclass(frozen=True, slots=True)
class Candidate:
    label: ClassificationLabel
    strength: str
    base_confidence: float
    why: str
    source: str


def classify_transaction(transaction: TransactionInput) -> ClassificationResult:
    return classify_transaction_with_audit(transaction).public_result()


def classify_transaction_with_audit(
    transaction: TransactionInput,
) -> PipelineClassificationRecord:
    description = transaction.normalized_description()
    trace: list[str] = []

    if transaction.normalized_currency() != "NGN":
        trace.append("input: non_ngn_currency")

    if _is_meaningless_description(description):
        trace.append("layer_0: meaningless_description")
        result = _unknown_result(
            direction=transaction.direction,
            why="Description too vague to classify",
            trace=trace,
        )
        return PipelineClassificationRecord(
            transaction=transaction,
            result=result,
            decision_trace=trace,
        )

    override = _apply_hard_overrides(transaction, description, trace)
    if override is not None:
        result = _build_result(
            transaction=transaction,
            label=override.label,
            type_hint=_default_type_for_label(transaction.direction, override.label),
            base_confidence=override.base_confidence,
            why=override.why,
            description=description,
            requires_user_input=override.label == ClassificationLabel.LOAN,
            trace=trace,
            ambiguity_penalty=0.0,
            competing_candidates=[],
        )
        trace.append(f"final: {override.label.value} selected")
        return PipelineClassificationRecord(
            transaction=transaction,
            result=result,
            decision_trace=trace,
        )

    base_type = _default_type_for_direction(transaction.direction)
    trace.append(
        f"layer_2: direction={transaction.direction.value} default type={base_type.value}"
    )

    if (
        transaction.direction == Direction.INFLOW
        and transaction.self_transfer_hint is not True
        and _looks_like_unverified_internal_transfer(description)
    ):
        trace.append("layer_2b: suspected_internal_transfer_without_hint")
        result = _unknown_result(
            direction=transaction.direction,
            why="Possible internal transfer needs upstream confirmation",
            trace=trace,
        )
        trace.append("final: UNKNOWN selected")
        return PipelineClassificationRecord(
            transaction=transaction,
            result=result,
            decision_trace=trace,
        )

    candidates = _collect_candidates(transaction, description, trace)
    selected, competing = _select_candidate(candidates, transaction, trace)

    if selected is None:
        result = _fallback_result(transaction, description, trace)
        trace.append(f"final: {result.classification_label.value} selected")
        return PipelineClassificationRecord(
            transaction=transaction,
            result=result,
            decision_trace=trace,
        )

    ambiguity_penalty = _ambiguity_penalty(candidates, trace)
    requires_user_input = _requires_user_input(selected, competing)
    if requires_user_input and competing:
        trace.append("ambiguity: requires_user_input=true")

    result = _build_result(
        transaction=transaction,
        label=selected.label,
        type_hint=_default_type_for_label(transaction.direction, selected.label),
        base_confidence=selected.base_confidence,
        why=selected.why,
        description=description,
        requires_user_input=requires_user_input or selected.label == ClassificationLabel.CAPITAL_GAIN,
        trace=trace,
        ambiguity_penalty=ambiguity_penalty,
        competing_candidates=competing,
    )
    trace.append(f"final: {result.classification_label.value} selected")
    return PipelineClassificationRecord(
        transaction=transaction,
        result=result,
        decision_trace=trace,
    )


def _is_meaningless_description(description: str) -> bool:
    if not description:
        return True
    cleaned = re.sub(r"[^a-z ]+", " ", description)
    tokens = [token for token in cleaned.split() if token]
    if not tokens:
        return True
    return set(tokens).issubset(MEANINGLESS_TERMS)


def _apply_hard_overrides(
    transaction: TransactionInput,
    description: str,
    trace: list[str],
) -> Candidate | None:
    if transaction.self_transfer_hint is True:
        trace.append("layer_1: self_transfer_hint=true")
        return Candidate(
            label=ClassificationLabel.TRANSFER_INTERNAL,
            strength="strong",
            base_confidence=0.98,
            why="Internal transfer confirmed by upstream hint",
            source="layer_1",
        )

    trace.append(f"layer_1: self_transfer_hint={transaction.self_transfer_hint}")

    if _contains_any(description, {"loan", "borrow", "repay", "repayment"}):
        trace.append("layer_1: matched LOAN keyword")
        return Candidate(
            label=ClassificationLabel.LOAN,
            strength="strong",
            base_confidence=0.97,
            why="Loan wording indicates non-taxable financing movement",
            source="layer_1",
        )

    if _contains_any(
        description,
        {"owner injection", "capital introduced", "capital contribution", "owner funding"},
    ):
        trace.append("layer_1: matched OWNER_INJECTION keyword")
        return Candidate(
            label=ClassificationLabel.OWNER_INJECTION,
            strength="strong",
            base_confidence=0.97,
            why="Owner capital introduction is non-taxable",
            source="layer_1",
        )

    if _contains_any(
        description,
        {"owner draw", "drawings", "owner withdrawal", "personal withdrawal"},
    ):
        trace.append("layer_1: matched OWNER_DRAWING keyword")
        return Candidate(
            label=ClassificationLabel.OWNER_DRAWING,
            strength="strong",
            base_confidence=0.97,
            why="Owner withdrawal is not a deductible expense",
            source="layer_1",
        )

    if _contains_any(
        description,
        {"firs", "irs", "tax", "vat remittance", "wht remittance", "paye"},
    ):
        trace.append("layer_1: matched TAX_PAYMENT keyword")
        return Candidate(
            label=ClassificationLabel.TAX_PAYMENT,
            strength="strong",
            base_confidence=0.98,
            why="Tax remittance wording indicates statutory payment",
            source="layer_1",
        )

    trace.append("layer_1: no override")
    return None


def _collect_candidates(
    transaction: TransactionInput,
    description: str,
    trace: list[str],
) -> list[Candidate]:
    candidates: list[Candidate] = []

    strong_candidates = [
        _match_rent(description, transaction.direction),
        _match_professional_fees(description),
        _match_consultancy(description),
        _match_salary(description, transaction.direction),
        _match_transport(description),
        _match_utilities(description),
        _match_capital_gain(description),
    ]

    for candidate in strong_candidates:
        if candidate is not None:
            candidates.append(candidate)

    if candidates:
        trace.append("layer_3: matched high_certainty label")
    else:
        trace.append("layer_3: no strong label")

    vatable_candidate = _match_vatable_supply(transaction, description, trace)
    if vatable_candidate is not None:
        candidates.append(vatable_candidate)

    heuristic_candidates = _heuristic_candidates(transaction, description, trace, candidates)
    candidates.extend(heuristic_candidates)

    return _deduplicate_candidates(candidates)


def _match_rent(description: str, direction: Direction) -> Candidate | None:
    if direction != Direction.OUTFLOW:
        return None
    if _contains_any(description, {"rent", "lease", "landlord", "accommodation"}):
        return Candidate(
            label=ClassificationLabel.RENT,
            strength="strong",
            base_confidence=0.97,
            why="Rent wording clearly indicates rental expense",
            source="layer_3",
        )
    return None


def _match_professional_fees(description: str) -> Candidate | None:
    if _contains_any(description, {"legal", "service fee", "design", "dev", "freelance"}):
        return Candidate(
            label=ClassificationLabel.PROFESSIONAL_FEES,
            strength="strong",
            base_confidence=0.92,
            why="Professional service wording supports fee classification",
            source="layer_3",
        )
    return None


def _match_consultancy(description: str) -> Candidate | None:
    if _contains_any(description, {"consult", "consultancy", "advisory"}):
        return Candidate(
            label=ClassificationLabel.CONSULTANCY,
            strength="strong",
            base_confidence=0.91,
            why="Consultancy wording indicates professional services",
            source="layer_3",
        )
    return None


def _match_salary(description: str, direction: Direction) -> Candidate | None:
    if direction != Direction.INFLOW:
        return None
    if _contains_any(description, {"salary", "wages"}):
        return Candidate(
            label=ClassificationLabel.SALARY,
            strength="strong",
            base_confidence=0.96,
            why="Salary wording clearly indicates employment income",
            source="layer_3",
        )
    return None


def _match_transport(description: str) -> Candidate | None:
    if _contains_any(description, {"uber", "bolt", "fuel", "logistics", "transport"}):
        return Candidate(
            label=ClassificationLabel.TRANSPORT,
            strength="medium",
            base_confidence=0.82,
            why="Transport-related wording supports transport category",
            source="layer_3",
        )
    return None


def _match_utilities(description: str) -> Candidate | None:
    if _contains_any(description, {"electricity", "phcn", "internet", "data", "airtime"}):
        return Candidate(
            label=ClassificationLabel.UTILITIES,
            strength="medium",
            base_confidence=0.84,
            why="Utility wording clearly indicates recurring utility spend",
            source="layer_3",
        )
    return None


def _match_capital_gain(description: str) -> Candidate | None:
    if _contains_any(
        description,
        {"crypto sell", "stock sale", "asset disposal", "investment return"},
    ):
        return Candidate(
            label=ClassificationLabel.CAPITAL_GAIN,
            strength="strong",
            base_confidence=0.83,
            why="Disposal wording suggests possible capital gain proceeds",
            source="layer_3",
        )
    return None


def _match_vatable_supply(
    transaction: TransactionInput,
    description: str,
    trace: list[str],
) -> Candidate | None:
    if transaction.direction != Direction.INFLOW:
        trace.append("layer_4: vatable_supply skipped non-inflow")
        return None

    has_explicit_service = _contains_any(description, VATABLE_STRONG_TERMS)
    generic_only = _contains_any(description, GENERIC_ONLY_TERMS) and not has_explicit_service

    if generic_only and transaction.business_context_hint is not True:
        trace.append("layer_4: vatable_supply gate blocked generic payment wording")
        return None

    if has_explicit_service and (
        transaction.business_context_hint is True or _contains_any(description, VATABLE_STRONG_TERMS)
    ):
        trace.append("layer_4: vatable_supply gate passed explicit service wording")
        return Candidate(
            label=ClassificationLabel.VATABLE_SUPPLY,
            strength="strong",
            base_confidence=0.9,
            why="Explicit sales or service wording supports taxable supply",
            source="layer_4",
        )

    trace.append("layer_4: vatable_supply gate skipped")
    return None


def _heuristic_candidates(
    transaction: TransactionInput,
    description: str,
    trace: list[str],
    current_candidates: list[Candidate],
) -> list[Candidate]:
    labels = {candidate.label for candidate in current_candidates}
    results: list[Candidate] = []

    if transaction.direction == Direction.OUTFLOW:
        if transaction.merchant_pattern_hint == MerchantPatternHint.PERSONAL or _contains_any(
            description,
            CONSUMER_KEYWORDS,
        ):
            trace.append("merchant_heuristic: consumer pattern matched")
            results.append(
                Candidate(
                    label=ClassificationLabel.PERSONAL_EXPENSE,
                    strength="medium",
                    base_confidence=0.68,
                    why="Consumer merchant pattern indicates personal spending",
                    source="layer_5",
                )
            )
        elif (
            transaction.business_context_hint is True
            or transaction.merchant_pattern_hint == MerchantPatternHint.BUSINESS
            or _contains_any(description, BUSINESS_KEYWORDS)
        ):
            trace.append("layer_5: matched business expense heuristic")
            results.append(
                Candidate(
                    label=ClassificationLabel.BUSINESS_EXPENSE,
                    strength="medium",
                    base_confidence=0.74,
                    why="Business-purpose wording supports deductible business spend",
                    source="layer_5",
                )
            )
        else:
            trace.append("layer_5: no heuristic resolution")

    elif (
        transaction.direction == Direction.INFLOW
        and ClassificationLabel.CAPITAL_GAIN not in labels
        and ClassificationLabel.SALARY not in labels
        and ClassificationLabel.CONSULTANCY not in labels
        and ClassificationLabel.PROFESSIONAL_FEES not in labels
        and ClassificationLabel.VATABLE_SUPPLY not in labels
    ):
        if _contains_any(description, {"client", "received", "payment", "deposit", "credit"}):
            trace.append("layer_5: default inflow to INCOME")
            results.append(
                Candidate(
                    label=ClassificationLabel.INCOME,
                    strength="medium",
                    base_confidence=0.8,
                    why="Incoming funds default to taxable income",
                    source="layer_5",
                )
            )
        else:
            trace.append("layer_5: no heuristic resolution")

    return results


def _deduplicate_candidates(candidates: list[Candidate]) -> list[Candidate]:
    best: dict[ClassificationLabel, Candidate] = {}
    for candidate in candidates:
        current = best.get(candidate.label)
        if current is None or candidate.base_confidence > current.base_confidence:
            best[candidate.label] = candidate
    return list(best.values())


def _select_candidate(
    candidates: list[Candidate],
    transaction: TransactionInput,
    trace: list[str],
) -> tuple[Candidate | None, list[Candidate]]:
    if not candidates:
        return None, []

    sorted_candidates = sorted(
        candidates,
        key=lambda candidate: (
            PRIORITY_ORDER.get(candidate.label, 99),
            -candidate.base_confidence,
        ),
    )
    selected = sorted_candidates[0]
    competing = sorted_candidates[1:]

    if competing:
        trace.append(
            f"conflict_resolution: {selected.label.value} over {competing[0].label.value}"
        )

    if transaction.direction == Direction.INFLOW and selected.label == ClassificationLabel.UNKNOWN:
        trace.append("income_default: applied")
        return (
            Candidate(
                label=ClassificationLabel.INCOME,
                strength="medium",
                base_confidence=0.75,
                why="Incoming funds default to taxable income",
                source="income_default",
            ),
            [],
        )

    return selected, competing


def _ambiguity_penalty(candidates: list[Candidate], trace: list[str]) -> float:
    count = len(candidates)
    if count <= 1:
        return 0.0
    if count == 2:
        trace.append("ambiguity: candidates=2 penalty=-0.05")
        return 0.05
    trace.append("ambiguity: candidates=3+ penalty=-0.10")
    return 0.10


def _requires_user_input(selected: Candidate, competing: list[Candidate]) -> bool:
    if selected.label == ClassificationLabel.CAPITAL_GAIN:
        return True
    if not competing:
        return False
    next_candidate = competing[0]
    if selected.strength != "strong":
        return True
    return next_candidate.strength == selected.strength


def _build_result(
    transaction: TransactionInput,
    label: ClassificationLabel,
    type_hint: ClassificationType,
    base_confidence: float,
    why: str,
    description: str,
    requires_user_input: bool,
    trace: list[str],
    ambiguity_penalty: float,
    competing_candidates: Iterable[Candidate],
) -> ClassificationResult:
    trace.append(f"narrative_strength: {_strength_for_label(label, description)}")
    trace.append(f"confidence: base={base_confidence:.2f}")

    confidence = max(0.0, min(0.99, base_confidence - ambiguity_penalty))
    if ambiguity_penalty:
        trace.append(f"confidence: ambiguity penalty -{ambiguity_penalty:.2f}")

    vat_flag = _vat_flag(label, description)
    wht_applicable = _wht_applicable(label, description)
    tax_tag = _tax_tag(label)

    if vat_flag:
        trace.append(
            "vat: output_vat_signal=true"
            if label == ClassificationLabel.VATABLE_SUPPLY
            else "vat: input_vat_signal=true"
        )
    else:
        trace.append("vat: not enough evidence")

    if wht_applicable:
        trace.append(f"wht: applicable for {label.value}")
    else:
        trace.append("wht: skipped insufficient service specificity")

    if confidence < 0.60:
        trace.append("layer_6: unresolved ambiguity -> UNKNOWN")
        return _unknown_result(
            direction=transaction.direction,
            why="Narrative too ambiguous for reliable classification",
            trace=trace,
        )

    trace.append("layer_6: no fallback needed")
    return ClassificationResult(
        classification_label=label,
        type=type_hint,
        tax_tag=tax_tag,
        vat_flag=vat_flag,
        wht_applicable=wht_applicable,
        confidence=confidence,
        why_classified=_trim_why(why),
        requires_user_input=requires_user_input,
    )


def _fallback_result(
    transaction: TransactionInput,
    description: str,
    trace: list[str],
) -> ClassificationResult:
    if transaction.direction == Direction.INFLOW:
        trace.append("income_default: applied")
        return _build_result(
            transaction=transaction,
            label=ClassificationLabel.INCOME,
            type_hint=ClassificationType.INCOME,
            base_confidence=0.75,
            why="Incoming funds default to taxable income",
            description=description,
            requires_user_input=False,
            trace=trace,
            ambiguity_penalty=0.0,
            competing_candidates=[],
        )

    trace.append("layer_6: unresolved ambiguity -> UNKNOWN")
    return _unknown_result(
        direction=transaction.direction,
        why="Narrative too ambiguous for reliable classification",
        trace=trace,
    )


def _unknown_result(
    direction: Direction,
    why: str,
    trace: list[str],
) -> ClassificationResult:
    return ClassificationResult(
        classification_label=ClassificationLabel.UNKNOWN,
        type=_default_type_for_direction(direction),
        tax_tag=TaxTag.UNKNOWN,
        vat_flag=False,
        wht_applicable=False,
        confidence=0.4,
        why_classified=_trim_why(why),
        requires_user_input=True,
    )


def _vat_flag(label: ClassificationLabel, description: str) -> bool:
    if label == ClassificationLabel.VATABLE_SUPPLY:
        return True
    if label in {
        ClassificationLabel.BUSINESS_EXPENSE,
        ClassificationLabel.PROFESSIONAL_FEES,
        ClassificationLabel.CONSULTANCY,
        ClassificationLabel.UTILITIES,
        ClassificationLabel.TRANSPORT,
    }:
        return _contains_any(description, GOODS_SERVICE_KEYWORDS)
    return False


def _wht_applicable(label: ClassificationLabel, description: str) -> bool:
    if label == ClassificationLabel.RENT:
        return _contains_any(description, {"rent", "lease", "landlord", "accommodation"})
    if label == ClassificationLabel.PROFESSIONAL_FEES:
        return _contains_any(description, {"legal", "service fee", "design", "dev", "freelance"})
    if label == ClassificationLabel.CONSULTANCY:
        return _contains_any(description, {"consult", "consultancy", "advisory"})
    return False


def _tax_tag(label: ClassificationLabel) -> TaxTag:
    if label == ClassificationLabel.VATABLE_SUPPLY:
        return TaxTag.VAT_APPLICABLE
    if label in {
        ClassificationLabel.RENT,
        ClassificationLabel.PROFESSIONAL_FEES,
        ClassificationLabel.CONSULTANCY,
    }:
        return TaxTag.WITHHOLDING_TAX
    if label == ClassificationLabel.CAPITAL_GAIN:
        return TaxTag.CAPITAL_GAIN
    if label in {
        ClassificationLabel.TRANSFER_INTERNAL,
        ClassificationLabel.LOAN,
        ClassificationLabel.OWNER_DRAWING,
        ClassificationLabel.OWNER_INJECTION,
        ClassificationLabel.NON_TAXABLE,
        ClassificationLabel.PERSONAL_EXPENSE,
        ClassificationLabel.TAX_PAYMENT,
    }:
        return TaxTag.NON_TAXABLE
    if label == ClassificationLabel.UNKNOWN:
        return TaxTag.UNKNOWN
    return TaxTag.TAXABLE


def _default_type_for_direction(direction: Direction) -> ClassificationType:
    return (
        ClassificationType.INCOME
        if direction == Direction.INFLOW
        else ClassificationType.EXPENSE
    )


def _default_type_for_label(
    direction: Direction,
    label: ClassificationLabel,
) -> ClassificationType:
    if label in {
        ClassificationLabel.TRANSFER_INTERNAL,
        ClassificationLabel.LOAN,
        ClassificationLabel.OWNER_INJECTION,
        ClassificationLabel.OWNER_DRAWING,
    }:
        return ClassificationType.NEUTRAL
    if label == ClassificationLabel.SALARY:
        return ClassificationType.INCOME
    return _default_type_for_direction(direction)


def _strength_for_label(label: ClassificationLabel, description: str) -> str:
    if label in {
        ClassificationLabel.RENT,
        ClassificationLabel.PROFESSIONAL_FEES,
        ClassificationLabel.CONSULTANCY,
        ClassificationLabel.SALARY,
        ClassificationLabel.TAX_PAYMENT,
        ClassificationLabel.LOAN,
        ClassificationLabel.OWNER_INJECTION,
        ClassificationLabel.OWNER_DRAWING,
        ClassificationLabel.TRANSFER_INTERNAL,
        ClassificationLabel.VATABLE_SUPPLY,
    }:
        return "strong"
    if label in {
        ClassificationLabel.BUSINESS_EXPENSE,
        ClassificationLabel.PERSONAL_EXPENSE,
        ClassificationLabel.UTILITIES,
        ClassificationLabel.TRANSPORT,
        ClassificationLabel.INCOME,
        ClassificationLabel.CAPITAL_GAIN,
    }:
        return "medium" if _contains_any(description, GOODS_SERVICE_KEYWORDS | BUSINESS_KEYWORDS | CONSUMER_KEYWORDS) else "weak"
    return "weak"


def _contains_any(description: str, patterns: set[str]) -> bool:
    return any(pattern in description for pattern in patterns)


def _looks_like_unverified_internal_transfer(description: str) -> bool:
    return _contains_any(
        description,
        {
            "transfer between accounts",
            "between accounts",
            "own account",
            "wallet transfer",
            "same account",
        },
    )


def _trim_why(why: str) -> str:
    words = why.split()
    if len(words) <= 20:
        return why
    return " ".join(words[:20])
