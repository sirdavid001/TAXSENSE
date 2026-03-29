from __future__ import annotations

import json
import sys
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from taxsense_nigeria.api.app import create_app  # noqa: E402
from taxsense_nigeria.config import Settings  # noqa: E402
from taxsense_nigeria.db.base import Base  # noqa: E402
from taxsense_nigeria.db.session import DatabaseSessionManager  # noqa: E402


@dataclass
class InMemoryStorageClient:
    objects: dict[str, bytes] = field(default_factory=dict)
    upload_calls: int = 0
    download_calls: int = 0
    put_json_calls: int = 0
    health_checks: int = 0

    async def upload_bytes(self, *, key: str, data: bytes, content_type: str) -> None:
        self.upload_calls += 1
        self.objects[key] = data

    async def download_bytes(self, *, key: str) -> bytes:
        self.download_calls += 1
        return self.objects[key]

    async def put_json(self, *, key: str, payload: dict) -> None:
        self.put_json_calls += 1
        self.objects[key] = json.dumps(payload).encode("utf-8")

    async def check_bucket_access(self) -> None:
        self.health_checks += 1

    async def close(self) -> None:
        return None


@dataclass
class RecordingQueueClient:
    jobs: list[tuple[str, str]] = field(default_factory=list)
    export_jobs: list[str] = field(default_factory=list)
    ping_calls: int = 0

    async def enqueue_statement_ingest(self, *, upload_id: str, job_id: str) -> None:
        self.jobs.append((upload_id, job_id))

    async def enqueue_tax_report_export(self, *, export_id: str) -> None:
        self.export_jobs.append(export_id)

    async def ping(self) -> None:
        self.ping_calls += 1

    async def close(self) -> None:
        return None


@pytest.fixture
def test_settings(tmp_path: Path) -> Settings:
    db_path = tmp_path / "taxsense.sqlite3"
    return Settings(
        APP_ENV="testing",
        DATABASE_URL=f"sqlite+aiosqlite:///{db_path}",
        INTERNAL_API_KEY="test-internal-key",
        LOG_LEVEL="INFO",
        REDIS_URL="redis://localhost:6379/0",
        S3_BUCKET="test-bucket",
        S3_REGION="us-east-1",
        MAX_UPLOAD_SIZE_MB=1,
        MAX_ROWS_LIMIT=50000,
        PDF_TEXT_DENSITY_THRESHOLD=75,
        JOB_LOCK_TIMEOUT_MINUTES=10,
        MAX_CONCURRENT_CLASSIFICATION_CHUNKS_PER_WORKER=2,
    )


@pytest.fixture
def storage_client() -> InMemoryStorageClient:
    return InMemoryStorageClient()


@pytest.fixture
def queue_client() -> RecordingQueueClient:
    return RecordingQueueClient()


@pytest_asyncio.fixture
async def session_manager(test_settings: Settings) -> AsyncIterator[DatabaseSessionManager]:
    manager = DatabaseSessionManager(test_settings.database_url)
    async with manager.engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    try:
        yield manager
    finally:
        await manager.dispose()


@pytest_asyncio.fixture
async def db_session(session_manager: DatabaseSessionManager) -> AsyncIterator[AsyncSession]:
    factory = async_sessionmaker(bind=session_manager.engine, expire_on_commit=False, class_=AsyncSession)
    async with factory() as session:
        try:
            yield session
        finally:
            await session.rollback()


@pytest_asyncio.fixture
async def app(
    test_settings: Settings,
    session_manager: DatabaseSessionManager,
    storage_client: InMemoryStorageClient,
    queue_client: RecordingQueueClient,
):
    return create_app(
        settings=test_settings,
        session_manager=session_manager,
        storage_client=storage_client,
        queue_client=queue_client,
    )


@pytest_asyncio.fixture
async def client(app) -> AsyncIterator[AsyncClient]:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as async_client:
        yield async_client
