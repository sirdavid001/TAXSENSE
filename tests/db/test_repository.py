from __future__ import annotations

import pytest

from taxsense_nigeria.classifier.models import TransactionInput
from taxsense_nigeria.db.repository import ClassifierRunRepository
from taxsense_nigeria.service.classification_service import ClassificationService


@pytest.mark.asyncio
async def test_service_persists_classifier_run_with_decision_trace(db_session) -> None:
    service = ClassificationService(repository=ClassifierRunRepository(db_session))
    run = await service.classify_and_persist(
        transaction=TransactionInput(
            description_masked="office rent payment",
            amount=300000,
            direction="OUTFLOW",
            currency="NGN",
            date="2026-03-01",
        ),
        request_id="req-1",
    )
    assert run.classification_label == "RENT"
    assert run.tax_tag == "WITHHOLDING_TAX"
    assert any(entry.startswith("final: RENT") for entry in run.decision_trace)


@pytest.mark.asyncio
async def test_repository_round_trip_preserves_core_fields(db_session) -> None:
    repository = ClassifierRunRepository(db_session)
    service = ClassificationService(repository=repository)
    created = await service.classify_and_persist(
        transaction=TransactionInput(
            description_masked="software service sale",
            amount=800000,
            direction="INFLOW",
            currency="NGN",
            date="2026-02-20",
            business_context_hint=True,
        ),
        request_id="req-2",
    )

    loaded = await repository.get_by_id(created.id)
    assert loaded is not None
    assert loaded.classification_label == "VATABLE_SUPPLY"
    assert loaded.vat_flag is True
    assert float(loaded.confidence) == 0.90
    assert loaded.direction == "INFLOW"
