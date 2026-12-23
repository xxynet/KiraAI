from types import SimpleNamespace
from unittest.mock import AsyncMock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from core import version
from webui.routes import releases


def test_notice_lifecycle(tmp_path, monkeypatch):
    monkeypatch.setattr(version, "get_data_path", lambda: tmp_path)
    app = FastAPI()
    releases.ReleasesRoutes(app, SimpleNamespace(kira_config={})).register()
    app.dependency_overrides[releases.require_auth] = lambda: True
    client = TestClient(app)
    url = "/api/releases/notice"

    def start(tag):
        monkeypatch.setattr(version, "VERSION", tag)
        monkeypatch.setattr(releases, "VERSION", tag)
        version.record_startup_version()
        return client.get(url).json()

    assert client.get(url).json() is None
    assert start("v3.4.1") is None
    notice = start("v3.5.0")
    assert notice["previous_version"] == "3.4.1"
    assert notice["current_version"] == "3.5.0"
    assert start("v3.5.0") == notice
    assert client.post(url + "/seen", json=notice).is_success
    assert version.VersionStore.load().update_notice_seen
    assert start("v3.5.0") is None
    assert start("v3.4.1") is None
    next_notice = start("v3.6.0")
    assert next_notice
    assert client.post(url + "/seen", json=notice).is_success
    assert client.get(url).json() == next_notice


def test_update_tags_use_version_order_and_preserve_full_release_list(monkeypatch):
    monkeypatch.setattr(releases, "VERSION", "v3.10.0")
    monkeypatch.setattr(releases, "_releases_cache", None)
    items = [
        {"tag_name": "v3.9.0"},
        {"tag_name": "3.9.1", "body": "Fixes"},
        {"tag_name": "nightly"},
        {"tag_name": "v3.10.0"},
        {"tag_name": "3.10.0rc1", "prerelease": True},
        {"tag_name": "3.9.3", "draft": True},
        {"tag_name": "3.11.0"},
        {"tag_name": "3.8.0"},
    ]
    fetch = AsyncMock(return_value=items)
    monkeypatch.setattr(releases, "get_all_releases", fetch)
    app = FastAPI()
    releases.ReleasesRoutes(app, SimpleNamespace(kira_config={})).register()
    app.dependency_overrides[releases.require_auth] = lambda: True
    client = TestClient(app)
    data = client.get("/api/releases?since=3.9.0").json()
    assert data["update_tags"] == ["v3.10.0", "3.10.0rc1", "3.9.1"]
    assert data["releases"][1]["body"] == "Fixes"
    assert len(data["releases"]) == len(items) - 1
    full = client.get("/api/releases").json()
    assert full["releases"] == data["releases"]
    assert full["update_tags"] == []
    fetch.assert_awaited_once()
