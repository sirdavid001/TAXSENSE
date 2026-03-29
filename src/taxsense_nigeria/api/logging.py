from __future__ import annotations

import json
import logging
from typing import Any


def configure_logging(level: str) -> None:
    root_logger = logging.getLogger()
    if not root_logger.handlers:
        logging.basicConfig(level=getattr(logging, level.upper(), logging.INFO))
    root_logger.setLevel(getattr(logging, level.upper(), logging.INFO))


def log_event(logger_name: str, event: str, **fields: Any) -> None:
    logger = logging.getLogger(logger_name)
    payload = {"event": event, **fields}
    logger.info(json.dumps(payload, default=str, sort_keys=True))


def log_metric(metric_name: str, *, value: int | float = 1, **fields: Any) -> None:
    log_event(
        "taxsense.metrics",
        "metric",
        metric=metric_name,
        value=value,
        **fields,
    )
