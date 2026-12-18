from __future__ import annotations

from typing import TYPE_CHECKING

from core.chat.message_elements import BaseMessageElement, MessageElementContext
from core.chat.message_utils import MessageChain

if TYPE_CHECKING:
    from core.chat.session_manager import SessionManager
    from core.config import KiraConfig
    from core.image_desc_cache import ImageDescCache
    from core.provider import ProviderManager


class MessageFormatter:
    """Convert message chains to model input using explicitly supplied services."""

    def __init__(
        self,
        config: KiraConfig,
        provider_mgr: ProviderManager | None = None,
        session_manager: SessionManager | None = None,
        image_desc_cache: ImageDescCache | None = None,
    ):
        self.kira_config = config
        self.provider_mgr = provider_mgr
        self.session_manager = session_manager
        self.image_desc_cache = image_desc_cache

    async def format_to_text(
        self,
        message_chain: MessageChain | list[BaseMessageElement],
        session_id: str | None = None,
        capabilities: dict | None = None,
    ) -> str:
        """将平台使用标准消息格式封装的消息转换为LLM可以接收的字符串"""
        if capabilities is None:
            global_capabilities = self.kira_config.get_config(
                "bot_config.capabilities", {}
            )
            if not isinstance(global_capabilities, dict):
                global_capabilities = {}
            capabilities = (
                await self.session_manager.get_effective_capabilities(
                    session_id, global_capabilities
                )
                if session_id and self.session_manager is not None
                else global_capabilities
            )
        if not isinstance(capabilities, dict):
            capabilities = {}
        image_recognition = capabilities.get("image_recognition", {})
        if not isinstance(image_recognition, dict) or not image_recognition:
            image_recognition = {
                "mode": self.kira_config.get_config(
                    "bot_config.capabilities.image_recognition.mode", "vlm_description"
                )
            }
            capabilities = {**capabilities, "image_recognition": image_recognition}
        if not isinstance(message_chain, MessageChain):
            message_chain = MessageChain(message_chain)
        ctx = MessageElementContext(
            capabilities=capabilities,
            provider_mgr=self.provider_mgr,
            image_desc_cache=self.image_desc_cache,
            lang=self.kira_config.get_config("locale.lang", "en") or "en",
        )
        return await message_chain.to_text(ctx)
