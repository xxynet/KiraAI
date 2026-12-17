"""Persistence guarantees for database-backed LLM sessions."""

from copy import deepcopy

import pytest
from sqlalchemy import inspect, text

from core.db.models import ChatSessionRecord


def test_session_record_snapshot_is_independent_of_nested_json():
    record = ChatSessionRecord(content=[[{"content": "original"}]], data={"options": {"enabled": False}})
    snapshot = record.to_dict()
    assert snapshot["kind"] == "im"
    snapshot["content"][0][0]["content"] = "changed"
    snapshot["data"]["options"]["enabled"] = True
    assert record.content == [[{"content": "original"}]]
    assert record.data == {"options": {"enabled": False}}


@pytest.mark.anyio
async def test_session_columns_and_identity_survive_updates_and_reconnection(session_db, monkeypatch):
    monkeypatch.setattr("core.db.mixins.sessions.time.time", lambda: 1000)
    first = (await session_db.save_chat_session("adapter:dm:user"))["id"]
    assert first.startswith("sess_") and len(first) == 37
    assert (await session_db.list_chat_sessions())[0]["created_at"] == 1000
    assert (await session_db.list_chat_sessions())[0]["updated_at"] == 1000
    monkeypatch.setattr("core.db.mixins.sessions.time.time", lambda: 2000)
    content = [[{"role": "user", "content": "hi"}]]
    extra = {"capabilities": {"tts": {"enabled": False}}}
    assert (await session_db.save_chat_session(
        "adapter:dm:user", title="Changed", description="Daily chat", content=content, data=extra,
    ))["id"] == first
    other = (await session_db.save_chat_session("adapter:gm:group"))["id"]
    assert other != first
    content.clear()
    extra.clear()
    await session_db.db.dispose()
    await session_db.db.init()
    rows = {row["session_key"]: row for row in await session_db.list_chat_sessions()}
    assert len(rows) == 2
    assert rows["adapter:dm:user"] == {
        "id": first, "session_key": "adapter:dm:user", "title": "Changed", "description": "Daily chat",
        "content": [[{"role": "user", "content": "hi"}]], "created_at": 1000, "updated_at": 2000,
        "data": {"capabilities": {"tts": {"enabled": False}}},
        "kind": "im", "parent_id": None,
    }
    async with session_db.db.engine.connect() as connection:
        columns = await connection.run_sync(lambda conn: inspect(conn).get_columns("chat_sessions"))
    assert {column["name"] for column in columns} == {
        "id", "session_key", "title", "description", "content", "created_at", "updated_at", "data", "kind", "parent_id",
    }


@pytest.mark.anyio
async def test_failed_update_preserves_previous_record(session_db, monkeypatch):
    monkeypatch.setattr("core.db.mixins.sessions.time.time", lambda: 5000)
    await session_db.save_chat_session("adapter:dm:user", title="Original")
    original = await session_db.list_chat_sessions()
    async with session_db.db.engine.begin() as connection:
        await connection.execute(text(
            "CREATE TRIGGER fail_session_update BEFORE UPDATE ON chat_sessions "
            "BEGIN SELECT RAISE(ABORT, 'injected failure'); END"
        ))
    monkeypatch.setattr("core.db.mixins.sessions.time.time", lambda: 6000)
    with pytest.raises(Exception, match="injected failure"):
        await session_db.save_chat_session("adapter:dm:user", title="New", content=[[{"content": "new"}]])
    assert await session_db.list_chat_sessions() == original
