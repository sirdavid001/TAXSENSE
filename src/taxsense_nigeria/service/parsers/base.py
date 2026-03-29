from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(slots=True)
class ParsedRow:
    row_index: int
    date_value: object
    description: object
    debit: object = None
    credit: object = None
    amount: object = None
    debit_credit_marker: str | None = None
    parser_confidence: float = 0.9
    notes: list[str] = field(default_factory=list)


@dataclass(slots=True)
class ParsedStatement:
    detected_format: str
    rows: list[ParsedRow]
    warnings: list[str] = field(default_factory=list)
    parser_version: str = "v1"
