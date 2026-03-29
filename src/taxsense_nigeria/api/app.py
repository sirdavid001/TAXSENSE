from __future__ import annotations

import time
from contextlib import asynccontextmanager
from contextlib import suppress
from uuid import uuid4

from fastapi.encoders import jsonable_encoder
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from taxsense_nigeria.api.logging import configure_logging, log_event
from taxsense_nigeria.api.routes.classifications import router as classifications_router
from taxsense_nigeria.api.routes.health import router as health_router
from taxsense_nigeria.api.routes.reviews import router as reviews_router
from taxsense_nigeria.api.routes.tax import router as tax_router
from taxsense_nigeria.api.routes.ui import UI_ASSETS_DIR, router as ui_router
from taxsense_nigeria.api.routes.uploads import router as uploads_router
from taxsense_nigeria.api.storage import S3StorageClient, StorageClient
from taxsense_nigeria.config import Settings, get_settings
from taxsense_nigeria.db.session import DatabaseSessionManager
from taxsense_nigeria.workers.queue import ArqQueueClient, QueueClient


def _validate_settings(settings: Settings) -> None:
    if not settings.database_url:
        raise RuntimeError("DATABASE_URL must be configured")
    if settings.auth_mode in {"internal_api_key", "dual"} and not settings.internal_api_key:
        raise RuntimeError("INTERNAL_API_KEY must be configured")
    if settings.bearer_auth_enabled and not settings.jwt_secret:
        raise RuntimeError("JWT_SECRET must be configured when bearer auth is enabled")
    if settings.requires_external_ingestion_dependencies:
        if not settings.redis_url:
            raise RuntimeError("REDIS_URL must be configured")
        if not settings.s3_bucket:
            raise RuntimeError("S3_BUCKET must be configured")


def create_app(
    settings: Settings | None = None,
    session_manager: DatabaseSessionManager | None = None,
    storage_client: StorageClient | None = None,
    queue_client: QueueClient | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    _validate_settings(settings)
    configure_logging(settings.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        try:
            yield
        finally:
            await app.state.session_manager.dispose()
            if hasattr(app.state.storage_client, "close"):
                with suppress(Exception):
                    await app.state.storage_client.close()
            if hasattr(app.state.queue_client, "close"):
                with suppress(Exception):
                    await app.state.queue_client.close()

    app = FastAPI(
        title="TaxSense Nigeria Internal Classifier",
        docs_url=None if settings.is_production else "/docs",
        redoc_url=None if settings.is_production else "/redoc",
        openapi_url=None if settings.is_production else "/openapi.json",
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.session_manager = session_manager or DatabaseSessionManager(settings.database_url)
    app.state.storage_client = storage_client or S3StorageClient(settings)
    app.state.queue_client = queue_client or ArqQueueClient(settings)

    @app.middleware("http")
    async def request_context(request: Request, call_next):
        request_id = request.headers.get("X-Request-ID") or str(uuid4())
        request.state.request_id = request_id
        start = time.perf_counter()
        log_event(
            "taxsense.api",
            "request.start",
            method=request.method,
            path=request.url.path,
            request_id=request_id,
        )
        try:
            response = await call_next(request)
        except Exception as exc:
            duration_ms = round((time.perf_counter() - start) * 1000, 2)
            log_event(
                "taxsense.api",
                "request.error",
                method=request.method,
                path=request.url.path,
                request_id=request_id,
                duration_ms=duration_ms,
                error=str(exc),
            )
            raise
        duration_ms = round((time.perf_counter() - start) * 1000, 2)
        response.headers["X-Request-ID"] = request_id
        log_event(
            "taxsense.api",
            "request.complete",
            method=request.method,
            path=request.url.path,
            request_id=request_id,
            status_code=response.status_code,
            duration_ms=duration_ms,
        )
        return response

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        request_id = getattr(request.state, "request_id", None)
        details = jsonable_encoder(exc.errors())
        log_event(
            "taxsense.api",
            "request.validation_error",
            path=request.url.path,
            request_id=request_id,
            errors=details,
        )
        return JSONResponse(
            status_code=422,
            content={"error": "validation_error", "message": "Request validation failed", "details": details},
        )

    @app.exception_handler(HTTPException)
    async def http_exception_handler(request: Request, exc: HTTPException) -> JSONResponse:
        detail = exc.detail
        if isinstance(detail, dict):
            content = detail
        else:
            content = {"error": "http_error", "message": str(detail)}
        return JSONResponse(status_code=exc.status_code, content=content)

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        request_id = getattr(request.state, "request_id", None)
        log_event(
            "taxsense.api",
            "request.unhandled_exception",
            path=request.url.path,
            request_id=request_id,
            error=str(exc),
        )
        return JSONResponse(
            status_code=500,
            content={"error": "classifier_service_failure", "message": "Internal server error"},
        )

    app.include_router(health_router)
    app.include_router(classifications_router)
    app.include_router(reviews_router)
    app.include_router(tax_router)
    app.include_router(uploads_router)
    app.include_router(ui_router)
    app.mount("/ui/assets", StaticFiles(directory=UI_ASSETS_DIR), name="ui-assets")
    return app
