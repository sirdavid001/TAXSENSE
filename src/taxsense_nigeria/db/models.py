from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from enum import StrEnum
from uuid import UUID, uuid4

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import JSON, Uuid

from taxsense_nigeria.db.base import Base


class SourceFormat(StrEnum):
    AUTO = "AUTO"
    CSV = "CSV"
    PDF = "PDF"


class UploadStatus(StrEnum):
    QUEUED = "queued"
    PROCESSING = "processing"
    COMPLETED = "completed"
    COMPLETED_WITH_ERRORS = "completed_with_errors"
    FAILED = "failed"


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    COMPLETED_WITH_ERRORS = "completed_with_errors"
    FAILED = "failed"


class TaxpayerType(StrEnum):
    COMPANY = "COMPANY"
    INDIVIDUAL = "INDIVIDUAL"


class ResidencyStatus(StrEnum):
    RESIDENT = "RESIDENT"
    NON_RESIDENT = "NON_RESIDENT"


class TaxReportStatus(StrEnum):
    COMPLETE = "complete"
    INCOMPLETE = "incomplete"
    FAILED = "failed"


class TaxReportExportStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class TaxReportItemSourceType(StrEnum):
    TRANSACTION = "transaction"
    MANUAL_INPUT = "manual_input"


class TaxReportItemEffectType(StrEnum):
    INCOME = "income"
    ALLOWABLE_EXPENSE = "allowable_expense"
    DISALLOWABLE_EXPENSE = "disallowable_expense"
    TAX_COMPONENT = "tax_component"


class ClassifierRunOrigin(StrEnum):
    AUTO = "AUTO"
    MANUAL = "MANUAL"


class ReviewAction(StrEnum):
    APPROVE_AS_IS = "APPROVE_AS_IS"
    OVERRIDE = "OVERRIDE"


class TaxReportStaleReason(StrEnum):
    CLASSIFICATION_CHANGED = "CLASSIFICATION_CHANGED"
    TAX_POLICY_CHANGED = "TAX_POLICY_CHANGED"
    DATA_CORRECTION = "DATA_CORRECTION"
    FX_ADJUSTMENT = "FX_ADJUSTMENT"


class ClassifierRun(Base):
    __tablename__ = "classifier_runs"
    __table_args__ = (
        CheckConstraint(
            "((origin = 'AUTO' AND source_classifier_run_id IS NULL) OR (origin = 'MANUAL' AND source_classifier_run_id IS NOT NULL))",
            name="ck_classifier_runs_origin_source",
        ),
        CheckConstraint(
            "length(effective_classification_hash) = 64",
            name="ck_classifier_runs_effective_hash_length",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    description_masked: Mapped[str] = mapped_column(Text, nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    direction: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    currency: Mapped[str] = mapped_column(String(8), nullable=False)
    transaction_date: Mapped[date] = mapped_column(Date, nullable=False)
    self_transfer_hint: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    business_context_hint: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    merchant_pattern_hint: Mapped[str | None] = mapped_column(String(16), nullable=True)
    classification_label: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    classification_type: Mapped[str] = mapped_column(String(16), nullable=False)
    tax_tag: Mapped[str] = mapped_column(String(32), nullable=False)
    vat_flag: Mapped[bool] = mapped_column(Boolean, nullable=False)
    wht_applicable: Mapped[bool] = mapped_column(Boolean, nullable=False)
    confidence: Mapped[Decimal] = mapped_column(Numeric(4, 2), nullable=False)
    why_classified: Mapped[str] = mapped_column(Text, nullable=False)
    requires_user_input: Mapped[bool] = mapped_column(Boolean, nullable=False, index=True)
    decision_trace: Mapped[list[str]] = mapped_column(
        JSON().with_variant(JSONB, "postgresql"),
        nullable=False,
    )
    origin: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default=ClassifierRunOrigin.AUTO.value,
        server_default=ClassifierRunOrigin.AUTO.value,
    )
    source_classifier_run_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("classifier_runs.id"),
        nullable=True,
        index=True,
    )
    effective_classification_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    classifier_version: Mapped[str] = mapped_column(String(32), nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(32), nullable=False)
    classified_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
        index=True,
    )


class StatementUpload(Base):
    __tablename__ = "statement_uploads"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(String(128), nullable=False)
    source_format: Mapped[str] = mapped_column(String(16), nullable=False)
    detected_format: Mapped[str | None] = mapped_column(String(16), nullable=True)
    storage_key: Mapped[str] = mapped_column(String(512), nullable=False)
    file_size_bytes: Mapped[int] = mapped_column(nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    is_possible_duplicate: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    duplicate_of_upload_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("statement_uploads.id"),
        nullable=True,
    )
    statement_reference: Mapped[str | None] = mapped_column(String(255), nullable=True)
    account_hint: Mapped[str | None] = mapped_column(String(255), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    total_rows: Mapped[int] = mapped_column(nullable=False, default=0)
    parsed_rows: Mapped[int] = mapped_column(nullable=False, default=0)
    classified_rows: Mapped[int] = mapped_column(nullable=False, default=0)
    failed_rows: Mapped[int] = mapped_column(nullable=False, default=0)
    warning_count: Mapped[int] = mapped_column(nullable=False, default=0)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    jobs: Mapped[list["IngestionJob"]] = relationship(back_populates="upload")
    transactions: Mapped[list["Transaction"]] = relationship(back_populates="upload")


class IngestionJob(Base):
    __tablename__ = "ingestion_jobs"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    upload_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("statement_uploads.id"),
        nullable=False,
        index=True,
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    current_step: Mapped[str | None] = mapped_column(String(64), nullable=True)
    processed_rows: Mapped[int] = mapped_column(nullable=False, default=0)
    total_rows: Mapped[int] = mapped_column(nullable=False, default=0)
    retry_count: Mapped[int] = mapped_column(nullable=False, default=0)
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    worker_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    classifier_version: Mapped[str] = mapped_column(String(32), nullable=False)
    recovered_from_orphan: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
    )

    upload: Mapped[StatementUpload] = relationship(back_populates="jobs")
    transactions: Mapped[list["Transaction"]] = relationship(
        back_populates="ingestion_job",
        foreign_keys="Transaction.ingestion_job_id",
    )


class Transaction(Base):
    __tablename__ = "transactions"
    __table_args__ = (
        Index(
            "ux_transactions_upload_hash_active",
            "upload_id",
            "transaction_hash",
            unique=True,
            postgresql_where=text("is_active = true"),
            sqlite_where=text("is_active = 1"),
        ),
        Index(
            "ux_transactions_job_hash",
            "ingestion_job_id",
            "transaction_hash",
            unique=True,
        ),
        Index("ix_transactions_upload_row_index", "upload_id", "row_index"),
        Index(
            "idx_review_issues_active",
            "upload_id",
            "transaction_date",
            postgresql_where=text("is_active = true AND review_required = true"),
            sqlite_where=text("is_active = 1 AND review_required = 1"),
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    upload_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("statement_uploads.id"),
        nullable=False,
        index=True,
    )
    ingestion_job_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("ingestion_jobs.id"),
        nullable=False,
        index=True,
    )
    classifier_run_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("classifier_runs.id"),
        nullable=True,
        index=True,
    )
    row_index: Mapped[int] = mapped_column(nullable=False)
    transaction_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    transaction_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    description_raw: Mapped[str] = mapped_column(Text, nullable=False)
    description_masked: Mapped[str] = mapped_column(Text, nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(8), nullable=False)
    direction: Mapped[str] = mapped_column(String(16), nullable=False)
    debit_credit_marker: Mapped[str | None] = mapped_column(String(16), nullable=True)
    parser_confidence: Mapped[Decimal] = mapped_column(Numeric(4, 2), nullable=False)
    normalization_notes: Mapped[list[str]] = mapped_column(
        JSON().with_variant(JSONB, "postgresql"),
        nullable=False,
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, index=True)
    review_required: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
        index=True,
    )
    superseded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    superseded_by_job_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("ingestion_jobs.id"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
    )

    upload: Mapped[StatementUpload] = relationship(back_populates="transactions")
    ingestion_job: Mapped[IngestionJob] = relationship(
        back_populates="transactions",
        foreign_keys=[ingestion_job_id],
    )


class TaxpayerProfile(Base):
    __tablename__ = "taxpayer_profiles"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    display_name: Mapped[str] = mapped_column(String(255), nullable=False)
    taxpayer_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    residency_status: Mapped[str] = mapped_column(String(32), nullable=False)
    tin: Mapped[str | None] = mapped_column(String(64), nullable=True)
    base_currency: Mapped[str] = mapped_column(String(8), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    reports: Mapped[list["TaxReport"]] = relationship(back_populates="profile")


class TaxReport(Base):
    __tablename__ = "tax_reports"
    __table_args__ = (
        Index(
            "ux_tax_reports_lineage_latest",
            "lineage_id",
            unique=True,
            postgresql_where=text("is_latest = true"),
            sqlite_where=text("is_latest = 1"),
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    lineage_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    profile_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("taxpayer_profiles.id"),
        nullable=False,
        index=True,
    )
    tax_year: Mapped[int] = mapped_column(nullable=False, index=True)
    policy_code: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    profile_display_name: Mapped[str] = mapped_column(String(255), nullable=False)
    profile_taxpayer_type: Mapped[str] = mapped_column(String(32), nullable=False)
    profile_residency_status: Mapped[str] = mapped_column(String(32), nullable=False)
    profile_tin: Mapped[str | None] = mapped_column(String(64), nullable=True)
    profile_base_currency: Mapped[str] = mapped_column(String(8), nullable=False)
    supplemental_inputs_json: Mapped[dict] = mapped_column(
        JSON().with_variant(JSONB, "postgresql"),
        nullable=False,
        default=dict,
    )
    missing_inputs_json: Mapped[list[dict]] = mapped_column(
        JSON().with_variant(JSONB, "postgresql"),
        nullable=False,
        default=list,
    )
    total_income: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    allowable_expenses: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    disallowable_expenses: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    net_profit: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    pit_payable: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    cit_payable: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    vat_payable: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    cgt_payable: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    wht_credit: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    total_tax_payable: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    breakdown_json: Mapped[dict] = mapped_column(
        JSON().with_variant(JSONB, "postgresql"),
        nullable=False,
        default=dict,
    )
    explanation_markdown: Mapped[str] = mapped_column(Text, nullable=False, default="")
    supersedes_report_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("tax_reports.id"),
        nullable=True,
    )
    is_latest: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)
    is_stale: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
        index=True,
    )
    stale_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
    stale_marked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    computed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    profile: Mapped[TaxpayerProfile] = relationship(back_populates="reports")
    uploads: Mapped[list["TaxReportUpload"]] = relationship(back_populates="report")
    items: Mapped[list["TaxReportItem"]] = relationship(back_populates="report")
    exports: Mapped[list["TaxReportExport"]] = relationship(back_populates="report")


class TaxReportUpload(Base):
    __tablename__ = "tax_report_uploads"

    report_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("tax_reports.id"),
        primary_key=True,
    )
    upload_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("statement_uploads.id"),
        primary_key=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
    )

    report: Mapped[TaxReport] = relationship(back_populates="uploads")


class TaxReportItem(Base):
    __tablename__ = "tax_report_items"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    report_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("tax_reports.id"),
        nullable=False,
        index=True,
    )
    transaction_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("transactions.id"),
        nullable=True,
        index=True,
    )
    source_type: Mapped[str] = mapped_column(String(32), nullable=False)
    effect_type: Mapped[str] = mapped_column(String(32), nullable=False)
    included_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    tax_component: Mapped[str | None] = mapped_column(String(32), nullable=True)
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
    )

    report: Mapped[TaxReport] = relationship(back_populates="items")


class TaxReportExport(Base):
    __tablename__ = "tax_report_exports"
    __table_args__ = (
        Index(
            "ux_tax_report_exports_report_version_active",
            "report_id",
            "export_version",
            unique=True,
            postgresql_where=text("status IN ('queued', 'running', 'completed')"),
            sqlite_where=text("status IN ('queued', 'running', 'completed')"),
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    report_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("tax_reports.id"),
        nullable=False,
        index=True,
    )
    export_version: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    bundle_storage_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    bundle_filename: Mapped[str | None] = mapped_column(String(255), nullable=True)
    bundle_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    bundle_size_bytes: Mapped[int | None] = mapped_column(nullable=True)
    actor_id: Mapped[str] = mapped_column(String(255), nullable=False)
    request_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    report: Mapped[TaxReport] = relationship(back_populates="exports")


class TransactionReviewEvent(Base):
    __tablename__ = "transaction_review_events"
    __table_args__ = (
        Index("ix_review_events_transaction_created", "transaction_id", "created_at"),
        Index(
            "ux_review_events_actor_request_transaction",
            "actor_id",
            "request_id",
            "transaction_id",
            unique=True,
            postgresql_where=text("request_id IS NOT NULL"),
            sqlite_where=text("request_id IS NOT NULL"),
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    transaction_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("transactions.id"),
        nullable=False,
        index=True,
    )
    prior_classifier_run_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("classifier_runs.id"),
        nullable=False,
    )
    resulting_classifier_run_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("classifier_runs.id"),
        nullable=False,
    )
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    actor_id: Mapped[str] = mapped_column(String(255), nullable=False)
    note: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    review_group_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    request_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
    )
