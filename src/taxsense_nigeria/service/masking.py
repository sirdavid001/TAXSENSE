from __future__ import annotations

import re


ACCOUNT_NUMBER_PATTERN = re.compile(r"\b\d{8,}\b")
REFERENCE_PATTERN = re.compile(r"\b[A-Z0-9]{10,}\b", re.IGNORECASE)


def mask_sensitive_description(description: str) -> str:
    masked = ACCOUNT_NUMBER_PATTERN.sub("[ACCOUNT]", description)
    masked = REFERENCE_PATTERN.sub("[REFERENCE]", masked)
    return " ".join(masked.split())
