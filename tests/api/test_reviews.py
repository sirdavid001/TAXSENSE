from __future__ import annotations

import json
import logging
from datetime import date, timezone, datetime
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, OperationalError

from taxsense_nigeria.classifier.models import TransactionInput
from taxsense_nigeria.db.models import (
    ClassifierRun,
    IngestionJob,
    JobStatus,
    ReviewAction,
    StatementUpload,
    Transaction,
    TransactionReviewEvent,
    UploadStatus,
)
from taxsense_nigeria.db.repository import ClassifierRunRepository
from taxsense_nigeria.db.upload_repository import UploadRepository
from taxsense_nigeria.service.classification_service import ClassificationService
from taxsense_nigeria.service.normalization import compute_transaction_hash
from taxsense_nigeria.service.review_utils import build_effective_classification_hash


def _headers(*, actor_id: str = "reviewer-1", request_id: str | None = None) -> dict[str, str]:
    headers = {
        "X-Internal-API-Key": "test-internal-key",
        "X-Actor-ID": actor_id,
    }
    if request_id is not None:
        headers["X-Request-ID"] = request_id
    return headers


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
) -> tuple[Transaction, ClassifierRun]:
    service = ClassificationService(repository=ClassifierRunRepository(db_session))
    run = await service.classify_and_persist(
        transaction=TransactionInput(
            description_masked=description,
            amount=float(Decimal(amount)),
            direction=direction,
            currency=currency,
            date=transaction_date,
        )
    )
    transaction = Transaction(
        upload_id=upload.id,
        ingestion_job_id=job.id,
        classifier_run_id=run.id,
        row_index=row_index,
        transaction_hash=compute_transaction_hash(
            transaction_date=date.fromisoformat(transaction_date),
            amount=Decimal(amount),
            description_raw=description,
        ),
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
    return transaction, run


async def _create_ambiguous_transaction(db_session, *, name: str = "review.csv") -> tuple[StatementUpload, IngestionJob, Transaction, ClassifierRun]:
    upload, job = await _create_upload_and_job(db_session, name=name)
    transaction, run = await _seed_transaction(
        db_session,
        upload=upload,
        job=job,
        row_index=0,
        description="transfer between accounts",
        amount="200000.00",
        direction="INFLOW",
        currency="NGN",
        transaction_date="2026-08-01",
    )
    assert run.requires_user_input is True
    return upload, job, transaction, run


@pytest.mark.asyncio
async def test_review_approve_as_is_creates_manual_run_and_clears_issue(client, db_session) -> None:
    upload, _job, transaction, original_run = await _create_ambiguous_transaction(db_session)

    issues_before = await client.get("/internal/review-issues", headers=_headers())
    assert issues_before.status_code == 200
    assert [item["transaction_id"] for item in issues_before.json()["items"]] == [str(transaction.id)]
    assert issues_before.json()["items"][0]["classification"]["classification_origin"] == "AUTO"

    upload_before = await client.get(f"/internal/uploads/{upload.id}", headers={"X-Internal-API-Key": "test-internal-key"})
    assert upload_before.status_code == 200
    assert upload_before.json()["review_required_rows_count"] == 1

    response = await client.post(
        f"/internal/transactions/{transaction.id}/review",
        headers=_headers(request_id="review-approve-1"),
        json={"action": "APPROVE_AS_IS", "note": "  Fix transfer  "},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["request_id"] == "review-approve-1"
    assert body["idempotent"] is False
    assert body["item"]["review_required"] is False
    assert body["item"]["classification"]["classification_origin"] == "MANUAL"

    await db_session.refresh(transaction)
    assert transaction.review_required is False
    assert transaction.classifier_run_id != original_run.id

    manual_run = await db_session.get(ClassifierRun, UUID(body["item"]["classifier_run_id"]))
    assert manual_run is not None
    assert manual_run.origin == "MANUAL"
    assert manual_run.source_classifier_run_id == original_run.id
    assert manual_run.requires_user_input is False

    review_events = await db_session.execute(
        select(TransactionReviewEvent).where(TransactionReviewEvent.transaction_id == transaction.id)
    )
    events = review_events.scalars().all()
    assert len(events) == 1
    assert events[0].prior_classifier_run_id == original_run.id
    assert events[0].resulting_classifier_run_id == manual_run.id

    issues_after = await client.get("/internal/review-issues", headers=_headers())
    assert issues_after.status_code == 200
    assert issues_after.json()["items"] == []

    upload_after = await client.get(f"/internal/uploads/{upload.id}", headers={"X-Internal-API-Key": "test-internal-key"})
    assert upload_after.status_code == 200
    assert upload_after.json()["review_required_rows_count"] == 0


@pytest.mark.asyncio
async def test_review_override_marks_report_stale_and_recompute_uses_manual_classification(
    client,
    db_session,
) -> None:
    profile = await client.post(
        "/internal/taxpayer-profiles",
        headers={"X-Internal-API-Key": "test-internal-key"},
        json={
            "display_name": "Review Report Ltd",
            "taxpayer_type": "COMPANY",
            "residency_status": "RESIDENT",
            "base_currency": "NGN",
        },
    )
    assert profile.status_code == 200
    profile_id = profile.json()["id"]

    upload, _job, transaction, _run = await _create_ambiguous_transaction(db_session, name="stale.csv")

    initial_report = await client.post(
        "/internal/tax-reports",
        headers={"X-Internal-API-Key": "test-internal-key"},
        json={
            "profile_id": profile_id,
            "tax_year": 2026,
            "upload_ids": [str(upload.id)],
        },
    )
    assert initial_report.status_code == 200
    initial_report_body = initial_report.json()
    assert initial_report_body["status"] == "incomplete"
    assert initial_report_body["is_stale"] is False

    review_response = await client.post(
        f"/internal/transactions/{transaction.id}/review",
        headers=_headers(request_id="review-override-1"),
        json={
            "action": "OVERRIDE",
            "note": "Override to income",
            "override": {
                "classification_label": "INCOME",
                "type": "INCOME",
                "tax_tag": "TAXABLE",
                "vat_flag": False,
                "wht_applicable": False,
                "why_classified": "Confirmed customer receipt",
            },
        },
    )
    assert review_response.status_code == 200
    assert review_response.json()["item"]["classification"]["classification_label"] == "INCOME"

    stale_report = await client.get(
        f"/internal/tax-reports/{initial_report_body['id']}",
        headers={"X-Internal-API-Key": "test-internal-key"},
    )
    assert stale_report.status_code == 200
    stale_body = stale_report.json()
    assert stale_body["is_stale"] is True
    assert stale_body["stale_reason"] == "CLASSIFICATION_CHANGED"
    assert stale_body["stale_marked_at"] is not None

    history_response = await client.get(
        f"/internal/transactions/{transaction.id}/review-history",
        headers=_headers(),
    )
    assert history_response.status_code == 200
    assert history_response.json()["items"][0]["resulting_classification"]["classification_label"] == "INCOME"

    recompute_response = await client.post(
        f"/internal/tax-reports/{initial_report_body['id']}/recompute",
        headers={"X-Internal-API-Key": "test-internal-key"},
        json={},
    )
    assert recompute_response.status_code == 200
    recomputed_body = recompute_response.json()
    assert recomputed_body["status"] == "complete"
    assert recomputed_body["total_income"] == "200000.00"
    assert recomputed_body["is_stale"] is False
    assert recomputed_body["stale_reason"] is None


@pytest.mark.asyncio
async def test_bulk_review_is_atomic_and_request_id_replay_is_idempotent(client, db_session) -> None:
    upload, job = await _create_upload_and_job(db_session, name="bulk.csv")
    transaction_one, _ = await _seed_transaction(
        db_session,
        upload=upload,
        job=job,
        row_index=0,
        description="transfer between accounts",
        amount="150000.00",
        direction="INFLOW",
        currency="NGN",
        transaction_date="2026-08-02",
    )
    transaction_two, _ = await _seed_transaction(
        db_session,
        upload=upload,
        job=job,
        row_index=1,
        description="transfer between accounts",
        amount="160000.00",
        direction="INFLOW",
        currency="NGN",
        transaction_date="2026-08-03",
    )

    response = await client.post(
        "/internal/transactions/reviews/bulk",
        headers=_headers(request_id="bulk-review-1"),
        json={
            "transaction_ids": [str(transaction_one.id), str(transaction_two.id)],
            "action": "APPROVE_AS_IS",
            "note": "Shared review",
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["idempotent"] is False
    assert len(body["items"]) == 2
    assert body["review_group_id"] is not None

    replay = await client.post(
        "/internal/transactions/reviews/bulk",
        headers=_headers(request_id="bulk-review-1"),
        json={
            "transaction_ids": [str(transaction_one.id), str(transaction_two.id)],
            "action": "APPROVE_AS_IS",
            "note": "Shared review",
        },
    )
    assert replay.status_code == 200
    replay_body = replay.json()
    assert replay_body["idempotent"] is True
    assert replay_body["review_group_id"] == body["review_group_id"]

    event_count = await db_session.scalar(select(func.count()).select_from(TransactionReviewEvent))
    assert event_count == 2
    manual_run_count = await db_session.scalar(
        select(func.count()).select_from(ClassifierRun).where(ClassifierRun.origin == "MANUAL")
    )
    assert manual_run_count == 2


@pytest.mark.asyncio
async def test_note_normalization_makes_retry_idempotent(client, db_session) -> None:
    _upload, _job, transaction, _run = await _create_ambiguous_transaction(db_session, name="normalize.csv")

    first = await client.post(
        f"/internal/transactions/{transaction.id}/review",
        headers=_headers(request_id="normalize-1"),
        json={"action": "APPROVE_AS_IS", "note": " Fix rent "},
    )
    assert first.status_code == 200

    second = await client.post(
        f"/internal/transactions/{transaction.id}/review",
        headers=_headers(request_id="normalize-2"),
        json={"action": "APPROVE_AS_IS", "note": "fix   rent"},
    )
    assert second.status_code == 200
    assert second.json()["idempotent"] is True

    event_count = await db_session.scalar(
        select(func.count()).select_from(TransactionReviewEvent).where(TransactionReviewEvent.transaction_id == transaction.id)
    )
    assert event_count == 1


@pytest.mark.asyncio
async def test_non_idempotent_review_of_resolved_transaction_returns_conflict(client, db_session) -> None:
    _upload, _job, transaction, _run = await _create_ambiguous_transaction(db_session, name="resolved.csv")

    first = await client.post(
        f"/internal/transactions/{transaction.id}/review",
        headers=_headers(request_id="resolved-1"),
        json={"action": "APPROVE_AS_IS", "note": "Fix transfer"},
    )
    assert first.status_code == 200

    second = await client.post(
        f"/internal/transactions/{transaction.id}/review",
        headers=_headers(request_id="resolved-2"),
        json={"action": "APPROVE_AS_IS", "note": "Different note"},
    )
    assert second.status_code == 409
    assert second.json()["error"] == "already_resolved"


@pytest.mark.asyncio
async def test_invalid_override_combination_is_rejected(client, db_session) -> None:
    _upload, _job, transaction, _run = await _create_ambiguous_transaction(db_session, name="invalid.csv")

    response = await client.post(
        f"/internal/transactions/{transaction.id}/review",
        headers=_headers(request_id="invalid-override"),
        json={
            "action": "OVERRIDE",
            "note": "Bad override",
            "override": {
                "classification_label": "INCOME",
                "type": "EXPENSE",
                "tax_tag": "TAXABLE",
                "vat_flag": False,
                "wht_applicable": False,
                "why_classified": "Invalid combination",
            },
        },
    )
    assert response.status_code == 422
    assert response.json()["error"] == "invalid_override"


@pytest.mark.asyncio
async def test_empty_bulk_payload_returns_400(client) -> None:
    response = await client.post(
        "/internal/transactions/reviews/bulk",
        headers=_headers(request_id="empty-bulk"),
        json={"transaction_ids": [], "action": "APPROVE_AS_IS"},
    )
    assert response.status_code == 400
    assert response.json()["error"] == "empty_review_payload"


@pytest.mark.asyncio
async def test_note_length_limit_is_validated(client, db_session) -> None:
    _upload, _job, transaction, _run = await _create_ambiguous_transaction(db_session, name="long-note.csv")
    response = await client.post(
        f"/internal/transactions/{transaction.id}/review",
        headers=_headers(request_id="long-note"),
        json={"action": "APPROVE_AS_IS", "note": "x" * 1001},
    )
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_lock_timeout_returns_retryable_conflict(client, db_session, monkeypatch) -> None:
    _upload, _job, transaction, _run = await _create_ambiguous_transaction(db_session, name="timeout.csv")

    async def raise_timeout(*args, **kwargs):
        raise OperationalError("SELECT 1", {}, Exception("database is locked"))

    monkeypatch.setattr("taxsense_nigeria.db.review_repository.ReviewRepository.get_transaction_states", raise_timeout)
    response = await client.post(
        f"/internal/transactions/{transaction.id}/review",
        headers=_headers(request_id="timeout-review"),
        json={"action": "APPROVE_AS_IS", "note": "Retry later"},
    )
    assert response.status_code == 409
    assert response.json()["error"] == "review_lock_timeout"
    assert response.json()["retryable"] is True


@pytest.mark.asyncio
async def test_audit_and_metric_logs_emitted_for_successful_review(client, db_session, caplog) -> None:
    _upload, _job, transaction, _run = await _create_ambiguous_transaction(db_session, name="logs.csv")
    caplog.set_level(logging.INFO)

    response = await client.post(
        f"/internal/transactions/{transaction.id}/review",
        headers=_headers(request_id="logs-review"),
        json={"action": "APPROVE_AS_IS", "note": "Fix transfer"},
    )
    assert response.status_code == 200

    payloads = []
    for record in caplog.records:
        try:
            payloads.append(json.loads(record.getMessage()))
        except json.JSONDecodeError:
            continue
    assert any(payload.get("event") == "classification_review" for payload in payloads)
    assert any(payload.get("metric") == "classification_review_success_total" for payload in payloads)


@pytest.mark.asyncio
async def test_manual_depth_guard_emits_audit_signal(client, db_session, caplog) -> None:
    upload, job, transaction, source_run = await _create_ambiguous_transaction(db_session, name="depth.csv")
    previous_run = source_run
    for index in range(5):
        manual_run = ClassifierRun(
            description_masked=previous_run.description_masked,
            amount=previous_run.amount,
            direction=previous_run.direction,
            currency=previous_run.currency,
            transaction_date=previous_run.transaction_date,
            self_transfer_hint=previous_run.self_transfer_hint,
            business_context_hint=previous_run.business_context_hint,
            merchant_pattern_hint=previous_run.merchant_pattern_hint,
            classification_label=previous_run.classification_label,
            classification_type=previous_run.classification_type,
            tax_tag=previous_run.tax_tag,
            vat_flag=previous_run.vat_flag,
            wht_applicable=previous_run.wht_applicable,
            confidence=Decimal("1.00"),
            why_classified=previous_run.why_classified,
            requires_user_input=False,
            decision_trace=[f"synthetic-manual={index}"],
            origin="MANUAL",
            source_classifier_run_id=previous_run.id,
            effective_classification_hash=previous_run.effective_classification_hash,
            classifier_version="manual-review-v1",
            prompt_version="manual-review-v1",
            classified_at=datetime.now(timezone.utc),
        )
        db_session.add(manual_run)
        await db_session.flush()
        previous_run = manual_run

    transaction.classifier_run_id = previous_run.id
    transaction.review_required = True
    await db_session.commit()

    caplog.set_level(logging.INFO)
    response = await client.post(
        f"/internal/transactions/{transaction.id}/review",
        headers=_headers(request_id="depth-review"),
        json={"action": "APPROVE_AS_IS", "note": "Resolve deep manual chain"},
    )
    assert response.status_code == 200

    payloads = []
    for record in caplog.records:
        try:
            payloads.append(json.loads(record.getMessage()))
        except json.JSONDecodeError:
            continue
    assert any(payload.get("event") == "classification_review_depth_warning" for payload in payloads)


@pytest.mark.asyncio
async def test_review_issue_query_plan_uses_partial_index(db_session) -> None:
    upload, job = await _create_upload_and_job(db_session, name="plan.csv")
    await _seed_transaction(
        db_session,
        upload=upload,
        job=job,
        row_index=0,
        description="transfer between accounts",
        amount="200000.00",
        direction="INFLOW",
        currency="NGN",
        transaction_date="2026-08-04",
    )
    repository = UploadRepository(db_session)
    plan_lines = await repository.explain_review_issues_query_plan()
    assert any("idx_review_issues_active" in line or "USING INDEX" in line for line in plan_lines)


@pytest.mark.asyncio
async def test_classifier_run_constraints_reject_invalid_states(db_session) -> None:
    _upload, _job, transaction, source_run = await _create_ambiguous_transaction(db_session, name="constraints.csv")
    source_values = {
        "description_masked": source_run.description_masked,
        "amount": source_run.amount,
        "direction": source_run.direction,
        "currency": source_run.currency,
        "transaction_date": source_run.transaction_date,
        "self_transfer_hint": source_run.self_transfer_hint,
        "business_context_hint": source_run.business_context_hint,
        "merchant_pattern_hint": source_run.merchant_pattern_hint,
        "classification_label": source_run.classification_label,
        "classification_type": source_run.classification_type,
        "tax_tag": source_run.tax_tag,
        "vat_flag": source_run.vat_flag,
        "wht_applicable": source_run.wht_applicable,
        "why_classified": source_run.why_classified,
    }

    invalid_manual = ClassifierRun(
        description_masked=source_values["description_masked"],
        amount=source_values["amount"],
        direction=source_values["direction"],
        currency=source_values["currency"],
        transaction_date=source_values["transaction_date"],
        self_transfer_hint=source_values["self_transfer_hint"],
        business_context_hint=source_values["business_context_hint"],
        merchant_pattern_hint=source_values["merchant_pattern_hint"],
        classification_label=source_values["classification_label"],
        classification_type=source_values["classification_type"],
        tax_tag=source_values["tax_tag"],
        vat_flag=source_values["vat_flag"],
        wht_applicable=source_values["wht_applicable"],
        confidence=Decimal("1.00"),
        why_classified=source_values["why_classified"],
        requires_user_input=False,
        decision_trace=["invalid-manual"],
        origin="MANUAL",
        source_classifier_run_id=None,
        effective_classification_hash="x" * 64,
        classifier_version="manual-review-v1",
        prompt_version="manual-review-v1",
        classified_at=datetime.now(timezone.utc),
    )
    db_session.add(invalid_manual)
    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()

    invalid_hash = ClassifierRun(
        description_masked=source_values["description_masked"],
        amount=source_values["amount"],
        direction=source_values["direction"],
        currency=source_values["currency"],
        transaction_date=source_values["transaction_date"],
        self_transfer_hint=source_values["self_transfer_hint"],
        business_context_hint=source_values["business_context_hint"],
        merchant_pattern_hint=source_values["merchant_pattern_hint"],
        classification_label=source_values["classification_label"],
        classification_type=source_values["classification_type"],
        tax_tag=source_values["tax_tag"],
        vat_flag=source_values["vat_flag"],
        wht_applicable=source_values["wht_applicable"],
        confidence=Decimal("0.50"),
        why_classified=source_values["why_classified"],
        requires_user_input=True,
        decision_trace=["invalid-hash"],
        origin="AUTO",
        source_classifier_run_id=None,
        effective_classification_hash="short",
        classifier_version="spec-v4",
        prompt_version="spec-v4",
        classified_at=datetime.now(timezone.utc),
    )
    db_session.add(invalid_hash)
    with pytest.raises(IntegrityError):
        await db_session.commit()


def test_effective_classification_hash_is_stable() -> None:
    left = build_effective_classification_hash(
        classification_label="INCOME",
        classification_type="INCOME",
        tax_tag="TAXABLE",
        vat_flag=False,
        wht_applicable=False,
        why_classified=" Customer receipt ",
    )
    right = build_effective_classification_hash(
        classification_label="INCOME",
        classification_type="INCOME",
        tax_tag="TAXABLE",
        vat_flag=False,
        wht_applicable=False,
        why_classified="Customer   receipt",
    )
    assert left == right
    assert len(left) == 64
