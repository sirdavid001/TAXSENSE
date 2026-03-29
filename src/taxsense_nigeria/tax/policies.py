from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from typing import Protocol

from taxsense_nigeria.classifier.models import ClassificationLabel, ClassificationType, TaxTag
from taxsense_nigeria.db.models import TaxReportItemEffectType, TaxReportItemSourceType
from taxsense_nigeria.tax.models import CanonicalTransaction, MissingInput, PolicyComputationResult, PolicyReportItem, PolicyTotals


TWO_PLACES = Decimal("0.01")
DEFAULT_POLICY_CODE = "ng_2026_v1"


def quantize_money(value: Decimal) -> Decimal:
    return value.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


class TaxPolicy(Protocol):
    policy_code: str

    def compute_company_report(
        self,
        *,
        transactions: list[CanonicalTransaction],
        supplemental_inputs: dict,
    ) -> PolicyComputationResult: ...

    def compute_individual_report(
        self,
        *,
        transactions: list[CanonicalTransaction],
        supplemental_inputs: dict,
    ) -> PolicyComputationResult: ...


@dataclass(frozen=True, slots=True)
class Nigeria2026Policy:
    policy_code: str = DEFAULT_POLICY_CODE
    company_income_tax_rate: Decimal = Decimal("0.30")
    vat_rate: Decimal = Decimal("0.075")
    capital_gains_tax_rate: Decimal = Decimal("0.30")
    personal_income_tax_bands: tuple[tuple[Decimal, Decimal], ...] = (
        (Decimal("300000.00"), Decimal("0.07")),
        (Decimal("300000.00"), Decimal("0.11")),
        (Decimal("500000.00"), Decimal("0.15")),
        (Decimal("500000.00"), Decimal("0.19")),
        (Decimal("1600000.00"), Decimal("0.21")),
    )
    personal_income_tax_top_rate: Decimal = Decimal("0.24")

    def compute_company_report(
        self,
        *,
        transactions: list[CanonicalTransaction],
        supplemental_inputs: dict,
    ) -> PolicyComputationResult:
        income_total, allowable_total, disallowable_total, report_items = self._collect_core_totals(transactions)
        vat_payable, cgt_payable, wht_credit, missing_inputs = self._compute_common_tax_components(
            transactions=transactions,
            supplemental_inputs=supplemental_inputs,
        )

        if missing_inputs:
            return PolicyComputationResult(
                status="incomplete",
                totals=PolicyTotals(),
                missing_inputs=missing_inputs,
                breakdown={
                    "policy_code": self.policy_code,
                    "tax_rates": {
                        "company_income_tax_rate": str(self.company_income_tax_rate),
                        "vat_rate": str(self.vat_rate),
                        "capital_gains_tax_rate": str(self.capital_gains_tax_rate),
                    },
                },
                explanation_markdown=_render_incomplete_explanation(
                    missing_inputs=missing_inputs,
                    income_total=income_total,
                    allowable_total=allowable_total,
                    disallowable_total=disallowable_total,
                ),
                report_items=report_items,
            )

        net_profit = quantize_money(income_total - allowable_total)
        cit_payable = quantize_money(max(net_profit, Decimal("0.00")) * self.company_income_tax_rate)
        total_tax_payable = quantize_money(max(cit_payable + vat_payable + cgt_payable - wht_credit, Decimal("0.00")))

        report_items.extend(
            [
                PolicyReportItem(
                    transaction_id=None,
                    source_type=TaxReportItemSourceType.MANUAL_INPUT.value,
                    effect_type=TaxReportItemEffectType.TAX_COMPONENT.value,
                    included_amount=cit_payable,
                    tax_component="cit_payable",
                    explanation=f"Computed at {self.company_income_tax_rate * 100}% of taxable profit.",
                ),
                PolicyReportItem(
                    transaction_id=None,
                    source_type=TaxReportItemSourceType.MANUAL_INPUT.value,
                    effect_type=TaxReportItemEffectType.TAX_COMPONENT.value,
                    included_amount=vat_payable,
                    tax_component="vat_payable",
                    explanation="Computed from supplied VAT taxable base.",
                ),
                PolicyReportItem(
                    transaction_id=None,
                    source_type=TaxReportItemSourceType.MANUAL_INPUT.value,
                    effect_type=TaxReportItemEffectType.TAX_COMPONENT.value,
                    included_amount=cgt_payable,
                    tax_component="cgt_payable",
                    explanation="Computed from supplied capital gains taxable amount.",
                ),
                PolicyReportItem(
                    transaction_id=None,
                    source_type=TaxReportItemSourceType.MANUAL_INPUT.value,
                    effect_type=TaxReportItemEffectType.TAX_COMPONENT.value,
                    included_amount=wht_credit,
                    tax_component="wht_credit",
                    explanation="Applied withholding tax credit amount.",
                ),
            ]
        )

        totals = PolicyTotals(
            total_income=quantize_money(income_total),
            allowable_expenses=quantize_money(allowable_total),
            disallowable_expenses=quantize_money(disallowable_total),
            net_profit=net_profit,
            pit_payable=Decimal("0.00"),
            cit_payable=cit_payable,
            vat_payable=vat_payable,
            cgt_payable=cgt_payable,
            wht_credit=wht_credit,
            total_tax_payable=total_tax_payable,
        )
        explanation_markdown = _render_complete_explanation(totals)
        breakdown = {
            "policy_code": self.policy_code,
            "tax_rates": {
                "company_income_tax_rate": str(self.company_income_tax_rate),
                "vat_rate": str(self.vat_rate),
                "capital_gains_tax_rate": str(self.capital_gains_tax_rate),
            },
                "totals": {
                    "total_income": str(totals.total_income),
                    "allowable_expenses": str(totals.allowable_expenses),
                    "disallowable_expenses": str(totals.disallowable_expenses),
                    "net_profit": str(totals.net_profit),
                    "pit_payable": str(totals.pit_payable),
                    "cit_payable": str(totals.cit_payable),
                    "vat_payable": str(totals.vat_payable),
                    "cgt_payable": str(totals.cgt_payable),
                    "wht_credit": str(totals.wht_credit),
                    "total_tax_payable": str(totals.total_tax_payable),
            },
        }
        return PolicyComputationResult(
            status="complete",
            totals=totals,
            missing_inputs=[],
            breakdown=breakdown,
            explanation_markdown=explanation_markdown,
            report_items=report_items,
        )

    def compute_individual_report(
        self,
        *,
        transactions: list[CanonicalTransaction],
        supplemental_inputs: dict,
    ) -> PolicyComputationResult:
        income_total, allowable_total, disallowable_total, report_items = self._collect_core_totals(transactions)
        vat_payable, cgt_payable, wht_credit, missing_inputs = self._compute_common_tax_components(
            transactions=transactions,
            supplemental_inputs=supplemental_inputs,
        )

        if missing_inputs:
            return PolicyComputationResult(
                status="incomplete",
                totals=PolicyTotals(),
                missing_inputs=missing_inputs,
                breakdown={
                    "policy_code": self.policy_code,
                    "taxpayer_type": "INDIVIDUAL",
                    "tax_rates": {
                        "vat_rate": str(self.vat_rate),
                        "capital_gains_tax_rate": str(self.capital_gains_tax_rate),
                        "personal_income_tax_top_rate": str(self.personal_income_tax_top_rate),
                    },
                },
                explanation_markdown=_render_incomplete_explanation(
                    missing_inputs=missing_inputs,
                    income_total=income_total,
                    allowable_total=allowable_total,
                    disallowable_total=disallowable_total,
                ),
                report_items=report_items,
            )

        net_profit = quantize_money(income_total - allowable_total)
        pit_payable = self._compute_progressive_personal_income_tax(max(net_profit, Decimal("0.00")))
        total_tax_payable = quantize_money(max(pit_payable + vat_payable + cgt_payable - wht_credit, Decimal("0.00")))

        report_items.extend(
            [
                PolicyReportItem(
                    transaction_id=None,
                    source_type=TaxReportItemSourceType.MANUAL_INPUT.value,
                    effect_type=TaxReportItemEffectType.TAX_COMPONENT.value,
                    included_amount=pit_payable,
                    tax_component="pit_payable",
                    explanation="Computed using the progressive resident individual income tax bands.",
                ),
                PolicyReportItem(
                    transaction_id=None,
                    source_type=TaxReportItemSourceType.MANUAL_INPUT.value,
                    effect_type=TaxReportItemEffectType.TAX_COMPONENT.value,
                    included_amount=vat_payable,
                    tax_component="vat_payable",
                    explanation="Computed from supplied VAT taxable base.",
                ),
                PolicyReportItem(
                    transaction_id=None,
                    source_type=TaxReportItemSourceType.MANUAL_INPUT.value,
                    effect_type=TaxReportItemEffectType.TAX_COMPONENT.value,
                    included_amount=cgt_payable,
                    tax_component="cgt_payable",
                    explanation="Computed from supplied capital gains taxable amount.",
                ),
                PolicyReportItem(
                    transaction_id=None,
                    source_type=TaxReportItemSourceType.MANUAL_INPUT.value,
                    effect_type=TaxReportItemEffectType.TAX_COMPONENT.value,
                    included_amount=wht_credit,
                    tax_component="wht_credit",
                    explanation="Applied withholding tax credit amount.",
                ),
            ]
        )

        totals = PolicyTotals(
            total_income=quantize_money(income_total),
            allowable_expenses=quantize_money(allowable_total),
            disallowable_expenses=quantize_money(disallowable_total),
            net_profit=net_profit,
            pit_payable=pit_payable,
            cit_payable=Decimal("0.00"),
            vat_payable=vat_payable,
            cgt_payable=cgt_payable,
            wht_credit=wht_credit,
            total_tax_payable=total_tax_payable,
        )
        return PolicyComputationResult(
            status="complete",
            totals=totals,
            missing_inputs=[],
            breakdown={
                "policy_code": self.policy_code,
                "taxpayer_type": "INDIVIDUAL",
                "tax_rates": {
                    "vat_rate": str(self.vat_rate),
                    "capital_gains_tax_rate": str(self.capital_gains_tax_rate),
                    "personal_income_tax_top_rate": str(self.personal_income_tax_top_rate),
                    "personal_income_tax_bands": [
                        {"band_amount": str(amount), "rate": str(rate)}
                        for amount, rate in self.personal_income_tax_bands
                    ],
                },
                "totals": {
                    "total_income": str(totals.total_income),
                    "allowable_expenses": str(totals.allowable_expenses),
                    "disallowable_expenses": str(totals.disallowable_expenses),
                    "net_profit": str(totals.net_profit),
                    "pit_payable": str(totals.pit_payable),
                    "cit_payable": str(totals.cit_payable),
                    "vat_payable": str(totals.vat_payable),
                    "cgt_payable": str(totals.cgt_payable),
                    "wht_credit": str(totals.wht_credit),
                    "total_tax_payable": str(totals.total_tax_payable),
                },
            },
            explanation_markdown=_render_individual_complete_explanation(totals),
            report_items=report_items,
        )

    def _collect_core_totals(
        self,
        transactions: list[CanonicalTransaction],
    ) -> tuple[Decimal, Decimal, Decimal, list[PolicyReportItem]]:
        income_total = Decimal("0.00")
        allowable_total = Decimal("0.00")
        disallowable_total = Decimal("0.00")
        report_items: list[PolicyReportItem] = []

        for transaction in transactions:
            label = ClassificationLabel(transaction.classification_label)
            tx_type = ClassificationType(transaction.classification_type)
            if tx_type == ClassificationType.INCOME and label != ClassificationLabel.CAPITAL_GAIN:
                if label not in {
                    ClassificationLabel.LOAN,
                    ClassificationLabel.OWNER_INJECTION,
                    ClassificationLabel.TRANSFER_INTERNAL,
                    ClassificationLabel.NON_TAXABLE,
                }:
                    income_total += transaction.amount
                    report_items.append(
                        PolicyReportItem(
                            transaction_id=transaction.transaction_id,
                            source_type=TaxReportItemSourceType.TRANSACTION.value,
                            effect_type=TaxReportItemEffectType.INCOME.value,
                            included_amount=transaction.amount,
                            tax_component=None,
                            explanation=f"Included as income based on {transaction.classification_label.lower()} classification.",
                        )
                    )
            elif tx_type == ClassificationType.EXPENSE:
                if label in {
                    ClassificationLabel.BUSINESS_EXPENSE,
                    ClassificationLabel.RENT,
                    ClassificationLabel.PROFESSIONAL_FEES,
                    ClassificationLabel.CONSULTANCY,
                    ClassificationLabel.TRANSPORT,
                    ClassificationLabel.UTILITIES,
                }:
                    allowable_total += transaction.amount
                    report_items.append(
                        PolicyReportItem(
                            transaction_id=transaction.transaction_id,
                            source_type=TaxReportItemSourceType.TRANSACTION.value,
                            effect_type=TaxReportItemEffectType.ALLOWABLE_EXPENSE.value,
                            included_amount=transaction.amount,
                            tax_component=None,
                            explanation=f"Included as allowable expense based on {transaction.classification_label.lower()} classification.",
                        )
                    )
                elif label in {
                    ClassificationLabel.PERSONAL_EXPENSE,
                    ClassificationLabel.OWNER_DRAWING,
                    ClassificationLabel.TAX_PAYMENT,
                    ClassificationLabel.FOOD,
                    ClassificationLabel.ENTERTAINMENT,
                }:
                    disallowable_total += transaction.amount
                    report_items.append(
                        PolicyReportItem(
                            transaction_id=transaction.transaction_id,
                            source_type=TaxReportItemSourceType.TRANSACTION.value,
                            effect_type=TaxReportItemEffectType.DISALLOWABLE_EXPENSE.value,
                            included_amount=transaction.amount,
                            tax_component=None,
                            explanation=f"Tracked as disallowable expense based on {transaction.classification_label.lower()} classification.",
                        )
                    )
        return income_total, allowable_total, disallowable_total, report_items

    def _compute_common_tax_components(
        self,
        *,
        transactions: list[CanonicalTransaction],
        supplemental_inputs: dict,
    ) -> tuple[Decimal, Decimal, Decimal, list[MissingInput]]:
        missing_inputs: list[MissingInput] = []
        vat_payable = Decimal("0.00")
        cgt_payable = Decimal("0.00")
        wht_credit = quantize_money(_decimal_from_input(supplemental_inputs.get("wht_credit_amount"), default="0.00"))

        if any(transaction.tax_tag == TaxTag.VAT_APPLICABLE.value for transaction in transactions):
            vat_taxable_base_amount = supplemental_inputs.get("vat_taxable_base_amount")
            if vat_taxable_base_amount is None:
                missing_inputs.append(
                    MissingInput(
                        code="vat_taxable_base_required",
                        message="VAT taxable base is required when VAT-applicable supplies are present.",
                    )
                )
            else:
                vat_payable = quantize_money(_decimal_from_input(vat_taxable_base_amount) * self.vat_rate)

        if any(transaction.tax_tag == TaxTag.CAPITAL_GAIN.value for transaction in transactions):
            capital_gains_taxable_amount = supplemental_inputs.get("capital_gains_taxable_amount")
            if capital_gains_taxable_amount is None:
                missing_inputs.append(
                    MissingInput(
                        code="capital_gains_taxable_amount_required",
                        message="Capital gains taxable amount is required when capital gain transactions are present.",
                    )
                )
            else:
                cgt_payable = quantize_money(
                    _decimal_from_input(capital_gains_taxable_amount) * self.capital_gains_tax_rate
                )
        return vat_payable, cgt_payable, wht_credit, missing_inputs

    def _compute_progressive_personal_income_tax(self, taxable_income: Decimal) -> Decimal:
        remaining = taxable_income
        total = Decimal("0.00")
        for band_amount, rate in self.personal_income_tax_bands:
            if remaining <= Decimal("0.00"):
                break
            taxed_amount = min(remaining, band_amount)
            total += taxed_amount * rate
            remaining -= taxed_amount
        if remaining > Decimal("0.00"):
            total += remaining * self.personal_income_tax_top_rate
        return quantize_money(total)


def _decimal_from_input(value: object, *, default: str | None = None) -> Decimal:
    if value is None:
        if default is None:
            raise ValueError("missing decimal input")
        return Decimal(default)
    return quantize_money(Decimal(str(value)))


def _render_complete_explanation(totals: PolicyTotals) -> str:
    return "\n".join(
        [
            "## Income Summary",
            f"- Total income: ₦{totals.total_income}",
            "",
            "## Expense Summary",
            f"- Allowable expenses: ₦{totals.allowable_expenses}",
            f"- Disallowable expenses: ₦{totals.disallowable_expenses}",
            "",
            "## Tax Computation Steps",
            f"- Net profit = ₦{totals.net_profit}",
            f"- Companies income tax payable = ₦{totals.cit_payable}",
            f"- VAT payable = ₦{totals.vat_payable}",
            f"- Capital gains tax payable = ₦{totals.cgt_payable}",
            f"- Withholding tax credit = ₦{totals.wht_credit}",
            f"- Total tax payable = ₦{totals.total_tax_payable}",
        ]
    )


def _render_individual_complete_explanation(totals: PolicyTotals) -> str:
    return "\n".join(
        [
            "## Income Summary",
            f"- Total income: ₦{totals.total_income}",
            "",
            "## Expense Summary",
            f"- Allowable expenses: ₦{totals.allowable_expenses}",
            f"- Disallowable expenses: ₦{totals.disallowable_expenses}",
            "",
            "## Tax Computation Steps",
            f"- Net profit = ₦{totals.net_profit}",
            f"- Personal income tax payable = ₦{totals.pit_payable}",
            f"- VAT payable = ₦{totals.vat_payable}",
            f"- Capital gains tax payable = ₦{totals.cgt_payable}",
            f"- Withholding tax credit = ₦{totals.wht_credit}",
            f"- Total tax payable = ₦{totals.total_tax_payable}",
        ]
    )


def _render_incomplete_explanation(
    *,
    missing_inputs: list[MissingInput],
    income_total: Decimal,
    allowable_total: Decimal,
    disallowable_total: Decimal,
) -> str:
    return "\n".join(
        [
            "## Income Summary",
            f"- Observed income signals: ₦{quantize_money(income_total)}",
            "",
            "## Expense Summary",
            f"- Observed allowable expense signals: ₦{quantize_money(allowable_total)}",
            f"- Observed disallowable expense signals: ₦{quantize_money(disallowable_total)}",
            "",
            "## Tax Computation Steps",
            "- Final tax computation was not completed because required facts or reviews are still missing.",
            "",
            "## Incomplete Reasons",
            *[f"- {missing_input.message}" for missing_input in missing_inputs],
        ]
    )


POLICY_REGISTRY: dict[str, TaxPolicy] = {
    DEFAULT_POLICY_CODE: Nigeria2026Policy(),
}


def get_policy(policy_code: str) -> TaxPolicy:
    try:
        return POLICY_REGISTRY[policy_code]
    except KeyError as exc:
        raise KeyError(f"Unsupported policy code: {policy_code}") from exc
