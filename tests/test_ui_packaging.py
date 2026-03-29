from __future__ import annotations

import subprocess
import sys
import tarfile
from pathlib import Path
from zipfile import ZipFile


def test_built_distributions_include_ui_assets(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[1]
    dist_dir = tmp_path / "dist"
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "build",
            "--sdist",
            "--wheel",
            "--outdir",
            str(dist_dir),
        ],
        cwd=root,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr

    wheel_path = next(dist_dir.glob("taxsense_nigeria-*.whl"))
    with ZipFile(wheel_path) as wheel:
        names = set(wheel.namelist())
    assert "taxsense_nigeria/api/ui/index.html" in names
    assert "taxsense_nigeria/api/ui/assets/styles.css" in names
    assert "taxsense_nigeria/api/ui/assets/app.js" in names

    sdist_path = next(dist_dir.glob("taxsense_nigeria-*.tar.gz"))
    with tarfile.open(sdist_path, "r:gz") as archive:
        names = archive.getnames()
    assert any(name.endswith("/src/taxsense_nigeria/api/ui/index.html") for name in names)
    assert any(name.endswith("/src/taxsense_nigeria/api/ui/assets/styles.css") for name in names)
    assert any(name.endswith("/src/taxsense_nigeria/api/ui/assets/app.js") for name in names)
