from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID, uuid4

from taxsense_nigeria.api.logging import log_event, log_metric
from taxsense_nigeria.api.storage import StorageClient
from taxsense_nigeria.config import Settings
from taxsense_nigeria.db.repository import ClassifierRunRepository
from taxsense_nigeria.db.session import DatabaseSessionManager
from taxsense_nigeria.db.tax_repository import TaxRepository
from taxsense_nigeria.db.upload_repository import TransactionInsertPayload, UploadRepository
from taxsense_nigeria.db.models import JobStatus, TaxReportExportStatus, TaxReportStatus
from taxsense_nigeria.service.classification_service import ClassificationService
from taxsense_nigeria.service.normalization import NormalizedTransactionRow, normalize_parsed_rows
from taxsense_nigeria.service.parsers.csv_parser import CsvSchemaError, parse_csv_statement
from taxsense_nigeria.service.parsers.pdf_parser import PdfParseError, parse_pdf_statement
from taxsense_nigeria.service.tax_export import build_export_bundle


@dataclass(slots=True)
class ChunkProcessingResult:
    processed_rows: int
    classified_rows: int
    failed_rows: int


async def _record_failure(
    *,
    session_manager: DatabaseSessionManager,
    upload_id: UUID,
    job_id: UUID,
    worker_id: str,
    error_code: str,
    error_message: str,
) -> None:
    async with session_manager.session() as session:
        repository = UploadRepository(session)
        await repository.record_failure(
            job_id=job_id,
            upload_id=upload_id,
            error_code=error_code,
            error_message=error_message,
        )
    log_event(
        "taxsense.runtime",
        "ingestion.failed",
        upload_id=str(upload_id),
        job_id=str(job_id),
        worker_id=worker_id,
        error_code=error_code,
        error_message=error_message,
    )
    log_metric(
        "ingestion_failure_total",
        upload_id=str(upload_id),
        job_id=str(job_id),
        worker_id=worker_id,
        error_code=error_code,
    )


async def process_statement_upload(
    *,
    upload_id: UUID,
    job_id: UUID,
    session_manager: DatabaseSessionManager,
    storage_client: StorageClient,
    settings: Settings,
    worker_id: str | None = None,
) -> None:
    worker_identifier = worker_id or f"worker-{uuid4()}"

    async with session_manager.session() as session:
        repository = UploadRepository(session)
        job, upload = await repository.acquire_job(
            job_id=job_id,
            worker_id=worker_identifier,
            lock_timeout_minutes=settings.job_lock_timeout_minutes,
        )
        if job is None or upload is None:
            return
        if job.status in {JobStatus.COMPLETED.value, JobStatus.COMPLETED_WITH_ERRORS.value}:
            return
        if job.status == JobStatus.RUNNING.value and job.worker_id != worker_identifier:
            return
        storage_key = upload.storage_key
        source_format = upload.source_format
        content_type = upload.content_type
    log_event(
        "taxsense.runtime",
        "ingestion.started",
        upload_id=str(upload_id),
        job_id=str(job_id),
        worker_id=worker_identifier,
    )

    try:
        file_bytes = await storage_client.download_bytes(key=storage_key)
    except Exception as exc:
        await _record_failure(
            session_manager=session_manager,
            upload_id=upload_id,
            job_id=job_id,
            worker_id=worker_identifier,
            error_code="storage_error",
            error_message=str(exc),
        )
        return

    try:
        if source_format == "CSV":
            parsed_statement = parse_csv_statement(file_bytes, max_rows_limit=settings.max_rows_limit)
        elif source_format == "PDF":
            parsed_statement = parse_pdf_statement(
                file_bytes,
                text_density_threshold=settings.pdf_text_density_threshold,
            )
        else:
            if content_type == "application/pdf":
                parsed_statement = parse_pdf_statement(
                    file_bytes,
                    text_density_threshold=settings.pdf_text_density_threshold,
                )
            else:
                parsed_statement = parse_csv_statement(file_bytes, max_rows_limit=settings.max_rows_limit)
    except CsvSchemaError as exc:
        error_code = str(exc)
        await _record_failure(
            session_manager=session_manager,
            upload_id=upload_id,
            job_id=job_id,
            worker_id=worker_identifier,
            error_code=error_code,
            error_message=error_code,
        )
        return
    except PdfParseError as exc:
        error_code = str(exc)
        await _record_failure(
            session_manager=session_manager,
            upload_id=upload_id,
            job_id=job_id,
            worker_id=worker_identifier,
            error_code=error_code,
            error_message=error_code,
        )
        return

    normalization = normalize_parsed_rows(parsed_statement.rows, currency="NGN")
    total_rows = len(parsed_statement.rows)
    parsed_rows = len(normalization.rows)
    failed_rows = normalization.failed_rows
    failure_rate = (failed_rows / total_rows) if total_rows else 0.0

    async with session_manager.session() as session:
        repository = UploadRepository(session)
        await repository.update_job_totals(
            job_id=job_id,
            upload_id=upload_id,
            total_rows=total_rows,
            parsed_rows=parsed_rows,
            failed_rows=failed_rows,
            warning_count=len(normalization.warnings) + len(parsed_statement.warnings),
            detected_format=parsed_statement.detected_format,
        )

    if failure_rate > 0.30:
        await _record_failure(
            session_manager=session_manager,
            upload_id=upload_id,
            job_id=job_id,
            worker_id=worker_identifier,
            error_code="normalization_error",
            error_message="Normalization failure threshold exceeded",
        )
        return

    semaphore = asyncio.Semaphore(settings.max_concurrent_classification_chunks_per_worker)
    chunks = [
        normalization.rows[index : index + 50]
        for index in range(0, len(normalization.rows), 50)
    ]

    async def process_chunk(chunk_rows: list[NormalizedTransactionRow]) -> ChunkProcessingResult:
        async with semaphore:
            async with session_manager.session() as session:
                upload_repository = UploadRepository(session)
                existing_hashes = await upload_repository.get_staged_hashes(job_id)
                remaining_rows = [row for row in chunk_rows if row.transaction_hash not in existing_hashes]
                if not remaining_rows:
                    return ChunkProcessingResult(
                        processed_rows=len(chunk_rows),
                        classified_rows=len(chunk_rows),
                        failed_rows=0,
                    )

                classification_service = ClassificationService(ClassifierRunRepository(session))
                batch_result = await classification_service.classify_many_and_persist(
                    transactions=[row.to_transaction_input() for row in remaining_rows],
                    request_id=f"job:{job_id}",
                    chunk_size=len(remaining_rows),
                    commit=False,
                )

                payloads: list[TransactionInsertPayload] = []
                for persisted_index, classifier_run in zip(
                    batch_result.persisted_indices,
                    batch_result.persisted_runs,
                    strict=False,
                ):
                    row = remaining_rows[persisted_index]
                    payloads.append(
                        TransactionInsertPayload(
                            upload_id=upload_id,
                            ingestion_job_id=job_id,
                            classifier_run_id=classifier_run.id,
                            row_index=row.row_index,
                            transaction_hash=row.transaction_hash,
                            transaction_date=row.transaction_date,
                            description_raw=row.description_raw,
                            description_masked=row.description_masked,
                            amount=row.amount,
                            currency=row.currency,
                            direction=row.direction,
                            debit_credit_marker=row.debit_credit_marker,
                            parser_confidence=row.parser_confidence,
                            normalization_notes=row.normalization_notes,
                            review_required=classifier_run.requires_user_input,
                        )
                    )

                await upload_repository.insert_staged_transactions(payloads)
                chunk_failed_rows = len(batch_result.failures)
                await upload_repository.increment_chunk_progress(
                    job_id=job_id,
                    upload_id=upload_id,
                    processed_rows=len(chunk_rows),
                    classified_rows=len(payloads),
                    failed_rows=chunk_failed_rows,
                )
                await session.commit()
                return ChunkProcessingResult(
                    processed_rows=len(chunk_rows),
                    classified_rows=len(payloads),
                    failed_rows=chunk_failed_rows,
                )

    try:
        chunk_results = await asyncio.gather(*(process_chunk(chunk) for chunk in chunks))
    except Exception as exc:
        await _record_failure(
            session_manager=session_manager,
            upload_id=upload_id,
            job_id=job_id,
            worker_id=worker_identifier,
            error_code="classifier_error",
            error_message=str(exc),
        )
        return

    classification_failed_rows = sum(result.failed_rows for result in chunk_results)
    total_failed_rows = failed_rows + classification_failed_rows
    expected_rows = parsed_rows - classification_failed_rows

    parse_summary = {
        "total_rows": total_rows,
        "parsed_rows": parsed_rows,
        "failed_rows": total_failed_rows,
        "warnings": normalization.warnings + parsed_statement.warnings,
        "parser_version": parsed_statement.parser_version,
    }
    try:
        await storage_client.put_json(
            key=f"artifacts/{upload_id}/parse_summary.json",
            payload=parse_summary,
        )
    except Exception as exc:
        await _record_failure(
            session_manager=session_manager,
            upload_id=upload_id,
            job_id=job_id,
            worker_id=worker_identifier,
            error_code="storage_error",
            error_message=str(exc),
        )
        return

    async with session_manager.session() as session:
        repository = UploadRepository(session)
        counts_match = await repository.finalization_counts_match(job_id, expected_rows)
    if not counts_match:
        await _record_failure(
            session_manager=session_manager,
            upload_id=upload_id,
            job_id=job_id,
            worker_id=worker_identifier,
            error_code="classifier_error",
            error_message="Staged transaction completeness check failed",
        )
        return

    final_status = (
        JobStatus.COMPLETED_WITH_ERRORS.value
        if total_failed_rows > 0
        else JobStatus.COMPLETED.value
    )
    try:
        async with session_manager.session() as session:
            repository = UploadRepository(session)
            await repository.finalize_job(
                job_id=job_id,
                upload_id=upload_id,
                expected_rows=expected_rows,
                final_status=final_status,
            )
    except Exception as exc:
        await _record_failure(
            session_manager=session_manager,
            upload_id=upload_id,
            job_id=job_id,
            worker_id=worker_identifier,
            error_code="classifier_error",
            error_message=str(exc),
        )
        return

    log_event(
        "taxsense.runtime",
        "ingestion.completed",
        upload_id=str(upload_id),
        job_id=str(job_id),
        worker_id=worker_identifier,
        final_status=final_status,
        expected_rows=expected_rows,
    )
    log_metric(
        "ingestion_success_total",
        upload_id=str(upload_id),
        job_id=str(job_id),
        worker_id=worker_identifier,
        final_status=final_status,
    )


async def statement_ingest(ctx: dict, upload_id: str, job_id: str) -> None:
    await process_statement_upload(
        upload_id=UUID(upload_id),
        job_id=UUID(job_id),
        session_manager=ctx["session_manager"],
        storage_client=ctx["storage_client"],
        settings=ctx["settings"],
        worker_id=ctx.get("worker_id"),
    )


async def _record_export_failure(
    *,
    session_manager: DatabaseSessionManager,
    export_id: UUID,
    worker_id: str,
    error_code: str,
    error_message: str,
) -> None:
    actor_id = None
    request_id = None
    report_id = None
    async with session_manager.session() as session:
        repository = TaxRepository(session)
        export = await repository.get_export(export_id, for_update=True)
        if export is not None:
            actor_id = export.actor_id
            request_id = export.request_id
            report_id = export.report_id
            await repository.mark_export_failed(
                export,
                error_code=error_code,
                error_message=error_message,
                completed_at=datetime.now(UTC),
            )
            await session.commit()
    log_event(
        "taxsense.runtime",
        "tax_report_export.failed",
        export_id=str(export_id),
        report_id=str(report_id) if report_id else None,
        actor_id=actor_id,
        request_id=request_id,
        worker_id=worker_id,
        error_code=error_code,
        error_message=error_message,
    )
    log_metric(
        "tax_report_export_failed_total",
        export_id=str(export_id),
        report_id=str(report_id) if report_id else None,
        actor_id=actor_id,
        request_id=request_id,
        worker_id=worker_id,
        error_code=error_code,
    )


async def process_tax_report_export(
    *,
    export_id: UUID,
    session_manager: DatabaseSessionManager,
    storage_client: StorageClient,
    settings: Settings,
    worker_id: str | None = None,
) -> None:
    worker_identifier = worker_id or f"worker-{uuid4()}"
    started_at = datetime.now(UTC)

    async with session_manager.session() as session:
        repository = TaxRepository(session)
        export = await repository.get_export(export_id, for_update=True)
        if export is None:
            return
        if export.status == TaxReportExportStatus.COMPLETED.value:
            return
        if export.status == TaxReportExportStatus.FAILED.value:
            return

        report = await repository.get_report(export.report_id)
        if report is None:
            await session.rollback()
            await _record_export_failure(
                session_manager=session_manager,
                export_id=export_id,
                worker_id=worker_identifier,
                error_code="REPORT_NOT_FOUND",
                error_message="Tax report not found.",
            )
            return
        if report.status != TaxReportStatus.COMPLETE.value or report.is_stale:
            await session.rollback()
            await _record_export_failure(
                session_manager=session_manager,
                export_id=export_id,
                worker_id=worker_identifier,
                error_code="REPORT_NOT_EXPORTABLE",
                error_message="Only complete non-stale reports can be exported.",
            )
            return

        await repository.mark_export_running(export, started_at=started_at)
        upload_ids = await repository.get_report_upload_ids(report.id)
        item_rows = await repository.get_report_item_export_rows(report.id)
        await session.commit()

    try:
        built_bundle = build_export_bundle(
            export=export,
            report=report,
            upload_ids=upload_ids,
            item_rows=item_rows,
            compression_level=settings.export_zip_compression_level,
        )
        max_bundle_size_bytes = settings.max_export_bundle_size_mb * 1024 * 1024
        if built_bundle.bundle_size_bytes > max_bundle_size_bytes:
            raise ValueError(
                f"EXPORT_TOO_LARGE:{built_bundle.bundle_size_bytes}:{max_bundle_size_bytes}"
            )
        bundle_filename = f"tax_report_export_{report.id}.zip"
        bundle_storage_key = f"artifacts/tax-reports/{report.id}/exports/{export.id}/tax_report_export.zip"
        await storage_client.upload_bytes(
            key=bundle_storage_key,
            data=built_bundle.bundle_bytes,
            content_type="application/zip",
        )
    except ValueError as exc:
        message = str(exc)
        if message.startswith("EXPORT_TOO_LARGE:"):
            _, actual_size, max_size = message.split(":", maxsplit=2)
            await _record_export_failure(
                session_manager=session_manager,
                export_id=export_id,
                worker_id=worker_identifier,
                error_code="EXPORT_TOO_LARGE",
                error_message=(
                    "Generated export bundle exceeds the configured size limit "
                    f"({actual_size} bytes > {max_size} bytes)."
                ),
            )
            return
        await _record_export_failure(
            session_manager=session_manager,
            export_id=export_id,
            worker_id=worker_identifier,
            error_code="EXPORT_BUILD_ERROR",
            error_message=message,
        )
        return
    except Exception as exc:
        await _record_export_failure(
            session_manager=session_manager,
            export_id=export_id,
            worker_id=worker_identifier,
            error_code="EXPORT_BUILD_ERROR",
            error_message=str(exc),
        )
        return

    completed_at = datetime.now(UTC)
    async with session_manager.session() as session:
        repository = TaxRepository(session)
        export = await repository.get_export(export_id, for_update=True)
        if export is None:
            return
        await repository.mark_export_completed(
            export,
            bundle_storage_key=bundle_storage_key,
            bundle_filename=bundle_filename,
            bundle_sha256=built_bundle.bundle_sha256,
            bundle_size_bytes=built_bundle.bundle_size_bytes,
            completed_at=completed_at,
        )
        await session.commit()

    duration_seconds = round((completed_at - started_at).total_seconds(), 2)
    log_event(
        "taxsense.runtime",
        "tax_report_export.completed",
        export_id=str(export_id),
        report_id=str(report.id),
        actor_id=export.actor_id,
        request_id=export.request_id,
        worker_id=worker_identifier,
        bundle_size_bytes=built_bundle.bundle_size_bytes,
        bundle_sha256=built_bundle.bundle_sha256,
        duration_seconds=duration_seconds,
    )
    log_metric(
        "tax_report_export_completed_total",
        export_id=str(export_id),
        report_id=str(report.id),
        actor_id=export.actor_id,
        request_id=export.request_id,
        worker_id=worker_identifier,
    )
    log_metric(
        "tax_report_export_duration_seconds",
        value=duration_seconds,
        export_id=str(export_id),
        report_id=str(report.id),
        actor_id=export.actor_id,
        request_id=export.request_id,
        worker_id=worker_identifier,
    )


async def tax_report_export(ctx: dict, export_id: str) -> None:
    await process_tax_report_export(
        export_id=UUID(export_id),
        session_manager=ctx["session_manager"],
        storage_client=ctx["storage_client"],
        settings=ctx["settings"],
        worker_id=ctx.get("worker_id"),
    )
