from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Protocol, TypeAlias
from xml.sax.saxutils import escape

from core.chat.message_elements import BaseMessageElement
from core.chat.message_utils import KiraIMSentResult, MessageChain
from core.logging_manager import get_logger
from core.tag import RootTagAction, TagSet

logger = get_logger("message", "cyan")

OutputAction: TypeAlias = MessageChain | RootTagAction


class ParsedOutput(Protocol):
    actions: list[OutputAction]

    async def prepare(self) -> None:
        """Resolve all message elements before dispatch begins."""
        ...

    def attach_message_id(
        self, action: MessageChain, result: KiraIMSentResult
    ) -> None: ...

    def serialize(self) -> str: ...


class OutputParser(Protocol):
    def parse(self, text: str, tag_set: TagSet) -> ParsedOutput: ...


class XMLOutputParser:
    def parse(self, text: str, tag_set: TagSet) -> XMLParsedOutput:
        return XMLParsedOutput(text, ET.fromstring(f"<root>{text}</root>"), tag_set)


@dataclass
class XMLParsedOutput:
    _raw_text: str
    _root: ET.Element
    _tag_set: TagSet
    actions: list[OutputAction] = field(default_factory=list, init=False)
    _nodes: dict[MessageChain, ET.Element] = field(default_factory=dict, init=False)
    _started: bool = field(default=False, init=False)

    async def prepare(self) -> None:
        # Tag handlers may generate media or have other non-repeatable side effects.
        if self._started:
            raise RuntimeError("Output preparation already started")
        self._started = True
        actions: list[OutputAction] = []
        for element in self._root:
            if element.tag == "msg":
                elements = []
                for child in element:
                    tag = self._tag_set.get(child.tag)
                    if tag is None:
                        continue
                    result = await tag.handle(
                        (child.text or "").strip(), **child.attrib
                    )
                    if isinstance(result, BaseMessageElement):
                        elements.append(result)
                    elif isinstance(result, list):
                        elements.extend(result)
                if elements:
                    chain = MessageChain(elements)
                    self._nodes[chain] = element
                    actions.append(chain)
            else:
                tag = self._tag_set.get(element.tag)
                if tag is not None and tag.parent is None:
                    actions.append(
                        RootTagAction(
                            tag, (element.text or "").strip(), dict(element.attrib)
                        )
                    )
        self.actions = actions

    def attach_message_id(self, action: MessageChain, result: KiraIMSentResult) -> None:
        # Hooks may remove, reorder or insert chains. Only original chains own nodes.
        node = self._nodes.get(action)
        if node is not None:
            node.set("message_id", result.message_id or "")

    def serialize(self) -> str:
        try:
            if not len(self._root) and not self._root.text:
                return ""
            parts = [escape(self._root.text or "")]
            parts.extend(ET.tostring(child, encoding="unicode") for child in self._root)
            return "".join(parts)
        except Exception:
            logger.exception("Error serializing XML output")
            return self._raw_text
