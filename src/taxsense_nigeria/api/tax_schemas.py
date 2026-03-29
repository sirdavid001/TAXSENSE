from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from taxsense_nigeria.db.models import ResidencyStatus, TaxReport, TaxReportExport, TaxpayerProfile, TaxpayerType


class TaxpayerProfileCreateRequest(BaseModel):
    display_name: str = Field(min_length=1, max_length=255)
    taxpayer_type: TaxpayerType
    residency_status: ResidencyStatus
    tin: str | None = Field(default=None, max_length=64)
    base_currency: str = Field(min_length=1, max_length=8)

    @field_validator("display_name")
    @classmethod
    def validate_display_name(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("display_name must not be empty")
        return normalized

    @field_validator("base_currency")
    @classmethod
    def normalize_currency(cls, value: str) -> str:
        normalized = value.strip().upper()
        if not normalized:
            raise ValueError("base_currency must not be empty")
        return normalized


class TaxpayerProfileUpdateRequest(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=255)
    residency_status: ResidencyStatus | None = None
    tin: str | None = Field(default=None, max_length=64)
    base_currency: str | None = Field(default=None, min_length=1, max_length=8)

    @field_validator("display_name")
    @classmethod
    def validate_display_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        if not normalized:
            raise ValueError("display_name must not be empty")
        return normalized

    @field_validator("base_currency")
    @classmethod
    def normalize_currency(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip().upper()
        if not normalized:
            raise ValueError("base_currency must not be empty")
        return normalized


class TaxpayerProfileResponse(BaseModel):
    id: UUID
    display_name: str
    taxpayer_type: str
    residency_status: str
    tin: str | None
    base_currency: str
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_model(cls, model: TaxpayerProfile) -> "TaxpayerProfileResponse":
        return cls(
            id=model.id,
            display_name=model.display_name,
            taxpayer_type=model.taxpayer_type,
            residency_status=model.residency_status,
            tin=model.tin,
            base_currency=model.base_currency,
            created_at=model.created_at,
            updated_at=model.updated_at,
        )


class TaxpayerProfileListResponse(BaseModel):
    items: list[TaxpayerProfileResponse]
    limit: int
    offset: int


class TaxReportCreateRequest(BaseModel):
    profile_id: UUID
    tax_year: int = Field(ge=2000, le=2100)
    upload_ids: list[UUID] = Field(min_length=1)
    supplemental_inputs_json: dict[str, Any] = Field(default_factory=dict)
    policy_code: str | None = Field(default=None, min_length=1, max_length=32)


class TaxReportRecomputeRequest(BaseModel):
    supplemental_inputs_json: dict[str, Any] = Field(default_factory=dict)


class MissingInputResponse(BaseModel):
    code: str
    message: str
    transaction_ids: list[UUID] | None = None


class TaxReportSupplementalInputDefinitionResponse(BaseModel):
    key: str
    label: str
    value_type: str
    applicable: bool
    required: bool
    current_value: str | None
    resolver_missing_input_codes: list[str]


class TaxReportSupplementalInputsResponse(BaseModel):
    report_id: UUID
    latest_report_id: UUID
    is_latest: bool
    expected_currency: str
    supplemental_inputs_json: dict[str, Any]
    missing_inputs: list[MissingInputResponse]
    submission_allowed: bool
    blocking_missing_input_codes: list[str]
    inputs: list[TaxReportSupplementalInputDefinitionResponse]


class TaxReportSupplementalInputsSubmitRequest(BaseModel):
    currency: Any | None = None
    wht_credit_amount: Any | None = None
    vat_taxable_base_amount: Any | None = None
    capital_gains_taxable_amount: Any | None = None

    model_config = ConfigDict(extra="allow")


class TaxReportResponse(BaseModel):
    id: UUID
    lineage_id: UUID
    supersedes_report_id: UUID | None
    is_latest: bool
    profile_id: UUID
    profile_display_name: str
    profile_taxpayer_type: str
    profile_residency_status: str
    profile_tin: str | None
    profile_base_currency: str
    tax_year: int
    policy_code: str
    status: str
    is_stale: bool
    stale_reason: str | None
    stale_marked_at: datetime | None
    upload_ids: list[UUID]
    supplemental_inputs_json: dict[str, Any]
    missing_inputs: list[MissingInputResponse]
    total_income: Decimal | None
    allowable_expenses: Decimal | None
    disallowable_expenses: Decimal | None
    net_profit: Decimal | None
    pit_payable: Decimal | None
    cit_payable: Decimal | None
    vat_payable: Decimal | None
    cgt_payable: Decimal | None
    wht_credit: Decimal | None
    total_tax_payable: Decimal | None
    breakdown_json: dict[str, Any]
    explanation_markdown: str
    computed_at: datetime | None
    created_at: datetime

    model_config = ConfigDict(arbitrary_types_allowed=True)

    @classmethod
    def from_model(
        cls,
        model: TaxReport,
        *,
        upload_ids: list[UUID],
    ) -> "TaxReportResponse":
        return cls(
            id=model.id,
            lineage_id=model.lineage_id,
            supersedes_report_id=model.supersedes_report_id,
            is_latest=model.is_latest,
            profile_id=model.profile_id,
            profile_display_name=model.profile_display_name,
            profile_taxpayer_type=model.profile_taxpayer_type,
            profile_residency_status=model.profile_residency_status,
            profile_tin=model.profile_tin,
            profile_base_currency=model.profile_base_currency,
            tax_year=model.tax_year,
            policy_code=model.policy_code,
            status=model.status,
            is_stale=model.is_stale,
            stale_reason=model.stale_reason,
            stale_marked_at=model.stale_marked_at,
            upload_ids=upload_ids,
            supplemental_inputs_json=dict(model.supplemental_inputs_json),
            missing_inputs=[MissingInputResponse(**payload) for payload in model.missing_inputs_json],
            total_income=model.total_income,
            allowable_expenses=model.allowable_expenses,
            disallowable_expenses=model.disallowable_expenses,
            net_profit=model.net_profit,
            pit_payable=model.pit_payable,
            cit_payable=model.cit_payable,
            vat_payable=model.vat_payable,
            cgt_payable=model.cgt_payable,
            wht_credit=model.wht_credit,
            total_tax_payable=model.total_tax_payable,
            breakdown_json=dict(model.breakdown_json),
            explanation_markdown=model.explanation_markdown,
            computed_at=model.computed_at,
            created_at=model.created_at,
        )


class TaxReportListResponse(BaseModel):
    items: list[TaxReportResponse]
    limit: int
    offset: int


class TaxReportSupplementalInputsSubmitResponse(BaseModel):
    report: TaxReportResponse
    idempotent: bool


class TaxReportExportResponse(BaseModel):
    id: UUID
    report_id: UUID
    export_version: str
    status: str
    bundle_filename: str | None
    bundle_sha256: str | None
    bundle_size_bytes: int | None
    actor_id: str
    request_id: str | None
    error_code: str | None
    error_message: str | None
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None

    @classmethod
    def from_model(cls, model: TaxReportExport) -> "TaxReportExportResponse":
        return cls(
            id=model.id,
            report_id=model.report_id,
            export_version=model.export_version,
            status=model.status,
            bundle_filename=model.bundle_filename,
            bundle_sha256=model.bundle_sha256,
            bundle_size_bytes=model.bundle_size_bytes,
            actor_id=model.actor_id,
            request_id=model.request_id,
            error_code=model.error_code,
            error_message=model.error_message,
            created_at=model.created_at,
            started_at=model.started_at,
            completed_at=model.completed_at,
        )


class TaxReportExportCreateResponse(TaxReportExportResponse):
    pass
