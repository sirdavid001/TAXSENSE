from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]


def _load_script_module(name: str):
    script_path = ROOT / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"release_script_{name}", script_path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _write_project_files(root: Path, version: str = "0.1.0") -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / "pyproject.toml").write_text(
        "\n".join(
            [
                "[project]",
                'name = "taxsense-nigeria"',
                f'version = "{version}"',
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    (root / "CHANGELOG.md").write_text("# Changelog\n", encoding="utf-8")
    (root / "RELEASE_HANDOFF_RUNTIME_SIGNOFF.md").write_text("# Handoff\n", encoding="utf-8")


def _write_dist_files(dist_dir: Path, version: str = "0.1.0") -> None:
    dist_dir.mkdir(parents=True, exist_ok=True)
    (dist_dir / f"taxsense_nigeria-{version}-py3-none-any.whl").write_text("wheel", encoding="utf-8")
    (dist_dir / f"taxsense_nigeria-{version}.tar.gz").write_text("sdist", encoding="utf-8")


def _write_acceptance_bundle(
    acceptance_dir: Path,
    *,
    version: str = "0.1.0",
    status: str = "passed",
    warnings: list[str] | None = None,
    include_required_files: bool = True,
    include_ui_files: bool = False,
    include_ui_summary: bool = False,
) -> None:
    acceptance_dir.mkdir(parents=True, exist_ok=True)
    acceptance_summary = {
        "status": status,
        "warnings": warnings or [],
    }
    if include_ui_summary:
        acceptance_summary["ui_summary"] = {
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
    (acceptance_dir / "acceptance_summary.json").write_text(
        json.dumps(acceptance_summary) + "\n",
        encoding="utf-8",
    )
    (acceptance_dir / "smoke_summary.json").write_text(
        json.dumps({"duration_seconds": 3.26}) + "\n",
        encoding="utf-8",
    )
    if include_required_files:
        for file_name in ("review_issues_plan.txt", "api.log", "worker.log"):
            (acceptance_dir / file_name).write_text(f"{file_name}\n", encoding="utf-8")
    if include_ui_files:
        for file_name in ("ui_index.html", "ui_meta.json", "ui_styles.css", "ui_app.js"):
            (acceptance_dir / file_name).write_text(f"{file_name}\n", encoding="utf-8")


def test_release_bundle_creates_expected_structure(tmp_path) -> None:
    module = _load_script_module("release_bundle")
    root = tmp_path / "project"
    dist_dir = root / "dist"
    releases_dir = root / "releases"
    acceptance_dir = tmp_path / "acceptance_bundle"

    _write_project_files(root)
    _write_dist_files(dist_dir)
    _write_acceptance_bundle(acceptance_dir)

    result = module.bundle_release(
        root=root,
        pyproject_path=root / "pyproject.toml",
        dist_dir=dist_dir,
        output_root=releases_dir,
        acceptance_dir=acceptance_dir,
    )

    manifest = json.loads(result.manifest_path.read_text(encoding="utf-8"))
    assert manifest["package_name"] == "taxsense-nigeria"
    assert manifest["version"] == "0.1.0"
    assert manifest["release_mode"] == "internal_artifacts"
    assert manifest["smoke_runtime_seconds"] == 3.26
    assert (result.release_dir / "dist" / "taxsense_nigeria-0.1.0-py3-none-any.whl").exists()
    assert (result.release_dir / "dist" / "taxsense_nigeria-0.1.0.tar.gz").exists()
    assert (result.release_dir / "acceptance" / "acceptance_summary.json").exists()
    assert (result.release_dir / "CHANGELOG.md").exists()
    assert (result.release_dir / "RELEASE_HANDOFF_RUNTIME_SIGNOFF.md").exists()


def test_release_bundle_requires_acceptance_bundle(monkeypatch) -> None:
    module = _load_script_module("release_bundle")
    monkeypatch.delenv("ACCEPTANCE_BUNDLE", raising=False)
    with pytest.raises(module.ReleaseBundleError, match="ACCEPTANCE_BUNDLE is required"):
        module.require_acceptance_bundle(None)


def test_release_bundle_rejects_failed_acceptance_summary(tmp_path) -> None:
    module = _load_script_module("release_bundle")
    acceptance_dir = tmp_path / "acceptance_bundle"
    _write_acceptance_bundle(acceptance_dir, status="failed")

    with pytest.raises(module.ReleaseBundleError, match="status is not 'passed'"):
        module.validate_acceptance_bundle(acceptance_dir, version="0.1.0")


def test_release_bundle_rejects_acceptance_warnings(tmp_path) -> None:
    module = _load_script_module("release_bundle")
    acceptance_dir = tmp_path / "acceptance_bundle"
    _write_acceptance_bundle(acceptance_dir, warnings=["slow smoke"])

    with pytest.raises(module.ReleaseBundleError, match="contains warnings"):
        module.validate_acceptance_bundle(acceptance_dir, version="0.1.0")


def test_release_bundle_rejects_missing_required_acceptance_files(tmp_path) -> None:
    module = _load_script_module("release_bundle")
    acceptance_dir = tmp_path / "acceptance_bundle"
    _write_acceptance_bundle(acceptance_dir, include_required_files=False)

    with pytest.raises(module.ReleaseBundleError, match="missing required files"):
        module.validate_acceptance_bundle(acceptance_dir, version="0.1.0")


def test_release_bundle_requires_ui_acceptance_files_for_0_1_3(tmp_path) -> None:
    module = _load_script_module("release_bundle")
    acceptance_dir = tmp_path / "acceptance_bundle"
    _write_acceptance_bundle(
        acceptance_dir,
        version="0.1.3",
        include_required_files=True,
        include_ui_summary=True,
        include_ui_files=False,
    )

    with pytest.raises(module.ReleaseBundleError, match="ui_index.html"):
        module.validate_acceptance_bundle(acceptance_dir, version="0.1.3")


def test_release_bundle_requires_ui_summary_for_0_1_3(tmp_path) -> None:
    module = _load_script_module("release_bundle")
    acceptance_dir = tmp_path / "acceptance_bundle"
    _write_acceptance_bundle(
        acceptance_dir,
        version="0.1.3",
        include_required_files=True,
        include_ui_files=True,
        include_ui_summary=False,
    )

    with pytest.raises(module.ReleaseBundleError, match="ui_summary"):
        module.validate_acceptance_bundle(acceptance_dir, version="0.1.3")


def test_release_bundle_rejects_missing_versioned_dist_artifacts(tmp_path) -> None:
    module = _load_script_module("release_bundle")
    root = tmp_path / "project"
    dist_dir = root / "dist"
    _write_project_files(root, version="0.1.1")
    _write_dist_files(dist_dir, version="0.1.0")

    with pytest.raises(module.ReleaseBundleError, match="Expected exactly one wheel"):
        module.find_release_artifacts(
            dist_dir,
            module.ProjectMetadata(
                package_name="taxsense-nigeria",
                version="0.1.1",
                distribution_name="taxsense_nigeria",
            ),
        )


def test_release_bundle_rejects_existing_release_directory(tmp_path) -> None:
    module = _load_script_module("release_bundle")
    release_dir = tmp_path / "releases" / "0.1.0"
    release_dir.mkdir(parents=True)

    with pytest.raises(module.ReleaseBundleError, match="already exists and is immutable"):
        module.ensure_release_target_absent(release_dir)
