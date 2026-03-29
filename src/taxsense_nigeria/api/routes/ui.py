from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse


UI_ROOT = Path(__file__).resolve().parent.parent / "ui"
UI_INDEX_PATH = UI_ROOT / "index.html"
UI_ASSETS_DIR = UI_ROOT / "assets"


router = APIRouter(include_in_schema=False)


@router.get("/ui", response_class=HTMLResponse)
async def operator_ui() -> HTMLResponse:
    return HTMLResponse(UI_INDEX_PATH.read_text(encoding="utf-8"))


@router.get("/ui/meta.json")
async def operator_ui_meta(request: Request) -> JSONResponse:
    default_api_base_url = str(request.base_url).rstrip("/")
    return JSONResponse(
        {
            "app_env": request.app.state.settings.app_env,
            "default_api_base_url": default_api_base_url,
        }
    )
