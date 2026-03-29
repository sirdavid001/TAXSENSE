from __future__ import annotations

import hashlib
import json
import subprocess
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

import aioboto3
from sqlalchemy.engine import make_url

from taxsense_nigeria.config import Settings


@dataclass(frozen=True, slots=True)
class BackupObjectRecord:
    key: str
    relative_path: str
    sha256: str
    size_bytes: int


def default_backup_directory(now: datetime | None = None) -> Path:
    resolved = now or datetime.now(UTC)
    return Path("backups") / resolved.strftime("%Y%m%dT%H%M%SZ")


def parse_database_target(database_url: str) -> tuple[str, str]:
    parsed = make_url(database_url)
    database_name = parsed.database
    username = parsed.username or "postgres"
    if not database_name:
        raise ValueError("DATABASE_URL must include a database name")
    return username, database_name


def sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def run_compose_command(*args: str, stdin=None, stdout=None) -> None:
    subprocess.run(
        ["docker", "compose", *args],
        check=True,
        stdin=stdin,
        stdout=stdout,
    )


def dump_postgres(*, settings: Settings, destination: Path) -> None:
    username, database_name = parse_database_target(settings.database_url)
    with destination.open("wb") as stream:
        run_compose_command(
            "exec",
            "-T",
            "postgres",
            "pg_dump",
            "-U",
            username,
            "-d",
            database_name,
            "--clean",
            "--if-exists",
            "--no-owner",
            "--no-privileges",
            stdout=stream,
        )


def restore_postgres(*, settings: Settings, source: Path) -> None:
    username, database_name = parse_database_target(settings.database_url)
    run_compose_command(
        "exec",
        "-T",
        "postgres",
        "psql",
        "-U",
        username,
        "-d",
        database_name,
        "-c",
        "DROP SCHEMA IF EXISTS public CASCADE; CREATE SCHEMA public;",
    )
    with source.open("rb") as stream:
        run_compose_command(
            "exec",
            "-T",
            "postgres",
            "psql",
            "-U",
            username,
            "-d",
            database_name,
            stdin=stream,
        )


async def backup_bucket(*, settings: Settings, destination_dir: Path) -> list[BackupObjectRecord]:
    records: list[BackupObjectRecord] = []
    destination_dir.mkdir(parents=True, exist_ok=True)
    continuation_token: str | None = None
    session = aioboto3.Session()
    async with session.client(
        "s3",
        endpoint_url=settings.s3_endpoint_url or None,
        region_name=settings.s3_region,
        aws_access_key_id=settings.s3_access_key_id or None,
        aws_secret_access_key=settings.s3_secret_access_key or None,
    ) as client:
        while True:
            kwargs = {"Bucket": settings.s3_bucket}
            if continuation_token:
                kwargs["ContinuationToken"] = continuation_token
            response = await client.list_objects_v2(**kwargs)
            for obj in response.get("Contents", []):
                key = obj["Key"]
                local_path = destination_dir / key
                local_path.parent.mkdir(parents=True, exist_ok=True)
                download = await client.get_object(Bucket=settings.s3_bucket, Key=key)
                async with download["Body"] as body:
                    payload = await body.read()
                local_path.write_bytes(payload)
                records.append(
                    BackupObjectRecord(
                        key=key,
                        relative_path=str(local_path.relative_to(destination_dir)),
                        sha256=sha256_bytes(payload),
                        size_bytes=len(payload),
                    )
                )
            if not response.get("IsTruncated"):
                break
            continuation_token = response.get("NextContinuationToken")
    return records


async def restore_bucket(*, settings: Settings, source_dir: Path) -> list[BackupObjectRecord]:
    records: list[BackupObjectRecord] = []
    session = aioboto3.Session()
    async with session.client(
        "s3",
        endpoint_url=settings.s3_endpoint_url or None,
        region_name=settings.s3_region,
        aws_access_key_id=settings.s3_access_key_id or None,
        aws_secret_access_key=settings.s3_secret_access_key or None,
    ) as client:
        continuation_token: str | None = None
        existing_keys: list[str] = []
        while True:
            kwargs = {"Bucket": settings.s3_bucket}
            if continuation_token:
                kwargs["ContinuationToken"] = continuation_token
            response = await client.list_objects_v2(**kwargs)
            existing_keys.extend(obj["Key"] for obj in response.get("Contents", []))
            if not response.get("IsTruncated"):
                break
            continuation_token = response.get("NextContinuationToken")
        if existing_keys:
            await client.delete_objects(
                Bucket=settings.s3_bucket,
                Delete={"Objects": [{"Key": key} for key in existing_keys]},
            )

        for path in sorted(source_dir.rglob("*")):
            if not path.is_file():
                continue
            payload = path.read_bytes()
            key = str(path.relative_to(source_dir)).replace("\\", "/")
            await client.put_object(Bucket=settings.s3_bucket, Key=key, Body=payload)
            records.append(
                BackupObjectRecord(
                    key=key,
                    relative_path=key,
                    sha256=sha256_bytes(payload),
                    size_bytes=len(payload),
                )
            )
    return records


def write_backup_manifest(
    *,
    destination: Path,
    app_env: str,
    database_url: str,
    bucket: str,
    postgres_dump_path: Path,
    object_records: list[BackupObjectRecord],
    created_at: datetime | None = None,
) -> None:
    created = created_at or datetime.now(UTC)
    payload = {
        "created_at": created.isoformat(),
        "app_env": app_env,
        "database_url": database_url,
        "bucket": bucket,
        "postgres_dump_filename": postgres_dump_path.name,
        "object_count": len(object_records),
        "objects": [asdict(record) for record in object_records],
    }
    destination.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
