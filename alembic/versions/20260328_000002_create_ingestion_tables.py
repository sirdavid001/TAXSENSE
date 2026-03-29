"""create ingestion tables

Revision ID: 20260328_000002
Revises: 20260328_000001
Create Date: 2026-03-28 13:00:00.000000
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20260328_000002"
down_revision = "20260328_000001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "statement_uploads",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("file_name", sa.String(length=255), nullable=False),
        sa.Column("content_type", sa.String(length=128), nullable=False),
        sa.Column("source_format", sa.String(length=16), nullable=False),
        sa.Column("detected_format", sa.String(length=16), nullable=True),
        sa.Column("storage_key", sa.String(length=512), nullable=False),
        sa.Column("file_size_bytes", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("is_possible_duplicate", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("duplicate_of_upload_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("statement_uploads.id"), nullable=True),
        sa.Column("statement_reference", sa.String(length=255), nullable=True),
        sa.Column("account_hint", sa.String(length=255), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("total_rows", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("parsed_rows", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("classified_rows", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("failed_rows", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("warning_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("ix_statement_uploads_sha256", "statement_uploads", ["sha256"])
    op.create_index("ix_statement_uploads_status", "statement_uploads", ["status"])

    op.create_table(
        "ingestion_jobs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("upload_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("statement_uploads.id"), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("current_step", sa.String(length=64), nullable=True),
        sa.Column("processed_rows", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("total_rows", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("retry_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("worker_id", sa.String(length=128), nullable=True),
        sa.Column("classifier_version", sa.String(length=32), nullable=False),
        sa.Column("recovered_from_orphan", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("ix_ingestion_jobs_upload_id", "ingestion_jobs", ["upload_id"])
    op.create_index("ix_ingestion_jobs_status", "ingestion_jobs", ["status"])

    op.create_table(
        "transactions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("upload_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("statement_uploads.id"), nullable=False),
        sa.Column("ingestion_job_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("ingestion_jobs.id"), nullable=False),
        sa.Column("classifier_run_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("classifier_runs.id"), nullable=True),
        sa.Column("row_index", sa.Integer(), nullable=False),
        sa.Column("transaction_hash", sa.String(length=64), nullable=False),
        sa.Column("transaction_date", sa.Date(), nullable=False),
        sa.Column("description_raw", sa.Text(), nullable=False),
        sa.Column("description_masked", sa.Text(), nullable=False),
        sa.Column("amount", sa.Numeric(18, 2), nullable=False),
        sa.Column("currency", sa.String(length=8), nullable=False),
        sa.Column("direction", sa.String(length=16), nullable=False),
        sa.Column("debit_credit_marker", sa.String(length=16), nullable=True),
        sa.Column("parser_confidence", sa.Numeric(4, 2), nullable=False),
        sa.Column("normalization_notes", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("superseded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("superseded_by_job_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("ingestion_jobs.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("ix_transactions_upload_id", "transactions", ["upload_id"])
    op.create_index("ix_transactions_ingestion_job_id", "transactions", ["ingestion_job_id"])
    op.create_index("ix_transactions_classifier_run_id", "transactions", ["classifier_run_id"])
    op.create_index("ix_transactions_transaction_date", "transactions", ["transaction_date"])
    op.create_index("ix_transactions_is_active", "transactions", ["is_active"])
    op.create_index("ix_transactions_upload_row_index", "transactions", ["upload_id", "row_index"])
    op.create_index("ux_transactions_job_hash", "transactions", ["ingestion_job_id", "transaction_hash"], unique=True)
    op.create_index(
        "ux_transactions_upload_hash_active",
        "transactions",
        ["upload_id", "transaction_hash"],
        unique=True,
        postgresql_where=sa.text("is_active = true"),
    )


def downgrade() -> None:
    op.drop_index("ux_transactions_upload_hash_active", table_name="transactions")
    op.drop_index("ux_transactions_job_hash", table_name="transactions")
    op.drop_index("ix_transactions_upload_row_index", table_name="transactions")
    op.drop_index("ix_transactions_is_active", table_name="transactions")
    op.drop_index("ix_transactions_transaction_date", table_name="transactions")
    op.drop_index("ix_transactions_classifier_run_id", table_name="transactions")
    op.drop_index("ix_transactions_ingestion_job_id", table_name="transactions")
    op.drop_index("ix_transactions_upload_id", table_name="transactions")
    op.drop_table("transactions")

    op.drop_index("ix_ingestion_jobs_status", table_name="ingestion_jobs")
    op.drop_index("ix_ingestion_jobs_upload_id", table_name="ingestion_jobs")
    op.drop_table("ingestion_jobs")

    op.drop_index("ix_statement_uploads_status", table_name="statement_uploads")
    op.drop_index("ix_statement_uploads_sha256", table_name="statement_uploads")
    op.drop_table("statement_uploads")
