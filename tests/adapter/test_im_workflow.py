import asyncio
from types import SimpleNamespace
from typing import ClassVar
from unittest.mock import AsyncMock, Mock

import pytest

from core.adapter.adapter_info import AdapterInfo
from core.agent.message import OpenAIMessage
from core.agent.tool import ToolSet
from core.chat.message_elements import Text
from core.chat.message_utils import (
    KiraIMMessage,
    KiraIMSentResult,
    KiraMessageBatchEvent,
    MessageChain,
)
from core.chat.session import Session, User
from core.chat.session_manager import SessionManager
from core.config.config_loader import KiraConfig
from core.message_manager import MessageProcessor
from core.plugin.handlers import EventType, event_handler_reg
from core.plugin.plugin_context import PluginContext
from core.prompt_manager import Prompt
from core.provider import LLMResponse
from core.tag import RootTagAction, tag_registry
from core.workflow.src.im.stages.execute import FINAL_STEP_HINT
from core.workflow.src.im.workflow import DefaultIMWorkflow
from tests.im_workflow_helpers import make_message_router, make_workflow_context
from tests.image_samples import PNG_DATA_URL


def batch(user="user"):
    return KiraMessageBatchEvent(
        supported_elements=["text"], timestamp=1,
        adapter=AdapterInfo(True, "test", "adapter", "test"),
        session=Session("adapter", "dm", user),
        messages=[KiraIMMessage(
            message_id=user, self_id="bot", timestamp=1,
            chain=MessageChain([Text(user)]), sender=User(user),
        )],
    )


@pytest.fixture
def processor(monkeypatch):
    monkeypatch.setattr(event_handler_reg, "get_handlers", lambda *a, **kw: [])
    config = SimpleNamespace(get_config=lambda key, default=None: {
        "bot_config.agent.max_tool_loop": 2,
        "bot_config.bot.min_message_delay": 0,
        "bot_config.bot.max_message_delay": 0,
    }.get(key, default))
    model = SimpleNamespace(
        model=SimpleNamespace(provider_name="test", model_id="test", model_name="test"),
        chat=AsyncMock(side_effect=lambda request: LLMResponse("<msg><text>reply</text></msg>")),
    )
    services = make_workflow_context(
        config=config,
        session_manager=SimpleNamespace(
            get_session=AsyncMock(side_effect=lambda sid, *, ensure_session=False, include_content=True: Session(
                *sid.split(":", 2), session_title="Chat", internal_id="sess_test",
            )),
            update_session=AsyncMock(),
            get_effective_capabilities=AsyncMock(side_effect=lambda sid, default: default),
            update_memory=AsyncMock(),
        ),
        provider_mgr=SimpleNamespace(get_default_llm=lambda session=None: model),
        prompt_manager=SimpleNamespace(get_agent_prompt=AsyncMock(return_value=[])),
        skills_manager=SimpleNamespace(skills_info=[]),
        mcp_manager=SimpleNamespace(get_tool_server_map=dict),
        tool_manager=SimpleNamespace(build_tool_set=ToolSet),
        db=SimpleNamespace(add_telemetry_llm_usage=AsyncMock()),
        message_history=SimpleNamespace(
            record_incoming_safely=AsyncMock(side_effect=lambda msg, *_: msg.message_id),
            link_incoming_messages=AsyncMock(),
            link_outgoing=AsyncMock(),
        ),
    )
    text_tag = SimpleNamespace(name="text", parent="msg", description="text", handle=AsyncMock(side_effect=Text))
    monkeypatch.setattr(tag_registry, "get_all", lambda: [text_tag])
    services.output_parser = Mock(wraps=services.output_parser)
    services.message_delivery.send_message_chain = AsyncMock(return_value=KiraIMSentResult("sent-id"))
    services.message_media.build_native_content = AsyncMock(return_value=[])
    services.session_manager.resolve_session = SessionManager.resolve_session.__get__(services.session_manager)
    workflow = DefaultIMWorkflow(services)
    instance = MessageProcessor(
        workflow,
        message_router=make_message_router(
            adapter_mgr=services.message_delivery.adapter_mgr,
            message_delivery=services.message_delivery,
            workflow=workflow,
        ),
    )
    return instance, model


def _stub_output(instance):
    parsed = Mock(prepare=AsyncMock())
    instance.im_workflow.ctx.output_parser.parse.return_value = parsed
    parsed.serialize.return_value = "<msg/>"
    return parsed


@pytest.fixture
def plugin_context(processor):
    instance, _ = processor
    services = instance.im_workflow.ctx
    return PluginContext(
        db=services.db, config=services.config, event_bus=services.event_bus,
        provider_mgr=services.provider_mgr, tool_mgr=services.tool_manager,
        adapter_mgr=Mock(), persona_mgr=Mock(), sticker_mgr=Mock(),
        session_mgr=services.session_manager, prompt_mgr=services.prompt_manager,
        skills_mgr=services.skills_manager, mcp_mgr=services.mcp_manager,
        message_processor=instance, message_history=services.message_history,
        image_desc_cache=Mock(), session_buffer_mgr=services.message_buffer,
        message_delivery=services.message_delivery, message_router=services.message_router,
        subagent_mgr=services.subagent_manager, _main_agent_runs=services.main_agent_runs,
    )


@pytest.mark.anyio
@pytest.mark.parametrize("with_skills", [False, True])
async def test_subagent_presets_are_built_with_skills_after_tools(processor, tmp_path, with_skills):
    from core.agent.subagent_presets import SubAgentPreset, SubAgentPresetStore
    from core.workflow.src.im.context import IMBatchContext
    from core.workflow.src.im.stages.assemble import AssembleRequestStage
    from core.workflow.src.im.stages.request import BuildRequestStage

    instance, _ = processor
    services = instance.im_workflow.ctx
    store = SubAgentPresetStore(tmp_path / "presets.json")
    preset = await store.save(SubAgentPreset(
        name="Reviewer",
        description="Inspect performance",
        instruction="Private system prompt",
    ))
    await store.save(SubAgentPreset(name="Hidden", enabled=False))
    restricted = await store.save(SubAgentPreset(name="Other session only"))
    await store.replace_scopes({restricted["id"]: {"allow": [batch("other").sid]}})
    services.subagent_manager = SimpleNamespace(presets=store)
    services.prompt_manager.get_agent_prompt.side_effect = lambda *_: [
        Prompt("Tools\n", name="tools"),
        Prompt("Time\n", name="time"),
    ]
    skill = SimpleNamespace(name="Allowed", enabled=True)
    blocked = SimpleNamespace(name="Blocked", enabled=True)
    disabled = SimpleNamespace(name="Disabled", enabled=False)
    services.skills_manager = SimpleNamespace(
        skills_info=[skill, blocked, disabled] if with_skills else [],
        is_skill_allowed=lambda name, sid: name == "Allowed",
        build_skills_prompt=Mock(return_value=Prompt("Skills\n", name="skills")),
    )
    event = batch()
    event.messages[0].message_str = "task"
    ctx = IMBatchContext(services, event)
    assert await BuildRequestStage().run(ctx)
    expected = ["tools", "skills", "subagent_presets", "time"] if with_skills else ["tools", "subagent_presets", "time"]
    assert [prompt.name for prompt in ctx.request.system_prompt] == expected
    if with_skills:
        services.skills_manager.build_skills_prompt.assert_called_once_with([skill])
    else:
        services.skills_manager.build_skills_prompt.assert_not_called()
    catalog = ctx.request.system_prompt[2 if with_skills else 1]
    assert catalog.source == "system"
    assert "- **Reviewer**: Inspect performance" in catalog.content
    assert preset["id"] not in catalog.content
    assert "preset_name" in catalog.content
    assert "spawn_agent" in catalog.content
    assert "Hidden" not in catalog.content
    assert "Other session only" not in catalog.content
    assert "Private system prompt" not in catalog.content
    assert await AssembleRequestStage().run(ctx)
    assert any("Inspect performance" in (message.content or "") for message in ctx.request.messages)
    assert all("Inspect performance" not in (message.content or "") for message in ctx.new_messages)
    await store.save(SubAgentPreset(name="Reviewer", enabled=False), preset["id"])
    next_ctx = IMBatchContext(services, batch())
    assert await BuildRequestStage().run(next_ctx)
    assert [prompt.name for prompt in next_ctx.request.system_prompt] == (["tools", "skills", "time"] if with_skills else ["tools", "time"])


@pytest.mark.anyio
async def test_main_model_receives_filtered_tools_from_available_presets(processor, tmp_path, monkeypatch):
    from core.agent.subagent_presets import SubAgentPreset, SubAgentPresetStore
    from core.plugin.builtin_plugins.subagents.main import SubAgentsPlugin
    from core.utils.tool_utils import BaseTool

    instance, model = processor
    services = instance.im_workflow.ctx
    store = SubAgentPresetStore(tmp_path / "presets.json")
    services.subagent_manager.presets = store
    event = batch()
    async def save_preset(name, tools, *, exclude=True, enabled=True):
        return await store.save(SubAgentPreset(
            name=name, tool_mode="custom", tools=tools, exclude_tools_from_main=exclude, enabled=enabled,
        ))

    await save_preset("Static", ["search"])
    await save_preset("Dynamic", ["dynamic", "search", "missing"])
    await save_preset("Opted out", ["shared"], exclude=False)
    await save_preset("Disabled", ["shared"], enabled=False)
    restricted = await save_preset("Other session", ["shared"])
    await store.replace_scopes({restricted["id"]: {"deny": [event.sid]}})

    def tool(tool_name):
        class TestTool(BaseTool):
            name = tool_name
            description = "Test tool"
            parameters: ClassVar[dict] = {"type": "object", "properties": {}}

            async def execute(self, event):
                return "ok"

        return TestTool()

    services.tool_manager.build_tool_set = lambda: ToolSet([tool("search"), tool("shared"), tool("blocked")])
    services.mcp_manager.get_tool_server_map = lambda: {"blocked": "restricted"}
    services.mcp_manager.is_server_allowed = lambda server, sid: False
    plugin = SubAgentsPlugin(SimpleNamespace(subagent_mgr=services.subagent_manager), {})

    async def inject_dynamic_tool(event, request, tags):
        request.tool_set.add(tool("dynamic"))

    monkeypatch.setattr(event_handler_reg, "get_handlers", lambda event_type: [
        SimpleNamespace(exec_handler=inject_dynamic_tool),
        SimpleNamespace(exec_handler=plugin.inject_tools),
    ] if event_type == EventType.ON_LLM_REQUEST else [])
    await instance.im_workflow.handle_batch_event(event)
    request = model.chat.await_args.args[0]
    names = {item["function"]["name"] for item in request.tools}
    assert names == {"shared", "spawn_agent", "list_agents", "send_message", "followup_task", "interrupt_agent"}
    assert {tool.name for tool in request.tool_set.tools} == names


@pytest.mark.anyio
@pytest.mark.parametrize("stop_at", [
    None, EventType.ON_IM_BATCH_RECEIVED, EventType.ON_IM_BATCH_MESSAGE, EventType.ON_LLM_REQUEST,
    EventType.AFTER_XML_PARSE, EventType.ON_MESSAGE_SENT, EventType.ON_STEP_RESULT, EventType.ON_FINAL_RESULT,
])
async def test_plugin_stop_preserves_stage_boundaries_and_finalization(processor, monkeypatch, stop_at):
    instance, model = processor
    observed = []
    final_results = []

    def handlers(event_type):
        async def handle(event, *args):
            observed.append(event_type)
            if event_type == EventType.ON_FINAL_RESULT:
                final_results.append(args[0])
            if event_type == stop_at:
                event.stop()
        return [SimpleNamespace(exec_handler=handle)]

    monkeypatch.setattr(event_handler_reg, "get_handlers", handlers)
    await instance.im_workflow.handle_batch_event(batch())

    order = [
        EventType.ON_IM_BATCH_RECEIVED, EventType.ON_IM_BATCH_MESSAGE, EventType.ON_LLM_REQUEST,
        EventType.ON_LLM_RESPONSE, EventType.AFTER_XML_PARSE,
        EventType.ON_MESSAGE_SENT, EventType.ON_STEP_RESULT, EventType.ON_FINAL_RESULT,
    ]
    if stop_at in (EventType.ON_IM_BATCH_RECEIVED, EventType.ON_IM_BATCH_MESSAGE, EventType.ON_LLM_REQUEST):
        assert observed == order[:order.index(stop_at) + 1]
        model.chat.assert_not_awaited()
        instance.im_workflow.ctx.session_manager.update_memory.assert_not_called()
        instance.im_workflow.ctx.message_history.link_incoming_messages.assert_not_awaited()
    else:
        expected = order
        if stop_at == EventType.AFTER_XML_PARSE:
            expected = order[:order.index(stop_at) + 1] + [EventType.ON_FINAL_RESULT]
            instance.message_delivery.send_message_chain.assert_not_awaited()
        else:
            instance.message_delivery.send_message_chain.assert_awaited_once()
        assert observed == expected
        assert len(final_results) == 1
        assert len(final_results[0].step_results) == (0 if stop_at == EventType.AFTER_XML_PARSE else 1)
        instance.im_workflow.ctx.session_manager.update_memory.assert_called_once()
        memory = instance.im_workflow.ctx.session_manager.update_memory.call_args.args[1]
        assert [message.role for message in memory] == ["user", "assistant"]
        instance.im_workflow.ctx.message_history.link_incoming_messages.assert_awaited_once()


@pytest.mark.anyio
@pytest.mark.parametrize("settings, expected_steps", [
    ({}, 2),
    ({"max_tool_loop": None}, 2),
    ({"max_tool_loop": ""}, 2),
    ({"max_tool_loop": "invalid"}, 2),
    ({"max_tool_loop": []}, 2),
    ({"max_tool_loop": "3"}, 3),
])
async def test_tool_loop_config_fallback_preserves_execution_and_finalization(
    processor, monkeypatch, settings, expected_steps,
):
    instance, model = processor
    values = {f"bot_config.agent.{key}": value for key, value in settings.items()}
    instance.im_workflow.ctx.config = SimpleNamespace(get_config=lambda key, default=None: values.get(key, default))
    final = AsyncMock()
    monkeypatch.setattr(event_handler_reg, "get_handlers", lambda event_type: (
        [SimpleNamespace(exec_handler=final)] if event_type == EventType.ON_FINAL_RESULT else []
    ))
    model.chat.side_effect = lambda request: LLMResponse(
        "<msg><text>reply</text></msg>",
        tool_calls=[{"id": "call-1", "type": "function",
                     "function": {"name": "check", "arguments": "{}"}}],
    )

    async def execute_tools(self, response, **kwargs):
        response.tool_results = [{"role": "tool", "tool_call_id": "call-1", "content": "result"}]

    monkeypatch.setattr("core.agent.tool_executor.ToolExecutor.execute_tools", execute_tools)
    await instance.im_workflow.handle_batch_event(batch())

    assert model.chat.await_count == expected_steps
    assert instance.message_delivery.send_message_chain.await_count == expected_steps
    final.assert_awaited_once()
    instance.im_workflow.ctx.session_manager.update_memory.assert_called_once()
    memory = instance.im_workflow.ctx.session_manager.update_memory.call_args.args[1]
    assert memory[0].role == "user"
    assert sum(message.role == "assistant" for message in memory) == expected_steps


@pytest.mark.anyio
@pytest.mark.parametrize("tool_rounds", [0, 4])
async def test_final_step_hint_only_on_last_allowed_model_call(processor, tool_rounds):
    from core.agent.func_tool_manager import FuncToolManager

    instance, model = processor
    services = instance.im_workflow.ctx
    values = {"bot_config.agent.max_tool_loop": 5}
    services.config = SimpleNamespace(
        get_config=lambda key, default=None: values.get(key, default)
    )
    services.tool_manager = FuncToolManager()
    search = AsyncMock(return_value="No results")
    services.tool_manager.register_tool("search", "", {}, search)
    reminders = []

    async def chat(request):
        last = request.messages[-1]
        reminders.append(
            last.role == "user" and FINAL_STEP_HINT in (last.content or "")
        )
        if len(reminders) <= tool_rounds:
            return LLMResponse(
                "",
                tool_calls=[
                    {
                        "id": f"call-{len(reminders)}",
                        "type": "function",
                        "function": {"name": "search", "arguments": "{}"},
                    }
                ],
            )
        return LLMResponse("<msg><text>reply</text></msg>")

    model.chat.side_effect = chat
    await instance.im_workflow.handle_batch_event(batch())

    assert reminders == [False] * tool_rounds + [tool_rounds == 4]
    assert search.await_count == tool_rounds
    services.message_delivery.send_message_chain.assert_awaited_once()
    assert (
        services.message_delivery.send_message_chain.await_args.args[1][0].text
        == "reply"
    )
    memory = services.session_manager.update_memory.await_args.args[1]
    assert all(FINAL_STEP_HINT not in (message.content or "") for message in memory)


@pytest.mark.anyio
async def test_request_stop_does_not_persist_native_media(processor, monkeypatch):
    instance, model = processor
    instance.im_workflow.ctx.session_manager.get_effective_capabilities = AsyncMock(side_effect=lambda *_: {
        "image_recognition": {"mode": "native"}
    })

    async def stop(event, *_):
        event.stop()

    monkeypatch.setattr(event_handler_reg, "get_handlers", lambda event_type: (
        [SimpleNamespace(exec_handler=stop)] if event_type == EventType.ON_LLM_REQUEST else []
    ))
    await instance.im_workflow.handle_batch_event(batch())

    instance.im_workflow.ctx.message_media.build_native_content.assert_not_awaited()
    model.chat.assert_not_awaited()
    instance.im_workflow.ctx.session_manager.update_memory.assert_not_called()


@pytest.mark.anyio
async def test_missing_model_stops_before_request_hooks_and_memory(processor, monkeypatch):
    instance, _ = processor
    instance.im_workflow.ctx.provider_mgr.get_default_llm = lambda session=None: None
    request_hook = AsyncMock()
    monkeypatch.setattr(event_handler_reg, "get_handlers", lambda event_type: (
        [SimpleNamespace(exec_handler=request_hook)] if event_type == EventType.ON_LLM_REQUEST else []
    ))

    await instance.im_workflow.handle_batch_event(batch())

    request_hook.assert_not_awaited()
    instance.im_workflow.ctx.session_manager.update_memory.assert_not_called()


@pytest.mark.anyio
@pytest.mark.parametrize("append_request_only", [False, True])
async def test_request_only_prompts_and_step_edits_keep_memory_contract(processor, monkeypatch, append_request_only):
    instance, model = processor

    async def customize_request(event, request, tags):
        request.user_prompt.append(Prompt("temporary", persist=False, render_template=False))
        request.user_prompt.append(Prompt("remember", render_template=False))

    async def customize_result(event, result):
        result.raw_output = "edited reply"
        if append_request_only:
            request = model.chat.await_args.args[0]
            request.messages.append(OpenAIMessage(role="user", content="request-only tail"))

    callbacks = {
        EventType.ON_LLM_REQUEST: customize_request,
        EventType.ON_STEP_RESULT: customize_result,
    }
    monkeypatch.setattr(event_handler_reg, "get_handlers", lambda event_type: (
        [SimpleNamespace(exec_handler=callbacks[event_type])] if event_type in callbacks else []
    ))
    await instance.im_workflow.handle_batch_event(batch())

    memory = instance.im_workflow.ctx.session_manager.update_memory.call_args.args[1]
    assert memory[0].content == "user\nremember\n"
    assert memory[1].content == "edited reply"
    request = model.chat.await_args.args[0]
    assert "temporary" in request.messages[0].content
    assistant = next(message for message in reversed(request.messages) if message.role == "assistant")
    assert assistant is memory[1]
    assert assistant.content == "edited reply"
    if append_request_only:
        assert request.messages[-1].content == "request-only tail"
    assert len(memory) == 2


@pytest.mark.anyio
async def test_concurrent_batches_keep_requests_links_and_results_separate(processor, monkeypatch):
    instance, model = processor
    ready = asyncio.Event()
    requests = []
    results = {}

    async def chat(request):
        requests.append(request)
        if len(requests) == 2:
            ready.set()
        await asyncio.wait_for(ready.wait(), timeout=2)
        user = request.messages[-1].content.strip()
        return LLMResponse(f"<msg><text>{user}</text></msg>")

    async def final(event, result):
        results[event.sid] = result

    model.chat.side_effect = chat
    monkeypatch.setattr(event_handler_reg, "get_handlers", lambda event_type: (
        [SimpleNamespace(exec_handler=final)] if event_type == EventType.ON_FINAL_RESULT else []
    ))
    await asyncio.gather(
        instance.im_workflow.handle_batch_event(batch("alice")),
        instance.im_workflow.handle_batch_event(batch("bob")),
    )

    saved = dict(call.args for call in instance.im_workflow.ctx.session_manager.update_memory.call_args_list)
    assert requests[0] is not requests[1]
    assert saved["adapter:dm:alice"] is not saved["adapter:dm:bob"]
    assert results["adapter:dm:alice"].step_results is not results["adapter:dm:bob"].step_results
    links = {call.args[0]: call.args[2] for call in instance.im_workflow.ctx.message_history.link_incoming_messages.await_args_list}
    for user in ("alice", "bob"):
        sid = f"adapter:dm:{user}"
        assert saved[sid][0].content == user + "\n"
        assert f"<text>{user}</text>" in saved[sid][1].content
        assert links[sid] == [user]
        assert len(results[sid].step_results) == 1


@pytest.mark.anyio
async def test_batch_keeps_original_sid_when_plugin_changes_session(processor, monkeypatch):
    instance, _ = processor
    event = batch()
    original_sid = event.sid

    async def redirect(event):
        event.session = Session("adapter", "dm", "changed")

    monkeypatch.setattr(event_handler_reg, "get_handlers", lambda event_type: (
        [SimpleNamespace(exec_handler=redirect)]
        if event_type == EventType.ON_IM_BATCH_MESSAGE else []
    ))
    await instance.im_workflow.handle_batch_event(event)

    assert event.sid != original_sid
    assert instance.im_workflow.ctx.session_manager.update_memory.call_args.args[0] == original_sid
    assert instance.im_workflow.ctx.message_history.link_incoming_messages.await_args.args[0] == original_sid
    assert original_sid in instance.im_workflow.ctx.message_delivery.session_locks


@pytest.mark.anyio
async def test_receive_keeps_original_buffer_sid_when_plugin_changes_session(processor, monkeypatch):
    from core.chat.message_utils import KiraMessageEvent
    from core.chat.session_buffer import SessionBufferManager

    instance, _ = processor
    incoming = batch()
    event = KiraMessageEvent(
        supported_elements=incoming.supported_elements,
        timestamp=1, message=incoming.messages[0], adapter=incoming.adapter,
    )
    original_sid = event.session.sid
    instance.im_workflow.ctx.message_buffer = SessionBufferManager()
    instance.im_workflow.ctx.session_manager.get_session = AsyncMock(side_effect=lambda sid, *, ensure_session=False, include_content=True: Session(*sid.split(":", 2), session_description="", internal_id="sess_test"))

    async def redirect(event):
        event.session = Session("adapter", "dm", "changed")
        event.buffer()

    monkeypatch.setattr(event_handler_reg, "get_handlers", lambda event_type: (
        [SimpleNamespace(exec_handler=redirect)]
        if event_type == EventType.ON_IM_MESSAGE else []
    ))
    await instance.handle_im_message(event)

    assert instance.session_buffer.get_buffer(original_sid).buffer == [event]
    assert instance.session_buffer.get_buffer(event.session.sid).buffer == []


@pytest.mark.anyio
async def test_batch_runs_with_injected_services_without_processor(processor):
    from dataclasses import replace

    from core.workflow.src.im.workflow import DefaultIMWorkflow

    instance, model = processor
    original = instance.im_workflow.ctx
    formatter = SimpleNamespace(format_to_text=AsyncMock(return_value="injected"))
    media = SimpleNamespace(
        iter_images=lambda chain: iter(()),
        build_native_content=AsyncMock(return_value=[]),
    )
    delivery = SimpleNamespace(
        get_session_lock=lambda sid: asyncio.Lock(),
        send_message_chain=AsyncMock(return_value=KiraIMSentResult("injected-id")),
        min_message_delay=0,
        max_message_delay=0,
    )
    services = replace(
        original, message_formatter=formatter, message_media=media, message_delivery=delivery,
    )
    services.message_history.record_incoming_safely.return_value = "record-id"
    services.message_history.record_incoming_safely.side_effect = None
    services.session_manager.get_effective_capabilities = AsyncMock(side_effect=lambda *_: {
        "image_recognition": {"mode": "native"},
    })
    workflow = DefaultIMWorkflow(services)

    services.message_router = make_message_router(
        adapter_mgr=original.message_delivery.adapter_mgr,
        message_delivery=delivery,
        workflow=workflow,
    )
    await workflow.handle_batch_event(batch())

    model.chat.assert_awaited_once()
    media.build_native_content.assert_awaited_once()
    services.output_parser.parse.assert_called_once()
    delivery.send_message_chain.assert_awaited_once()
    services.db.add_telemetry_llm_usage.assert_awaited_once()
    services.message_history.link_incoming_messages.assert_awaited_once()
    assert services.message_history.link_incoming_messages.await_args.args[2] == ["record-id"]
    memory = services.session_manager.update_memory.call_args.args[1]
    assert memory[0].content == "injected\n"
    assert 'message_id="injected-id"' in memory[1].content


@pytest.mark.anyio
async def test_automatic_im_reply_uses_the_session_route_and_keeps_result_hooks(processor, monkeypatch):
    instance, model = processor
    services = instance.im_workflow.ctx
    session = Session(
        adapter_name="adapter",
        session_type="dm",
        peer_id="user",
        internal_id="sess_custom",
        data={"kind": "worker"},
        content=[[{"role": "user", "content": "previous instruction"}]],
    )
    services.session_manager.get_session = AsyncMock(return_value=session)
    receipt = KiraIMSentResult(message_id="worker-receipt")
    route = SimpleNamespace(
        matches=lambda target: target.data.get("kind") == "worker",
        send_message_chain=AsyncMock(return_value=receipt),
    )
    services.message_router.register_route(route)
    sent = AsyncMock()
    monkeypatch.setattr(event_handler_reg, "get_handlers", lambda event_type: (
        [SimpleNamespace(exec_handler=sent)] if event_type == EventType.ON_MESSAGE_SENT else []
    ))

    await instance.im_workflow.handle_batch_event(batch())

    model.chat.assert_awaited_once()
    route.send_message_chain.assert_awaited_once()
    target, chain = route.send_message_chain.await_args.args
    assert target is session
    assert target.content[0][0]["content"] == "previous instruction"
    assert chain[0].text == "reply"
    assert "memory_message" not in route.send_message_chain.await_args.kwargs
    assert not route.send_message_chain.await_args.kwargs
    services.message_delivery.send_message_chain.assert_not_awaited()
    sent.assert_awaited_once()
    assert sent.await_args.args[2] is receipt
    memory = services.session_manager.update_memory.call_args.args[1]
    assert 'message_id="worker-receipt"' in memory[-1].content


@pytest.mark.anyio
async def test_receive_and_trigger_use_injected_session_manager_and_event_bus(processor):
    from core.chat.message_utils import KiraMessageEvent

    instance, _ = processor
    workflow = instance.im_workflow
    services = workflow.ctx
    services.session_manager = SimpleNamespace(
        get_session=AsyncMock(side_effect=lambda sid, *, ensure_session=False, include_content=True: Session(*sid.split(":", 2), session_description="injected description", internal_id="sess_test")),
    )
    services.event_bus = SimpleNamespace(publish=AsyncMock())
    incoming = batch()
    event = KiraMessageEvent(
        supported_elements=incoming.supported_elements,
        timestamp=1, message=incoming.messages[0], adapter=incoming.adapter,
    )
    event.trigger()

    await workflow.handle_event(event)

    services.message_history.record_incoming_safely.assert_awaited_once()
    assert event.session.session_description == "injected description"
    published = services.event_bus.publish.await_args.args[0]
    assert published.messages == [event.message]
    assert published.session is event.session


@pytest.mark.anyio
@pytest.mark.parametrize("is_notice", [False, True])
@pytest.mark.parametrize("populate_in_plugin", [False, True])
async def test_receive_skips_empty_history_and_archives_plugin_content_in_batch(
    processor, monkeypatch, is_notice, populate_in_plugin,
):
    from core.chat.message_utils import KiraMessageEvent

    instance, _ = processor
    workflow = instance.im_workflow
    services = workflow.ctx
    message = batch().messages[0]
    message.chain = MessageChain()
    message.is_notice = is_notice
    event = KiraMessageEvent(
        supported_elements=["text"], timestamp=1, message=message,
        adapter=AdapterInfo(True, "test", "adapter", "test"),
    )

    async def populate(event):
        event.message.chain.text("plugin content")
        event.trigger()

    monkeypatch.setattr(event_handler_reg, "get_handlers", lambda event_type: (
        [SimpleNamespace(exec_handler=populate)]
        if populate_in_plugin and event_type == EventType.ON_IM_MESSAGE else []
    ))
    await workflow.handle_event(event)
    services.message_history.record_incoming_safely.assert_not_awaited()
    if populate_in_plugin:
        published = services.event_bus.publish.await_args.args[0]
        await workflow.handle_batch_event(published)
        services.message_history.record_incoming_safely.assert_awaited_once_with(
            message, event.session.sid, "test",
        )
        assert services.message_history.link_incoming_messages.await_args.args[2] == [message.message_id]
    else:
        services.event_bus.publish.assert_not_awaited()


@pytest.mark.anyio
@pytest.mark.parametrize("is_notice", [False, True])
async def test_batch_archives_only_messages_with_content(processor, is_notice):
    instance, _ = processor
    services = instance.im_workflow.ctx
    event = batch()
    nonempty = event.messages[0]
    empty = batch("empty").messages[0]
    empty.chain = MessageChain()
    empty.is_notice = is_notice
    event.messages.insert(0, empty)

    await instance.im_workflow.handle_batch_event(event)

    services.message_history.record_incoming_safely.assert_awaited_once_with(
        nonempty, event.session.sid, "test",
    )
    assert services.message_history.link_incoming_messages.await_args.args[2] == [nonempty.message_id]


@pytest.mark.anyio
async def test_processor_preserves_injected_workflow_and_event_bus(processor):
    from core.chat.message_utils import KiraMessageEvent

    instance, _ = processor
    workflow = instance.im_workflow
    event_bus = workflow.ctx.event_bus
    instance.im_workflow.ctx.session_manager.get_session = AsyncMock(side_effect=lambda sid, *, ensure_session=False, include_content=True: Session(*sid.split(":", 2), session_description="", internal_id="sess_test"))
    incoming = batch()
    event = KiraMessageEvent(
        supported_elements=incoming.supported_elements,
        timestamp=1, message=incoming.messages[0], adapter=incoming.adapter,
    )
    event.trigger()

    await instance.handle_im_message(event)

    assert instance.im_workflow is workflow
    assert workflow.ctx.event_bus is event_bus
    instance.im_workflow.ctx.event_bus.publish.assert_awaited_once()


@pytest.mark.anyio
@pytest.mark.parametrize("root_fails", [False, True])
async def test_execution_preserves_message_and_root_action_order(processor, monkeypatch, root_fails):
    instance, _ = processor
    delivery = instance.message_delivery
    seen = []
    final = AsyncMock()
    monkeypatch.setattr(event_handler_reg, "get_handlers", lambda event_type: (
        [SimpleNamespace(exec_handler=final)] if event_type == EventType.ON_FINAL_RESULT else []
    ))

    async def send(sid, chain, **kwargs):
        seen.append(chain[0].text)
        return KiraIMSentResult(chain[0].text)

    async def root(value, **attrs):
        seen.append(value)
        if root_fails:
            raise ValueError("control failed")

    delivery.send_message_chain = send
    _stub_output(instance).actions = [
        MessageChain([Text("first")]),
        RootTagAction(tag=SimpleNamespace(name="control", handle=root), value="control", attrs={}),
        MessageChain([Text("second")]),
    ]

    await instance.im_workflow.handle_batch_event(batch())

    assert seen == ["first", "control", "second"]
    results = final.await_args.args[1].step_results[0].message_results
    assert [result.message_id for result in results] == ["first", "second"]
    instance.im_workflow.ctx.session_manager.update_memory.assert_called_once()


@pytest.mark.anyio
@pytest.mark.parametrize("invalid_delay", [None, "", "invalid", []])
async def test_execution_continues_after_invalid_runtime_delay_update(processor, monkeypatch, invalid_delay):
    instance, _ = processor
    config = dict.__new__(KiraConfig)
    config["bot_config"] = {"bot": {"min_message_delay": 0, "max_message_delay": 0}}
    delivery = instance.message_delivery
    delivery.kira_config = config
    sleep = AsyncMock()
    uniform = Mock(side_effect=lambda low, high: low)
    warning = Mock()
    monkeypatch.setattr("core.workflow.src.im.stages.execute.asyncio.sleep", sleep)
    monkeypatch.setattr("core.workflow.src.im.stages.execute.random.uniform", uniform)
    monkeypatch.setattr("core.workflow.src.im.message_delivery.logger.warning", warning)
    seen = []

    async def send(sid, chain, **kwargs):
        seen.append(chain[0].text)
        if len(seen) == 1:
            config["bot_config"]["bot"] = {
                "min_message_delay": invalid_delay, "max_message_delay": invalid_delay,
            }
        return KiraIMSentResult(chain[0].text)

    async def root(value, **attrs):
        seen.append(value)
        config["bot_config"]["bot"] = {"min_message_delay": 0, "max_message_delay": 0}

    delivery.send_message_chain = send
    _stub_output(instance).actions = [
        MessageChain([Text("first")]),
        RootTagAction(tag=SimpleNamespace(name="control", handle=root), value="control", attrs={}),
        MessageChain([Text("second")]),
    ]

    await instance.im_workflow.handle_batch_event(batch())

    assert seen == ["first", "control", "second"]
    assert [call.args for call in uniform.call_args_list] == [(0.8, 1.5), (0, 0)]
    assert [call.args for call in sleep.await_args_list] == [(0.8,), (0,)]
    assert [call.args[1:] for call in warning.call_args_list] == [
        ("bot_config.bot.min_message_delay", 0.8),
        ("bot_config.bot.max_message_delay", 1.5),
    ]


@pytest.mark.anyio
async def test_execution_omits_bot_and_skips_link_without_archive(processor):
    instance, _ = processor
    event = batch("channel/123")
    event.bot.nickname = "KiraAI"
    assert event.bot is event.messages[-1].bot
    chain = MessageChain([Text("reply")])
    _stub_output(instance).actions = [chain]

    await instance.im_workflow.handle_batch_event(event)

    sent = instance.message_delivery.send_message_chain
    sent.assert_awaited_once()
    session = sent.await_args.args[0]
    assert isinstance(session, Session) and session.sid == event.sid
    sent.assert_awaited_once_with(session, chain)
    instance.im_workflow.ctx.message_history.link_outgoing.assert_not_awaited()


@pytest.mark.anyio
async def test_message_sent_stop_skips_remaining_actions_and_preserves_results(processor, monkeypatch):
    instance, _ = processor
    root = AsyncMock()
    final = AsyncMock()
    sleep = AsyncMock()
    monkeypatch.setattr("core.workflow.src.im.stages.execute.asyncio.sleep", sleep)

    link = instance.im_workflow.ctx.message_history.link_outgoing
    instance.message_delivery.send_message_chain.return_value.history_id = "first-record"
    observed = []

    async def stop(event, *args):
        observed.append(link.await_count)
        event.stop()

    callbacks = {EventType.ON_MESSAGE_SENT: stop, EventType.ON_FINAL_RESULT: final}
    monkeypatch.setattr(event_handler_reg, "get_handlers", lambda event_type: (
        [SimpleNamespace(exec_handler=callbacks[event_type])] if event_type in callbacks else []
    ))
    first = MessageChain([Text("first")])
    _stub_output(instance).actions = [
        first,
        RootTagAction(tag=SimpleNamespace(name="control", handle=root), value="control", attrs={}),
        MessageChain([Text("second")]),
    ]

    await instance.im_workflow.handle_batch_event(batch())

    instance.message_delivery.send_message_chain.assert_awaited_once()
    assert instance.message_delivery.send_message_chain.await_args.args[1] is first
    root.assert_not_awaited()
    sleep.assert_not_awaited()
    final.assert_awaited_once()
    results = final.await_args.args[1].step_results[0].message_results
    assert [result.message_id for result in results] == ["sent-id"]
    assert observed == [1]
    update = instance.im_workflow.ctx.session_manager.update_memory
    update.assert_called_once()
    sid, memory = update.call_args.args[:2]
    link.assert_awaited_once_with(sid, memory[-1].extra["llm_message_id"], "first-record")


@pytest.mark.anyio
async def test_redirected_reply_links_destination_and_keeps_source_memory(processor, monkeypatch):
    instance, _ = processor
    services = instance.im_workflow.ctx
    event = batch()
    source_sid = event.sid
    destination = Session("adapter", "dm", "other")
    send = services.message_delivery.send_message_chain
    send.return_value.history_id = "redirected-record"

    async def redirect(event, actions):
        event.session = destination

    monkeypatch.setattr(event_handler_reg, "get_handlers", lambda event_type: (
        [SimpleNamespace(exec_handler=redirect)] if event_type == EventType.AFTER_XML_PARSE else []
    ))

    await instance.im_workflow.handle_batch_event(event)

    assert send.await_args.args[0].sid == destination.sid
    sid, memory = services.session_manager.update_memory.await_args.args[:2]
    assert sid == source_sid
    services.message_history.link_outgoing.assert_awaited_once_with(
        destination.sid, memory[-1].extra["llm_message_id"], "redirected-record"
    )


@pytest.mark.anyio
async def test_link_failure_does_not_retry_or_block_next_send(processor, monkeypatch):
    instance, _ = processor
    link = instance.im_workflow.ctx.message_history.link_outgoing
    link.side_effect = [RuntimeError("database unavailable"), None]
    send = instance.message_delivery.send_message_chain
    send.side_effect = [KiraIMSentResult("p1", history_id="a"), KiraIMSentResult("p2", history_id="b")]
    chains = [MessageChain([Text("one")]), MessageChain([Text("two")])]
    _stub_output(instance).actions = chains
    log = Mock()
    monkeypatch.setattr("core.workflow.src.im.stages.execute.logger.exception", log)

    await instance.im_workflow.handle_batch_event(batch())

    assert [c.args[1] for c in send.await_args_list] == chains
    assert [c.args[2] for c in link.await_args_list] == ["a", "b"]
    assert link.await_args_list[0].args[1] == link.await_args_list[1].args[1]
    log.assert_called_once()


@pytest.mark.anyio
async def test_injected_parser_owns_receipts_and_memory_output(processor):
    instance, model = processor
    services = instance.im_workflow.ctx
    model.chat.side_effect = [LLMResponse("plain response")]
    chain = MessageChain([Text("plain response")])
    parsed = _stub_output(instance)
    parsed.actions = [chain]
    parsed.serialize.return_value = "stored response"

    await instance.im_workflow.handle_batch_event(batch())

    services.output_parser.parse.assert_called_once()
    assert services.output_parser.parse.call_args.args[0] == "plain response"
    parsed.prepare.assert_awaited_once_with()
    parsed.attach_message_id.assert_called_once_with(
        chain, services.message_delivery.send_message_chain.return_value
    )
    parsed.serialize.assert_called_once_with()
    assert services.session_manager.update_memory.call_args.args[1][-1].content == "stored response"


@pytest.mark.anyio
async def test_prepare_before_dispatch_and_map_reordered_receipts(processor, monkeypatch):
    instance, model = processor
    services = instance.im_workflow.ctx
    started, release = asyncio.Event(), asyncio.Event()
    sent = []

    async def video(value):
        started.set()
        await release.wait()
        return Text("video")

    async def edit(event, actions):
        first, _, last = actions
        actions[:] = [last, MessageChain([Text("extra")]), first]

    async def send(sid, chain, **kwargs):
        sent.append(chain[0].text)
        return KiraIMSentResult(str(len(sent)))

    text_tag = tag_registry.get_all()[0]
    video_tag = SimpleNamespace(name="video", parent="msg", description="video", handle=video)
    monkeypatch.setattr(tag_registry, "get_all", lambda: [text_tag, video_tag])
    monkeypatch.setattr(event_handler_reg, "get_handlers", lambda event_type: (
        [SimpleNamespace(exec_handler=edit)] if event_type == EventType.AFTER_XML_PARSE else []
    ))
    services.message_delivery.send_message_chain.side_effect = send
    model.chat.side_effect = [LLMResponse(
        "<msg><text>first</text></msg><msg><text>removed</text></msg><msg><video/></msg>"
    )]
    task = asyncio.create_task(instance.im_workflow.handle_batch_event(batch()))
    try:
        await asyncio.wait_for(started.wait(), timeout=3)
        services.message_delivery.send_message_chain.assert_not_awaited()
    finally:
        release.set()
        await task

    assert sent == ["video", "extra", "first"]
    memory = services.session_manager.update_memory.call_args.args[1]
    assert memory[-1].content == (
        '<msg message_id="3"><text>first</text></msg><msg><text>removed</text></msg>'
        '<msg message_id="1"><video /></msg>'
    )


@pytest.mark.anyio
async def test_xml_parse_failure_still_finalizes(processor, monkeypatch):
    instance, _ = processor
    instance.im_workflow.ctx.output_parser.parse.side_effect = ValueError("invalid XML")
    final = AsyncMock()
    monkeypatch.setattr(event_handler_reg, "get_handlers", lambda event_type: (
        [SimpleNamespace(exec_handler=final)] if event_type == EventType.ON_FINAL_RESULT else []
    ))

    await instance.im_workflow.handle_batch_event(batch())

    instance.message_delivery.send_message_chain.assert_not_awaited()
    final.assert_awaited_once()
    assert final.await_args.args[1].step_results[0].message_results == []
    instance.im_workflow.ctx.session_manager.update_memory.assert_called_once()

@pytest.mark.anyio
@pytest.mark.parametrize("through_processor", [False, True])
async def test_direct_im_and_comments_share_limit_while_batches_can_run(processor, through_processor, monkeypatch):
    from core.chat.message_utils import KiraCommentEvent, KiraMessageEvent

    original, _ = processor
    workflow = DefaultIMWorkflow(original.im_workflow.ctx, max_concurrent_messages=1)
    instance = MessageProcessor(
        workflow,
        message_router=make_message_router(
            adapter_mgr=workflow.ctx.message_delivery.adapter_mgr,
            message_delivery=workflow.ctx.message_delivery,
            workflow=workflow,
        ),
    )
    entered = asyncio.Event()
    release = asyncio.Event()

    async def receive(ctx):
        entered.set()
        await release.wait()
        return False

    receive_stage = SimpleNamespace(run=AsyncMock(side_effect=receive))
    batch_stage = SimpleNamespace(run=AsyncMock(return_value=False))
    workflow.event_stages = (receive_stage,)
    workflow.batch_stages = (batch_stage,)
    comment_handler = AsyncMock()
    monkeypatch.setattr(event_handler_reg, "get_handlers", lambda event_type: (
        [SimpleNamespace(exec_handler=comment_handler)] if event_type == EventType.ON_COMMENT else []
    ))
    incoming = batch()
    event = KiraMessageEvent(
        supported_elements=incoming.supported_elements, timestamp=1,
        message=incoming.messages[0], adapter=incoming.adapter,
    )
    handle = instance.handle_im_message if through_processor else workflow.handle_event
    tasks = [asyncio.create_task(handle(event))]
    try:
        await asyncio.wait_for(entered.wait(), timeout=1)
        tasks.append(asyncio.create_task(handle(event)))
        tasks.append(asyncio.create_task(instance.handle_cmt_event(Mock(spec=KiraCommentEvent, is_stopped=False))))
        await asyncio.sleep(0)
        assert receive_stage.run.await_count == 1
        comment_handler.assert_not_awaited()

        await asyncio.wait_for(workflow.handle_batch_event(incoming), timeout=1)
        batch_stage.run.assert_awaited_once()

        release.set()
        await asyncio.wait_for(asyncio.gather(*tasks), timeout=1)
        assert receive_stage.run.await_count == 2
        comment_handler.assert_awaited_once()
    finally:
        release.set()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


@pytest.mark.anyio
async def test_stopped_response_does_not_overwrite_previous_assistant(processor, monkeypatch):
    instance, model = processor
    model.chat.side_effect = [
        LLMResponse("first reply", tool_calls=[{
            "id": "call-1", "type": "function",
            "function": {"name": "check", "arguments": "{}"},
        }]),
        LLMResponse("stopped reply"),
    ]

    async def execute_tools(self, response, **kwargs):
        response.tool_results = [{"role": "tool", "tool_call_id": "call-1", "content": "result"}]

    async def stop_second_response(event, response):
        if response.agent_step_index == 2:
            event.stop()

    monkeypatch.setattr(event_handler_reg, "get_handlers", lambda event_type: (
        [SimpleNamespace(exec_handler=stop_second_response)]
        if event_type == EventType.ON_LLM_RESPONSE else []
    ))
    monkeypatch.setattr("core.agent.tool_executor.ToolExecutor.execute_tools", execute_tools)
    await instance.im_workflow.handle_batch_event(batch())

    memory = instance.im_workflow.ctx.session_manager.update_memory.call_args.args[1]
    assert [message.role for message in memory] == ["user", "assistant", "tool"]
    assert "first reply" in memory[1].content
    assert "stopped reply" not in memory[1].content
    request = model.chat.await_args.args[0]
    assert next(message for message in request.messages if message.role == "assistant") is memory[1]
    assert request.messages[-2].role == "tool"
    assert FINAL_STEP_HINT in request.messages[-1].content


@pytest.mark.anyio
@pytest.mark.parametrize("selection", ["global", "session", "event", "unavailable", "disabled", "no-fallback"])
async def test_build_request_selects_llm_for_session(processor, selection):
    from core.provider import LLMModelClient, ProviderAPIError, ProviderManager
    from core.workflow.src.im.context import IMBatchContext
    from core.workflow.src.im.stages.request import BuildRequestStage

    instance, _ = processor
    default = LLMModelClient(None)
    services = instance.im_workflow.ctx
    event = batch()
    event_model = LLMModelClient(None)
    session_model = LLMModelClient(None)
    if selection == "event":
        event.model_group = [event_model]
    data = {} if selection == "global" else {"llm_model": "provider:session-model"}
    services.session_manager.get_session.side_effect = None
    services.session_manager.get_session.return_value = Session("adapter", "dm", "user", data=data)
    services.provider_mgr.get_default_llm = Mock(
        wraps=lambda **kwargs: ProviderManager.get_default_llm(services.provider_mgr, **kwargs)
    )
    services.provider_mgr.get_model_client = Mock(return_value=default)
    services.provider_mgr.get_default_model_info = Mock(return_value=SimpleNamespace(
        provider_id="provider", model_id="default", model_type="llm",
    ))
    services.provider_mgr.get_llm = Mock(return_value=session_model)
    if selection in ("unavailable", "no-fallback"):
        services.provider_mgr.get_llm.side_effect = ValueError("Model unavailable")
    if selection == "disabled":
        services.provider_mgr.get_llm.side_effect = ProviderAPIError("Provider disabled")
    if selection == "no-fallback":
        services.provider_mgr.get_default_model_info.side_effect = ValueError("Global model unavailable")

    ctx = IMBatchContext(services, event)
    assert await BuildRequestStage().run(ctx) is (selection != "no-fallback")
    expected_models = {"global": [default], "session": [session_model], "event": [event_model], "unavailable": [default], "disabled": [default], "no-fallback": []}
    assert ctx.model_group == expected_models[selection]
    if selection != "event":
        services.provider_mgr.get_default_llm.assert_called_once_with(
            session=services.session_manager.get_session.return_value
        )
    else:
        services.provider_mgr.get_default_llm.assert_not_called()
    if selection in ("session", "unavailable", "disabled", "no-fallback"):
        services.provider_mgr.get_llm.assert_called_once_with("provider:session-model")
    else:
        services.provider_mgr.get_llm.assert_not_called()


@pytest.mark.anyio
@pytest.mark.parametrize("state", ["existing", "untitled", "missing"])
async def test_build_request_loads_current_session(processor, session_db, monkeypatch, state):
    from core.chat.session_manager import SessionManager
    from core.workflow.src.im.context import IMBatchContext
    from core.workflow.src.im.stages.request import BuildRequestStage

    instance, _ = processor
    services = instance.im_workflow.ctx
    manager = SessionManager(session_db, {})
    event = batch()
    event.session.session_title = "Incoming title"
    event.session.session_description = "Plugin description"
    if state != "missing":
        await manager.update_session(
            event.session.sid, title="Saved title" if state == "existing" else "",
            content=[[{"role": "user", "content": "latest history"}]],
        )
    services.session_manager = manager
    query = AsyncMock(wraps=manager.get_session)
    monkeypatch.setattr(manager, "get_session", query)
    ctx = IMBatchContext(services, event)
    assert await BuildRequestStage().run(ctx)
    query.assert_awaited_once_with(ctx.sid, ensure_session=True)
    assert event.session.content == []
    assert event.session.internal_id is None
    assert [message.content for message in ctx.request.messages] == ([] if state == "missing" else ["latest history"])
    row = await session_db.get_chat_session(ctx.sid)
    assert row["title"] == ("Saved title" if state == "existing" else "Incoming title")
    environment = services.prompt_manager.get_agent_prompt.await_args.args[0]
    assert environment["session_title"] == row["title"]
    assert environment["session_description"] == "Plugin description"


@pytest.mark.anyio
@pytest.mark.parametrize("buffered", [False, True])
@pytest.mark.parametrize("delete_before_build", [False, True])
async def test_event_session_identity_through_receive_batch_and_request(
    processor, session_db, buffered, delete_before_build,
):
    from core.chat.message_utils import KiraMessageEvent
    from core.chat.session_manager import SessionManager
    from core.workflow.src.im.batching import publish_buffered_messages
    from core.workflow.src.im.context import IMBatchContext, IMEventContext
    from core.workflow.src.im.stages.receive import ReceiveStage, RouteStage
    from core.workflow.src.im.stages.request import BuildRequestStage

    instance, _ = processor
    services = instance.im_workflow.ctx
    manager = SessionManager(session_db, {})
    services.session_manager = manager
    incoming = batch()
    event = KiraMessageEvent(
        supported_elements=incoming.supported_elements, timestamp=1,
        message=incoming.messages[0], adapter=incoming.adapter,
    )
    assert event.session.internal_id is None
    ctx = IMEventContext(services, event)
    assert await ReceiveStage().run(ctx)
    original_id = event.session.internal_id
    assert original_id.startswith("sess_")
    if buffered:
        event.buffer()
    else:
        event.trigger()
    await RouteStage().run(ctx)
    if buffered:
        assert await publish_buffered_messages(services.message_buffer, services.event_bus, ctx.sid)
    published = services.event_bus.publish.await_args.args[0]
    assert published.session is event.session
    assert published.session.internal_id == original_id
    if delete_before_build:
        await manager.delete_session(ctx.sid)
        assert published.session.internal_id == original_id
    batch_ctx = IMBatchContext(services, published)
    assert await BuildRequestStage().run(batch_ctx)
    persisted = await manager.get_session(ctx.sid)
    assert published.session.internal_id == original_id
    assert batch_ctx.stored_session.internal_id == persisted.internal_id
    assert (persisted.internal_id != original_id) is delete_before_build


@pytest.mark.anyio
@pytest.mark.parametrize("stored_title", ["Saved title", ""])
async def test_receive_keeps_event_lightweight_before_plugins(processor, session_db, monkeypatch, stored_title):
    from core.chat.message_utils import KiraMessageEvent
    from core.chat.session_manager import SessionManager
    from core.workflow.src.im.context import IMEventContext
    from core.workflow.src.im.stages.receive import ReceiveStage

    instance, _ = processor
    services = instance.im_workflow.ctx
    manager = SessionManager(session_db, {})
    incoming = batch()
    incoming.messages[0].sender.nickname = "Platform nickname"
    event = KiraMessageEvent(
        supported_elements=incoming.supported_elements, timestamp=1,
        message=incoming.messages[0], adapter=incoming.adapter,
    )
    original = event.session
    await manager.update_session(
        original.sid, title=stored_title, description="Stored description",
        content=[[{"role": "user", "content": "History"}]], data={"custom": True},
    )
    services.session_manager = manager
    query = AsyncMock(wraps=manager.get_session)
    monkeypatch.setattr(manager, "get_session", query)
    seen = []

    async def inspect_session(received):
        assert received.session is original
        assert received.session.internal_id.startswith("sess_")
        assert received.session.session_title == "Platform nickname"
        assert received.session.session_description == "Stored description"
        assert received.session.content == [] and received.session.data == {}
        seen.append(received.session)

    monkeypatch.setattr(event_handler_reg, "get_handlers", lambda event_type: (
        [SimpleNamespace(exec_handler=inspect_session)] if event_type == EventType.ON_IM_MESSAGE else []
    ))
    assert await ReceiveStage().run(IMEventContext(services, event))
    query.assert_awaited_once_with(original.sid, ensure_session=True, include_content=False)
    assert seen == [original]
    assert (await session_db.get_chat_session(original.sid))["title"] == stored_title


@pytest.mark.anyio
@pytest.mark.parametrize("outcome", ["success", "error", "cancelled"])
async def test_workflow_protects_native_and_tool_media_until_finalization(
    processor, tmp_path, monkeypatch, outcome,
):
    from core.chat.message_elements import Image
    from core.utils import media_refs

    monkeypatch.setattr(media_refs, "get_data_path", lambda: tmp_path)
    instance, model = processor
    services = instance.im_workflow.ctx
    event = batch()
    sid = event.sid
    image = Image(PNG_DATA_URL)
    references = []
    services.session_manager.get_effective_capabilities = AsyncMock(return_value={
        "image_recognition": {"mode": "native"},
    })

    async def native_content(message, session_id):
        reference = await media_refs.store_session_media(image, session_id, message.message_id)
        references.append(reference)
        return [{"type": "text", "text": message.message_str}, reference]

    services.message_media.build_native_content = native_content

    async def assert_protected():
        await asyncio.to_thread(media_refs.cleanup_session_media, sid, [])
        assert all((tmp_path / ref["path"]).exists() for ref in references)

    async def chat(_request):
        # Tools invoked by the model share the same protection as native input.
        references.append(await media_refs.store_session_media(image, sid, "tool-result"))
        await assert_protected()
        if outcome == "error":
            raise RuntimeError("model failed")
        if outcome == "cancelled":
            raise asyncio.CancelledError
        return LLMResponse("<msg><text>reply</text></msg>")

    async def save_memory(_sid, _messages):
        await assert_protected()

    model.chat.side_effect = chat
    services.session_manager.update_memory.side_effect = save_memory
    if outcome == "success":
        await instance.im_workflow.handle_batch_event(event)
        services.session_manager.update_memory.assert_awaited_once()
    else:
        error = RuntimeError if outcome == "error" else asyncio.CancelledError
        with pytest.raises(error):
            await instance.im_workflow.handle_batch_event(event)
        services.session_manager.update_memory.assert_not_awaited()

    assert len(references) == 2
    await asyncio.to_thread(media_refs.cleanup_session_media, sid, [])
    assert all(not (tmp_path / ref["path"]).exists() for ref in references)


@pytest.mark.anyio
@pytest.mark.parametrize("error_type", ["api_status", "provider"])
@pytest.mark.parametrize("after_tool_step", [False, True])
@pytest.mark.parametrize("body", [
    '<html><head><title>413 Request Entity Too Large</title></head><body><msg><text>error & body',
    '<msg><text>provider error</text></msg>',
])
async def test_provider_error_stays_internal(processor, monkeypatch, error_type, after_tool_step, body):
    import importlib

    import httpx
    from openai import APIStatusError

    from core.provider import ProviderAPIError

    main = importlib.import_module("core.plugin.builtin_plugins.kira-ai.main")
    plugin_ctx = Mock()
    plugin = main.DefaultPlugin(plugin_ctx, {})
    instance, model = processor
    if error_type == "api_status":
        error = APIStatusError(body, response=httpx.Response(
            413, request=httpx.Request("POST", "https://provider.invalid/chat"),
        ), body=body)
    else:
        error = ProviderAPIError(body)
    if after_tool_step:
        model.chat.side_effect = [LLMResponse("<msg><text>reply</text></msg>", tool_calls=[{
            "id": "call-1", "type": "function",
            "function": {"name": "check", "arguments": "{}"},
        }]), error]

        async def execute_tools(self, response, **kwargs):
            response.tool_results = [{"role": "tool", "tool_call_id": "call-1", "content": "result"}]

        monkeypatch.setattr("core.agent.tool_executor.ToolExecutor.execute_tools", execute_tools)
    else:
        model.chat.side_effect = error
    response_handler = AsyncMock(side_effect=plugin.on_llm_resp)
    observer = AsyncMock()
    exception_handler, final = AsyncMock(), AsyncMock()
    step_handler, sent_handler, parse_handler = AsyncMock(), AsyncMock(), AsyncMock()
    callbacks = {
        EventType.ON_LLM_RESPONSE: response_handler,
        EventType.ON_EXCEPTION: exception_handler,
        EventType.ON_STEP_RESULT: step_handler,
        EventType.ON_MESSAGE_SENT: sent_handler,
        EventType.AFTER_XML_PARSE: parse_handler,
        EventType.ON_FINAL_RESULT: final,
    }
    def handlers(event_type):
        if event_type == EventType.ON_LLM_RESPONSE:
            return [SimpleNamespace(exec_handler=response_handler), SimpleNamespace(exec_handler=observer)]
        return [SimpleNamespace(exec_handler=callbacks[event_type], handler=callbacks[event_type])] if event_type in callbacks else []

    monkeypatch.setattr(event_handler_reg, "get_handlers", handlers)

    await instance.im_workflow.handle_batch_event(batch())

    assert response_handler.await_count == observer.await_count == 1 + int(after_tool_step)
    assert instance.im_workflow.ctx.output_parser.parse.call_count == int(after_tool_step)
    assert instance.message_delivery.send_message_chain.await_count == int(after_tool_step)
    plugin_ctx.get_default_fast_llm_client.assert_not_called()
    plugin_ctx.get_default_llm_client.assert_not_called()
    exception_handler.assert_awaited_once()
    exception = exception_handler.await_args.args[1]
    assert exception.source == "provider" and exception.e is error
    assert exception.message == str(error)
    memory = instance.im_workflow.ctx.session_manager.update_memory.call_args.args[1]
    assert [message.role for message in memory] == (
        ["user", "assistant", "tool", "assistant"] if after_tool_step else ["user", "assistant"]
    )
    expected = f"[ProviderError] All models in the group failed to respond. {type(error).__name__}: {error}"
    assert memory[-1].content == expected
    observed_response = observer.await_args.args[1]
    assert observed_response.status == "error"
    assert observed_response.text_response == expected
    if after_tool_step:
        assert "reply" in memory[1].content
    usage = instance.im_workflow.ctx.db.add_telemetry_llm_usage.await_args.kwargs
    assert usage["success"] is False
    assert usage["source"] == "main"
    final.assert_awaited_once()
    results = final.await_args.args[1].step_results
    assert len(results) == step_handler.await_count == 1 + int(after_tool_step)
    assert results[-1].raw_output == expected
    assert results[-1].message_results == []
    assert sent_handler.await_count == parse_handler.await_count == int(after_tool_step)


@pytest.mark.anyio
async def test_provider_error_is_persisted_and_loaded_into_next_turn(processor, session_db):
    from core.chat.session_manager import SessionManager
    from core.provider import ProviderAPIError

    instance, model = processor
    services = instance.im_workflow.ctx
    config = {"bot_config": {"bot": {"max_memory_length": 10}}}
    manager = SessionManager(session_db, config)
    services.session_manager = manager
    error = ProviderAPIError("<html>413 Request Entity Too Large</html>")
    expected = f"[ProviderError] All models in the group failed to respond. ProviderAPIError: {error}"
    requests = []

    async def chat(request):
        requests.append([message.to_dict() for message in request.messages])
        if len(requests) == 1:
            raise error
        return LLMResponse("<msg><text>reply</text></msg>")

    model.chat.side_effect = chat
    event = batch()
    event.session.session_title = "Chat"
    await instance.im_workflow.handle_batch_event(event)

    services.message_delivery.send_message_chain.assert_not_awaited()
    saved = (await manager.get_session(event.sid)).flatten_content()
    assert [message["role"] for message in saved] == ["user", "assistant"]
    assert saved[-1]["content"] == expected

    reloaded_manager = SessionManager(session_db, config)
    services.session_manager = reloaded_manager
    await instance.im_workflow.handle_batch_event(batch())

    assert len(requests) == 2
    assert requests[1][1]["role"] == "assistant"
    assert requests[1][1]["content"] == expected
    services.message_delivery.send_message_chain.assert_awaited_once()
    assert services.message_delivery.send_message_chain.await_args.args[1][0].text == "reply"


@pytest.mark.anyio
@pytest.mark.parametrize("with_tool_calls", [False, True])
async def test_error_status_response_is_context_only(processor, monkeypatch, with_tool_calls):
    instance, model = processor
    text = "<msg><text>Provider returned an error & diagnostic</text></msg>"
    response = LLMResponse(text, status="error", tool_calls=[{
        "id": "call-1", "type": "function",
        "function": {"name": "check", "arguments": "{}"},
    }] if with_tool_calls else [])
    model.chat.side_effect = None
    model.chat.return_value = response
    execute_tools = AsyncMock()
    monkeypatch.setattr("core.agent.tool_executor.ToolExecutor.execute_tools", execute_tools)
    response_hook, step_hook, final_hook = AsyncMock(), AsyncMock(), AsyncMock()
    callbacks = {
        EventType.ON_LLM_RESPONSE: response_hook,
        EventType.ON_STEP_RESULT: step_hook,
        EventType.ON_FINAL_RESULT: final_hook,
    }
    monkeypatch.setattr(event_handler_reg, "get_handlers", lambda event_type: (
        [SimpleNamespace(exec_handler=callbacks[event_type])] if event_type in callbacks else []
    ))

    await instance.im_workflow.handle_batch_event(batch())

    model.chat.assert_awaited_once()
    execute_tools.assert_not_awaited()
    response_hook.assert_awaited_once()
    assert response_hook.await_args.args[1] is response
    assert response_hook.await_args.args[1].status == "error"
    instance.im_workflow.ctx.output_parser.parse.assert_not_called()
    instance.message_delivery.send_message_chain.assert_not_awaited()
    memory = instance.im_workflow.ctx.session_manager.update_memory.call_args.args[1]
    assert [message.role for message in memory] == ["user", "assistant"]
    assert memory[-1].content == text
    assert not memory[-1].tool_calls
    assert response.agent_step_index == 1
    assert instance.im_workflow.ctx.db.add_telemetry_llm_usage.await_args.kwargs["success"] is False
    step_hook.assert_awaited_once()
    result = step_hook.await_args.args[1]
    assert result.raw_output == text and result.message_results == []
    final_hook.assert_awaited_once()
    assert final_hook.await_args.args[1].step_results == [result]


@pytest.mark.anyio
@pytest.mark.parametrize("status", ["success", "error"])
async def test_builtin_xml_repair_respects_response_status(status):
    import importlib

    main = importlib.import_module("core.plugin.builtin_plugins.kira-ai.main")
    original = "<msg><text>text & data</text></msg>"
    fixed = "<msg><text>text &amp; data</text></msg>"
    client = SimpleNamespace(chat=AsyncMock(return_value=LLMResponse(fixed)))
    ctx = SimpleNamespace(get_default_fast_llm_client=Mock(return_value=client))
    plugin = main.DefaultPlugin(ctx, {})
    response = LLMResponse(original, status=status)

    await plugin.on_llm_resp(None, response)

    if status == "error":
        ctx.get_default_fast_llm_client.assert_not_called()
        client.chat.assert_not_awaited()
        assert response.text_response == original
    else:
        client.chat.assert_awaited_once()
        assert response.text_response == fixed


@pytest.mark.anyio
async def test_tool_config_is_fixed_for_one_agent_loop_and_refreshes_for_the_next(processor, monkeypatch):
    from unittest.mock import create_autospec

    from core.agent.config import ToolExecutionConfig
    from core.agent.func_tool_manager import FuncToolManager
    from core.agent.tool_executor import ToolExecutor

    instance, model = processor
    services = instance.im_workflow.ctx
    values = {
        "bot_config.agent.max_tool_loop": 3,
        "bot_config.agent.max_tool_calls_per_turn": 2,
        "bot_config.agent.tool_call_timeout": 60,
        "bot_config.agent.max_tool_output_tokens": 4,
    }
    services.config = SimpleNamespace(get_config=lambda key, default=None: values.get(key, default))
    manager = FuncToolManager(ToolExecutionConfig(max_tool_output_tokens=256))
    services.tool_manager = manager
    defaults = manager.config
    probe = AsyncMock(return_value="x" * 100)
    manager.register_tool("probe", "", {}, probe)
    execute_tools = create_autospec(ToolExecutor.execute_tools, side_effect=ToolExecutor.execute_tools)
    monkeypatch.setattr(ToolExecutor, "execute_tools", execute_tools)
    responses = []

    async def chat(request):
        if not responses:
            # Even a change during the first model call waits until the next agent loop.
            values["bot_config.agent.max_tool_loop"] = 2
            values["bot_config.agent.max_tool_calls_per_turn"] = 1
            values["bot_config.agent.tool_call_timeout"] = 0
            values["bot_config.agent.max_tool_output_tokens"] = 0
        response = LLMResponse("")
        if len(responses) % 3 < 2:
            response.tool_calls = [
                {"id": f"call-{index}", "type": "function",
                 "function": {"name": "probe", "arguments": "{}"}}
                for index in range(2)
            ]
        responses.append(response)
        return response

    model.chat.side_effect = chat
    await instance.im_workflow.handle_batch_event(batch())

    assert probe.await_count == 4
    assert model.chat.await_count == 3
    for response in responses[:2]:
        assert len(response.tool_results) == 2
        assert all(len(result["content"].encode()) <= 16 for result in response.tool_results)
    configs = [call.kwargs["config"] for call in execute_tools.await_args_list]
    assert configs == [ToolExecutionConfig(max_tool_calls_per_step=2, max_tool_output_tokens=4)] * 2
    assert configs[0] is configs[1]
    assert manager.config is defaults

    await instance.im_workflow.handle_batch_event(batch())

    assert probe.await_count == 6
    assert model.chat.await_count == 5
    for response in responses[3:5]:
        assert response.tool_results[0]["content"] == "x" * 100
        assert "Tool call limit exceeded" in response.tool_results[1]["content"]
    configs = [call.kwargs["config"] for call in execute_tools.await_args_list]
    assert configs[2:] == [ToolExecutionConfig(
        max_tool_calls_per_step=1, tool_call_timeout=None, max_tool_output_tokens=0,
    )] * 2
    assert configs[2] is configs[3]
    assert manager.config is defaults
    assert services.session_manager.update_memory.await_count == 2


@pytest.mark.anyio
async def test_steered_text_response_continues_im_loop_and_persists_instruction(processor, monkeypatch):
    from core.agent.agent_executor import AgentExecutor, IMAgentExecutionHooks

    instance, model = processor
    seen, contexts = [], []
    original_init = AgentExecutor.__init__

    class SteeringHooks(IMAgentExecutionHooks):
        def __init__(self, executor):
            self.executor = executor

        async def on_llm_response(self, ctx, response):
            contexts.append(ctx)
            if response.agent_step_index == 1:
                assert self.executor.steer("follow the updated instruction")
            return await super().on_llm_response(ctx, response)

    def initialize_executor(self, *args, **kwargs):
        original_init(self, *args, hooks=SteeringHooks(self), **kwargs)

    async def chat(request):
        seen.append([message.to_dict() for message in request.messages])
        return LLMResponse(f"<msg><text>reply {len(seen)}</text></msg>")

    monkeypatch.setattr(AgentExecutor, "__init__", initialize_executor)
    model.chat.side_effect = chat
    await instance.im_workflow.handle_batch_event(batch())

    assert model.chat.await_count == 2
    assert instance.message_delivery.send_message_chain.await_count == 2
    assert instance.im_workflow.ctx.db.add_telemetry_llm_usage.await_count == 2
    assert seen[1][-2] == {"role": "user", "content": "follow the updated instruction"}
    assert FINAL_STEP_HINT in seen[1][-1]["content"]
    memory = instance.im_workflow.ctx.session_manager.update_memory.call_args.args[1]
    assert contexts[0] is contexts[1]
    assert memory is contexts[0].new_messages
    assert [message.role for message in memory] == ["user", "assistant", "user", "assistant"]
    assert memory[2].content == "follow the updated instruction"


@pytest.mark.anyio
async def test_plugin_context_steers_running_im_turn_by_session_or_id(processor, plugin_context):
    instance, model = processor
    event = batch()
    session_without_internal_id = batch().session
    stored_session = await plugin_context.session_mgr.get_session(event.sid)
    event.session.internal_id = "sess_stale"
    started = asyncio.Event()
    resume = asyncio.Event()
    seen = []

    async def chat(request):
        seen.append([message.to_dict() for message in request.messages])
        if len(seen) == 1:
            started.set()
            await resume.wait()
        else:
            assert not plugin_context.steer_main_agent(event.sid, "no steps left")
        return LLMResponse("<msg><text>reply</text></msg>")

    model.chat.side_effect = chat
    assert not plugin_context.steer_main_agent(event.sid, "before execution")
    task = asyncio.create_task(instance.im_workflow.handle_batch_event(event))
    try:
        await asyncio.wait_for(started.wait(), timeout=5)
        assert not plugin_context.steer_main_agent("adapter:dm:other", "other session")
        assert not plugin_context.steer_main_agent(event.session.internal_id, "stale internal ID")
        assert not plugin_context.steer_main_agent(event.session, "stale session")
        assert plugin_context.steer_main_agent(event.sid, "first instruction")
        assert plugin_context.steer_main_agent("sess_test", OpenAIMessage(role="user", content="second instruction"))
        assert plugin_context.steer_main_agent(stored_session, "third instruction")
        assert plugin_context.steer_main_agent(session_without_internal_id, "fourth instruction")
        assert len(seen) == 1
        resume.set()
        await task
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    assert len(seen) == 2
    instructions = ["first instruction", "second instruction", "third instruction", "fourth instruction"]
    assert seen[1][-5:-1] == [{"role": "user", "content": instruction} for instruction in instructions]
    assert FINAL_STEP_HINT in seen[1][-1]["content"]
    memory = instance.im_workflow.ctx.session_manager.update_memory.call_args.args[1]
    assert [message.content for message in memory[2:-1]] == instructions
    assert not plugin_context.steer_main_agent(event.sid, "after completion")
    assert not plugin_context.steer_main_agent("sess_test", "after completion")


@pytest.mark.anyio
async def test_batch_received_can_stop_before_waiting_for_session_lock(processor, monkeypatch):
    instance, model = processor
    workflow = instance.im_workflow
    event = batch()
    intercept = AsyncMock(side_effect=lambda incoming: incoming.stop())
    later = AsyncMock()

    def handlers(event_type):
        if event_type == EventType.ON_IM_BATCH_RECEIVED:
            return [SimpleNamespace(exec_handler=intercept), SimpleNamespace(exec_handler=later)]
        return []

    monkeypatch.setattr(event_handler_reg, "get_handlers", handlers)
    async with workflow._get_session_lock(event.sid):
        await asyncio.wait_for(workflow.handle_batch_event(event), timeout=5)

    intercept.assert_awaited_once_with(event)
    later.assert_not_awaited()
    workflow.ctx.message_history.record_incoming_safely.assert_not_awaited()
    model.chat.assert_not_awaited()
    workflow.ctx.session_manager.update_memory.assert_not_awaited()


@pytest.mark.anyio
@pytest.mark.parametrize("exit_mode", ["cancel", "error", "stop", "cancel_waiter"])
async def test_same_session_turns_wait_and_release_after_exit(
    processor,
    plugin_context,
    exit_mode,
):
    instance, model = processor
    workflow = instance.im_workflow
    first, second = batch(), batch()
    started, resume = asyncio.Event(), asyncio.Event()

    async def chat(request):
        if model.chat.await_count == 1:
            started.set()
            await resume.wait()
            if exit_mode == "error":
                raise RuntimeError("model failed")
        return LLMResponse("<msg><text>reply</text></msg>")

    model.chat.side_effect = chat
    first_task = asyncio.create_task(workflow.handle_batch_event(first))
    tasks = [first_task]
    try:
        await asyncio.wait_for(started.wait(), timeout=5)
        second_task = asyncio.create_task(workflow.handle_batch_event(second))
        tasks.append(second_task)
        await asyncio.sleep(0)
        assert model.chat.await_count == 1
        assert not second_task.done()
        assert plugin_context.steer_main_agent(first.sid, "first turn only")
        assert plugin_context.steer_main_agent("sess_test", "same active turn")

        if exit_mode == "cancel_waiter":
            second_task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await second_task
            second_task = asyncio.create_task(workflow.handle_batch_event(batch()))
            tasks.append(second_task)
            await asyncio.sleep(0)
            assert model.chat.await_count == 1

        if exit_mode == "cancel":
            first_task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await first_task
        elif exit_mode == "error":
            resume.set()
            with pytest.raises(RuntimeError, match="model failed"):
                await first_task
        else:
            first.stop()
            resume.set()
            await first_task

        await asyncio.wait_for(second_task, timeout=5)
        # Steering adds one model step when the first turn completes normally.
        assert model.chat.await_count == (
            3 if exit_mode in {"stop", "cancel_waiter"} else 2
        )
        assert not plugin_context.steer_main_agent(first.sid, "finished")
        assert len(workflow._session_turn_locks) == 1
        assert not workflow._session_turn_locks[batch().sid].locked()
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


@pytest.mark.anyio
async def test_queued_turn_reads_history_after_previous_save(
    processor, session_db
):
    instance, model = processor
    workflow = instance.im_workflow
    manager = SessionManager(
        session_db, {"bot_config": {"bot": {"max_memory_length": 10}}}
    )
    workflow.ctx.session_manager = manager
    saving, resume_save = asyncio.Event(), asyncio.Event()
    save_memory = manager.update_memory
    snapshots = []

    async def delayed_save(sid, messages):
        if not saving.is_set():
            saving.set()
            await resume_save.wait()
        return await save_memory(sid, messages)

    manager.update_memory = delayed_save

    async def chat(request):
        snapshots.append([message.to_dict() for message in request.messages])
        return LLMResponse("<msg><text>reply</text></msg>")

    model.chat.side_effect = chat
    tasks = [asyncio.create_task(workflow.handle_batch_event(batch()))]
    try:
        await asyncio.wait_for(saving.wait(), timeout=5)
        tasks.append(asyncio.create_task(workflow.handle_batch_event(batch())))
        await asyncio.sleep(0)
        assert len(snapshots) == 1
        resume_save.set()
        await asyncio.wait_for(asyncio.gather(*tasks), timeout=5)
        saved = (await manager.get_session(batch().sid)).flatten_content()
        assert [(m["role"], m["content"]) for m in snapshots[1][:2]] == [
            (m["role"], m["content"]) for m in saved[:2]
        ]
        assert [message["role"] for message in saved] == [
            "user",
            "assistant",
            "user",
            "assistant",
        ]
        assert len(workflow._session_turn_locks) == 1
        assert not workflow._session_turn_locks[batch().sid].locked()
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
