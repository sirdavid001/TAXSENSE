"""create review workflow

Revision ID: 20260328_000004
Revises: 20260328_000003
Create Date: 2026-03-28 18:30:00.000000
"""

from __future__ import annotations

import hashlib
import json
import re

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20260328_000004"
down_revision = "20260328_000003"
branch_labels = None
depends_on = None


_WHITESPACE_RE = re.compile(r"\s+")


def _normalize_why_classified(value: str) -> str:
    return _WHITESPACE_RE.sub(" ", value.strip())


def _build_effective_hash(row: sa.Row) -> str:
    payload = {
        "classification_label": row.classification_label,
        "classification_type": row.classification_type,
        "tax_tag": row.tax_tag,
        "vat_flag": row.vat_flag,
        "wht_applicable": row.wht_applicable,
        "why_classified": _normalize_why_classified(row.why_classified),
    }
    canonical_json = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical_json.encode("utf-8")).hexdigest()


def upgrade() -> None:
    op.add_column(
        "classifier_runs",
        sa.Column("origin", sa.String(length=16), nullable=False, server_default="AUTO"),
    )
    op.add_column(
        "classifier_runs",
        sa.Column(
            "source_classifier_run_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("classifier_runs.id"),
            nullable=True,
        ),
    )
    op.add_column(
        "classifier_runs",
        sa.Column("effective_classification_hash", sa.String(length=64), nullable=True),
    )
    op.create_index("ix_classifier_runs_source_classifier_run_id", "classifier_runs", ["source_classifier_run_id"])
    op.create_index(
        "ix_classifier_runs_effective_classification_hash",
        "classifier_runs",
        ["effective_classification_hash"],
    )

    bind = op.get_bind()
    classifier_rows = bind.execute(
        sa.text(
            """
            SELECT
                id,
                classification_label,
                classification_type,
                tax_tag,
                vat_flag,
                wht_applicable,
                why_classified
            FROM classifier_runs
            """
        )
    ).fetchall()
    for row in classifier_rows:
        bind.execute(
            sa.text(
                """
                UPDATE classifier_runs
                SET effective_classification_hash = :effective_classification_hash
                WHERE id = :run_id
                """
            ),
            {
                "run_id": row.id,
                "effective_classification_hash": _build_effective_hash(row),
            },
        )

    op.alter_column("classifier_runs", "effective_classification_hash", nullable=False)
    op.create_check_constraint(
        "ck_classifier_runs_origin_source",
        "classifier_runs",
        "((origin = 'AUTO' AND source_classifier_run_id IS NULL) OR (origin = 'MANUAL' AND source_classifier_run_id IS NOT NULL))",
    )
    op.create_check_constraint(
        "ck_classifier_runs_effective_hash_length",
        "classifier_runs",
        "length(effective_classification_hash) = 64",
    )

    op.add_column(
        "transactions",
        sa.Column("review_required", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    bind.execute(
        sa.text(
            """
            UPDATE transactions
            SET review_required = classifier_runs.requires_user_input
            FROM classifier_runs
            WHERE transactions.classifier_run_id = classifier_runs.id
            """
        )
    )
    op.create_index("ix_transactions_review_required", "transactions", ["review_required"])
    op.create_index(
        "idx_review_issues_active",
        "transactions",
        ["upload_id", "transaction_date"],
        postgresql_where=sa.text("is_active = true AND review_required = true"),
    )

    op.add_column(
        "tax_reports",
        sa.Column("is_stale", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    op.add_column("tax_reports", sa.Column("stale_reason", sa.String(length=64), nullable=True))
    op.add_column("tax_reports", sa.Column("stale_marked_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_tax_reports_is_stale", "tax_reports", ["is_stale"])

    op.create_table(
        "transaction_review_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("transaction_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("transactions.id"), nullable=False),
        sa.Column(
            "prior_classifier_run_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("classifier_runs.id"),
            nullable=False,
        ),
        sa.Column(
            "resulting_classifier_run_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("classifier_runs.id"),
            nullable=False,
        ),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("actor_id", sa.String(length=255), nullable=False),
        sa.Column("note", sa.String(length=1000), nullable=True),
        sa.Column("review_group_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("request_id", sa.String(length=255), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index(
        "ix_review_events_transaction_created",
        "transaction_review_events",
        ["transaction_id", "created_at"],
    )
    op.create_index(
        "ux_review_events_actor_request_transaction",
        "transaction_review_events",
        ["actor_id", "request_id", "transaction_id"],
        unique=True,
        postgresql_where=sa.text("request_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("ux_review_events_actor_request_transaction", table_name="transaction_review_events")
    op.drop_index("ix_review_events_transaction_created", table_name="transaction_review_events")
    op.drop_table("transaction_review_events")

    op.drop_index("ix_tax_reports_is_stale", table_name="tax_reports")
    op.drop_column("tax_reports", "stale_marked_at")
    op.drop_column("tax_reports", "stale_reason")
    op.drop_column("tax_reports", "is_stale")

    op.drop_index("idx_review_issues_active", table_name="transactions")
    op.drop_index("ix_transactions_review_required", table_name="transactions")
    op.drop_column("transactions", "review_required")

    op.drop_constraint("ck_classifier_runs_effective_hash_length", "classifier_runs", type_="check")
    op.drop_constraint("ck_classifier_runs_origin_source", "classifier_runs", type_="check")
    op.drop_index("ix_classifier_runs_effective_classification_hash", table_name="classifier_runs")
    op.drop_index("ix_classifier_runs_source_classifier_run_id", table_name="classifier_runs")
    op.drop_column("classifier_runs", "effective_classification_hash")
    op.drop_column("classifier_runs", "source_classifier_run_id")
    op.drop_column("classifier_runs", "origin")
