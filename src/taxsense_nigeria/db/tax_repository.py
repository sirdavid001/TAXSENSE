from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import Select, and_, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from taxsense_nigeria.db.models import (
    ClassifierRun,
    ResidencyStatus,
    StatementUpload,
    TaxReport,
    TaxReportExport,
    TaxReportItem,
    TaxReportExportStatus,
    TaxReportStaleReason,
    TaxReportUpload,
    TaxpayerProfile,
    TaxpayerType,
    Transaction,
)
from taxsense_nigeria.tax.models import PolicyReportItem, PolicyTotals


@dataclass(slots=True)
class CandidateTransactionRow:
    transaction: Transaction
    classifier_run: ClassifierRun | None


@dataclass(slots=True)
class ReportItemExportRow:
    report_item: TaxReportItem
    transaction: Transaction | None
    classifier_run: ClassifierRun | None


class TaxRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create_profile(
        self,
        *,
        display_name: str,
        taxpayer_type: str,
        residency_status: str,
        tin: str | None,
        base_currency: str,
    ) -> TaxpayerProfile:
        profile = TaxpayerProfile(
            display_name=display_name,
            taxpayer_type=taxpayer_type,
            residency_status=residency_status,
            tin=tin,
            base_currency=base_currency,
        )
        self.session.add(profile)
        await self.session.flush()
        return profile

    async def get_profile(self, profile_id: UUID) -> TaxpayerProfile | None:
        return await self.session.get(TaxpayerProfile, profile_id)

    async def list_profiles(
        self,
        *,
        limit: int,
        offset: int,
        taxpayer_type: str | None = None,
    ) -> list[TaxpayerProfile]:
        statement: Select[tuple[TaxpayerProfile]] = select(TaxpayerProfile)
        if taxpayer_type is not None:
            statement = statement.where(TaxpayerProfile.taxpayer_type == taxpayer_type)
        statement = statement.order_by(TaxpayerProfile.created_at.desc()).offset(offset).limit(limit)
        result = await self.session.execute(statement)
        return list(result.scalars().all())

    async def update_profile(
        self,
        profile: TaxpayerProfile,
        *,
        display_name: str | None = None,
        residency_status: str | None = None,
        tin: str | None = None,
        base_currency: str | None = None,
    ) -> TaxpayerProfile:
        if display_name is not None:
            profile.display_name = display_name
        if residency_status is not None:
            profile.residency_status = residency_status
        if tin is not None or tin == "":
            profile.tin = tin or None
        if base_currency is not None:
            profile.base_currency = base_currency
        await self.session.flush()
        return profile

    async def list_reports(
        self,
        *,
        limit: int,
        offset: int,
        profile_id: UUID | None = None,
        tax_year: int | None = None,
        status: str | None = None,
        latest_only: bool = True,
    ) -> list[TaxReport]:
        statement: Select[tuple[TaxReport]] = select(TaxReport)
        if profile_id is not None:
            statement = statement.where(TaxReport.profile_id == profile_id)
        if tax_year is not None:
            statement = statement.where(TaxReport.tax_year == tax_year)
        if status is not None:
            statement = statement.where(TaxReport.status == status)
        if latest_only:
            statement = statement.where(TaxReport.is_latest.is_(True))
        statement = statement.order_by(TaxReport.created_at.desc()).offset(offset).limit(limit)
        result = await self.session.execute(statement)
        return list(result.scalars().all())

    async def get_report(self, report_id: UUID) -> TaxReport | None:
        return await self.session.get(TaxReport, report_id)

    async def get_report_upload_ids(self, report_id: UUID) -> list[UUID]:
        statement = select(TaxReportUpload.upload_id).where(TaxReportUpload.report_id == report_id)
        result = await self.session.execute(statement)
        return list(result.scalars().all())

    async def get_report_items(self, report_id: UUID) -> list[TaxReportItem]:
        statement = select(TaxReportItem).where(TaxReportItem.report_id == report_id).order_by(TaxReportItem.created_at)
        result = await self.session.execute(statement)
        return list(result.scalars().all())

    async def get_report_item_export_rows(self, report_id: UUID) -> list[ReportItemExportRow]:
        statement = (
            select(TaxReportItem, Transaction, ClassifierRun)
            .join(Transaction, TaxReportItem.transaction_id == Transaction.id, isouter=True)
            .join(ClassifierRun, Transaction.classifier_run_id == ClassifierRun.id, isouter=True)
            .where(TaxReportItem.report_id == report_id)
            .order_by(TaxReportItem.created_at, TaxReportItem.id)
        )
        result = await self.session.execute(statement)
        return [
            ReportItemExportRow(report_item=report_item, transaction=transaction, classifier_run=classifier_run)
            for report_item, transaction, classifier_run in result.all()
        ]

    async def get_latest_report_for_lineage(
        self,
        lineage_id: UUID,
        *,
        for_update: bool = False,
    ) -> TaxReport | None:
        statement = (
            select(TaxReport)
            .where(
                TaxReport.lineage_id == lineage_id,
                TaxReport.is_latest.is_(True),
            )
            .limit(1)
        )
        if for_update:
            statement = statement.with_for_update()
        result = await self.session.execute(statement)
        return result.scalar_one_or_none()

    async def get_candidate_transactions(
        self,
        *,
        upload_ids: list[UUID],
        tax_year: int,
    ) -> list[CandidateTransactionRow]:
        start_date = date(tax_year, 1, 1)
        end_date = date(tax_year, 12, 31)
        statement = (
            select(Transaction, ClassifierRun)
            .join(ClassifierRun, Transaction.classifier_run_id == ClassifierRun.id, isouter=True)
            .where(
                Transaction.upload_id.in_(upload_ids),
                Transaction.is_active.is_(True),
                Transaction.transaction_date >= start_date,
                Transaction.transaction_date <= end_date,
            )
            .order_by(Transaction.transaction_date, Transaction.id)
        )
        result = await self.session.execute(statement)
        return [
            CandidateTransactionRow(transaction=transaction, classifier_run=classifier_run)
            for transaction, classifier_run in result.all()
        ]

    async def create_report(
        self,
        *,
        lineage_id: UUID,
        profile_id: UUID,
        profile_display_name: str,
        profile_taxpayer_type: str,
        profile_residency_status: str,
        profile_tin: str | None,
        profile_base_currency: str,
        tax_year: int,
        policy_code: str,
        status: str,
        supplemental_inputs_json: dict,
        missing_inputs_json: list[dict],
        totals: PolicyTotals,
        breakdown_json: dict,
        explanation_markdown: str,
        supersedes_report_id: UUID | None,
        upload_ids: list[UUID],
        report_items: list[PolicyReportItem],
        computed_at: datetime | None,
    ) -> TaxReport:
        report = TaxReport(
            lineage_id=lineage_id,
            profile_id=profile_id,
            profile_display_name=profile_display_name,
            profile_taxpayer_type=profile_taxpayer_type,
            profile_residency_status=profile_residency_status,
            profile_tin=profile_tin,
            profile_base_currency=profile_base_currency,
            tax_year=tax_year,
            policy_code=policy_code,
            status=status,
            supplemental_inputs_json=supplemental_inputs_json,
            missing_inputs_json=missing_inputs_json,
            total_income=totals.total_income,
            allowable_expenses=totals.allowable_expenses,
            disallowable_expenses=totals.disallowable_expenses,
            net_profit=totals.net_profit,
            pit_payable=totals.pit_payable,
            cit_payable=totals.cit_payable,
            vat_payable=totals.vat_payable,
            cgt_payable=totals.cgt_payable,
            wht_credit=totals.wht_credit,
            total_tax_payable=totals.total_tax_payable,
            breakdown_json=breakdown_json,
            explanation_markdown=explanation_markdown,
            supersedes_report_id=supersedes_report_id,
            is_latest=True,
            is_stale=False,
            stale_reason=None,
            stale_marked_at=None,
            computed_at=computed_at,
        )
        self.session.add(report)
        await self.session.flush()

        for upload_id in upload_ids:
            self.session.add(TaxReportUpload(report_id=report.id, upload_id=upload_id))

        for item in report_items:
            self.session.add(
                TaxReportItem(
                    report_id=report.id,
                    transaction_id=item.transaction_id,
                    source_type=item.source_type,
                    effect_type=item.effect_type,
                    included_amount=item.included_amount,
                    tax_component=item.tax_component,
                    explanation=item.explanation,
                )
            )

        await self.session.flush()
        return report

    async def get_export(
        self,
        export_id: UUID,
        *,
        for_update: bool = False,
    ) -> TaxReportExport | None:
        statement = select(TaxReportExport).where(TaxReportExport.id == export_id).limit(1)
        if for_update:
            statement = statement.with_for_update()
        result = await self.session.execute(statement)
        return result.scalar_one_or_none()

    async def get_active_or_completed_export(
        self,
        *,
        report_id: UUID,
        export_version: str,
        for_update: bool = False,
    ) -> TaxReportExport | None:
        statement = (
            select(TaxReportExport)
            .where(
                TaxReportExport.report_id == report_id,
                TaxReportExport.export_version == export_version,
                TaxReportExport.status.in_(
                    (
                        TaxReportExportStatus.QUEUED.value,
                        TaxReportExportStatus.RUNNING.value,
                        TaxReportExportStatus.COMPLETED.value,
                    )
                ),
            )
            .order_by(TaxReportExport.created_at.desc())
            .limit(1)
        )
        if for_update:
            statement = statement.with_for_update()
        result = await self.session.execute(statement)
        return result.scalar_one_or_none()

    async def create_export(
        self,
        *,
        report_id: UUID,
        export_version: str,
        actor_id: str,
        request_id: str | None,
    ) -> TaxReportExport:
        export = TaxReportExport(
            report_id=report_id,
            export_version=export_version,
            status=TaxReportExportStatus.QUEUED.value,
            actor_id=actor_id,
            request_id=request_id,
        )
        self.session.add(export)
        await self.session.flush()
        return export

    async def mark_export_running(
        self,
        export: TaxReportExport,
        *,
        started_at: datetime,
    ) -> TaxReportExport:
        export.status = TaxReportExportStatus.RUNNING.value
        export.started_at = started_at
        export.completed_at = None
        export.error_code = None
        export.error_message = None
        await self.session.flush()
        return export

    async def mark_export_completed(
        self,
        export: TaxReportExport,
        *,
        bundle_storage_key: str,
        bundle_filename: str,
        bundle_sha256: str,
        bundle_size_bytes: int,
        completed_at: datetime,
    ) -> TaxReportExport:
        export.status = TaxReportExportStatus.COMPLETED.value
        export.bundle_storage_key = bundle_storage_key
        export.bundle_filename = bundle_filename
        export.bundle_sha256 = bundle_sha256
        export.bundle_size_bytes = bundle_size_bytes
        export.completed_at = completed_at
        export.error_code = None
        export.error_message = None
        await self.session.flush()
        return export

    async def mark_export_failed(
        self,
        export: TaxReportExport,
        *,
        error_code: str,
        error_message: str,
        completed_at: datetime,
    ) -> TaxReportExport:
        export.status = TaxReportExportStatus.FAILED.value
        export.error_code = error_code
        export.error_message = error_message
        export.completed_at = completed_at
        export.bundle_storage_key = None
        export.bundle_filename = None
        export.bundle_sha256 = None
        export.bundle_size_bytes = None
        await self.session.flush()
        return export

    async def demote_latest_report(self, lineage_id: UUID) -> None:
        await self.session.execute(
            update(TaxReport)
            .where(TaxReport.lineage_id == lineage_id, TaxReport.is_latest.is_(True))
            .values(is_latest=False)
        )
        await self.session.flush()

    async def count_latest_reports(self, lineage_id: UUID) -> int:
        statement = select(func.count()).select_from(TaxReport).where(
            TaxReport.lineage_id == lineage_id,
            TaxReport.is_latest.is_(True),
        )
        result = await self.session.execute(statement)
        return int(result.scalar_one())

    async def mark_latest_reports_stale_for_upload_year(
        self,
        *,
        upload_id: UUID,
        tax_year: int,
        stale_reason: str = TaxReportStaleReason.CLASSIFICATION_CHANGED.value,
        stale_marked_at: datetime,
    ) -> int:
        report_ids = (
            select(TaxReportUpload.report_id)
            .where(TaxReportUpload.upload_id == upload_id)
            .scalar_subquery()
        )
        result = await self.session.execute(
            update(TaxReport)
            .where(
                TaxReport.id.in_(report_ids),
                TaxReport.tax_year == tax_year,
                TaxReport.is_latest.is_(True),
                TaxReport.is_stale.is_(False),
            )
            .values(
                is_stale=True,
                stale_reason=stale_reason,
                stale_marked_at=stale_marked_at,
            )
        )
        await self.session.flush()
        return int(result.rowcount or 0)
