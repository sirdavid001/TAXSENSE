from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tomllib
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT_ROOT = ROOT / "releases"
DEFAULT_DIST_DIR = ROOT / "dist"
DEFAULT_PYPROJECT_PATH = ROOT / "pyproject.toml"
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


class ReleaseBundleError(RuntimeError):
    pass


@dataclass(slots=True)
class ProjectMetadata:
    package_name: str
    version: str
    distribution_name: str


@dataclass(slots=True)
class ReleaseArtifacts:
    wheel: Path
    sdist: Path


@dataclass(slots=True)
class ReleaseBundleResult:
    release_dir: Path
    manifest_path: Path
    copied_acceptance_dir: Path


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
        raise ReleaseBundleError("Acceptance bundle is invalid: acceptance_summary.json is missing ui_summary.")
    if "app_env" not in ui_summary:
        raise ReleaseBundleError("Acceptance bundle is invalid: ui_summary is missing app_env.")

    ui_route = ui_summary.get("ui_route") or {}
    if ui_route.get("status") != "passed":
        raise ReleaseBundleError("Acceptance bundle is invalid: ui_summary.ui_route is not passed.")

    ui_meta = ui_summary.get("ui_meta") or {}
    if ui_meta.get("status") != "passed":
        raise ReleaseBundleError("Acceptance bundle is invalid: ui_summary.ui_meta is not passed.")
    if "default_api_base_url" not in ui_meta:
        raise ReleaseBundleError("Acceptance bundle is invalid: ui_summary.ui_meta is missing default_api_base_url.")

    assets = ui_summary.get("assets") or {}
    for asset_name in ("styles.css", "app.js"):
        asset_summary = assets.get(asset_name) or {}
        if asset_summary.get("status") != "passed":
            raise ReleaseBundleError(
                f"Acceptance bundle is invalid: ui_summary.assets[{asset_name!r}] is not passed."
            )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Assemble an internal release bundle from built artifacts and an accepted runtime bundle.")
    parser.add_argument("--acceptance-bundle", default=None)
    parser.add_argument("--output-root", default=str(DEFAULT_OUTPUT_ROOT))
    parser.add_argument("--dist-dir", default=str(DEFAULT_DIST_DIR))
    parser.add_argument("--pyproject-path", default=str(DEFAULT_PYPROJECT_PATH))
    return parser.parse_args(argv)


def require_acceptance_bundle(acceptance_bundle: str | None) -> Path:
    resolved = acceptance_bundle or os.getenv("ACCEPTANCE_BUNDLE")
    if not resolved:
        raise ReleaseBundleError(
            "ACCEPTANCE_BUNDLE is required. Pass --acceptance-bundle or export ACCEPTANCE_BUNDLE."
        )
    acceptance_path = Path(resolved).expanduser().resolve()
    if not acceptance_path.is_dir():
        raise ReleaseBundleError(f"Acceptance bundle does not exist: {acceptance_path}")
    return acceptance_path


def load_project_metadata(pyproject_path: Path) -> ProjectMetadata:
    project = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))["project"]
    package_name = str(project["name"])
    version = str(project["version"])
    distribution_name = package_name.replace("-", "_")
    return ProjectMetadata(
        package_name=package_name,
        version=version,
        distribution_name=distribution_name,
    )


def find_release_artifacts(dist_dir: Path, metadata: ProjectMetadata) -> ReleaseArtifacts:
    wheel_matches = sorted(dist_dir.glob(f"{metadata.distribution_name}-{metadata.version}-*.whl"))
    sdist_matches = sorted(dist_dir.glob(f"{metadata.distribution_name}-{metadata.version}.tar.gz"))

    if len(wheel_matches) != 1:
        raise ReleaseBundleError(
            f"Expected exactly one wheel for {metadata.version} in {dist_dir}, found {len(wheel_matches)}."
        )
    if len(sdist_matches) != 1:
        raise ReleaseBundleError(
            f"Expected exactly one sdist for {metadata.version} in {dist_dir}, found {len(sdist_matches)}."
        )

    return ReleaseArtifacts(wheel=wheel_matches[0], sdist=sdist_matches[0])


def validate_acceptance_bundle(acceptance_dir: Path, *, version: str) -> tuple[dict, dict]:
    missing = [name for name in _required_acceptance_files(version) if not (acceptance_dir / name).is_file()]
    if missing:
        missing_display = ", ".join(missing)
        raise ReleaseBundleError(
            f"Acceptance bundle is incomplete: missing required files: {missing_display}"
        )

    acceptance_summary = json.loads((acceptance_dir / "acceptance_summary.json").read_text(encoding="utf-8"))
    if acceptance_summary.get("status") != "passed":
        raise ReleaseBundleError("Acceptance bundle is not releasable: acceptance_summary.json status is not 'passed'.")
    warnings = acceptance_summary.get("warnings") or []
    if warnings:
        raise ReleaseBundleError("Acceptance bundle is not releasable: acceptance_summary.json contains warnings.")
    if _requires_ui_acceptance(version):
        _validate_ui_summary(acceptance_summary)

    smoke_summary = json.loads((acceptance_dir / "smoke_summary.json").read_text(encoding="utf-8"))
    if "duration_seconds" not in smoke_summary:
        raise ReleaseBundleError("Acceptance bundle is invalid: smoke_summary.json is missing duration_seconds.")

    return acceptance_summary, smoke_summary


def ensure_release_target_absent(release_dir: Path) -> None:
    if release_dir.exists():
        raise ReleaseBundleError(
            f"Release directory already exists and is immutable: {release_dir}. Delete it manually or choose a new version."
        )


def write_manifest(
    *,
    manifest_path: Path,
    metadata: ProjectMetadata,
    artifacts: ReleaseArtifacts,
    acceptance_source_dir: Path,
    copied_acceptance_dir: Path,
    smoke_summary: dict,
) -> None:
    payload = {
        "package_name": metadata.package_name,
        "version": metadata.version,
        "generated_at": datetime.now(UTC).isoformat(),
        "release_mode": "internal_artifacts",
        "wheel_filename": artifacts.wheel.name,
        "sdist_filename": artifacts.sdist.name,
        "acceptance_bundle_source_path": str(acceptance_source_dir),
        "acceptance_bundle_copied_path": str(copied_acceptance_dir),
        "smoke_runtime_seconds": smoke_summary["duration_seconds"],
        "validation_command": "python3 -m pytest -q",
    }
    manifest_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def verify_release_structure(release_dir: Path) -> None:
    required_paths = [
        release_dir / "release_manifest.json",
        release_dir / "dist",
        release_dir / "acceptance",
        release_dir / "CHANGELOG.md",
        release_dir / "RELEASE_HANDOFF_RUNTIME_SIGNOFF.md",
    ]
    missing = [str(path) for path in required_paths if not path.exists()]
    if missing:
        raise ReleaseBundleError(f"Release bundle assembly failed verification: missing {', '.join(missing)}")


def bundle_release(
    *,
    root: Path,
    pyproject_path: Path,
    dist_dir: Path,
    output_root: Path,
    acceptance_dir: Path,
) -> ReleaseBundleResult:
    metadata = load_project_metadata(pyproject_path)
    artifacts = find_release_artifacts(dist_dir, metadata)
    _, smoke_summary = validate_acceptance_bundle(acceptance_dir, version=metadata.version)

    release_dir = output_root / metadata.version
    ensure_release_target_absent(release_dir)

    release_dir.mkdir(parents=True, exist_ok=False)
    release_dist_dir = release_dir / "dist"
    release_acceptance_dir = release_dir / "acceptance"
    release_dist_dir.mkdir()

    shutil.copy2(artifacts.wheel, release_dist_dir / artifacts.wheel.name)
    shutil.copy2(artifacts.sdist, release_dist_dir / artifacts.sdist.name)
    shutil.copy2(root / "CHANGELOG.md", release_dir / "CHANGELOG.md")
    shutil.copy2(
        root / "RELEASE_HANDOFF_RUNTIME_SIGNOFF.md",
        release_dir / "RELEASE_HANDOFF_RUNTIME_SIGNOFF.md",
    )
    shutil.copytree(acceptance_dir, release_acceptance_dir)

    manifest_path = release_dir / "release_manifest.json"
    write_manifest(
        manifest_path=manifest_path,
        metadata=metadata,
        artifacts=artifacts,
        acceptance_source_dir=acceptance_dir,
        copied_acceptance_dir=release_acceptance_dir,
        smoke_summary=smoke_summary,
    )
    verify_release_structure(release_dir)
    return ReleaseBundleResult(
        release_dir=release_dir,
        manifest_path=manifest_path,
        copied_acceptance_dir=release_acceptance_dir,
    )


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        acceptance_dir = require_acceptance_bundle(args.acceptance_bundle)
        result = bundle_release(
            root=ROOT,
            pyproject_path=Path(args.pyproject_path).resolve(),
            dist_dir=Path(args.dist_dir).resolve(),
            output_root=Path(args.output_root).resolve(),
            acceptance_dir=acceptance_dir,
        )
    except ReleaseBundleError as exc:
        print(f"release_bundle error: {exc}", file=sys.stderr)
        return 1

    print(f"Created internal release bundle at {result.release_dir}")
    print(f"Manifest: {result.manifest_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
