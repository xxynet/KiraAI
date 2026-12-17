from unittest.mock import Mock

import pytest

from core.chat.session_manager import SessionManager


@pytest.mark.anyio
@pytest.mark.parametrize("memory", [
    [[{"role": "invalid", "content": "private-content"}]],
    [{"role": "user", "content": "private-content"}],
    [[{"role": ["user"], "content": "private-content"}]],
    [["private-content"]],
    None,
])
async def test_malformed_memory_does_not_block_other_sessions(memory, session_db):
    await session_db.save_chat_session("adapter:dm:bad", content=memory)
    manager = SessionManager(session_db, Mock())
    await manager.update_session("adapter:dm:good", content=[[{"role": "user", "content": "hello"}]])
    saved = {row.sid: row for row in await manager.get_sessions()}
    assert saved["adapter:dm:bad"].content == memory
    assert saved["adapter:dm:good"].content[0][0]["_extra"]["llm_message_id"]
    assert await SessionManager(session_db, Mock()).get_sessions() == await manager.get_sessions()


@pytest.mark.anyio
async def test_explicit_memory_edit_still_rejects_invalid_roles(session_db):
    manager = SessionManager(session_db, Mock())
    await manager.update_session("adapter:dm:user", content=[[{"role": "user", "content": "original"}]])
    saved = await session_db.list_chat_sessions()

    with pytest.raises(ValueError):
        await manager.update_session("adapter:dm:user", content=[[{"role": "invalid", "content": "bad"}]])
    assert await session_db.list_chat_sessions() == saved


@pytest.mark.anyio
@pytest.mark.parametrize("old_memory", [
    [["bad"]],
    [{"role": "user", "content": "old"}],
    None,
    42,
    {"invalid": "memory"},
    [[{"role": ["user"], "_extra": {"llm_message_id": "bad-id"}}]],
])
@pytest.mark.parametrize("replacement", [[], [[{"role": "user", "content": "repaired"}]]])
async def test_api_can_replace_malformed_memory(old_memory, replacement, session_db):
    from types import SimpleNamespace

    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient

    from webui.routes.sessions import SessionsRoutes

    await session_db.save_chat_session("adapter:dm:user", content=old_memory)
    manager = SessionManager(session_db, Mock())
    app = FastAPI()
    routes = SessionsRoutes(app, SimpleNamespace(session_manager=manager))
    app.add_api_route("/api/sessions/{session_id:path}", routes.update_session, methods=["PUT"])

    async with AsyncClient(
        transport=ASGITransport(app=app, raise_app_exceptions=False), base_url="http://test",
    ) as client:
        response = await client.put("/api/sessions/adapter:dm:user", json={"messages": replacement})

    assert response.status_code == 200
    saved = (await session_db.list_chat_sessions())[0]["content"]
    assert saved == response.json()["messages"]
    if replacement:
        assert saved[0][0]["content"] == "repaired"
        assert saved[0][0]["_extra"]["llm_message_id"]
    else:
        assert saved == []


def test_repair_preserves_valid_ids_among_malformed_old_entries(tmp_path, monkeypatch):
    from core.chat.memory_metadata import normalize_memory

    valid = {"role": "user", "content": "original", "_extra": {"llm_message_id": "keep"}}
    old = [None, {"role": "assistant"}, ["bad", valid]]
    edited = [[{**valid, "content": "edited"}]]
    assert normalize_memory(edited, previous=old) == edited
    with pytest.raises(ValueError):
        normalize_memory([[{"role": ["user"], "content": "invalid"}]], previous=old)
