from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response

from taxsense_nigeria.api.deps import get_tax_service, require_actor_id, require_internal_api_key, require_roles
from taxsense_nigeria.api.tax_schemas import (
    TaxpayerProfileCreateRequest,
    TaxpayerProfileListResponse,
    TaxpayerProfileResponse,
    TaxpayerProfileUpdateRequest,
    TaxReportExportCreateResponse,
    TaxReportExportResponse,
    TaxReportCreateRequest,
    TaxReportListResponse,
    TaxReportRecomputeRequest,
    TaxReportResponse,
    TaxReportSupplementalInputsResponse,
    TaxReportSupplementalInputsSubmitRequest,
    TaxReportSupplementalInputsSubmitResponse,
)
from taxsense_nigeria.service.tax_service import TaxService


router = APIRouter(
    prefix="/internal",
    tags=["tax"],
    dependencies=[Depends(require_internal_api_key)],
)


@router.post("/taxpayer-profiles", response_model=TaxpayerProfileResponse)
async def create_taxpayer_profile(
    payload: TaxpayerProfileCreateRequest,
    _actor=Depends(require_roles("tax")),
    service: TaxService = Depends(get_tax_service),
) -> TaxpayerProfileResponse:
    profile = await service.create_profile(
        display_name=payload.display_name,
        taxpayer_type=payload.taxpayer_type.value,
        residency_status=payload.residency_status.value,
        tin=payload.tin,
        base_currency=payload.base_currency,
    )
    return TaxpayerProfileResponse.from_model(profile)


@router.get("/taxpayer-profiles", response_model=TaxpayerProfileListResponse)
async def list_taxpayer_profiles(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    taxpayer_type: str | None = Query(default=None),
    _actor=Depends(require_roles("tax")),
    service: TaxService = Depends(get_tax_service),
) -> TaxpayerProfileListResponse:
    profiles = await service.list_profiles(limit=limit, offset=offset, taxpayer_type=taxpayer_type)
    return TaxpayerProfileListResponse(
        items=[TaxpayerProfileResponse.from_model(profile) for profile in profiles],
        limit=limit,
        offset=offset,
    )


@router.get("/taxpayer-profiles/{profile_id}", response_model=TaxpayerProfileResponse)
async def get_taxpayer_profile(
    profile_id: UUID,
    _actor=Depends(require_roles("tax")),
    service: TaxService = Depends(get_tax_service),
) -> TaxpayerProfileResponse:
    profile = await service.get_profile(profile_id)
    return TaxpayerProfileResponse.from_model(profile)


@router.patch("/taxpayer-profiles/{profile_id}", response_model=TaxpayerProfileResponse)
async def update_taxpayer_profile(
    profile_id: UUID,
    payload: TaxpayerProfileUpdateRequest,
    _actor=Depends(require_roles("tax")),
    service: TaxService = Depends(get_tax_service),
) -> TaxpayerProfileResponse:
    profile = await service.update_profile(
        profile_id,
        display_name=payload.display_name,
        residency_status=payload.residency_status.value if payload.residency_status else None,
        tin=payload.tin,
        base_currency=payload.base_currency,
    )
    return TaxpayerProfileResponse.from_model(profile)


@router.post("/tax-reports", response_model=TaxReportResponse)
async def create_tax_report(
    request: Request,
    payload: TaxReportCreateRequest,
    _actor=Depends(require_roles("tax")),
    service: TaxService = Depends(get_tax_service),
) -> TaxReportResponse:
    report = await service.create_report(
        profile_id=payload.profile_id,
        tax_year=payload.tax_year,
        upload_ids=payload.upload_ids,
        supplemental_inputs_json=payload.supplemental_inputs_json,
        policy_code=payload.policy_code,
        request_id=getattr(request.state, "request_id", None),
    )
    upload_ids = await service.get_report_upload_ids(report.id)
    return TaxReportResponse.from_model(report, upload_ids=upload_ids)


@router.get("/tax-reports", response_model=TaxReportListResponse)
async def list_tax_reports(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    profile_id: UUID | None = Query(default=None),
    tax_year: int | None = Query(default=None, ge=2000, le=2100),
    status_filter: str | None = Query(default=None, alias="status"),
    latest_only: bool = Query(default=True),
    _actor=Depends(require_roles("tax")),
    service: TaxService = Depends(get_tax_service),
) -> TaxReportListResponse:
    reports = await service.list_reports(
        limit=limit,
        offset=offset,
        profile_id=profile_id,
        tax_year=tax_year,
        status_filter=status_filter,
        latest_only=latest_only,
    )
    items = []
    for report in reports:
        upload_ids = await service.get_report_upload_ids(report.id)
        items.append(TaxReportResponse.from_model(report, upload_ids=upload_ids))
    return TaxReportListResponse(items=items, limit=limit, offset=offset)


@router.get("/tax-reports/{report_id}", response_model=TaxReportResponse)
async def get_tax_report(
    report_id: UUID,
    _actor=Depends(require_roles("tax")),
    service: TaxService = Depends(get_tax_service),
) -> TaxReportResponse:
    report = await service.get_report(report_id)
    upload_ids = await service.get_report_upload_ids(report.id)
    return TaxReportResponse.from_model(report, upload_ids=upload_ids)


@router.get(
    "/tax-reports/{report_id}/supplemental-inputs",
    response_model=TaxReportSupplementalInputsResponse,
)
async def get_tax_report_supplemental_inputs(
    report_id: UUID,
    _actor=Depends(require_roles("tax")),
    service: TaxService = Depends(get_tax_service),
) -> TaxReportSupplementalInputsResponse:
    return await service.get_supplemental_inputs(report_id)


@router.post(
    "/tax-reports/{report_id}/supplemental-inputs",
    response_model=TaxReportSupplementalInputsSubmitResponse,
)
async def submit_tax_report_supplemental_inputs(
    request: Request,
    report_id: UUID,
    payload: TaxReportSupplementalInputsSubmitRequest,
    _actor=Depends(require_roles("tax")),
    service: TaxService = Depends(get_tax_service),
) -> TaxReportSupplementalInputsSubmitResponse:
    report, idempotent = await service.submit_supplemental_inputs(
        report_id=report_id,
        payload=payload,
        request_id=getattr(request.state, "request_id", None),
    )
    upload_ids = await service.get_report_upload_ids(report.id)
    return TaxReportSupplementalInputsSubmitResponse(
        report=TaxReportResponse.from_model(report, upload_ids=upload_ids),
        idempotent=idempotent,
    )


@router.post("/tax-reports/{report_id}/recompute", response_model=TaxReportResponse)
async def recompute_tax_report(
    request: Request,
    report_id: UUID,
    payload: TaxReportRecomputeRequest,
    _actor=Depends(require_roles("tax")),
    service: TaxService = Depends(get_tax_service),
) -> TaxReportResponse:
    report = await service.recompute_report(
        report_id=report_id,
        supplemental_inputs_json=payload.supplemental_inputs_json,
        request_id=getattr(request.state, "request_id", None),
    )
    upload_ids = await service.get_report_upload_ids(report.id)
    return TaxReportResponse.from_model(report, upload_ids=upload_ids)


@router.post(
    "/tax-reports/{report_id}/exports",
    response_model=TaxReportExportCreateResponse,
)
async def create_tax_report_export(
    request: Request,
    report_id: UUID,
    actor_id: str = Depends(require_actor_id),
    _actor=Depends(require_roles("export")),
    service: TaxService = Depends(get_tax_service),
) -> TaxReportExportCreateResponse:
    export = await service.create_export(
        report_id=report_id,
        actor_id=actor_id,
        request_id=getattr(request.state, "request_id", None),
    )
    return TaxReportExportCreateResponse.from_model(export)


@router.get(
    "/tax-report-exports/{export_id}",
    response_model=TaxReportExportResponse,
)
async def get_tax_report_export(
    export_id: UUID,
    _actor_id: str = Depends(require_actor_id),
    _actor=Depends(require_roles("export")),
    service: TaxService = Depends(get_tax_service),
) -> TaxReportExportResponse:
    export = await service.get_export(export_id)
    return TaxReportExportResponse.from_model(export)


@router.get("/tax-report-exports/{export_id}/download")
async def download_tax_report_export(
    export_id: UUID,
    _actor_id: str = Depends(require_actor_id),
    _actor=Depends(require_roles("export")),
    service: TaxService = Depends(get_tax_service),
) -> Response:
    export, bundle_bytes = await service.download_export_bundle(export_id)
    headers = {
        "Content-Disposition": f'attachment; filename="{export.bundle_filename}"',
        "Content-Length": str(export.bundle_size_bytes or len(bundle_bytes)),
        "ETag": f'"{export.bundle_sha256}"',
    }
    return Response(content=bundle_bytes, media_type="application/zip", headers=headers)
