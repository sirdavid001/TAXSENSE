from __future__ import annotations

import pytest


@pytest.mark.asyncio
async def test_ui_index_is_served(client) -> None:
    response = await client.get("/ui")
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    body = response.text
    assert 'id="app-shell"' in body
    assert 'id="environment-banner"' in body
    assert 'id="connection-panel"' in body
    assert 'id="workspace-uploads"' in body
    assert 'id="workspace-review"' in body
    assert 'id="workspace-profiles"' in body
    assert 'id="workspace-reports"' in body
    assert 'id="workspace-supplemental"' in body
    assert 'id="workspace-exports"' in body
    assert 'class="json-debug-toggle"' in body


@pytest.mark.asyncio
async def test_ui_meta_returns_environment_and_default_base_url(client) -> None:
    response = await client.get("/ui/meta.json")
    assert response.status_code == 200
    assert response.json() == {
        "app_env": "testing",
        "default_api_base_url": "http://testserver",
    }


@pytest.mark.asyncio
async def test_ui_static_assets_are_served(client) -> None:
    css_response = await client.get("/ui/assets/styles.css")
    assert css_response.status_code == 200
    assert "text/css" in css_response.headers["content-type"]
    assert ".environment-banner" in css_response.text

    js_response = await client.get("/ui/assets/app.js")
    assert js_response.status_code == 200
    assert "text/javascript" in js_response.headers["content-type"] or "application/javascript" in js_response.headers["content-type"]
    assert "async function apiRequest" in js_response.text
