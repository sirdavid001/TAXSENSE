from __future__ import annotations

from decimal import Decimal

from taxsense_nigeria.service.normalization import compute_transaction_hash, normalize_parsed_rows
from taxsense_nigeria.service.parsers.base import ParsedRow


def test_transaction_hash_is_stable_for_equivalent_rows() -> None:
    first = compute_transaction_hash(
        transaction_date=__import__("datetime").date(2026, 3, 1),
        amount=Decimal("300000.00"),
        description_raw="office   rent payment",
    )
    second = compute_transaction_hash(
        transaction_date=__import__("datetime").date(2026, 3, 1),
        amount=Decimal("300000.00"),
        description_raw="office rent payment",
    )
    assert first == second


def test_normalization_treats_nan_like_empty_amount_fields() -> None:
    outcome = normalize_parsed_rows(
        [
            ParsedRow(
                row_index=0,
                date_value="2026-03-01",
                description="office rent payment",
                debit="300000",
                credit="nan",
                amount=None,
            ),
            ParsedRow(
                row_index=1,
                date_value="2026-03-05",
                description="transfer from client",
                debit="nan",
                credit="500000",
                amount=None,
            ),
        ],
        currency="NGN",
    )

    assert outcome.failed_rows == 0
    assert [row.direction for row in outcome.rows] == ["OUTFLOW", "INFLOW"]
