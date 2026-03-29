from __future__ import annotations

import json
from uuid import UUID

import pytest

from taxsense_nigeria.workers.tasks import process_statement_upload


CSV_CONTENT = b"""Date,Description,Debit,Credit\n2026-03-01,office rent payment,300000,\n2026-03-05,transfer from client,,500000\n"""


@pytest.mark.asyncio
async def test_upload_accepts_csv_and_queues_job(client, queue_client, storage_client) -> None:
    response = await client.post(
        "/internal/uploads",
        headers={"X-Internal-API-Key": "test-internal-key"},
        files={"file": ("statement.csv", CSV_CONTENT, "text/csv")},
        data={"source_format": "AUTO"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "queued"
    assert body["source_format"] == "CSV"
    assert len(queue_client.jobs) == 1
    assert storage_client.upload_calls == 1
    assert UUID(body["upload_id"])
    assert UUID(body["job_id"])


@pytest.mark.asyncio
async def test_upload_rejects_oversized_file_before_storage(client, storage_client) -> None:
    huge_payload = b"a" * (2 * 1024 * 1024)
    response = await client.post(
        "/internal/uploads",
        headers={"X-Internal-API-Key": "test-internal-key"},
        files={"file": ("statement.csv", huge_payload, "text/csv")},
        data={"source_format": "AUTO"},
    )
    assert response.status_code == 413
    assert response.json()["error"] == "payload_too_large"
    assert storage_client.upload_calls == 0


@pytest.mark.asyncio
async def test_transactions_hidden_until_job_terminal(client, queue_client) -> None:
    create = await client.post(
        "/internal/uploads",
        headers={"X-Internal-API-Key": "test-internal-key"},
        files={"file": ("statement.csv", CSV_CONTENT, "text/csv")},
        data={"source_format": "AUTO"},
    )
    upload_id = create.json()["upload_id"]
    response = await client.get(
        f"/internal/uploads/{upload_id}/transactions",
        headers={"X-Internal-API-Key": "test-internal-key"},
    )
    assert response.status_code == 409
    assert response.json()["error"] == "partial_visibility_blocked"
    assert len(queue_client.jobs) == 1


@pytest.mark.asyncio
async def test_duplicate_upload_is_flagged(client) -> None:
    first = await client.post(
        "/internal/uploads",
        headers={"X-Internal-API-Key": "test-internal-key"},
        files={"file": ("statement.csv", CSV_CONTENT, "text/csv")},
        data={"source_format": "AUTO"},
    )
    second = await client.post(
        "/internal/uploads",
        headers={"X-Internal-API-Key": "test-internal-key"},
        files={"file": ("statement.csv", CSV_CONTENT, "text/csv")},
        data={"source_format": "AUTO"},
    )
    assert first.status_code == 200
    assert second.status_code == 200
    assert second.json()["is_possible_duplicate"] is True
    assert second.json()["duplicate_of_upload_id"] == first.json()["upload_id"]


@pytest.mark.asyncio
async def test_csv_upload_processes_and_transactions_become_visible(
    client,
    queue_client,
    session_manager,
    storage_client,
    test_settings,
) -> None:
    create = await client.post(
        "/internal/uploads",
        headers={"X-Internal-API-Key": "test-internal-key"},
        files={"file": ("statement.csv", CSV_CONTENT, "text/csv")},
        data={"source_format": "AUTO"},
    )
    body = create.json()
    upload_id, job_id = queue_client.jobs[0]

    await process_statement_upload(
        upload_id=UUID(upload_id),
        job_id=UUID(job_id),
        session_manager=session_manager,
        storage_client=storage_client,
        settings=test_settings,
        worker_id="worker-test",
    )

    upload_response = await client.get(
        f"/internal/uploads/{body['upload_id']}",
        headers={"X-Internal-API-Key": "test-internal-key"},
    )
    assert upload_response.status_code == 200
    assert upload_response.json()["status"] == "completed"

    transactions_response = await client.get(
        f"/internal/uploads/{body['upload_id']}/transactions",
        headers={"X-Internal-API-Key": "test-internal-key"},
    )
    assert transactions_response.status_code == 200
    items = transactions_response.json()["items"]
    assert len(items) == 2
    assert all(item["is_active"] is True for item in items)
    assert {item["classification"]["classification_label"] for item in items} == {"RENT", "INCOME"}

    artifact_key = f"artifacts/{body['upload_id']}/parse_summary.json"
    summary = json.loads(storage_client.objects[artifact_key].decode("utf-8"))
    assert summary["parsed_rows"] == 2
    assert summary["failed_rows"] == 0
    assert summary["parser_version"] == "v1"


@pytest.mark.asyncio
async def test_upload_list_returns_created_uploads(client) -> None:
    first = await client.post(
        "/internal/uploads",
        headers={"X-Internal-API-Key": "test-internal-key"},
        files={"file": ("statement-a.csv", CSV_CONTENT, "text/csv")},
        data={"source_format": "AUTO"},
    )
    second = await client.post(
        "/internal/uploads",
        headers={"X-Internal-API-Key": "test-internal-key"},
        files={"file": ("statement-b.csv", CSV_CONTENT, "text/csv")},
        data={"source_format": "AUTO"},
    )

    response = await client.get(
        "/internal/uploads?limit=20&offset=0&status=queued",
        headers={"X-Internal-API-Key": "test-internal-key"},
    )

    assert response.status_code == 200
    body = response.json()
    returned_ids = [item["id"] for item in body["items"]]
    assert first.json()["upload_id"] in returned_ids
    assert second.json()["upload_id"] in returned_ids
    assert body["limit"] == 20
    assert body["offset"] == 0
    assert all(item["status"] == "queued" for item in body["items"])


@pytest.mark.asyncio
async def test_job_list_filters_by_upload_id(client) -> None:
    create = await client.post(
        "/internal/uploads",
        headers={"X-Internal-API-Key": "test-internal-key"},
        files={"file": ("statement.csv", CSV_CONTENT, "text/csv")},
        data={"source_format": "AUTO"},
    )
    upload_id = create.json()["upload_id"]
    job_id = create.json()["job_id"]

    response = await client.get(
        f"/internal/jobs?limit=20&offset=0&upload_id={upload_id}&status=queued",
        headers={"X-Internal-API-Key": "test-internal-key"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["limit"] == 20
    assert body["offset"] == 0
    assert [item["id"] for item in body["items"]] == [job_id]
    assert body["items"][0]["upload_id"] == upload_id
    assert body["items"][0]["status"] == "queued"
