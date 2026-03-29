from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from io import BytesIO
import json
from uuid import UUID, uuid4
from zipfile import ZipFile

import pdfplumber
import pytest
from sqlalchemy import select

from taxsense_nigeria.classifier.models import TransactionInput
from taxsense_nigeria.db.models import (
    ClassifierRun,
    ClassifierRunOrigin,
    IngestionJob,
    JobStatus,
    StatementUpload,
    TaxReport,
    TaxReportExport,
    TaxReportExportStatus,
    TaxpayerProfile,
    Transaction,
    UploadStatus,
)
from taxsense_nigeria.db.repository import ClassifierRunRepository
from taxsense_nigeria.service.classification_service import ClassificationService
from taxsense_nigeria.service.normalization import compute_transaction_hash
from taxsense_nigeria.service.review_utils import build_effective_classification_hash
from taxsense_nigeria.workers.tasks import process_tax_report_export


async def _create_upload_and_job(db_session, *, name: str) -> tuple[StatementUpload, IngestionJob]:
    upload = StatementUpload(
        file_name=name,
        content_type="text/csv",
        source_format="CSV",
        detected_format="CSV",
        storage_key=f"raw/{name}",
        file_size_bytes=128,
        sha256=uuid4().hex,
        status=UploadStatus.COMPLETED.value,
    )
    job = IngestionJob(
        upload=upload,
        status=JobStatus.COMPLETED.value,
        current_step="finalized",
        classifier_version="spec-v4",
    )
    db_session.add_all([upload, job])
    await db_session.commit()
    return upload, job


async def _create_company_profile(client, *, display_name: str, base_currency: str = "NGN") -> dict:
    return await _create_profile(client, display_name=display_name, taxpayer_type="COMPANY", base_currency=base_currency)


async def _create_profile(
    client,
    *,
    display_name: str,
    taxpayer_type: str,
    base_currency: str = "NGN",
) -> dict:
    response = await client.post(
        "/internal/taxpayer-profiles",
        headers={"X-Internal-API-Key": "test-internal-key"},
        json={
            "display_name": display_name,
            "taxpayer_type": taxpayer_type,
            "residency_status": "RESIDENT",
            "base_currency": base_currency,
        },
    )
    assert response.status_code == 200
    return response.json()


async def _seed_transaction(
    db_session,
    *,
    upload: StatementUpload,
    job: IngestionJob,
    row_index: int,
    description: str,
    amount: str,
    direction: str,
    currency: str,
    transaction_date: str,
    business_context_hint: bool | None = None,
    transaction_hash: str | None = None,
) -> Transaction:
    service = ClassificationService(repository=ClassifierRunRepository(db_session))
    run = await service.classify_and_persist(
        transaction=TransactionInput(
            description_masked=description,
            amount=float(Decimal(amount)),
            direction=direction,
            currency=currency,
            date=transaction_date,
            business_context_hint=business_context_hint,
        )
    )
    hash_value = transaction_hash or compute_transaction_hash(
        transaction_date=date.fromisoformat(transaction_date),
        amount=Decimal(amount),
        description_raw=description,
    )
    transaction = Transaction(
        upload_id=upload.id,
        ingestion_job_id=job.id,
        classifier_run_id=run.id,
        row_index=row_index,
        transaction_hash=hash_value,
        transaction_date=date.fromisoformat(transaction_date),
        description_raw=description,
        description_masked=description,
        amount=Decimal(amount),
        currency=currency,
        direction=direction,
        debit_credit_marker="CREDIT" if direction == "INFLOW" else "DEBIT",
        parser_confidence=Decimal("0.95"),
        normalization_notes=[],
        is_active=True,
        review_required=run.requires_user_input,
    )
    db_session.add(transaction)
    await db_session.commit()
    return transaction


async def _seed_manual_classified_transaction(
    db_session,
    *,
    upload: StatementUpload,
    job: IngestionJob,
    row_index: int,
    description: str,
    amount: str,
    direction: str,
    currency: str,
    transaction_date: str,
    classification_label: str,
    classification_type: str,
    tax_tag: str,
    vat_flag: bool = False,
    wht_applicable: bool = False,
) -> Transaction:
    normalized_amount = Decimal(amount)
    normalized_date = date.fromisoformat(transaction_date)
    why_classified = f"Seeded {classification_label.lower()} transaction for tax-report tests"
    source_run = ClassifierRun(
        description_masked=description,
        amount=normalized_amount,
        direction=direction,
        currency=currency,
        transaction_date=normalized_date,
        self_transfer_hint=None,
        business_context_hint=True,
        merchant_pattern_hint=None,
        classification_label=classification_label,
        classification_type=classification_type,
        tax_tag=tax_tag,
        vat_flag=vat_flag,
        wht_applicable=wht_applicable,
        confidence=Decimal("0.90"),
        why_classified=why_classified,
        requires_user_input=False,
        decision_trace=["seeded-auto"],
        origin=ClassifierRunOrigin.AUTO.value,
        source_classifier_run_id=None,
        effective_classification_hash=build_effective_classification_hash(
            classification_label=classification_label,
            classification_type=classification_type,
            tax_tag=tax_tag,
            vat_flag=vat_flag,
            wht_applicable=wht_applicable,
            why_classified=why_classified,
        ),
        classifier_version="spec-v4",
        prompt_version="spec-v4",
        classified_at=datetime.now(UTC),
    )
    db_session.add(source_run)
    await db_session.flush()

    manual_run = ClassifierRun(
        description_masked=description,
        amount=normalized_amount,
        direction=direction,
        currency=currency,
        transaction_date=normalized_date,
        self_transfer_hint=None,
        business_context_hint=True,
        merchant_pattern_hint=None,
        classification_label=classification_label,
        classification_type=classification_type,
        tax_tag=tax_tag,
        vat_flag=vat_flag,
        wht_applicable=wht_applicable,
        confidence=Decimal("1.00"),
        why_classified=why_classified,
        requires_user_input=False,
        decision_trace=["seeded-manual"],
        origin=ClassifierRunOrigin.MANUAL.value,
        source_classifier_run_id=source_run.id,
        effective_classification_hash=source_run.effective_classification_hash,
        classifier_version="manual-review-v1",
        prompt_version="manual-review-v1",
        classified_at=datetime.now(UTC),
    )
    db_session.add(manual_run)
    await db_session.flush()

    transaction = Transaction(
        upload_id=upload.id,
        ingestion_job_id=job.id,
        classifier_run_id=manual_run.id,
        row_index=row_index,
        transaction_hash=compute_transaction_hash(
            transaction_date=normalized_date,
            amount=normalized_amount,
            description_raw=description,
        ),
        transaction_date=normalized_date,
        description_raw=description,
        description_masked=description,
        amount=normalized_amount,
        currency=currency,
        direction=direction,
        debit_credit_marker="CREDIT" if direction == "INFLOW" else "DEBIT",
        parser_confidence=Decimal("0.95"),
        normalization_notes=[],
        is_active=True,
        review_required=False,
    )
    db_session.add(transaction)
    await db_session.commit()
    return transaction


@pytest.mark.asyncio
async def test_taxpayer_profile_crud_round_trip(client) -> None:
    create_response = await client.post(
        "/internal/taxpayer-profiles",
        headers={"X-Internal-API-Key": "test-internal-key"},
        json={
            "display_name": "Acme Ltd",
            "taxpayer_type": "COMPANY",
            "residency_status": "RESIDENT",
            "base_currency": "ngn",
        },
    )
    assert create_response.status_code == 200
    body = create_response.json()
    assert body["taxpayer_type"] == "COMPANY"
    assert body["base_currency"] == "NGN"

    get_response = await client.get(
        f"/internal/taxpayer-profiles/{body['id']}",
        headers={"X-Internal-API-Key": "test-internal-key"},
    )
    assert get_response.status_code == 200

    patch_response = await client.patch(
        f"/internal/taxpayer-profiles/{body['id']}",
        headers={"X-Internal-API-Key": "test-internal-key"},
        json={"display_name": "Acme Manufacturing Ltd"},
    )
    assert patch_response.status_code == 200
    assert patch_response.json()["display_name"] == "Acme Manufacturing Ltd"

    list_response = await client.get(
        "/internal/taxpayer-profiles",
        headers={"X-Internal-API-Key": "test-internal-key"},
    )
    assert list_response.status_code == 200
    assert len(list_response.json()["items"]) == 1


@pytest.mark.asyncio
async def test_create_company_tax_report_deduplicates_multi_upload_transactions(
    client,
    db_session,
) -> None:
    profile_response = await client.post(
        "/internal/taxpayer-profiles",
        headers={"X-Internal-API-Key": "test-internal-key"},
        json={
            "display_name": "Acme Ltd",
            "taxpayer_type": "COMPANY",
            "residency_status": "RESIDENT",
            "base_currency": "NGN",
        },
    )
    profile_id = profile_response.json()["id"]

    upload_one, job_one = await _create_upload_and_job(db_session, name="one.csv")
    upload_two, job_two = await _create_upload_and_job(db_session, name="two.csv")

    duplicate_hash = compute_transaction_hash(
        transaction_date=date(2026, 3, 5),
        amount=Decimal("500000.00"),
        description_raw="transfer from client",
    )
    await _seed_transaction(
        db_session,
        upload=upload_one,
        job=job_one,
        row_index=0,
        description="transfer from client",
        amount="500000.00",
        direction="INFLOW",
        currency="NGN",
        transaction_date="2026-03-05",
        transaction_hash=duplicate_hash,
    )
    await _seed_transaction(
        db_session,
        upload=upload_two,
        job=job_two,
        row_index=0,
        description="transfer from client",
        amount="500000.00",
        direction="INFLOW",
        currency="NGN",
        transaction_date="2026-03-05",
        transaction_hash=duplicate_hash,
    )
    await _seed_transaction(
        db_session,
        upload=upload_one,
        job=job_one,
        row_index=1,
        description="office rent payment",
        amount="100000.00",
        direction="OUTFLOW",
        currency="NGN",
        transaction_date="2026-03-06",
    )
    await _seed_transaction(
        db_session,
        upload=upload_two,
        job=job_two,
        row_index=1,
        description="fuel logistics",
        amount="50000.00",
        direction="OUTFLOW",
        currency="NGN",
        transaction_date="2026-03-07",
    )

    response = await client.post(
        "/internal/tax-reports",
        headers={"X-Internal-API-Key": "test-internal-key"},
        json={
            "profile_id": profile_id,
            "tax_year": 2026,
            "upload_ids": [str(upload_one.id), str(upload_two.id)],
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "complete"
    assert body["profile_display_name"] == "Acme Ltd"
    assert body["profile_taxpayer_type"] == "COMPANY"
    assert body["profile_residency_status"] == "RESIDENT"
    assert body["profile_base_currency"] == "NGN"
    assert body["total_income"] == "500000.00"
    assert body["allowable_expenses"] == "150000.00"
    assert body["net_profit"] == "350000.00"
    assert body["cit_payable"] == "105000.00"
    assert body["total_tax_payable"] == "105000.00"
    assert len(body["breakdown_json"]["duplicate_exclusions"]) == 1
    assert "## Income Summary" in body["explanation_markdown"]
    assert "## Expense Summary" in body["explanation_markdown"]
    assert "## Tax Computation Steps" in body["explanation_markdown"]


@pytest.mark.asyncio
async def test_tax_report_incomplete_when_transaction_requires_classification_review(
    client,
    db_session,
) -> None:
    profile_response = await client.post(
        "/internal/taxpayer-profiles",
        headers={"X-Internal-API-Key": "test-internal-key"},
        json={
            "display_name": "Review Ltd",
            "taxpayer_type": "COMPANY",
            "residency_status": "RESIDENT",
            "base_currency": "NGN",
        },
    )
    upload, job = await _create_upload_and_job(db_session, name="review.csv")
    await _seed_transaction(
        db_session,
        upload=upload,
        job=job,
        row_index=0,
        description="transfer between accounts",
        amount="200000.00",
        direction="INFLOW",
        currency="NGN",
        transaction_date="2026-04-01",
    )

    response = await client.post(
        "/internal/tax-reports",
        headers={"X-Internal-API-Key": "test-internal-key"},
        json={
            "profile_id": profile_response.json()["id"],
            "tax_year": 2026,
            "upload_ids": [str(upload.id)],
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "incomplete"
    assert body["total_income"] is None
    assert {item["code"] for item in body["missing_inputs"]} == {"classification_review"}


@pytest.mark.asyncio
async def test_tax_report_incomplete_when_no_transactions_match_tax_year(
    client,
    db_session,
) -> None:
    profile_response = await client.post(
        "/internal/taxpayer-profiles",
        headers={"X-Internal-API-Key": "test-internal-key"},
        json={
            "display_name": "Year Guard Ltd",
            "taxpayer_type": "COMPANY",
            "residency_status": "RESIDENT",
            "base_currency": "NGN",
        },
    )
    upload, job = await _create_upload_and_job(db_session, name="year.csv")
    await _seed_transaction(
        db_session,
        upload=upload,
        job=job,
        row_index=0,
        description="transfer from client",
        amount="500000.00",
        direction="INFLOW",
        currency="NGN",
        transaction_date="2025-12-31",
    )

    response = await client.post(
        "/internal/tax-reports",
        headers={"X-Internal-API-Key": "test-internal-key"},
        json={
            "profile_id": profile_response.json()["id"],
            "tax_year": 2026,
            "upload_ids": [str(upload.id)],
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "incomplete"
    assert body["total_income"] is None
    assert {item["code"] for item in body["missing_inputs"]} == {"no_transactions_for_tax_year"}


@pytest.mark.asyncio
async def test_tax_report_incomplete_when_currencies_do_not_match(
    client,
    db_session,
) -> None:
    profile_response = await client.post(
        "/internal/taxpayer-profiles",
        headers={"X-Internal-API-Key": "test-internal-key"},
        json={
            "display_name": "FX Ltd",
            "taxpayer_type": "COMPANY",
            "residency_status": "RESIDENT",
            "base_currency": "NGN",
        },
    )
    upload, job = await _create_upload_and_job(db_session, name="fx.csv")
    await _seed_transaction(
        db_session,
        upload=upload,
        job=job,
        row_index=0,
        description="transfer from client",
        amount="500000.00",
        direction="INFLOW",
        currency="USD",
        transaction_date="2026-05-01",
    )

    response = await client.post(
        "/internal/tax-reports",
        headers={"X-Internal-API-Key": "test-internal-key"},
        json={
            "profile_id": profile_response.json()["id"],
            "tax_year": 2026,
            "upload_ids": [str(upload.id)],
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "incomplete"
    assert body["total_income"] is None
    assert {item["code"] for item in body["missing_inputs"]} == {"currency_mismatch"}


@pytest.mark.asyncio
async def test_hash_collision_style_transactions_are_preserved_as_distinct(
    client,
    db_session,
) -> None:
    profile_response = await client.post(
        "/internal/taxpayer-profiles",
        headers={"X-Internal-API-Key": "test-internal-key"},
        json={
            "display_name": "Collision Ltd",
            "taxpayer_type": "COMPANY",
            "residency_status": "RESIDENT",
            "base_currency": "NGN",
        },
    )
    upload_one, job_one = await _create_upload_and_job(db_session, name="collision-a.csv")
    upload_two, job_two = await _create_upload_and_job(db_session, name="collision-b.csv")
    shared_hash = "collision-hash"
    await _seed_transaction(
        db_session,
        upload=upload_one,
        job=job_one,
        row_index=0,
        description="transfer from client A",
        amount="400000.00",
        direction="INFLOW",
        currency="NGN",
        transaction_date="2026-06-01",
        transaction_hash=shared_hash,
    )
    await _seed_transaction(
        db_session,
        upload=upload_two,
        job=job_two,
        row_index=0,
        description="transfer from client B",
        amount="300000.00",
        direction="INFLOW",
        currency="NGN",
        transaction_date="2026-06-02",
        transaction_hash=shared_hash,
    )

    response = await client.post(
        "/internal/tax-reports",
        headers={"X-Internal-API-Key": "test-internal-key"},
        json={
            "profile_id": profile_response.json()["id"],
            "tax_year": 2026,
            "upload_ids": [str(upload_one.id), str(upload_two.id)],
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "complete"
    assert body["total_income"] == "700000.00"
    assert len(body["breakdown_json"]["hash_collision_warnings"]) == 1


@pytest.mark.asyncio
async def test_recompute_creates_new_latest_snapshot_and_preserves_policy_code(
    client,
    db_session,
) -> None:
    profile_response = await client.post(
        "/internal/taxpayer-profiles",
        headers={"X-Internal-API-Key": "test-internal-key"},
        json={
            "display_name": "Recompute Ltd",
            "taxpayer_type": "COMPANY",
            "residency_status": "RESIDENT",
            "base_currency": "NGN",
        },
    )
    upload, job = await _create_upload_and_job(db_session, name="recompute.csv")
    await _seed_transaction(
        db_session,
        upload=upload,
        job=job,
        row_index=0,
        description="transfer from client",
        amount="500000.00",
        direction="INFLOW",
        currency="NGN",
        transaction_date="2026-07-01",
    )
    await _seed_transaction(
        db_session,
        upload=upload,
        job=job,
        row_index=1,
        description="office rent payment",
        amount="100000.00",
        direction="OUTFLOW",
        currency="NGN",
        transaction_date="2026-07-03",
    )

    create_response = await client.post(
        "/internal/tax-reports",
        headers={"X-Internal-API-Key": "test-internal-key"},
        json={
            "profile_id": profile_response.json()["id"],
            "tax_year": 2026,
            "upload_ids": [str(upload.id)],
        },
    )
    original = create_response.json()

    recompute_response = await client.post(
        f"/internal/tax-reports/{original['id']}/recompute",
        headers={"X-Internal-API-Key": "test-internal-key"},
        json={},
    )
    assert recompute_response.status_code == 200
    recomputed = recompute_response.json()
    assert recomputed["id"] != original["id"]
    assert recomputed["lineage_id"] == original["lineage_id"]
    assert recomputed["supersedes_report_id"] == original["id"]
    assert recomputed["policy_code"] == original["policy_code"]
    assert recomputed["is_latest"] is True

    original_get = await client.get(
        f"/internal/tax-reports/{original['id']}",
        headers={"X-Internal-API-Key": "test-internal-key"},
    )
    assert original_get.status_code == 200
    assert original_get.json()["is_latest"] is False


@pytest.mark.asyncio
async def test_get_supplemental_inputs_returns_current_discovery_state(
    client,
    db_session,
) -> None:
    profile = await _create_company_profile(client, display_name="VAT Discovery Ltd")
    upload, job = await _create_upload_and_job(db_session, name="vat-discovery.csv")
    await _seed_manual_classified_transaction(
        db_session,
        upload=upload,
        job=job,
        row_index=0,
        description="software service sale",
        amount="500000.00",
        direction="INFLOW",
        currency="NGN",
        transaction_date="2026-08-01",
        classification_label="VATABLE_SUPPLY",
        classification_type="INCOME",
        tax_tag="VAT_APPLICABLE",
        vat_flag=True,
    )

    create_response = await client.post(
        "/internal/tax-reports",
        headers={"X-Internal-API-Key": "test-internal-key"},
        json={
            "profile_id": profile["id"],
            "tax_year": 2026,
            "upload_ids": [str(upload.id)],
        },
    )
    report = create_response.json()

    response = await client.get(
        f"/internal/tax-reports/{report['id']}/supplemental-inputs",
        headers={"X-Internal-API-Key": "test-internal-key"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["report_id"] == report["id"]
    assert body["latest_report_id"] == report["id"]
    assert body["is_latest"] is True
    assert body["expected_currency"] == "NGN"
    assert body["supplemental_inputs_json"] == {}
    assert body["submission_allowed"] is True
    assert body["blocking_missing_input_codes"] == []
    inputs = {item["key"]: item for item in body["inputs"]}
    assert inputs["wht_credit_amount"]["applicable"] is True
    assert inputs["wht_credit_amount"]["required"] is False
    assert inputs["vat_taxable_base_amount"]["applicable"] is True
    assert inputs["vat_taxable_base_amount"]["required"] is True
    assert inputs["vat_taxable_base_amount"]["resolver_missing_input_codes"] == ["vat_taxable_base_required"]
    assert inputs["capital_gains_taxable_amount"]["applicable"] is False
    assert inputs["capital_gains_taxable_amount"]["required"] is False


@pytest.mark.asyncio
async def test_get_supplemental_inputs_marks_non_latest_report_as_not_submittable(
    client,
    db_session,
) -> None:
    profile = await _create_company_profile(client, display_name="Historical Inputs Ltd")
    upload, job = await _create_upload_and_job(db_session, name="history.csv")
    await _seed_transaction(
        db_session,
        upload=upload,
        job=job,
        row_index=0,
        description="transfer from client",
        amount="500000.00",
        direction="INFLOW",
        currency="NGN",
        transaction_date="2026-08-03",
    )

    create_response = await client.post(
        "/internal/tax-reports",
        headers={"X-Internal-API-Key": "test-internal-key"},
        json={"profile_id": profile["id"], "tax_year": 2026, "upload_ids": [str(upload.id)]},
    )
    original = create_response.json()

    submit_response = await client.post(
        f"/internal/tax-reports/{original['id']}/supplemental-inputs",
        headers={"X-Internal-API-Key": "test-internal-key"},
        json={"currency": "NGN", "wht_credit_amount": "50.00"},
    )
    assert submit_response.status_code == 200
    latest = submit_response.json()["report"]

    response = await client.get(
        f"/internal/tax-reports/{original['id']}/supplemental-inputs",
        headers={"X-Internal-API-Key": "test-internal-key"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["report_id"] == original["id"]
    assert body["latest_report_id"] == latest["id"]
    assert body["is_latest"] is False
    assert body["submission_allowed"] is False


@pytest.mark.asyncio
async def test_submit_supplemental_inputs_completes_vat_report(
    client,
    db_session,
) -> None:
    profile = await _create_company_profile(client, display_name="VAT Submit Ltd")
    upload, job = await _create_upload_and_job(db_session, name="vat-submit.csv")
    await _seed_manual_classified_transaction(
        db_session,
        upload=upload,
        job=job,
        row_index=0,
        description="software service sale",
        amount="500000.00",
        direction="INFLOW",
        currency="NGN",
        transaction_date="2026-08-05",
        classification_label="VATABLE_SUPPLY",
        classification_type="INCOME",
        tax_tag="VAT_APPLICABLE",
        vat_flag=True,
    )

    create_response = await client.post(
        "/internal/tax-reports",
        headers={"X-Internal-API-Key": "test-internal-key"},
        json={"profile_id": profile["id"], "tax_year": 2026, "upload_ids": [str(upload.id)]},
    )
    original = create_response.json()
    assert {item["code"] for item in original["missing_inputs"]} == {"vat_taxable_base_required"}

    response = await client.post(
        f"/internal/tax-reports/{original['id']}/supplemental-inputs",
        headers={"X-Internal-API-Key": "test-internal-key"},
        json={"currency": "NGN", "vat_taxable_base_amount": "200000.00"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["idempotent"] is False
    report = body["report"]
    assert report["id"] != original["id"]
    assert report["supersedes_report_id"] == original["id"]
    assert report["status"] == "complete"
    assert report["vat_payable"] == "15000.00"
    assert report["supplemental_inputs_json"]["vat_taxable_base_amount"] == "200000.00"


@pytest.mark.asyncio
async def test_submit_supplemental_inputs_completes_capital_gains_report(
    client,
    db_session,
) -> None:
    profile = await _create_company_profile(client, display_name="Capital Gains Ltd")
    upload, job = await _create_upload_and_job(db_session, name="cgt-submit.csv")
    await _seed_manual_classified_transaction(
        db_session,
        upload=upload,
        job=job,
        row_index=0,
        description="sale of business asset",
        amount="400000.00",
        direction="INFLOW",
        currency="NGN",
        transaction_date="2026-08-07",
        classification_label="CAPITAL_GAIN",
        classification_type="INCOME",
        tax_tag="CAPITAL_GAIN",
    )

    create_response = await client.post(
        "/internal/tax-reports",
        headers={"X-Internal-API-Key": "test-internal-key"},
        json={"profile_id": profile["id"], "tax_year": 2026, "upload_ids": [str(upload.id)]},
    )
    original = create_response.json()
    assert {item["code"] for item in original["missing_inputs"]} == {"capital_gains_taxable_amount_required"}

    response = await client.post(
        f"/internal/tax-reports/{original['id']}/supplemental-inputs",
        headers={"X-Internal-API-Key": "test-internal-key"},
        json={"currency": "NGN", "capital_gains_taxable_amount": "250000.00"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["idempotent"] is False
    report = body["report"]
    assert report["status"] == "complete"
    assert report["cgt_payable"] == "75000.00"
    assert report["total_tax_payable"] == "75000.00"
    assert report["supplemental_inputs_json"]["capital_gains_taxable_amount"] == "250000.00"


@pytest.mark.asyncio
async def test_submit_supplemental_inputs_updates_wht_credit_and_rounds_half_up(
    client,
    db_session,
) -> None:
    profile = await _create_company_profile(client, display_name="WHT Credit Ltd")
    upload, job = await _create_upload_and_job(db_session, name="wht-credit.csv")
    await _seed_transaction(
        db_session,
        upload=upload,
        job=job,
        row_index=0,
        description="transfer from client",
        amount="500000.00",
        direction="INFLOW",
        currency="NGN",
        transaction_date="2026-08-09",
    )

    create_response = await client.post(
        "/internal/tax-reports",
        headers={"X-Internal-API-Key": "test-internal-key"},
        json={"profile_id": profile["id"], "tax_year": 2026, "upload_ids": [str(upload.id)]},
    )
    report = create_response.json()

    response = await client.post(
        f"/internal/tax-reports/{report['id']}/supplemental-inputs",
        headers={"X-Internal-API-Key": "test-internal-key"},
        json={"currency": "NGN", "wht_credit_amount": 100.005},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["idempotent"] is False
    updated = body["report"]
    assert updated["supplemental_inputs_json"]["wht_credit_amount"] == "100.01"
    assert updated["wht_credit"] == "100.01"
    assert updated["total_tax_payable"] == "149899.99"


@pytest.mark.asyncio
async def test_submit_supplemental_inputs_is_idempotent_when_no_effective_change(
    client,
    db_session,
) -> None:
    profile = await _create_company_profile(client, display_name="Idempotent Inputs Ltd")
    upload, job = await _create_upload_and_job(db_session, name="idempotent.csv")
    await _seed_transaction(
        db_session,
        upload=upload,
        job=job,
        row_index=0,
        description="transfer from client",
        amount="500000.00",
        direction="INFLOW",
        currency="NGN",
        transaction_date="2026-08-11",
    )

    create_response = await client.post(
        "/internal/tax-reports",
        headers={"X-Internal-API-Key": "test-internal-key"},
        json={"profile_id": profile["id"], "tax_year": 2026, "upload_ids": [str(upload.id)]},
    )
    original = create_response.json()

    response = await client.post(
        f"/internal/tax-reports/{original['id']}/supplemental-inputs",
        headers={"X-Internal-API-Key": "test-internal-key"},
        json={"currency": "NGN"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["idempotent"] is True
    assert body["report"]["id"] == original["id"]

    result = await db_session.execute(select(TaxReport.id).where(TaxReport.lineage_id == UUID(original["lineage_id"])))
    assert len(list(result.scalars().all())) == 1


@pytest.mark.asyncio
async def test_submit_supplemental_inputs_clears_existing_value_with_null(
    client,
    db_session,
) -> None:
    profile = await _create_company_profile(client, display_name="Clear Inputs Ltd")
    upload, job = await _create_upload_and_job(db_session, name="clear-inputs.csv")
    await _seed_transaction(
        db_session,
        upload=upload,
        job=job,
        row_index=0,
        description="transfer from client",
        amount="500000.00",
        direction="INFLOW",
        currency="NGN",
        transaction_date="2026-08-13",
    )

    create_response = await client.post(
        "/internal/tax-reports",
        headers={"X-Internal-API-Key": "test-internal-key"},
        json={"profile_id": profile["id"], "tax_year": 2026, "upload_ids": [str(upload.id)]},
    )
    original = create_response.json()

    first_submit = await client.post(
        f"/internal/tax-reports/{original['id']}/supplemental-inputs",
        headers={"X-Internal-API-Key": "test-internal-key"},
        json={"currency": "NGN", "wht_credit_amount": "100.00"},
    )
    latest = first_submit.json()["report"]

    clear_submit = await client.post(
        f"/internal/tax-reports/{latest['id']}/supplemental-inputs",
        headers={"X-Internal-API-Key": "test-internal-key"},
        json={"currency": "NGN", "wht_credit_amount": None},
    )
    assert clear_submit.status_code == 200
    body = clear_submit.json()
    assert body["idempotent"] is False
    cleared = body["report"]
    assert "wht_credit_amount" not in cleared["supplemental_inputs_json"]
    assert cleared["wht_credit"] == "0.00"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("report_kind", "expected_code"),
    [
        ("classification_review", "classification_review"),
        ("currency_mismatch", "currency_mismatch"),
        ("no_transactions_for_tax_year", "no_transactions_for_tax_year"),
    ],
)
async def test_submit_supplemental_inputs_rejects_non_supplemental_blockers(
    client,
    db_session,
    report_kind: str,
    expected_code: str,
) -> None:
    profile = await _create_company_profile(client, display_name=f"Blocked {report_kind} Ltd")
    upload, job = await _create_upload_and_job(db_session, name=f"{report_kind}.csv")
    if report_kind == "classification_review":
        await _seed_transaction(
            db_session,
            upload=upload,
            job=job,
            row_index=0,
            description="transfer between accounts",
            amount="200000.00",
            direction="INFLOW",
            currency="NGN",
            transaction_date="2026-08-15",
        )
    elif report_kind == "currency_mismatch":
        await _seed_transaction(
            db_session,
            upload=upload,
            job=job,
            row_index=0,
            description="transfer from client",
            amount="200000.00",
            direction="INFLOW",
            currency="USD",
            transaction_date="2026-08-15",
        )
    else:
        await _seed_transaction(
            db_session,
            upload=upload,
            job=job,
            row_index=0,
            description="transfer from client",
            amount="200000.00",
            direction="INFLOW",
            currency="NGN",
            transaction_date="2025-08-15",
        )

    create_response = await client.post(
        "/internal/tax-reports",
        headers={"X-Internal-API-Key": "test-internal-key"},
        json={"profile_id": profile["id"], "tax_year": 2026, "upload_ids": [str(upload.id)]},
    )
    report = create_response.json()

    response = await client.post(
        f"/internal/tax-reports/{report['id']}/supplemental-inputs",
        headers={"X-Internal-API-Key": "test-internal-key"},
        json={"currency": "NGN", "wht_credit_amount": "10.00"},
    )
    assert response.status_code == 409
    body = response.json()
    assert body["code"] == "SUPPLEMENTAL_INPUTS_BLOCKED"
    assert body["blocking_missing_input_codes"] == [expected_code]


@pytest.mark.asyncio
async def test_submit_supplemental_inputs_rejects_non_latest_report(
    client,
    db_session,
) -> None:
    profile = await _create_company_profile(client, display_name="Non Latest Ltd")
    upload, job = await _create_upload_and_job(db_session, name="non-latest.csv")
    await _seed_transaction(
        db_session,
        upload=upload,
        job=job,
        row_index=0,
        description="transfer from client",
        amount="500000.00",
        direction="INFLOW",
        currency="NGN",
        transaction_date="2026-08-17",
    )

    create_response = await client.post(
        "/internal/tax-reports",
        headers={"X-Internal-API-Key": "test-internal-key"},
        json={"profile_id": profile["id"], "tax_year": 2026, "upload_ids": [str(upload.id)]},
    )
    original = create_response.json()
    submit_response = await client.post(
        f"/internal/tax-reports/{original['id']}/supplemental-inputs",
        headers={"X-Internal-API-Key": "test-internal-key"},
        json={"currency": "NGN", "wht_credit_amount": "25.00"},
    )
    latest = submit_response.json()["report"]

    response = await client.post(
        f"/internal/tax-reports/{original['id']}/supplemental-inputs",
        headers={"X-Internal-API-Key": "test-internal-key"},
        json={"currency": "NGN", "wht_credit_amount": "25.00"},
    )
    assert response.status_code == 409
    body = response.json()
    assert body["code"] == "NON_LATEST_REPORT"
    assert body["latest_report_id"] == latest["id"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("payload", "expected_code", "expected_field"),
    [
        ({"currency": "NGN", "vat_taxable_base_amount": "not-a-number"}, "INVALID_DECIMAL", "vat_taxable_base_amount"),
        ({"currency": "NGN", "vat_taxable_base_amount": "-1.00"}, "NEGATIVE_VALUE_NOT_ALLOWED", "vat_taxable_base_amount"),
        ({"currency": "NGN", "vat_taxable_base_amount": "1000000000000.01"}, "VALUE_OUT_OF_RANGE", "vat_taxable_base_amount"),
        ({"currency": "USD", "vat_taxable_base_amount": "100.00"}, "INPUT_CURRENCY_MISMATCH", "currency"),
        ({"currency": "NGN", "unexpected_amount": "1.00"}, "UNKNOWN_INPUT_FIELD", "unexpected_amount"),
        ({"vat_taxable_base_amount": "100.00"}, "MISSING_REQUIRED_FIELD", "currency"),
    ],
)
async def test_submit_supplemental_inputs_returns_explicit_validation_errors(
    client,
    db_session,
    payload: dict[str, object],
    expected_code: str,
    expected_field: str,
) -> None:
    profile = await _create_company_profile(client, display_name="Validation Inputs Ltd")
    upload, job = await _create_upload_and_job(db_session, name="validation-inputs.csv")
    await _seed_manual_classified_transaction(
        db_session,
        upload=upload,
        job=job,
        row_index=0,
        description="software service sale",
        amount="500000.00",
        direction="INFLOW",
        currency="NGN",
        transaction_date="2026-08-19",
        classification_label="VATABLE_SUPPLY",
        classification_type="INCOME",
        tax_tag="VAT_APPLICABLE",
        vat_flag=True,
    )

    create_response = await client.post(
        "/internal/tax-reports",
        headers={"X-Internal-API-Key": "test-internal-key"},
        json={"profile_id": profile["id"], "tax_year": 2026, "upload_ids": [str(upload.id)]},
    )
    report = create_response.json()

    response = await client.post(
        f"/internal/tax-reports/{report['id']}/supplemental-inputs",
        headers={"X-Internal-API-Key": "test-internal-key"},
        json=payload,
    )
    assert response.status_code == 422
    body = response.json()
    assert body["code"] == expected_code
    assert body["field"] == expected_field
    if expected_code == "VALUE_OUT_OF_RANGE":
        assert body["max_value"] == "1000000000000.00"
    if expected_code == "INPUT_CURRENCY_MISMATCH":
        assert body["expected_currency"] == "NGN"
        assert body["actual_currency"] == "USD"


@pytest.mark.asyncio
async def test_report_creation_supports_individual_profiles(client, db_session) -> None:
    profile_response = await _create_profile(
        client,
        display_name="Solo Trader",
        taxpayer_type="INDIVIDUAL",
    )
    upload, job = await _create_upload_and_job(db_session, name="individual.csv")
    await _seed_manual_classified_transaction(
        db_session,
        upload=upload,
        job=job,
        row_index=1,
        description="Consulting income",
        amount="500000.00",
        direction="INFLOW",
        currency="NGN",
        transaction_date="2026-01-10",
        classification_label="INCOME",
        classification_type="INCOME",
        tax_tag="TAXABLE",
    )
    await _seed_manual_classified_transaction(
        db_session,
        upload=upload,
        job=job,
        row_index=2,
        description="Office rent",
        amount="100000.00",
        direction="OUTFLOW",
        currency="NGN",
        transaction_date="2026-01-11",
        classification_label="RENT",
        classification_type="EXPENSE",
        tax_tag="NON_TAXABLE",
    )
    response = await client.post(
        "/internal/tax-reports",
        headers={"X-Internal-API-Key": "test-internal-key"},
        json={
            "profile_id": profile_response["id"],
            "tax_year": 2026,
            "upload_ids": [str(upload.id)],
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["profile_taxpayer_type"] == "INDIVIDUAL"
    assert body["status"] == "complete"
    assert body["pit_payable"] == "32000.00"
    assert body["cit_payable"] == "0.00"


@pytest.mark.asyncio
async def test_latest_lineage_constraint_prevents_dual_latest_reports(db_session) -> None:
    profile = TaxpayerProfile(
        display_name="Constraint Ltd",
        taxpayer_type="COMPANY",
        residency_status="RESIDENT",
        base_currency="NGN",
    )
    db_session.add(profile)
    await db_session.commit()

    lineage_id = uuid4()
    db_session.add_all(
        [
            TaxReport(
                lineage_id=lineage_id,
                profile_id=profile.id,
                profile_display_name=profile.display_name,
                profile_taxpayer_type=profile.taxpayer_type,
                profile_residency_status=profile.residency_status,
                profile_tin=profile.tin,
                profile_base_currency=profile.base_currency,
                tax_year=2026,
                policy_code="ng_2026_v1",
                status="complete",
                supplemental_inputs_json={},
                missing_inputs_json=[],
                breakdown_json={},
                explanation_markdown="ok",
                is_latest=True,
            ),
            TaxReport(
                lineage_id=lineage_id,
                profile_id=profile.id,
                profile_display_name=profile.display_name,
                profile_taxpayer_type=profile.taxpayer_type,
                profile_residency_status=profile.residency_status,
                profile_tin=profile.tin,
                profile_base_currency=profile.base_currency,
                tax_year=2026,
                policy_code="ng_2026_v1",
                status="complete",
                supplemental_inputs_json={},
                missing_inputs_json=[],
                breakdown_json={},
                explanation_markdown="ok",
                is_latest=True,
            ),
        ]
    )
    with pytest.raises(Exception):
        await db_session.commit()


async def _create_complete_company_report(
    client,
    db_session,
    *,
    display_name: str = "Export Ready Ltd",
) -> tuple[dict, StatementUpload, IngestionJob, dict]:
    profile = await _create_company_profile(client, display_name=display_name)
    upload, job = await _create_upload_and_job(db_session, name=f"{uuid4().hex}.csv")
    await _seed_manual_classified_transaction(
        db_session,
        upload=upload,
        job=job,
        row_index=0,
        description="consulting revenue received",
        amount="500000.00",
        direction="INFLOW",
        currency="NGN",
        transaction_date="2026-09-01",
        classification_label="INCOME",
        classification_type="INCOME",
        tax_tag="TAXABLE",
    )
    report_response = await client.post(
        "/internal/tax-reports",
        headers={"X-Internal-API-Key": "test-internal-key"},
        json={
            "profile_id": profile["id"],
            "tax_year": 2026,
            "upload_ids": [str(upload.id)],
        },
    )
    assert report_response.status_code == 200
    report_body = report_response.json()
    assert report_body["status"] == "complete"
    return profile, upload, job, report_body


@pytest.mark.asyncio
async def test_tax_report_export_queues_processes_and_downloads_bundle(
    client,
    db_session,
    queue_client,
    session_manager,
    storage_client,
    test_settings,
) -> None:
    profile, _upload, _job, report_body = await _create_complete_company_report(client, db_session)

    patch_response = await client.patch(
        f"/internal/taxpayer-profiles/{profile['id']}",
        headers={"X-Internal-API-Key": "test-internal-key"},
        json={"display_name": "Updated Profile Name"},
    )
    assert patch_response.status_code == 200

    create_response = await client.post(
        f"/internal/tax-reports/{report_body['id']}/exports",
        headers={
            "X-Internal-API-Key": "test-internal-key",
            "X-Actor-ID": "exporter-1",
            "X-Request-ID": "export-001",
        },
    )
    assert create_response.status_code == 200
    create_body = create_response.json()
    assert create_body["status"] == "queued"
    assert create_body["export_version"] == "report-export-v1"
    assert len(queue_client.export_jobs) == 1

    await process_tax_report_export(
        export_id=UUID(queue_client.export_jobs[0]),
        session_manager=session_manager,
        storage_client=storage_client,
        settings=test_settings,
        worker_id="worker-export-test",
    )

    status_response = await client.get(
        f"/internal/tax-report-exports/{create_body['id']}",
        headers={
            "X-Internal-API-Key": "test-internal-key",
            "X-Actor-ID": "exporter-1",
        },
    )
    assert status_response.status_code == 200
    status_body = status_response.json()
    assert status_body["status"] == "completed"
    assert status_body["bundle_size_bytes"] is not None
    assert status_body["bundle_sha256"] is not None

    download_response = await client.get(
        f"/internal/tax-report-exports/{create_body['id']}/download",
        headers={
            "X-Internal-API-Key": "test-internal-key",
            "X-Actor-ID": "exporter-1",
        },
    )
    assert download_response.status_code == 200
    assert download_response.headers["content-type"] == "application/zip"
    assert download_response.headers["content-length"] == str(len(download_response.content))
    assert download_response.headers["etag"] == f'"{status_body["bundle_sha256"]}"'

    with ZipFile(BytesIO(download_response.content)) as archive:
        assert archive.namelist() == [
            "manifest.json",
            "report.json",
            "report_items.csv",
            "report.pdf",
        ]
        manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
        assert manifest["export_version"] == "report-export-v1"
        assert manifest["csv_schema_version"] == "report-items-v1"
        assert manifest["report_snapshot_hash"]
        assert manifest["bundle_content_sha256"]

        report_payload = json.loads(archive.read("report.json").decode("utf-8"))
        assert report_payload["report"]["profile_snapshot"]["display_name"] == "Export Ready Ltd"

        csv_lines = archive.read("report_items.csv").decode("utf-8").splitlines()
        assert csv_lines[0] == "# schema_version=report-items-v1"

        with pdfplumber.open(BytesIO(archive.read("report.pdf"))) as pdf:
            pdf_text = "\n".join(page.extract_text() or "" for page in pdf.pages)
        assert "This report is system-generated and not a statutory filing form." in pdf_text


@pytest.mark.asyncio
async def test_tax_report_export_reuses_existing_active_and_completed_export(
    client,
    db_session,
    queue_client,
    session_manager,
    storage_client,
    test_settings,
) -> None:
    _profile, _upload, _job, report_body = await _create_complete_company_report(client, db_session)

    first_response = await client.post(
        f"/internal/tax-reports/{report_body['id']}/exports",
        headers={"X-Internal-API-Key": "test-internal-key", "X-Actor-ID": "exporter-1"},
    )
    assert first_response.status_code == 200
    first_export_id = first_response.json()["id"]
    assert len(queue_client.export_jobs) == 1

    second_response = await client.post(
        f"/internal/tax-reports/{report_body['id']}/exports",
        headers={"X-Internal-API-Key": "test-internal-key", "X-Actor-ID": "exporter-2"},
    )
    assert second_response.status_code == 200
    assert second_response.json()["id"] == first_export_id
    assert len(queue_client.export_jobs) == 1

    await process_tax_report_export(
        export_id=UUID(queue_client.export_jobs[0]),
        session_manager=session_manager,
        storage_client=storage_client,
        settings=test_settings,
        worker_id="worker-export-test",
    )

    completed_response = await client.post(
        f"/internal/tax-reports/{report_body['id']}/exports",
        headers={"X-Internal-API-Key": "test-internal-key", "X-Actor-ID": "exporter-3"},
    )
    assert completed_response.status_code == 200
    assert completed_response.json()["id"] == first_export_id
    assert len(queue_client.export_jobs) == 1


@pytest.mark.asyncio
async def test_tax_report_export_rejects_incomplete_and_stale_reports(
    client,
    db_session,
) -> None:
    profile = await _create_company_profile(client, display_name="Incomplete Export Ltd")
    upload, job = await _create_upload_and_job(db_session, name="incomplete-export.csv")
    await _seed_transaction(
        db_session,
        upload=upload,
        job=job,
        row_index=0,
        description="transfer between accounts",
        amount="1000.00",
        direction="INFLOW",
        currency="NGN",
        transaction_date="2026-08-01",
    )
    incomplete_response = await client.post(
        "/internal/tax-reports",
        headers={"X-Internal-API-Key": "test-internal-key"},
        json={
            "profile_id": profile["id"],
            "tax_year": 2026,
            "upload_ids": [str(upload.id)],
        },
    )
    assert incomplete_response.status_code == 200
    export_incomplete = await client.post(
        f"/internal/tax-reports/{incomplete_response.json()['id']}/exports",
        headers={"X-Internal-API-Key": "test-internal-key", "X-Actor-ID": "exporter-1"},
    )
    assert export_incomplete.status_code == 409
    assert export_incomplete.json()["code"] == "REPORT_NOT_EXPORTABLE"

    _profile, _upload, _job, complete_report = await _create_complete_company_report(client, db_session, display_name="Stale Export Ltd")
    report = await db_session.get(TaxReport, UUID(complete_report["id"]))
    assert report is not None
    report.is_stale = True
    await db_session.commit()
    export_stale = await client.post(
        f"/internal/tax-reports/{complete_report['id']}/exports",
        headers={"X-Internal-API-Key": "test-internal-key", "X-Actor-ID": "exporter-1"},
    )
    assert export_stale.status_code == 409
    assert export_stale.json()["code"] == "REPORT_NOT_EXPORTABLE"


@pytest.mark.asyncio
async def test_failed_export_can_be_retried_with_new_export_row(
    client,
    db_session,
    queue_client,
    session_manager,
    storage_client,
    test_settings,
) -> None:
    _profile, _upload, _job, report_body = await _create_complete_company_report(client, db_session, display_name="Retry Export Ltd")

    create_response = await client.post(
        f"/internal/tax-reports/{report_body['id']}/exports",
        headers={"X-Internal-API-Key": "test-internal-key", "X-Actor-ID": "exporter-1"},
    )
    assert create_response.status_code == 200
    first_export_id = UUID(create_response.json()["id"])

    original_upload_bytes = storage_client.upload_bytes

    async def fail_once(*, key: str, data: bytes, content_type: str) -> None:
        storage_client.upload_bytes = original_upload_bytes  # type: ignore[method-assign]
        raise RuntimeError("storage write failed")

    storage_client.upload_bytes = fail_once  # type: ignore[method-assign]
    await process_tax_report_export(
        export_id=first_export_id,
        session_manager=session_manager,
        storage_client=storage_client,
        settings=test_settings,
        worker_id="worker-export-test",
    )

    failed_export = await db_session.get(TaxReportExport, first_export_id)
    assert failed_export is not None
    assert failed_export.status == TaxReportExportStatus.FAILED.value

    retry_response = await client.post(
        f"/internal/tax-reports/{report_body['id']}/exports",
        headers={"X-Internal-API-Key": "test-internal-key", "X-Actor-ID": "exporter-2"},
    )
    assert retry_response.status_code == 200
    assert retry_response.json()["id"] != str(first_export_id)
    assert len(queue_client.export_jobs) == 2


@pytest.mark.asyncio
async def test_stale_running_export_is_reenqueued(
    client,
    db_session,
    queue_client,
) -> None:
    _profile, _upload, _job, report_body = await _create_complete_company_report(client, db_session, display_name="Running Export Ltd")
    export = TaxReportExport(
        report_id=UUID(report_body["id"]),
        export_version="report-export-v1",
        status=TaxReportExportStatus.RUNNING.value,
        actor_id="exporter-1",
        request_id="running-1",
        started_at=datetime.now(UTC).replace(year=2025),
    )
    db_session.add(export)
    await db_session.commit()

    response = await client.post(
        f"/internal/tax-reports/{report_body['id']}/exports",
        headers={"X-Internal-API-Key": "test-internal-key", "X-Actor-ID": "exporter-2"},
    )
    assert response.status_code == 200
    assert response.json()["id"] == str(export.id)
    assert queue_client.export_jobs == [str(export.id)]


@pytest.mark.asyncio
async def test_export_download_rejects_bundle_size_mismatch(
    client,
    db_session,
    queue_client,
    session_manager,
    storage_client,
    test_settings,
) -> None:
    _profile, _upload, _job, report_body = await _create_complete_company_report(client, db_session, display_name="Corrupt Export Ltd")

    create_response = await client.post(
        f"/internal/tax-reports/{report_body['id']}/exports",
        headers={"X-Internal-API-Key": "test-internal-key", "X-Actor-ID": "exporter-1"},
    )
    assert create_response.status_code == 200
    export_id = UUID(create_response.json()["id"])

    await process_tax_report_export(
        export_id=export_id,
        session_manager=session_manager,
        storage_client=storage_client,
        settings=test_settings,
        worker_id="worker-export-test",
    )

    export = await db_session.get(TaxReportExport, export_id)
    assert export is not None
    assert export.bundle_storage_key is not None
    storage_client.objects[export.bundle_storage_key] = storage_client.objects[export.bundle_storage_key][:-1]

    response = await client.get(
        f"/internal/tax-report-exports/{export_id}/download",
        headers={"X-Internal-API-Key": "test-internal-key", "X-Actor-ID": "exporter-1"},
    )
    assert response.status_code == 500
    assert response.json()["code"] == "EXPORT_SIZE_MISMATCH"
