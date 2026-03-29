from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass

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


@dataclass(frozen=True, slots=True)
class ActorContext:
    actor_id: str
    roles: frozenset[str]
    roles_enforced: bool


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


async def require_actor_context(
    x_actor_id: str | None = Header(default=None, alias="X-Actor-ID"),
    settings: Settings = Depends(get_settings_dependency),
) -> ActorContext:
    roles_map = settings.internal_actor_roles_map
    if x_actor_id is None or not x_actor_id.strip():
        if not roles_map:
            return ActorContext(actor_id="", roles=frozenset(), roles_enforced=False)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"error": "missing_actor_id", "message": "X-Actor-ID is required"},
        )

    actor_id = x_actor_id.strip()
    if not roles_map:
        return ActorContext(actor_id=actor_id, roles=frozenset(), roles_enforced=False)

    actor_roles = roles_map.get(actor_id)
    if actor_roles is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error": "unknown_actor_id",
                "message": "Actor is not authorized for this environment",
                "actor_id": actor_id,
            },
        )
    return ActorContext(actor_id=actor_id, roles=actor_roles, roles_enforced=True)


async def require_actor_id(
    actor: ActorContext = Depends(require_actor_context),
) -> str:
    return actor.actor_id


def require_roles(*required_roles: str):
    normalized_required_roles = tuple(role.strip().lower() for role in required_roles if role.strip())
    if not normalized_required_roles:
        raise ValueError("require_roles requires at least one role")

    async def dependency(
        actor: ActorContext = Depends(require_actor_context),
    ) -> ActorContext:
        if not actor.roles_enforced:
            return actor
        if "admin" in actor.roles or actor.roles.intersection(normalized_required_roles):
            return actor
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error": "insufficient_actor_role",
                "message": "Actor lacks a required role for this operation",
                "actor_id": actor.actor_id,
                "required_roles": list(normalized_required_roles),
                "actor_roles": sorted(actor.roles),
            },
        )

    return dependency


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
