from __future__ import annotations

import argparse
import asyncio
import json
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

import uvicorn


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

    async def upload_bytes(self, *, key: str, data: bytes, content_type: str) -> None:
        self.objects[key] = data

    async def download_bytes(self, *, key: str) -> bytes:
        return self.objects[key]

    async def put_json(self, *, key: str, payload: dict) -> None:
        self.objects[key] = json.dumps(payload).encode("utf-8")

    async def check_bucket_access(self) -> None:
        return None

    async def close(self) -> None:
        return None


@dataclass
class RecordingQueueClient:
    jobs: list[tuple[str, str]] = field(default_factory=list)
    export_jobs: list[str] = field(default_factory=list)

    async def enqueue_statement_ingest(self, *, upload_id: str, job_id: str) -> None:
        self.jobs.append((upload_id, job_id))

    async def enqueue_tax_report_export(self, *, export_id: str) -> None:
        self.export_jobs.append(export_id)

    async def ping(self) -> None:
        return None

    async def close(self) -> None:
        return None


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the operator UI against an in-memory test backend.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    return parser.parse_args()


def build_settings() -> Settings:
    db_path = Path(tempfile.gettempdir()) / "taxsense-ui-e2e.sqlite3"
    return Settings(
        APP_ENV="testing",
        DATABASE_URL=f"sqlite+aiosqlite:///{db_path}",
        AUTH_MODE="internal_api_key",
        INTERNAL_API_KEY="test-internal-key",
        LOG_LEVEL="INFO",
        REDIS_URL="redis://localhost:6379/0",
        S3_BUCKET="test-bucket",
        S3_REGION="us-east-1",
        MAX_UPLOAD_SIZE_MB=5,
        MAX_ROWS_LIMIT=50000,
        PDF_TEXT_DENSITY_THRESHOLD=75,
        JOB_LOCK_TIMEOUT_MINUTES=10,
        MAX_CONCURRENT_CLASSIFICATION_CHUNKS_PER_WORKER=2,
    )


def main() -> None:
    args = parse_args()
    settings = build_settings()
    session_manager = DatabaseSessionManager(settings.database_url)
    asyncio.run(_prepare_database(session_manager))
    app = create_app(
        settings=settings,
        session_manager=session_manager,
        storage_client=InMemoryStorageClient(),
        queue_client=RecordingQueueClient(),
    )
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


async def _prepare_database(session_manager: DatabaseSessionManager) -> None:
    async with session_manager.engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)


if __name__ == "__main__":
    main()
