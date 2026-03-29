from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from taxsense_nigeria.api.app import create_app
from taxsense_nigeria.config import Settings


class HealthyStorageClient:
    async def upload_bytes(self, *, key: str, data: bytes, content_type: str) -> None:
        return None

    async def download_bytes(self, *, key: str) -> bytes:
        return b""

    async def put_json(self, *, key: str, payload: dict) -> None:
        return None

    async def check_bucket_access(self) -> None:
        return None

    async def close(self) -> None:
        return None


class HealthyQueueClient:
    async def enqueue_statement_ingest(self, *, upload_id: str, job_id: str) -> None:
        return None

    async def enqueue_tax_report_export(self, *, export_id: str) -> None:
        return None

    async def ping(self) -> None:
        return None

    async def close(self) -> None:
        return None


@pytest.mark.asyncio
async def test_health_returns_ok(client) -> None:
    response = await client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


@pytest.mark.asyncio
async def test_ready_returns_ready_when_dependencies_connect(client) -> None:
    response = await client.get("/ready")
    assert response.status_code == 200
    assert response.json() == {
        "status": "ready",
        "checks": {
            "database": {"status": "ok"},
            "redis": {"status": "ok"},
            "storage": {"status": "ok"},
        },
    }


@pytest.mark.asyncio
async def test_ready_returns_503_when_database_unavailable(tmp_path: Path) -> None:
    broken_settings = Settings(
        APP_ENV="testing",
        DATABASE_URL=f"sqlite+aiosqlite:///{tmp_path / 'missing' / 'db.sqlite3'}",
        INTERNAL_API_KEY="test-internal-key",
        LOG_LEVEL="INFO",
    )
    app = create_app(
        settings=broken_settings,
        storage_client=HealthyStorageClient(),
        queue_client=HealthyQueueClient(),
    )
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as test_client:
        response = await test_client.get("/ready")
    await app.state.session_manager.dispose()
    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "not_ready"
    assert body["checks"]["database"]["error"]["code"] == "database_unavailable"
    assert body["checks"]["redis"] == {"status": "ok"}
    assert body["checks"]["storage"] == {"status": "ok"}


@pytest.mark.asyncio
async def test_ready_returns_503_when_redis_unavailable(client, queue_client) -> None:
    async def fail_ping() -> None:
        raise RuntimeError("redis down")

    queue_client.ping = fail_ping  # type: ignore[method-assign]
    response = await client.get("/ready")
    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "not_ready"
    assert body["checks"]["database"] == {"status": "ok"}
    assert body["checks"]["redis"]["error"]["code"] == "redis_unavailable"
    assert body["checks"]["storage"] == {"status": "ok"}


@pytest.mark.asyncio
async def test_ready_returns_503_when_storage_unavailable(client, storage_client) -> None:
    async def fail_bucket_access() -> None:
        raise RuntimeError("bucket missing")

    storage_client.check_bucket_access = fail_bucket_access  # type: ignore[method-assign]
    response = await client.get("/ready")
    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "not_ready"
    assert body["checks"]["database"] == {"status": "ok"}
    assert body["checks"]["redis"] == {"status": "ok"}
    assert body["checks"]["storage"]["error"]["code"] == "storage_unavailable"


@pytest.mark.asyncio
async def test_ready_timeout_surfaces_as_dependency_failure(client, queue_client, monkeypatch) -> None:
    monkeypatch.setattr(
        "taxsense_nigeria.api.routes.health.READINESS_CHECK_TIMEOUT_SECONDS",
        0.01,
    )

    async def slow_ping() -> None:
        await asyncio.sleep(0.05)

    queue_client.ping = slow_ping  # type: ignore[method-assign]
    response = await client.get("/ready")
    assert response.status_code == 503
    body = response.json()
    assert body["checks"]["redis"]["error"]["code"] == "redis_unavailable"
    assert "timed out" in body["checks"]["redis"]["error"]["message"]
