from __future__ import annotations

from contextlib import AbstractContextManager

import pytest

from taxsense_nigeria.service.parsers.pdf_parser import PdfParseError, parse_pdf_statement


class _FakePage:
    def __init__(self, text: str) -> None:
        self._text = text

    def extract_text(self) -> str:
        return self._text


class _FakePdf(AbstractContextManager):
    def __init__(self, texts: list[str]) -> None:
        self.pages = [_FakePage(text) for text in texts]

    def __exit__(self, exc_type, exc, tb) -> None:
        return None


def test_scanned_pdf_is_rejected(monkeypatch) -> None:
    monkeypatch.setattr(
        "taxsense_nigeria.service.parsers.pdf_parser.pdfplumber.open",
        lambda *_args, **_kwargs: _FakePdf(["", "   "]),
    )
    with pytest.raises(PdfParseError) as exc:
        parse_pdf_statement(b"%PDF", text_density_threshold=75)
    assert str(exc.value) == "unsupported_scanned_pdf"
