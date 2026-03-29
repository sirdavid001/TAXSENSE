from __future__ import annotations

from taxsense_nigeria.config import Settings


def test_api_main_runs_uvicorn(monkeypatch) -> None:
    captured: dict = {}

    def fake_run(app: str, **kwargs) -> None:
        captured["app"] = app
        captured["kwargs"] = kwargs

    settings = Settings(
        APP_ENV="development",
        DATABASE_URL="sqlite+aiosqlite:///runtime.sqlite3",
        INTERNAL_API_KEY="test-key",
        LOG_LEVEL="INFO",
    )

    monkeypatch.setattr("taxsense_nigeria.api.run.get_settings", lambda: settings)
    monkeypatch.setattr("taxsense_nigeria.api.run.uvicorn.run", fake_run)

    from taxsense_nigeria.api.run import main

    main()

    assert captured["app"] == "taxsense_nigeria.api.app:create_app"
    assert captured["kwargs"]["factory"] is True
    assert captured["kwargs"]["host"] == "0.0.0.0"
    assert captured["kwargs"]["port"] == 8000
    assert captured["kwargs"]["reload"] is True


def test_worker_main_runs_arq_worker(monkeypatch) -> None:
    captured: dict = {}

    def fake_run_worker(settings_cls) -> None:
        captured["settings_cls"] = settings_cls

    monkeypatch.setattr("taxsense_nigeria.workers.run.run_worker", fake_run_worker)

    from taxsense_nigeria.workers.queue import WorkerSettings
    from taxsense_nigeria.workers.run import main

    main()

    assert captured["settings_cls"] is WorkerSettings


def test_worker_main_initializes_event_loop(monkeypatch) -> None:
    captured: dict = {}

    class FakeLoop:
        def __init__(self) -> None:
            self.closed = False

        def close(self) -> None:
            self.closed = True

    fake_loop = FakeLoop()

    monkeypatch.setattr("taxsense_nigeria.workers.run.asyncio.new_event_loop", lambda: fake_loop)
    monkeypatch.setattr(
        "taxsense_nigeria.workers.run.asyncio.set_event_loop",
        lambda loop: captured.setdefault("event_loops", []).append(loop),
    )
    monkeypatch.setattr("taxsense_nigeria.workers.run.run_worker", lambda settings_cls: captured.setdefault("called", True))

    from taxsense_nigeria.workers.run import main

    main()

    assert captured["called"] is True
    assert captured["event_loops"] == [fake_loop, None]
    assert fake_loop.closed is True
