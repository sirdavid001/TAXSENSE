from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from taxsense_nigeria.db.models import IngestionJob, JobStatus, StatementUpload, UploadStatus
from taxsense_nigeria.db.upload_repository import UploadRepository


@pytest.mark.asyncio
async def test_acquire_job_recovers_orphaned_lock(db_session) -> None:
    upload = StatementUpload(
        file_name="statement.csv",
        content_type="text/csv",
        source_format="CSV",
        storage_key="raw/test/statement.csv",
        file_size_bytes=100,
        sha256="abc",
        status=UploadStatus.PROCESSING.value,
    )
    job = IngestionJob(
        upload=upload,
        status=JobStatus.RUNNING.value,
        current_step="classifying",
        classifier_version="spec-v4",
        locked_at=datetime.now(UTC) - timedelta(minutes=20),
        worker_id="stale-worker",
    )
    db_session.add_all([upload, job])
    await db_session.commit()

    repository = UploadRepository(db_session)
    acquired_job, _ = await repository.acquire_job(
        job_id=job.id,
        worker_id="new-worker",
        lock_timeout_minutes=10,
    )
    assert acquired_job is not None
    assert acquired_job.recovered_from_orphan is True
    assert acquired_job.worker_id == "new-worker"


@pytest.mark.asyncio
async def test_finalization_counts_mismatch_is_detected(db_session) -> None:
    upload = StatementUpload(
        file_name="statement.csv",
        content_type="text/csv",
        source_format="CSV",
        storage_key="raw/test/statement.csv",
        file_size_bytes=100,
        sha256="def",
        status=UploadStatus.PROCESSING.value,
    )
    job = IngestionJob(
        upload=upload,
        status=JobStatus.RUNNING.value,
        current_step="classifying",
        classifier_version="spec-v4",
    )
    db_session.add_all([upload, job])
    await db_session.commit()

    repository = UploadRepository(db_session)
    assert await repository.finalization_counts_match(job.id, 1) is False
