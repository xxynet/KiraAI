import asyncio
import base64
import sqlite3
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from core.adapter.adapter_info import AdapterInfo
from core.adapter.adapter_registry import AdapterManager
from core.adapter.base import BaseAdapter
from core.adapter.builtin.webchat.im import WebChatIMCapability
from core.adapter.builtin.webchat.webchat import WebChatAdapter
from core.adapter.context import AdapterContext
from core.chat.message_elements import Image, Text
from core.chat.message_utils import MessageChain
from core.chat.session import Session
from core.event_bus import EventBus
from core.webchat.service import WebChatService
from core.webchat.store import WebChatStore
from tests.im_workflow_helpers import make_message_router, make_session_manager
from tests.adapter.test_im_workflow import processor
from webui.routes.auth import require_auth
from webui.routes.webchat import WebChatRoutes

PROFILE = {"nickname": "Alice", "peer_nickname": "KiraAI", "description": "A quiet evening"}


class Sessions:
    async def initialize(self):
        pass

    def __init__(self):
        self.memory = None
        self.description = None

    async def update_session(self, sid, title, description):
        self.description = description


def make_adapter(store):
    return WebChatAdapter(AdapterContext(
        AdapterInfo(True, "builtin-webchat", WebChatAdapter.NAME, "webchat"), asyncio.Queue()), store)


@pytest.fixture
async def store(tmp_path):
    result = WebChatStore(tmp_path / "webchat")
    await result.initialize()
    return result


@pytest.mark.anyio
@pytest.mark.parametrize("session_type, recipient, allowed", [
    ("dm", "admin", True),
    ("dm", "someone_else", False),
    ("gm", "admin", False),
    ("gm", "someone_else", False),
])
async def test_cross_session_webchat_only_allows_admin_direct_messages(session_type, recipient, allowed):
    from core.plugin.builtin_plugins.session_tools.main import SessionPlugin

    adapter = make_adapter(None)
    ctx = SimpleNamespace(
        adapter_mgr=SimpleNamespace(get_adapter=lambda name: adapter),
        publish_notice=AsyncMock(),
    )
    ctx.session_mgr = make_session_manager()
    ctx.message_router = make_message_router(ctx.adapter_mgr)
    target = f"webchat:{session_type}:{recipient}"
    result = await SessionPlugin(ctx, {}).session_send(SimpleNamespace(sid="qq:gm:123"), target, "Send a test message")
    if allowed:
        assert result == "message sent"
        ctx.publish_notice.assert_awaited_once()
        assert ctx.publish_notice.await_args.args[0].sid == adapter.SID
    else:
        assert result == "Permission denied: target session is not allowed by adapter webchat"
        ctx.publish_notice.assert_not_awaited()


@pytest.mark.anyio
async def test_cross_session_notice_generates_and_delivers_webchat_reply(store, processor, monkeypatch):
    from core.chat.message_utils import KiraMessageBatchEvent
    from core.plugin.builtin_plugins.chat.main import DefaultChatPlugin
    from core.plugin.builtin_plugins.session_tools.main import SessionPlugin
    from core.plugin.handlers import EventType, event_handler_reg
    from core.plugin.plugin_context import PluginContext
    from core.workflow.src.im.message_delivery import MessageDeliveryService

    adapter = make_adapter(store)
    await store.set_setting("profile", PROFILE)
    bus = EventBus(SimpleNamespace(set_stats=Mock()), adapter.ctx.event_queue)
    instance, model = processor
    workflow = instance.im_workflow
    services = workflow.ctx
    services.event_bus = bus
    services.message_delivery.adapter_mgr = SimpleNamespace(get_adapter=lambda name: adapter)
    services.message_delivery.message_history = None
    services.message_delivery.send_message_chain = MessageDeliveryService.send_message_chain.__get__(services.message_delivery)
    ctx = object.__new__(PluginContext)
    ctx.adapter_mgr = services.message_delivery.adapter_mgr
    ctx.event_bus = bus
    ctx.session_mgr = make_session_manager()
    ctx.message_router = make_message_router(ctx.adapter_mgr, services.message_delivery)
    chat_plugin = DefaultChatPlugin(SimpleNamespace(
        config={"bot_config": {"bot": {"max_buffer_messages": 1}}},
        get_buffer=services.message_buffer.get_buffer,
    ), {})
    monkeypatch.setattr(event_handler_reg, "get_handlers", lambda event_type: (
        [SimpleNamespace(exec_handler=chat_plugin.handle_msg)] if event_type == EventType.ON_IM_MESSAGE else []
    ))
    source = SimpleNamespace(sid="qq:gm:123")
    description = "Send a cross-session test message to the admin."
    assert await SessionPlugin(ctx, {}).session_send(source, adapter.SID, description) == "message sent"
    notice = adapter.ctx.event_queue.get_nowait()
    assert notice.session.sid == adapter.SID and notice.is_notice
    handoff = notice.message.extra["session_handoff"]
    assert source.sid in notice.message.chain[0].text and description in notice.message.chain[0].text
    await services.message_router.handle_event(notice)
    batch = adapter.ctx.event_queue.get_nowait()
    assert isinstance(batch, KiraMessageBatchEvent) and batch.sid == adapter.SID
    assert batch.messages[0].extra["session_handoff"] is handoff
    await services.message_router.handle_event(batch)
    model.chat.assert_awaited_once()
    rows = (await store.list_messages())["messages"]
    assert len(rows) == 1 and rows[0]["direction"] == "outgoing"
    assert rows[0]["chain"] == [{"type": "text", "text": "reply"}]
    assert adapter.ctx.event_queue.empty()


@pytest.mark.anyio
async def test_store_restart_preserves_profile_and_sent_messages(store):
    await store.set_setting("profile", PROFILE)
    request_id = str(uuid.uuid4())
    await store.accept(request_id, "hello", "Alice")
    second = WebChatStore(store.root)
    await second.initialize()
    assert await second.get_setting("profile") == PROFILE
    assert await second.latest_request() == {"id": request_id, "status": "sent"}
    page = await second.list_messages()
    assert page["messages"][0]["chain"] == [{"type": "text", "text": "hello"}]
    duplicate, created = await second.accept(request_id, "hello", "Alice")
    assert not created and duplicate["status"] == "sent"
    with pytest.raises(ValueError, match="request_conflict"):
        await second.accept(request_id, "changed", "Alice")


@pytest.mark.anyio
async def test_initialize_drops_legacy_requests_table(tmp_path):
    marker = "legacy-request-text-" + "s" * 64
    root = tmp_path / "webchat"
    root.mkdir()
    with sqlite3.connect(root / "webchat.db") as db:
        db.executescript("""
            CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE messages (
                seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE NOT NULL, body TEXT NOT NULL);
            CREATE TABLE requests (
                seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE NOT NULL,
                text TEXT NOT NULL, status TEXT NOT NULL);
        """)
        db.execute("INSERT INTO settings VALUES ('profile', '{\"nickname\": \"Alice\"}')")
        db.execute("INSERT INTO messages (id, body) VALUES ('kept', '{\"id\": \"kept\", \"chain\": []}')")
        db.execute("INSERT INTO requests (id, text, status) VALUES ('legacy', ?, 'sent')", (marker,))
    store = WebChatStore(root)
    await store.initialize()
    with sqlite3.connect(store.path) as db:
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert "requests" not in tables
    assert marker.encode() not in store.path.read_bytes()
    assert await store.get_setting("profile") == {"nickname": "Alice"}
    assert await store.get_message("kept") is not None
    assert await store.latest_request() is None


@pytest.mark.anyio
async def test_request_dedup_uses_persisted_messages(store):
    ids = [str(uuid.uuid4()) for _ in range(3)]
    for request_id in ids:
        await store.accept(request_id, "hello", "Alice")
    assert (await store.latest_request())["id"] == ids[-1]
    duplicate, created = await store.accept(ids[0], "hello", "Alice")
    assert not created and duplicate["status"] == "sent"
    assert (await store.latest_request())["id"] == ids[-1]
    with pytest.raises(ValueError, match="request_conflict"):
        await store.accept(ids[0], "changed", "Alice")


@pytest.mark.anyio
async def test_restart_dedup_compares_quoted_chain(store):
    chain = [
        {"type": "reply", "message_id": "origin", "chain": [{"type": "text", "text": "quoted"}]},
        {"type": "text", "text": "reply body"},
    ]
    request_id = str(uuid.uuid4())
    await store.accept(request_id, "reply body", "Alice", chain)
    restarted = WebChatStore(store.root)
    await restarted.initialize()
    duplicate, created = await restarted.accept(request_id, "reply body", "Alice", chain)
    assert not created and duplicate["status"] == "sent"
    changed_quote = [
        {"type": "reply", "message_id": "origin", "chain": [{"type": "text", "text": "different quote"}]},
        {"type": "text", "text": "reply body"},
    ]
    with pytest.raises(ValueError, match="request_conflict"):
        await restarted.accept(request_id, "reply body", "Alice", changed_quote)


@pytest.mark.anyio
async def test_delete_after_restart_blocks_replay(store):
    request_id = str(uuid.uuid4())
    await store.accept(request_id, "hello", "Alice")
    restarted = WebChatStore(store.root)
    await restarted.initialize()
    await restarted.delete_message(request_id)
    with pytest.raises(ValueError, match="request_conflict"):
        await restarted.accept(request_id, "hello", "Alice")


@pytest.mark.anyio
async def test_deleted_request_tombstone_expires_with_eviction(store, monkeypatch):
    import core.webchat.store as store_module

    monkeypatch.setattr(store_module, "MAX_DELETED_REQUESTS", 1)
    deleted, newer = str(uuid.uuid4()), str(uuid.uuid4())
    await store.accept(deleted, "deleted", "Alice")
    await store.delete_message(deleted)
    assert await store.latest_request() is None
    with pytest.raises(ValueError, match="request_conflict"):
        await store.get_request(deleted, "deleted")
    await store.accept(newer, "kept", "Alice")
    assert (await store.latest_request())["id"] == newer
    # New sends do not evict deleted IDs; only subsequent deletions do.
    with pytest.raises(ValueError, match="request_conflict"):
        await store.get_request(deleted, "deleted")
    await store.delete_message(newer)
    assert len(store._deleted_requests) == 1
    assert await store.get_request(deleted, "deleted") is None
    replayed, created = await store.accept(deleted, "deleted", "Alice")
    assert created and await store.get_message(deleted) is not None


@pytest.mark.anyio
async def test_restart_after_delete_loses_tombstone(store):
    request_id = str(uuid.uuid4())
    await store.accept(request_id, "hello", "Alice")
    await store.delete_message(request_id)
    restarted = WebChatStore(store.root)
    await restarted.initialize()
    replayed, created = await restarted.accept(request_id, "hello", "Alice")
    assert created and await restarted.get_message(request_id) is not None


@pytest.mark.anyio
async def test_failed_dispatch_status_survives_restart(store, monkeypatch):
    await store.set_setting("profile", PROFILE)
    service = WebChatService(make_adapter(store), Sessions())
    capability = service.adapter.get_capability(WebChatIMCapability)
    monkeypatch.setattr(capability, "receive_message", Mock(side_effect=RuntimeError("dispatch failed")))
    request_id = str(uuid.uuid4())
    with pytest.raises(ValueError, match="unavailable"):
        await service.submit(request_id, "hello")
    restarted = WebChatStore(store.root)
    await restarted.initialize()
    second = WebChatService(make_adapter(restarted), Sessions())
    expected = {"id": request_id, "status": "failed"}
    assert await restarted.latest_request() == expected
    assert await second.submit(request_id, "hello") == expected
    assert await restarted.accept(request_id, "hello", "Alice") == (expected, False)
    assert second.adapter.ctx.event_queue.empty()


@pytest.mark.anyio
async def test_latest_request_ignores_replies_and_tracks_deletion(store):
    older, newer = str(uuid.uuid4()), str(uuid.uuid4())
    await store.accept(older, "first", "Alice")
    await store.accept(newer, "second", "Alice")
    await store.finish(newer, "failed")
    await store.append_reply(MessageChain([Text("reply")]), "KiraAI")
    assert await store.latest_request() == {"id": newer, "status": "failed"}
    await store.delete_message(newer)
    await store.finish(newer, "sent")
    assert await store.latest_request() == {"id": older, "status": "sent"}
    assert await store.get_message(newer) is None
    await store.clear_messages()
    assert await store.latest_request() is None
    assert not store._deleted_requests


@pytest.mark.anyio
@pytest.mark.parametrize("legacy_requests", [False, True])
async def test_migration_preserves_request_status_and_is_repeatable(tmp_path, legacy_requests):
    store = WebChatStore(tmp_path / "webchat")
    store.root.mkdir()
    with sqlite3.connect(store.path) as db:
        db.execute("CREATE TABLE messages (seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE, body TEXT)")
        db.execute(
            "INSERT INTO messages (id, body) VALUES ('incoming', ?)",
            ('{"id":"incoming","direction":"incoming","chain":[{"type":"text","text":"hello"}]}',),
        )
        db.execute(
            "INSERT INTO messages (id, body) VALUES ('outgoing', ?)",
            ('{"id":"outgoing","direction":"outgoing","chain":[]}',),
        )
        if legacy_requests:
            db.execute("CREATE TABLE requests (id TEXT PRIMARY KEY, text TEXT, status TEXT)")
            db.execute("INSERT INTO requests VALUES ('incoming', 'hello', 'failed')")
    for _ in range(2):
        await store.initialize()
        expected = {"id": "incoming", "status": "failed" if legacy_requests else "sent"}
        assert await store.latest_request() == expected
        assert await store.get_request("incoming", "hello") == expected
        assert await store.accept("incoming", "hello", "Alice") == (expected, False)
        with pytest.raises(ValueError, match="request_conflict"):
            await store.get_request("outgoing", "", [])


@pytest.mark.anyio
async def test_concurrent_retries_only_create_one_message(store):
    request_id = str(uuid.uuid4())
    results = await asyncio.gather(*(store.accept(request_id, "hello", "Alice") for _ in range(5)))
    assert sum(created for _, created in results) == 1
    assert len((await store.list_messages())["messages"]) == 1


@pytest.mark.anyio
async def test_concurrent_submissions_are_all_accepted_and_paginated(store):
    results = await asyncio.gather(*(store.accept(str(uuid.uuid4()), "hello", "Alice") for _ in range(5)), return_exceptions=True)
    assert all(result[0]["status"] == "sent" and result[1] for result in results)
    for index in range(5):
        await store.append_reply(MessageChain([Text(str(index))]), "KiraAI")
    page = await store.list_messages(limit=2)
    assert page["has_more"] and [m["seq"] for m in page["messages"]] == [9, 10]
    older = await store.list_messages(before=5, limit=2)
    assert [m["seq"] for m in older["messages"]] == [3, 4]
    newer = await store.list_messages(after=2, limit=2)
    assert newer["has_more"] and [m["seq"] for m in newer["messages"]] == [3, 4]


@pytest.mark.anyio
async def test_builtin_is_singleton_and_absent_from_catalog(store, monkeypatch):
    monkeypatch.setattr(AdapterManager, "scan_adapters", lambda *args: None)
    manager = AdapterManager({}, asyncio.Queue())
    adapter = make_adapter(store)
    before = manager.get_adapter_types()
    await manager.register_builtin_adapter(adapter)
    try:
        assert manager.get_adapter(WebChatAdapter.NAME) is adapter
        assert manager.get_adapter_types() == before
        assert manager.get_adapters_info() == []
        assert not manager._check_name_unique(WebChatAdapter.NAME)
        with pytest.raises(ValueError, match="already in use"):
            await manager.register_builtin_adapter(make_adapter(store))
        with pytest.raises(ValueError, match="application-owned"):
            await manager.register_adapter(adapter.info)
    finally:
        await manager.stop_adapters()
    assert not manager.get_adapters()
    assert not manager._adapter_tasks


@pytest.mark.anyio
async def test_routes_require_auth_validate_input_and_gate_setup(store):
    service = WebChatService(make_adapter(store), Sessions())
    app = FastAPI()
    WebChatRoutes(app, SimpleNamespace(webchat=service)).register()
    async with AsyncClient(transport=ASGITransport(app), base_url="http://test") as client:
        for method, path in [("GET", ""), ("PUT", "/profile"), ("PUT", "/config"), ("GET", "/messages"), ("POST", "/messages"), ("GET", "/messages/id/media?element_path=0")]:
            assert (await client.request(method, "/api/webchat" + path, json=PROFILE)).status_code == 401
        app.dependency_overrides[require_auth] = lambda: "admin"
        assert (await client.get("/api/webchat")).json()["profile"] is None
        payload = {"request_id": str(uuid.uuid4()), "text": "hello"}
        assert (await client.post("/api/webchat/messages", json=payload)).json()["detail"] == "setup_required"
        assert (await client.put("/api/webchat/profile", json={**PROFILE, "nickname": "  "})).status_code == 422
        assert (await client.put("/api/webchat/profile", json=PROFILE)).status_code == 200
        assert (await client.post("/api/webchat/messages", json=payload)).json()["status"] == "sent"
        assert (await client.post("/api/webchat/messages", json={**payload, "text": " "})).status_code == 422
        assert (await client.get("/api/webchat/messages?after=-1")).status_code == 422
        assert (await client.get("/api/webchat/messages?after=1&before=2")).status_code == 400
    assert len((await store.list_messages())["messages"]) == 1


@pytest.mark.anyio
async def test_media_has_independent_copy_and_cannot_read_arbitrary_paths(store, tmp_path):
    content = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jT1sAAAAASUVORK5CYII=")
    source = tmp_path / "original.png"
    source.write_bytes(content)
    message_id = await store.append_reply(MessageChain([Image(str(source))]), "KiraAI")
    source.unlink()
    app = FastAPI()
    app.dependency_overrides[require_auth] = lambda: "admin"
    WebChatRoutes(app, SimpleNamespace(webchat=SimpleNamespace(store=store))).register()
    async with AsyncClient(transport=ASGITransport(app), base_url="http://test") as client:
        response = await client.get(f"/api/webchat/messages/{message_id}/media?element_path=0")
        assert response.status_code == 200 and response.content == content
        assert response.headers["content-type"] == "image/png"
        assert (await client.get(f"/api/webchat/messages/{message_id}/media?element_path=../0")).status_code == 400
        assert (await client.get("/api/webchat/messages/unknown/media?element_path=0")).status_code == 404

@pytest.mark.anyio
async def test_proactive_delivery_snapshots_loaded_and_updated_profile(store):
    from core.chat.message_elements import Text
    from core.chat.message_utils import MessageChain
    from core.workflow.src.im.message_delivery import MessageDeliveryService

    await store.set_setting("profile", PROFILE)
    adapter = make_adapter(store)
    service = WebChatService(adapter, Sessions())
    await service.initialize()
    history = AsyncMock()
    delivery = MessageDeliveryService(
        Mock(), SimpleNamespace(get_adapter=lambda _: adapter), None, history,
    )
    chain = MessageChain([Text("hello")])
    assert (await delivery.send_message_chain(adapter.SID, chain)).ok
    await service.save_profile({**PROFILE, "peer_nickname": "Renamed"})
    assert (await delivery.send_message_chain(adapter.SID, chain)).ok
    calls = history.record_outgoing.await_args_list
    assert [call.kwargs["sender_name"] for call in calls] == ["KiraAI", "Renamed"]
    assert all(call.kwargs["self_id"] == "webchat" for call in calls)


@pytest.mark.anyio
async def test_greeting_reminder_only_reaches_current_main_request(store, monkeypatch):
    from importlib import import_module

    from core.agent.tool import ToolSet
    from core.chat.message_utils import KiraMessageBatchEvent
    from core.plugin.handlers import event_handler_reg
    from core.prompt_manager import Prompt
    from core.provider import LLMRequest
    from core.tag import TagSet
    from core.workflow.src.im.stages.assemble import AssembleRequestStage

    adapter = make_adapter(store)
    service = WebChatService(adapter, Sessions())
    await service.save_profile(PROFILE)
    app = FastAPI()
    WebChatRoutes(app, SimpleNamespace(webchat=service)).register()
    app.dependency_overrides[require_auth] = lambda: "admin"
    payload = {"request_id": str(uuid.uuid4()), "text": "新年快乐！", "effect": "spring_fireworks"}
    async with AsyncClient(transport=ASGITransport(app), base_url="http://test") as client:
        path = "/api/webchat/messages"
        invalid = await client.post(path, json={**payload, "effect": "custom prompt"})
        assert invalid.status_code == 422
        for _ in range(2):
            assert (await client.post(path, json=payload)).json()["status"] == "sent"
    await service.submit(str(uuid.uuid4()), "下一条")
    first = adapter.ctx.event_queue.get_nowait()
    second = adapter.ctx.event_queue.get_nowait()
    assert adapter.ctx.event_queue.empty()
    assert first.message.extra == {"webchat_effect": "spring_fireworks"}
    assert second.message.extra is None
    saved = await store.get_message(payload["request_id"])
    assert saved["chain"] == [{"type": "text", "text": payload["text"]}]

    batch = KiraMessageBatchEvent(
        supported_elements=["text"], timestamp=first.timestamp, session=first.session,
        adapter=first.adapter, messages=[first.message, second.message],
    )
    for message in batch.messages:
        message.message_str = message.chain[0].text
    plugin_type = import_module("core.plugin.builtin_plugins.kira-ai.main").DefaultPlugin
    plugin = plugin_type(SimpleNamespace(get_timezone=lambda: None), {})
    handler = SimpleNamespace(exec_handler=plugin.on_llm_req)
    monkeypatch.setattr(event_handler_reg, "get_handlers", lambda event_type: [handler])
    request = LLMRequest(tool_set=ToolSet(), user_prompt=[
        Prompt(m.message_str, name="message", source="system") for m in batch.messages
    ])
    services = SimpleNamespace(
        config=SimpleNamespace(get_config=lambda key, default: default), message_history=None,
    )
    ctx = SimpleNamespace(
        services=services, event=batch, sid=batch.sid, request=request, tag_set=TagSet(),
        image_mode="vlm_description", incoming_record_ids={}, new_messages=[],
    )
    assert await AssembleRequestStage().run(ctx)
    content = request.messages[-1].content
    assert content.index("新年快乐！") < content.index("<system_reminder>") < content.index("下一条")
    assert content.count("此时页面上正绽放着绚丽的烟花。") == 1
    assert "新年快乐！" in ctx.new_messages[0].content
    assert "system_reminder" not in ctx.new_messages[0].content


@pytest.mark.anyio
async def test_service_publishes_once_without_reply_lock_or_model_gate(store):
    adapter = make_adapter(store)
    service = WebChatService(adapter, Sessions())
    await service.save_profile(PROFILE)
    request_id = str(uuid.uuid4())
    await service.submit(request_id, "hello")
    await service.submit(request_id, "hello")
    await service.submit(str(uuid.uuid4()), "another message")
    first = adapter.ctx.event_queue.get_nowait()
    second = adapter.ctx.event_queue.get_nowait()
    assert adapter.ctx.event_queue.empty()
    assert first.session.sid == "webchat:dm:admin"
    assert first.message.sender.nickname == "Alice"
    assert first.message.bot.user_id == "webchat"
    assert first.message.bot.nickname == "KiraAI"
    assert first.process_strategy == "discard" and not first._is_forced
    assert second.message.chain[0].text == "another message"
    assert first.buffer() and first.discard() and first.trigger()
    await service.save_profile({**PROFILE, "description": "Updated"})
    await service.stop()
    with pytest.raises(ValueError, match="unavailable"):
        await service.submit(str(uuid.uuid4()), "closed")


@pytest.mark.anyio
@pytest.mark.parametrize("description", ["", "A quiet evening"])
async def test_profile_keeps_description_verbatim_and_context_in_session_manager(store, description):
    profile = {**PROFILE, "description": description}
    await store.set_setting("profile", profile)
    sessions = Sessions()
    sessions.memory = [[{"role": "user", "content": "session context"}]]
    sessions.get_session = AsyncMock(side_effect=AssertionError("WebChat must not read context"))
    sessions.update_session = AsyncMock(wraps=sessions.update_session)
    service = WebChatService(make_adapter(store), sessions)
    await service.initialize()
    assert sessions.description == description
    await service.save_profile(profile)
    await service.submit(str(uuid.uuid4()), "hello")
    assert sessions.description == description
    assert await store.get_setting("memory") is None
    sessions.memory = []
    await service.stop()
    restarted = WebChatService(make_adapter(store), sessions)
    await restarted.initialize()
    assert sessions.memory == []
    assert await store.get_setting("memory") is None
    sessions.get_session.assert_not_awaited()
    assert all("content" not in call.kwargs for call in sessions.update_session.call_args_list)

@pytest.mark.anyio
async def test_normal_event_bus_buffers_batches_counts_and_delivers_webchat(store, processor, monkeypatch):
    from core.chat.message_utils import KiraMessageBatchEvent, KiraMessageEvent
    from core.plugin.builtin_plugins.chat.main import DefaultChatPlugin
    from core.plugin.handlers import EventType, event_handler_reg
    from core.provider import LLMResponse
    from core.workflow.src.im.batching import publish_buffered_messages
    from core.workflow.src.im.message_delivery import MessageDeliveryService

    adapter = make_adapter(store)
    telemetry = SimpleNamespace(add_telemetry_message=AsyncMock())
    bus = EventBus(SimpleNamespace(set_stats=Mock()), adapter.ctx.event_queue, db=telemetry)
    instance, model = processor
    workflow = instance.im_workflow
    services = workflow.ctx
    services.event_bus = bus
    services.session_manager.get_session = AsyncMock(side_effect=lambda sid, *, ensure_session=False, include_content=True: Session(*sid.split(":", 2), session_description="Description", internal_id="sess_test"))
    services.session_manager.update_session = AsyncMock()
    services.message_delivery.adapter_mgr = SimpleNamespace(get_adapter=lambda name: adapter)
    services.message_delivery.message_history = None
    services.message_delivery.send_message_chain = MessageDeliveryService.send_message_chain.__get__(services.message_delivery)
    plugin = DefaultChatPlugin(SimpleNamespace(
        config={"bot_config": {"bot": {"max_message_interval": 3600, "max_buffer_messages": 2}}},
        get_buffer=services.message_buffer.get_buffer,
        flush_session_messages=lambda sid: publish_buffered_messages(services.message_buffer, bus, sid),
    ), {})
    monkeypatch.setattr(event_handler_reg, "get_handlers", lambda event_type: [SimpleNamespace(exec_handler=plugin.handle_msg)] if event_type == EventType.ON_IM_MESSAGE else [])
    received = asyncio.Event()
    started = asyncio.Event()
    release = asyncio.Event()
    completed = asyncio.Event()
    received_events = []

    async def receive(event):
        await services.message_router.handle_event(event)
        received_events.append(event)
        received.set()

    async def process_batch(event):
        await services.message_router.handle_event(event)
        completed.set()

    async def chat(request):
        started.set()
        await release.wait()
        return LLMResponse("<msg><text>reply</text></msg>")

    model.chat.side_effect = chat
    bus.subscribe(KiraMessageEvent, receive)
    bus.subscribe(KiraMessageBatchEvent, process_batch)
    service = WebChatService(adapter, services.session_manager)
    await service.initialize()
    await service.save_profile(PROFILE)
    dispatcher = asyncio.create_task(bus.dispatch())
    try:
        await service.submit(str(uuid.uuid4()), "first")
        await asyncio.wait_for(received.wait(), 2)
        assert services.message_buffer.get_buffer(adapter.SID).get_length() == 1
        model.chat.assert_not_awaited()
        received.clear()
        await service.submit(str(uuid.uuid4()), "second")
        await asyncio.wait_for(started.wait(), 2)
        received.clear()
        await service.submit(str(uuid.uuid4()), "third while replying")
        await asyncio.wait_for(received.wait(), 2)
        assert services.message_buffer.get_buffer(adapter.SID).get_length() == 1
        assert bus.total_messages_stats["total_messages"] == 3
        assert telemetry.add_telemetry_message.await_count == 3
        assert all(call.args[1] == "webchat" for call in telemetry.add_telemetry_message.await_args_list)
        release.set()
        await asyncio.wait_for(completed.wait(), 2)
        model.chat.assert_awaited_once()
        rows = (await store.list_messages())["messages"]
        assert len(rows) == 4 and rows[-1]["direction"] == "outgoing"
        assert all(not event._is_forced for event in received_events)
    finally:
        release.set()
        await plugin.terminate()
        await service.stop()
        await bus.stop()
        dispatcher.cancel()
        await asyncio.gather(dispatcher, return_exceptions=True)

@pytest.mark.anyio
@pytest.mark.parametrize("action", ["discard", "stop"])
async def test_plugin_can_suppress_webchat_reply(store, processor, monkeypatch, action):
    from core.chat.message_utils import KiraMessageEvent
    from core.plugin.handlers import EventType, event_handler_reg

    adapter = make_adapter(store)
    bus = EventBus(SimpleNamespace(set_stats=Mock()), adapter.ctx.event_queue)
    instance, model = processor
    workflow = instance.im_workflow
    workflow.ctx.event_bus = bus
    workflow.ctx.session_manager.get_session = AsyncMock(side_effect=lambda sid, *, ensure_session=False, include_content=True: Session(*sid.split(":", 2), session_description="Description", internal_id="sess_test"))

    async def suppress(event):
        getattr(event, action)()

    monkeypatch.setattr(event_handler_reg, "get_handlers", lambda event_type: [SimpleNamespace(exec_handler=suppress)] if event_type == EventType.ON_IM_MESSAGE else [])
    bus.subscribe(KiraMessageEvent, workflow.ctx.message_router.handle_event)
    service = WebChatService(adapter, Sessions())
    await service.save_profile(PROFILE)
    await service.submit(str(uuid.uuid4()), "hello")
    await bus._process_event(adapter.ctx.event_queue.get_nowait())
    assert adapter.ctx.event_queue.empty()
    model.chat.assert_not_awaited()
    assert (await store.latest_request())["status"] == "sent"
    await service.submit(str(uuid.uuid4()), "still allowed")
    assert adapter.ctx.event_queue.qsize() == 1
    await service.stop()


@pytest.mark.anyio
async def test_upload_archives_media_and_publishes_once_through_normal_adapter(store):
    from core.chat.message_elements import File

    adapter = make_adapter(store)
    service = WebChatService(adapter, Sessions())
    await service.save_profile(PROFILE)
    app = FastAPI()
    WebChatRoutes(app, SimpleNamespace(webchat=service)).register()
    request_id = str(uuid.uuid4())
    png = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jT1sAAAAASUVORK5CYII=")
    data = {"request_id": request_id, "text": "过年好", "kinds": ["image", "file"], "effect": "spring_fireworks"}
    uploads = [("files", ("photo.png", png, "image/png")), ("files", ("../hello.txt", b"hello", "text/plain"))]
    async with AsyncClient(transport=ASGITransport(app), base_url="http://test") as client:
        assert (await client.post("/api/webchat/messages/upload", data=data, files=uploads)).status_code == 401
        app.dependency_overrides[require_auth] = lambda: "admin"
        first = await client.post("/api/webchat/messages/upload", data=data, files=uploads)
        assert first.status_code == 200, first.text
        assert first.json()["status"] == "sent"
        repeated = await client.post("/api/webchat/messages/upload", data=data, files=uploads)
        assert repeated.json() == first.json()
        different = [uploads[0], ("files", ("hello.txt", b"changed", "text/plain"))]
        assert (await client.post("/api/webchat/messages/upload", data=data, files=different)).status_code == 409
        assert (await client.post("/api/webchat/messages", json={"request_id": request_id, "text": data["text"]})).status_code == 409
        for index, content in [(1, png), (2, b"hello")]:
            download = await client.get(f"/api/webchat/messages/{request_id}/media?element_path={index}")
            assert download.status_code == 200 and download.content == content
        image_only = await client.post("/api/webchat/messages/upload", data={"request_id": str(uuid.uuid4()), "kinds": "image"}, files=[uploads[0]])
        assert image_only.status_code == 200, image_only.text
    event = adapter.ctx.event_queue.get_nowait()
    assert not event._is_forced and event.process_strategy == "discard"
    assert [type(element) for element in event.message.chain] == [Text, Image, File]
    assert event.message.extra == {"webchat_effect": "spring_fireworks"}
    assert event.message.chain[2].name == "hello.txt"
    for element, content in [(event.message.chain[1], png), (event.message.chain[2], b"hello")]:
        assert element.file_type == "data_url"
        assert base64.b64decode(await element.to_base64()) == content
        assert element.size == len(content)
    assert [type(element) for element in adapter.ctx.event_queue.get_nowait().message.chain] == [Image]
    assert adapter.ctx.event_queue.empty()
    restarted = WebChatStore(store.root)
    await restarted.initialize()
    history = (await restarted.list_messages())["messages"]
    assert len(history) == 2
    assert [element["type"] for element in history[0]["chain"]] == ["text", "image", "file"]
    assert all(element["file_type"] == "archive" for element in history[0]["chain"][1:])


@pytest.mark.anyio
async def test_upload_validates_profile_attachment_type_count_and_total_size(store, monkeypatch):
    import webui.routes.webchat_media as routes

    adapter = make_adapter(store)
    service = WebChatService(adapter, Sessions())
    app = FastAPI()
    app.dependency_overrides[require_auth] = lambda: "admin"
    WebChatRoutes(app, SimpleNamespace(webchat=service)).register()
    data = {"request_id": str(uuid.uuid4()), "kinds": "file"}
    uploads = [("files", ("hello.txt", b"hello", "text/plain"))]
    async with AsyncClient(transport=ASGITransport(app), base_url="http://test") as client:
        response = await client.post("/api/webchat/messages/upload", data=data, files=uploads)
        assert response.status_code == 409 and response.json()["detail"] == "setup_required"
        await service.save_profile(PROFILE)
        invalid_image = await client.post("/api/webchat/messages/upload", data={**data, "kinds": "image"}, files=uploads)
        assert invalid_image.status_code == 400 and invalid_image.json()["detail"] == "invalid_image"
        assert (await client.post("/api/webchat/messages/upload", data={**data, "kinds": "other"}, files=uploads)).status_code == 422
        mismatch = await client.post("/api/webchat/messages/upload", data=data, files=uploads * 2)
        assert mismatch.status_code == 400 and mismatch.json()["detail"] == "attachment_count"
        too_many = await client.post("/api/webchat/messages/upload", data={**data, "kinds": ["file"] * 11}, files=uploads * 11)
        assert too_many.status_code == 400 and too_many.json()["detail"] == "attachment_count"
        monkeypatch.setattr(routes, "MAX_ATTACHMENT_BYTES", 8)
        oversized = await client.post("/api/webchat/messages/upload", data={**data, "kinds": ["file"] * 2}, files=uploads * 2)
        assert oversized.status_code == 413 and oversized.json()["detail"] == "attachments_too_large"
    assert adapter.ctx.event_queue.empty()
    assert not (await store.list_messages())["messages"]


@pytest.mark.anyio
async def test_failed_attachment_archive_does_not_publish_or_persist_message(store, monkeypatch):
    import core.webchat.service as service_module

    adapter = make_adapter(store)
    service = WebChatService(adapter, Sessions())
    await service.save_profile(PROFILE)
    monkeypatch.setattr(service_module, "serialize_message_chain", AsyncMock(return_value=[{"type": "image", "file_type": "unavailable"}]))
    with pytest.raises(ValueError, match="attachment_failed"):
        await service.submit(str(uuid.uuid4()), "", [Image("data:image/png;base64,aGVsbG8=")])
    assert adapter.ctx.event_queue.empty()
    assert not (await store.list_messages())["messages"]

@pytest.mark.anyio
@pytest.mark.parametrize("direction", ["incoming", "outgoing"])
async def test_webchat_persists_quote_content_when_sending(store, direction):
    import json

    import aiosqlite

    from core.adapter.builtin.webchat.im import WebChatIMCapability
    from core.chat.message_elements import Reply

    await store.set_setting("profile", PROFILE)
    if direction == "incoming":
        original_id = str(uuid.uuid4())
        await store.accept(original_id, "Original message", "Alice")
    else:
        original_id = await store.append_reply(MessageChain([Text("Original message")]), "KiraAI")
    adapter = make_adapter(store)
    result = await adapter.get_capability(WebChatIMCapability).send_direct_message(
        "admin", MessageChain([Reply(original_id), Text("Reply text")]),
    )
    restarted = WebChatStore(store.root)
    await restarted.initialize()
    page = await restarted.list_messages(limit=1)
    assert page["has_more"] and len(page["messages"]) == 1
    reply = page["messages"][0]
    assert reply["id"] == result.message_id
    assert reply["chain"][0]["chain"] == [{"type": "text", "text": "Original message"}]
    assert reply["chain"][1] == {"type": "text", "text": "Reply text"}
    assert (await restarted.get_message(result.message_id))["chain"] == reply["chain"]
    assert (await restarted.list_messages(after=1))["messages"][0]["chain"] == reply["chain"]
    async with aiosqlite.connect(store.path) as db:
        async with db.execute("SELECT body FROM messages WHERE id = ?", (result.message_id,)) as cursor:
            persisted = json.loads((await cursor.fetchone())[0])
    assert persisted["chain"] == reply["chain"]


@pytest.mark.anyio
async def test_quoted_images_are_available_through_existing_media_route(store, tmp_path):
    from core.chat.message_elements import Reply

    png = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jT1sAAAAASUVORK5CYII=")
    source = tmp_path / "quoted.png"
    source.write_bytes(png)
    original_id = await store.append_reply(MessageChain([Text("Picture"), Image(str(source))]), "KiraAI")
    reply_id = await store.append_reply(MessageChain([Reply(original_id), Text("See this")]), "KiraAI")
    source.unlink()
    app = FastAPI()
    app.dependency_overrides[require_auth] = lambda: "admin"
    WebChatRoutes(app, SimpleNamespace(webchat=SimpleNamespace(store=store))).register()
    async with AsyncClient(transport=ASGITransport(app), base_url="http://test") as client:
        messages = (await client.get("/api/webchat/messages?after=1")).json()["messages"]
        assert messages[0]["chain"][0]["chain"][1]["type"] == "image"
        response = await client.get(f"/api/webchat/messages/{reply_id}/media?element_path=0.1")
        assert response.status_code == 200 and response.content == png
        assert response.headers["content-type"] == "image/png"


@pytest.mark.anyio
async def test_new_quotes_preserve_supplied_content_and_limit_nested_snapshots(store):
    from core.chat.message_elements import Reply

    await store.accept("a", "", "Alice", [{"type": "reply", "message_id": "b"}, {"type": "text", "text": "A"}])
    await store.accept("b", "", "Alice", [{"type": "reply", "message_id": "a"}, {"type": "text", "text": "B"}])
    quote_id = await store.append_reply(MessageChain([
        Reply("a", "Supplied text"), Reply("a", chain=MessageChain([Text("Supplied chain")])),
        Reply("missing"), Reply("a"),
    ]), "KiraAI")
    quote = (await store.get_message(quote_id))["chain"]
    assert quote[0]["message_content"] == "Supplied text" and "chain" not in quote[0]
    assert quote[1]["chain"] == [{"type": "text", "text": "Supplied chain"}]
    assert quote[2]["message_id"] == "missing" and "chain" not in quote[2]
    assert quote[3]["chain"][1]["text"] == "A"
    assert quote[3]["chain"][0]["message_id"] == "b"
    assert "chain" not in quote[3]["chain"][0]
    previous = "a"
    for _ in range(5):
        previous = await store.append_reply(MessageChain([Reply(previous)]), "KiraAI")
    chain = (await store.get_message(previous))["chain"]
    for _ in range(3):
        chain = chain[0]["chain"]
    assert "chain" not in chain[0]


@pytest.mark.anyio
async def test_reading_id_only_quotes_does_not_fill_or_rewrite_them(store):
    await store.accept("original", "Original text", "Alice")
    stored_chain = [{"type": "reply", "message_id": "original"}, {"type": "text", "text": "Old reply"}]
    await store.accept("old-reply", "Old reply", "Alice", stored_chain)
    assert (await store.get_message("old-reply"))["chain"] == stored_chain
    assert (await store.list_messages(limit=1))["messages"][0]["chain"] == stored_chain


@pytest.mark.anyio
async def test_delete_history_removes_only_webchat_messages_and_media(store, tmp_path):
    sessions = Sessions()
    sessions.memory = [[{"role": "user", "content": "Keep context"}]]
    service = WebChatService(make_adapter(store), sessions)
    await service.save_profile(PROFILE)
    await service.submit(str(uuid.uuid4()), "Incoming")
    source = tmp_path / "source.png"
    source.write_bytes(base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jT1sAAAAASUVORK5CYII="))
    reply_id = await store.append_reply(MessageChain([Image(str(source))]), "KiraAI")
    old_seq = (await store.list_messages())["messages"][-1]["seq"]
    assert any(store.media_dir.iterdir())
    app = FastAPI()
    WebChatRoutes(app, SimpleNamespace(webchat=service)).register()
    async with AsyncClient(transport=ASGITransport(app), base_url="http://test") as client:
        assert (await client.delete("/api/webchat/messages")).status_code == 401
        assert (await store.list_messages())["messages"]
        app.dependency_overrides[require_auth] = lambda: "admin"
        assert (await client.delete("/api/webchat/messages")).status_code == 200
        assert (await client.get("/api/webchat/messages")).json() == {"messages": [], "has_more": False}
        assert (await client.get(f"/api/webchat/messages/{reply_id}/media?element_path=0")).status_code == 404
        assert (await client.delete("/api/webchat/messages")).status_code == 200
    assert not store.media_dir.exists()
    assert source.is_file()
    assert sessions.memory == [[{"role": "user", "content": "Keep context"}]]
    assert sessions.description == PROFILE["description"]
    restarted = WebChatStore(store.root)
    await restarted.initialize()
    assert await restarted.get_setting("profile") == PROFILE
    assert await restarted.latest_request() is None
    assert (await restarted.list_messages())["messages"] == []
    await service.submit(str(uuid.uuid4()), "New message")
    await store.append_reply(MessageChain([Image(str(source))]), "KiraAI")
    new_messages = (await restarted.list_messages(after=old_seq))["messages"]
    assert len(new_messages) == 2
    assert (store.media_dir / new_messages[-1]["chain"][0]["file"]).is_file()


@pytest.mark.anyio
async def test_delete_history_waits_for_reply_media_to_be_persisted(store, monkeypatch):
    import core.webchat.store as store_module

    entered = asyncio.Event()
    release = asyncio.Event()
    serialize = store_module.serialize_message_chain

    async def delayed_serialize(*args, **kwargs):
        result = await serialize(*args, **kwargs)
        entered.set()
        await release.wait()
        return result

    monkeypatch.setattr(store_module, "serialize_message_chain", delayed_serialize)
    reply = asyncio.create_task(store.append_reply(MessageChain([Image("data:image/png;base64,aGVsbG8=")]), "KiraAI"))
    deletion = None
    try:
        await asyncio.wait_for(entered.wait(), 2)
        deletion = asyncio.create_task(store.clear_messages())
        await asyncio.sleep(0)
        assert not deletion.done()
        release.set()
        await asyncio.wait_for(asyncio.gather(reply, deletion), 2)
        assert (await store.list_messages())["messages"] == []
        assert not store.media_dir.exists()
    finally:
        release.set()
        await asyncio.gather(reply, *([deletion] if deletion else []), return_exceptions=True)


@pytest.mark.anyio
async def test_delete_history_reports_media_failure_without_removing_messages(store, monkeypatch):
    import core.webchat.store as store_module

    service = WebChatService(make_adapter(store), Sessions())
    await service.save_profile(PROFILE)
    await service.submit(str(uuid.uuid4()), "Keep if deletion fails")
    store.media_dir.mkdir()
    monkeypatch.setattr(store_module.shutil, "rmtree", Mock(side_effect=PermissionError("locked")))
    app = FastAPI()
    app.dependency_overrides[require_auth] = lambda: "admin"
    WebChatRoutes(app, SimpleNamespace(webchat=service)).register()
    async with AsyncClient(transport=ASGITransport(app), base_url="http://test") as client:
        response = await client.delete("/api/webchat/messages")
        assert response.status_code == 500 and response.json()["detail"] == "delete_failed"
    assert len((await store.list_messages())["messages"]) == 1
    assert await store.latest_request() is not None


@pytest.mark.anyio
@pytest.mark.parametrize("clear_before_processing", [False, True])
async def test_uploaded_file_is_readable_through_normal_pipeline_after_history_deletion(
    store, tmp_path, monkeypatch, clear_before_processing,
):
    from pathlib import Path

    from core.plugin.builtin_plugins.agent.main import AgentPlugin
    from core.utils import path_utils
    from core.workflow.src.im.message_formatter import MessageFormatter

    data_root = tmp_path / "data"
    monkeypatch.setattr(path_utils, "_data_dir", data_root)
    adapter = make_adapter(store)
    service = WebChatService(adapter, Sessions())
    await service.save_profile(PROFILE)
    app = FastAPI()
    app.dependency_overrides[require_auth] = lambda: "admin"
    WebChatRoutes(app, SimpleNamespace(webchat=service)).register()
    content = "A file sent through WebChat."
    request_id = str(uuid.uuid4())
    async with AsyncClient(transport=ASGITransport(app), base_url="http://test") as client:
        response = await client.post(
            "/api/webchat/messages/upload",
            data={"request_id": request_id, "text": "Read this file", "kinds": "file"},
            files=[("files", ("1.txt", content.encode(), "text/plain"))],
        )
        assert response.status_code == 200, response.text
        download = await client.get(f"/api/webchat/messages/{request_id}/media?element_path=1")
        assert download.status_code == 200 and download.content == content.encode()
        assert 'filename="1.txt"' in download.headers["content-disposition"]

    event = adapter.ctx.event_queue.get_nowait()
    assert adapter.ctx.event_queue.empty()
    if clear_before_processing:
        await service.clear_messages()

    formatter = MessageFormatter(SimpleNamespace(get_config=lambda key, default=None: default))
    formatted = await formatter.format_to_text(event.message.chain, adapter.SID)
    assert "file_path: data/temp/" in formatted.replace("\\", "/")
    attachment = event.message.chain[1]
    path = Path(await attachment.to_path())
    assert path.parent == data_root / "temp" and path.name == "1.txt"
    assert path.read_text() == content
    assert await attachment.to_path() == str(path)

    plugin = AgentPlugin(SimpleNamespace(
        register_tool=Mock(),
        skills_mgr=SimpleNamespace(skills_info=[]),
        adapter_mgr=SimpleNamespace(get_adapter=lambda name: adapter),
    ), {})
    await plugin.initialize()
    assert await plugin.read_file(SimpleNamespace(sid=adapter.SID), "data/temp/1.txt") == content
    assert await plugin.read_file(SimpleNamespace(sid="other:dm:user"), "data/temp/1.txt") == content

    if not clear_before_processing:
        await service.clear_messages()
    assert (await store.list_messages())["messages"] == []
    assert not store.media_dir.exists()
    assert await plugin.read_file(SimpleNamespace(sid=adapter.SID), "data/temp/1.txt") == content


@pytest.mark.anyio
@pytest.mark.parametrize("enabled", [False, True])
@pytest.mark.parametrize("configured_name", ["webchat", None, "renamed"])
async def test_startup_preserves_configured_adapter_and_disables_conflicting_webchat(
    tmp_path, monkeypatch, enabled, configured_name,
):
    import copy
    from unittest.mock import MagicMock

    import core.lifecycle as lifecycle_module
    from core.utils import path_utils

    class Config(dict):
        def get_config(self, key, default=None):
            return default

    class ConfiguredAdapter(BaseAdapter):
        def __init__(self, ctx):
            super().__init__(ctx)
            self.stopped = asyncio.Event()

        async def start(self):
            await self.stopped.wait()

        async def stop(self):
            self.stopped.set()

        def get_client(self):
            return None

    config = Config({"adapters": {"webchat": {
        "enabled": enabled, "name": configured_name, "platform": "test-configured", "config": {},
    }}})
    original = copy.deepcopy(config)
    monkeypatch.setattr(path_utils, "_data_dir", tmp_path)
    monkeypatch.setattr(lifecycle_module, "KiraConfig", lambda: config)
    monkeypatch.setattr(lifecycle_module, "init_logging", Mock())
    monkeypatch.setattr(lifecycle_module, "run_migrations", AsyncMock())
    monkeypatch.setattr(lifecycle_module, "migrate_selfie_reference_image", AsyncMock())
    monkeypatch.setattr(lifecycle_module.event_handler_reg, "get_handlers", lambda _: [])
    monkeypatch.setattr(AdapterManager, "scan_adapters", lambda *args: None)
    monkeypatch.setitem(AdapterManager._registry, "test-configured", ConfiguredAdapter)
    for name in (
        "DatabaseManager", "DatabaseService", "TelemetryClient", "ProviderManager",
        "FuncToolManager", "EventBus", "SessionMediaManager", "PersonaManager",
        "StickerManager", "PromptManager", "MCPManager", "SkillsManager",
        "MessageHistoryService", "ImageDescCache", "MessageHistoryCleanup", "SubAgentManager",
        "DefaultIMWorkflow", "MessageProcessor", "PluginContext", "PluginManager", "AsyncTempMonitor",
    ):
        component = MagicMock()
        for method in ("init", "initialize", "init_tables", "init_persona", "init_mcp",
                       "cleanup_task", "start_monitoring", "dispatch"):
            setattr(component, method, AsyncMock())
        if name == "SubAgentManager":
            component.run_session_cleanup = AsyncMock()
        monkeypatch.setattr(lifecycle_module, name, Mock(return_value=component))
    sessions = Sessions()
    monkeypatch.setattr(lifecycle_module, "SessionManager", Mock(return_value=sessions))
    service_factory = Mock(wraps=WebChatService)
    monkeypatch.setattr(lifecycle_module, "WebChatService", service_factory)
    warning = Mock()
    monkeypatch.setattr(lifecycle_module.logger, "warning", warning)

    store = WebChatStore(tmp_path / "webchat")
    await store.initialize()
    await store.set_setting("profile", PROFILE)
    await store.accept("saved-message", "Keep history", "Alice")
    lifecycle = lifecycle_module.KiraLifecycle(Mock())
    conflict = configured_name != "renamed"

    def on_initialized():
        lifecycle.plugin_manager.init.assert_awaited_once()
        lifecycle_module.init_logging.assert_called_once_with(config, lifecycle.event_bus)
        assert lifecycle.event_bus.db is lifecycle.db_service
        lifecycle.event_bus.dispatch.assert_not_awaited()
        lifecycle.temp_monitor.start_monitoring.assert_called_once()

    initialized = Mock(side_effect=on_initialized)
    try:
        await lifecycle.init_and_run_system(on_initialized=initialized)
        initialized.assert_called_once_with()
        assert config == original
        lifecycle.plugin_manager.init.assert_awaited_once()
        lifecycle.event_bus.dispatch.assert_awaited_once()
        if enabled:
            adapter = lifecycle.adapter_manager.get_adapter(configured_name or "webchat")
            assert isinstance(adapter, ConfiguredAdapter) and adapter.info.adapter_id == "webchat"
        if conflict:
            assert lifecycle.webchat is None
            service_factory.assert_not_called()
            warning.assert_called_once()
            assert "Rename" in warning.call_args.args[0] and "restart" in warning.call_args.args[0]
            assert sessions.description is None
            assert "webchat" not in lifecycle.adapter_manager._builtin_names
        else:
            assert lifecycle.webchat is not None
            assert isinstance(lifecycle.adapter_manager.get_adapter("webchat"), WebChatAdapter)
            assert sessions.description == PROFILE["description"]
            warning.assert_not_called()
        app = FastAPI()
        app.dependency_overrides[require_auth] = lambda: "admin"
        WebChatRoutes(app, lifecycle).register()
        async with AsyncClient(transport=ASGITransport(app), base_url="http://test") as client:
            response = await client.get("/api/webchat")
            assert response.status_code == (503 if conflict else 200)
        assert await store.get_setting("profile") == PROFILE
        assert len((await store.list_messages())["messages"]) == 1
    finally:
        if lifecycle.adapter_manager is not None:
            await lifecycle.adapter_manager.stop_adapters()
        for task in lifecycle.tasks:
            task.cancel()
        await asyncio.gather(*lifecycle.tasks, return_exceptions=True)

@pytest.mark.anyio
@pytest.mark.parametrize("adapter_kind", ["builtin", "configured", "missing"])
@pytest.mark.parametrize("mode, sessions, listed_allowed", [
    ("allow_list", [], False),
    ("allow_list", [WebChatAdapter.SID], True),
    ("deny_list", [], True),
    ("deny_list", [WebChatAdapter.SID], False),
])
async def test_webchat_tool_permissions_use_adapter_config_only_for_builtin(
    adapter_kind, mode, sessions, listed_allowed,
):
    from core.plugin.builtin_plugins.agent import main as agent_main

    adapter = {
        "builtin": make_adapter(None),
        "configured": SimpleNamespace(name="webchat"),
        "missing": None,
    }[adapter_kind]
    lookup = Mock(return_value=adapter)
    cfg = {key: {"permission_mode": mode, "session_list": sessions} for key in ("file_access", "exec_access")}
    plugin = agent_main.AgentPlugin(SimpleNamespace(
        register_tool=Mock(),
        adapter_mgr=SimpleNamespace(get_adapter=lookup),
    ), cfg)
    await plugin.initialize()

    assert plugin._is_file_session_allowed(WebChatAdapter.SID)
    assert plugin._is_exec_session_allowed(WebChatAdapter.SID) is (False if adapter_kind == "builtin" else listed_allowed)
    if adapter_kind == "builtin":
        adapter.config.update(allow_file_tools=False, allow_exec=True)
        assert not plugin._is_file_session_allowed(WebChatAdapter.SID)
        assert plugin._is_exec_session_allowed(WebChatAdapter.SID)
    assert plugin.full_access_sessions == []
    assert plugin.plugin_cfg == cfg
    if mode == "allow_list":
        lookup.assert_called_with(WebChatAdapter.NAME)
        assert plugin._is_file_session_allowed("webchat:dm:someone_else")
        assert plugin._is_file_session_allowed("other:dm:admin")


@pytest.mark.anyio
async def test_webchat_default_file_tools_keep_path_restrictions(tmp_path, monkeypatch):
    from core.plugin.builtin_plugins.agent import main as agent_main
    from core.utils import path_utils

    monkeypatch.setattr(path_utils, "_data_dir", tmp_path / "data")
    adapter = make_adapter(None)
    plugin = agent_main.AgentPlugin(SimpleNamespace(
        register_tool=Mock(),
        skills_mgr=SimpleNamespace(skills_info=[]),
        adapter_mgr=SimpleNamespace(get_adapter=lambda name: adapter),
    ), {})
    await plugin.initialize()
    event = SimpleNamespace(sid=adapter.SID)
    assert await plugin.write_file(event, "note.txt", "hello") == "File written successfully"
    assert await plugin.read_file(event, "note.txt") == "hello"
    assert (await plugin.edit_file(event, "note.txt", "hello", "updated")).startswith("Successfully edited file")
    assert await plugin.read_file(event, "note.txt") == "updated"
    for path in ["../outside.txt", "data/webchat/private.txt", "data/files/note.txt", "data/files/secret.txt"]:
        assert (await plugin.read_file(event, path)).startswith("Permission denied")
        assert (await plugin.write_file(event, path, "blocked")).startswith("Permission denied")
    assert (await plugin.exec(event, "echo blocked")).startswith("Permission denied")

@pytest.mark.anyio
async def test_webchat_permission_switches_persist_and_take_effect_without_plugin_reload(store):
    from core.plugin.builtin_plugins.agent import main as agent_main

    adapter = make_adapter(store)
    service = WebChatService(adapter, Sessions())
    await service.initialize()
    plugin = agent_main.AgentPlugin(SimpleNamespace(
        register_tool=Mock(),
        adapter_mgr=SimpleNamespace(get_adapter=lambda name: adapter),
    ), {})
    await plugin.initialize()
    event = SimpleNamespace(sid=adapter.SID)
    app = FastAPI()
    app.dependency_overrides[require_auth] = lambda: "admin"
    WebChatRoutes(app, SimpleNamespace(webchat=service)).register()
    async with AsyncClient(transport=ASGITransport(app), base_url="http://test") as client:
        assert (await client.get("/api/webchat")).json()["config"] == {
            "allow_file_tools": True, "allow_exec": False,
        }
        for file_allowed, exec_allowed in [(False, True), (True, True), (False, False), (True, False)]:
            config = {"allow_file_tools": file_allowed, "allow_exec": exec_allowed}
            response = await client.put("/api/webchat/config", json=config)
            assert response.status_code == 200 and response.json() == config
            assert adapter.config == adapter.info.config == config
            assert plugin._is_file_session_allowed(adapter.SID) is file_allowed
            assert plugin._is_exec_session_allowed(adapter.SID) is exec_allowed
            if not file_allowed:
                assert (await plugin.read_file(event, "data/files/note.txt")).startswith("Permission denied")
            if exec_allowed:
                assert await plugin.manage_background_exec(event, "list") == "No background tasks are currently running."
                plugin.exec_command_deny_list = ["blocked"]
                assert (await plugin.exec(event, "blocked")).startswith("Shell command blocked by deny list")
            else:
                assert (await plugin.exec(event, "blocked")).startswith("Permission denied")
                assert (await plugin.manage_background_exec(event, "list")).startswith("Permission denied")

        final_config = {"allow_file_tools": False, "allow_exec": True}
        await client.put("/api/webchat/config", json=final_config)
        await service.save_profile(PROFILE)
        await service.clear_messages()
        restarted_store = WebChatStore(store.root)
        await restarted_store.initialize()
        restarted = WebChatService(make_adapter(restarted_store), Sessions())
        await restarted.initialize()
        assert restarted.adapter.config == final_config
        assert (await client.get("/api/webchat")).json()["config"] == final_config
        for invalid in [{}, {**final_config, "allow_exec": "true"}, {**final_config, "extra": True}]:
            assert (await client.put("/api/webchat/config", json=invalid)).status_code == 422
        assert adapter.config == final_config
        await service.stop()
        assert (await client.put("/api/webchat/config", json={"allow_file_tools": True, "allow_exec": False})).status_code == 503
        assert await store.get_setting("adapter_config") == final_config


@pytest.mark.anyio
async def test_webchat_failed_config_save_does_not_change_live_permissions(store, monkeypatch):
    adapter = make_adapter(store)
    service = WebChatService(adapter, Sessions())
    monkeypatch.setattr(store, "set_setting", AsyncMock(side_effect=OSError("Storage unavailable")))
    with pytest.raises(OSError):
        await service.save_config({"allow_file_tools": False, "allow_exec": True})
    assert adapter.config == {"allow_file_tools": True, "allow_exec": False}


@pytest.mark.anyio
async def test_incoming_quotes_preserve_context_media_and_idempotency(store):
    from core.chat.message_elements import Reply

    adapter = make_adapter(store)
    service = WebChatService(adapter, Sessions())
    await service.save_profile(PROFILE)
    original = await store.append_reply(MessageChain([
        Text("Original content"), Image("data:image/png;base64,iVBORw0KGgo="),
    ]), "KiraAI")
    request_id = str(uuid.uuid4())
    first = await service.submit(request_id, "My reply", reply_to=original)
    assert await service.submit(request_id, "My reply", reply_to=original) == first
    event = adapter.ctx.event_queue.get_nowait()
    reply = event.message.chain[0]
    assert isinstance(reply, Reply) and reply.message_id == original
    assert reply.chain[0].text == "Original content"
    assert isinstance(reply.chain[1], Image)
    assert event.message.chain[1].text == "My reply"
    assert adapter.ctx.event_queue.empty()
    saved = await store.get_message(request_id)
    assert saved["chain"][0]["chain"] == (await store.get_message(original))["chain"]
    with pytest.raises(ValueError, match="request_conflict"):
        await service.submit(request_id, "My reply")
    another = await store.append_reply(MessageChain([Text("Different")]), "KiraAI")
    with pytest.raises(ValueError, match="request_conflict"):
        await service.submit(request_id, "My reply", reply_to=another)
    with pytest.raises(ValueError, match="reply_not_found"):
        await service.submit(str(uuid.uuid4()), "My reply", reply_to="missing")
    assert adapter.ctx.event_queue.empty()


@pytest.mark.anyio
async def test_quote_routes_accept_text_and_uploads_and_reject_missing_targets(store):
    adapter = make_adapter(store)
    service = WebChatService(adapter, Sessions())
    await service.save_profile(PROFILE)
    original = await store.append_reply(MessageChain([Text("Quoted text")]), "KiraAI")
    app = FastAPI()
    app.dependency_overrides[require_auth] = lambda: True
    WebChatRoutes(app, SimpleNamespace(webchat=service)).register()
    async with AsyncClient(transport=ASGITransport(app), base_url="http://test") as client:
        for reply_to in [original, "missing", ""]:
            request_id = str(uuid.uuid4())
            response = await client.post("/api/webchat/messages", json={
                "request_id": request_id, "text": "reply", "reply_to": reply_to,
            })
            assert response.status_code == (200 if reply_to == original else 409 if reply_to else 422)
        data = {"request_id": str(uuid.uuid4()), "reply_to": original, "kinds": "file"}
        files = [("files", ("note.txt", b"contents", "text/plain"))]
        response = await client.post("/api/webchat/messages/upload", data=data, files=files)
        assert response.status_code == 200
        assert (await client.post("/api/webchat/messages/upload", data=data, files=files)).json() == response.json()
        saved = await store.get_message(data["request_id"])
        assert saved["chain"][0]["message_id"] == original
        assert saved["chain"][1]["type"] == "file"
        assert (await client.get(
            f"/api/webchat/messages/{data['request_id']}/media?element_path=1"
        )).content == b"contents"
        missing = await client.post("/api/webchat/messages/upload", data={
            **data, "request_id": str(uuid.uuid4()), "reply_to": "missing",
        }, files=files)
        assert missing.status_code == 409 and missing.json()["detail"] == "reply_not_found"


@pytest.mark.anyio
async def test_delete_single_message_is_authenticated_durable_and_preserves_quotes(store):
    from core.chat.message_elements import Reply

    adapter = make_adapter(store)
    service = WebChatService(adapter, Sessions())
    await service.save_profile(PROFILE)
    request_id = str(uuid.uuid4())
    await service.submit(request_id, "Original content")
    quoted_id = await store.append_reply(MessageChain([Reply(request_id), Text("Quoted reply")]), "KiraAI")
    other_id = await store.append_reply(MessageChain([Text("Other reply")]), "KiraAI")
    app = FastAPI()
    WebChatRoutes(app, SimpleNamespace(webchat=service)).register()
    async with AsyncClient(transport=ASGITransport(app), base_url="http://test") as client:
        assert (await client.delete(f"/api/webchat/messages/{request_id}")).status_code == 401
        assert await store.get_message(request_id) is not None
        app.dependency_overrides[require_auth] = lambda: True
        assert (await client.delete(f"/api/webchat/messages/{request_id}")).status_code == 200
        assert (await client.delete(f"/api/webchat/messages/{request_id}")).status_code == 200
        assert await store.get_message(request_id) is None
        assert (await store.get_message(quoted_id))["chain"][0]["chain"][0]["text"] == "Original content"
        assert {item["id"] for item in (await store.list_messages())["messages"]} == {quoted_id, other_id}
        with pytest.raises(ValueError, match="request_conflict"):
            await service.submit(request_id, "Original content")
        with pytest.raises(ValueError, match="request_conflict"):
            await store.accept(request_id, "Original content", "Alice")
        assert (await client.delete(f"/api/webchat/messages/{other_id}")).status_code == 200
        assert await store.get_message(other_id) is None
        assert await store.get_setting("profile") == PROFILE
        await service.stop()
        assert (await client.delete(f"/api/webchat/messages/{quoted_id}")).status_code == 503


@pytest.mark.anyio
async def test_single_delete_cleans_media_after_last_direct_or_quote_reference(store):
    from core.chat.message_elements import Reply

    image = Image("data:image/png;base64,iVBORw0KGgo=")
    original_id = await store.append_reply(MessageChain([image]), "KiraAI")
    original = await store.get_message(original_id)
    media = store.media_dir / original["chain"][0]["file"]
    duplicate_id = await store.append_reply(MessageChain([image]), "KiraAI")
    quote_id = await store.append_reply(MessageChain([Reply(original_id)]), "KiraAI")
    assert media.is_file()
    await store.delete_message(original_id)
    assert media.is_file()
    await store.delete_message(duplicate_id)
    assert media.is_file()
    await store.delete_message(quote_id)
    assert not media.exists()
    await store.delete_message(quote_id)
    assert (await store.list_messages())["messages"] == []


@pytest.mark.anyio
async def test_single_delete_reports_media_failure_and_keeps_message(store, monkeypatch):
    from pathlib import Path

    message_id = await store.append_reply(MessageChain([
        Image("data:image/png;base64,iVBORw0KGgo="),
    ]), "KiraAI")
    original = await store.get_message(message_id)
    media = store.media_dir / original["chain"][0]["file"]
    rename = Path.rename

    def fail_media_rename(path, *args, **kwargs):
        if path == media.resolve():
            raise PermissionError("Media is in use")
        return rename(path, *args, **kwargs)

    monkeypatch.setattr(Path, "rename", fail_media_rename)
    service = WebChatService(make_adapter(store), Sessions())
    app = FastAPI()
    app.dependency_overrides[require_auth] = lambda: True
    WebChatRoutes(app, SimpleNamespace(webchat=service)).register()
    async with AsyncClient(transport=ASGITransport(app), base_url="http://test") as client:
        response = await client.delete(f"/api/webchat/messages/{message_id}")
        assert response.status_code == 500
        assert response.json()["detail"] == "delete_failed"
    assert await store.get_message(message_id) == original
    assert media.is_file()


@pytest.mark.anyio
@pytest.mark.parametrize("upload", [False, True])
async def test_accepted_quote_retry_uses_snapshot_after_target_deletion(store, upload):
    adapter = make_adapter(store)
    service = WebChatService(adapter, Sessions())
    await service.save_profile(PROFILE)
    original_id = await store.append_reply(MessageChain([
        Text("Original content"), Image("data:image/png;base64,iVBORw0KGgo="),
    ]), "KiraAI")
    app = FastAPI()
    app.dependency_overrides[require_auth] = lambda: True
    WebChatRoutes(app, SimpleNamespace(webchat=service)).register()
    request_id = str(uuid.uuid4())
    async with AsyncClient(transport=ASGITransport(app), base_url="http://test") as client:
        async def send(*, text="Reply", reply_to=original_id, content=b"attachment", identifier=request_id):
            data = {"request_id": identifier, "text": text}
            if reply_to is not None:
                data["reply_to"] = reply_to
            if upload:
                data["kinds"] = "file"
                return await client.post("/api/webchat/messages/upload", data=data,
                                         files=[("files", ("note.txt", content, "text/plain"))])
            return await client.post("/api/webchat/messages", json=data)

        first = await send()
        assert first.status_code == 200
        adapter.ctx.event_queue.get_nowait()
        snapshot = await store.get_message(request_id)
        await service.delete_message(original_id)
        assert await store.get_message(original_id) is None
        retried = await send()
        assert retried.status_code == 200
        assert retried.json() == first.json()
        assert await store.get_message(request_id) == snapshot
        assert adapter.ctx.event_queue.empty()
        for changes in [{"text": "Changed"}, {"reply_to": None}, {"reply_to": "different"}]:
            conflict = await send(**changes)
            assert conflict.status_code == 409
            assert conflict.json()["detail"] == "request_conflict"
        if upload:
            conflict = await send(content=b"changed attachment")
            assert conflict.status_code == 409
            assert conflict.json()["detail"] == "request_conflict"
        new = await send(identifier=str(uuid.uuid4()))
        assert new.status_code == 409
        assert new.json()["detail"] == "reply_not_found"
        assert adapter.ctx.event_queue.empty()


async def make_message_with_two_attachments(store):
    from core.chat.message_elements import File

    message_id = await store.append_reply(MessageChain([
        File("data:application/octet-stream;base64,Zmlyc3Q=", name="first.txt"),
        File("data:application/octet-stream;base64,c2Vjb25k", name="second.txt"),
    ]), "KiraAI")
    record = await store.get_message(message_id)
    files = {store.media_dir / element["file"] for element in record["chain"]}
    return message_id, record, {path: path.read_bytes() for path in files}


@pytest.mark.anyio
async def test_single_delete_restores_first_attachment_when_second_move_fails(store, monkeypatch):
    from pathlib import Path

    message_id, record, contents = await make_message_with_two_attachments(store)
    rename = Path.rename
    moves = []

    def fail_second_move(path, target):
        if path.parent == store.media_dir:
            moves.append(path)
            if len(moves) == 2:
                raise PermissionError("Second attachment is in use")
        return rename(path, target)

    monkeypatch.setattr(Path, "rename", fail_second_move)
    with pytest.raises(PermissionError, match="Second attachment"):
        await store.delete_message(message_id)
    assert len(moves) == 2
    assert await store.get_message(message_id) == record
    assert all(path.read_bytes() == content for path, content in contents.items())
    assert not list(store.media_dir.glob(".delete-*"))
    assert not store._pending_media_cleanup


@pytest.mark.anyio
async def test_single_delete_restores_all_attachments_when_commit_fails(store, monkeypatch):
    import aiosqlite

    message_id, record, contents = await make_message_with_two_attachments(store)

    async def fail_commit(connection):
        assert all(not path.exists() for path in contents)
        raise OSError("Database commit failed")

    monkeypatch.setattr(aiosqlite.Connection, "commit", fail_commit)
    with pytest.raises(OSError, match="Database commit failed"):
        await store.delete_message(message_id)
    assert await store.get_message(message_id) == record
    assert all(path.read_bytes() == content for path, content in contents.items())
    assert not list(store.media_dir.glob(".delete-*"))


@pytest.mark.anyio
async def test_single_delete_retries_postcommit_cleanup_in_memory(store, monkeypatch):
    import core.webchat.store as store_module

    message_id, _, contents = await make_message_with_two_attachments(store)
    remove = store_module.shutil.rmtree
    logger = Mock()
    monkeypatch.setattr(store_module, "logger", logger)
    fail = True

    def fail_cleanup(path):
        if fail:
            next(path.iterdir()).unlink()
            raise PermissionError("Cleanup temporarily blocked after one deletion")
        return remove(path)

    monkeypatch.setattr(store_module.shutil, "rmtree", fail_cleanup)
    await store.delete_message(message_id)
    assert await store.get_message(message_id) is None
    assert all(not path.exists() for path in contents)
    assert len(store._pending_media_cleanup) == 1
    directory = next(iter(store._pending_media_cleanup))
    remaining = {path.name for path in directory.iterdir()}
    assert len(remaining) == 1
    assert remaining < {path.name for path in contents}
    logger.exception.assert_called_once()
    fail = False
    await store.delete_message(message_id)
    assert not directory.exists()
    assert not store._pending_media_cleanup


@pytest.mark.anyio
async def test_single_delete_finishes_staging_before_releasing_lock_on_cancellation(store, monkeypatch):
    from pathlib import Path
    from threading import Event

    message_id, _, contents = await make_message_with_two_attachments(store)
    started, resume = Event(), Event()
    rename = Path.rename

    def pause_move(path, target):
        if path.parent == store.media_dir and not started.is_set():
            started.set()
            if not resume.wait(5):
                raise TimeoutError("Test did not resume attachment staging")
        return rename(path, target)

    monkeypatch.setattr(Path, "rename", pause_move)
    deletion = asyncio.create_task(store.delete_message(message_id))
    try:
        assert await asyncio.to_thread(started.wait, 5)
        deletion.cancel()
        await asyncio.sleep(0)
        assert store.lock.locked()
    finally:
        resume.set()
    with pytest.raises(asyncio.CancelledError):
        await deletion
    assert not store.lock.locked()
    assert await store.get_message(message_id) is None
    assert all(not path.exists() for path in contents)
    assert not list(store.media_dir.glob(".delete-*"))


@pytest.mark.anyio
async def test_webchat_disable_blocks_even_full_file_access(tmp_path, monkeypatch):
    from core.plugin.builtin_plugins.agent import main as agent_main
    from core.utils import path_utils

    monkeypatch.setattr(path_utils, "_data_dir", tmp_path / "data")
    adapter = make_adapter(None)
    plugin = agent_main.AgentPlugin(SimpleNamespace(
        register_tool=Mock(),
        adapter_mgr=SimpleNamespace(get_adapter=lambda name: adapter),
    ), {"file_access": {"full_access_sessions": [adapter.SID]}})
    await plugin.initialize()
    event = SimpleNamespace(sid=adapter.SID)
    outside = tmp_path / "outside.txt"
    assert await plugin.write_file(event, str(outside), "content") == "File written successfully"
    adapter.config["allow_file_tools"] = False
    assert (await plugin.read_file(event, str(outside))).startswith("Permission denied")
    assert (await plugin.write_file(event, str(outside), "changed")).startswith("Permission denied")
    assert (await plugin.list_files(event, ".")).startswith("Permission denied")
    assert (await plugin.grep(event, "content", str(tmp_path))).startswith("Permission denied")
    assert (await plugin.search_files(event, "*.txt", str(tmp_path))).startswith("Permission denied")
    assert outside.read_text() == "content"
