from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum, IntEnum
from typing import Any

from core.logging_manager import get_logger

logger = get_logger("hook", "orange")


class Priority(IntEnum):
    """Priority of event handlers, DO NOT use SYS_LOW or SYS_HIGH in user plugins"""

    SYS_LOW = -100
    LOW = -50
    MEDIUM = 0
    HIGH = 50
    SYS_HIGH = 100


class EventType(Enum):
    ON_COMMENT = "on_comment"  # A comment received from a feed adapter
    ON_IM_MESSAGE = "on_im_message"  # 消息到达时
    ON_MESSAGE_BUFFERED = "on_message_buffered"  # 消息进入缓冲区后
    ON_IM_BATCH_RECEIVED = "on_im_batch_received"
    ON_IM_BATCH_MESSAGE = "on_im_batch_message"  # 消息合并后
    ON_LLM_REQUEST = "on_llm_request"  # LLM请求前
    ON_LLM_RESPONSE = "on_llm_response"  # LLM 原始输出
    AFTER_XML_PARSE = (
        "after_xml_parse"  # XML 解析后 (list[MessageChain | RootTagAction])
    )
    ON_TOOL_CALL = "on_tool_call"  # Before executing a resolved tool call
    ON_TOOL_RESULT = "on_tool_result"  # 工具调用结果
    ON_MESSAGE_SENT = "on_message_sent"  # 单条消息发送后
    ON_STEP_RESULT = "on_step_result"  # Agent 步骤结果
    ON_FINAL_RESULT = "on_final_result"  # 最终消息结果
    ON_LOADED = "on_loaded"  # 所有插件加载完成后
    ON_SHUTDOWN = "on_shutdown"  # 系统即将关闭
    ON_EXCEPTION = "on_exception"  # 异常发生时
    ON_CUSTOM_EVENT = "on_custom_event"  # 插件自定义事件


# eq=False keeps identity-based equality/hash so that del_handler removes the
# exact handler instance, not a different field-identical one.
@dataclass(eq=False)
class EventHandler:
    event_type: EventType

    priority: Priority | int

    handler: Callable

    desc: str | None = None

    def __lt__(self, other):
        return self.priority < other.priority

    def __gt__(self, other):
        return self.priority > other.priority

    async def exec_handler(self, *args, **kwargs):
        event = args[0] if args else None
        if self.event_type == EventType.ON_TOOL_CALL:
            event = getattr(event, "event", None)
        try:
            await self.handler(*args, **kwargs)
        except Exception as e:
            import traceback as tb

            logger.error(tb.format_exc())
            if self.event_type != EventType.ON_EXCEPTION:
                from core.chat.message_utils import KiraExceptionEvent
                from core.plugin.registry import get_obj_plugin_id

                exc_event = KiraExceptionEvent(
                    name=type(e).__name__,
                    message=str(e),
                    traceback=tb.format_exc(),
                    stage=self.event_type.value,
                    source="plugin",
                    comp_id=get_obj_plugin_id(self.handler),
                    e=e,
                )
                for h in event_handler_reg.get_handlers(EventType.ON_EXCEPTION):
                    try:
                        await h.handler(event, exc_event)
                    except Exception:
                        logger.error(tb.format_exc())
            if self.event_type == EventType.ON_TOOL_CALL:
                raise


class EventHandlerRegistry:
    def __init__(self) -> None:
        self._handlers: dict[Any, list[EventHandler]] = {}

    def register(self, eh: EventHandler) -> None:
        # Active dispatches retain their list until the next event.
        self._handlers[eh.event_type] = sorted(
            [*self._handlers.get(eh.event_type, []), eh], reverse=True
        )

    def get_handlers(self, event_type: EventType) -> list[EventHandler]:
        return self._handlers.setdefault(event_type, [])

    def del_handler(self, handler: EventHandler) -> None:
        for event_type, handlers in self._handlers.items():
            if handler in handlers:
                updated = handlers.copy()
                updated.remove(handler)
                self._handlers[event_type] = updated
                break


event_handler_reg = EventHandlerRegistry()
