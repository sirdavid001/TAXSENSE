from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from taxsense_nigeria.config import get_settings
from taxsense_nigeria.ops.backup_restore import restore_bucket, restore_postgres


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Restore a local backup into the current Docker stack.")
    parser.add_argument("--backup-dir", type=Path, required=True, help="Backup directory created by local_backup.py.")
    parser.add_argument(
        "--force",
        action="store_true",
        help="Required. Restore overwrites the current database schema and object bucket.",
    )
    return parser.parse_args()


async def main() -> None:
    args = parse_args()
    if not args.force:
        raise SystemExit("--force is required because restore replaces the current local data set.")

    backup_dir = args.backup_dir
    manifest_path = backup_dir / "manifest.json"
    postgres_dump_path = backup_dir / "postgres.sql"
    storage_dir = backup_dir / "s3"
    if not manifest_path.exists():
        raise SystemExit(f"Backup manifest not found: {manifest_path}")
    if not postgres_dump_path.exists():
        raise SystemExit(f"Postgres dump not found: {postgres_dump_path}")
    if not storage_dir.exists():
        raise SystemExit(f"Object backup directory not found: {storage_dir}")

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    settings = get_settings()
    if manifest.get("bucket") != settings.s3_bucket:
        raise SystemExit(
            "Backup bucket does not match the configured bucket for this environment. "
            f"Backup={manifest.get('bucket')} Current={settings.s3_bucket}"
        )

    restore_postgres(settings=settings, source=postgres_dump_path)
    restored_objects = await restore_bucket(settings=settings, source_dir=storage_dir)
    print(f"Restored backup from {backup_dir}")
    print(f"Restored {len(restored_objects)} object(s) into bucket {settings.s3_bucket}")


if __name__ == "__main__":
    asyncio.run(main())
