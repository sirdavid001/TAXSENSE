"""create tax tables

Revision ID: 20260328_000003
Revises: 20260328_000002
Create Date: 2026-03-28 16:00:00.000000
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20260328_000003"
down_revision = "20260328_000002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "taxpayer_profiles",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("display_name", sa.String(length=255), nullable=False),
        sa.Column("taxpayer_type", sa.String(length=32), nullable=False),
        sa.Column("residency_status", sa.String(length=32), nullable=False),
        sa.Column("tin", sa.String(length=64), nullable=True),
        sa.Column("base_currency", sa.String(length=8), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("ix_taxpayer_profiles_taxpayer_type", "taxpayer_profiles", ["taxpayer_type"])

    op.create_table(
        "tax_reports",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("lineage_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("profile_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("taxpayer_profiles.id"), nullable=False),
        sa.Column("tax_year", sa.Integer(), nullable=False),
        sa.Column("policy_code", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("supplemental_inputs_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("missing_inputs_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("total_income", sa.Numeric(18, 2), nullable=True),
        sa.Column("allowable_expenses", sa.Numeric(18, 2), nullable=True),
        sa.Column("disallowable_expenses", sa.Numeric(18, 2), nullable=True),
        sa.Column("net_profit", sa.Numeric(18, 2), nullable=True),
        sa.Column("pit_payable", sa.Numeric(18, 2), nullable=True),
        sa.Column("cit_payable", sa.Numeric(18, 2), nullable=True),
        sa.Column("vat_payable", sa.Numeric(18, 2), nullable=True),
        sa.Column("cgt_payable", sa.Numeric(18, 2), nullable=True),
        sa.Column("wht_credit", sa.Numeric(18, 2), nullable=True),
        sa.Column("total_tax_payable", sa.Numeric(18, 2), nullable=True),
        sa.Column("breakdown_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("explanation_markdown", sa.Text(), nullable=False),
        sa.Column("supersedes_report_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tax_reports.id"), nullable=True),
        sa.Column("is_latest", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("computed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("ix_tax_reports_profile_id", "tax_reports", ["profile_id"])
    op.create_index("ix_tax_reports_tax_year", "tax_reports", ["tax_year"])
    op.create_index("ix_tax_reports_status", "tax_reports", ["status"])
    op.create_index("ix_tax_reports_lineage_id", "tax_reports", ["lineage_id"])
    op.create_index("ix_tax_reports_is_latest", "tax_reports", ["is_latest"])
    op.create_index(
        "ux_tax_reports_lineage_latest",
        "tax_reports",
        ["lineage_id"],
        unique=True,
        postgresql_where=sa.text("is_latest = true"),
    )

    op.create_table(
        "tax_report_uploads",
        sa.Column("report_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tax_reports.id"), primary_key=True),
        sa.Column("upload_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("statement_uploads.id"), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )

    op.create_table(
        "tax_report_items",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("report_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tax_reports.id"), nullable=False),
        sa.Column("transaction_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("transactions.id"), nullable=True),
        sa.Column("source_type", sa.String(length=32), nullable=False),
        sa.Column("effect_type", sa.String(length=32), nullable=False),
        sa.Column("included_amount", sa.Numeric(18, 2), nullable=False),
        sa.Column("tax_component", sa.String(length=32), nullable=True),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("ix_tax_report_items_report_id", "tax_report_items", ["report_id"])
    op.create_index("ix_tax_report_items_transaction_id", "tax_report_items", ["transaction_id"])


def downgrade() -> None:
    op.drop_index("ix_tax_report_items_transaction_id", table_name="tax_report_items")
    op.drop_index("ix_tax_report_items_report_id", table_name="tax_report_items")
    op.drop_table("tax_report_items")

    op.drop_table("tax_report_uploads")

    op.drop_index("ux_tax_reports_lineage_latest", table_name="tax_reports")
    op.drop_index("ix_tax_reports_is_latest", table_name="tax_reports")
    op.drop_index("ix_tax_reports_lineage_id", table_name="tax_reports")
    op.drop_index("ix_tax_reports_status", table_name="tax_reports")
    op.drop_index("ix_tax_reports_tax_year", table_name="tax_reports")
    op.drop_index("ix_tax_reports_profile_id", table_name="tax_reports")
    op.drop_table("tax_reports")

    op.drop_index("ix_taxpayer_profiles_taxpayer_type", table_name="taxpayer_profiles")
    op.drop_table("taxpayer_profiles")
