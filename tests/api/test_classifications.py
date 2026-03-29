from __future__ import annotations

import pytest


@pytest.mark.asyncio
async def test_post_classification_returns_public_contract_only(client) -> None:
    response = await client.post(
        "/internal/classifications",
        headers={"X-Internal-API-Key": "test-internal-key"},
        json={
            "description_masked": "office rent payment",
            "amount": 300000,
            "direction": "OUTFLOW",
            "currency": "NGN",
            "date": "2026-03-01",
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["classification_label"] == "RENT"
    assert "decision_trace" not in body
    assert response.headers["X-Request-ID"]


@pytest.mark.asyncio
async def test_missing_internal_api_key_returns_401(client) -> None:
    response = await client.post(
        "/internal/classifications",
        json={
            "description_masked": "transfer from client",
            "amount": 500000,
            "direction": "INFLOW",
            "currency": "NGN",
            "date": "2026-01-05",
        },
    )
    assert response.status_code == 401
    assert response.json()["error"] == "missing_internal_api_key"


@pytest.mark.asyncio
async def test_wrong_internal_api_key_returns_403(client) -> None:
    response = await client.post(
        "/internal/classifications",
        headers={"X-Internal-API-Key": "wrong-key"},
        json={
            "description_masked": "transfer from client",
            "amount": 500000,
            "direction": "INFLOW",
            "currency": "NGN",
            "date": "2026-01-05",
        },
    )
    assert response.status_code == 403
    assert response.json()["error"] == "invalid_internal_api_key"


@pytest.mark.asyncio
async def test_invalid_payload_returns_422(client) -> None:
    response = await client.post(
        "/internal/classifications",
        headers={"X-Internal-API-Key": "test-internal-key"},
        json={
            "description_masked": "   ",
            "amount": 500000,
            "direction": "BAD",
            "currency": "NGN",
            "date": "bad-date",
        },
    )
    assert response.status_code == 422
    assert response.json()["error"] == "validation_error"


@pytest.mark.asyncio
async def test_admin_retrieval_returns_internal_audit_record(client) -> None:
    create_response = await client.post(
        "/internal/classifications",
        headers={"X-Internal-API-Key": "test-internal-key"},
        json={
            "description_masked": "consultancy fee received",
            "amount": 600000,
            "direction": "INFLOW",
            "currency": "NGN",
            "date": "2026-02-17",
        },
    )
    assert create_response.status_code == 200

    list_response = await client.get(
        "/internal/classifications",
        headers={"X-Internal-API-Key": "test-internal-key"},
    )
    assert list_response.status_code == 200
    body = list_response.json()
    assert len(body["items"]) == 1
    run_id = body["items"][0]["id"]

    get_response = await client.get(
        f"/internal/classifications/{run_id}",
        headers={"X-Internal-API-Key": "test-internal-key"},
    )
    assert get_response.status_code == 200
    audit = get_response.json()
    assert audit["public_result"]["classification_label"] == "CONSULTANCY"
    assert any(entry.startswith("final: CONSULTANCY") for entry in audit["decision_trace"])
