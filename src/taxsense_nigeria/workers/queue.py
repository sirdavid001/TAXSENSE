from __future__ import annotations

from uuid import uuid4
from typing import Protocol

from arq import create_pool
from arq.connections import RedisSettings

from taxsense_nigeria.api.storage import S3StorageClient
from taxsense_nigeria.config import Settings
from taxsense_nigeria.config import get_settings
from taxsense_nigeria.db.session import DatabaseSessionManager
from taxsense_nigeria.workers.tasks import statement_ingest, tax_report_export


class QueueClient(Protocol):
    async def enqueue_statement_ingest(self, *, upload_id: str, job_id: str) -> None: ...
    async def enqueue_tax_report_export(self, *, export_id: str) -> None: ...

    async def ping(self) -> None: ...

    async def close(self) -> None: ...


class ArqQueueClient:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._pool = None

    def _redis_settings(self, *, for_readiness: bool = False) -> RedisSettings:
        redis_settings = RedisSettings.from_dsn(self.settings.redis_url)
        if for_readiness:
            redis_settings.conn_retries = 0
            redis_settings.conn_retry_delay = 0
        return redis_settings

    async def enqueue_statement_ingest(self, *, upload_id: str, job_id: str) -> None:
        if self._pool is None:
            self._pool = await create_pool(self._redis_settings())
        await self._pool.enqueue_job("statement_ingest", upload_id, job_id)

    async def enqueue_tax_report_export(self, *, export_id: str) -> None:
        if self._pool is None:
            self._pool = await create_pool(self._redis_settings())
        await self._pool.enqueue_job("tax_report_export", export_id)

    async def ping(self) -> None:
        if self._pool is not None:
            await self._pool.ping()
            return
        readiness_pool = await create_pool(self._redis_settings(for_readiness=True))
        try:
            await readiness_pool.ping()
        finally:
            await readiness_pool.close()

    async def close(self) -> None:
        if self._pool is not None:  # pragma: no cover - network dependent
            await self._pool.close()


async def worker_startup(ctx: dict) -> None:
    settings = get_settings()
    ctx["settings"] = settings
    ctx["worker_id"] = f"arq-{uuid4()}"
    ctx["session_manager"] = DatabaseSessionManager(settings.database_url)
    ctx["storage_client"] = S3StorageClient(settings)


async def worker_shutdown(ctx: dict) -> None:
    session_manager = ctx.get("session_manager")
    if session_manager is not None:
        await session_manager.dispose()

    storage_client = ctx.get("storage_client")
    if storage_client is not None:
        await storage_client.close()


class WorkerSettings:
    functions = [statement_ingest, tax_report_export]
    on_startup = worker_startup
    on_shutdown = worker_shutdown
    max_tries = 3
