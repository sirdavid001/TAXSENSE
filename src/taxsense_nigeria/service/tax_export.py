from __future__ import annotations

import csv
import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from io import BytesIO, StringIO
from typing import Any
from uuid import UUID
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from reportlab.lib.pagesizes import LETTER
from reportlab.pdfgen import canvas

from taxsense_nigeria.db.models import TaxReport, TaxReportExport
from taxsense_nigeria.db.tax_repository import ReportItemExportRow


EXPORT_VERSION = "report-export-v1"
CSV_SCHEMA_VERSION = "report-items-v1"
PDF_DISCLAIMER = "This report is system-generated and not a statutory filing form."
ZIP_MEMBER_ORDER = (
    "manifest.json",
    "report.json",
    "report_items.csv",
    "report.pdf",
)
REPORT_FILENAME = "report.json"
REPORT_ITEMS_FILENAME = "report_items.csv"
REPORT_PDF_FILENAME = "report.pdf"
MANIFEST_FILENAME = "manifest.json"


@dataclass(frozen=True, slots=True)
class ExportPayloadFile:
    name: str
    data: bytes
    sha256: str
    size_bytes: int


@dataclass(frozen=True, slots=True)
class BuiltExportBundle:
    bundle_bytes: bytes
    bundle_sha256: str
    bundle_size_bytes: int
    bundle_content_sha256: str
    report_snapshot_hash: str


def build_export_bundle(
    *,
    export: TaxReportExport,
    report: TaxReport,
    upload_ids: list[UUID],
    item_rows: list[ReportItemExportRow],
    compression_level: int,
) -> BuiltExportBundle:
    report_payload = build_report_payload(report=report, upload_ids=upload_ids)
    report_bytes = _canonical_json_bytes(report_payload)
    report_snapshot_hash = hashlib.sha256(report_bytes).hexdigest()

    report_file = _build_payload_file(REPORT_FILENAME, report_bytes)
    report_items_file = _build_report_items_csv(item_rows)
    pdf_file = _build_report_pdf(report=report, upload_ids=upload_ids, item_rows=item_rows)

    payload_files = [report_file, report_items_file, pdf_file]
    bundle_content_sha256 = _hash_ordered_payloads(payload_files)
    manifest_payload = build_manifest_payload(
        export=export,
        report=report,
        report_snapshot_hash=report_snapshot_hash,
        bundle_content_sha256=bundle_content_sha256,
        payload_files=payload_files,
    )
    manifest_file = _build_payload_file(MANIFEST_FILENAME, _canonical_json_bytes(manifest_payload))

    files_by_name = {
        manifest_file.name: manifest_file,
        report_file.name: report_file,
        report_items_file.name: report_items_file,
        pdf_file.name: pdf_file,
    }
    zip_timestamp = _zip_timestamp(report.computed_at or report.created_at)
    buffer = BytesIO()
    with ZipFile(buffer, mode="w", compression=ZIP_DEFLATED, compresslevel=compression_level) as archive:
        for file_name in ZIP_MEMBER_ORDER:
            file = files_by_name[file_name]
            info = ZipInfo(filename=file.name, date_time=zip_timestamp)
            info.create_system = 3
            info.compress_type = ZIP_DEFLATED
            info.external_attr = 0o600 << 16
            archive.writestr(info, file.data, compress_type=ZIP_DEFLATED, compresslevel=compression_level)

    bundle_bytes = buffer.getvalue()
    return BuiltExportBundle(
        bundle_bytes=bundle_bytes,
        bundle_sha256=hashlib.sha256(bundle_bytes).hexdigest(),
        bundle_size_bytes=len(bundle_bytes),
        bundle_content_sha256=bundle_content_sha256,
        report_snapshot_hash=report_snapshot_hash,
    )


def build_report_payload(*, report: TaxReport, upload_ids: list[UUID]) -> dict[str, Any]:
    return {
        "report": {
            "id": str(report.id),
            "lineage_id": str(report.lineage_id),
            "supersedes_report_id": str(report.supersedes_report_id) if report.supersedes_report_id else None,
            "is_latest": report.is_latest,
            "profile_id": str(report.profile_id),
            "profile_snapshot": {
                "display_name": report.profile_display_name,
                "taxpayer_type": report.profile_taxpayer_type,
                "residency_status": report.profile_residency_status,
                "tin": report.profile_tin,
                "base_currency": report.profile_base_currency,
            },
            "tax_year": report.tax_year,
            "policy_code": report.policy_code,
            "status": report.status,
            "is_stale": report.is_stale,
            "stale_reason": report.stale_reason,
            "stale_marked_at": _normalize_value(report.stale_marked_at),
            "upload_ids": [str(upload_id) for upload_id in upload_ids],
            "supplemental_inputs_json": _normalize_value(report.supplemental_inputs_json),
            "missing_inputs": _normalize_value(report.missing_inputs_json),
            "totals": {
                "total_income": _normalize_decimal(report.total_income),
                "allowable_expenses": _normalize_decimal(report.allowable_expenses),
                "disallowable_expenses": _normalize_decimal(report.disallowable_expenses),
                "net_profit": _normalize_decimal(report.net_profit),
                "pit_payable": _normalize_decimal(report.pit_payable),
                "cit_payable": _normalize_decimal(report.cit_payable),
                "vat_payable": _normalize_decimal(report.vat_payable),
                "cgt_payable": _normalize_decimal(report.cgt_payable),
                "wht_credit": _normalize_decimal(report.wht_credit),
                "total_tax_payable": _normalize_decimal(report.total_tax_payable),
            },
            "breakdown_json": _normalize_value(report.breakdown_json),
            "explanation_markdown": report.explanation_markdown,
            "computed_at": _normalize_value(report.computed_at),
            "created_at": _normalize_value(report.created_at),
        }
    }


def build_manifest_payload(
    *,
    export: TaxReportExport,
    report: TaxReport,
    report_snapshot_hash: str,
    bundle_content_sha256: str,
    payload_files: list[ExportPayloadFile],
) -> dict[str, Any]:
    return {
        "export_id": str(export.id),
        "export_version": export.export_version,
        "report_id": str(report.id),
        "generated_at": _normalize_value(export.created_at),
        "report_snapshot_hash": report_snapshot_hash,
        "bundle_content_sha256": bundle_content_sha256,
        "csv_schema_version": CSV_SCHEMA_VERSION,
        "bundle_members": list(ZIP_MEMBER_ORDER),
        "payload_files": [
            {
                "name": file.name,
                "size_bytes": file.size_bytes,
                "sha256": file.sha256,
            }
            for file in payload_files
        ],
    }


def _build_payload_file(name: str, data: bytes) -> ExportPayloadFile:
    return ExportPayloadFile(
        name=name,
        data=data,
        sha256=hashlib.sha256(data).hexdigest(),
        size_bytes=len(data),
    )


def _build_report_items_csv(item_rows: list[ReportItemExportRow]) -> ExportPayloadFile:
    columns = [
        "report_item_id",
        "transaction_id",
        "upload_id",
        "transaction_date",
        "description_masked",
        "classification_label",
        "classification_type",
        "tax_tag",
        "source_type",
        "effect_type",
        "included_amount",
        "tax_component",
        "explanation",
    ]
    output = StringIO(newline="")
    output.write(f"# schema_version={CSV_SCHEMA_VERSION}\n")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(columns)
    for row in item_rows:
        transaction = row.transaction
        classifier_run = row.classifier_run
        writer.writerow(
            [
                str(row.report_item.id),
                str(row.report_item.transaction_id) if row.report_item.transaction_id else "",
                str(transaction.upload_id) if transaction else "",
                transaction.transaction_date.isoformat() if transaction else "",
                transaction.description_masked if transaction else "",
                classifier_run.classification_label if classifier_run else "",
                classifier_run.classification_type if classifier_run else "",
                classifier_run.tax_tag if classifier_run else "",
                row.report_item.source_type,
                row.report_item.effect_type,
                _normalize_decimal(row.report_item.included_amount) or "",
                row.report_item.tax_component or "",
                row.report_item.explanation,
            ]
        )
    data = output.getvalue().encode("utf-8")
    return _build_payload_file(REPORT_ITEMS_FILENAME, data)


def _build_report_pdf(
    *,
    report: TaxReport,
    upload_ids: list[UUID],
    item_rows: list[ReportItemExportRow],
) -> ExportPayloadFile:
    buffer = BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=LETTER, invariant=1, pageCompression=0)
    width, height = LETTER
    y_position = height - 50

    def new_page() -> None:
        nonlocal y_position
        pdf.showPage()
        pdf.setFont("Helvetica", 10)
        y_position = height - 50

    def write_line(text: str, *, font_name: str = "Helvetica", font_size: int = 10) -> None:
        nonlocal y_position
        if y_position < 50:
            new_page()
        pdf.setFont(font_name, font_size)
        pdf.drawString(40, y_position, text[:110])
        y_position -= font_size + 4

    pdf.setTitle(f"Tax Report {report.id}")
    pdf.setAuthor("TaxSense Nigeria")
    pdf.setSubject("System-generated tax report export")
    pdf.setCreator("TaxSense Nigeria")
    pdf.setProducer("TaxSense Nigeria")

    write_line("TaxSense Nigeria Tax Report Export", font_name="Helvetica-Bold", font_size=14)
    write_line(PDF_DISCLAIMER, font_name="Helvetica-Oblique", font_size=9)
    write_line("")
    write_line(f"Report ID: {report.id}")
    write_line(f"Tax Year: {report.tax_year}")
    write_line(f"Policy Code: {report.policy_code}")
    write_line(f"Status: {report.status}")
    write_line(f"Profile: {report.profile_display_name} ({report.profile_taxpayer_type})")
    write_line(f"Residency: {report.profile_residency_status}")
    write_line(f"Base Currency: {report.profile_base_currency}")
    if report.profile_tin:
        write_line(f"TIN: {report.profile_tin}")
    write_line(f"Upload Count: {len(upload_ids)}")
    write_line("")
    write_line("Totals", font_name="Helvetica-Bold", font_size=12)
    for label, value in (
        ("Total Income", report.total_income),
        ("Allowable Expenses", report.allowable_expenses),
        ("Disallowable Expenses", report.disallowable_expenses),
        ("Net Profit", report.net_profit),
        ("CIT Payable", report.cit_payable),
        ("VAT Payable", report.vat_payable),
        ("CGT Payable", report.cgt_payable),
        ("WHT Credit", report.wht_credit),
        ("Total Tax Payable", report.total_tax_payable),
    ):
        write_line(f"{label}: {_normalize_decimal(value) or '-'}")
    write_line("")
    write_line("Supplemental Inputs", font_name="Helvetica-Bold", font_size=12)
    supplemental_inputs = _normalize_value(report.supplemental_inputs_json)
    if supplemental_inputs:
        for key, value in supplemental_inputs.items():
            write_line(f"{key}: {value}")
    else:
        write_line("None")
    write_line("")
    write_line("Missing Inputs", font_name="Helvetica-Bold", font_size=12)
    if report.missing_inputs_json:
        for item in report.missing_inputs_json:
            code = item.get("code", "")
            message = item.get("message", "")
            write_line(f"{code}: {message}")
    else:
        write_line("None")
    write_line("")
    write_line("Item Summary", font_name="Helvetica-Bold", font_size=12)
    if item_rows:
        for row in item_rows[:25]:
            description = row.transaction.description_masked if row.transaction else "manual input"
            write_line(
                f"{row.report_item.effect_type} | {_normalize_decimal(row.report_item.included_amount) or '-'} | {description}"
            )
    else:
        write_line("No report items.")

    pdf.save()
    data = buffer.getvalue()
    return _build_payload_file(REPORT_PDF_FILENAME, data)


def _hash_ordered_payloads(files: list[ExportPayloadFile]) -> str:
    digest = hashlib.sha256()
    for file in files:
        digest.update(file.name.encode("utf-8"))
        digest.update(b"\0")
        digest.update(str(file.size_bytes).encode("ascii"))
        digest.update(b"\0")
        digest.update(file.data)
        digest.update(b"\0")
    return digest.hexdigest()


def _canonical_json_bytes(payload: dict[str, Any]) -> bytes:
    normalized = _normalize_value(payload)
    return (json.dumps(normalized, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")


def _normalize_value(value: Any) -> Any:
    if isinstance(value, Decimal):
        return _normalize_decimal(value)
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, datetime):
        normalized = value.astimezone(UTC) if value.tzinfo is not None else value.replace(tzinfo=UTC)
        return normalized.isoformat().replace("+00:00", "Z")
    if isinstance(value, dict):
        return {str(key): _normalize_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_normalize_value(item) for item in value]
    if isinstance(value, tuple):
        return [_normalize_value(item) for item in value]
    return value


def _normalize_decimal(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return f"{value:.2f}"


def _zip_timestamp(timestamp: datetime) -> tuple[int, int, int, int, int, int]:
    normalized = timestamp.astimezone(UTC) if timestamp.tzinfo is not None else timestamp.replace(tzinfo=UTC)
    normalized = normalized.replace(microsecond=0)
    return (
        max(normalized.year, 1980),
        normalized.month,
        normalized.day,
        normalized.hour,
        normalized.minute,
        normalized.second,
    )
