"""create classifier_runs table

Revision ID: 20260328_000001
Revises:
Create Date: 2026-03-28 12:00:00.000000
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20260328_000001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "classifier_runs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("description_masked", sa.Text(), nullable=False),
        sa.Column("amount", sa.Numeric(18, 2), nullable=False),
        sa.Column("direction", sa.String(length=16), nullable=False),
        sa.Column("currency", sa.String(length=8), nullable=False),
        sa.Column("transaction_date", sa.Date(), nullable=False),
        sa.Column("self_transfer_hint", sa.Boolean(), nullable=True),
        sa.Column("business_context_hint", sa.Boolean(), nullable=True),
        sa.Column("merchant_pattern_hint", sa.String(length=16), nullable=True),
        sa.Column("classification_label", sa.String(length=32), nullable=False),
        sa.Column("classification_type", sa.String(length=16), nullable=False),
        sa.Column("tax_tag", sa.String(length=32), nullable=False),
        sa.Column("vat_flag", sa.Boolean(), nullable=False),
        sa.Column("wht_applicable", sa.Boolean(), nullable=False),
        sa.Column("confidence", sa.Numeric(4, 2), nullable=False),
        sa.Column("why_classified", sa.Text(), nullable=False),
        sa.Column("requires_user_input", sa.Boolean(), nullable=False),
        sa.Column("decision_trace", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("classifier_version", sa.String(length=32), nullable=False),
        sa.Column("prompt_version", sa.String(length=32), nullable=False),
        sa.Column("classified_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.create_index("ix_classifier_runs_created_at", "classifier_runs", ["created_at"])
    op.create_index("ix_classifier_runs_classification_label", "classifier_runs", ["classification_label"])
    op.create_index("ix_classifier_runs_requires_user_input", "classifier_runs", ["requires_user_input"])
    op.create_index("ix_classifier_runs_direction", "classifier_runs", ["direction"])


def downgrade() -> None:
    op.drop_index("ix_classifier_runs_direction", table_name="classifier_runs")
    op.drop_index("ix_classifier_runs_requires_user_input", table_name="classifier_runs")
    op.drop_index("ix_classifier_runs_classification_label", table_name="classifier_runs")
    op.drop_index("ix_classifier_runs_created_at", table_name="classifier_runs")
    op.drop_table("classifier_runs")
