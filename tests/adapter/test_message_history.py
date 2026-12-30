import asyncio
import base64
import copy
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import FastAPI, HTTPException

from core.agent.message import OpenAIMessage
from core.chat.memory_metadata import normalize_memory
from core.chat.session_manager import SessionManager
from core.chat.message_elements import (
    At,
    Emoji,
    File,
    Forward,
    Image,
    Json,
    Notice,
    Poke,
    Record,
    Reply,
    Sticker,
    Text,
    Video,
)
from core.chat.message_history import (
    ArchivedMessagePlaceholder,
    MessageHistoryPage,
    MessageHistoryRecord,
    MessageHistoryService,
    MessageHistorySession,
    serialize_message_chain,
)
from core.chat.message_utils import KiraIMMessage, KiraIMSentResult, MessageChain, User
from core.db.db_mgr import DatabaseManager
from core.db.service import DatabaseService
from core.message_manager import MessageProcessor
from core.persona import PersonaManager
from core.provider.llm_model import LLMRequest
from core.utils.media_refs import (
    cleanup_session_media,
    resolve_media_references,
    store_session_media,
)
from core.workflow.src.im.workflow import DefaultIMWorkflow
from tests.im_workflow_helpers import make_message_router, make_workflow_context
from tests.image_samples import PNG_BYTES, PNG_DATA_URL
from tests.memory_db.test_session_manager_events import build_session_manager
from webui.routes.sessions import SessionsRoutes

SID = "adapter:dm:user"


@pytest.fixture
async def history(tmp_path, monkeypatch):
    monkeypatch.setattr("core.chat.message_history.get_data_path", lambda: tmp_path)
    monkeypatch.setattr("core.utils.media_refs.get_data_path", lambda: tmp_path)
    database = DatabaseManager(f"sqlite+aiosqlite:///{(tmp_path / 'history.db').as_posix()}")
    await database.init()
    db = DatabaseService(database)
    await db.init_tables()
    memories = await build_session_manager([], db=db)
    memories.event_bus = None
    service = MessageHistoryService(db, memories)
    yield service
    await database.dispose()


def incoming(identity="in-1", bot="bot"):
    return KiraIMMessage(
        message_id=identity, self_id=bot, chain=MessageChain([Text("original")]),
        timestamp=1, sender=User("user", "Alice"), raw_message={"private": "must not persist"},
    )


def processor(history, result=None, error=None, persona_mgr=None):
    target = SimpleNamespace(
        bot=None,
        send_direct_message=AsyncMock(return_value=result, side_effect=error),
        send_group_message=AsyncMock(return_value=result, side_effect=error),
    )
    adapter = SimpleNamespace(config={"self_id": "bot"}, info=SimpleNamespace(platform="test"),
                              get_capability=lambda _: target)
    services = make_workflow_context(
        session_manager=history.session_manager, db=history.db, message_history=history,
        adapter_mgr=SimpleNamespace(get_adapter=lambda _: adapter),
        persona_mgr=persona_mgr,
    )
    workflow = DefaultIMWorkflow(services)
    instance = MessageProcessor(
        workflow,
        message_router=make_message_router(
            adapter_mgr=services.message_delivery.adapter_mgr,
            message_delivery=services.message_delivery,
            workflow=workflow,
        ),
    )
    return instance, target


@pytest.mark.anyio
async def test_incoming_snapshot_dedup_accounts_and_notices(history):
    message = incoming()
    identity = await history.record_incoming(message, SID, "test")
    message.chain[0].text = "modified by plugin"
    assert await history.record_incoming(incoming(), SID, "test") == identity
    assert await history.record_incoming(incoming(bot="other-bot"), SID, "test") != identity
    for _ in range(2):
        notice = incoming("system_message")
        notice.is_notice = True
        await history.record_incoming(notice, SID, "test")
    record = (await history.get_message(identity)).to_dict()
    assert record["chain"] == [{"type": "text", "text": "original"}]
    assert "source" not in record
    assert "raw_message" not in record
    assert "must not persist" not in json.dumps(record)
    assert len((await history.list_messages(SID)).to_dict()["messages"]) == 4


@pytest.mark.anyio
async def test_empty_outgoing_delivery_does_not_create_history(history, monkeypatch):
    archive = AsyncMock(wraps=history.record_outgoing)
    finish = AsyncMock(wraps=history.finish_outgoing)
    monkeypatch.setattr(history, "record_outgoing", archive)
    monkeypatch.setattr(history, "finish_outgoing", finish)
    instance, target = processor(history, KiraIMSentResult(message_id="out-1"))
    chain = MessageChain()
    result = await instance.message_delivery.send_message_chain(SID, chain)
    target.send_direct_message.assert_awaited_once_with("user", chain)
    archive.assert_not_awaited()
    finish.assert_not_awaited()
    assert result.ok
    assert result.history_id is None
    assert (await history.list_messages(SID)).to_dict()["messages"] == []
    assert await history.list_sessions() == []


@pytest.mark.anyio
async def test_nested_chain_media_survives_original_file_removal(history, tmp_path):
    source = tmp_path / "original.png"
    source.write_bytes(b"image bytes")
    chain = MessageChain([
        Text("hi"), At("123", "Alice"),
        Reply("quoted", chain=MessageChain([Image(str(source))])),
        Forward(chains=[MessageChain([Json({"nested": [1, 2]})])]),
    ])
    stored = await serialize_message_chain(chain)
    source.unlink()
    image = stored[2]["chain"][0]
    assert image["file_type"] == "archive"
    assert (tmp_path / image["file"]).read_bytes() == b"image bytes"
    assert stored[3] == {"type": "forward"}
    assert stored[1] == {"type": "at", "pid": "123", "nickname": "Alice"}


@pytest.mark.anyio
@pytest.mark.parametrize("chat_type", ["dm", "gm"])
async def test_new_outgoing_messages_snapshot_account_nickname(history, chat_type):
    sid = f"adapter:{chat_type}:user"
    instance, target = processor(history, KiraIMSentResult("sent-id"))
    bot = User("bot", "KiraAI")
    target.bot = bot
    first = await instance.message_delivery.send_message_chain(sid, MessageChain([Text("first")]))
    first_id = first.history_id
    bot.nickname = "Renamed KiraAI"
    second = await instance.message_delivery.send_message_chain(sid, MessageChain([Text("second")]))
    assert (await history.get_message(first_id)).sender_name == "KiraAI"
    assert (await history.get_message(second.history_id)).sender_name == "Renamed KiraAI"
    sender = target.send_direct_message if chat_type == "dm" else target.send_group_message
    assert sender.await_count == 2
    records = (await history.list_messages(sid)).to_dict()["messages"]
    assert {row["sender_name"] for row in records} == {"KiraAI", "Renamed KiraAI"}


@pytest.mark.anyio
@pytest.mark.parametrize("name", [None, "", "  ", 123])
async def test_missing_or_invalid_bot_nickname_preserves_send_and_history(history, name):
    instance, target = processor(history, KiraIMSentResult("sent-id"))
    target.bot = User("bot", name)
    result = await instance.send_message_chain(SID, MessageChain([Text("out")]))
    record = (await history.get_message(result.history_id)).to_dict()
    assert result.ok and record["status"] == "sent"
    assert record["sender_name"] is None
    target.send_direct_message.assert_awaited_once()


@pytest.mark.anyio
async def test_outgoing_success_failure_exception_and_proactive(history):
    for result, expected in [(KiraIMSentResult("sent-1"), "sent"),
                             (KiraIMSentResult(ok=False), "failed"), (None, "failed")]:
        instance, _ = processor(history, result)
        response = await instance.send_message_chain(SID, MessageChain([Text("out")]))
        row = (await history.get_message(response.history_id)).to_dict()
        assert row["direction"] == "outgoing"
        assert "source" not in row
        assert row["sender_id"] is None
        assert row["self_id"] is None
        assert row["sender_name"] is None
        assert row["status"] == expected
        assert row["llm_message_id"] is None
    instance, _ = processor(history, error=TimeoutError("private endpoint"))
    with pytest.raises(TimeoutError):
        await instance.send_message_chain(SID, MessageChain([Text("uncertain")]))
    rows = (await history.list_messages(SID)).to_dict()["messages"]
    uncertain = next(row for row in rows if row["status"] == "unknown")
    assert uncertain["error_type"] == "TimeoutError"
    assert uncertain["llm_message_id"] is None
    assert "private endpoint" not in json.dumps(rows)


@pytest.mark.anyio
async def test_many_messages_link_to_exact_user_and_assistant_and_survive_pruning(history):
    inbound = [await history.record_incoming(incoming(identity), SID, "test") for identity in ("a", "b")]
    user = OpenAIMessage(role="user", content="combined")
    user.to_memory_dict()
    await history.link_incoming_messages(SID, user.extra["llm_message_id"], inbound)
    first = OpenAIMessage(role="assistant", content="first step")
    second = OpenAIMessage(role="assistant", content="second step")
    instance, _ = processor(history, KiraIMSentResult("out-id"))
    emitted = []
    for memory in (first, first, second):
        result = await instance.send_message_chain(SID, MessageChain([Text(memory.content)]))
        await history.link_outgoing(SID, memory.to_memory_dict()["_extra"]["llm_message_id"], result.history_id)
        emitted.append(result.history_id)
    await history.session_manager.update_memory(SID, [user, first, second])
    linked_inputs = (await history.get_messages_by_llm_message_id(SID, user.extra["llm_message_id"])).to_dict()["messages"]
    assert {row["id"] for row in linked_inputs} == set(inbound)
    linked = (await history.get_messages_by_llm_message_id(SID, first.extra["llm_message_id"])).to_dict()["messages"]
    assert {row["id"] for row in linked} == set(emitted[:2])
    assert (await history.get_message(emitted[2])).llm_message_id == second.extra["llm_message_id"]
    assert (await history.get_message(inbound[0])).llm_message_id == user.extra["llm_message_id"]
    row = await history.get_message(emitted[0])
    assert (await history.get_linked_memory(row))["content"] == "first step"
    await history.session_manager.update_session(SID, content=[])
    assert (await history.get_linked_memory(row)) is None
    assert len((await history.list_messages(SID)).to_dict()["messages"]) == 5


@pytest.mark.anyio
async def test_metadata_is_storage_only_even_for_dictionary_provider_inputs():
    message = OpenAIMessage(role="assistant", content="hi")
    stored = message.to_memory_dict()
    stored["_extra"]["custom"] = {"private": True}
    request = LLMRequest(messages=[stored])
    assert request.messages[0].extra == stored["_extra"]
    assert "_extra" not in request.messages[0].to_dict()
    assert "extra" not in request.messages[0].to_dict()
    assert await resolve_media_references([stored]) == [{"role": "assistant", "content": "hi"}]
    assert "_extra" in stored


def test_edit_metadata_stable_and_copies_cannot_reuse_links():
    original = normalize_memory([[{"role": "user", "content": "before"}]])
    edited = copy.deepcopy(original)
    edited[0][0]["content"] = "after"
    edited[0].append(copy.deepcopy(edited[0][0]))
    saved = normalize_memory(edited, previous=original)
    assert saved[0][0]["_extra"] == original[0][0]["_extra"]
    assert saved[0][1]["_extra"]["llm_message_id"] != saved[0][0]["_extra"]["llm_message_id"]
    assert all("message_ids" not in message["_extra"] for message in saved[0])


@pytest.mark.anyio
async def test_cursor_pagination_stable_with_identical_timestamps(history, monkeypatch):
    monkeypatch.setattr("core.chat.message_history.time.time_ns", lambda: 1000000000)
    ids = {await history.record_incoming(incoming(str(index)), SID, "test") for index in range(5)}
    page = await history.list_messages(SID, limit=2)
    found = []
    while True:
        found.extend(row.id for row in page.messages)
        if not page.next_cursor:
            break
        page = await history.list_messages(SID, limit=2, cursor=page.next_cursor)
    assert len(found) == len(set(found)) == 5
    assert set(found) == ids
    with pytest.raises(ValueError):
        await history.list_messages("other:dm:user", cursor=found[0])


@pytest.mark.anyio
async def test_startup_preserves_database_links_and_marks_incomplete_sends_unknown(history):
    identity = await history.record_incoming(incoming(), SID, "test")
    memory = OpenAIMessage(role="user", content="saved before crash")
    memory.to_memory_dict()
    await history.link_incoming_messages(SID, memory.extra["llm_message_id"], [identity])
    await history.session_manager.update_memory(SID, [memory])
    pending = await history.record_outgoing(SID, MessageChain([Text("out")]), platform="test", self_id="bot")
    restored = MessageHistoryService(history.db, history.session_manager)
    await restored.initialize()
    row = await restored.get_message(identity)
    assert (await restored.get_linked_memory(row))["_extra"] == {"llm_message_id": memory.extra["llm_message_id"]}
    assert (await history.get_message(identity)).llm_message_id == memory.extra["llm_message_id"]
    assert (await history.get_message(pending)).status == "unknown"


@pytest.mark.anyio
async def test_history_api_and_archive_only_sessions(history):
    identity = await history.record_incoming(incoming(), SID, "test")
    await history.db.delete_chat_session(SID)
    lifecycle = SimpleNamespace(session_manager=history.session_manager,
                                message_history=history)
    routes = SessionsRoutes(FastAPI(), lifecycle)
    assert (await routes.list_sessions())["sessions"][0]["history_count"] == 1
    assert (await routes.get_session(SID))["messages"] == []
    assert (await routes.get_message(identity))["memory"] is None
    with pytest.raises(HTTPException) as error:
        await routes.list_messages(SID, limit=0)
    assert error.value.status_code == 400
    with pytest.raises(HTTPException) as error:
        await routes.get_message("missing")
    assert error.value.status_code == 404
    assert all(route.dependencies for route in routes.get_routes())



@pytest.mark.anyio
async def test_full_batch_and_tool_loop_link_each_assistant_separately(history, monkeypatch):
    from core.adapter.adapter_info import AdapterInfo
    from core.agent.tool import ToolSet
    from core.chat.message_utils import KiraMessageBatchEvent
    from core.chat.session import Session
    from core.provider.llm_model import LLMResponse

    monkeypatch.setattr("core.plugin.handlers.event_handler_reg.get_handlers", lambda *a, **kw: [])
    instance, target = processor(history)
    target.send_direct_message.side_effect = [
        KiraIMSentResult("platform-1"), KiraIMSentResult(ok=False), KiraIMSentResult("platform-3")
    ]
    first = LLMResponse('<msg><text>one</text></msg><msg><text>two</text></msg>', tool_calls=[
        {"id": "call-1", "type": "function", "function": {"name": "check", "arguments": "{}"}}
    ])
    second = LLMResponse('<msg><text>three</text></msg>')
    model = SimpleNamespace(model=SimpleNamespace(provider_name="test", model_id="model", model_name="test"),
                            chat=AsyncMock(side_effect=[first, second]))

    async def execute_tools(self, response, tool_set, *, config=None, **kwargs):
        response.tool_results = [{"role": "tool", "tool_call_id": "call-1", "content": "result"}]

    text_tag = SimpleNamespace(name="text", parent="msg", description="text", handle=AsyncMock(side_effect=Text))
    monkeypatch.setattr("core.tag.tag_registry.get_all", lambda: [text_tag])

    instance.im_workflow.ctx.session_manager = history.session_manager
    instance.im_workflow.ctx.config = SimpleNamespace(get_config=lambda key, default=None: {"bot_config.agent.max_tool_loop": 2, "bot_config.bot.min_message_delay": 0, "bot_config.bot.max_message_delay": 0}.get(key, default))
    instance.im_workflow.ctx.provider_mgr = SimpleNamespace(get_default_llm=lambda session=None: model)
    instance.im_workflow.ctx.prompt_manager = SimpleNamespace(get_agent_prompt=AsyncMock(return_value=[]))
    instance.im_workflow.ctx.skills_manager = SimpleNamespace(skills_info=[])
    instance.im_workflow.ctx.mcp_manager = SimpleNamespace(get_tool_server_map=dict)
    instance.im_workflow.ctx.tool_manager = SimpleNamespace(build_tool_set=ToolSet)
    monkeypatch.setattr("core.agent.tool_executor.ToolExecutor.execute_tools", execute_tools)
    instance.im_workflow.ctx.db = SimpleNamespace(add_telemetry_llm_usage=AsyncMock())
    instance.message_delivery.session_locks = {}
    instance.message_delivery.kira_config = instance.im_workflow.ctx.config
    event = KiraMessageBatchEvent(
        supported_elements=["text"], timestamp=1,
        adapter=AdapterInfo(True, "test", "adapter", "test"),
        session=Session("adapter", "dm", "user"), messages=[incoming("a"), incoming("b")],
    )
    await instance.im_workflow.handle_batch_event(event)
    memory = (await history.session_manager.get_session(SID)).content[0]
    assert [message["role"] for message in memory] == ["user", "assistant", "tool", "assistant"]
    assert memory[1]["_extra"]["llm_message_id"] != memory[3]["_extra"]["llm_message_id"]
    for message, count in zip(memory, [2, 2, 0, 1]):
        assert set(message["_extra"]) == {"llm_message_id"}
        records = (await history.get_messages_by_llm_message_id(SID, message["_extra"]["llm_message_id"])).messages
        assert len(records) == count
        if message is memory[1]:
            assert sorted(record.status for record in records) == ["failed", "sent"]
        for record in records:
            assert (await history.get_linked_memory(record)) == message
    persisted = await history.db.list_chat_sessions()
    assert "message_ids" not in json.dumps(persisted)
    assert target.send_direct_message.await_count == 3
    assert len((await history.list_messages(SID)).to_dict()["messages"]) == 5


@pytest.mark.anyio
async def test_stopped_or_discarded_incoming_is_recorded_before_plugin_changes(history, monkeypatch):
    from core.adapter.adapter_info import AdapterInfo
    from core.chat.message_utils import KiraMessageEvent

    class StopHandler:
        async def exec_handler(self, event):
            event.message.chain[0].text = "plugin changed"
            event.stop()

    instance, _ = processor(history)
    instance.im_workflow.ctx.session_manager = history.session_manager
    monkeypatch.setattr("core.plugin.handlers.event_handler_reg.get_handlers", lambda *a, **kw: [StopHandler()])
    event = KiraMessageEvent(supported_elements=["text"], timestamp=1, message=incoming(),
                            adapter=AdapterInfo(True, "test", "adapter", "test"))
    await instance.handle_im_message(event)
    record = (await history.list_messages(SID)).to_dict()["messages"][0]
    assert record["chain"] == [{"type": "text", "text": "original"}]
    assert record["llm_message_id"] is None


@pytest.mark.anyio
async def test_existing_llm_message_ids_survive_reload_and_new_roles_get_new_ids(session_db):
    manager = await build_session_manager([[{"role": "user", "content": "legacy"}]], db=session_db)
    snapshot = (await manager.get_session(SID)).content
    identity = snapshot[0][0]["_extra"]["llm_message_id"]
    manager = SessionManager(session_db, manager.kira_config)
    assert (await manager.get_session(SID)).content[0][0]["_extra"]["llm_message_id"] == identity
    edited = copy.deepcopy(snapshot)
    edited[0][0]["role"] = "assistant"
    await manager.update_session(SID, content=edited)
    assert (await manager.get_session(SID)).content[0][0]["_extra"]["llm_message_id"] != identity


@pytest.mark.anyio
@pytest.mark.parametrize("failed", [False, True])
async def test_remote_media_never_persists_credential_urls(history, tmp_path, monkeypatch, failed):
    async def download(url, path, **kwargs):
        assert kwargs["max_bytes"] == 20 * 1024 * 1024
        assert kwargs["timeout"] == 10.0
        if failed:
            raise TimeoutError("secret URL must not be logged or stored")
        from pathlib import Path
        Path(path).write_bytes(b"remote image")

    monkeypatch.setattr("core.chat.message_history.download_file", download)
    message = incoming()
    message.chain = MessageChain([Image("https://media.example/bot-secret/photo.png?token=private")])
    identity = await history.record_incoming(message, SID, "test")
    record = (await history.get_message(identity)).to_dict()
    assert "bot-secret" not in json.dumps(record)
    assert "token=private" not in json.dumps(record)
    image = record["chain"][0]
    assert image["file_type"] == ("unavailable" if failed else "archive")
    if failed:
        assert "file" not in image
    else:
        assert image["file"].startswith("session_media/archive/")
        assert (tmp_path / image["file"]).read_bytes() == b"remote image"
    assert not list((tmp_path / "session_media").rglob("*.download"))


@pytest.mark.anyio
@pytest.mark.parametrize("direction", ["incoming", "outgoing"])
@pytest.mark.parametrize("source_type", ["path", "base64", "data_url", "url"])
async def test_all_media_store_only_local_relative_paths(history, tmp_path, monkeypatch, direction, source_type):
    raw = b"persistent media payload"
    encoded = base64.b64encode(raw).decode("ascii")
    source_path = tmp_path / "temporary-media.bin"
    source_path.write_bytes(raw)
    source = {
        "path": str(source_path),
        "base64": "base64://" + encoded,
        "data_url": "data:application/octet-stream;base64," + encoded,
        "url": "https://media.example/file?token=temporary",
    }[source_type]

    async def download(url, path, **kwargs):
        Path(path).write_bytes(raw)

    monkeypatch.setattr("core.chat.message_history.download_file", download)
    media = MessageChain([
        Image(source), Sticker(sticker=source), Record(source), Video(source), File(source),
    ])
    chain = MessageChain([Reply("quoted", chain=media), Forward(chains=[media])])
    if direction == "incoming":
        message = incoming()
        message.chain = chain
        identity = await history.record_incoming(message, SID, "test")
    else:
        identity = await history.record_outgoing(SID, chain, platform="test", self_id="bot")
    row = (await history.get_message(identity)).to_dict()
    serialized = json.dumps(row["chain"])
    assert encoded not in serialized
    assert "https://" not in serialized
    assert "base64" not in serialized
    assert "temporary-media.bin" not in serialized
    source_path.unlink()
    paths = set()
    assert row["chain"][1] == {"type": "forward"}
    for element in row["chain"][0]["chain"]:
        relative = element["file"]
        assert element["file_type"] == "archive"
        assert relative.startswith("session_media/archive/")
        assert not Path(relative).is_absolute()
        assert (tmp_path / relative).read_bytes() == raw
        paths.add(relative)
    assert len(paths) == 1
    assert not list((tmp_path / "session_media").rglob("*.tmp"))
    assert not list((tmp_path / "session_media").rglob("*.download"))


@pytest.mark.anyio
async def test_archive_survives_session_media_cleanup(history, tmp_path):
    reference = await store_session_media(Image(PNG_DATA_URL), SID, "platform-id")
    source = tmp_path / reference["path"]
    message = incoming()
    message.chain = MessageChain([Image(str(source))])
    identity = await history.record_incoming(message, SID, "test")
    record = (await history.get_message(identity)).to_dict()
    archived = tmp_path / record["chain"][0]["file"]

    cleanup_session_media(SID, [])

    assert not source.exists()
    assert archived.read_bytes() == PNG_BYTES
    assert archived.is_relative_to(tmp_path / "session_media")


@pytest.mark.anyio
async def test_incoming_tracking_preserves_message_fields_and_releases_references(history):
    import gc
    import weakref
    from dataclasses import fields

    assert {"source", "history_id"}.isdisjoint(field.name for field in fields(KiraIMMessage))
    message = incoming("system_message")
    message.is_notice = True
    message.extra = {"plugin_data": {"retained": True}}
    attributes = dict(message.__dict__)
    identity = await history.record_incoming(message, SID, "test")
    assert message.__dict__ == attributes
    message.chain[0].text = "changed after persistence"
    assert await history.record_incoming(message, SID, "test") == identity
    row = (await history.get_message(identity)).to_dict()
    assert row["chain"][0]["text"] == "original"
    assert "source" not in row
    assert len((await history.list_messages(SID)).to_dict()["messages"]) == 1
    reference = weakref.ref(message)
    del message
    gc.collect()
    assert reference() is None
    assert not history._incoming_records


@pytest.mark.anyio
async def test_persisted_messages_keep_full_session_identity(history):
    sessions = ["adapter:dm:user", "adapter:gm:user", "other-adapter:dm:user"]
    incoming_ids = set()
    for sid in sessions:
        identity = await history.record_incoming(incoming("same-platform-id"), sid, "test")
        incoming_ids.add(identity)
        outgoing_id = await history.record_outgoing(
            sid, MessageChain([Text("reply")]), platform="test", self_id="bot")
        assert (await history.get_message(identity)).session_id == sid
        assert (await history.get_message(outgoing_id)).session_id == sid
        records = (await history.list_messages(sid)).to_dict()["messages"]
        assert {row["id"] for row in records} == {identity, outgoing_id}
        assert {row["session_id"] for row in records} == {sid}
    assert len(incoming_ids) == len(sessions)


@pytest.mark.anyio
async def test_database_links_survive_memory_edits_without_reverse_links(history):
    identity = await history.record_incoming(incoming(), SID, "test")
    message = OpenAIMessage(role="user", content="original")
    message.to_memory_dict()
    await history.link_incoming_messages(SID, message.extra["llm_message_id"], [identity])
    await history.session_manager.update_memory(SID, [message])
    edited = (await history.session_manager.get_session(SID)).content
    edited[0][0]["content"] = "edited"
    edited[0].append(copy.deepcopy(edited[0][0]))
    await history.session_manager.update_session(SID, content=edited)
    snapshot = (await history.session_manager.get_session(SID)).content
    record = await history.get_message(identity)
    assert (await history.get_linked_memory(record)) == snapshot[0][0]
    assert record.llm_message_id == message.extra["llm_message_id"]
    assert "message_ids" not in json.dumps(snapshot)
    copied = snapshot[0][1]["_extra"]["llm_message_id"]
    assert copied != message.extra["llm_message_id"]
    assert (await history.get_messages_by_llm_message_id(SID, copied)).to_dict()["messages"] == []


@pytest.mark.anyio
async def test_outgoing_link_update_is_scoped_to_session_and_direction(history):
    from core.chat.session import Session

    session = Session.from_sid(SID)
    source = await history.record_incoming(incoming(), SID, "test")
    record = await history.record_outgoing(SID, MessageChain([Text("out")]), platform="test", self_id="bot")
    await history.link_outgoing(SID, "wrong-direction", source)
    await history.link_outgoing("other:dm:user", "wrong-session", record)
    assert (await history.get_message(source)).llm_message_id is None
    assert (await history.get_message(record)).llm_message_id is None
    await history.link_outgoing(session, "assistant", record)
    linked = await history.get_messages_by_llm_message_id(session, "assistant")
    assert [item.id for item in linked.messages] == [record]


@pytest.mark.anyio
async def test_cancelled_delivery_keeps_unlinked_unknown_record(history):
    instance, target = processor(history, error=asyncio.CancelledError())
    with pytest.raises(asyncio.CancelledError):
        await instance.send_message_chain(SID, MessageChain([Text("interrupted")]))
    target.send_direct_message.assert_awaited_once()
    record, = (await history.list_messages(SID)).messages
    assert record.status == "unknown"
    assert record.llm_message_id is None


@pytest.mark.anyio
async def test_incoming_link_update_is_scoped_to_session_and_direction(history):
    source = await history.record_incoming(incoming(), SID, "test")
    other = await history.record_incoming(incoming(), "other:dm:user", "test")
    outgoing = await history.record_outgoing(
        SID, MessageChain([Text("sent")]), platform="test", self_id="bot", llm_message_id="assistant-id")
    await history.link_incoming_messages(SID, "user-id", [source, other, outgoing])
    await history.link_incoming_messages(SID, "unused", [])
    assert (await history.get_message(source)).llm_message_id == "user-id"
    assert (await history.get_message(other)).llm_message_id is None
    assert (await history.get_message(outgoing)).llm_message_id == "assistant-id"


@pytest.mark.anyio
@pytest.mark.parametrize("direction", ["incoming", "outgoing"])
async def test_forward_placeholder_does_not_archive_contents(history, tmp_path, monkeypatch, direction):
    archive = Mock()
    monkeypatch.setattr("core.chat.message_history._archive_media", archive)
    forward = Forward(
        message_id=["forward-id"],
        chains=[MessageChain([
            Text("private forwarded text"),
            Image("https://media.example/image?token=temporary"),
            Forward(chains=[MessageChain([Image("base64://aGVsbG8=")])]),
        ])],
    )
    chain = MessageChain([forward, Reply("quoted", chain=MessageChain([forward]))])
    if direction == "incoming":
        message = incoming()
        message.chain = chain
        identity = await history.record_incoming(message, SID, "test")
    else:
        identity = await history.record_outgoing(SID, chain, platform="test", self_id="bot")
    row = (await history.get_message(identity)).to_dict()
    assert row["chain"] == [
        {"type": "forward"},
        {"type": "reply", "message_id": "quoted", "message_content": None,
         "chain": [{"type": "forward"}]},
    ]
    archive.assert_not_called()
    assert not (tmp_path / "session_media").exists()
    assert forward.chains[0][0].text == "private forwarded text"
    assert len(forward.chains[0]) == 3

@pytest.mark.anyio
async def test_outgoing_history_uses_capability_bot_identity(history):
    instance, target = processor(history, KiraIMSentResult("sent-id"))
    target.bot = User("event-bot", "Event KiraAI")
    result = await instance.message_delivery.send_message_chain(
        SID, MessageChain([Text("out")]),
    )
    record = (await history.get_message(result.history_id)).to_dict()
    assert record["sender_name"] == "Event KiraAI"
    assert record["self_id"] == "event-bot"
    assert record["sender_id"] == "event-bot"


@pytest.mark.anyio
@pytest.mark.parametrize("bot", [None, User("bot"), User("bot", ""), User("bot", "  "), User("bot", 123)])
async def test_missing_bot_nickname_snapshots_active_persona_name(history, bot):
    personas = PersonaManager(history.db)
    await history.db.add_persona("first", "First Persona", "first", is_active=True)
    await history.db.add_persona("second", "Second Persona", "second")
    instance, target = processor(history, KiraIMSentResult("sent-id"), persona_mgr=personas)
    target.bot = bot
    first = await instance.send_message_chain(SID, MessageChain([Text("first")]))
    first_id = first.history_id
    assert await personas.set_active_persona("second")
    second = await instance.send_message_chain(SID, MessageChain([Text("second")]))
    first_record = (await history.get_message(first_id)).to_dict()
    second_record = (await history.get_message(second.history_id)).to_dict()
    assert first_record["sender_name"] == "First Persona"
    assert second_record["sender_name"] == "Second Persona"
    assert first_record["sender_id"] == second_record["sender_id"] == (bot.user_id if bot else None)
    assert target.send_direct_message.await_count == 2
    if bot is not None:
        assert bot.nickname in (None, "", "  ", 123)


@pytest.mark.anyio
async def test_platform_nickname_skips_persona_lookup(history):
    personas = SimpleNamespace(get_persona=AsyncMock(side_effect=AssertionError("No fallback needed")))
    instance, target = processor(history, KiraIMSentResult("sent-id"), persona_mgr=personas)
    target.bot = User("bot", "Platform KiraAI")
    result = await instance.send_message_chain(SID, MessageChain([Text("out")]))
    assert (await history.get_message(result.history_id)).sender_name == "Platform KiraAI"
    personas.get_persona.assert_not_awaited()


@pytest.mark.anyio
@pytest.mark.parametrize("persona", [None, SimpleNamespace(name=None), SimpleNamespace(name=""),
                                    SimpleNamespace(name="  "), SimpleNamespace(name=123)])
async def test_missing_persona_name_preserves_default_label(history, persona):
    personas = SimpleNamespace(get_persona=AsyncMock(return_value=persona))
    instance, target = processor(history, KiraIMSentResult("sent-id"), persona_mgr=personas)
    target.bot = User("bot")
    result = await instance.send_message_chain(SID, MessageChain([Text("out")]))
    record = (await history.get_message(result.history_id)).to_dict()
    assert result.ok and record["status"] == "sent"
    assert record["sender_id"] == "bot"
    assert record["sender_name"] is None
    target.send_direct_message.assert_awaited_once()


@pytest.mark.anyio
async def test_persona_lookup_failure_preserves_history_and_send(history):
    personas = SimpleNamespace(get_persona=AsyncMock(side_effect=RuntimeError("Lookup failed")))
    instance, target = processor(history, KiraIMSentResult("sent-id"), persona_mgr=personas)
    target.bot = User("bot")
    result = await instance.send_message_chain(SID, MessageChain([Text("out")]))
    record = (await history.get_message(result.history_id)).to_dict()
    assert result.ok and record["status"] == "sent"
    assert record["sender_name"] is None
    target.send_direct_message.assert_awaited_once()


@pytest.mark.anyio
@pytest.mark.parametrize("direction", ["incoming", "outgoing"])
async def test_lookup_history_by_platform_message_id(history, monkeypatch, direction):
    chain = MessageChain([Text("original"), Reply(
        "quoted", chain=MessageChain([Text("quoted text")]),
    )])
    if direction == "incoming":
        message = incoming("123")
        message.chain = chain
        identity = await history.record_incoming(message, SID, "test")
    else:
        identity = await history.record_outgoing(SID, chain, platform="test", self_id="bot")
        assert await history.get_message(session_id=SID, platform_message_id="123") is None
        await history.finish_outgoing(identity, status="sent", platform_message_id="123")
    list_records = AsyncMock(side_effect=AssertionError("Lookup must not paginate history"))
    monkeypatch.setattr(history.db, "list_message_records", list_records)
    record = await history.get_message(
        session_id=SID, platform_message_id=123, self_id="bot", direction=direction,
    )
    assert record.to_dict() == (await history.get_message(identity)).to_dict()
    assert isinstance(record, MessageHistoryRecord)
    assert isinstance(record.chain, MessageChain)
    assert record.platform_message_id == "123"
    assert record.to_dict()["chain"] == [
        {"type": "text", "text": "original"},
        {"type": "reply", "message_id": "quoted", "message_content": None,
         "chain": [{"type": "text", "text": "quoted text"}]},
    ]
    assert await history.get_message("123") is None
    assert await history.get_message(session_id="other:dm:user", platform_message_id="123") is None
    assert await history.get_message(session_id=SID, platform_message_id="missing") is None
    assert await history.get_message(session_id=SID, platform_message_id="123", self_id="other") is None
    list_records.assert_not_awaited()
    await history.delete_session_messages(SID)
    assert await history.get_message(session_id=SID, platform_message_id="123") is None


@pytest.mark.anyio
async def test_get_message_combines_optional_filters_and_preserves_internal_id_lookup(history, monkeypatch):
    monkeypatch.setattr("core.db.mixins.messages.time.time_ns", lambda: 1_000_000)
    first = await history.record_incoming(incoming("first", bot="first-bot"), SID, "test")
    monkeypatch.setattr("core.db.mixins.messages.time.time_ns", lambda: 2_000_000)
    second = await history.record_incoming(incoming("second", bot="second-bot"), SID, "test")
    for filters, expected in [
        ({"internal_message_id": first}, first),
        ({"session_id": SID}, second),
        ({"platform_message_id": "first"}, first),
        ({"self_id": "first-bot"}, first),
        ({"direction": "incoming"}, second),
        ({"internal_message_id": first, "session_id": SID, "platform_message_id": "first",
          "self_id": "first-bot", "direction": "incoming"}, first),
    ]:
        assert (await history.get_message(**filters)).id == expected
    assert (await history.get_message(first)).id == first
    for mismatched_filter in [
        {"session_id": "other:dm:user"},
        {"platform_message_id": "second"},
        {"self_id": "second-bot"},
        {"direction": "outgoing"},
    ]:
        assert await history.get_message(first, **mismatched_filter) is None


@pytest.mark.anyio
async def test_get_message_requires_a_filter_and_validates_direction_with_internal_id(history):
    identity = await history.record_incoming(incoming(), SID, "test")
    with pytest.raises(ValueError, match="At least one message filter"):
        await history.get_message()
    with pytest.raises(ValueError, match="At least one message filter"):
        await history.get_message(None, session_id=None, platform_message_id=None)
    with pytest.raises(ValueError, match="direction"):
        await history.get_message(identity, direction="invalid")


@pytest.mark.anyio
async def test_get_messages_supports_optional_filters_and_returns_history_records(history):
    first = await history.record_incoming(incoming("first", bot="first-bot"), SID, "test")
    second = await history.record_incoming(incoming("second", bot="first-bot"), SID, "test")
    third = await history.record_incoming(incoming("third", bot="other-bot"), "other:dm:user", "test")
    outgoing = await history.record_outgoing(
        SID, MessageChain([Text("sent")]), platform="test", self_id="first-bot",
    )
    await history.finish_outgoing(outgoing, status="sent", platform_message_id="sent-id")
    for filters, expected in [
        ({"internal_message_id": first}, {first}),
        ({"session_id": SID}, {first, second, outgoing}),
        ({"platform_message_id": "first"}, {first}),
        ({"self_id": "first-bot"}, {first, second, outgoing}),
        ({"direction": "incoming"}, {first, second, third}),
        ({"session_id": SID, "self_id": "first-bot", "direction": "incoming"}, {first, second}),
        ({"internal_message_id": outgoing, "session_id": SID, "platform_message_id": "sent-id",
          "self_id": "first-bot", "direction": "outgoing"}, {outgoing}),
    ]:
        page = await history.get_messages(**filters)
        assert {record.id for record in page.messages} == expected
        assert page.next_cursor is None
        assert page.messages[0].to_dict() == (await history.get_message(**filters)).to_dict()
        for record in page.messages:
            assert record.to_dict()["chain"] == [{"type": "text", "text": (
                "sent" if record.direction == "outgoing" else "original"
            )}]
    assert [record.id for record in (await history.get_messages(first)).messages] == [first]
    for filters in [
        {"session_id": "missing:dm:user"},
        {"platform_message_id": "missing"},
        {"internal_message_id": first, "self_id": "other-bot"},
    ]:
        assert await history.get_messages(**filters) == MessageHistoryPage()
    page = await history.get_messages(internal_message_id=first)
    page.messages[0].chain[0].text = "caller mutation"
    assert (await history.get_message(first)).chain[0].text == "original"


@pytest.mark.anyio
async def test_get_messages_passes_cursor_and_limit_to_filtered_query(history, monkeypatch):
    monkeypatch.setattr("core.db.mixins.messages.time.time_ns", lambda: 1_000_000)
    expected = {
        await history.record_incoming(incoming(str(index)), SID, "test")
        for index in range(5)
    }
    await history.record_incoming(incoming("excluded"), "other:dm:user", "test")
    found = []
    cursor = None
    while True:
        page = await history.get_messages(
            session_id=SID, self_id="bot", direction="incoming", cursor=cursor, limit=2,
        )
        found.extend(record.id for record in page.messages)
        cursor = page.next_cursor
        if cursor is None:
            break
    assert found == sorted(expected, reverse=True)
    assert len(found) == len(set(found)) == 5


@pytest.mark.anyio
@pytest.mark.parametrize("limit", [0, -1, 201])
async def test_get_messages_rejects_invalid_page_size(history, limit):
    with pytest.raises(ValueError, match="limit"):
        await history.get_messages(session_id=SID, limit=limit)


@pytest.mark.anyio
async def test_get_messages_requires_filters_and_validates_direction(history):
    with pytest.raises(ValueError, match="At least one message filter"):
        await history.get_messages()
    with pytest.raises(ValueError, match="At least one message filter"):
        await history.get_messages(cursor="not-a-filter", limit=1)
    with pytest.raises(ValueError, match="direction"):
        await history.get_messages(session_id=SID, direction="invalid")


@pytest.mark.anyio
async def test_history_record_restores_element_classes_and_keeps_archive_snapshot(history):
    from dataclasses import is_dataclass

    message = incoming()
    message.chain = MessageChain([
        Text("hello"), At("123", "Alice"), Emoji("1", "smile"), Notice("notice"), Poke("456"),
        Json({"nested": {"value": 1}}),
        Reply("quoted", "preview", MessageChain([Text("quoted text")])),
        Forward(chains=[MessageChain([Text("not archived")])], message_id="forward-id"),
    ])
    identity = await history.record_incoming(message, SID, "test")
    serialized = await history.db.get_message_record(identity)
    record = await history.get_message(session_id=SID, platform_message_id="in-1")
    assert is_dataclass(record)
    assert isinstance(record, MessageHistoryRecord)
    assert isinstance(record.chain, MessageChain)
    assert [type(element) for element in record.chain] == [
        Text, At, Emoji, Notice, Poke, Json, Reply, Forward,
    ]
    assert record.id == identity
    assert record.chain[0].text == "hello"
    assert record.chain[1].pid == "123"
    assert record.chain[1].nickname == "Alice"
    assert record.chain[2].emoji_desc == "smile"
    assert record.chain[3].text == "notice"
    assert record.chain[4].pid == "456"
    assert record.chain[5].data == {"nested": {"value": 1}}
    assert record.chain[6].message_id == "quoted"
    assert record.chain[6].message_content == "preview"
    assert isinstance(record.chain[6].chain, MessageChain)
    assert record.chain[6].chain[0].text == "quoted text"
    assert record.chain[7].chains == []
    assert record.chain[7].message_id is None
    assert record.chain[7].repr == "[Forward]"
    assert record.to_dict() == serialized
    record.chain[0].text = "runtime change"
    record.chain[5].data["nested"]["value"] = 2
    record.chain[6].chain[0].text = "runtime quote change"
    assert record.to_dict() == serialized
    exported = record.to_dict()
    exported["chain"][0]["text"] = "export mutation"
    assert record.to_dict() == serialized
    assert (await history.get_message(identity)).chain[5].data["nested"]["value"] == 1
    assert await history.db.get_message_record(identity) == serialized


@pytest.mark.anyio
@pytest.mark.parametrize("element_class", [Image, Sticker, Record, Video, File])
async def test_history_record_restores_archived_media_paths_and_metadata(history, tmp_path, element_class):
    payload = "data:application/octet-stream;base64,aGVsbG8="
    element = Sticker(sticker=payload, sticker_id="sticker-1") if element_class is Sticker else element_class(payload)
    element.name = "original.bin"
    element.size = "5"
    element.mime = "application/octet-stream"
    for name, value in [
        ("caption", "caption"), ("transcript", "transcript"), ("description", "description"),
    ]:
        if hasattr(element, name):
            setattr(element, name, value)
    message = incoming()
    message.chain = MessageChain([element])
    identity = await history.record_incoming(message, SID, "test")
    stored = await history.db.get_message_record(identity)
    page = await history.get_messages(internal_message_id=identity)
    record = page.messages[0]
    assert isinstance(record, MessageHistoryRecord)
    restored = record.chain[0]
    assert isinstance(restored, element_class)
    assert restored.file_type == "path"
    assert Path(restored.file).is_absolute()
    assert Path(restored.file).read_bytes() == b"hello"
    assert Path(restored.file) == tmp_path / stored["chain"][0]["file"]
    for name in ("name", "size", "mime", "caption", "transcript", "description", "sticker_id"):
        if hasattr(element, name):
            assert getattr(restored, name) == getattr(element, name)
    assert record.to_dict() == stored
    assert page.next_cursor is None


@pytest.mark.anyio
async def test_history_record_keeps_forward_display_and_web_json_unchanged(history):
    message = incoming()
    message.chain = MessageChain([
        Forward(chains=[MessageChain([Text("private forward")])]),
        Reply("quoted", chain=MessageChain([Forward(chains=[MessageChain([Text("private quote")])])])),
    ])
    identity = await history.record_incoming(message, SID, "test")
    record = await history.get_message(identity)
    page = await history.get_messages(internal_message_id=identity)
    for restored in [record, page.messages[0]]:
        assert isinstance(restored.chain[0], Forward)
        assert isinstance(restored.chain[1].chain[0], Forward)
        assert restored.chain[0].repr == "[Forward]"
        assert restored.chain[0].chains == []
        assert restored.chain[1].chain[0].chains == []
    routes = SessionsRoutes(FastAPI(), SimpleNamespace(message_history=history))
    response = await routes.get_message(identity)
    assert response["message"] == await history.db.get_message_record(identity)
    assert response["message"]["chain"] == [
        {"type": "forward"},
        {"type": "reply", "message_id": "quoted", "message_content": None,
         "chain": [{"type": "forward"}]},
    ]
    assert "private forward" not in json.dumps(response)
    assert "private quote" not in json.dumps(response)


@pytest.mark.anyio
@pytest.mark.parametrize("element", [
    {"type": "image", "file_type": "unavailable", "caption": "retained caption"},
    {"type": "image", "file_type": "archive", "file": "session_media/archive/" + "a" * 64},
    {"type": "file", "file_type": "archive", "file": "../../private.txt"},
    {"type": "record", "file_type": "url", "file": "https://example.com/private"},
    {"type": "unsupported", "reason": "nesting_limit"},
    {"type": "future_element"},
])
async def test_history_record_preserves_unavailable_elements_without_fetching(history, monkeypatch, element):
    download = AsyncMock(side_effect=AssertionError("History reads must not fetch media"))
    monkeypatch.setattr("core.chat.message_history.download_file", download)
    identity = await history.db.add_message_record(
        session_id=SID, platform="test", direction="incoming",
        timestamp=1, status="received", chain=[element],
    )
    record = await history.get_message(identity)
    assert isinstance(record.chain, MessageChain)
    assert isinstance(record.chain[0], ArchivedMessagePlaceholder)
    assert record.chain[0].data == element
    assert record.to_dict()["chain"] == [element]
    download.assert_not_awaited()


@pytest.mark.anyio
async def test_history_materialization_runs_outside_event_loop(history, monkeypatch):
    import threading

    import core.chat.message_history as history_module

    identity = await history.record_incoming(incoming(), SID, "test")
    loop_thread = threading.get_ident()
    restore = history_module._deserialize_message_chain
    worker_calls = []

    def checked_restore(data, **kwargs):
        assert threading.get_ident() != loop_thread
        worker_calls.append(data)
        return restore(data, **kwargs)

    monkeypatch.setattr(history_module, "_deserialize_message_chain", checked_restore)
    assert (await history.get_message(identity)).id == identity
    assert (await history.get_messages(session_id=SID)).messages[0].id == identity
    assert len(worker_calls) == 2


@pytest.mark.anyio
async def test_linked_memory_accepts_typed_history_records(history):
    identity = await history.record_incoming(incoming(), SID, "test")
    memory = OpenAIMessage(role="user", content="linked")
    memory.to_memory_dict()
    await history.link_incoming_messages(SID, memory.extra["llm_message_id"], [identity])
    await history.session_manager.update_memory(SID, [memory])
    record = await history.get_message(identity)
    assert (await history.get_linked_memory(record))["content"] == "linked"
    assert await history.get_linked_memory(record) == await history.get_linked_memory((await history.list_messages(SID)).messages[0])


@pytest.mark.anyio
async def test_typed_history_preserves_http_json_and_nested_media_download(history, tmp_path, monkeypatch):
    from httpx import ASGITransport, AsyncClient

    from webui.routes.auth import require_auth

    monkeypatch.setattr("webui.routes.sessions.get_data_path", lambda: tmp_path)
    payload = b"\x89PNG\r\n\x1a\n" + b"image content"
    source = tmp_path / "source.png"
    source.write_bytes(payload)
    message = incoming()
    message.chain = MessageChain([
        Forward(chains=[MessageChain([Text("private forwarded content")])]),
        Reply("quoted", chain=MessageChain([Image(str(source), mime="image/png")])),
    ])
    identity = await history.record_incoming(message, SID, "test")
    stored = await history.db.get_message_record(identity)
    source.unlink()
    app = FastAPI()
    routes = SessionsRoutes(app, SimpleNamespace(message_history=history))
    routes.register()
    app.dependency_overrides[require_auth] = lambda: "admin"
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get(f"/api/messages/{identity}")
        media = await client.get(f"/api/messages/{identity}/media", params={"element_path": "1.0"})
    assert response.status_code == 200
    assert response.json() == {"message": stored, "memory": None}
    assert response.json()["message"]["chain"][0] == {"type": "forward"}
    assert "_serialized_chain" not in response.text
    assert "private forwarded content" not in response.text
    assert str(tmp_path) not in response.text
    assert media.status_code == 200
    assert media.content == payload
    assert media.headers["content-type"] == "image/png"


@pytest.mark.anyio
async def test_message_history_page_exports_archive_snapshots_and_preserves_pagination(history):
    from dataclasses import is_dataclass

    ids = {
        await history.record_incoming(incoming("first"), SID, "test"),
        await history.record_incoming(incoming("second"), SID, "test"),
    }
    page = await history.get_messages(session_id=SID, limit=1)
    assert is_dataclass(page)
    assert isinstance(page, MessageHistoryPage)
    assert isinstance(page.messages[0], MessageHistoryRecord)
    assert isinstance(page.messages[0].chain, MessageChain)
    assert page.next_cursor == page.messages[0].id
    assert page.to_dict() == await history.db.list_message_records(SID, limit=1)
    exported = page.to_dict()
    exported["messages"][0]["chain"][0]["text"] = "caller mutation"
    assert page.messages[0].chain[0].text == "original"
    assert page.to_dict()["messages"][0]["chain"][0]["text"] == "original"
    next_page = await history.get_messages(session_id=SID, limit=1, cursor=page.next_cursor)
    assert isinstance(next_page, MessageHistoryPage)
    assert next_page.next_cursor is None
    assert {page.messages[0].id, next_page.messages[0].id} == ids
    empty = await history.get_messages(session_id="missing:dm:user")
    assert isinstance(empty, MessageHistoryPage)
    assert empty.messages == []
    assert empty.next_cursor is None
    assert empty.to_dict() == {"messages": [], "next_cursor": None}
    other_empty = MessageHistoryPage()
    empty.messages.append(page.messages[0])
    assert other_empty.messages == []


@pytest.mark.anyio
async def test_all_history_page_queries_return_typed_records(history):
    identities = [
        await history.record_incoming(incoming(str(index)), SID, "test")
        for index in range(3)
    ]
    await history.link_incoming_messages(SID, "memory-id", identities[:2])
    for query, expected_ids, llm_id in [
        (history.get_messages(session_id=SID), set(identities), None),
        (history.list_messages(SID), set(identities), None),
        (history.list_messages(SID, llm_message_id="memory-id"), set(identities[:2]), "memory-id"),
        (history.get_messages_by_llm_message_id(SID, "memory-id"), set(identities[:2]), "memory-id"),
    ]:
        page = await query
        assert isinstance(page, MessageHistoryPage)
        assert {record.id for record in page.messages} == expected_ids
        assert all(isinstance(record, MessageHistoryRecord) for record in page.messages)
        assert all(isinstance(record.chain, MessageChain) for record in page.messages)
        assert page.to_dict() == await history.db.list_message_records(SID, llm_message_id=llm_id)
    first = await history.get_messages_by_llm_message_id(SID, "memory-id", limit=1)
    second = await history.get_messages_by_llm_message_id(SID, "memory-id", limit=1, cursor=first.next_cursor)
    assert {first.messages[0].id, second.messages[0].id} == set(identities[:2])
    assert second.next_cursor is None
    assert await history.list_messages("missing:dm:user") == MessageHistoryPage()
    assert await history.get_messages_by_llm_message_id(SID, "missing") == MessageHistoryPage()


@pytest.mark.anyio
async def test_history_session_summaries_are_typed(history):
    """Session summaries support target filtering without changing unfiltered typed results."""
    await history.record_incoming(incoming("one"), SID, "test")
    await history.record_incoming(incoming("two"), SID, "test")
    await history.record_incoming(incoming("three"), "other:dm:user", "test")
    sessions = await history.list_sessions()
    assert all(isinstance(session, MessageHistorySession) for session in sessions)
    assert {session.session_id: session.message_count for session in sessions} == {
        SID: 2, "other:dm:user": 1,
    }
    assert [session.to_dict() for session in sessions] == await history.db.list_message_sessions()
    filtered = await history.list_sessions(session_id=SID)
    assert [session.to_dict() for session in filtered] == [{"session_id": SID, "message_count": 2}]
    assert [session.to_dict() for session in filtered] == await history.db.list_message_sessions(session_id=SID)
    assert await history.list_sessions(session_id="missing:dm:user") == []
    assert await history.db.list_message_sessions(session_id="missing:dm:user") == []


@pytest.mark.anyio
async def test_webui_adapts_typed_history_pages_to_existing_json(history):
    from httpx import ASGITransport, AsyncClient

    from webui.routes.auth import require_auth

    first_id = await history.record_incoming(incoming("one"), SID, "test")
    await history.record_incoming(incoming("two"), SID, "test")
    await history.link_incoming_messages(SID, "memory-id", [first_id])
    app = FastAPI()
    routes = SessionsRoutes(app, SimpleNamespace(message_history=history))
    routes.register()
    app.dependency_overrides[require_auth] = lambda: "admin"
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        first = await client.get("/api/messages", params={"session_id": SID, "limit": 1})
        first_json = first.json()
        second = await client.get("/api/messages", params={
            "session_id": SID, "limit": 1, "cursor": first_json["next_cursor"],
        })
        linked = await client.get("/api/messages", params={
            "session_id": SID, "llm_message_id": "memory-id",
        })
        empty = await client.get("/api/messages", params={"session_id": "missing:dm:user"})
    assert first.status_code == second.status_code == linked.status_code == empty.status_code == 200
    assert first_json == await history.db.list_message_records(SID, limit=1)
    assert second.json() == await history.db.list_message_records(
        SID, limit=1, cursor=first_json["next_cursor"],
    )
    assert linked.json() == await history.db.list_message_records(SID, llm_message_id="memory-id")
    assert empty.json() == {"messages": [], "next_cursor": None}
    assert all("_serialized_chain" not in response.text for response in [first, second, linked, empty])
