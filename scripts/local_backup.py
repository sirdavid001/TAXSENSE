from __future__ import annotations

import argparse
import asyncio
from pathlib import Path

from taxsense_nigeria.config import get_settings
from taxsense_nigeria.ops.backup_restore import (
    backup_bucket,
    default_backup_directory,
    dump_postgres,
    write_backup_manifest,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Create a local backup of Postgres and object storage.")
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Backup directory. Defaults to backups/<timestamp>.",
    )
    return parser.parse_args()


async def main() -> None:
    args = parse_args()
    settings = get_settings()
    output_dir = args.output_dir or default_backup_directory()
    output_dir.mkdir(parents=True, exist_ok=False)

    postgres_dump_path = output_dir / "postgres.sql"
    storage_dir = output_dir / "s3"
    manifest_path = output_dir / "manifest.json"

    dump_postgres(settings=settings, destination=postgres_dump_path)
    object_records = await backup_bucket(settings=settings, destination_dir=storage_dir)
    write_backup_manifest(
        destination=manifest_path,
        app_env=settings.app_env,
        database_url=settings.database_url,
        bucket=settings.s3_bucket,
        postgres_dump_path=postgres_dump_path,
        object_records=object_records,
    )
    print(f"Created backup at {output_dir}")


if __name__ == "__main__":
    asyncio.run(main())
