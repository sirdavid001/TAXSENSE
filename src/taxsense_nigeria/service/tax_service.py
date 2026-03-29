from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any
from uuid import UUID, uuid4

from fastapi import HTTPException, status
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from taxsense_nigeria.api.logging import log_event, log_metric
from taxsense_nigeria.api.storage import StorageClient
from taxsense_nigeria.config import Settings
from taxsense_nigeria.db.models import (
    ResidencyStatus,
    TaxReport,
    TaxReportExport,
    TaxReportExportStatus,
    TaxReportItemEffectType,
    TaxReportStatus,
    TaxpayerProfile,
    TaxpayerType,
)
from taxsense_nigeria.db.tax_repository import CandidateTransactionRow, TaxRepository
from taxsense_nigeria.service.tax_export import EXPORT_VERSION
from taxsense_nigeria.tax import DEFAULT_POLICY_CODE, get_policy
from taxsense_nigeria.tax.models import CanonicalTransaction, DuplicateExclusion, MissingInput, PolicyComputationResult, PolicyTotals
from taxsense_nigeria.workers.queue import QueueClient


ZERO = Decimal("0.00")
SUPPLEMENTAL_INPUT_QUANTUM = Decimal("0.01")
SUPPLEMENTAL_INPUT_MAX = Decimal("1000000000000.00")
SUPPLEMENTAL_INPUT_FIELDS = (
    "wht_credit_amount",
    "vat_taxable_base_amount",
    "capital_gains_taxable_amount",
)
NON_SUPPLEMENTAL_BLOCKING_CODES = frozenset(
    {
        "classification_review",
        "currency_mismatch",
        "no_transactions_for_tax_year",
    }
)


@dataclass(frozen=True, slots=True)
class SupplementalInputDefinition:
    key: str
    label: str
    resolver_missing_input_codes: tuple[str, ...]
    always_applicable: bool = False


SUPPLEMENTAL_INPUT_DEFINITIONS: tuple[SupplementalInputDefinition, ...] = (
    SupplementalInputDefinition(
        key="wht_credit_amount",
        label="Withholding tax credit amount",
        resolver_missing_input_codes=(),
        always_applicable=True,
    ),
    SupplementalInputDefinition(
        key="vat_taxable_base_amount",
        label="VAT taxable base amount",
        resolver_missing_input_codes=("vat_taxable_base_required",),
    ),
    SupplementalInputDefinition(
        key="capital_gains_taxable_amount",
        label="Capital gains taxable amount",
        resolver_missing_input_codes=("capital_gains_taxable_amount_required",),
    ),
)


@dataclass(slots=True)
class CanonicalSnapshot:
    transactions: list[CanonicalTransaction]
    duplicate_exclusions: list[DuplicateExclusion]
    hash_collision_warnings: list[dict]


class TaxService:
    def __init__(
        self,
        *,
        session: AsyncSession,
        storage_client: StorageClient,
        queue_client: QueueClient,
        settings: Settings,
    ) -> None:
        self.session = session
        self.repository = TaxRepository(session)
        self.storage_client = storage_client
        self.queue_client = queue_client
        self.settings = settings

    async def create_profile(
        self,
        *,
        display_name: str,
        taxpayer_type: str,
        residency_status: str,
        tin: str | None,
        base_currency: str,
    ) -> TaxpayerProfile:
        async with self.session.begin():
            profile = await self.repository.create_profile(
                display_name=display_name.strip(),
                taxpayer_type=taxpayer_type,
                residency_status=residency_status,
                tin=tin.strip() if tin else None,
                base_currency=base_currency.strip().upper(),
            )
        await self.session.refresh(profile)
        return profile

    async def list_profiles(
        self,
        *,
        limit: int,
        offset: int,
        taxpayer_type: str | None = None,
    ) -> list[TaxpayerProfile]:
        return await self.repository.list_profiles(
            limit=limit,
            offset=offset,
            taxpayer_type=taxpayer_type,
        )

    async def get_profile(self, profile_id: UUID) -> TaxpayerProfile:
        profile = await self.repository.get_profile(profile_id)
        if profile is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"error": "taxpayer_profile_not_found", "message": "Taxpayer profile not found"},
            )
        return profile

    async def update_profile(
        self,
        profile_id: UUID,
        *,
        display_name: str | None = None,
        residency_status: str | None = None,
        tin: str | None = None,
        base_currency: str | None = None,
    ) -> TaxpayerProfile:
        async with self.session.begin():
            profile = await self.repository.get_profile(profile_id)
            if profile is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail={"error": "taxpayer_profile_not_found", "message": "Taxpayer profile not found"},
                )
            await self.repository.update_profile(
                profile,
                display_name=display_name.strip() if display_name is not None else None,
                residency_status=residency_status,
                tin=tin,
                base_currency=base_currency.strip().upper() if base_currency is not None else None,
            )
        await self.session.refresh(profile)
        return profile

    async def list_reports(
        self,
        *,
        limit: int,
        offset: int,
        profile_id: UUID | None = None,
        tax_year: int | None = None,
        status_filter: str | None = None,
        latest_only: bool = True,
    ) -> list[TaxReport]:
        return await self.repository.list_reports(
            limit=limit,
            offset=offset,
            profile_id=profile_id,
            tax_year=tax_year,
            status=status_filter,
            latest_only=latest_only,
        )

    async def get_report(self, report_id: UUID) -> TaxReport:
        report = await self.repository.get_report(report_id)
        if report is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"error": "tax_report_not_found", "message": "Tax report not found"},
            )
        return report

    async def get_report_upload_ids(self, report_id: UUID) -> list[UUID]:
        return await self.repository.get_report_upload_ids(report_id)

    async def create_report(
        self,
        *,
        profile_id: UUID,
        tax_year: int,
        upload_ids: list[UUID],
        supplemental_inputs_json: dict,
        policy_code: str | None,
        request_id: str | None = None,
    ) -> TaxReport:
        async with self.session.begin():
            await self._set_snapshot_isolation()
            profile = await self._load_supported_profile(profile_id)
            resolved_policy_code = policy_code or DEFAULT_POLICY_CODE
            report = await self._build_report(
                profile=profile,
                tax_year=tax_year,
                upload_ids=upload_ids,
                supplemental_inputs_json=supplemental_inputs_json,
                policy_code=resolved_policy_code,
                lineage_id=uuid4(),
                supersedes_report_id=None,
            )
        await self.session.refresh(report)
        log_event(
            "taxsense.runtime",
            "tax_report.created",
            request_id=request_id,
            report_id=str(report.id),
            profile_id=str(report.profile_id),
            status=report.status,
            tax_year=report.tax_year,
        )
        log_metric(
            "tax_report_create_total",
            request_id=request_id,
            report_id=str(report.id),
            profile_id=str(report.profile_id),
            status=report.status,
        )
        return report

    async def recompute_report(
        self,
        *,
        report_id: UUID,
        supplemental_inputs_json: dict | None,
        request_id: str | None = None,
    ) -> TaxReport:
        async with self.session.begin():
            await self._set_snapshot_isolation()
            target_report = await self.get_report(report_id)
            latest_report = await self.repository.get_latest_report_for_lineage(
                target_report.lineage_id,
                for_update=True,
            )
            if latest_report is None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail={"error": "report_lineage_missing_latest", "message": "Latest report for lineage not found"},
                )
            report = await self._create_successor_report_from_latest(
                latest_report=latest_report,
                supplemental_inputs_json=supplemental_inputs_json or dict(latest_report.supplemental_inputs_json),
            )
        await self.session.refresh(report)
        self._log_recomputed_report(report, request_id=request_id)
        return report

    async def get_supplemental_inputs(self, report_id: UUID) -> dict[str, Any]:
        report = await self._get_report_or_raise_supplemental(report_id)
        latest_report = await self.repository.get_latest_report_for_lineage(report.lineage_id)
        if latest_report is None:
            raise self._supplemental_error(
                status.HTTP_409_CONFLICT,
                "REPORT_LINEAGE_MISSING_LATEST",
                "Latest report for lineage not found.",
            )
        snapshot = await self._build_snapshot_for_report(report)
        canonical_inputs = self._normalize_existing_supplemental_inputs(dict(report.supplemental_inputs_json))
        blocking_codes = self._blocking_missing_input_codes(report.missing_inputs_json)
        is_latest = latest_report.id == report.id
        return {
            "report_id": report.id,
            "latest_report_id": latest_report.id,
            "is_latest": is_latest,
            "expected_currency": report.profile_base_currency,
            "supplemental_inputs_json": canonical_inputs,
            "missing_inputs": list(report.missing_inputs_json),
            "submission_allowed": is_latest and not blocking_codes,
            "blocking_missing_input_codes": blocking_codes,
            "inputs": self._build_supplemental_input_definitions(
                snapshot=snapshot,
                report=report,
                current_inputs=canonical_inputs,
            ),
        }

    async def submit_supplemental_inputs(
        self,
        *,
        report_id: UUID,
        payload: Any,
        request_id: str | None = None,
    ) -> tuple[TaxReport, bool]:
        async with self.session.begin():
            await self._set_snapshot_isolation()
            target_report = await self._get_report_or_raise_supplemental(report_id)
            latest_report = await self.repository.get_latest_report_for_lineage(
                target_report.lineage_id,
                for_update=True,
            )
            if latest_report is None:
                raise self._supplemental_error(
                    status.HTTP_409_CONFLICT,
                    "REPORT_LINEAGE_MISSING_LATEST",
                    "Latest report for lineage not found.",
                )
            if latest_report.id != target_report.id:
                raise self._supplemental_error(
                    status.HTTP_409_CONFLICT,
                    "NON_LATEST_REPORT",
                    "Supplemental inputs can only be submitted for the latest report in the lineage.",
                    latest_report_id=str(latest_report.id),
                )

            blocking_codes = self._blocking_missing_input_codes(latest_report.missing_inputs_json)
            if blocking_codes:
                raise self._supplemental_error(
                    status.HTTP_409_CONFLICT,
                    "SUPPLEMENTAL_INPUTS_BLOCKED",
                    "Supplemental inputs cannot be submitted until non-supplemental blockers are resolved.",
                    blocking_missing_input_codes=blocking_codes,
                )
            current_inputs = self._normalize_existing_supplemental_inputs(dict(latest_report.supplemental_inputs_json))
            changes = self._normalize_submit_payload(
                payload=payload,
                expected_currency=latest_report.profile_base_currency,
            )
            merged_inputs = self._merge_supplemental_inputs(
                current_inputs=current_inputs,
                changes=changes,
            )
            if merged_inputs == current_inputs:
                report = latest_report
                idempotent = True
            else:
                report = await self._create_successor_report_from_latest(
                    latest_report=latest_report,
                    supplemental_inputs_json=merged_inputs,
                )
                idempotent = False

        if not idempotent:
            await self.session.refresh(report)
            self._log_recomputed_report(report, request_id=request_id)
        return report, idempotent

    async def create_export(
        self,
        *,
        report_id: UUID,
        actor_id: str,
        request_id: str | None = None,
    ) -> TaxReportExport:
        should_enqueue = False
        export_id: UUID | None = None
        try:
            async with self.session.begin():
                report = await self.repository.get_report(report_id)
                if report is None:
                    raise self._export_error(
                        status.HTTP_404_NOT_FOUND,
                        "REPORT_NOT_FOUND",
                        "Tax report not found.",
                    )
                self._ensure_report_exportable(report)
                export = await self.repository.get_active_or_completed_export(
                    report_id=report_id,
                    export_version=EXPORT_VERSION,
                    for_update=True,
                )
                if export is None:
                    export = await self.repository.create_export(
                        report_id=report_id,
                        export_version=EXPORT_VERSION,
                        actor_id=actor_id,
                        request_id=request_id,
                    )
                    should_enqueue = True
                elif export.status == TaxReportExportStatus.RUNNING.value and self._is_running_export_stale(export):
                    should_enqueue = True

                export_id = export.id
        except IntegrityError:
            await self.session.rollback()
            export = await self.repository.get_active_or_completed_export(
                report_id=report_id,
                export_version=EXPORT_VERSION,
            )
            if export is None:
                raise
            export_id = export.id

        assert export_id is not None
        export = await self.get_export(export_id)
        if should_enqueue:
            await self.queue_client.enqueue_tax_report_export(export_id=str(export.id))
            log_event(
                "taxsense.runtime",
                "tax_report_export.requested",
                report_id=str(export.report_id),
                export_id=str(export.id),
                actor_id=actor_id,
                request_id=request_id,
                export_version=export.export_version,
                status=export.status,
            )
        return export

    async def get_export(self, export_id: UUID) -> TaxReportExport:
        export = await self.repository.get_export(export_id)
        if export is None:
            raise self._export_error(
                status.HTTP_404_NOT_FOUND,
                "EXPORT_NOT_FOUND",
                "Tax report export not found.",
            )
        return export

    async def download_export_bundle(self, export_id: UUID) -> tuple[TaxReportExport, bytes]:
        export = await self.get_export(export_id)
        if export.status != TaxReportExportStatus.COMPLETED.value or export.bundle_storage_key is None:
            raise self._export_error(
                status.HTTP_409_CONFLICT,
                "EXPORT_NOT_READY",
                "Tax report export is not ready for download.",
            )
        bundle_bytes = await self.storage_client.download_bytes(key=export.bundle_storage_key)
        expected_size = export.bundle_size_bytes or 0
        if len(bundle_bytes) != expected_size:
            raise self._export_error(
                status.HTTP_500_INTERNAL_SERVER_ERROR,
                "EXPORT_SIZE_MISMATCH",
                "Downloaded export size does not match stored metadata.",
                expected_size_bytes=expected_size,
                actual_size_bytes=len(bundle_bytes),
            )
        return export, bundle_bytes

    async def _load_supported_profile(self, profile_id: UUID) -> TaxpayerProfile:
        profile = await self.repository.get_profile(profile_id)
        if profile is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"error": "taxpayer_profile_not_found", "message": "Taxpayer profile not found"},
            )
        if profile.taxpayer_type not in {TaxpayerType.COMPANY.value, TaxpayerType.INDIVIDUAL.value}:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail={
                    "error": "unsupported_taxpayer_type",
                    "message": "Only COMPANY and INDIVIDUAL taxpayers are supported in v1",
                },
            )
        return profile

    async def _get_report_or_raise_supplemental(self, report_id: UUID) -> TaxReport:
        report = await self.repository.get_report(report_id)
        if report is None:
            raise self._supplemental_error(
                status.HTTP_404_NOT_FOUND,
                "REPORT_NOT_FOUND",
                "Tax report not found.",
            )
        return report

    async def _set_snapshot_isolation(self) -> None:
        dialect_name = self.session.bind.dialect.name if self.session.bind is not None else ""
        if dialect_name != "postgresql":
            return
        try:
            await self.session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"))
        except Exception:
            await self.session.execute(text("SET TRANSACTION ISOLATION LEVEL SERIALIZABLE"))

    async def _build_report(
        self,
        *,
        profile: TaxpayerProfile,
        tax_year: int,
        upload_ids: list[UUID],
        supplemental_inputs_json: dict,
        policy_code: str,
        lineage_id: UUID,
        supersedes_report_id: UUID | None,
    ) -> TaxReport:
        try:
            policy = get_policy(policy_code)
        except KeyError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail={"error": "unsupported_policy_code", "message": str(exc)},
            ) from exc

        candidate_rows = await self.repository.get_candidate_transactions(
            upload_ids=upload_ids,
            tax_year=tax_year,
        )
        snapshot = self._build_canonical_snapshot(candidate_rows)
        precompute_missing_inputs = self._evaluate_precompute_guards(
            profile=profile,
            canonical_transactions=snapshot.transactions,
        )

        if precompute_missing_inputs:
            result = self._build_incomplete_result(
                missing_inputs=precompute_missing_inputs,
                snapshot=snapshot,
                supplemental_inputs_json=supplemental_inputs_json,
                policy_code=policy_code,
            )
        else:
            if profile.taxpayer_type == TaxpayerType.COMPANY.value:
                result = policy.compute_company_report(
                    transactions=snapshot.transactions,
                    supplemental_inputs=supplemental_inputs_json,
                )
            elif profile.taxpayer_type == TaxpayerType.INDIVIDUAL.value:
                result = policy.compute_individual_report(
                    transactions=snapshot.transactions,
                    supplemental_inputs=supplemental_inputs_json,
                )
            else:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail={
                        "error": "unsupported_taxpayer_type",
                        "message": f"Unsupported taxpayer type: {profile.taxpayer_type}",
                    },
                )
            result.breakdown = self._merge_breakdowns(
                snapshot=snapshot,
                policy_code=policy_code,
                policy_breakdown=result.breakdown,
            )
            if result.status == TaxReportStatus.INCOMPLETE.value:
                result.explanation_markdown = self._append_incomplete_snapshot_context(
                    explanation_markdown=result.explanation_markdown,
                    duplicate_count=len(snapshot.duplicate_exclusions),
                )

        final_status = result.status
        if final_status == TaxReportStatus.COMPLETE.value:
            consistency_error = self._validate_complete_report_consistency(result)
            if consistency_error is not None:
                result = self._build_failed_result(
                    policy_code=policy_code,
                    snapshot=snapshot,
                    error_message=consistency_error,
                )
                final_status = TaxReportStatus.FAILED.value

        report = await self.repository.create_report(
            lineage_id=lineage_id,
            profile_id=profile.id,
            profile_display_name=profile.display_name,
            profile_taxpayer_type=profile.taxpayer_type,
            profile_residency_status=profile.residency_status,
            profile_tin=profile.tin,
            profile_base_currency=profile.base_currency,
            tax_year=tax_year,
            policy_code=policy_code,
            status=final_status,
            supplemental_inputs_json=supplemental_inputs_json,
            missing_inputs_json=[missing_input.to_dict() for missing_input in result.missing_inputs],
            totals=result.totals,
            breakdown_json=result.breakdown,
            explanation_markdown=result.explanation_markdown,
            supersedes_report_id=supersedes_report_id,
            upload_ids=upload_ids,
            report_items=result.report_items,
            computed_at=datetime.now(UTC),
        )
        latest_count = await self.repository.count_latest_reports(lineage_id)
        if latest_count != 1:
            raise RuntimeError("Exactly one latest report must exist per lineage")
        return report

    async def _create_successor_report_from_latest(
        self,
        *,
        latest_report: TaxReport,
        supplemental_inputs_json: dict[str, Any],
    ) -> TaxReport:
        profile = await self._load_supported_profile(latest_report.profile_id)
        upload_ids = await self.repository.get_report_upload_ids(latest_report.id)
        await self.repository.demote_latest_report(latest_report.lineage_id)
        return await self._build_report(
            profile=profile,
            tax_year=latest_report.tax_year,
            upload_ids=upload_ids,
            supplemental_inputs_json=supplemental_inputs_json,
            policy_code=latest_report.policy_code,
            lineage_id=latest_report.lineage_id,
            supersedes_report_id=latest_report.id,
        )

    async def _build_snapshot_for_report(self, report: TaxReport) -> CanonicalSnapshot:
        upload_ids = await self.repository.get_report_upload_ids(report.id)
        candidate_rows = await self.repository.get_candidate_transactions(
            upload_ids=upload_ids,
            tax_year=report.tax_year,
        )
        return self._build_canonical_snapshot(candidate_rows)

    def _build_supplemental_input_definitions(
        self,
        *,
        snapshot: CanonicalSnapshot,
        report: TaxReport,
        current_inputs: dict[str, Any],
    ) -> list[dict[str, Any]]:
        missing_codes = {str(item.get("code")) for item in report.missing_inputs_json}
        vat_applicable = any(transaction.tax_tag == "VAT_APPLICABLE" for transaction in snapshot.transactions)
        capital_gains_applicable = any(transaction.tax_tag == "CAPITAL_GAIN" for transaction in snapshot.transactions)
        applicability_by_key = {
            "wht_credit_amount": True,
            "vat_taxable_base_amount": vat_applicable,
            "capital_gains_taxable_amount": capital_gains_applicable,
        }
        definitions: list[dict[str, Any]] = []
        for definition in SUPPLEMENTAL_INPUT_DEFINITIONS:
            required = any(code in missing_codes for code in definition.resolver_missing_input_codes)
            definitions.append(
                {
                    "key": definition.key,
                    "label": definition.label,
                    "value_type": "money",
                    "applicable": applicability_by_key[definition.key] or definition.always_applicable,
                    "required": required,
                    "current_value": current_inputs.get(definition.key),
                    "resolver_missing_input_codes": list(definition.resolver_missing_input_codes),
                }
            )
        return definitions

    def _blocking_missing_input_codes(self, missing_inputs: list[dict[str, Any]]) -> list[str]:
        blocking_codes = []
        for item in missing_inputs:
            code = str(item.get("code", "")).strip()
            if code in NON_SUPPLEMENTAL_BLOCKING_CODES:
                blocking_codes.append(code)
        return blocking_codes

    def _normalize_submit_payload(
        self,
        *,
        payload: Any,
        expected_currency: str,
    ) -> dict[str, str | None]:
        extra_fields = sorted((getattr(payload, "model_extra", None) or {}).keys())
        if extra_fields:
            raise self._supplemental_error(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "UNKNOWN_INPUT_FIELD",
                "Unknown supplemental input field provided.",
                field=extra_fields[0],
            )

        fields_set = set(getattr(payload, "model_fields_set", set()))
        raw_currency = getattr(payload, "currency", None)
        if "currency" not in fields_set or raw_currency is None or not str(raw_currency).strip():
            raise self._supplemental_error(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "MISSING_REQUIRED_FIELD",
                "currency is required.",
                field="currency",
            )

        actual_currency = str(raw_currency).strip().upper()
        expected_currency_normalized = expected_currency.strip().upper()
        if actual_currency != expected_currency_normalized:
            raise self._supplemental_error(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "INPUT_CURRENCY_MISMATCH",
                "Submitted currency does not match the report currency.",
                field="currency",
                expected_currency=expected_currency_normalized,
                actual_currency=actual_currency,
            )

        normalized: dict[str, str | None] = {}
        for field_name in SUPPLEMENTAL_INPUT_FIELDS:
            if field_name not in fields_set:
                continue
            raw_value = getattr(payload, field_name, None)
            if raw_value is None:
                normalized[field_name] = None
                continue
            normalized[field_name] = self._normalize_money_value(field_name, raw_value)
        return normalized

    def _normalize_money_value(self, field_name: str, raw_value: Any) -> str:
        candidate = raw_value.strip() if isinstance(raw_value, str) else str(raw_value)
        try:
            value = Decimal(candidate)
        except (InvalidOperation, ValueError, TypeError):
            raise self._supplemental_error(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "INVALID_DECIMAL",
                f"{field_name} must be a valid decimal value.",
                field=field_name,
            ) from None
        if not value.is_finite():
            raise self._supplemental_error(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "INVALID_DECIMAL",
                f"{field_name} must be a valid decimal value.",
                field=field_name,
            )
        quantized = value.quantize(SUPPLEMENTAL_INPUT_QUANTUM, rounding=ROUND_HALF_UP)
        if quantized < ZERO:
            raise self._supplemental_error(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "NEGATIVE_VALUE_NOT_ALLOWED",
                f"{field_name} must be zero or greater.",
                field=field_name,
            )
        if quantized > SUPPLEMENTAL_INPUT_MAX:
            raise self._supplemental_error(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "VALUE_OUT_OF_RANGE",
                f"{field_name} exceeds the maximum supported value.",
                field=field_name,
                max_value=f"{SUPPLEMENTAL_INPUT_MAX:.2f}",
            )
        return f"{quantized:.2f}"

    def _normalize_existing_supplemental_inputs(self, supplemental_inputs: dict[str, Any]) -> dict[str, Any]:
        normalized: dict[str, Any] = {}
        for key, value in supplemental_inputs.items():
            if key in SUPPLEMENTAL_INPUT_FIELDS:
                if value is None:
                    continue
                normalized[key] = self._normalize_money_value(key, value)
            else:
                normalized[key] = value
        return normalized

    def _merge_supplemental_inputs(
        self,
        *,
        current_inputs: dict[str, Any],
        changes: dict[str, str | None],
    ) -> dict[str, Any]:
        merged = dict(current_inputs)
        for field_name, value in changes.items():
            if value is None:
                merged.pop(field_name, None)
            else:
                merged[field_name] = value
        return merged

    def _supplemental_error(
        self,
        status_code: int,
        code: str,
        message: str,
        **context: Any,
    ) -> HTTPException:
        detail: dict[str, Any] = {"code": code, "message": message}
        detail.update(context)
        return HTTPException(status_code=status_code, detail=detail)

    def _export_error(
        self,
        status_code: int,
        code: str,
        message: str,
        **context: Any,
    ) -> HTTPException:
        detail: dict[str, Any] = {"code": code, "message": message}
        detail.update(context)
        return HTTPException(status_code=status_code, detail=detail)

    def _ensure_report_exportable(self, report: TaxReport) -> None:
        if report.status != TaxReportStatus.COMPLETE.value or report.is_stale:
            raise self._export_error(
                status.HTTP_409_CONFLICT,
                "REPORT_NOT_EXPORTABLE",
                "Only complete non-stale reports can be exported.",
                report_status=report.status,
                is_stale=report.is_stale,
            )

    def _is_running_export_stale(self, export: TaxReportExport) -> bool:
        reference_time = export.started_at or export.created_at
        if reference_time.tzinfo is None:
            reference_time = reference_time.replace(tzinfo=UTC)
        stale_after = timedelta(minutes=self.settings.export_running_stale_timeout_minutes)
        return datetime.now(UTC) - reference_time >= stale_after

    def _log_recomputed_report(self, report: TaxReport, *, request_id: str | None) -> None:
        log_event(
            "taxsense.runtime",
            "tax_report.recomputed",
            request_id=request_id,
            report_id=str(report.id),
            supersedes_report_id=str(report.supersedes_report_id) if report.supersedes_report_id else None,
            profile_id=str(report.profile_id),
            status=report.status,
            tax_year=report.tax_year,
        )
        log_metric(
            "tax_report_recompute_total",
            request_id=request_id,
            report_id=str(report.id),
            supersedes_report_id=str(report.supersedes_report_id) if report.supersedes_report_id else None,
            profile_id=str(report.profile_id),
            status=report.status,
        )

    def _build_canonical_snapshot(
        self,
        candidate_rows: list[CandidateTransactionRow],
    ) -> CanonicalSnapshot:
        canonical_transactions: list[CanonicalTransaction] = []
        duplicate_exclusions: list[DuplicateExclusion] = []
        hash_collision_warnings: list[dict] = []
        by_hash: dict[str, CanonicalTransaction] = {}
        by_identity: dict[tuple[str, datetime.date, Decimal, str], CanonicalTransaction] = {}

        for row in candidate_rows:
            classifier_run = row.classifier_run
            canonical_transaction = CanonicalTransaction(
                transaction_id=row.transaction.id,
                upload_id=row.transaction.upload_id,
                transaction_hash=row.transaction.transaction_hash,
                transaction_date=row.transaction.transaction_date,
                description_raw=row.transaction.description_raw,
                amount=row.transaction.amount,
                currency=row.transaction.currency,
                direction=row.transaction.direction,
                classification_label=classifier_run.classification_label if classifier_run else "UNKNOWN",
                classification_type=classifier_run.classification_type if classifier_run else "NEUTRAL",
                tax_tag=classifier_run.tax_tag if classifier_run else "UNKNOWN",
                vat_flag=classifier_run.vat_flag if classifier_run else False,
                wht_applicable=classifier_run.wht_applicable if classifier_run else False,
                requires_user_input=classifier_run.requires_user_input if classifier_run else True,
            )
            identity_key = canonical_transaction.identity_key()
            kept_by_identity = by_identity.get(identity_key)
            if kept_by_identity is not None:
                duplicate_exclusions.append(
                    DuplicateExclusion(
                        kept_transaction_id=kept_by_identity.transaction_id,
                        excluded_transaction_id=canonical_transaction.transaction_id,
                        transaction_hash=canonical_transaction.transaction_hash,
                        reason="duplicate_transaction_hash_identity_match",
                    )
                )
                continue

            kept_by_hash = by_hash.get(canonical_transaction.transaction_hash)
            if kept_by_hash is not None and kept_by_hash.identity_key() != identity_key:
                hash_collision_warnings.append(
                    {
                        "transaction_hash": canonical_transaction.transaction_hash,
                        "kept_transaction_id": str(kept_by_hash.transaction_id),
                        "colliding_transaction_id": str(canonical_transaction.transaction_id),
                    }
                )

            by_hash.setdefault(canonical_transaction.transaction_hash, canonical_transaction)
            by_identity[identity_key] = canonical_transaction
            canonical_transactions.append(canonical_transaction)

        return CanonicalSnapshot(
            transactions=canonical_transactions,
            duplicate_exclusions=duplicate_exclusions,
            hash_collision_warnings=hash_collision_warnings,
        )

    def _evaluate_precompute_guards(
        self,
        *,
        profile: TaxpayerProfile,
        canonical_transactions: list[CanonicalTransaction],
    ) -> list[MissingInput]:
        missing_inputs: list[MissingInput] = []
        if not canonical_transactions:
            missing_inputs.append(
                MissingInput(
                    code="no_transactions_for_tax_year",
                    message="No eligible transactions were found for the selected tax year and uploads.",
                )
            )
            return missing_inputs

        profile_currency = profile.base_currency.upper().strip()
        transaction_ids_requiring_review = [
            transaction.transaction_id
            for transaction in canonical_transactions
            if transaction.requires_user_input
        ]
        if transaction_ids_requiring_review:
            missing_inputs.append(
                MissingInput(
                    code="classification_review",
                    message="At least one included transaction still requires classification review.",
                    transaction_ids=transaction_ids_requiring_review,
                )
            )

        mixed_currency_ids = [
            transaction.transaction_id
            for transaction in canonical_transactions
            if transaction.currency.upper().strip() != profile_currency
        ]
        if mixed_currency_ids:
            missing_inputs.append(
                MissingInput(
                    code="currency_mismatch",
                    message="Included transactions use a currency that does not match the taxpayer base currency.",
                    transaction_ids=mixed_currency_ids,
                )
            )

        return missing_inputs

    def _merge_breakdowns(
        self,
        *,
        snapshot: CanonicalSnapshot,
        policy_code: str,
        policy_breakdown: dict,
    ) -> dict:
        breakdown = {
            "policy_code": policy_code,
            "canonical_snapshot": {
                "transaction_count": len(snapshot.transactions),
                "transaction_ids": [str(transaction.transaction_id) for transaction in snapshot.transactions],
            },
            "duplicate_exclusions": [item.to_dict() for item in snapshot.duplicate_exclusions],
            "hash_collision_warnings": list(snapshot.hash_collision_warnings),
        }
        breakdown.update(policy_breakdown)
        return breakdown

    def _build_incomplete_result(
        self,
        *,
        missing_inputs: list[MissingInput],
        snapshot: CanonicalSnapshot,
        supplemental_inputs_json: dict,
        policy_code: str,
    ) -> PolicyComputationResult:
        explanation_markdown = "\n".join(
            [
                "## Income Summary",
                "- Final income totals were not computed.",
                "",
                "## Expense Summary",
                "- Final expense totals were not computed.",
                "",
                "## Tax Computation Steps",
                "- Tax computation did not run because required pre-computation guards failed.",
                "",
                "## Incomplete Reasons",
                *[f"- {missing_input.message}" for missing_input in missing_inputs],
            ]
        )
        return PolicyComputationResult(
            status=TaxReportStatus.INCOMPLETE.value,
            totals=PolicyTotals(),
            missing_inputs=missing_inputs,
            breakdown=self._merge_breakdowns(
                snapshot=snapshot,
                policy_code=policy_code,
                policy_breakdown={
                    "supplemental_inputs_received": supplemental_inputs_json,
                },
            ),
            explanation_markdown=explanation_markdown,
            report_items=[],
        )

    def _build_failed_result(
        self,
        *,
        policy_code: str,
        snapshot: CanonicalSnapshot,
        error_message: str,
    ) -> PolicyComputationResult:
        return PolicyComputationResult(
            status=TaxReportStatus.FAILED.value,
            totals=PolicyTotals(),
            missing_inputs=[],
            breakdown=self._merge_breakdowns(
                snapshot=snapshot,
                policy_code=policy_code,
                policy_breakdown={"error": error_message},
            ),
            explanation_markdown="\n".join(
                [
                    "## Income Summary",
                    "- Report generation failed before final totals were persisted.",
                    "",
                    "## Expense Summary",
                    "- Report generation failed before final totals were persisted.",
                    "",
                    "## Tax Computation Steps",
                    f"- Error: {error_message}",
                ]
            ),
            report_items=[],
        )

    def _append_incomplete_snapshot_context(
        self,
        *,
        explanation_markdown: str,
        duplicate_count: int,
    ) -> str:
        return "\n".join(
            [
                explanation_markdown,
                "",
                "## Snapshot Notes",
                f"- Duplicate exclusions applied: {duplicate_count}",
            ]
        )

    def _validate_complete_report_consistency(self, result: PolicyComputationResult) -> str | None:
        totals = result.totals
        if totals.total_income is None or totals.allowable_expenses is None or totals.disallowable_expenses is None:
            return "Complete reports must not contain NULL totals."

        income_sum = sum(
            item.included_amount
            for item in result.report_items
            if item.effect_type == TaxReportItemEffectType.INCOME.value
        )
        allowable_sum = sum(
            item.included_amount
            for item in result.report_items
            if item.effect_type == TaxReportItemEffectType.ALLOWABLE_EXPENSE.value
        )
        disallowable_sum = sum(
            item.included_amount
            for item in result.report_items
            if item.effect_type == TaxReportItemEffectType.DISALLOWABLE_EXPENSE.value
        )
        tax_component_totals = {
            item.tax_component: item.included_amount
            for item in result.report_items
            if item.effect_type == TaxReportItemEffectType.TAX_COMPONENT.value
        }

        checks = [
            (totals.total_income, income_sum, "total_income"),
            (totals.allowable_expenses, allowable_sum, "allowable_expenses"),
            (totals.disallowable_expenses, disallowable_sum, "disallowable_expenses"),
            (totals.pit_payable, tax_component_totals.get("pit_payable", ZERO), "pit_payable"),
            (totals.cit_payable, tax_component_totals.get("cit_payable", ZERO), "cit_payable"),
            (totals.vat_payable, tax_component_totals.get("vat_payable", ZERO), "vat_payable"),
            (totals.cgt_payable, tax_component_totals.get("cgt_payable", ZERO), "cgt_payable"),
            (totals.wht_credit, tax_component_totals.get("wht_credit", ZERO), "wht_credit"),
        ]
        for expected, actual, field_name in checks:
            if expected != actual:
                return f"Breakdown consistency check failed for {field_name}."

        breakdown_totals = result.breakdown.get("totals", {})
        for field_name in (
            "total_income",
            "allowable_expenses",
            "disallowable_expenses",
            "net_profit",
            "pit_payable",
            "cit_payable",
            "vat_payable",
            "cgt_payable",
            "wht_credit",
            "total_tax_payable",
        ):
            value = getattr(totals, field_name)
            breakdown_value = breakdown_totals.get(field_name)
            if value is not None and breakdown_value != str(value):
                return f"Breakdown total mismatch for {field_name}."

        if totals.net_profit != totals.total_income - totals.allowable_expenses:
            return "Net profit consistency check failed."
        expected_total_tax = max(
            totals.pit_payable + totals.cit_payable + totals.vat_payable + totals.cgt_payable - totals.wht_credit,
            ZERO,
        )
        if totals.total_tax_payable != expected_total_tax:
            return "Total tax payable consistency check failed."

        headings = [
            "## Income Summary",
            "## Expense Summary",
            "## Tax Computation Steps",
        ]
        for heading in headings:
            if heading not in result.explanation_markdown:
                return f"Explanation markdown missing required section: {heading}."
        return None
