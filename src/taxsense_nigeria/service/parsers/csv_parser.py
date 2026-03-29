from __future__ import annotations

from io import BytesIO

import pandas as pd

from taxsense_nigeria.service.parsers.base import ParsedRow, ParsedStatement


DATE_ALIASES = {"date", "transaction date", "posted date"}
DESCRIPTION_ALIASES = {"description", "narration", "details", "remarks"}
DEBIT_ALIASES = {"debit", "withdrawal"}
CREDIT_ALIASES = {"credit", "deposit"}
AMOUNT_ALIASES = {"amount"}


class CsvSchemaError(ValueError):
    pass


def _find_column(columns: list[str], aliases: set[str]) -> str | None:
    for column in columns:
        if column.lower().strip() in aliases:
            return column
    return None


def parse_csv_statement(file_bytes: bytes, *, max_rows_limit: int) -> ParsedStatement:
    dataframe = pd.read_csv(BytesIO(file_bytes))
    if len(dataframe.index) > max_rows_limit:
        raise CsvSchemaError("csv_limit_exceeded")

    columns = list(dataframe.columns)
    date_column = _find_column(columns, DATE_ALIASES)
    description_column = _find_column(columns, DESCRIPTION_ALIASES)
    debit_column = _find_column(columns, DEBIT_ALIASES)
    credit_column = _find_column(columns, CREDIT_ALIASES)
    amount_column = _find_column(columns, AMOUNT_ALIASES)

    if date_column is None or description_column is None:
        raise CsvSchemaError("csv_schema_unrecognized")
    if debit_column is None and credit_column is None and amount_column is None:
        raise CsvSchemaError("csv_schema_unrecognized")

    rows: list[ParsedRow] = []
    for index, row in enumerate(dataframe.to_dict(orient="records")):
        rows.append(
            ParsedRow(
                row_index=index,
                date_value=row.get(date_column),
                description=row.get(description_column),
                debit=row.get(debit_column) if debit_column else None,
                credit=row.get(credit_column) if credit_column else None,
                amount=row.get(amount_column) if amount_column else None,
                parser_confidence=0.95,
            )
        )

    return ParsedStatement(detected_format="CSV", rows=rows)
