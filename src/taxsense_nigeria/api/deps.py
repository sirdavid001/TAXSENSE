from __future__ import annotations

from collections.abc import AsyncIterator

from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from taxsense_nigeria.api.storage import StorageClient
from taxsense_nigeria.config import Settings
from taxsense_nigeria.db.repository import ClassifierRunRepository
from taxsense_nigeria.db.session import DatabaseSessionManager
from taxsense_nigeria.db.tax_repository import TaxRepository
from taxsense_nigeria.db.upload_repository import UploadRepository
from taxsense_nigeria.service.classification_service import ClassificationService
from taxsense_nigeria.service.review_service import ReviewService
from taxsense_nigeria.service.tax_service import TaxService
from taxsense_nigeria.service.upload_service import UploadService
from taxsense_nigeria.workers.queue import QueueClient


def get_settings_dependency(request: Request) -> Settings:
    return request.app.state.settings


def get_session_manager(request: Request) -> DatabaseSessionManager:
    return request.app.state.session_manager


def get_storage_client(request: Request) -> StorageClient:
    return request.app.state.storage_client


def get_queue_client(request: Request) -> QueueClient:
    return request.app.state.queue_client


async def get_db_session(request: Request) -> AsyncIterator[AsyncSession]:
    session_manager = get_session_manager(request)
    async with session_manager.session() as session:
        yield session


async def require_internal_api_key(
    x_internal_api_key: str | None = Header(default=None, alias="X-Internal-API-Key"),
    settings: Settings = Depends(get_settings_dependency),
) -> None:
    if x_internal_api_key is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"error": "missing_internal_api_key", "message": "X-Internal-API-Key is required"},
        )
    if x_internal_api_key != settings.internal_api_key:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"error": "invalid_internal_api_key", "message": "Invalid internal API key"},
        )


async def require_actor_id(
    x_actor_id: str | None = Header(default=None, alias="X-Actor-ID"),
) -> str:
    if x_actor_id is None or not x_actor_id.strip():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"error": "missing_actor_id", "message": "X-Actor-ID is required"},
        )
    return x_actor_id.strip()


async def get_classification_service(
    session: AsyncSession = Depends(get_db_session),
) -> ClassificationService:
    repository = ClassifierRunRepository(session)
    return ClassificationService(repository=repository)


async def get_upload_service(
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> UploadService:
    repository = UploadRepository(session)
    return UploadService(
        repository=repository,
        storage_client=get_storage_client(request),
        queue_client=get_queue_client(request),
        settings=get_settings_dependency(request),
    )


async def get_tax_service(
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> TaxService:
    return TaxService(
        session=session,
        storage_client=get_storage_client(request),
        queue_client=get_queue_client(request),
        settings=get_settings_dependency(request),
    )


async def get_review_service(
    session: AsyncSession = Depends(get_db_session),
) -> ReviewService:
    return ReviewService(session=session)
