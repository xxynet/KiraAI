import asyncio
import itertools
import json
import threading
from datetime import timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from core.plugin.builtin_plugins.session_tools.main import SessionPlugin
from tests.adapter.test_message_history import SID, history, incoming

OTHER = "custom-instance:gm:channel:123"


def session_result(output):
    if output.startswith("Error: "):
        return {"error": output.removeprefix("Error: ")}
    header, separator, messages = output.partition("\n\n")
    result = {}
    for line in header.split("\n"):
        key, _, value = line.partition(": ")
        if key in {"context_chunk_count", "history_count"}:
            value = int(value)
        result[key] = None if value == "None" else value
    if separator:
        result["messages"] = [] if messages == "No matching messages." else messages.split("\n")
    return result


@pytest.fixture
def session_plugin(history):
    capability = SimpleNamespace(is_allowed=Mock(return_value=True))
    adapter = SimpleNamespace(get_capability=Mock(return_value=capability))
    ctx = SimpleNamespace(
        session_mgr=history.session_manager,
        message_history=history,
        adapter_mgr=SimpleNamespace(get_adapter=Mock(return_value=adapter)),
        publish_notice=AsyncMock(),
        get_timezone=lambda: timezone(timedelta(hours=8)),
    )
    return SessionPlugin(ctx, {})


async def archive_text(history, text, identity, *, sid=SID):
    message = incoming(identity)
    message.chain[0].text = text
    return await history.record_incoming(message, sid, "test")


@pytest.mark.anyio
async def test_session_view_metadata_and_counts_without_exposing_memory(session_plugin, history, monkeypatch):
    """Distinguish retained messages from context chunks while keeping detail responses compact."""
    await history.session_manager.update_session(
        SID, title="会话标题", description="会话描述",
        content=[
            [{"role": "user", "content": "private memory"}, {"role": "assistant", "content": "context reply"}],
            [{"role": "assistant", "content": "reply"}],
        ],
        data={"private_extension": "must not return"},
    )
    await archive_text(history, "first message", "one")
    await history.record_outgoing(SID, incoming().chain, platform="test", self_id="bot")
    get_session = AsyncMock(wraps=history.session_manager.get_session)
    monkeypatch.setattr(history.session_manager, "get_session", get_session)

    result = session_result(await session_plugin.session_view(SimpleNamespace(sid=SID)))

    assert result["title"] == "会话标题" and result["description"] == "会话描述"
    assert result["history_count"] == 2 and result["context_chunk_count"] == 2
    assert result["created_at"].endswith("+08:00")
    assert result["updated_at"] >= result["created_at"]
    assert set(result) == {
        "session_id", "title", "description", "created_at", "updated_at",
        "context_chunk_count", "history_count",
    }
    assert "private memory" not in json.dumps(result) and "private_extension" not in result
    get_session.assert_awaited_once_with(SID, include_content=False)
    session_plugin.ctx.adapter_mgr.get_adapter.assert_not_called()


@pytest.mark.anyio
async def test_history_only_session_is_queryable_but_excluded_from_prompt(session_plugin, history):
    """Explicit archive reads remain possible without adding archive-only sessions to model prompts."""
    archived_sid = "archive-only:dm:user"
    await archive_text(history, "retained message", "one", sid=archived_sid)
    result = session_result(await session_plugin.session_view(SimpleNamespace(sid=archived_sid)))
    assert result["history_count"] == 1 and result["context_chunk_count"] == 0
    assert result["created_at"] is None and result["updated_at"] is None
    prompt = await session_plugin.get_session_list_prompt()
    assert archived_sid not in prompt and SID in prompt
    assert await history.session_manager.get_session(archived_sid) is None


@pytest.mark.anyio
async def test_sessions_prompt_excludes_subagent_sessions(session_plugin, history, monkeypatch):
    from core.prompt_manager import Prompt
    from core.provider import LLMRequest

    parent = await history.session_manager.get_session(SID)
    child = await history.session_manager.create_subagent_session(
        title="Delegated task",
        parent_id=parent.internal_id,
    )
    standalone = await history.session_manager.create_subagent_session(title="Standalone task")
    list_sessions = AsyncMock(wraps=history.db.list_chat_sessions)
    monkeypatch.setattr(history.db, "list_chat_sessions", list_sessions)
    prompt = Prompt("# Sessions\n", name="sessions")
    request = LLMRequest(system_prompt=[prompt])

    await session_plugin.inject_session_prompt(SimpleNamespace(sid=SID), request)

    list_sessions.assert_awaited_once_with(
        include_content=False, kind="im", search="", recent_first=True,
        offset=0, limit=10,
    )
    assert SID in prompt.content
    listing = await session_plugin.session_list(SimpleNamespace(sid=SID))
    for session in (child, standalone):
        assert session.sid not in listing
        assert session.sid not in prompt.content
        assert session.session_title not in prompt.content


@pytest.mark.anyio
async def test_recent_prompt_and_session_list_search(session_plugin, history, monkeypatch):
    event = SimpleNamespace(sid=SID)
    clock = itertools.count(4_000_000_000)
    monkeypatch.setattr("core.db.mixins.sessions.time", SimpleNamespace(time=lambda: next(clock)))
    ids = [f"test:dm:user{i:02}" for i in range(12)]
    for index, sid in enumerate(ids):
        await history.db.save_chat_session(
            sid, title=f"Topic_%{index}" if index < 2 else "Straße",
            description="private", data={"secret": 1},
        )
    await history.db.save_chat_session("test:dm:bad", data=42)
    await history.db.save_chat_session("invalid", title="invalid")
    prompt = await session_plugin.get_session_list_prompt()
    assert "session_list" in prompt
    assert [line.split("(")[0] for line in prompt.splitlines()[1:]] == ids[:1:-1]
    page = json.loads(await session_plugin.session_list(event, limit=10))
    assert [row["session_id"] for row in page["sessions"]] == ids[:1:-1]
    assert page["next_offset"] == 10
    assert len(json.loads(await session_plugin.session_list(event, query="STRASSE"))["sessions"]) == 10
    page = json.loads(await session_plugin.session_list(event, query=" TOPIC_% ", limit=1))
    assert page == {"sessions": [{"session_id": ids[1], "title": "Topic_%1"}], "next_offset": 1}
    page = json.loads(await session_plugin.session_list(event, query="topic_%", limit=1, offset=1))
    assert page == {"sessions": [{"session_id": ids[0], "title": "Topic_%0"}], "next_offset": None}
    assert json.loads(await session_plugin.session_list(event, query="USER00")) == page
    assert json.loads(await session_plugin.session_list(event, query="private")) == {
        "sessions": [], "next_offset": None,
    }
    for kwargs in ({"limit": True}, {"limit": 101}, {"offset": -1}, {"query": 2}):
        assert (await session_plugin.session_list(event, **kwargs)).startswith("Error:")


@pytest.mark.anyio
async def test_nonexistent_session_has_empty_history_and_no_metadata(session_plugin, history):
    """Read-only tools must not create sessions when no matching history or metadata exists."""
    sid = "nonexistent:dm:user"
    event = SimpleNamespace(sid=sid)
    assert session_result(await session_plugin.session_view(event)) == {"error": "Session not found"}
    assert session_result(await session_plugin.get_message_history(event)) == {
        "session_id": sid, "messages": [], "next_cursor": None,
    }
    assert await history.session_manager.get_session(sid) is None


@pytest.mark.anyio
async def test_keyword_search_precedes_pagination_and_scopes_direction(session_plugin, history, monkeypatch):
    """Older matches remain discoverable across batches without leaking other sessions."""
    clock = itertools.count(1_000_000_000, 1_000_000)
    monkeypatch.setattr("core.db.mixins.messages.time.time_ns", lambda: next(clock))
    expected = []
    for index in range(215):
        text = "中文 Match_100% \\ literal" if index in {0, 105, 210} else "unrelated"
        await archive_text(history, text, str(index))
        if index in {0, 105, 210}:
            expected.append(str(index))
    await archive_text(history, "中文 Match_100% \\ literal", "other", sid=OTHER)
    await history.record_outgoing(SID, incoming().chain, platform="test", self_id="bot")
    event = SimpleNamespace(sid=SID)
    found, cursor = [], None
    for _ in range(4):
        page = session_result(await session_plugin.get_message_history(
            event, keyword="中文 match_100%", direction="incoming", limit=1, cursor=cursor,
        ))
        found.extend(row.split("[message_id: ", 1)[1].split("]", 1)[0] for row in page["messages"])
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert found == list(reversed(expected))
    assert cursor is None
    assert not (await history.get_messages(session_id=SID, keyword="absent")).messages
    assert len((await history.get_messages(session_id=SID, keyword="", limit=200)).messages) == 200


@pytest.mark.anyio
async def test_search_visible_unicode_nested_and_media_text_not_storage_metadata(history):
    """Search visible Unicode content while excluding archive paths and routing metadata."""
    record = await archive_text(history, "replace", "one")
    from sqlalchemy import update

    from core.db.models import MessageRecord

    chain = [
        {"type": "text", "text": "Straße"},
        {"type": "reply", "message_id": "hidden-reference", "chain": [{"type": "text", "text": "引用内容"}]},
        {"type": "image", "description": "月亮", "file": "session_media/archive/private-path", "file_type": "archive"},
        {"type": "record", "transcript": "语音转写"},
        {"type": "json", "data": {"visible": "卡片正文"}},
    ]
    async with history.db.db.transaction() as session:
        await session.execute(update(MessageRecord).where(MessageRecord.id == record).values(
            chain=chain, sender_name="hidden-sender",
        ))
    for keyword in ("STRASSE", "引用内容", "月亮", "语音转写", "卡片正文"):
        assert [row.id for row in (await history.get_messages(session_id=SID, keyword=keyword)).messages] == [record]
    for keyword in ("private-path", "hidden-reference", "hidden-sender", "file_type", "archive"):
        assert not (await history.get_messages(session_id=SID, keyword=keyword)).messages


@pytest.mark.anyio
async def test_history_tool_omits_media_paths_without_changing_archive(session_plugin, history):
    """Tool projections remove nested storage paths without changing the retained snapshot."""
    from sqlalchemy import update

    from core.db.models import MessageRecord

    record = await archive_text(history, "replace", "one")
    chain = [{"type": "reply", "chain": [
        {"type": "image", "description": "月亮", "file": "session_media/archive/private-path", "file_type": "archive"},
    ]}]
    async with history.db.db.transaction() as session:
        await session.execute(update(MessageRecord).where(MessageRecord.id == record).values(chain=chain))
    result = await session_plugin.get_message_history(SimpleNamespace(sid=SID), keyword="月亮")
    assert "private-path" not in result
    assert "[Image 月亮]" in session_result(result)["messages"][0]
    assert (await history.get_message(record)).to_dict()["chain"] == chain


@pytest.mark.anyio
async def test_search_cursor_must_match_session_keyword_and_direction(history):
    """Continuation cursors must identify records matching the active session and filters."""
    first = await archive_text(history, "alpha", "one")
    other = await archive_text(history, "beta", "two", sid=OTHER)
    for filters in (
        {"keyword": "beta", "cursor": first},
        {"keyword": "alpha", "cursor": other},
        {"direction": "outgoing", "cursor": first},
        {"keyword": "alpha", "cursor": "missing"},
    ):
        with pytest.raises(ValueError, match="cursor"):
            await history.get_messages(session_id=SID, **filters)


@pytest.mark.anyio
@pytest.mark.parametrize("options", [
    {"keyword": 1}, {"keyword": "x" * 201}, {"limit": True}, {"limit": 1.5},
    {"limit": 0}, {"limit": 201}, {"direction": "invalid"}, {"cursor": 123}, {"cursor": ""},
])
async def test_history_tool_validates_arguments(session_plugin, options):
    """Invalid pagination and filter values produce readable tool errors."""
    result = session_result(await session_plugin.get_message_history(SimpleNamespace(sid=SID), **options))
    assert "error" in result


@pytest.mark.anyio
@pytest.mark.parametrize("tool_name", ["session_view", "get_message_history"])
@pytest.mark.parametrize("target", ["", "missing", "x:feed:123", "x:dm:", 123, OTHER])
async def test_invalid_or_unauthorized_targets_never_query(session_plugin, tool_name, target, monkeypatch):
    """Reject invalid routes and unauthorized callers before querying session data."""
    get_session = AsyncMock()
    get_messages = AsyncMock()
    history_sessions = AsyncMock()
    monkeypatch.setattr(session_plugin.ctx.session_mgr, "get_session", get_session)
    monkeypatch.setattr(session_plugin.ctx.message_history, "get_messages", get_messages)
    monkeypatch.setattr(session_plugin.ctx.message_history, "list_sessions", history_sessions)
    result = session_result(await getattr(session_plugin, tool_name)(SimpleNamespace(sid=SID), target=target))
    assert "error" in result
    get_session.assert_not_awaited()
    get_messages.assert_not_awaited()
    history_sessions.assert_not_awaited()


@pytest.mark.anyio
@pytest.mark.parametrize("mode,sessions,allowed", [
    ("allow_list", [SID], True), ("allow_list", [OTHER], False),
    ("deny_list", [], True), ("deny_list", [SID], False),
    ("invalid", [], False),
])
async def test_cross_session_read_uses_calling_session_permission(session_plugin, history, mode, sessions, allowed):
    """Cross-session access applies the configured policy to the caller rather than the target."""
    session_plugin.plugin_cfg = {"cross_session_read": {"permission_mode": mode, "session_list": sessions}}
    await archive_text(history, "target history", "target", sid=OTHER)
    event = SimpleNamespace(sid=SID)
    result = session_result(await session_plugin.get_message_history(event, target=OTHER))
    metadata = session_result(await session_plugin.session_view(event, target=OTHER))
    assert ("error" not in result) is allowed
    assert ("error" not in metadata) is allowed
    if allowed:
        assert result["session_id"] == OTHER
        assert "[message_id: target]" in result["messages"][0]
        assert result["messages"][0].endswith(" | target history")
        assert metadata["history_count"] == 1
        capability = session_plugin.ctx.adapter_mgr.get_adapter.return_value.get_capability.return_value
        capability.is_allowed.assert_called_with("channel:123", permission="im.group.receive")


@pytest.mark.anyio
@pytest.mark.parametrize("failure", ["missing_adapter", "no_im", "denied"])
async def test_cross_session_read_also_respects_adapter_policy(session_plugin, failure):
    """Caller authorization alone cannot bypass the target adapter receive policy."""
    session_plugin.plugin_cfg = {"cross_session_read": {
        "session_list": [SID], "target_permission_mode": "allow_list", "target_session_list": [OTHER],
    }}
    lookup = session_plugin.ctx.adapter_mgr.get_adapter
    if failure == "missing_adapter":
        lookup.return_value = None
    elif failure == "no_im":
        lookup.return_value.get_capability.side_effect = ValueError("not supported")
    else:
        lookup.return_value.get_capability.return_value.is_allowed.return_value = False
    for method in (session_plugin.get_message_history, session_plugin.session_view):
        assert "error" in session_result(await method(SimpleNamespace(sid=SID), target=OTHER))


@pytest.mark.anyio
async def test_request_local_history_tools_log_arguments_and_results(session_plugin, monkeypatch):
    """Request-local tools preserve the existing argument and result logging behavior."""
    from core.agent import tool_executor
    from core.agent.func_tool_manager import FuncToolManager
    from core.plugin.handlers import event_handler_reg
    from core.plugin.component_bindings import PluginComponentBindings
    from core.provider import LLMRequest, LLMResponse

    manager = FuncToolManager()
    owner = SimpleNamespace(
        ctx=SimpleNamespace(tool_mgr=manager),
        plugin_instances={"kira_session_plugin": session_plugin},
    )
    PluginComponentBindings(owner).register_declared("kira_session_plugin", "tool")
    tools = manager.build_tool_set()
    assert "session_view" not in tools
    await session_plugin.inject_session_prompt(SimpleNamespace(sid=SID), LLMRequest(tool_set=tools))
    assert all(name in tools for name in ("session_view", "search_messages", "read_messages", "session_send"))
    monkeypatch.setattr(event_handler_reg, "get_handlers", lambda **kwargs: [])
    log = Mock()
    monkeypatch.setattr(tool_executor.tool_logger, "info", log)
    await archive_text(session_plugin.ctx.message_history, "history-keyword", "one")
    response = LLMResponse("")
    response.tool_calls = [{"id": "query", "function": {
        "name": "search_messages", "arguments": '{"query": "history-keyword"}',
    }}]
    await manager.execute_tool(SimpleNamespace(sid=SID, is_stopped=False), response, tools)
    assert "history-keyword" in response.tool_results[0]["content"]
    log.assert_any_call("search_messages args: {'query': 'history-keyword'}")
    assert log.call_args.args == (f"tool_result: {response.tool_results[0]['content']}",)

def test_session_tools_config_schema_has_matching_english_and_chinese_fields():
    """Plugin configuration fields remain parseable and have matching English and Chinese labels."""
    from pathlib import Path

    from core.config.config_field import build_fields

    root = Path(__file__).resolve().parents[2] / "core/plugin/builtin_plugins/session_tools"
    schema = json.loads((root / "schema.json").read_text(encoding="utf-8"))
    assert len(build_fields(schema)) == 4
    send_fields = schema["cross_session_send"]["fields"]
    assert send_fields["max_transfers"]["default"] == 8
    assert send_fields["repeat_window_seconds"]["default"] == 300
    cross_fields = schema["cross_session_read"]["fields"]
    assert cross_fields["permission_mode"]["default"] == "allow_list"
    assert cross_fields["target_permission_mode"]["default"] == "deny_list"
    assert cross_fields["target_session_list"]["default"] == []
    for key in ("enable_session_view", "enable_get_message_history"):
        assert schema[key]["type"] == "switch"
        assert schema[key]["default"] is True

    def validate(fields):
        """Require localized display text recursively for every configuration field."""
        for field in fields.values():
            assert {"name", "hint"} <= field.keys()
            assert set(field["locales"]["zh"]) == {"name", "hint"}
            if "fields" in field:
                validate(field["fields"])

    validate(schema)
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    for field in ("display_name", "description"):
        assert field in manifest and field in manifest["locales"]["zh"]

@pytest.mark.anyio
async def test_session_view_counts_only_target_context_without_loading_bodies(session_plugin, history, monkeypatch):
    """A detail request must count its target's chunks without scanning all session contexts."""
    from sqlalchemy import event

    await history.session_manager.update_session(SID, content=[
        [{"role": "user", "content": "one"}, {"role": "assistant", "content": "two"}],
        [{"role": "user", "content": "three"}],
    ])
    await history.session_manager.update_session(OTHER, content=[[{"role": "user", "content": "other"}]] * 5)
    await archive_text(history, "one", "first")
    await archive_text(history, "two", "second")
    await archive_text(history, "other", "third", sid=OTHER)
    count_spy = AsyncMock(wraps=history.session_manager.get_session_message_counts)
    monkeypatch.setattr(history.session_manager, "get_session_message_counts", count_spy)
    queries = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        queries.append([column[0] for column in cursor.description])

    engine = history.db.db.engine.sync_engine
    event.listen(engine, "after_cursor_execute", capture)
    try:
        result = session_result(await session_plugin.session_view(SimpleNamespace(sid=SID)))
    finally:
        event.remove(engine, "after_cursor_execute", capture)

    assert result["context_chunk_count"] == result["history_count"] == 2
    count_spy.assert_awaited_once_with(SID)
    assert all("content" not in columns and "chain" not in columns for columns in queries)
    assert await history.session_manager.get_session_message_counts() == {SID: 2, OTHER: 5}


@pytest.mark.anyio
async def test_mention_search_matches_nickname_without_matching_numeric_id(history):
    """Mention identifiers stay excluded while user-facing nicknames remain searchable."""
    from core.chat.message_elements import At
    from core.chat.message_utils import MessageChain

    message = incoming("mention")
    message.chain = MessageChain([At("12345678901234567890", "Alice"), At("98765432109876543210")])
    record = await history.record_incoming(message, SID, "test")
    assert [item.id for item in (await history.get_messages(session_id=SID, keyword="alice")).messages] == [record]
    for keyword in ("12345678901234567890", "98765432109876543210"):
        assert not (await history.get_messages(session_id=SID, keyword=keyword)).messages


@pytest.mark.anyio
@pytest.mark.parametrize("chain,matched", [
    ([None, "broken", {"type": "text", "text": "needle"}], True),
    ([{"type": []}, {"type": "text", "text": "needle"}], True),
    ([{"type": "reply", "chain": [None, {"type": "text", "text": "needle"}]}], True),
    ([{"type": "reply", "chain": 42}], False),
    ([{"type": "json", "data": None}, {"type": "text", "text": "needle"}], True),
    ([{"type": "json", "data": []}, {"type": "text", "text": "needle"}], True),
    ([{"type": "json", "data": "invalid"}, {"type": "text", "text": "needle"}], True),
    ([{"type": "json", "data": 42}, {"type": "text", "text": "needle"}], True),
    ([{"type": "reply", "chain": [{"type": "json", "data": None}]}, {"type": "text", "text": "needle"}], True),
    (None, False),
    ({"invalid": "chain"}, False),
])
async def test_malformed_archive_is_readable_and_does_not_block_later_matches(session_plugin, history, chain, matched):
    """Search, restoration and tool projection tolerate bad elements without rewriting archives."""
    from sqlalchemy import update

    from core.db.models import MessageRecord

    bad_record = await archive_text(history, "replace", "malformed")
    good_record = await archive_text(history, "needle", "valid")
    async with history.db.db.transaction() as session:
        await session.execute(update(MessageRecord).where(MessageRecord.id == bad_record).values(chain=chain))

    page = await history.get_messages(session_id=SID, keyword="needle")
    expected = {good_record, bad_record} if matched else {good_record}
    assert {record.id for record in page.messages} == expected
    result = session_result(await session_plugin.get_message_history(SimpleNamespace(sid=SID), keyword="needle"))
    expected_platform_ids = {"valid", "malformed"} if matched else {"valid"}
    assert {line.split("[message_id: ", 1)[1].split("]", 1)[0] for line in result["messages"]} == expected_platform_ids

    unfiltered = session_result(await session_plugin.get_message_history(SimpleNamespace(sid=SID)))
    assert {line.split("[message_id: ", 1)[1].split("]", 1)[0] for line in unfiltered["messages"]} == {"malformed", "valid"}
    assert (await history.get_message(bad_record)).to_dict()["chain"] == chain
    assert not (await history.get_messages(session_id=SID, keyword="not found")).messages


@pytest.mark.anyio
@pytest.mark.parametrize("cancel_count", [1, 2, 4])
async def test_keyword_search_concurrency_and_cancellation_keep_unfiltered_reads_available(history, monkeypatch, cancel_count):
    """Cancelled scans retain their slot until matching finishes; queued scans cannot consume connections."""
    from sqlalchemy import event

    from core.db.mixins import messages

    await archive_text(history, "needle", "one")
    original = messages._message_chain_matches
    loop = asyncio.get_running_loop()
    both_started = asyncio.Event()
    release = threading.Event()
    lock = threading.Lock()
    active = 0
    maximum = 0
    queries = []

    def blocking_match(chain, keyword, *, depth=0):
        nonlocal active, maximum
        with lock:
            active += 1
            maximum = max(maximum, active)
            if active == 2:
                loop.call_soon_threadsafe(both_started.set)
        try:
            if not release.wait(10):
                raise TimeoutError("Test did not release the search workers")
            return original(chain, keyword, depth=depth)
        finally:
            with lock:
                active -= 1

    def capture(conn, cursor, statement, parameters, context, executemany):
        queries.append(statement)

    monkeypatch.setattr(messages, "_message_chain_matches", blocking_match)
    engine = history.db.db.engine.sync_engine
    event.listen(engine, "before_cursor_execute", capture)
    tasks = [asyncio.create_task(history.get_messages(session_id=SID, keyword="needle")) for _ in range(6)]
    try:
        await asyncio.wait_for(both_started.wait(), timeout=5)
        assert len(queries) == 2
        tasks[-1].cancel()
        with pytest.raises(asyncio.CancelledError):
            await tasks[-1]
        for _ in range(cancel_count):
            tasks[0].cancel()
            await asyncio.sleep(0)
            await asyncio.sleep(0)
            assert not tasks[0].done()
            assert len(queries) == 2

        page = await asyncio.wait_for(history.get_messages(session_id=SID), timeout=2)
        assert len(page.messages) == 1
        release.set()
        results = await asyncio.wait_for(asyncio.gather(*tasks, return_exceptions=True), timeout=5)
        assert isinstance(results[0], asyncio.CancelledError)
        assert isinstance(results[-1], asyncio.CancelledError)
        assert all(len(result.messages) == 1 for result in results[1:-1])
        assert maximum == 2
    finally:
        release.set()
        await asyncio.gather(*tasks, return_exceptions=True)
        event.remove(engine, "before_cursor_execute", capture)


@pytest.mark.anyio
async def test_keyword_search_failure_releases_shared_slots(history, monkeypatch):
    """Matching failures must release database resources and search slots for later calls."""
    from core.db.mixins import messages

    await archive_text(history, "needle", "one")
    original = messages._message_chain_matches

    def fail_match(chain, keyword, *, depth=0):
        raise ValueError("invalid archive")

    monkeypatch.setattr(messages, "_message_chain_matches", fail_match)
    results = await asyncio.wait_for(asyncio.gather(
        *(history.get_messages(session_id=SID, keyword="needle") for _ in range(4)),
        return_exceptions=True,
    ), timeout=5)
    assert all(isinstance(result, ValueError) for result in results)
    monkeypatch.setattr(messages, "_message_chain_matches", original)
    assert len((await asyncio.wait_for(history.get_messages(session_id=SID, keyword="needle"), timeout=5)).messages) == 1

@pytest.mark.anyio
@pytest.mark.parametrize("worker_fails", [False, True])
async def test_matching_worker_drains_after_repeated_cancel_and_preserves_original_cancel(monkeypatch, worker_fails):
    """Repeated cancellation cannot finish the waiter while its worker still runs."""
    from core.db.mixins import messages

    loop = asyncio.get_running_loop()
    started = asyncio.Event()
    finished = asyncio.Event()
    release = threading.Event()

    def blocking_match(chain, keyword, *, depth=0):
        loop.call_soon_threadsafe(started.set)
        try:
            if not release.wait(10):
                raise TimeoutError("Test did not release its worker")
            if worker_fails:
                raise ValueError("Worker failed while cancellation was draining")
            return True
        finally:
            loop.call_soon_threadsafe(finished.set)

    monkeypatch.setattr(messages, "_message_chain_matches", blocking_match)
    cancellations = []

    async def run_match():
        try:
            return await messages._matching_message_records([SimpleNamespace(chain=[])], "needle")
        except asyncio.CancelledError as exc:
            cancellations.append(exc.args)
            raise

    task = asyncio.create_task(run_match())
    try:
        await asyncio.wait_for(started.wait(), timeout=5)
        for reason in ("original cancellation", "second cancellation", "third cancellation"):
            task.cancel(reason)
            await asyncio.sleep(0)
            await asyncio.sleep(0)
            assert not task.done()
            assert not finished.is_set()

        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert cancellations == [("original cancellation",)]
        await asyncio.wait_for(finished.wait(), timeout=5)
    finally:
        release.set()
        await asyncio.gather(task, return_exceptions=True)
        await asyncio.wait_for(finished.wait(), timeout=5)


@pytest.mark.parametrize("payload", [None, [], "invalid", 42])
def test_invalid_json_payload_uses_placeholder_without_rewriting_snapshot(payload):
    """Invalid JSON payloads remain inspectable instead of failing the history page."""
    from core.chat.message_elements import ElementType
    from core.chat.message_history import (
        ArchivedMessagePlaceholder,
        _deserialize_message_chain,
    )

    snapshot = [{"type": "json", "data": payload}]
    restored = _deserialize_message_chain(snapshot)
    assert isinstance(restored[0], ArchivedMessagePlaceholder)
    assert restored[0].type == ElementType.Json
    assert restored[0].data == {"type": "json", "data": payload}
    assert snapshot == [{"type": "json", "data": payload}]

@pytest.mark.anyio
@pytest.mark.parametrize("parts,keyword", [
    (["hello", " world"], "hello world"),
    (["he", "llo", "", " ", "world"], "HELLO WORLD"),
    (["跨", "会话", "搜索"], "跨会话"),
    (["Stra", "ße"], "STRASSE"),
])
@pytest.mark.parametrize("quoted", [False, True])
async def test_adjacent_text_segments_have_equivalent_keyword_search_and_pagination(
    session_plugin, history, parts, keyword, quoted,
):
    """Visible text must match identically before and after adjacent segment splitting."""
    from core.chat.message_elements import Reply, Text
    from core.chat.message_utils import MessageChain

    expected = {}
    for label, segments in (("single", ["".join(parts)]), ("split", parts)):
        chain = MessageChain([Text(part) for part in segments])
        if quoted:
            chain = MessageChain([Reply("quoted-message", chain=chain)])
        message = incoming(label)
        message.chain = chain
        identity = await history.record_incoming(message, SID, "test")
        expected[identity] = (await history.get_message(identity)).to_dict()["chain"]

    found = []
    cursor = None
    for _ in range(3):
        page = session_result(await session_plugin.get_message_history(
            SimpleNamespace(sid=SID), keyword=keyword, limit=1, cursor=cursor,
        ))
        for message in page["messages"]:
            label = message.split("[message_id: ", 1)[1].split("]", 1)[0]
            found.append(label)
            assert "".join(parts) in message
        cursor = page["next_cursor"]
        if cursor is None:
            break

    assert len(found) == len(set(found)) == 2
    assert set(found) == {"single", "split"}
    for identity, chain in expected.items():
        assert (await history.get_message(identity)).to_dict()["chain"] == chain
    assert cursor is None


@pytest.mark.parametrize("separator", [
    {"type": "image", "description": "photo"},
    {"type": "at", "pid": "12345678901234567890", "nickname": "Alice"},
    {"type": "notice", "text": "notice"},
    {"type": "reply", "chain": [{"type": "text", "text": "quoted"}]},
    {"type": "text", "text": None},
    None,
])
def test_keyword_search_does_not_join_text_across_other_elements(separator):
    """A non-text or malformed element separates otherwise adjacent text runs."""
    from core.db.mixins.messages import _message_chain_matches

    chain = [{"type": "text", "text": "hello"}, separator, {"type": "text", "text": " world"}]
    assert not _message_chain_matches(chain, "hello world")
    assert _message_chain_matches(chain, "hello")
    assert _message_chain_matches(chain, "world")


@pytest.mark.anyio
async def test_history_lines_use_configured_time_sender_content_and_platform_id(session_plugin, history):
    """Render readable lines without archive metadata or changes to stored messages."""
    message = incoming("platform-42")
    message.timestamp = 0
    message.sender.nickname = "小林"
    message.sender.user_id = "123456"
    message.chain[0].text = "午餐\n吃面"
    identity = await history.record_incoming(message, SID, "test")

    result = session_result(await session_plugin.get_message_history(SimpleNamespace(sid=SID), keyword="午餐"))
    assert result == {
        "session_id": SID,
        "messages": ["[Jan 01 1970 08:00 Thu] [message_id: platform-42] [user_nickname: 小林, user_id: 123456] | 午餐\\n吃面"],
        "next_cursor": None,
    }
    assert (await history.get_message(identity)).chain[0].text == "午餐\n吃面"

    session_plugin.ctx.get_timezone = lambda: timezone.utc
    result = session_result(await session_plugin.get_message_history(SimpleNamespace(sid=SID)))
    assert result["messages"][0].startswith("[Jan 01 1970 00:00 Thu]")


@pytest.mark.anyio
@pytest.mark.parametrize("status", ["sent", "failed", "pending", "unknown"])
async def test_outgoing_history_keeps_delivery_state_and_missing_platform_id_visible(session_plugin, history, status):
    """Unconfirmed or failed outgoing messages must not appear as successfully sent."""
    from core.chat.message_elements import Text
    from core.chat.message_utils import MessageChain

    identity = await history.record_outgoing(
        SID, MessageChain([Text("你好")]), platform="test", self_id="self-123",
    )
    await history.finish_outgoing(identity, status=status)
    result = session_result(await session_plugin.get_message_history(SimpleNamespace(sid=SID), direction="outgoing"))
    line = result["messages"][0]
    marker = "" if status == "sent" else f"[发送状态:{status}] "
    assert line.endswith(f"[message_id: 无] [user_nickname: 你, user_id: self-123] | {marker}你好")


@pytest.mark.anyio
async def test_history_lines_render_media_quotes_mentions_and_cards(session_plugin, history):
    """Keep visible media and quoted content in the compact text response."""
    from sqlalchemy import update

    from core.db.models import MessageRecord

    identity = await archive_text(history, "replace", "mixed")
    chain = [
        {"type": "at", "pid": "456", "nickname": "小明"},
        {"type": "reply", "message_id": "original-7", "chain": [{"type": "text", "text": "周五见"}]},
        {"type": "image", "description": "月亮", "file": "private/path", "file_type": "archive"},
        {"type": "record", "transcript": "下午开会"},
        {"type": "json", "data": {"地点": "会议室"}},
    ]
    async with history.db.db.transaction() as session:
        await session.execute(update(MessageRecord).where(MessageRecord.id == identity).values(chain=chain))
    result = session_result(await session_plugin.get_message_history(SimpleNamespace(sid=SID), keyword="月亮"))
    line = result["messages"][0]
    for visible in ("[At 456(nickname: 小明)]", "[Reply ID: original-7 content: 周五见]", "[Image 月亮]", "[Record 下午开会]", '[Json card {"地点": "会议室"}]'):
        assert visible in line
    assert "private/path" not in line
    assert "[message_id: mixed]" in line
    assert (await history.get_message(identity)).to_dict()["chain"] == chain


@pytest.mark.anyio
@pytest.mark.parametrize("group", [False, True])
@pytest.mark.parametrize("notice", [False, True])
async def test_history_headers_match_kira_ai_message_format(session_plugin, history, group, notice):
    """Compare archived headers against the live plugin for direct/group messages and notices."""
    from importlib import import_module

    from core.chat.session import Group

    plugin_type = import_module("core.plugin.builtin_plugins.kira-ai.main").DefaultPlugin
    live_plugin = plugin_type(session_plugin.ctx, {})
    message = incoming("platform-header")
    message.timestamp = 0
    message.is_notice = notice
    message.message_str = "original"
    sid = SID
    if group:
        sid = "adapter:gm:channel:123"
        message.group = Group("channel:123", "未知")
    await history.record_incoming(message, sid, "test")

    result = session_result(await session_plugin.get_message_history(SimpleNamespace(sid=sid)))
    assert result["messages"] == [live_plugin._format_user_message(message)]
    session_plugin.ctx.adapter_mgr.get_adapter.assert_not_called()


@pytest.mark.anyio
@pytest.mark.parametrize("config", [
    {},
    {"enable_session_view": True, "enable_get_message_history": True},
    {"enable_session_view": False, "enable_get_message_history": True},
    {"enable_session_view": True, "enable_get_message_history": False},
    {"enable_session_view": False, "enable_get_message_history": False},
])
async def test_read_tool_switches_inject_request_local_schemas_and_instructions(session_plugin, config):
    """Only enabled read tools enter request-local schemas, never global registrations."""
    from core.agent.func_tool_manager import FuncToolManager
    from core.plugin.component_bindings import PluginComponentBindings
    from core.prompt_manager import Prompt
    from core.provider import LLMRequest

    session_plugin.plugin_cfg = config
    manager = FuncToolManager()
    owner = SimpleNamespace(
        ctx=SimpleNamespace(tool_mgr=manager),
        plugin_instances={"kira_session_plugin": session_plugin},
    )
    PluginComponentBindings(owner).register_declared("kira_session_plugin", "tool")
    request = LLMRequest(
        tool_set=manager.build_tool_set(),
        system_prompt=[Prompt("base", name="tools"), Prompt("", name="sessions")],
    )
    await session_plugin.inject_session_prompt(SimpleNamespace(sid=SID), request)
    schemas = {item["function"]["name"] for item in request.tool_set.to_list()}
    instructions = request.system_prompt[0].content
    for name in ("session_view", "search_messages", "read_messages"):
        enabled = session_plugin._tool_enabled(name)
        assert (name in schemas) is enabled
        assert (name in instructions) is enabled
    assert "session_send" in schemas and "session_send" in instructions
    assert "session_list" in schemas and "session_list" in instructions
    assert SID in request.system_prompt[1].content
    assert {
        item["function"]["name"] for item in manager.build_tool_set().to_list()
    } == {"session_send", "session_list"}
    from core.plugin import registry
    from core.utils.tool_utils import BaseTool

    assert set(registry._plugin_components["kira_session_plugin"].tools) == {"session_send", "session_list"}
    for name in ("session_view", "search_messages", "read_messages"):
        if name in request.tool_set:
            assert isinstance(request.tool_set.get(name), BaseTool)

    session_plugin.plugin_cfg = {}
    next_request = LLMRequest(
        tool_set=manager.build_tool_set(),
        system_prompt=[Prompt("", name="tools")],
    )
    await session_plugin.inject_session_prompt(SimpleNamespace(sid=SID), next_request)
    assert "session_view" in next_request.tool_set and "search_messages" in next_request.tool_set and "read_messages" in next_request.tool_set
    for name in ("session_view", "search_messages", "read_messages"):
        if name in request.tool_set:
            assert next_request.tool_set.get(name) is not request.tool_set.get(name)

    session_plugin.plugin_cfg = {"enable_session_view": False, "enable_get_message_history": False}
    disabled_request = LLMRequest(tool_set=manager.build_tool_set())
    await session_plugin.inject_session_prompt(SimpleNamespace(sid=SID), disabled_request)
    assert "session_view" not in disabled_request.tool_set
    assert "search_messages" not in disabled_request.tool_set
    assert "read_messages" not in disabled_request.tool_set


@pytest.mark.anyio
@pytest.mark.parametrize("tool_name", ["session_view", "search_messages", "read_messages"])
async def test_disabled_read_tool_rejects_calls_before_querying(session_plugin, tool_name, monkeypatch):
    """Disabled tools cannot query data through residual or direct invocations."""
    config_name = "session_view" if tool_name == "session_view" else "get_message_history"
    session_plugin.plugin_cfg = {f"enable_{config_name}": False}
    queries = []
    for owner, method in (
        (session_plugin.ctx.session_mgr, "get_session"),
        (session_plugin.ctx.message_history, "search_messages"),
        (session_plugin.ctx.message_history, "read_messages"),
        (session_plugin.ctx.message_history, "list_sessions"),
    ):
        query = AsyncMock()
        monkeypatch.setattr(owner, method, query)
        queries.append(query)

    from core.plugin.builtin_plugins.session_tools.tools import (
        ReadMessagesTool,
        SearchMessagesTool,
        SessionViewTool,
    )

    tool_type = {
        "session_view": SessionViewTool,
        "search_messages": SearchMessagesTool,
        "read_messages": ReadMessagesTool,
    }[tool_name]
    arguments = {"query": "test"} if tool_name == "search_messages" else {}
    result = await tool_type(session_plugin).execute(SimpleNamespace(sid=SID), **arguments)
    assert result == f"Error: {tool_name} is disabled"
    for query in queries:
        query.assert_not_awaited()
    session_plugin.ctx.adapter_mgr.get_adapter.assert_not_called()


@pytest.mark.anyio
async def test_disabled_read_tools_handle_requests_without_a_tool_set(session_plugin):
    """Prompt-only requests also omit instructions for disabled read tools."""
    from core.prompt_manager import Prompt
    from core.provider import LLMRequest

    session_plugin.plugin_cfg = {"enable_session_view": False, "enable_get_message_history": False}
    request = LLMRequest(system_prompt=[Prompt("", name="tools")])
    await session_plugin.inject_session_prompt(SimpleNamespace(sid=SID), request)
    assert "session_view" not in request.system_prompt[0].content
    assert "search_messages" not in request.system_prompt[0].content
    assert "read_messages" not in request.system_prompt[0].content
    assert "session_send" in request.system_prompt[0].content


@pytest.mark.anyio
@pytest.mark.parametrize("tool_name", ["session_view", "get_message_history"])
@pytest.mark.parametrize("mode,sessions,allowed", [
    ("allow_list", [OTHER], True),
    ("allow_list", [SID], False),
    ("allow_list", [], False),
    ("deny_list", [OTHER], False),
    ("deny_list", [SID], True),
    ("deny_list", [], True),
    ("invalid", [], False),
    (None, [], False),
    ([], [], False),
    ("deny_list", None, False),
    ("allow_list", OTHER, False),
    ("allow_list", ["channel:123"], False),
    ("allow_list", ["different-adapter:gm:channel:123"], False),
])
async def test_cross_session_read_requires_target_permission(
    session_plugin, history, monkeypatch, tool_name, mode, sessions, allowed,
):
    """Both tools enforce full target routing IDs before adapter access or data queries."""
    await archive_text(history, "target history", "target-policy", sid=OTHER)
    session_plugin.plugin_cfg = {"cross_session_read": {
        "session_list": [SID], "target_permission_mode": mode, "target_session_list": sessions,
    }}
    get_session = AsyncMock(wraps=session_plugin.ctx.session_mgr.get_session)
    get_messages = AsyncMock(wraps=session_plugin.ctx.message_history.get_messages)
    list_sessions = AsyncMock(wraps=session_plugin.ctx.message_history.list_sessions)
    monkeypatch.setattr(session_plugin.ctx.session_mgr, "get_session", get_session)
    monkeypatch.setattr(session_plugin.ctx.message_history, "get_messages", get_messages)
    monkeypatch.setattr(session_plugin.ctx.message_history, "list_sessions", list_sessions)

    result = session_result(await getattr(session_plugin, tool_name)(SimpleNamespace(sid=SID), target=OTHER))
    assert ("error" not in result) is allowed
    if allowed:
        assert result["session_id"] == OTHER
        session_plugin.ctx.adapter_mgr.get_adapter.assert_called_once_with("custom-instance")
    else:
        assert "target permission denied" in result["error"]
        get_session.assert_not_awaited()
        get_messages.assert_not_awaited()
        list_sessions.assert_not_awaited()
        session_plugin.ctx.adapter_mgr.get_adapter.assert_not_called()


@pytest.mark.anyio
@pytest.mark.parametrize("tool_name", ["session_view", "get_message_history"])
@pytest.mark.parametrize("target", [None, SID])
async def test_cross_session_target_restrictions_do_not_block_current_session(session_plugin, history, tool_name, target):
    """Cross-session caller and target restrictions leave current-session reads available."""
    await archive_text(history, "current history", "current-policy")
    session_plugin.plugin_cfg = {"cross_session_read": {
        "session_list": [], "target_permission_mode": "deny_list", "target_session_list": [SID],
    }}
    result = session_result(await getattr(session_plugin, tool_name)(SimpleNamespace(sid=SID), target=target))
    assert "error" not in result
    assert result["session_id"] == SID
    session_plugin.ctx.adapter_mgr.get_adapter.assert_not_called()


@pytest.mark.anyio
@pytest.mark.parametrize("tool_name", ["session_view", "get_message_history"])
async def test_target_permission_cannot_override_denied_caller(session_plugin, tool_name, monkeypatch):
    """Allowing the target does not grant permission to an unlisted calling session."""
    session_plugin.plugin_cfg = {"cross_session_read": {
        "session_list": [], "target_permission_mode": "allow_list", "target_session_list": [OTHER],
    }}
    get_session = AsyncMock()
    get_messages = AsyncMock()
    list_sessions = AsyncMock()
    monkeypatch.setattr(session_plugin.ctx.session_mgr, "get_session", get_session)
    monkeypatch.setattr(session_plugin.ctx.message_history, "get_messages", get_messages)
    monkeypatch.setattr(session_plugin.ctx.message_history, "list_sessions", list_sessions)
    result = session_result(await getattr(session_plugin, tool_name)(SimpleNamespace(sid=SID), target=OTHER))
    assert "calling session" in result["error"]
    get_session.assert_not_awaited()
    get_messages.assert_not_awaited()
    list_sessions.assert_not_awaited()
    session_plugin.ctx.adapter_mgr.get_adapter.assert_not_called()
