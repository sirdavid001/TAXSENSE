from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass

import jwt
from jwt import InvalidTokenError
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


@dataclass(frozen=True, slots=True)
class AuthenticatedPrincipal:
    auth_method: str
    actor_id: str | None
    roles: frozenset[str]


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


def _unauthorized(error: str, message: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail={"error": error, "message": message},
    )


def _forbidden(error: str, message: str, **context: object) -> HTTPException:
    detail: dict[str, object] = {"error": error, "message": message}
    detail.update(context)
    return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=detail)


def _extract_bearer_token(authorization: str | None) -> str | None:
    if authorization is None:
        return None
    parts = authorization.strip().split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
        raise _unauthorized("invalid_authorization_header", "Authorization must use the Bearer scheme")
    return parts[1].strip()


def _coerce_roles(value: object) -> frozenset[str]:
    if value is None:
        return frozenset()
    if isinstance(value, str):
        values = [value]
    elif isinstance(value, list):
        values = value
    else:
        raise _unauthorized("invalid_bearer_token", "JWT roles claim must be a string or list of strings")
    normalized: set[str] = set()
    for item in values:
        if not isinstance(item, str) or not item.strip():
            raise _unauthorized("invalid_bearer_token", "JWT roles claim must contain non-empty strings")
        normalized.add(item.strip().lower())
    return frozenset(normalized)


def _decode_bearer_token(token: str, settings: Settings) -> AuthenticatedPrincipal:
    decode_kwargs: dict[str, object] = {"algorithms": [settings.jwt_algorithm]}
    if settings.jwt_audience:
        decode_kwargs["audience"] = settings.jwt_audience
    else:
        decode_kwargs["options"] = {"verify_aud": False}
    if settings.jwt_issuer:
        decode_kwargs["issuer"] = settings.jwt_issuer
    try:
        payload = jwt.decode(token, settings.jwt_secret, **decode_kwargs)
    except InvalidTokenError as exc:
        raise _unauthorized("invalid_bearer_token", f"Bearer token validation failed: {exc}") from exc

    actor_id = payload.get(settings.jwt_actor_id_claim)
    if not isinstance(actor_id, str) or not actor_id.strip():
        raise _unauthorized(
            "invalid_bearer_token",
            f"Bearer token is missing the {settings.jwt_actor_id_claim} claim",
        )
    roles = _coerce_roles(payload.get(settings.jwt_roles_claim))
    return AuthenticatedPrincipal(
        auth_method="bearer_jwt",
        actor_id=actor_id.strip(),
        roles=roles,
    )


async def get_authenticated_principal(
    x_internal_api_key: str | None = Header(default=None, alias="X-Internal-API-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
    settings: Settings = Depends(get_settings_dependency),
) -> AuthenticatedPrincipal:
    bearer_token = _extract_bearer_token(authorization)

    if settings.auth_mode == "bearer_jwt":
        if bearer_token is None:
            raise _unauthorized("missing_bearer_token", "Authorization: Bearer <token> is required")
        return _decode_bearer_token(bearer_token, settings)

    if settings.auth_mode == "dual" and bearer_token is not None:
        return _decode_bearer_token(bearer_token, settings)

    if x_internal_api_key is None:
        raise _unauthorized("missing_internal_api_key", "X-Internal-API-Key is required")
    if x_internal_api_key != settings.internal_api_key:
        raise _forbidden("invalid_internal_api_key", "Invalid internal API key")
    return AuthenticatedPrincipal(auth_method="internal_api_key", actor_id=None, roles=frozenset())


async def require_internal_api_key(
    _principal: AuthenticatedPrincipal = Depends(get_authenticated_principal),
) -> None:
    return None


async def require_actor_context(
    principal: AuthenticatedPrincipal = Depends(get_authenticated_principal),
    x_actor_id: str | None = Header(default=None, alias="X-Actor-ID"),
    settings: Settings = Depends(get_settings_dependency),
) -> ActorContext:
    if principal.auth_method == "bearer_jwt":
        token_actor_id = principal.actor_id or ""
        if x_actor_id is not None and x_actor_id.strip() and x_actor_id.strip() != token_actor_id:
            raise _forbidden(
                "actor_identity_mismatch",
                "X-Actor-ID must match the authenticated bearer token subject",
                actor_id=x_actor_id.strip(),
                authenticated_actor_id=token_actor_id,
            )
        return ActorContext(actor_id=token_actor_id, roles=principal.roles, roles_enforced=True)

    roles_map = settings.internal_actor_roles_map
    if x_actor_id is None or not x_actor_id.strip():
        if not roles_map:
            return ActorContext(actor_id="", roles=frozenset(), roles_enforced=False)
        raise _unauthorized("missing_actor_id", "X-Actor-ID is required")

    actor_id = x_actor_id.strip()
    if not roles_map:
        return ActorContext(actor_id=actor_id, roles=frozenset(), roles_enforced=False)

    actor_roles = roles_map.get(actor_id)
    if actor_roles is None:
        raise _forbidden(
            "unknown_actor_id",
            "Actor is not authorized for this environment",
            actor_id=actor_id,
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
        raise _forbidden(
            "insufficient_actor_role",
            "Actor lacks a required role for this operation",
            actor_id=actor.actor_id,
            required_roles=list(normalized_required_roles),
            actor_roles=sorted(actor.roles),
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
