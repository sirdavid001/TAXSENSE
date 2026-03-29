from __future__ import annotations

import asyncio

from fastapi import APIRouter, Request, Response, status

from taxsense_nigeria.api.schemas import (
    DependencyCheckResponse,
    DependencyErrorResponse,
    HealthResponse,
    ReadinessChecksResponse,
    ReadinessResponse,
)


router = APIRouter(tags=["health"])
READINESS_CHECK_TIMEOUT_SECONDS = 2.0


async def _run_readiness_check(
    *,
    check,
    error_code: str,
    error_prefix: str,
) -> DependencyCheckResponse:
    try:
        await asyncio.wait_for(check(), timeout=READINESS_CHECK_TIMEOUT_SECONDS)
    except asyncio.TimeoutError:
        return DependencyCheckResponse(
            status="failed",
            error=DependencyErrorResponse(
                code=error_code,
                message=f"{error_prefix} timed out after {READINESS_CHECK_TIMEOUT_SECONDS:.0f} seconds",
            ),
        )
    except Exception as exc:  # pragma: no cover - exercised via API tests
        return DependencyCheckResponse(
            status="failed",
            error=DependencyErrorResponse(
                code=error_code,
                message=f"{error_prefix}: {exc}",
            ),
        )
    return DependencyCheckResponse(status="ok")


@router.get("/health", response_model=HealthResponse)
async def healthcheck() -> HealthResponse:
    return HealthResponse(status="ok")


@router.get("/ready", response_model=ReadinessResponse, response_model_exclude_none=True)
async def readiness(request: Request, response: Response) -> ReadinessResponse:
    session_manager = request.app.state.session_manager
    queue_client = request.app.state.queue_client
    storage_client = request.app.state.storage_client

    database_check, redis_check, storage_check = await asyncio.gather(
        _run_readiness_check(
            check=session_manager.ping,
            error_code="database_unavailable",
            error_prefix="Database connectivity check failed",
        ),
        _run_readiness_check(
            check=queue_client.ping,
            error_code="redis_unavailable",
            error_prefix="Redis connectivity check failed",
        ),
        _run_readiness_check(
            check=storage_client.check_bucket_access,
            error_code="storage_unavailable",
            error_prefix="Storage bucket accessibility check failed",
        ),
    )
    checks = ReadinessChecksResponse(
        database=database_check,
        redis=redis_check,
        storage=storage_check,
    )
    is_ready = all(
        check.status == "ok"
        for check in (checks.database, checks.redis, checks.storage)
    )
    if not is_ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return ReadinessResponse(status="ready" if is_ready else "not_ready", checks=checks)
