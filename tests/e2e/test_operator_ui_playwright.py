from __future__ import annotations

import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

playwright = pytest.importorskip("playwright.sync_api")


ROOT = Path(__file__).resolve().parents[2]


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_for_server(url: str, timeout_seconds: float = 20.0) -> None:
    import httpx

    deadline = time.time() + timeout_seconds
    while time.time() < deadline:
        try:
            response = httpx.get(f"{url}/health", timeout=1.0)
            if response.status_code == 200:
                return
        except Exception:
            pass
        time.sleep(0.25)
    raise RuntimeError(f"Timed out waiting for test server at {url}")


@pytest.mark.e2e
def test_operator_ui_health_and_profile_flow() -> None:
    port = _free_port()
    base_url = f"http://127.0.0.1:{port}"
    server = subprocess.Popen(
        [sys.executable, "scripts/e2e_ui_server.py", "--port", str(port)],
        cwd=ROOT,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        _wait_for_server(base_url)
        with playwright.sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page()
            page.goto(f"{base_url}/ui", wait_until="networkidle")

            page.fill("#connection-base-url", base_url)
            page.select_option("#connection-auth-mode", "internal_api_key")
            page.fill("#connection-api-key", "test-internal-key")
            page.fill("#connection-actor-id", "tax-1")
            page.click("#save-connection-button")

            page.click("#check-health-button")
            page.wait_for_selector("#health-result .result-card")
            assert "ok" in page.locator("#health-result").inner_text().lower()

            page.click('[data-tab="profiles"]')
            page.fill("#profile-display-name", "Playwright Operator")
            page.select_option("#profile-taxpayer-type", "INDIVIDUAL")
            page.select_option("#profile-residency-status", "RESIDENT")
            page.fill("#profile-base-currency", "NGN")
            page.click("#profile-create-form button[type='submit']")

            page.wait_for_function(
                """
                () => {
                  const node = document.querySelector("#profile-create-result");
                  return node && node.innerText.includes("Created profile") && node.innerText.includes("INDIVIDUAL");
                }
                """
            )
            assert "INDIVIDUAL" in page.locator("#profile-create-result").inner_text()

            page.click("#profile-list-form button[type='submit']")
            page.wait_for_selector("#profile-list-result table")
            assert "Playwright Operator" in page.locator("#profile-list-result").inner_text()
            browser.close()
    finally:
        server.terminate()
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.kill()
