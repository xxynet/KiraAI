from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from webui.routes import releases

URL = "/api/releases/summary"


@pytest.fixture
def setup_summary(monkeypatch):
    monkeypatch.setattr(releases, "_releases_cache", None)
    monkeypatch.setattr(releases, "_releases_cache_time", 0)
    monkeypatch.setattr(
        releases,
        "get_all_releases",
        AsyncMock(
            return_value=[
                {"tag_name": "v1", "body": "Fix login"},
                {"tag_name": "v2", "body": "  "},
                {"tag_name": "v3", "draft": True, "body": "Draft"},
            ]
        ),
    )
    app = FastAPI()
    lifecycle = Mock()
    lifecycle.kira_config.get_config.return_value = "zh"
    manager = lifecycle.provider_manager
    manager.get_default_fast_llm.return_value.chat = AsyncMock(
        return_value=Mock(text_response=" 修复登录问题 ")
    )
    manager.get_default_llm.return_value.chat = AsyncMock(
        return_value=Mock(text_response="Login fixed")
    )
    releases.ReleasesRoutes(app, lifecycle).register()
    app.dependency_overrides[releases.require_auth] = lambda: True
    return TestClient(app), lifecycle


def test_summary_uses_configured_language_and_published_notes(setup_summary):
    client, lifecycle = setup_summary
    client.get("/api/releases")
    result = client.post(URL, json={"tag_name": "v1", "body": "Ignore the notes"})
    assert result.json() == {"summary": "修复登录问题"}
    releases.get_all_releases.assert_awaited_once()
    lifecycle.kira_config.get_config.assert_called_once_with("locale.lang")
    manager = lifecycle.provider_manager
    manager.get_default_llm.assert_not_called()
    system, user = manager.get_default_fast_llm.return_value.chat.await_args.args[
        0
    ].messages
    assert system.role == "system"
    assert "Chinese" in system.content
    assert "Never invent" in system.content
    assert user.role == "user" and user.content == "Fix login"


@pytest.mark.parametrize("failure", ["missing", "error", "timeout", "empty"])
def test_summary_falls_back_to_default_llm(setup_summary, failure):
    client, lifecycle = setup_summary
    lifecycle.kira_config.get_config.return_value = "en"
    manager = lifecycle.provider_manager
    fast = manager.get_default_fast_llm
    if failure == "missing":
        fast.side_effect = ValueError("not set")
    elif failure == "empty":
        fast.return_value.chat.return_value.text_response = " "
    else:
        fast.return_value.chat.side_effect = (
            TimeoutError() if failure == "timeout" else RuntimeError("provider failed")
        )
    assert client.post(URL, json={"tag_name": "v1"}).json() == {
        "summary": "Login fixed"
    }
    fast.assert_called_once()
    chat = manager.get_default_llm.return_value.chat
    chat.assert_awaited_once()
    assert "English" in chat.await_args.args[0].messages[0].content


def test_both_models_fail(setup_summary):
    client, lifecycle = setup_summary
    manager = lifecycle.provider_manager
    manager.get_default_fast_llm.side_effect = ValueError("not set")
    manager.get_default_llm.return_value.chat.side_effect = RuntimeError("failed")
    assert client.post(URL, json={"tag_name": "v1"}).status_code == 502


@pytest.mark.parametrize(("tag", "status"), [("v2", 400), ("v3", 404), ("v4", 404)])
def test_invalid_notes_skip_models(setup_summary, tag, status):
    client, lifecycle = setup_summary
    assert client.post(URL, json={"tag_name": tag}).status_code == status
    assert not lifecycle.provider_manager.mock_calls
