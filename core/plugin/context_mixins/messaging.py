from __future__ import annotations

import inspect
import time
from collections.abc import Callable
from typing import TYPE_CHECKING

from core.adapter import AdapterManager, IMCapability
from core.chat import (
    Group,
    KiraIMMessage,
    KiraIMSentResult,
    KiraMessageEvent,
    MessageChain,
    Session,
    User,
)
from core.chat.message_router import MessageRouter
from core.chat.session_buffer import SessionBuffer
from core.chat.session_manager import SessionManager
from core.config import KiraConfig
from core.event_bus import EventBus
from core.workflow.src.im.batching import publish_buffered_messages

if TYPE_CHECKING:
    from core.chat.session_buffer import SessionBufferManager

    from ..manager import PluginManager


class MessagingMixin:
    session_buffer_mgr: SessionBufferManager
    config: KiraConfig
    session_mgr: SessionManager
    event_bus: EventBus
    plugin_mgr: PluginManager | None
    adapter_mgr: AdapterManager
    message_router: MessageRouter

    def get_buffer(self, sid: str) -> SessionBuffer:
        buffer = self.session_buffer_mgr.get_buffer(sid)
        return buffer

    async def get_session_capabilities(self, sid: str) -> dict:
        global_capabilities = self.config.get_config("bot_config.capabilities", {})
        return await self.session_mgr.get_effective_capabilities(
            sid, global_capabilities
        )

    async def flush_session_messages(
        self,
        sid: str,
        filter_fn: Callable[[KiraMessageEvent], bool] | None = None,
    ) -> bool:
        """Publish matching buffered events, leaving unmatched events buffered.

        Return True when a batch is published, or False when no events match.
        Publication does not imply processing has completed. Errors propagate.
        """
        return await publish_buffered_messages(
            self.session_buffer_mgr,
            self.event_bus,
            sid,
            filter_fn=filter_fn,
        )

    async def emit_custom_event(self, event_name: str, payload: dict | None = None):
        from core.chat.message_utils import KiraCustomEvent

        plugin_id = None
        frame = inspect.currentframe().f_back
        if frame and self.plugin_mgr:
            module_name = frame.f_globals.get("__name__", "")
            plugin_id = self.plugin_mgr.get_plugin_id_for_module(module_name)

        event = KiraCustomEvent(
            event_name=event_name,
            source_plugin=plugin_id or "unknown",
            payload=payload or {},
            timestamp=int(time.time()),
        )

        await self.event_bus.publish(event)
        return event

    async def publish_notice(
        self,
        session: Session | str,
        chain: MessageChain,
        is_mentioned: bool = True,
        *,
        extra: dict | None = None,
    ):
        """Publish an IM system notice, preserving internal extra metadata through batching."""
        target = await self.session_mgr.resolve_session(session)
        adapter = self.adapter_mgr.get_adapter(target.adapter_name)
        if adapter is None:
            raise ValueError(f"Failed to get adapter: {target.adapter_name}")
        try:
            im = adapter.get_capability(IMCapability)
        except ValueError:
            supported_elements = []
        else:
            supported_elements = list(
                (await im.get_message_metadata()).supported_elements
            )
        now = int(time.time())
        event = KiraMessageEvent(
            adapter=adapter.info,
            supported_elements=supported_elements,
            message=KiraIMMessage(
                timestamp=now,
                sender=User(
                    user_id=target.session_id
                    if target.session_type == "dm"
                    else "unknown",
                    nickname="system",
                ),
                group=Group(group_id=target.session_id)
                if target.session_type == "gm"
                else None,
                message_id="system_message",
                self_id=adapter.config.get("self_id"),
                is_notice=True,
                is_mentioned=is_mentioned,
                extra=dict(extra) if extra is not None else None,
                chain=chain,
            ),
            timestamp=now,
        )
        event.session = target
        await self.event_bus.publish(event)

    async def send_message_chain(
        self, session: Session | str, chain: MessageChain, *, bot: User | None = None
    ) -> KiraIMSentResult:
        """
        Send a message chain to the specified session.
        :param session: Full Session object, stored internal ID, or routing SID.
        :param chain: MessageChain object
        :param bot: Bot identity to include in outgoing history.
        :return: KiraIMSentResult object
        """
        target = await self.session_mgr.resolve_session(session)
        return await self.message_router.send_message_chain(
            target,
            chain,
            bot=bot,
        )
