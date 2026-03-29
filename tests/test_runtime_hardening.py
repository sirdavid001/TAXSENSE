from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import httpx
import pytest


ROOT = Path(__file__).resolve().parents[1]


def _load_script_module(name: str):
    script_path = ROOT / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"runtime_script_{name}", script_path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_smoke_runtime_fails_clearly_when_api_is_unavailable(monkeypatch, tmp_path) -> None:
    module = _load_script_module("smoke_runtime")
    fixture_path = tmp_path / "statement.csv"
    fixture_path.write_text("Date,Description,Debit,Credit\n2026-03-01,office rent payment,300000,\n")

    class UnavailableClient:
        def __init__(self, *args, **kwargs) -> None:
            return None

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb) -> bool:
            return False

        def request(self, *args, **kwargs):
            raise httpx.ConnectError("connection refused")

    monkeypatch.setattr(module.httpx, "Client", UnavailableClient)

    with pytest.raises(module.SmokeRuntimeError, match="API is unavailable"):
        module.run_smoke(
            base_url="http://localhost:8000",
            api_key="test-key",
            actor_id="runtime-smoke",
            poll_timeout_seconds=1,
            fixture_path=fixture_path,
        )


def test_smoke_runtime_fails_clearly_when_worker_does_not_finish(monkeypatch, tmp_path) -> None:
    module = _load_script_module("smoke_runtime")
    fixture_path = tmp_path / "statement.csv"
    fixture_path.write_text("Date,Description,Debit,Credit\n2026-03-01,office rent payment,300000,\n")

    class FakeResponse:
        def __init__(self, status_code: int, payload: dict) -> None:
            self.status_code = status_code
            self._payload = payload
            self.text = str(payload)

        def json(self) -> dict:
            return self._payload

    class WorkerMissingClient:
        def __init__(self, *args, **kwargs) -> None:
            return None

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb) -> bool:
            return False

        def request(self, method: str, path: str, **kwargs):
            if path == "/ready":
                return FakeResponse(
                    200,
                    {
                        "status": "ready",
                        "checks": {
                            "database": {"status": "ok"},
                            "redis": {"status": "ok"},
                            "storage": {"status": "ok"},
                        },
                    },
                )
            if path == "/internal/taxpayer-profiles":
                return FakeResponse(200, {"id": "profile-1"})
            if path == "/internal/uploads":
                return FakeResponse(200, {"upload_id": "upload-1", "job_id": "job-1"})
            if path == "/internal/jobs/job-1":
                return FakeResponse(200, {"id": "job-1", "status": "running"})
            raise AssertionError(f"unexpected path: {path}")

    monkeypatch.setattr(module.httpx, "Client", WorkerMissingClient)
    monkeypatch.setattr(module.time, "sleep", lambda _: None)

    with pytest.raises(module.SmokeRuntimeError, match="Worker did not move the ingestion job"):
        module.run_smoke(
            base_url="http://localhost:8000",
            api_key="test-key",
            actor_id="runtime-smoke",
            poll_timeout_seconds=0.01,
            poll_interval_seconds=0,
            fixture_path=fixture_path,
        )


def test_explain_review_issues_rejects_non_postgres_urls() -> None:
    module = _load_script_module("explain_review_issues")
    with pytest.raises(module.ExplainReviewIssuesError, match="only supports PostgreSQL"):
        module.ensure_postgres_url("sqlite+aiosqlite:///tmp/runtime.sqlite3")


def test_explain_review_issues_fails_when_index_usage_is_missing() -> None:
    module = _load_script_module("explain_review_issues")
    with pytest.raises(module.ExplainReviewIssuesError, match="idx_review_issues_active"):
        module.assert_index_usage("Seq Scan on transactions")


def test_smoke_runtime_main_writes_summary_json(monkeypatch, tmp_path) -> None:
    module = _load_script_module("smoke_runtime")
    output_path = tmp_path / "smoke_summary.json"

    monkeypatch.setattr(
        module,
        "run_smoke",
        lambda **kwargs: {
            "profile_id": "profile-1",
            "upload_id": "upload-1",
            "job_id": "job-1",
            "report_id": "report-1",
            "reviewed_transaction_id": "transaction-1",
            "duration_seconds": 12.34,
        },
    )

    exit_code = module.main(
        [
            "--api-key",
            "test-key",
            "--output-json",
            str(output_path),
        ]
    )

    assert exit_code == 0
    assert output_path.exists()
    assert '"duration_seconds": 12.34' in output_path.read_text(encoding="utf-8")


def test_smoke_runtime_covers_review_and_supplemental_flows(monkeypatch, tmp_path) -> None:
    module = _load_script_module("smoke_runtime")
    review_fixture_path = tmp_path / "review.csv"
    supplemental_fixture_path = tmp_path / "supplemental.csv"
    review_fixture_path.write_text(
        "Date,Description,Debit,Credit\n2026-03-01,transfer between accounts,,500000\n",
        encoding="utf-8",
    )
    supplemental_fixture_path.write_text(
        "Date,Description,Debit,Credit\n2026-03-02,software service sale,,500000\n",
        encoding="utf-8",
    )

    class DummyClient:
        def __init__(self, *args, **kwargs) -> None:
            return None

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb) -> bool:
            return False

    class FakeBinaryResponse:
        def __init__(self, content: bytes, headers: dict[str, str]) -> None:
            self.status_code = 200
            self.content = content
            self.headers = headers
            self.text = content.decode("latin-1", errors="ignore")

    request_counts = {
        "/internal/taxpayer-profiles": 0,
        "/internal/uploads": 0,
        "/internal/tax-reports": 0,
    }

    def fake_request_json(client, *, method: str, path: str, description: str, expected_status: int, **kwargs):
        if path == "/ready":
            return {
                "status": "ready",
                "checks": {
                    "database": {"status": "ok"},
                    "redis": {"status": "ok"},
                    "storage": {"status": "ok"},
                },
            }
        if path == "/internal/taxpayer-profiles":
            request_counts[path] += 1
            return {"id": f"profile-{request_counts[path]}"}
        if path == "/internal/uploads":
            request_counts[path] += 1
            index = request_counts[path]
            return {"upload_id": f"upload-{index}", "job_id": f"job-{index}"}
        if path == "/internal/uploads/upload-1/transactions":
            return {"items": [{"id": "transaction-review-1", "review_required": True}]}
        if path == "/internal/tax-reports":
            request_counts[path] += 1
            if request_counts[path] == 1:
                return {
                    "id": "report-1",
                    "status": "incomplete",
                    "missing_inputs": [{"code": "classification_review"}],
                }
            if request_counts[path] == 2:
                return {
                    "id": "report-individual-1",
                    "status": "complete",
                    "pit_payable": "32000.00",
                    "cit_payable": "0.00",
                    "total_tax_payable": "32000.00",
                }
            return {
                "id": "report-2",
                "status": "incomplete",
                "missing_inputs": [{"code": "vat_taxable_base_required"}],
            }
        if path == "/internal/transactions/transaction-review-1/review":
            return {
                "item": {
                    "classification": {
                        "classification_label": "INCOME",
                    }
                }
            }
        if path == "/internal/tax-reports/report-1":
            return {
                "id": "report-1",
                "is_stale": True,
                "stale_reason": "CLASSIFICATION_CHANGED",
            }
        if path == "/internal/tax-reports/report-1/recompute":
            return {"id": "report-1b", "status": "complete"}
        if path == "/internal/tax-reports/report-1b/exports":
            return {
                "id": "export-1",
                "status": "queued",
                "export_version": "report-export-v1",
            }
        if path == "/internal/tax-report-exports/export-1":
            return {
                "id": "export-1",
                "status": "completed",
                "bundle_sha256": "bundle-hash-1",
            }
        if path == "/internal/tax-reports/report-2/supplemental-inputs" and method == "GET":
            return {
                "submission_allowed": True,
                "expected_currency": "NGN",
                "inputs": [
                    {
                        "key": "wht_credit_amount",
                        "applicable": True,
                        "required": False,
                    },
                    {
                        "key": "vat_taxable_base_amount",
                        "applicable": True,
                        "required": True,
                    },
                ],
            }
        if path == "/internal/tax-reports/report-2/supplemental-inputs" and method == "POST":
            return {
                "idempotent": False,
                "report": {
                    "id": "report-2b",
                    "status": "complete",
                    "supplemental_inputs_json": {"vat_taxable_base_amount": "200000.00"},
                },
            }
        if path == "/internal/tax-reports/report-2b/supplemental-inputs" and method == "POST":
            return {
                "idempotent": True,
                "report": {
                    "id": "report-2b",
                    "status": "complete",
                    "supplemental_inputs_json": {"vat_taxable_base_amount": "200000.00"},
                },
            }
        raise AssertionError(f"unexpected {method} {path}")

    def fake_request_bytes(client, *, method: str, path: str, description: str, expected_status: int, **kwargs):
        if path == "/internal/tax-report-exports/export-1/download":
            content = (
                b"PK\x03\x04fake-export-bundle"
            )
            return FakeBinaryResponse(
                content=content,
                headers={
                    "content-length": str(len(content)),
                    "etag": '"bundle-hash-1"',
                },
            )
        raise AssertionError(f"unexpected bytes request {method} {path}")

    class FakeZipFile:
        def __init__(self, *args, **kwargs) -> None:
            return None

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb) -> bool:
            return False

        def namelist(self) -> list[str]:
            return [
                "manifest.json",
                "report.json",
                "report_items.csv",
                "report.pdf",
            ]

        def read(self, name: str) -> bytes:
            if name == "manifest.json":
                return json.dumps(
                    {
                        "export_version": "report-export-v1",
                        "report_snapshot_hash": "snapshot-hash-1",
                        "bundle_content_sha256": "content-hash-1",
                    }
                ).encode("utf-8")
            return b""

    monkeypatch.setattr(module.httpx, "Client", DummyClient)
    monkeypatch.setattr(module, "_request_json", fake_request_json)
    monkeypatch.setattr(module, "_request_bytes", fake_request_bytes)
    monkeypatch.setattr(module, "ZipFile", FakeZipFile)
    monkeypatch.setattr(
        module,
        "wait_for_terminal_job",
        lambda *args, **kwargs: {"status": "completed"},
    )

    summary = module.run_smoke(
        base_url="http://localhost:8000",
        api_key="test-key",
        actor_id="runtime-smoke",
        poll_timeout_seconds=1,
        fixture_path=review_fixture_path,
        supplemental_fixture_path=supplemental_fixture_path,
    )

    assert summary["review_flow"]["reviewed_transaction_id"] == "transaction-review-1"
    assert summary["review_flow"]["recomputed_report_id"] == "report-1b"
    assert summary["export_flow"]["report_id"] == "report-1b"
    assert summary["export_flow"]["export_id"] == "export-1"
    assert summary["export_flow"]["downloaded_file_names"] == [
        "manifest.json",
        "report.json",
        "report_items.csv",
        "report.pdf",
    ]
    assert summary["individual_flow"]["report_id"] == "report-individual-1"
    assert summary["individual_flow"]["pit_payable"] == "32000.00"
    assert summary["supplemental_flow"]["report_id"] == "report-2"
    assert summary["supplemental_flow"]["completed_report_id"] == "report-2b"
    assert summary["supplemental_flow"]["idempotent_report_id"] == "report-2b"
    assert summary["supplemental_flow"]["submitted_vat_taxable_base_amount"] == "200000.00"


def test_explain_review_issues_writes_plan_output(tmp_path) -> None:
    module = _load_script_module("explain_review_issues")
    output_path = tmp_path / "review_issues_plan.txt"
    module.write_plan_output(str(output_path), "Index Scan using idx_review_issues_active")
    assert output_path.read_text(encoding="utf-8") == "Index Scan using idx_review_issues_active\n"


def test_live_acceptance_warns_when_smoke_duration_exceeds_threshold() -> None:
    module = _load_script_module("live_acceptance")
    warning = module.evaluate_smoke_duration(21.5, 20.0)
    assert warning is not None
    assert "21.50s" in warning


def test_live_acceptance_allows_expected_smoke_duration() -> None:
    module = _load_script_module("live_acceptance")
    assert module.evaluate_smoke_duration(12.0, 20.0) is None


def test_live_acceptance_docker_preflight_fails_when_docker_is_missing(monkeypatch, tmp_path) -> None:
    module = _load_script_module("live_acceptance")
    log_path = tmp_path / "docker_preflight.log"

    monkeypatch.setattr(module.shutil, "which", lambda name: None)

    step = module.run_docker_preflight(log_path=log_path, env={})

    assert step.status == "failed"
    assert "docker is required" in (step.detail or "")
    assert "docker not found on PATH" in log_path.read_text(encoding="utf-8")


def test_live_acceptance_docker_preflight_fails_when_compose_is_unavailable(monkeypatch, tmp_path) -> None:
    module = _load_script_module("live_acceptance")
    log_path = tmp_path / "docker_preflight.log"

    class FakeCompletedProcess:
        def __init__(self, returncode: int, stdout: str = "", stderr: str = "") -> None:
            self.returncode = returncode
            self.stdout = stdout
            self.stderr = stderr

    monkeypatch.setattr(module.shutil, "which", lambda name: "/usr/bin/docker")

    def fake_run(command, **kwargs):
        if command == ["docker", "--version"]:
            return FakeCompletedProcess(0, stdout="Docker version 27.0.0")
        if command == ["docker", "compose", "version"]:
            return FakeCompletedProcess(1, stderr="docker compose plugin missing")
        raise AssertionError(f"unexpected command: {command}")

    monkeypatch.setattr(module.subprocess, "run", fake_run)

    step = module.run_docker_preflight(log_path=log_path, env={})

    assert step.status == "failed"
    assert "docker compose" in (step.detail or "")
    assert "docker compose plugin missing" in log_path.read_text(encoding="utf-8")


def test_live_acceptance_ui_smoke_writes_artifacts_and_summary(tmp_path) -> None:
    module = _load_script_module("live_acceptance")

    class FakeResponse:
        def __init__(self, status_code: int, text: str, payload: dict | None = None) -> None:
            self.status_code = status_code
            self.text = text
            self._payload = payload

        def json(self) -> dict:
            assert self._payload is not None
            return self._payload

    class FakeClient:
        def request(self, method: str, url: str):
            assert method == "GET"
            if url.endswith("/ui"):
                return FakeResponse(200, '<main id="app-shell"><section id="connection-panel"></section></main>')
            if url.endswith("/ui/meta.json"):
                return FakeResponse(
                    200,
                    '{"app_env":"development","default_api_base_url":"http://127.0.0.1:8000"}',
                    payload={
                        "app_env": "development",
                        "default_api_base_url": "http://127.0.0.1:8000",
                    },
                )
            if url.endswith("/ui/assets/styles.css"):
                return FakeResponse(200, ".environment-banner { color: white; }")
            if url.endswith("/ui/assets/app.js"):
                return FakeResponse(200, "async function apiRequest() { return true; }")
            raise AssertionError(f"unexpected url: {url}")

    steps, ui_summary = module.run_ui_smoke(
        client=FakeClient(),
        base_url="http://127.0.0.1:8000",
        run_dir=tmp_path,
    )

    assert [step.name for step in steps] == ["ui-index", "ui-meta", "ui-styles", "ui-app"]
    assert ui_summary == {
        "app_env": "development",
        "ui_route": {"status": "passed"},
        "ui_meta": {
            "status": "passed",
            "default_api_base_url": "http://127.0.0.1:8000",
        },
        "assets": {
            "styles.css": {"status": "passed"},
            "app.js": {"status": "passed"},
        },
    }
    assert (tmp_path / "ui_index.html").read_text(encoding="utf-8").startswith("<main")
    assert json.loads((tmp_path / "ui_meta.json").read_text(encoding="utf-8"))["app_env"] == "development"
    assert ".environment-banner" in (tmp_path / "ui_styles.css").read_text(encoding="utf-8")
    assert "async function apiRequest" in (tmp_path / "ui_app.js").read_text(encoding="utf-8")


def test_live_acceptance_ui_smoke_fails_when_expected_markers_are_missing(tmp_path) -> None:
    module = _load_script_module("live_acceptance")

    class FakeResponse:
        def __init__(self, status_code: int, text: str, payload: dict | None = None) -> None:
            self.status_code = status_code
            self.text = text
            self._payload = payload

        def json(self) -> dict:
            assert self._payload is not None
            return self._payload

    class FakeClient:
        def request(self, method: str, url: str):
            assert method == "GET"
            if url.endswith("/ui"):
                return FakeResponse(200, "<main>missing markers</main>")
            raise AssertionError(f"unexpected url: {url}")

    with pytest.raises(module.LiveAcceptanceError, match="/ui did not include the expected operator shell markers"):
        module.run_ui_smoke(
            client=FakeClient(),
            base_url="http://127.0.0.1:8000",
            run_dir=tmp_path,
        )


def test_live_acceptance_recycles_worker_when_it_exits(monkeypatch, tmp_path) -> None:
    module = _load_script_module("live_acceptance")

    class FakeProcess:
        def __init__(self, returncode: int | None) -> None:
            self._returncode = returncode

        def poll(self) -> int | None:
            return self._returncode

    class FakeHandle:
        def __init__(self) -> None:
            self.closed = False

        def close(self) -> None:
            self.closed = True

    crashed_process = module.ManagedProcess(
        name="worker",
        process=FakeProcess(1),
        log_path=tmp_path / "worker.log",
        log_handle=FakeHandle(),
    )
    restarted_process = module.ManagedProcess(
        name="worker",
        process=FakeProcess(None),
        log_path=tmp_path / "worker.log",
        log_handle=FakeHandle(),
    )

    start_calls: list[dict] = []

    def fake_start_logged_process(*, name: str, command: list[str], log_path: Path, env: dict[str, str], append: bool = False):
        start_calls.append(
            {
                "name": name,
                "command": command,
                "log_path": log_path,
                "env": env,
                "append": append,
            }
        )
        return restarted_process

    monkeypatch.setattr(module, "start_logged_process", fake_start_logged_process)
    monkeypatch.setattr(module.time, "sleep", lambda _: None)

    next_process, restart_step = module.recycle_process(
        managed_process=crashed_process,
        name="worker",
        command=["python", "-m", "taxsense_nigeria.workers"],
        log_path=tmp_path / "worker.log",
        env={"REDIS_URL": "redis://localhost:6379/0"},
        step_name="worker-recycle-after-redis",
    )

    assert next_process is restarted_process
    assert restart_step.name == "worker-recycle-after-redis"
    assert restart_step.status == "passed"
    assert crashed_process.log_handle.closed is True
    assert start_calls == [
        {
            "name": "worker",
            "command": ["python", "-m", "taxsense_nigeria.workers"],
            "log_path": tmp_path / "worker.log",
            "env": {"REDIS_URL": "redis://localhost:6379/0"},
            "append": True,
        }
    ]


def test_live_acceptance_recycles_worker_when_it_is_still_running(monkeypatch, tmp_path) -> None:
    module = _load_script_module("live_acceptance")

    class FakeProcess:
        def __init__(self, returncode: int | None) -> None:
            self._returncode = returncode

        def poll(self) -> int | None:
            return self._returncode

    class FakeHandle:
        def close(self) -> None:
            return None

    running_process = module.ManagedProcess(
        name="worker",
        process=FakeProcess(None),
        log_path=tmp_path / "worker.log",
        log_handle=FakeHandle(),
    )
    restarted_process = module.ManagedProcess(
        name="worker",
        process=FakeProcess(None),
        log_path=tmp_path / "worker.log",
        log_handle=FakeHandle(),
    )

    recorded_stop = {"called": False}

    def fake_stop_process(managed_process) -> None:
        assert managed_process is running_process
        recorded_stop["called"] = True

    def fake_start_logged_process(*, name: str, command: list[str], log_path: Path, env: dict[str, str], append: bool = False):
        assert name == "worker"
        assert command == ["python", "-m", "taxsense_nigeria.workers"]
        assert log_path == tmp_path / "worker.log"
        assert env == {"REDIS_URL": "redis://localhost:6379/0"}
        assert append is True
        return restarted_process

    monkeypatch.setattr(module, "stop_process", fake_stop_process)
    monkeypatch.setattr(module, "start_logged_process", fake_start_logged_process)
    monkeypatch.setattr(module.time, "sleep", lambda _: None)

    next_process, restart_step = module.recycle_process(
        managed_process=running_process,
        name="worker",
        command=["python", "-m", "taxsense_nigeria.workers"],
        log_path=tmp_path / "worker.log",
        env={"REDIS_URL": "redis://localhost:6379/0"},
        step_name="worker-recycle-after-redis",
    )

    assert recorded_stop["called"] is True
    assert next_process is restarted_process
    assert restart_step.name == "worker-recycle-after-redis"
    assert restart_step.status == "passed"
