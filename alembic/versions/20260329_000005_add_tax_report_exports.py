"""add tax report exports

Revision ID: 20260329_000005
Revises: 20260328_000004
Create Date: 2026-03-29 09:30:00.000000
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20260329_000005"
down_revision = "20260328_000004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("tax_reports", sa.Column("profile_display_name", sa.String(length=255), nullable=True))
    op.add_column("tax_reports", sa.Column("profile_taxpayer_type", sa.String(length=32), nullable=True))
    op.add_column("tax_reports", sa.Column("profile_residency_status", sa.String(length=32), nullable=True))
    op.add_column("tax_reports", sa.Column("profile_tin", sa.String(length=64), nullable=True))
    op.add_column("tax_reports", sa.Column("profile_base_currency", sa.String(length=8), nullable=True))

    bind = op.get_bind()
    bind.execute(
        sa.text(
            """
            UPDATE tax_reports
            SET
                profile_display_name = taxpayer_profiles.display_name,
                profile_taxpayer_type = taxpayer_profiles.taxpayer_type,
                profile_residency_status = taxpayer_profiles.residency_status,
                profile_tin = taxpayer_profiles.tin,
                profile_base_currency = taxpayer_profiles.base_currency
            FROM taxpayer_profiles
            WHERE tax_reports.profile_id = taxpayer_profiles.id
            """
        )
    )

    op.alter_column("tax_reports", "profile_display_name", nullable=False)
    op.alter_column("tax_reports", "profile_taxpayer_type", nullable=False)
    op.alter_column("tax_reports", "profile_residency_status", nullable=False)
    op.alter_column("tax_reports", "profile_base_currency", nullable=False)

    op.create_table(
        "tax_report_exports",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("report_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tax_reports.id"), nullable=False),
        sa.Column("export_version", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("bundle_storage_key", sa.String(length=512), nullable=True),
        sa.Column("bundle_filename", sa.String(length=255), nullable=True),
        sa.Column("bundle_sha256", sa.String(length=64), nullable=True),
        sa.Column("bundle_size_bytes", sa.Integer(), nullable=True),
        sa.Column("actor_id", sa.String(length=255), nullable=False),
        sa.Column("request_id", sa.String(length=255), nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_tax_report_exports_report_id", "tax_report_exports", ["report_id"])
    op.create_index("ix_tax_report_exports_status", "tax_report_exports", ["status"])
    op.create_index(
        "ux_tax_report_exports_report_version_active",
        "tax_report_exports",
        ["report_id", "export_version"],
        unique=True,
        postgresql_where=sa.text("status IN ('queued', 'running', 'completed')"),
    )


def downgrade() -> None:
    op.drop_index("ux_tax_report_exports_report_version_active", table_name="tax_report_exports")
    op.drop_index("ix_tax_report_exports_status", table_name="tax_report_exports")
    op.drop_index("ix_tax_report_exports_report_id", table_name="tax_report_exports")
    op.drop_table("tax_report_exports")

    op.drop_column("tax_reports", "profile_base_currency")
    op.drop_column("tax_reports", "profile_tin")
    op.drop_column("tax_reports", "profile_residency_status")
    op.drop_column("tax_reports", "profile_taxpayer_type")
    op.drop_column("tax_reports", "profile_display_name")
