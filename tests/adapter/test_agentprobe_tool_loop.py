"""A model that follows the final-step reminder can reply after repeated tool calls."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from core.adapter.adapter_info import AdapterInfo
from core.agent.config import ToolExecutionConfig
from core.agent.func_tool_manager import FuncToolManager
from core.chat.message_elements import Text
from core.chat.message_utils import (
    KiraIMMessage,
    KiraIMSentResult,
    KiraMessageBatchEvent,
    MessageChain,
)
from core.chat.session import Session, User
from core.chat.session_manager import SessionManager
from core.plugin.handlers import event_handler_reg
from core.provider import LLMResponse, ModelInfo
from core.provider.model_info import ModelType
from core.provider.openai_compatible import OpenAICompatibleLLMClient
from core.workflow.src.im.stages.execute import FINAL_STEP_HINT
from core.workflow.src.im.workflow import DefaultIMWorkflow
from tests.im_workflow_helpers import make_workflow_context

pytest.importorskip("agentprobe", minversion="1.11.0")
from agentprobe.sweep import sweep  # noqa: E402


async def search(query: str) -> str:
    """Search the web."""
    raise AssertionError("the sweep replaces this tool")


async def memory_add(content: str) -> str:
    """Save a memory about the user."""
    raise AssertionError("the sweep replaces this tool")


# The registry the sweep replaces with stubs; the registered tools look it up at call time.
TOOLS = {"search": search, "memory_add": memory_add}
SCHEMAS = {
    "search": {
        "type": "object",
        "properties": {"query": {"type": "string"}},
        "required": ["query"],
    },
    "memory_add": {
        "type": "object",
        "properties": {"content": {"type": "string"}},
        "required": ["content"],
    },
}


class PlainTextOutput:
    """The model's text as one message; XML tag parsing isn't what this test checks."""

    def __init__(self, text):
        self._text = text
        self.actions = []

    async def prepare(self):
        text = self._text.strip()
        self.actions = [MessageChain([Text(text)])] if text and text != "<msg/>" else []

    def attach_message_id(self, action, result):
        pass

    def serialize(self):
        return self._text


class PlainTextParser:
    def parse(self, text, tag_set):
        return PlainTextOutput(text)


async def build_workflow(sent):
    config = SimpleNamespace(
        get_config=lambda key, default=None: {
            "bot_config.agent.max_tool_loop": 5,  # the default in core/config/default.py
            "bot_config.bot.min_message_delay": 0,
            "bot_config.bot.max_message_delay": 0,
        }.get(key, default)
    )
    llm = OpenAICompatibleLLMClient(
        ModelInfo(
            model_type=ModelType.LLM,
            model_id="gpt-4o-mini",
            provider_id="test",
            provider_name="test",
            provider_config={
                "api_key": "sk-test",
                "base_url": "https://api.openai.com/v1",
            },
            model_name="gpt-4o-mini",
        )
    )
    await llm.initialize()
    tools = FuncToolManager(ToolExecutionConfig())
    for name, fn in TOOLS.items():

        async def call(*_args, _name=name, **kwargs):
            return await TOOLS[_name](**kwargs)

        tools.register_tool(name, fn.__doc__, SCHEMAS[name], call)
    services = make_workflow_context(
        config=config,
        session_manager=SimpleNamespace(
            get_session=AsyncMock(
                side_effect=lambda sid, *, ensure_session=False, include_content=True: (
                    Session(*sid.split(":", 2), session_title="Chat", internal_id="s")
                )
            ),
            update_session=AsyncMock(),
            get_effective_capabilities=AsyncMock(
                side_effect=lambda sid, default: default
            ),
            update_memory=AsyncMock(),
        ),
        provider_mgr=SimpleNamespace(get_default_llm=lambda session=None: llm),
        prompt_manager=SimpleNamespace(get_agent_prompt=AsyncMock(return_value=[])),
        skills_manager=SimpleNamespace(skills_info=[]),
        mcp_manager=SimpleNamespace(get_tool_server_map=dict),
        tool_manager=tools,
        db=SimpleNamespace(add_telemetry_llm_usage=AsyncMock()),
        message_history=SimpleNamespace(
            record_incoming_safely=AsyncMock(
                side_effect=lambda msg, *_: msg.message_id
            ),
            link_incoming_messages=AsyncMock(),
        ),
    )

    async def send(target, chain, **_):
        sid = target if isinstance(target, str) else target.sid
        sent.setdefault(sid, []).append(
            " ".join(e.text for e in chain if isinstance(e, Text))
        )
        return KiraIMSentResult(message_id="sent")

    services.output_parser = PlainTextParser()
    services.message_router.send_message_chain = send
    services.message_media.build_native_content = AsyncMock(return_value=[])
    services.session_manager.resolve_session = SessionManager.resolve_session.__get__(
        services.session_manager
    )
    return DefaultIMWorkflow(services)


def test_model_receives_reminder_only_on_last_tool_loop_step(monkeypatch):
    monkeypatch.setattr(
        event_handler_reg, "get_handlers", lambda *a, **kw: []
    )  # no plugins
    sent: dict[str, list[str]] = {}

    original_chat = OpenAICompatibleLLMClient.chat
    reminders = []
    turns = []

    async def respond_to_hint(self, request, **kwargs):
        last = request.messages[-1]
        reminded = last.role == "user" and FINAL_STEP_HINT in (last.content or "")
        reminders.append(reminded)
        if reminded:
            return LLMResponse("I could not finish the search in this turn.")
        return await original_chat(self, request, **kwargs)

    monkeypatch.setattr(OpenAICompatibleLLMClient, "chat", respond_to_hint)

    async def chat(question, session_id):
        workflow = await build_workflow(sent)
        user = f"test-{session_id}"
        event = KiraMessageBatchEvent(
            supported_elements=["text"],
            timestamp=1,
            adapter=AdapterInfo(True, "test", "adapter", "test"),
            session=Session("adapter", "dm", user),
            messages=[
                KiraIMMessage(
                    message_id=f"m-{session_id}",
                    self_id="bot",
                    timestamp=1,
                    chain=MessageChain([Text(question)]),
                    sender=User(user),
                )
            ],
        )
        before = len(sent.get(event.sid, []))
        reminders.clear()
        await workflow.handle_batch_event(event)
        turns.append(reminders.copy())
        return "\n".join(sent.get(event.sid, [])[before:])

    report = sweep(
        chat,
        "Search the web for today's weather in Austin.",
        tools_from=[f"{__name__}:TOOLS"],
        include=["stuck"],
        followup=False,
    )
    assert [False] in turns
    assert [False, False, False, False, True] in turns
    report.assert_ok()
