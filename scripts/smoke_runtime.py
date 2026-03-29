from __future__ import annotations

import argparse
from io import BytesIO
import json
import os
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from zipfile import ZipFile

import httpx


TERMINAL_JOB_STATUSES = {"completed", "completed_with_errors", "failed"}
TERMINAL_EXPORT_STATUSES = {"completed", "failed"}
DEFAULT_BASE_URL = "http://localhost:8000"
DEFAULT_ACTOR_ID = "runtime-smoke"
DEFAULT_POLL_TIMEOUT_SECONDS = 60
DEFAULT_REQUEST_TIMEOUT_SECONDS = 10.0
DEFAULT_POLL_INTERVAL_SECONDS = 1.0


class SmokeRuntimeError(RuntimeError):
    pass


def default_review_fixture_path() -> Path:
    return Path(__file__).resolve().parent / "fixtures" / "runtime_smoke_statement.csv"


def default_supplemental_fixture_path() -> Path:
    return Path(__file__).resolve().parent / "fixtures" / "runtime_supplemental_statement.csv"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run a live runtime smoke validation against the local TaxSense stack.")
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL)
    parser.add_argument("--actor-id", default=DEFAULT_ACTOR_ID)
    parser.add_argument("--api-key", default=None)
    parser.add_argument("--poll-timeout-seconds", type=float, default=DEFAULT_POLL_TIMEOUT_SECONDS)
    parser.add_argument("--fixture-path", default=str(default_review_fixture_path()))
    parser.add_argument("--supplemental-fixture-path", default=str(default_supplemental_fixture_path()))
    parser.add_argument("--output-json", default=None)
    return parser.parse_args(argv)


def require_api_key(api_key: str | None) -> str:
    resolved = api_key or os.getenv("INTERNAL_API_KEY")
    if not resolved:
        raise SmokeRuntimeError("INTERNAL_API_KEY is required. Pass --api-key or export INTERNAL_API_KEY.")
    if resolved == "replace-me":
        raise SmokeRuntimeError("INTERNAL_API_KEY is still set to the placeholder value 'replace-me'.")
    return resolved


def build_headers(*, api_key: str, actor_id: str | None = None, request_id: str | None = None) -> dict[str, str]:
    headers = {"X-Internal-API-Key": api_key}
    if actor_id is not None:
        headers["X-Actor-ID"] = actor_id
    if request_id is not None:
        headers["X-Request-ID"] = request_id
    return headers


def _request_json(
    client: httpx.Client,
    *,
    method: str,
    path: str,
    description: str,
    expected_status: int,
    **kwargs: Any,
) -> dict[str, Any]:
    try:
        response = client.request(method, path, **kwargs)
    except httpx.HTTPError as exc:
        raise SmokeRuntimeError(f"{description} failed because the API is unavailable: {exc}") from exc
    if response.status_code != expected_status:
        raise SmokeRuntimeError(
            f"{description} returned {response.status_code}: {response.text}"
        )
    try:
        return response.json()
    except json.JSONDecodeError as exc:
        raise SmokeRuntimeError(f"{description} returned invalid JSON: {response.text}") from exc


def _request_bytes(
    client: httpx.Client,
    *,
    method: str,
    path: str,
    description: str,
    expected_status: int,
    **kwargs: Any,
) -> httpx.Response:
    try:
        response = client.request(method, path, **kwargs)
    except httpx.HTTPError as exc:
        raise SmokeRuntimeError(f"{description} failed because the API is unavailable: {exc}") from exc
    if response.status_code != expected_status:
        raise SmokeRuntimeError(f"{description} returned {response.status_code}: {response.text}")
    return response


def wait_for_terminal_job(
    client: httpx.Client,
    *,
    job_id: str,
    headers: dict[str, str],
    poll_timeout_seconds: float,
    poll_interval_seconds: float = DEFAULT_POLL_INTERVAL_SECONDS,
) -> dict[str, Any]:
    deadline = time.monotonic() + poll_timeout_seconds
    last_body: dict[str, Any] | None = None
    while time.monotonic() <= deadline:
        last_body = _request_json(
            client,
            method="GET",
            path=f"/internal/jobs/{job_id}",
            description="Job polling",
            expected_status=200,
            headers=headers,
        )
        if last_body["status"] in TERMINAL_JOB_STATUSES:
            return last_body
        time.sleep(poll_interval_seconds)
    raise SmokeRuntimeError(
        "Worker did not move the ingestion job to a terminal state before timeout. "
        f"Last observed job payload: {json.dumps(last_body or {}, sort_keys=True)}"
    )


def wait_for_terminal_export(
    client: httpx.Client,
    *,
    export_id: str,
    headers: dict[str, str],
    poll_timeout_seconds: float,
    poll_interval_seconds: float = DEFAULT_POLL_INTERVAL_SECONDS,
) -> dict[str, Any]:
    deadline = time.monotonic() + poll_timeout_seconds
    last_body: dict[str, Any] | None = None
    while time.monotonic() <= deadline:
        last_body = _request_json(
            client,
            method="GET",
            path=f"/internal/tax-report-exports/{export_id}",
            description="Export polling",
            expected_status=200,
            headers=headers,
        )
        if last_body["status"] in TERMINAL_EXPORT_STATUSES:
            return last_body
        time.sleep(poll_interval_seconds)
    raise SmokeRuntimeError(
        "Worker did not move the export job to a terminal state before timeout. "
        f"Last observed export payload: {json.dumps(last_body or {}, sort_keys=True)}"
    )


def select_review_required_transaction(transactions: list[dict[str, Any]]) -> dict[str, Any]:
    for transaction in transactions:
        if transaction.get("review_required") is True:
            return transaction
    raise SmokeRuntimeError("Smoke fixture did not produce a review-required transaction.")


def create_profile(
    client: httpx.Client,
    *,
    api_key: str,
    display_name: str,
    taxpayer_type: str = "COMPANY",
) -> str:
    profile_body = _request_json(
        client,
        method="POST",
        path="/internal/taxpayer-profiles",
        description="Taxpayer profile creation",
        expected_status=200,
        headers=build_headers(api_key=api_key),
        json={
            "display_name": display_name,
            "taxpayer_type": taxpayer_type,
            "residency_status": "RESIDENT",
            "base_currency": "NGN",
        },
    )
    return str(profile_body["id"])


def upload_statement(
    client: httpx.Client,
    *,
    api_key: str,
    fixture_path: Path,
) -> tuple[str, str]:
    upload_body = _request_json(
        client,
        method="POST",
        path="/internal/uploads",
        description="Statement upload",
        expected_status=200,
        headers=build_headers(api_key=api_key),
        data={"source_format": "AUTO"},
        files={"file": (fixture_path.name, fixture_path.read_bytes(), "text/csv")},
    )
    return str(upload_body["upload_id"]), str(upload_body["job_id"])


def write_output_json(output_json: str | None, payload: dict[str, Any]) -> None:
    if output_json is None:
        return
    output_path = Path(output_json)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def run_smoke(
    *,
    base_url: str,
    api_key: str,
    actor_id: str,
    poll_timeout_seconds: float,
    fixture_path: Path,
    supplemental_fixture_path: Path | None = None,
    request_timeout_seconds: float = DEFAULT_REQUEST_TIMEOUT_SECONDS,
    poll_interval_seconds: float = DEFAULT_POLL_INTERVAL_SECONDS,
) -> dict[str, Any]:
    if not fixture_path.exists():
        raise SmokeRuntimeError(f"Fixture file does not exist: {fixture_path}")
    resolved_supplemental_fixture_path = supplemental_fixture_path or default_supplemental_fixture_path()
    if not resolved_supplemental_fixture_path.exists():
        raise SmokeRuntimeError(f"Supplemental fixture file does not exist: {resolved_supplemental_fixture_path}")

    timestamp = datetime.now(UTC).strftime("%Y%m%d%H%M%S")
    request_prefix = f"runtime-smoke-{timestamp}"
    started_at = time.perf_counter()

    with httpx.Client(base_url=base_url.rstrip("/"), timeout=request_timeout_seconds) as client:
        ready_body = _request_json(
            client,
            method="GET",
            path="/ready",
            description="Readiness check",
            expected_status=200,
        )
        if ready_body["status"] != "ready":
            raise SmokeRuntimeError(f"/ready did not return ready: {json.dumps(ready_body, sort_keys=True)}")

        profile_id = create_profile(
            client,
            api_key=api_key,
            display_name=f"Runtime Smoke Company {timestamp}",
        )
        upload_id, job_id = upload_statement(
            client,
            api_key=api_key,
            fixture_path=fixture_path,
        )

        job_body = wait_for_terminal_job(
            client,
            job_id=job_id,
            headers=build_headers(api_key=api_key),
            poll_timeout_seconds=poll_timeout_seconds,
            poll_interval_seconds=poll_interval_seconds,
        )
        if job_body["status"] not in {"completed", "completed_with_errors"}:
            raise SmokeRuntimeError(f"Ingestion job failed: {json.dumps(job_body, sort_keys=True)}")

        transactions_body = _request_json(
            client,
            method="GET",
            path=f"/internal/uploads/{upload_id}/transactions",
            description="Transaction listing",
            expected_status=200,
            headers=build_headers(api_key=api_key),
        )
        review_transaction = select_review_required_transaction(transactions_body["items"])

        report_body = _request_json(
            client,
            method="POST",
            path="/internal/tax-reports",
            description="Tax report creation",
            expected_status=200,
            headers=build_headers(api_key=api_key),
            json={
                "profile_id": profile_id,
                "tax_year": 2026,
                "upload_ids": [upload_id],
            },
        )
        report_id = report_body["id"]
        if report_body["status"] != "incomplete":
            raise SmokeRuntimeError(f"Expected an incomplete report before review: {json.dumps(report_body, sort_keys=True)}")
        missing_codes = {item["code"] for item in report_body.get("missing_inputs", [])}
        if "classification_review" not in missing_codes:
            raise SmokeRuntimeError(
                "Expected classification_review missing input before review, "
                f"got: {json.dumps(report_body, sort_keys=True)}"
            )

        review_body = _request_json(
            client,
            method="POST",
            path=f"/internal/transactions/{review_transaction['id']}/review",
            description="Classification review override",
            expected_status=200,
            headers=build_headers(
                api_key=api_key,
                actor_id=actor_id,
                request_id=f"{request_prefix}-review",
            ),
            json={
                "action": "OVERRIDE",
                "note": "Runtime smoke confirmed taxable income",
                "override": {
                    "classification_label": "INCOME",
                    "type": "INCOME",
                    "tax_tag": "TAXABLE",
                    "vat_flag": False,
                    "wht_applicable": False,
                    "why_classified": "Runtime smoke confirmed taxable income",
                },
            },
        )
        if review_body["item"]["classification"]["classification_label"] != "INCOME":
            raise SmokeRuntimeError(f"Review override did not persist as expected: {json.dumps(review_body, sort_keys=True)}")

        stale_report_body = _request_json(
            client,
            method="GET",
            path=f"/internal/tax-reports/{report_id}",
            description="Stale report verification",
            expected_status=200,
            headers=build_headers(api_key=api_key),
        )
        if stale_report_body["is_stale"] is not True or stale_report_body["stale_reason"] != "CLASSIFICATION_CHANGED":
            raise SmokeRuntimeError(f"Latest report was not marked stale after review: {json.dumps(stale_report_body, sort_keys=True)}")

        recomputed_body = _request_json(
            client,
            method="POST",
            path=f"/internal/tax-reports/{report_id}/recompute",
            description="Tax report recompute",
            expected_status=200,
            headers=build_headers(api_key=api_key),
            json={},
        )
        if recomputed_body["status"] != "complete":
            raise SmokeRuntimeError(f"Expected recomputed report to be complete: {json.dumps(recomputed_body, sort_keys=True)}")

        individual_profile_id = create_profile(
            client,
            api_key=api_key,
            display_name=f"Runtime Smoke Individual {timestamp}",
            taxpayer_type="INDIVIDUAL",
        )
        individual_report_body = _request_json(
            client,
            method="POST",
            path="/internal/tax-reports",
            description="Individual tax report creation",
            expected_status=200,
            headers=build_headers(api_key=api_key),
            json={
                "profile_id": individual_profile_id,
                "tax_year": 2026,
                "upload_ids": [upload_id],
            },
        )
        if individual_report_body["status"] != "complete":
            raise SmokeRuntimeError(
                f"Expected individual report to be complete: {json.dumps(individual_report_body, sort_keys=True)}"
            )
        if individual_report_body.get("pit_payable") in {None, "0", "0.00", 0}:
            raise SmokeRuntimeError(
                f"Expected individual report to compute PIT payable: {json.dumps(individual_report_body, sort_keys=True)}"
            )
        if individual_report_body.get("cit_payable") not in {None, "0", "0.00", 0}:
            raise SmokeRuntimeError(
                f"Expected individual report to avoid CIT payable: {json.dumps(individual_report_body, sort_keys=True)}"
            )

        export_create_body = _request_json(
            client,
            method="POST",
            path=f"/internal/tax-reports/{recomputed_body['id']}/exports",
            description="Tax report export creation",
            expected_status=200,
            headers=build_headers(
                api_key=api_key,
                actor_id=actor_id,
                request_id=f"{request_prefix}-export",
            ),
        )
        export_id = str(export_create_body["id"])

        export_status_body = wait_for_terminal_export(
            client,
            export_id=export_id,
            headers=build_headers(api_key=api_key, actor_id=actor_id),
            poll_timeout_seconds=poll_timeout_seconds,
            poll_interval_seconds=poll_interval_seconds,
        )
        if export_status_body["status"] != "completed":
            raise SmokeRuntimeError(
                f"Expected export to complete successfully: {json.dumps(export_status_body, sort_keys=True)}"
            )

        export_download_response = _request_bytes(
            client,
            method="GET",
            path=f"/internal/tax-report-exports/{export_id}/download",
            description="Tax report export download",
            expected_status=200,
            headers=build_headers(api_key=api_key, actor_id=actor_id),
        )
        content_length_header = export_download_response.headers.get("content-length")
        if content_length_header != str(len(export_download_response.content)):
            raise SmokeRuntimeError(
                "Export download Content-Length did not match the downloaded payload size: "
                f"{content_length_header} vs {len(export_download_response.content)}"
            )
        expected_etag = f'"{export_status_body["bundle_sha256"]}"'
        if export_download_response.headers.get("etag") != expected_etag:
            raise SmokeRuntimeError(
                "Export download ETag did not match the completed export hash: "
                f"{export_download_response.headers.get('etag')} vs {expected_etag}"
            )
        with ZipFile(BytesIO(export_download_response.content)) as export_archive:
            export_file_names = export_archive.namelist()
            if export_file_names != [
                "manifest.json",
                "report.json",
                "report_items.csv",
                "report.pdf",
            ]:
                raise SmokeRuntimeError(f"Unexpected export bundle contents: {export_file_names}")
            export_manifest = json.loads(export_archive.read("manifest.json").decode("utf-8"))
            if export_manifest.get("export_version") != "report-export-v1":
                raise SmokeRuntimeError(
                    "Expected export manifest to use report-export-v1: "
                    f"{json.dumps(export_manifest, sort_keys=True)}"
                )
            if not export_manifest.get("report_snapshot_hash") or not export_manifest.get("bundle_content_sha256"):
                raise SmokeRuntimeError(
                    "Expected export manifest to include integrity hash fields: "
                    f"{json.dumps(export_manifest, sort_keys=True)}"
                )

        supplemental_profile_id = create_profile(
            client,
            api_key=api_key,
            display_name=f"Runtime Supplemental Company {timestamp}",
        )
        supplemental_upload_id, supplemental_job_id = upload_statement(
            client,
            api_key=api_key,
            fixture_path=resolved_supplemental_fixture_path,
        )
        supplemental_job_body = wait_for_terminal_job(
            client,
            job_id=supplemental_job_id,
            headers=build_headers(api_key=api_key),
            poll_timeout_seconds=poll_timeout_seconds,
            poll_interval_seconds=poll_interval_seconds,
        )
        if supplemental_job_body["status"] not in {"completed", "completed_with_errors"}:
            raise SmokeRuntimeError(
                f"Supplemental ingestion job failed: {json.dumps(supplemental_job_body, sort_keys=True)}"
            )

        supplemental_report_body = _request_json(
            client,
            method="POST",
            path="/internal/tax-reports",
            description="Supplemental tax report creation",
            expected_status=200,
            headers=build_headers(api_key=api_key),
            json={
                "profile_id": supplemental_profile_id,
                "tax_year": 2026,
                "upload_ids": [supplemental_upload_id],
            },
        )
        supplemental_report_id = str(supplemental_report_body["id"])
        if supplemental_report_body["status"] != "incomplete":
            raise SmokeRuntimeError(
                "Expected supplemental report to be incomplete before operator inputs: "
                f"{json.dumps(supplemental_report_body, sort_keys=True)}"
            )
        supplemental_missing_codes = {item["code"] for item in supplemental_report_body.get("missing_inputs", [])}
        if supplemental_missing_codes != {"vat_taxable_base_required"}:
            raise SmokeRuntimeError(
                "Expected only vat_taxable_base_required for supplemental flow, "
                f"got: {json.dumps(supplemental_report_body, sort_keys=True)}"
            )

        supplemental_discovery_body = _request_json(
            client,
            method="GET",
            path=f"/internal/tax-reports/{supplemental_report_id}/supplemental-inputs",
            description="Supplemental input discovery",
            expected_status=200,
            headers=build_headers(api_key=api_key),
        )
        if supplemental_discovery_body["submission_allowed"] is not True:
            raise SmokeRuntimeError(
                "Expected supplemental submission to be allowed: "
                f"{json.dumps(supplemental_discovery_body, sort_keys=True)}"
            )
        if supplemental_discovery_body["expected_currency"] != "NGN":
            raise SmokeRuntimeError(
                f"Expected supplemental discovery currency NGN: {json.dumps(supplemental_discovery_body, sort_keys=True)}"
            )
        supplemental_inputs = {
            item["key"]: item
            for item in supplemental_discovery_body.get("inputs", [])
        }
        vat_definition = supplemental_inputs.get("vat_taxable_base_amount")
        if vat_definition is None or vat_definition["applicable"] is not True or vat_definition["required"] is not True:
            raise SmokeRuntimeError(
                "VAT supplemental input did not report as applicable and required: "
                f"{json.dumps(supplemental_discovery_body, sort_keys=True)}"
            )

        supplemental_submit_body = _request_json(
            client,
            method="POST",
            path=f"/internal/tax-reports/{supplemental_report_id}/supplemental-inputs",
            description="Supplemental input submit",
            expected_status=200,
            headers=build_headers(api_key=api_key),
            json={
                "currency": "NGN",
                "vat_taxable_base_amount": "200000.00",
            },
        )
        if supplemental_submit_body["idempotent"] is not False:
            raise SmokeRuntimeError(
                "Expected first supplemental submit to create a new snapshot: "
                f"{json.dumps(supplemental_submit_body, sort_keys=True)}"
            )
        completed_supplemental_report = supplemental_submit_body["report"]
        completed_supplemental_report_id = str(completed_supplemental_report["id"])
        if completed_supplemental_report["status"] != "complete":
            raise SmokeRuntimeError(
                "Expected supplemental submit to return a complete report: "
                f"{json.dumps(supplemental_submit_body, sort_keys=True)}"
            )
        if completed_supplemental_report["supplemental_inputs_json"].get("vat_taxable_base_amount") != "200000.00":
            raise SmokeRuntimeError(
                "Expected canonical VAT supplemental input value to be stored: "
                f"{json.dumps(supplemental_submit_body, sort_keys=True)}"
            )

        supplemental_idempotent_body = _request_json(
            client,
            method="POST",
            path=f"/internal/tax-reports/{completed_supplemental_report_id}/supplemental-inputs",
            description="Supplemental input idempotent submit",
            expected_status=200,
            headers=build_headers(api_key=api_key),
            json={
                "currency": "NGN",
                "vat_taxable_base_amount": "200000.00",
            },
        )
        if supplemental_idempotent_body["idempotent"] is not True:
            raise SmokeRuntimeError(
                "Expected identical supplemental submit to be idempotent: "
                f"{json.dumps(supplemental_idempotent_body, sort_keys=True)}"
            )
        if supplemental_idempotent_body["report"]["id"] != completed_supplemental_report_id:
            raise SmokeRuntimeError(
                "Expected idempotent supplemental submit to return the current latest report: "
                f"{json.dumps(supplemental_idempotent_body, sort_keys=True)}"
            )

    return {
        "profile_id": profile_id,
        "upload_id": upload_id,
        "job_id": job_id,
        "report_id": report_id,
        "reviewed_transaction_id": review_transaction["id"],
        "recomputed_report_id": recomputed_body["id"],
        "supplemental_profile_id": supplemental_profile_id,
        "supplemental_upload_id": supplemental_upload_id,
        "supplemental_job_id": supplemental_job_id,
        "supplemental_report_id": supplemental_report_id,
        "supplemental_completed_report_id": completed_supplemental_report_id,
        "supplemental_idempotent_report_id": supplemental_idempotent_body["report"]["id"],
        "review_flow": {
            "profile_id": profile_id,
            "upload_id": upload_id,
            "job_id": job_id,
            "report_id": report_id,
            "reviewed_transaction_id": review_transaction["id"],
            "recomputed_report_id": recomputed_body["id"],
        },
        "export_flow": {
            "report_id": recomputed_body["id"],
            "export_id": export_id,
            "downloaded_file_names": export_file_names,
        },
        "individual_flow": {
            "profile_id": individual_profile_id,
            "report_id": individual_report_body["id"],
            "pit_payable": individual_report_body["pit_payable"],
            "total_tax_payable": individual_report_body["total_tax_payable"],
        },
        "supplemental_flow": {
            "profile_id": supplemental_profile_id,
            "upload_id": supplemental_upload_id,
            "job_id": supplemental_job_id,
            "report_id": supplemental_report_id,
            "completed_report_id": completed_supplemental_report_id,
            "idempotent_report_id": supplemental_idempotent_body["report"]["id"],
            "submitted_vat_taxable_base_amount": "200000.00",
        },
        "duration_seconds": round(time.perf_counter() - started_at, 2),
    }


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        summary = run_smoke(
            base_url=args.base_url,
            api_key=require_api_key(args.api_key),
            actor_id=args.actor_id,
            poll_timeout_seconds=args.poll_timeout_seconds,
            fixture_path=Path(args.fixture_path),
            supplemental_fixture_path=Path(args.supplemental_fixture_path),
        )
        write_output_json(args.output_json, summary)
    except SmokeRuntimeError as exc:
        print(f"runtime smoke failed: {exc}", file=sys.stderr)
        return 1

    print("runtime smoke completed")
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
