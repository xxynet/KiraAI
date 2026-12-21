from __future__ import annotations

import asyncio
import xml.etree.ElementTree as ET
from asyncio import Lock
from typing import TYPE_CHECKING

from deprecated import deprecated

from core.adapter.capabilities import IMCapability
from core.chat.message_utils import KiraIMSentResult, MessageChain
from core.chat.session import Session
from core.logging_manager import get_logger

from .output_parser import XMLOutputParser

if TYPE_CHECKING:
    from core.adapter import AdapterManager
    from core.chat.message_history import MessageHistoryService
    from core.config.config_loader import KiraConfig
    from core.persona import PersonaManager
    from core.tag import RootTagAction, TagSet

logger = get_logger("message", "cyan")


class MessageDeliveryService:
    """Own message sending, delivery history, and session send locks."""

    def __init__(
        self,
        kira_config: KiraConfig,
        adapter_mgr: AdapterManager,
        persona_mgr: PersonaManager | None,
        message_history: MessageHistoryService | None = None,
    ) -> None:
        self.kira_config = kira_config
        self.adapter_mgr = adapter_mgr
        self.message_history = message_history
        self.persona_mgr = persona_mgr
        self.session_locks: dict[str, asyncio.Lock] = {}

    def _read_delay(self, key: str, default: float) -> float:
        value = self.kira_config.get_config(key, default)
        try:
            return float(value)
        except (TypeError, ValueError):
            logger.warning("Invalid %s value; using default of %s", key, default)
            return default

    @property
    def min_message_delay(self) -> float:
        return self._read_delay("bot_config.bot.min_message_delay", 0.8)

    @property
    def max_message_delay(self) -> float:
        return self._read_delay("bot_config.bot.max_message_delay", 1.5)

    def get_session_lock(self, sid: Session | str) -> Lock:
        """get session lock to avoid sending message simultaneously"""
        sid = str(sid)
        if sid not in self.session_locks:
            self.session_locks[sid] = asyncio.Lock()
        return self.session_locks[sid]

    async def send_message_chain(
        self,
        session: Session | str,
        chain: MessageChain,
    ) -> KiraIMSentResult:
        """Deliver to an IM session. Routing SIDs are accepted for direct callers."""
        if isinstance(session, str):
            session = Session.from_sid(session)
        if not session.adapter_name or not session.peer_id:
            raise ValueError("Invalid session routing key")
        adapter = self.adapter_mgr.get_adapter(session.adapter_name)
        if adapter is None:
            raise ValueError(f"Adapter '{session.adapter_name}' is not available")
        if session.session_type not in {"dm", "gm"}:
            raise ValueError("chat_type must be 'dm' or 'gm'")
        target = adapter.get_capability(IMCapability)

        history = getattr(self, "message_history", None)
        record_id = None
        if history is not None and chain:
            try:
                bot = target.bot
                bot_id = bot.user_id if bot is not None else None
                sender_name = bot.nickname if bot is not None else None
                if not isinstance(sender_name, str) or not sender_name.strip():
                    sender_name = None
                    if self.persona_mgr is not None:
                        try:
                            persona = await self.persona_mgr.get_persona()
                            name = persona.name if persona is not None else None
                            if isinstance(name, str) and name.strip():
                                sender_name = name
                        except Exception as exc:
                            logger.warning(
                                "Unable to resolve persona name (%s)",
                                type(exc).__name__,
                            )
                record_id = await history.record_outgoing(
                    session.sid,
                    chain,
                    platform=adapter.info.platform,
                    self_id=str(bot_id) if bot_id is not None else None,
                    sender_name=sender_name,
                )
            except Exception as exc:
                logger.error(
                    "Unable to store outgoing message (%s)", type(exc).__name__
                )

        async def finish(status, platform_id=None, error_type=None):
            if record_id:
                try:
                    await history.finish_outgoing(
                        record_id,
                        status=status,
                        platform_message_id=platform_id,
                        error_type=error_type,
                    )
                except Exception as exc:
                    logger.error(
                        "Unable to update delivery status (%s)", type(exc).__name__
                    )

        try:
            if session.session_type == "dm":
                result = await target.send_direct_message(session.peer_id, chain)
            else:
                result = await target.send_group_message(session.peer_id, chain)
        except BaseException as exc:
            await finish("unknown", error_type=type(exc).__name__)
            raise
        if not result:
            result = KiraIMSentResult(ok=False)
        await finish("sent" if result.ok else "failed", result.message_id)
        result.history_id = record_id
        return result

    @staticmethod
    @deprecated("Use XMLOutputParser.parse() followed by await parsed.prepare()")
    async def parse_xml(
        xml_data, tag_set: TagSet
    ) -> list[MessageChain | RootTagAction]:
        parsed = XMLOutputParser().parse(xml_data, tag_set)
        await parsed.prepare()
        return parsed.actions

    @staticmethod
    @deprecated("Use ParsedOutput.attach_message_id() and serialize()")
    def add_message_ids(xml_data: str, message_results: list[KiraIMSentResult]) -> str:
        """Legacy callers only have positional receipts, without prepared chains."""
        try:
            root = ET.fromstring(f"<root>{xml_data}</root>")
            for node, result in zip(root.findall("msg"), message_results, strict=False):
                node.set("message_id", result.message_id or "")
            return ET.tostring(root, encoding="unicode")[6:-7]
        except Exception:
            logger.exception("Error adding message IDs")
            return xml_data
