from __future__ import annotations

import argparse
import shutil
from pathlib import Path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Prune old local backup directories.")
    parser.add_argument("--backup-root", type=Path, default=Path("backups"))
    parser.add_argument("--keep", type=int, default=5)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    backup_root: Path = args.backup_root
    if not backup_root.exists():
        print("No backup directory exists yet.")
        return
    directories = sorted((path for path in backup_root.iterdir() if path.is_dir()), reverse=True)
    for directory in directories[args.keep :]:
        shutil.rmtree(directory)
        print(f"Removed {directory}")


if __name__ == "__main__":
    main()
