from __future__ import annotations

from datetime import date
from decimal import Decimal
from uuid import uuid4

from taxsense_nigeria.tax import DEFAULT_POLICY_CODE, get_policy
from taxsense_nigeria.tax.models import CanonicalTransaction


def _canonical(
    *,
    description: str,
    amount: str,
    direction: str,
    classification_label: str,
    classification_type: str,
    tax_tag: str = "TAXABLE",
    vat_flag: bool = False,
) -> CanonicalTransaction:
    return CanonicalTransaction(
        transaction_id=uuid4(),
        upload_id=uuid4(),
        transaction_hash=uuid4().hex,
        transaction_date=date(2026, 3, 1),
        description_raw=description,
        amount=Decimal(amount),
        currency="NGN",
        direction=direction,
        classification_label=classification_label,
        classification_type=classification_type,
        tax_tag=tax_tag,
        vat_flag=vat_flag,
        wht_applicable=False,
        requires_user_input=False,
    )


def test_policy_registry_resolves_default_policy() -> None:
    policy = get_policy(DEFAULT_POLICY_CODE)
    assert policy.policy_code == DEFAULT_POLICY_CODE


def test_company_policy_computes_complete_report_and_explanation_contract() -> None:
    policy = get_policy(DEFAULT_POLICY_CODE)
    result = policy.compute_company_report(
        transactions=[
            _canonical(
                description="transfer from client",
                amount="500000.00",
                direction="INFLOW",
                classification_label="INCOME",
                classification_type="INCOME",
            ),
            _canonical(
                description="office rent payment",
                amount="100000.00",
                direction="OUTFLOW",
                classification_label="RENT",
                classification_type="EXPENSE",
            ),
        ],
        supplemental_inputs={},
    )
    assert result.status == "complete"
    assert result.totals.total_income == Decimal("500000.00")
    assert result.totals.allowable_expenses == Decimal("100000.00")
    assert result.totals.net_profit == Decimal("400000.00")
    assert result.totals.cit_payable == Decimal("120000.00")
    assert "## Income Summary" in result.explanation_markdown
    assert "## Expense Summary" in result.explanation_markdown
    assert "## Tax Computation Steps" in result.explanation_markdown


def test_company_policy_requires_vat_base_for_vatable_supply() -> None:
    policy = get_policy(DEFAULT_POLICY_CODE)
    result = policy.compute_company_report(
        transactions=[
            _canonical(
                description="software service sale",
                amount="500000.00",
                direction="INFLOW",
                classification_label="VATABLE_SUPPLY",
                classification_type="INCOME",
                tax_tag="VAT_APPLICABLE",
                vat_flag=True,
            )
        ],
        supplemental_inputs={},
    )
    assert result.status == "incomplete"
    assert {item.code for item in result.missing_inputs} == {"vat_taxable_base_required"}
    assert result.totals.total_income is None


def test_individual_policy_computes_progressive_pit() -> None:
    policy = get_policy(DEFAULT_POLICY_CODE)
    result = policy.compute_individual_report(
        transactions=[
            _canonical(
                description="consulting revenue",
                amount="500000.00",
                direction="INFLOW",
                classification_label="INCOME",
                classification_type="INCOME",
            ),
            _canonical(
                description="office rent payment",
                amount="100000.00",
                direction="OUTFLOW",
                classification_label="RENT",
                classification_type="EXPENSE",
            ),
        ],
        supplemental_inputs={},
    )
    assert result.status == "complete"
    assert result.totals.total_income == Decimal("500000.00")
    assert result.totals.allowable_expenses == Decimal("100000.00")
    assert result.totals.net_profit == Decimal("400000.00")
    assert result.totals.pit_payable == Decimal("32000.00")
    assert result.totals.cit_payable == Decimal("0.00")
    assert "Personal income tax payable" in result.explanation_markdown
