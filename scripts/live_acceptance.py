import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlparse

import httpx


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"

DEFAULT_BASE_URL = "http://127.0.0.1:8000"
DEFAULT_ACTOR_ID = "runtime-acceptance"
DEFAULT_LOG_ROOT = ROOT / "logs"
DEFAULT_STARTUP_TIMEOUT_SECONDS = 30.0
DEFAULT_REQUEST_TIMEOUT_SECONDS = 5.0
DEFAULT_SMOKE_POLL_TIMEOUT_SECONDS = 60.0
DEFAULT_SMOKE_MAX_DURATION_SECONDS = 20.0


class LiveAcceptanceError(RuntimeError):
    pass


@dataclass(slots=True)
class StepRecord:
    name: str
    status: str
    duration_seconds: float
    detail: str | None = None
    log_path: str | None = None


@dataclass(slots=True)
class ManagedProcess:
    name: str
    process: subprocess.Popen[str]
    log_path: Path
    log_handle: object


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the full live runtime acceptance flow against the local stack.")
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL)
    parser.add_argument("--actor-id", default=DEFAULT_ACTOR_ID)
    parser.add_argument("--api-key", default=None)
    parser.add_argument("--database-url", default=None)
    parser.add_argument("--log-root", default=str(DEFAULT_LOG_ROOT))
    parser.add_argument("--startup-timeout-seconds", type=float, default=DEFAULT_STARTUP_TIMEOUT_SECONDS)
    parser.add_argument("--request-timeout-seconds", type=float, default=DEFAULT_REQUEST_TIMEOUT_SECONDS)
    parser.add_argument("--smoke-poll-timeout-seconds", type=float, default=DEFAULT_SMOKE_POLL_TIMEOUT_SECONDS)
    parser.add_argument("--max-smoke-duration-seconds", type=float, default=DEFAULT_SMOKE_MAX_DURATION_SECONDS)
    return parser.parse_args(argv)


def require_api_key(api_key: str | None) -> str:
    resolved = api_key or os.getenv("INTERNAL_API_KEY")
    if not resolved:
        raise LiveAcceptanceError("INTERNAL_API_KEY is required. Pass --api-key or export INTERNAL_API_KEY.")
    if resolved == "replace-me":
        raise LiveAcceptanceError("INTERNAL_API_KEY is still set to the placeholder value 'replace-me'.")
    return resolved


def require_database_url(database_url: str | None) -> str:
    resolved = database_url or os.getenv("DATABASE_URL")
    if not resolved:
        raise LiveAcceptanceError("DATABASE_URL is required. Pass --database-url or export DATABASE_URL.")
    return resolved


def build_child_env() -> dict[str, str]:
    env = os.environ.copy()
    existing_pythonpath = env.get("PYTHONPATH")
    env["PYTHONPATH"] = str(SRC) if not existing_pythonpath else f"{SRC}{os.pathsep}{existing_pythonpath}"
    return env


def build_run_directory(log_root: Path) -> Path:
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    run_dir = log_root / f"live_acceptance_{timestamp}"
    run_dir.mkdir(parents=True, exist_ok=True)
    return run_dir


def write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def append_line(path: Path, message: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(message.rstrip() + "\n")


def run_logged_command(
    *,
    command: list[str],
    label: str,
    log_path: Path,
    env: dict[str, str],
) -> StepRecord:
    started_at = time.perf_counter()
    completed = subprocess.run(
        command,
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )
    duration_seconds = round(time.perf_counter() - started_at, 2)
    output = completed.stdout
    if completed.stderr:
        output = output + ("\n" if output else "") + completed.stderr
    append_line(log_path, f"$ {' '.join(command)}")
    if output:
        append_line(log_path, output.rstrip())
    status = "passed" if completed.returncode == 0 else "failed"
    detail = None if completed.returncode == 0 else f"{label} failed with exit code {completed.returncode}"
    return StepRecord(
        name=label,
        status=status,
        duration_seconds=duration_seconds,
        detail=detail,
        log_path=str(log_path),
    )


def run_docker_preflight(*, log_path: Path, env: dict[str, str]) -> StepRecord:
    started_at = time.perf_counter()
    docker_path = shutil.which("docker")
    if docker_path is None:
        append_line(log_path, "docker not found on PATH")
        return StepRecord(
            name="docker-preflight",
            status="failed",
            duration_seconds=round(time.perf_counter() - started_at, 2),
            detail="docker is required for the live acceptance flow but was not found on PATH",
            log_path=str(log_path),
        )

    append_line(log_path, f"docker path: {docker_path}")
    for command, requirement in (
        (["docker", "--version"], "docker CLI"),
        (["docker", "compose", "version"], "docker compose"),
    ):
        completed = subprocess.run(
            command,
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
        )
        output = completed.stdout
        if completed.stderr:
            output = output + ("\n" if output else "") + completed.stderr
        append_line(log_path, f"$ {' '.join(command)}")
        if output:
            append_line(log_path, output.rstrip())
        if completed.returncode != 0:
            return StepRecord(
                name="docker-preflight",
                status="failed",
                duration_seconds=round(time.perf_counter() - started_at, 2),
                detail=f"{requirement} is required for the live acceptance flow but is unavailable",
                log_path=str(log_path),
            )

    return StepRecord(
        name="docker-preflight",
        status="passed",
        duration_seconds=round(time.perf_counter() - started_at, 2),
        log_path=str(log_path),
    )


def ensure_step_passed(step: StepRecord) -> None:
    if step.status != "passed":
        raise LiveAcceptanceError(f"{step.detail}. See {step.log_path}")


def start_logged_process(
    *,
    name: str,
    command: list[str],
    log_path: Path,
    env: dict[str, str],
    append: bool = False,
) -> ManagedProcess:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_handle = log_path.open("a" if append else "w", encoding="utf-8")
    log_handle.write(f"$ {' '.join(command)}\n")
    log_handle.flush()
    process = subprocess.Popen(
        command,
        cwd=ROOT,
        env=env,
        stdout=log_handle,
        stderr=subprocess.STDOUT,
        text=True,
    )
    return ManagedProcess(
        name=name,
        process=process,
        log_path=log_path,
        log_handle=log_handle,
    )


def stop_process(managed_process: ManagedProcess) -> None:
    if managed_process.process.poll() is None:
        managed_process.process.terminate()
        try:
            managed_process.process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            managed_process.process.kill()
            managed_process.process.wait(timeout=5)
    managed_process.log_handle.close()


def recycle_process(
    *,
    managed_process: ManagedProcess,
    name: str,
    command: list[str],
    log_path: Path,
    env: dict[str, str],
    step_name: str,
) -> tuple[ManagedProcess, StepRecord]:
    if managed_process.process.poll() is None:
        stop_process(managed_process)
    else:
        managed_process.log_handle.close()

    started_at = time.perf_counter()
    restarted_process = start_logged_process(
        name=name,
        command=command,
        log_path=log_path,
        env=env,
        append=True,
    )
    time.sleep(0.5)
    if restarted_process.process.poll() is not None:
        raise LiveAcceptanceError(f"{name} process exited unexpectedly after restart. See {log_path}")

    return restarted_process, StepRecord(
        name=step_name,
        status="passed",
        duration_seconds=round(time.perf_counter() - started_at, 2),
        log_path=str(log_path),
    )


def parse_base_url(base_url: str) -> tuple[str, int]:
    parsed = urlparse(base_url)
    if not parsed.scheme or not parsed.hostname:
        raise LiveAcceptanceError(f"Invalid base URL: {base_url}")
    host = parsed.hostname
    if parsed.port is not None:
        port = parsed.port
    elif parsed.scheme == "https":
        port = 443
    else:
        port = 80
    return host, port


def wait_for_health(
    *,
    client: httpx.Client,
    base_url: str,
    timeout_seconds: float,
    api_process: ManagedProcess,
) -> dict:
    deadline = time.monotonic() + timeout_seconds
    last_error: str | None = None
    while time.monotonic() <= deadline:
        if api_process.process.poll() is not None:
            raise LiveAcceptanceError(f"API process exited unexpectedly. See {api_process.log_path}")
        try:
            response = client.get(f"{base_url.rstrip('/')}/health")
            if response.status_code == 200:
                return response.json()
            last_error = f"unexpected status {response.status_code}: {response.text}"
        except httpx.HTTPError as exc:
            last_error = str(exc)
        time.sleep(0.5)
    raise LiveAcceptanceError(
        f"API did not become healthy within {timeout_seconds:.0f}s: {last_error}. See {api_process.log_path}"
    )


def request_json(
    *,
    client: httpx.Client,
    method: str,
    url: str,
    expected_status: int,
) -> dict:
    response = client.request(method, url)
    if response.status_code != expected_status:
        raise LiveAcceptanceError(f"{url} returned {response.status_code}: {response.text}")
    return response.json()


def request_text(
    *,
    client: httpx.Client,
    method: str,
    url: str,
    expected_status: int,
) -> str:
    response = client.request(method, url)
    if response.status_code != expected_status:
        raise LiveAcceptanceError(f"{url} returned {response.status_code}: {response.text}")
    return response.text


def verify_ready_payload(
    body: dict,
    *,
    expected_status: str,
    expected_http_status: int,
    expected_failed_code: str | None = None,
) -> None:
    if body.get("status") != expected_status:
        raise LiveAcceptanceError(f"/ready returned unexpected payload: {json.dumps(body, sort_keys=True)}")
    checks = body.get("checks", {})
    if expected_http_status == 200:
        if any(check.get("status") != "ok" for check in checks.values()):
            raise LiveAcceptanceError(f"/ready did not report all checks ok: {json.dumps(body, sort_keys=True)}")
        return
    if expected_failed_code is None:
        raise LiveAcceptanceError("expected_failed_code is required for non-ready verification")
    for check in checks.values():
        error = check.get("error") or {}
        if error.get("code") == expected_failed_code:
            return
    raise LiveAcceptanceError(
        f"/ready did not surface expected error code {expected_failed_code}: {json.dumps(body, sort_keys=True)}"
    )


def evaluate_smoke_duration(duration_seconds: float, max_duration_seconds: float) -> str | None:
    if duration_seconds <= max_duration_seconds:
        return None
    return (
        f"Smoke runtime took {duration_seconds:.2f}s, which exceeds the "
        f"{max_duration_seconds:.2f}s expectation."
    )


def run_ui_smoke(
    *,
    client: httpx.Client,
    base_url: str,
    run_dir: Path,
) -> tuple[list[StepRecord], dict]:
    steps: list[StepRecord] = []
    base = base_url.rstrip("/")

    ui_index_started = time.perf_counter()
    ui_index_body = request_text(
        client=client,
        method="GET",
        url=f"{base}/ui",
        expected_status=200,
    )
    if "id=\"app-shell\"" not in ui_index_body or "id=\"connection-panel\"" not in ui_index_body:
        raise LiveAcceptanceError("/ui did not include the expected operator shell markers.")
    ui_index_path = run_dir / "ui_index.html"
    ui_index_path.write_text(ui_index_body, encoding="utf-8")
    steps.append(
        StepRecord(
            name="ui-index",
            status="passed",
            duration_seconds=round(time.perf_counter() - ui_index_started, 2),
            log_path=str(ui_index_path),
        )
    )

    ui_meta_started = time.perf_counter()
    ui_meta_body = request_json(
        client=client,
        method="GET",
        url=f"{base}/ui/meta.json",
        expected_status=200,
    )
    if not ui_meta_body.get("app_env") or not ui_meta_body.get("default_api_base_url"):
        raise LiveAcceptanceError("/ui/meta.json did not include app_env and default_api_base_url.")
    ui_meta_path = run_dir / "ui_meta.json"
    write_json(ui_meta_path, ui_meta_body)
    steps.append(
        StepRecord(
            name="ui-meta",
            status="passed",
            duration_seconds=round(time.perf_counter() - ui_meta_started, 2),
            log_path=str(ui_meta_path),
        )
    )

    ui_styles_started = time.perf_counter()
    ui_styles_body = request_text(
        client=client,
        method="GET",
        url=f"{base}/ui/assets/styles.css",
        expected_status=200,
    )
    if ".environment-banner" not in ui_styles_body:
        raise LiveAcceptanceError("/ui/assets/styles.css did not include the expected UI selector.")
    ui_styles_path = run_dir / "ui_styles.css"
    ui_styles_path.write_text(ui_styles_body, encoding="utf-8")
    steps.append(
        StepRecord(
            name="ui-styles",
            status="passed",
            duration_seconds=round(time.perf_counter() - ui_styles_started, 2),
            log_path=str(ui_styles_path),
        )
    )

    ui_app_started = time.perf_counter()
    ui_app_body = request_text(
        client=client,
        method="GET",
        url=f"{base}/ui/assets/app.js",
        expected_status=200,
    )
    if "async function apiRequest" not in ui_app_body:
        raise LiveAcceptanceError("/ui/assets/app.js did not include the expected request wrapper marker.")
    ui_app_path = run_dir / "ui_app.js"
    ui_app_path.write_text(ui_app_body, encoding="utf-8")
    steps.append(
        StepRecord(
            name="ui-app",
            status="passed",
            duration_seconds=round(time.perf_counter() - ui_app_started, 2),
            log_path=str(ui_app_path),
        )
    )

    return steps, {
        "app_env": ui_meta_body["app_env"],
        "ui_route": {"status": "passed"},
        "ui_meta": {
            "status": "passed",
            "default_api_base_url": ui_meta_body["default_api_base_url"],
        },
        "assets": {
            "styles.css": {"status": "passed"},
            "app.js": {"status": "passed"},
        },
    }


def run_acceptance(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    api_key = require_api_key(args.api_key)
    database_url = require_database_url(args.database_url)
    child_env = build_child_env()
    run_dir = build_run_directory(Path(args.log_root))
    summary_path = run_dir / "acceptance_summary.json"
    acceptance_log_path = run_dir / "acceptance.log"
    steps: list[StepRecord] = []
    warnings: list[str] = []
    ui_summary: dict | None = None
    api_process: ManagedProcess | None = None
    worker_process: ManagedProcess | None = None

    append_line(acceptance_log_path, f"Live acceptance run directory: {run_dir}")

    try:
        docker_preflight_step = run_docker_preflight(
            log_path=run_dir / "docker_preflight.log",
            env=child_env,
        )
        steps.append(docker_preflight_step)
        ensure_step_passed(docker_preflight_step)

        for label, command, log_name in (
            ("acceptance-reset-down", ["make", "infra-down"], "infra_down.log"),
            ("acceptance-reset-up", ["make", "infra-up"], "infra_up.log"),
            ("acceptance-db-upgrade", ["make", "db-upgrade"], "db_upgrade.log"),
        ):
            step = run_logged_command(
                command=command,
                label=label,
                log_path=run_dir / log_name,
                env=child_env,
            )
            steps.append(step)
            ensure_step_passed(step)

        api_host, api_port = parse_base_url(args.base_url)
        api_process = start_logged_process(
            name="api",
            command=[
                sys.executable,
                "-c",
                (
                    "import uvicorn;"
                    f"uvicorn.run('taxsense_nigeria.api.app:create_app', factory=True, host={api_host!r}, port={api_port}, reload=False)"
                ),
            ],
            log_path=run_dir / "api.log",
            env=child_env,
        )
        worker_process = start_logged_process(
            name="worker",
            command=[sys.executable, "-m", "taxsense_nigeria.workers"],
            log_path=run_dir / "worker.log",
            env=child_env,
        )

        with httpx.Client(timeout=args.request_timeout_seconds) as client:
            wait_for_health(
                client=client,
                base_url=args.base_url,
                timeout_seconds=args.startup_timeout_seconds,
                api_process=api_process,
            )
            health_started = time.perf_counter()
            health_body = request_json(
                client=client,
                method="GET",
                url=f"{args.base_url.rstrip('/')}/health",
                expected_status=200,
            )
            steps.append(
                StepRecord(
                    name="health",
                    status="passed",
                    duration_seconds=round(time.perf_counter() - health_started, 2),
                    log_path=str(run_dir / "health.json"),
                )
            )
            write_json(run_dir / "health.json", health_body)

            ready_started = time.perf_counter()
            ready_response = client.get(f"{args.base_url.rstrip('/')}/ready")
            ready_body = ready_response.json()
            verify_ready_payload(ready_body, expected_status="ready", expected_http_status=200)
            steps.append(
                StepRecord(
                    name="ready",
                    status="passed",
                    duration_seconds=round(time.perf_counter() - ready_started, 2),
                    log_path=str(run_dir / "ready.json"),
                )
            )
            write_json(run_dir / "ready.json", ready_body)

            redis_stopped = False
            try:
                redis_down_step = run_logged_command(
                    command=["docker", "compose", "stop", "redis"],
                    label="redis-stop",
                    log_path=run_dir / "redis_stop.log",
                    env=child_env,
                )
                steps.append(redis_down_step)
                ensure_step_passed(redis_down_step)
                redis_stopped = True

                redis_down_started = time.perf_counter()
                redis_down_response = client.get(f"{args.base_url.rstrip('/')}/ready")
                if redis_down_response.status_code != 503:
                    raise LiveAcceptanceError(
                        f"/ready expected 503 during redis outage, got {redis_down_response.status_code}: {redis_down_response.text}"
                    )
                redis_down_body = redis_down_response.json()
                verify_ready_payload(
                    redis_down_body,
                    expected_status="not_ready",
                    expected_http_status=503,
                    expected_failed_code="redis_unavailable",
                )
                steps.append(
                    StepRecord(
                        name="ready-redis-outage",
                        status="passed",
                        duration_seconds=round(time.perf_counter() - redis_down_started, 2),
                        log_path=str(run_dir / "ready_redis_outage.json"),
                    )
                )
                write_json(run_dir / "ready_redis_outage.json", redis_down_body)
            finally:
                if redis_stopped:
                    redis_up_step = run_logged_command(
                        command=["docker", "compose", "start", "redis"],
                        label="redis-start",
                        log_path=run_dir / "redis_start.log",
                        env=child_env,
                    )
                    steps.append(redis_up_step)
                    ensure_step_passed(redis_up_step)

            ready_recovery_started = time.perf_counter()
            deadline = time.monotonic() + args.startup_timeout_seconds
            last_ready_body: dict | None = None
            while time.monotonic() <= deadline:
                response = client.get(f"{args.base_url.rstrip('/')}/ready")
                if response.status_code == 200:
                    last_ready_body = response.json()
                    try:
                        verify_ready_payload(last_ready_body, expected_status="ready", expected_http_status=200)
                        break
                    except LiveAcceptanceError:
                        last_ready_body = response.json()
                else:
                    last_ready_body = response.json()
                time.sleep(0.5)
            else:
                raise LiveAcceptanceError(
                    f"/ready did not recover after redis restart: {json.dumps(last_ready_body or {}, sort_keys=True)}"
                )
            steps.append(
                StepRecord(
                    name="ready-recovered",
                    status="passed",
                    duration_seconds=round(time.perf_counter() - ready_recovery_started, 2),
                    log_path=str(run_dir / "ready_recovered.json"),
                )
            )
            write_json(run_dir / "ready_recovered.json", last_ready_body or {})

            worker_process, worker_restart_step = recycle_process(
                managed_process=worker_process,
                name="worker",
                command=[sys.executable, "-m", "taxsense_nigeria.workers"],
                log_path=run_dir / "worker.log",
                env=child_env,
                step_name="worker-recycle-after-redis",
            )
            steps.append(worker_restart_step)

            ui_steps, ui_summary = run_ui_smoke(
                client=client,
                base_url=args.base_url,
                run_dir=run_dir,
            )
            steps.extend(ui_steps)

        smoke_step = run_logged_command(
            command=[
                sys.executable,
                str(ROOT / "scripts" / "smoke_runtime.py"),
                "--base-url",
                args.base_url,
                "--actor-id",
                args.actor_id,
                "--api-key",
                api_key,
                "--poll-timeout-seconds",
                str(args.smoke_poll_timeout_seconds),
                "--output-json",
                str(run_dir / "smoke_summary.json"),
            ],
            label="smoke-runtime",
            log_path=run_dir / "smoke_run.log",
            env=child_env,
        )
        steps.append(smoke_step)
        ensure_step_passed(smoke_step)

        smoke_summary = json.loads((run_dir / "smoke_summary.json").read_text(encoding="utf-8"))
        smoke_duration = float(smoke_summary["duration_seconds"])
        smoke_warning = evaluate_smoke_duration(smoke_duration, args.max_smoke_duration_seconds)
        if smoke_warning is not None:
            warnings.append(smoke_warning)

        explain_step = run_logged_command(
            command=[
                sys.executable,
                str(ROOT / "scripts" / "explain_review_issues.py"),
                "--database-url",
                database_url,
                "--output-file",
                str(run_dir / "review_issues_plan.txt"),
            ],
            label="explain-review-issues",
            log_path=run_dir / "explain_review_issues.log",
            env=child_env,
        )
        steps.append(explain_step)
        ensure_step_passed(explain_step)

        summary = {
            "status": "warning" if warnings else "passed",
            "run_directory": str(run_dir),
            "warnings": warnings,
            "steps": [asdict(step) for step in steps],
            "smoke_summary": smoke_summary,
            "ui_summary": ui_summary,
            "artifacts": {
                "api_log": str(run_dir / "api.log"),
                "worker_log": str(run_dir / "worker.log"),
                "smoke_log": str(run_dir / "smoke_run.log"),
                "explain_log": str(run_dir / "explain_review_issues.log"),
                "plan_output": str(run_dir / "review_issues_plan.txt"),
                "ui_index": str(run_dir / "ui_index.html"),
                "ui_meta": str(run_dir / "ui_meta.json"),
                "ui_styles": str(run_dir / "ui_styles.css"),
                "ui_app": str(run_dir / "ui_app.js"),
            },
        }
        write_json(summary_path, summary)
        print(f"live acceptance logs: {run_dir}")
        print(f"live acceptance summary: {summary_path}")
        if warnings:
            for warning in warnings:
                print(f"live acceptance warning: {warning}", file=sys.stderr)
            return 2
        return 0
    except LiveAcceptanceError as exc:
        summary = {
            "status": "failed",
            "error": str(exc),
            "run_directory": str(run_dir),
            "steps": [asdict(step) for step in steps],
            "warnings": warnings,
        }
        write_json(summary_path, summary)
        print(f"live acceptance failed: {exc}", file=sys.stderr)
        print(f"live acceptance logs: {run_dir}", file=sys.stderr)
        print(f"live acceptance summary: {summary_path}", file=sys.stderr)
        return 1
    finally:
        if worker_process is not None:
            stop_process(worker_process)
        if api_process is not None:
            stop_process(api_process)


def main(argv: list[str] | None = None) -> int:
    return run_acceptance(argv)


if __name__ == "__main__":
    raise SystemExit(main())
