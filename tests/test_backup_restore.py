from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from taxsense_nigeria.ops.backup_restore import (
    BackupObjectRecord,
    default_backup_directory,
    parse_database_target,
    write_backup_manifest,
)


def test_parse_database_target_extracts_username_and_database() -> None:
    username, database_name = parse_database_target("postgresql+asyncpg://postgres:postgres@localhost:5432/taxsense")
    assert username == "postgres"
    assert database_name == "taxsense"


def test_default_backup_directory_uses_timestamp_format() -> None:
    path = default_backup_directory(datetime(2026, 3, 29, 16, 4, 5, tzinfo=UTC))
    assert path == Path("backups/20260329T160405Z")


def test_write_backup_manifest_writes_expected_payload(tmp_path: Path) -> None:
    manifest_path = tmp_path / "manifest.json"
    postgres_dump_path = tmp_path / "postgres.sql"
    postgres_dump_path.write_text("-- backup", encoding="utf-8")
    write_backup_manifest(
        destination=manifest_path,
        app_env="development",
        database_url="postgresql+asyncpg://postgres:postgres@localhost:5432/taxsense",
        bucket="taxsense",
        postgres_dump_path=postgres_dump_path,
        object_records=[
            BackupObjectRecord(
                key="artifacts/report.json",
                relative_path="artifacts/report.json",
                sha256="abc123",
                size_bytes=42,
            )
        ],
        created_at=datetime(2026, 3, 29, 16, 4, 5, tzinfo=UTC),
    )
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert payload["bucket"] == "taxsense"
    assert payload["postgres_dump_filename"] == "postgres.sql"
    assert payload["object_count"] == 1
    assert payload["objects"][0]["key"] == "artifacts/report.json"
