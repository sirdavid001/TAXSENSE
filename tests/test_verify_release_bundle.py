from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]


def _load_script_module(name: str):
    script_path = ROOT / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"verify_script_{name}", script_path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _write_release_bundle(
    root: Path,
    *,
    version: str = "0.1.1",
    include_ui_files: bool = False,
    include_ui_summary: bool = False,
) -> Path:
    release_dir = root / "releases" / version
    acceptance_dir = release_dir / "acceptance"
    dist_dir = release_dir / "dist"
    acceptance_dir.mkdir(parents=True, exist_ok=True)
    dist_dir.mkdir(parents=True, exist_ok=True)

    (release_dir / "CHANGELOG.md").write_text("# Changelog\n", encoding="utf-8")
    (release_dir / "RELEASE_HANDOFF_RUNTIME_SIGNOFF.md").write_text("# Handoff\n", encoding="utf-8")
    (dist_dir / f"taxsense_nigeria-{version}-py3-none-any.whl").write_text("wheel", encoding="utf-8")
    (dist_dir / f"taxsense_nigeria-{version}.tar.gz").write_text("sdist", encoding="utf-8")

    acceptance_summary = {"status": "passed", "warnings": []}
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
    (acceptance_dir / "acceptance_summary.json").write_text(json.dumps(acceptance_summary) + "\n", encoding="utf-8")
    (acceptance_dir / "smoke_summary.json").write_text(
        json.dumps({"duration_seconds": 4.39}) + "\n",
        encoding="utf-8",
    )
    for file_name in ("review_issues_plan.txt", "api.log", "worker.log"):
        (acceptance_dir / file_name).write_text(f"{file_name}\n", encoding="utf-8")
    if include_ui_files:
        for file_name in ("ui_index.html", "ui_meta.json", "ui_styles.css", "ui_app.js"):
            (acceptance_dir / file_name).write_text(f"{file_name}\n", encoding="utf-8")

    (release_dir / "release_manifest.json").write_text(
        json.dumps(
            {
                "package_name": "taxsense-nigeria",
                "version": version,
                "wheel_filename": f"taxsense_nigeria-{version}-py3-none-any.whl",
                "sdist_filename": f"taxsense_nigeria-{version}.tar.gz",
                "smoke_runtime_seconds": 4.39,
            }
        )
        + "\n",
        encoding="utf-8",
    )
    return release_dir


def test_verify_release_bundle_requires_release_dir(monkeypatch) -> None:
    module = _load_script_module("verify_release_bundle")
    monkeypatch.delenv("RELEASE_DIR", raising=False)
    with pytest.raises(module.VerifyReleaseBundleError, match="RELEASE_DIR is required"):
        module.require_release_dir(None)


def test_verify_release_bundle_rejects_missing_manifest(tmp_path) -> None:
    module = _load_script_module("verify_release_bundle")
    release_dir = tmp_path / "releases" / "0.1.1"
    release_dir.mkdir(parents=True)
    with pytest.raises(module.VerifyReleaseBundleError, match="Release manifest is missing"):
        module.load_manifest(release_dir)


def test_verify_release_bundle_rejects_incomplete_acceptance_bundle(tmp_path) -> None:
    module = _load_script_module("verify_release_bundle")
    release_dir = _write_release_bundle(tmp_path)
    (release_dir / "acceptance" / "worker.log").unlink()
    manifest = module.load_manifest(release_dir)
    with pytest.raises(module.VerifyReleaseBundleError, match="Release acceptance bundle is incomplete"):
        module.validate_release_structure(release_dir, manifest)


def test_verify_release_bundle_rejects_smoke_runtime_mismatch(tmp_path) -> None:
    module = _load_script_module("verify_release_bundle")
    release_dir = _write_release_bundle(tmp_path)
    (release_dir / "acceptance" / "smoke_summary.json").write_text(
        json.dumps({"duration_seconds": 99.0}) + "\n",
        encoding="utf-8",
    )
    manifest = module.load_manifest(release_dir)
    with pytest.raises(module.VerifyReleaseBundleError, match="smoke runtime does not match"):
        module.validate_release_structure(release_dir, manifest)


def test_verify_release_bundle_requires_ui_acceptance_files_for_0_1_3(tmp_path) -> None:
    module = _load_script_module("verify_release_bundle")
    release_dir = _write_release_bundle(
        tmp_path,
        version="0.1.3",
        include_ui_files=False,
        include_ui_summary=True,
    )
    manifest = module.load_manifest(release_dir)
    with pytest.raises(module.VerifyReleaseBundleError, match="ui_index.html"):
        module.validate_release_structure(release_dir, manifest)


def test_verify_release_bundle_requires_ui_summary_for_0_1_3(tmp_path) -> None:
    module = _load_script_module("verify_release_bundle")
    release_dir = _write_release_bundle(
        tmp_path,
        version="0.1.3",
        include_ui_files=True,
        include_ui_summary=False,
    )
    manifest = module.load_manifest(release_dir)
    with pytest.raises(module.VerifyReleaseBundleError, match="ui_summary"):
        module.validate_release_structure(release_dir, manifest)


def test_verify_release_bundle_runs_install_check(monkeypatch, tmp_path) -> None:
    module = _load_script_module("verify_release_bundle")
    release_dir = _write_release_bundle(tmp_path)
    recorded = {}

    def fake_install_and_validate_wheel(*, wheel_path, package_name, version):
        recorded["wheel_path"] = wheel_path
        recorded["package_name"] = package_name
        recorded["version"] = version

    monkeypatch.setattr(module, "install_and_validate_wheel", fake_install_and_validate_wheel)

    module.verify_release_bundle(release_dir)

    assert recorded["package_name"] == "taxsense-nigeria"
    assert recorded["version"] == "0.1.1"
    assert recorded["wheel_path"].name == "taxsense_nigeria-0.1.1-py3-none-any.whl"
