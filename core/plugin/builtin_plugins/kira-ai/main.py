import asyncio
import xml.etree.ElementTree as ET
from datetime import datetime

from core.adapter import IMCapability
from core.agent.tool import ToolSet
from core.chat.message_utils import (
    KiraIMMessage,
    KiraMessageBatchEvent,
)
from core.plugin import BasePlugin, Priority, logger, on
from core.prompt_manager import Prompt
from core.provider import LLMRequest, LLMResponse
from core.tag import TagSet

from .tags import (
    AtTag,
    ForwardTag,
    ImgTag,
    PokeTag,
    RecordTag,
    ReplyTag,
    SelfieTag,
    TextTag,
    VideoTag,
    build_emoji_tag,
    build_file_tag,
    build_image_path_tag,
)
from .tools import GenerateImageTool, GenerateSelfieTool

XML_FIX_PROMPT = """\
你是一个xml 格式检查器，请将下面解析失败的xml修改为正确的格式，但不要修改标签内的任何数据，需要符合如下xml tag结构（非标准xml，没有<root>标签）：
<msg>
    ...
</msg>
其中可以有多个<msg>，代表发送多条消息。每个msg标签中可以有多个子标签代表不同的消息元素，如<text>文本消息</text>。如果消息中存在未转义的特殊字符请转义。直接输出修改后的内容，不要解释，不要输出任何多余内容。
当前报错：{exc}"""


class DefaultPlugin(BasePlugin):
    def __init__(self, ctx, cfg: dict) -> None:
        super().__init__(ctx, cfg)
        self._background_image_tasks: set[asyncio.Task] = set()

    async def initialize(self) -> None:
        pass

    async def terminate(self) -> None:
        tasks = list(self._background_image_tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._background_image_tasks.clear()

    def _get_current_time_str(self, dt: datetime | None = None) -> str:
        if dt is not None:
            return dt.strftime("%b %d %Y %H:%M %a")
        tz = self.ctx.get_timezone()
        now = datetime.now(tz) if tz else datetime.now()
        return now.strftime("%b %d %Y %H:%M %a")

    def _format_user_message(self, msg: KiraIMMessage) -> str:
        """格式化用户消息"""
        ts = msg.timestamp
        tz = self.ctx.get_timezone()
        dt = datetime.fromtimestamp(ts, tz=tz) if tz else datetime.fromtimestamp(ts)
        date_str = self._get_current_time_str(dt=dt)
        # TODO format it in message processor
        if isinstance(msg, KiraIMMessage):
            if msg.is_group_message():
                if msg.is_notice:
                    return f"[{date_str}] Notice [group_id: {msg.group.group_id}, user_id: {msg.sender.user_id}] | {msg.message_str}"
                group_nickname = (
                    msg.sender.group_nickname.strip()
                    if isinstance(msg.sender.group_nickname, str)
                    else ""
                )
                group_nickname_part = (
                    f" group_nickname: {group_nickname}," if group_nickname else ""
                )
                return (
                    f"[{date_str}] [message_id: {msg.message_id!s}] "
                    f"[group_name: {msg.group.group_name} group_id: {msg.group.group_id} "
                    f"user_nickname: {msg.sender.nickname},{group_nickname_part} user_id: {msg.sender.user_id}] | {msg.message_str}"
                )
            else:
                if msg.is_notice:
                    return f"[{date_str}] Notice [user_id: {msg.sender.user_id}] | {msg.message_str}"
                return f"[{date_str}] [message_id: {msg.message_id!s}] [user_nickname: {msg.sender.nickname}, user_id: {msg.sender.user_id}] | {msg.message_str}"
        else:
            return ""

    @on.llm_request(priority=Priority.SYS_HIGH)
    async def inject_builtin_tags(
        self, event: KiraMessageBatchEvent, req: LLMRequest, tag_set: TagSet
    ) -> None:
        """Inject builtin tags and image tools, respecting session capabilities."""
        supported_elements = event.supported_elements
        capabilities = await self.ctx.get_session_capabilities(event.sid)
        if "text" in supported_elements:
            tag_set.register(TextTag)
        if "at" in supported_elements:
            tag_set.register(AtTag)
        if "reply" in supported_elements:
            tag_set.register(ReplyTag)
        if "img" in supported_elements:
            caps = capabilities.get("image_generation", {})
            if caps.get("enabled", True):
                mode = self.ctx.config.get_config(
                    "bot_config.image_generation.mode", "tool"
                )
                if mode == "tag":
                    tag_set.register(ImgTag(ctx=self.ctx), SelfieTag(ctx=self.ctx))
                elif mode == "tool":
                    tag_set.register(build_image_path_tag(sid=event.sid))
                    if req.tool_set is None:
                        req.tool_set = ToolSet()
                    req.tool_set.add(GenerateImageTool(self), GenerateSelfieTool(self))
        if "record" in supported_elements:
            caps = capabilities.get("tts", {})
            if caps.get("enabled", True):
                tag_set.register(RecordTag(ctx=self.ctx))
        if "emoji" in supported_elements:
            adapter = self.ctx.adapter_mgr.get_adapter(event.adapter.name)
            if adapter is not None:
                try:
                    im = adapter.get_capability(IMCapability)
                except ValueError:
                    pass
                else:
                    metadata = await im.get_message_metadata()
                    if metadata.emojis is not None:
                        tag_set.register(build_emoji_tag(emoji_json=metadata.emojis)())
        if "poke" in supported_elements:
            tag_set.register(PokeTag)
        if "file" in supported_elements:
            tag_set.register(build_file_tag(sid=event.sid))
        if "video" in supported_elements:
            caps = capabilities.get("video_generation", {})
            if caps.get("enabled", False):
                tag_set.register(VideoTag(ctx=self.ctx))
        if "forward" in supported_elements:
            tag_set.register(ForwardTag())

    @on.llm_request(priority=Priority.SYS_HIGH)
    async def on_llm_req(
        self, event: KiraMessageBatchEvent, req: LLMRequest, *_
    ) -> None:
        message_index = 0
        reminders = []
        for index, p in enumerate(req.user_prompt):
            if p.name == "message" and p.source == "system":
                if message_index >= len(event.messages):
                    break
                message = event.messages[message_index]
                p.content = self._format_user_message(message)
                p.render_template = False
                if (message.extra or {}).get("webchat_effect") == "spring_fireworks":
                    reminders.append(index + 1)
                message_index += 1

        # Insert backwards to keep each reminder next to its triggering message.
        for index in reversed(reminders):
            req.user_prompt.insert(
                index,
                Prompt(
                    "<system_reminder>\n"
                    "用户发送的新春祝福触发了聊天页面的烟花特效，\n"
                    "此时页面上正绽放着绚丽的烟花。\n"
                    "</system_reminder>",
                    name="webchat_effect",
                    source="system",
                    persist=False,
                ),
            )

    @on.llm_response()
    async def on_llm_resp(self, _, resp: LLMResponse) -> None:
        xml_data = resp.text_response
        if resp.status == "error" or not xml_data:
            return

        try:
            # Parse only to detect malformed output; the repaired text is re-checked downstream.
            ET.fromstring(f"<root>{xml_data}</root>")
        except ET.ParseError as e:
            logger.error(f"Error parsing message: {e!s}")
            logger.debug(f"previously wrong format: {xml_data}")

            try:
                llm_req = LLMRequest(
                    system_prompt=[Prompt(XML_FIX_PROMPT.format(exc=str(e)))],
                    user_prompt=[Prompt(xml_data)],
                )
                llm_req.assemble_prompt()
                try:
                    client = self.ctx.get_default_fast_llm_client()
                except Exception:
                    client = self.ctx.get_default_llm_client()
                llm_resp = await client.chat(llm_req)
                fixed_xml = llm_resp.text_response
                logger.debug(f"fixed xml data: {fixed_xml}")
                resp.text_response = fixed_xml
            except Exception as e:
                logger.error(f"Failed to fix xml parse error: {e}")
