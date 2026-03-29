from __future__ import annotations

from uuid import uuid4

import pytest

from taxsense_nigeria.workers import queue as worker_queue
from taxsense_nigeria.workers.tasks import statement_ingest, tax_report_export


@pytest.mark.asyncio
async def test_statement_ingest_delegates_to_process_function(monkeypatch) -> None:
    captured: dict = {}

    async def fake_process_statement_upload(**kwargs) -> None:
        captured.update(kwargs)

    monkeypatch.setattr(
        "taxsense_nigeria.workers.tasks.process_statement_upload",
        fake_process_statement_upload,
    )

    upload_id = uuid4()
    job_id = uuid4()
    ctx = {
        "session_manager": object(),
        "storage_client": object(),
        "settings": object(),
        "worker_id": "worker-test",
    }

    await statement_ingest(ctx, str(upload_id), str(job_id))

    assert captured["upload_id"] == upload_id
    assert captured["job_id"] == job_id
    assert captured["worker_id"] == "worker-test"


@pytest.mark.asyncio
async def test_tax_report_export_delegates_to_process_function(monkeypatch) -> None:
    captured: dict = {}

    async def fake_process_tax_report_export(**kwargs) -> None:
        captured.update(kwargs)

    monkeypatch.setattr(
        "taxsense_nigeria.workers.tasks.process_tax_report_export",
        fake_process_tax_report_export,
    )

    export_id = uuid4()
    ctx = {
        "session_manager": object(),
        "storage_client": object(),
        "settings": object(),
        "worker_id": "worker-test",
    }

    await tax_report_export(ctx, str(export_id))

    assert captured["export_id"] == export_id
    assert captured["worker_id"] == "worker-test"


@pytest.mark.asyncio
async def test_worker_startup_and_shutdown_manage_runtime_dependencies(monkeypatch, test_settings) -> None:
    created: dict = {}

    class FakeSessionManager:
        def __init__(self, database_url: str) -> None:
            created["database_url"] = database_url
            self.disposed = False

        async def dispose(self) -> None:
            self.disposed = True

    class FakeStorageClient:
        def __init__(self, settings) -> None:
            created["bucket"] = settings.s3_bucket
            self.closed = False

        async def close(self) -> None:
            self.closed = True

    monkeypatch.setattr(worker_queue, "get_settings", lambda: test_settings)
    monkeypatch.setattr(worker_queue, "DatabaseSessionManager", FakeSessionManager)
    monkeypatch.setattr(worker_queue, "S3StorageClient", FakeStorageClient)

    ctx: dict = {}
    await worker_queue.worker_startup(ctx)

    assert ctx["settings"] == test_settings
    assert ctx["worker_id"].startswith("arq-")
    assert created["database_url"] == test_settings.database_url
    assert created["bucket"] == test_settings.s3_bucket

    await worker_queue.worker_shutdown(ctx)

    assert ctx["session_manager"].disposed is True
    assert ctx["storage_client"].closed is True
