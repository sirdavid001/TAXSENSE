from __future__ import annotations

import re
from io import BytesIO

import pdfplumber

from taxsense_nigeria.service.parsers.base import ParsedRow, ParsedStatement


DATE_PATTERN = re.compile(r"^\s*(\d{4}-\d{2}-\d{2}|\d{2}/\d{2}/\d{4}|\d{2}-\d{2}-\d{4})\s+")
AMOUNT_PATTERN = re.compile(r"(-?\d[\d,]*\.?\d{0,2})$")


class PdfParseError(ValueError):
    pass


def _average_text_density(page_texts: list[str]) -> float:
    if not page_texts:
        return 0.0
    total = sum(len(re.sub(r"\s+", "", text)) for text in page_texts)
    return total / len(page_texts)


def parse_pdf_statement(file_bytes: bytes, *, text_density_threshold: int) -> ParsedStatement:
    rows: list[ParsedRow] = []
    page_texts: list[str] = []
    with pdfplumber.open(BytesIO(file_bytes)) as pdf:
        for page in pdf.pages:
            text = page.extract_text() or ""
            page_texts.append(text)

    if _average_text_density(page_texts) < text_density_threshold:
        raise PdfParseError("unsupported_scanned_pdf")

    row_index = 0
    for page_text in page_texts:
        for line in page_text.splitlines():
            if not line.strip():
                continue
            date_match = DATE_PATTERN.match(line)
            amount_match = AMOUNT_PATTERN.search(line)
            if not date_match or not amount_match:
                continue
            date_value = date_match.group(1)
            amount_value = amount_match.group(1)
            description = line[date_match.end() : amount_match.start()].strip()
            rows.append(
                ParsedRow(
                    row_index=row_index,
                    date_value=date_value,
                    description=description,
                    amount=amount_value,
                    parser_confidence=0.8,
                    notes=["parsed_from_pdf_line"],
                )
            )
            row_index += 1

    if not rows:
        raise PdfParseError("pdf_parse_failed")

    return ParsedStatement(detected_format="PDF", rows=rows)
