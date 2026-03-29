from __future__ import annotations

import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from taxsense_nigeria.classifier import (  # noqa: E402
    ClassificationLabel,
    ClassificationType,
    MerchantPatternHint,
    TaxTag,
    TransactionInput,
    classify_transaction,
    classify_transaction_with_audit,
)


class ClassifierTests(unittest.TestCase):
    def test_transfer_from_client_defaults_to_income(self) -> None:
        result = classify_transaction(
            TransactionInput(
                description_masked="transfer from client",
                amount=500000,
                direction="INFLOW",
                currency="NGN",
                date="2026-01-05",
            )
        )
        self.assertEqual(result.classification_label, ClassificationLabel.INCOME)
        self.assertEqual(result.tax_tag, TaxTag.TAXABLE)
        self.assertFalse(result.requires_user_input)

    def test_payment_received_is_not_vatable_supply(self) -> None:
        result = classify_transaction(
            TransactionInput(
                description_masked="payment received",
                amount=120000,
                direction="INFLOW",
                currency="NGN",
                date="2026-02-01",
            )
        )
        self.assertEqual(result.classification_label, ClassificationLabel.INCOME)
        self.assertNotEqual(result.tax_tag, TaxTag.VAT_APPLICABLE)

    def test_rent_payment_triggers_wht(self) -> None:
        result = classify_transaction(
            TransactionInput(
                description_masked="office rent payment",
                amount=300000,
                direction="OUTFLOW",
                currency="NGN",
                date="2026-03-01",
            )
        )
        self.assertEqual(result.classification_label, ClassificationLabel.RENT)
        self.assertEqual(result.tax_tag, TaxTag.WITHHOLDING_TAX)
        self.assertTrue(result.wht_applicable)

    def test_salary_inflow(self) -> None:
        result = classify_transaction(
            TransactionInput(
                description_masked="salary for march",
                amount=450000,
                direction="INFLOW",
                currency="NGN",
                date="2026-03-31",
            )
        )
        self.assertEqual(result.classification_label, ClassificationLabel.SALARY)
        self.assertEqual(result.type, ClassificationType.INCOME)

    def test_payroll_outflow_is_business_expense(self) -> None:
        result = classify_transaction(
            TransactionInput(
                description_masked="march payroll",
                amount=900000,
                direction="OUTFLOW",
                currency="NGN",
                date="2026-03-31",
                business_context_hint=True,
            )
        )
        self.assertEqual(result.classification_label, ClassificationLabel.BUSINESS_EXPENSE)
        self.assertEqual(result.tax_tag, TaxTag.TAXABLE)

    def test_legal_service_fee(self) -> None:
        result = classify_transaction(
            TransactionInput(
                description_masked="legal service fee",
                amount=250000,
                direction="OUTFLOW",
                currency="NGN",
                date="2026-02-17",
            )
        )
        self.assertEqual(result.classification_label, ClassificationLabel.PROFESSIONAL_FEES)
        self.assertTrue(result.wht_applicable)
        self.assertTrue(result.vat_flag)

    def test_consultancy_fee_received(self) -> None:
        result = classify_transaction(
            TransactionInput(
                description_masked="consultancy fee received",
                amount=600000,
                direction="INFLOW",
                currency="NGN",
                date="2026-02-17",
            )
        )
        self.assertEqual(result.classification_label, ClassificationLabel.CONSULTANCY)
        self.assertEqual(result.tax_tag, TaxTag.WITHHOLDING_TAX)

    def test_vatable_supply_requires_explicit_service_and_business_context(self) -> None:
        result = classify_transaction(
            TransactionInput(
                description_masked="software service sale",
                amount=800000,
                direction="INFLOW",
                currency="NGN",
                date="2026-02-20",
                business_context_hint=True,
            )
        )
        self.assertEqual(result.classification_label, ClassificationLabel.VATABLE_SUPPLY)
        self.assertEqual(result.tax_tag, TaxTag.VAT_APPLICABLE)
        self.assertTrue(result.vat_flag)

    def test_consumer_pos_outflow_is_personal_expense(self) -> None:
        result = classify_transaction(
            TransactionInput(
                description_masked="shoprite pos",
                amount=15000,
                direction="OUTFLOW",
                currency="NGN",
                date="2026-03-02",
            )
        )
        self.assertEqual(result.classification_label, ClassificationLabel.PERSONAL_EXPENSE)
        self.assertEqual(result.tax_tag, TaxTag.NON_TAXABLE)

    def test_loan_is_neutral_and_requires_confirmation(self) -> None:
        result = classify_transaction(
            TransactionInput(
                description_masked="loan from bank",
                amount=1000000,
                direction="INFLOW",
                currency="NGN",
                date="2026-01-10",
            )
        )
        self.assertEqual(result.classification_label, ClassificationLabel.LOAN)
        self.assertEqual(result.type, ClassificationType.NEUTRAL)
        self.assertTrue(result.requires_user_input)

    def test_transfer_between_accounts_without_hint_is_unknown(self) -> None:
        result = classify_transaction(
            TransactionInput(
                description_masked="transfer between accounts",
                amount=200000,
                direction="INFLOW",
                currency="NGN",
                date="2026-01-12",
            )
        )
        self.assertEqual(result.classification_label, ClassificationLabel.UNKNOWN)
        self.assertTrue(result.requires_user_input)

    def test_capital_gain_requires_user_input(self) -> None:
        result = classify_transaction(
            TransactionInput(
                description_masked="crypto sell proceeds",
                amount=350000,
                direction="INFLOW",
                currency="NGN",
                date="2026-03-10",
            )
        )
        self.assertEqual(result.classification_label, ClassificationLabel.CAPITAL_GAIN)
        self.assertTrue(result.requires_user_input)

    def test_tax_payment_is_non_taxable(self) -> None:
        result = classify_transaction(
            TransactionInput(
                description_masked="firs vat payment",
                amount=100000,
                direction="OUTFLOW",
                currency="NGN",
                date="2026-03-15",
            )
        )
        self.assertEqual(result.classification_label, ClassificationLabel.TAX_PAYMENT)
        self.assertEqual(result.tax_tag, TaxTag.NON_TAXABLE)

    def test_audit_record_keeps_decision_trace_internal(self) -> None:
        record = classify_transaction_with_audit(
            TransactionInput(
                description_masked="office rent payment",
                amount=300000,
                direction="OUTFLOW",
                currency="NGN",
                date="2026-03-01",
            )
        )
        payload = record.to_internal_dict()
        public = record.public_result().to_dict()
        self.assertIn("decision_trace", payload)
        self.assertNotIn("decision_trace", public)
        self.assertTrue(any(entry.startswith("final: RENT") for entry in record.decision_trace))


if __name__ == "__main__":
    unittest.main()
