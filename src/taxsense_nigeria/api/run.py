from __future__ import annotations

import os

import uvicorn

from taxsense_nigeria.config import get_settings


def main() -> None:
    settings = get_settings()
    host = os.getenv("HOST", "0.0.0.0")
    port = int(os.getenv("PORT", "8000"))
    uvicorn.run(
        "taxsense_nigeria.api.app:create_app",
        factory=True,
        host=host,
        port=port,
        reload=settings.app_env == "development",
    )


if __name__ == "__main__":  # pragma: no cover
    main()
