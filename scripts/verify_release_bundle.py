from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import venv
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_RELEASE_ROOT = ROOT / "releases"
REQUIRED_ACCEPTANCE_FILES = (
    "acceptance_summary.json",
    "smoke_summary.json",
    "review_issues_plan.txt",
    "api.log",
    "worker.log",
)
REQUIRED_UI_ACCEPTANCE_FILES = (
    "ui_index.html",
    "ui_meta.json",
    "ui_styles.css",
    "ui_app.js",
)
EXPECTED_ENTRYPOINTS = ("taxsense-api", "taxsense-worker")


class VerifyReleaseBundleError(RuntimeError):
    pass


def _version_tuple(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


def _requires_ui_acceptance(version: str) -> bool:
    return _version_tuple(version) >= (0, 1, 3)


def _required_acceptance_files(version: str) -> tuple[str, ...]:
    if _requires_ui_acceptance(version):
        return REQUIRED_ACCEPTANCE_FILES + REQUIRED_UI_ACCEPTANCE_FILES
    return REQUIRED_ACCEPTANCE_FILES


def _validate_ui_summary(acceptance_summary: dict) -> None:
    ui_summary = acceptance_summary.get("ui_summary")
    if not isinstance(ui_summary, dict):
        raise VerifyReleaseBundleError("Release acceptance summary is missing ui_summary.")
    if "app_env" not in ui_summary:
        raise VerifyReleaseBundleError("Release acceptance summary ui_summary is missing app_env.")
    if (ui_summary.get("ui_route") or {}).get("status") != "passed":
        raise VerifyReleaseBundleError("Release acceptance summary ui_route is not passed.")

    ui_meta = ui_summary.get("ui_meta") or {}
    if ui_meta.get("status") != "passed":
        raise VerifyReleaseBundleError("Release acceptance summary ui_meta is not passed.")
    if "default_api_base_url" not in ui_meta:
        raise VerifyReleaseBundleError("Release acceptance summary ui_meta is missing default_api_base_url.")

    assets = ui_summary.get("assets") or {}
    for asset_name in ("styles.css", "app.js"):
        if (assets.get(asset_name) or {}).get("status") != "passed":
            raise VerifyReleaseBundleError(
                f"Release acceptance summary asset {asset_name!r} is not passed."
            )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Verify an assembled internal release bundle.")
    parser.add_argument("--release-dir", default=None)
    return parser.parse_args(argv)


def require_release_dir(release_dir: str | None) -> Path:
    resolved = release_dir or os.getenv("RELEASE_DIR")
    if not resolved:
        raise VerifyReleaseBundleError(
            "RELEASE_DIR is required. Pass --release-dir or export RELEASE_DIR."
        )
    path = Path(resolved).expanduser().resolve()
    if not path.is_dir():
        raise VerifyReleaseBundleError(f"Release directory does not exist: {path}")
    return path


def load_manifest(release_dir: Path) -> dict:
    manifest_path = release_dir / "release_manifest.json"
    if not manifest_path.is_file():
        raise VerifyReleaseBundleError(f"Release manifest is missing: {manifest_path}")
    return json.loads(manifest_path.read_text(encoding="utf-8"))


def validate_release_structure(release_dir: Path, manifest: dict) -> tuple[Path, Path]:
    required_paths = [
        release_dir / "CHANGELOG.md",
        release_dir / "RELEASE_HANDOFF_RUNTIME_SIGNOFF.md",
        release_dir / "acceptance",
        release_dir / "dist",
    ]
    missing = [str(path) for path in required_paths if not path.exists()]
    if missing:
        raise VerifyReleaseBundleError(f"Release bundle is incomplete: missing {', '.join(missing)}")

    wheel_path = release_dir / "dist" / str(manifest["wheel_filename"])
    sdist_path = release_dir / "dist" / str(manifest["sdist_filename"])
    if not wheel_path.is_file():
        raise VerifyReleaseBundleError(f"Wheel artifact is missing: {wheel_path}")
    if not sdist_path.is_file():
        raise VerifyReleaseBundleError(f"Source distribution is missing: {sdist_path}")

    acceptance_dir = release_dir / "acceptance"
    missing_acceptance = [
        name for name in _required_acceptance_files(str(manifest["version"])) if not (acceptance_dir / name).is_file()
    ]
    if missing_acceptance:
        raise VerifyReleaseBundleError(
            "Release acceptance bundle is incomplete: missing "
            + ", ".join(missing_acceptance)
        )

    acceptance_summary = json.loads((acceptance_dir / "acceptance_summary.json").read_text(encoding="utf-8"))
    if acceptance_summary.get("status") != "passed":
        raise VerifyReleaseBundleError("Release acceptance summary is not passed.")
    if acceptance_summary.get("warnings"):
        raise VerifyReleaseBundleError("Release acceptance summary contains warnings.")
    if _requires_ui_acceptance(str(manifest["version"])):
        _validate_ui_summary(acceptance_summary)

    smoke_summary = json.loads((acceptance_dir / "smoke_summary.json").read_text(encoding="utf-8"))
    expected_smoke_runtime = manifest.get("smoke_runtime_seconds")
    if smoke_summary.get("duration_seconds") != expected_smoke_runtime:
        raise VerifyReleaseBundleError(
            "Release manifest smoke runtime does not match copied smoke summary."
        )

    return wheel_path, sdist_path


def install_and_validate_wheel(
    *,
    wheel_path: Path,
    package_name: str,
    version: str,
) -> None:
    with tempfile.TemporaryDirectory(prefix="taxsense-release-check-") as temp_dir:
        venv_dir = Path(temp_dir) / "venv"
        venv.EnvBuilder(with_pip=True, clear=True).create(venv_dir)
        python_bin = venv_dir / "bin" / "python"
        install_command = [
            str(python_bin),
            "-m",
            "pip",
            "install",
            "--no-deps",
            str(wheel_path),
        ]
        completed = subprocess.run(
            install_command,
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        if completed.returncode != 0:
            output = completed.stdout
            if completed.stderr:
                output = output + ("\n" if output else "") + completed.stderr
            raise VerifyReleaseBundleError(f"Wheel install check failed: {output.strip()}")

        verification_command = [
            str(python_bin),
            "-c",
            (
                "import importlib.metadata as m; "
                f"print(m.version({package_name!r})); "
                f"print(sorted(ep.name for ep in m.entry_points(group='console_scripts') "
                f"if ep.dist and ep.dist.metadata['Name']=={package_name!r}))"
            ),
        ]
        verification = subprocess.run(
            verification_command,
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        if verification.returncode != 0:
            output = verification.stdout
            if verification.stderr:
                output = output + ("\n" if output else "") + verification.stderr
            raise VerifyReleaseBundleError(f"Installed wheel metadata check failed: {output.strip()}")

        lines = [line.strip() for line in verification.stdout.splitlines() if line.strip()]
        if not lines or lines[0] != version:
            raise VerifyReleaseBundleError(
                f"Installed wheel version mismatch: expected {version}, got {lines[0] if lines else 'missing'}."
            )
        if len(lines) < 2 or lines[1] != str(list(EXPECTED_ENTRYPOINTS)):
            raise VerifyReleaseBundleError(
                f"Installed wheel entrypoints mismatch: expected {list(EXPECTED_ENTRYPOINTS)}, got {lines[1] if len(lines) > 1 else 'missing'}."
            )


def verify_release_bundle(release_dir: Path) -> None:
    manifest = load_manifest(release_dir)
    wheel_path, _sdist_path = validate_release_structure(release_dir, manifest)
    install_and_validate_wheel(
        wheel_path=wheel_path,
        package_name=str(manifest["package_name"]),
        version=str(manifest["version"]),
    )


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        verify_release_bundle(require_release_dir(args.release_dir))
    except VerifyReleaseBundleError as exc:
        print(f"verify_release_bundle error: {exc}", file=sys.stderr)
        return 1

    print("Release bundle verified successfully")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
