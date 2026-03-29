from __future__ import annotations

import json
from uuid import uuid4

import jwt
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from taxsense_nigeria.api.app import create_app
from taxsense_nigeria.config import Settings


@pytest_asyncio.fixture
async def role_client(test_settings, session_manager, storage_client, queue_client):
    settings = Settings(
        **(
            test_settings.model_dump(by_alias=True)
            | {
                "INTERNAL_ACTOR_ROLES_JSON": json.dumps(
                    {
                        "reader-1": ["read"],
                        "reviewer-1": ["review"],
                        "tax-1": ["tax"],
                        "exporter-1": ["export"],
                        "admin-1": ["admin"],
                    }
                )
            }
        )
    )
    app = create_app(
        settings=settings,
        session_manager=session_manager,
        storage_client=storage_client,
        queue_client=queue_client,
    )
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as async_client:
        yield async_client


@pytest_asyncio.fixture
async def bearer_client(test_settings, session_manager, storage_client, queue_client):
    settings = Settings(
        **(
            test_settings.model_dump(by_alias=True)
            | {
                "AUTH_MODE": "bearer_jwt",
                "JWT_SECRET": "test-jwt-secret-key-minimum-length-32",
                "JWT_ALGORITHM": "HS256",
            }
        )
    )
    app = create_app(
        settings=settings,
        session_manager=session_manager,
        storage_client=storage_client,
        queue_client=queue_client,
    )
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as async_client:
        yield async_client


@pytest.mark.asyncio
async def test_routes_remain_backward_compatible_without_role_map(client) -> None:
    response = await client.get(
        "/internal/review-issues",
        headers={
            "X-Internal-API-Key": "test-internal-key",
            "X-Actor-ID": "any-actor",
        },
    )
    assert response.status_code == 200


@pytest.mark.asyncio
async def test_unknown_actor_is_rejected_when_role_map_is_configured(role_client) -> None:
    response = await role_client.get(
        "/internal/review-issues",
        headers={
            "X-Internal-API-Key": "test-internal-key",
            "X-Actor-ID": "missing-actor",
        },
    )
    assert response.status_code == 403
    assert response.json()["error"] == "unknown_actor_id"


@pytest.mark.asyncio
async def test_insufficient_role_is_rejected(role_client) -> None:
    response = await role_client.get(
        "/internal/tax-reports",
        headers={
            "X-Internal-API-Key": "test-internal-key",
            "X-Actor-ID": "reader-1",
        },
    )
    assert response.status_code == 403
    body = response.json()
    assert body["error"] == "insufficient_actor_role"
    assert body["required_roles"] == ["tax"]
    assert body["actor_roles"] == ["read"]


@pytest.mark.asyncio
async def test_read_role_can_access_upload_browse(role_client) -> None:
    response = await role_client.get(
        "/internal/uploads",
        headers={
            "X-Internal-API-Key": "test-internal-key",
            "X-Actor-ID": "reader-1",
        },
    )
    assert response.status_code == 200
    assert response.json()["items"] == []


@pytest.mark.asyncio
async def test_admin_role_bypasses_specific_role_requirements(role_client) -> None:
    response = await role_client.get(
        f"/internal/tax-report-exports/{uuid4()}",
        headers={
            "X-Internal-API-Key": "test-internal-key",
            "X-Actor-ID": "admin-1",
        },
    )
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_bearer_token_auth_allows_role_scoped_access(bearer_client) -> None:
    token = jwt.encode(
        {"sub": "reader-1", "roles": ["read"]},
        "test-jwt-secret-key-minimum-length-32",
        algorithm="HS256",
    )
    response = await bearer_client.get(
        "/internal/uploads",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200
    assert response.json()["items"] == []


@pytest.mark.asyncio
async def test_bearer_token_rejects_actor_identity_mismatch(bearer_client) -> None:
    token = jwt.encode(
        {"sub": "reviewer-1", "roles": ["review"]},
        "test-jwt-secret-key-minimum-length-32",
        algorithm="HS256",
    )
    response = await bearer_client.get(
        "/internal/review-issues",
        headers={
            "Authorization": f"Bearer {token}",
            "X-Actor-ID": "other-actor",
        },
    )
    assert response.status_code == 403
    assert response.json()["error"] == "actor_identity_mismatch"


@pytest.mark.asyncio
async def test_bearer_token_rejects_insufficient_roles(bearer_client) -> None:
    token = jwt.encode(
        {"sub": "reader-1", "roles": ["read"]},
        "test-jwt-secret-key-minimum-length-32",
        algorithm="HS256",
    )
    response = await bearer_client.get(
        "/internal/review-issues",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 403
    assert response.json()["error"] == "insufficient_actor_role"
