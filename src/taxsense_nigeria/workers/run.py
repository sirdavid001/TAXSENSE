from __future__ import annotations

import asyncio

from arq.worker import run_worker

from taxsense_nigeria.workers.queue import WorkerSettings


def main() -> None:
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        run_worker(WorkerSettings)
    finally:
        asyncio.set_event_loop(None)
        loop.close()


if __name__ == "__main__":  # pragma: no cover
    main()
