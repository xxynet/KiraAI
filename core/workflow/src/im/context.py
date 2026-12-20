from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from core.agent.main_agent_runs import MainAgentRuns
from core.agent.message import OpenAIMessage
from core.chat.message_utils import (
    KiraMessageBatchEvent,
    KiraMessageEvent,
    KiraStepResult,
)
from core.provider import LLMModelClient, LLMRequest
from core.tag import TagSet

from .output_parser import OutputParser, XMLOutputParser

if TYPE_CHECKING:
    from core.agent.func_tool_manager import FuncToolManager
    from core.agent.mcp_mgr import MCPManager
    from core.agent.skills_mgr import SkillsManager
    from core.agent.subagent_manager import SubAgentManager
    from core.chat.message_history import MessageHistoryService
    from core.chat.message_router import MessageRouter
    from core.chat.session import Session
    from core.chat.session_buffer import SessionBufferManager
    from core.chat.session_manager import SessionManager
    from core.config import KiraConfig
    from core.db.service import DatabaseService
    from core.event_bus import EventBus
    from core.prompt_manager import PromptManager
    from core.provider import ProviderManager
    from core.workflow.src.im.message_delivery import MessageDeliveryService
    from core.workflow.src.im.message_formatter import MessageFormatter
    from core.workflow.src.im.native_content import MessageMediaService


@dataclass(slots=True)
class IMWorkflowContext:
    """Services shared by IM stages without depending on the event dispatcher."""

    message_formatter: MessageFormatter
    message_media: MessageMediaService
    message_buffer: SessionBufferManager
    message_delivery: MessageDeliveryService
    message_router: MessageRouter
    config: KiraConfig
    session_manager: SessionManager
    prompt_manager: PromptManager
    provider_mgr: ProviderManager
    tool_manager: FuncToolManager
    skills_manager: SkillsManager
    subagent_manager: SubAgentManager
    mcp_manager: MCPManager
    db: DatabaseService
    event_bus: EventBus
    message_history: MessageHistoryService | None = None
    main_agent_runs: MainAgentRuns = field(default_factory=MainAgentRuns)
    output_parser: OutputParser = field(default_factory=XMLOutputParser)


@dataclass(slots=True)
class IMEventContext:
    services: IMWorkflowContext
    event: KiraMessageEvent

    sid: str = field(init=False)

    def __post_init__(self):
        self.sid = self.event.session.sid


@dataclass(slots=True)
class IMBatchContext:
    """Mutable state belongs to one batch and is never stored on a stage."""

    services: IMWorkflowContext
    event: KiraMessageBatchEvent
    image_mode: str = "vlm_description"
    incoming_record_ids: dict[int, str | None] = field(default_factory=dict)
    request: LLMRequest | None = None
    tag_set: TagSet = field(default_factory=TagSet)
    model_group: list[LLMModelClient] = field(default_factory=list)
    new_messages: list[OpenAIMessage] = field(default_factory=list)
    turn_steps: list[KiraStepResult] = field(default_factory=list)

    sid: str = field(init=False)
    stored_session: Session | None = field(default=None, init=False)

    def __post_init__(self):
        self.sid = self.event.session.sid
