import xml.etree.ElementTree as ET
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from core.chat.message_elements import Text
from core.chat.message_utils import KiraIMSentResult, MessageChain
from core.tag import RootTagAction, TagSet
from core.workflow.src.im.message_delivery import MessageDeliveryService
from core.workflow.src.im.output_parser import XMLOutputParser


@pytest.fixture
def tags():
    tags = TagSet()
    tags.register(
        SimpleNamespace(name="text", parent="msg", handle=AsyncMock(side_effect=Text)),
        SimpleNamespace(name="control", parent=None, handle=AsyncMock()),
    )
    return tags


@pytest.mark.anyio
async def test_single_parse_and_deferred_handlers(tags, monkeypatch):
    parse = Mock(wraps=ET.fromstring)
    monkeypatch.setattr(ET, "fromstring", parse)
    video = AsyncMock(return_value=[Text("video"), Text("caption")])
    tags.register(SimpleNamespace(name="video", parent="msg", handle=video))
    parsed = XMLOutputParser().parse(
        "<msg><unknown/></msg><msg><text> A &amp; B </text></msg>"
        '<control mode="on"> now </control><unknown/><msg><video src="test"/></msg>',
        tags,
    )
    tags.get("text").handle.assert_not_awaited()
    video.assert_not_awaited()
    await parsed.prepare()
    first, control, last = parsed.actions
    assert first[0].text == "A & B"
    assert isinstance(control, RootTagAction)
    assert control.attrs == {"mode": "on"} and control.value == "now"
    control.tag.handle.assert_not_awaited()
    assert [item.text for item in last] == ["video", "caption"]
    with pytest.raises(RuntimeError):
        await parsed.prepare()
    video.assert_awaited_once_with("", src="test")
    parsed.attach_message_id(last, KiraIMSentResult("sent"))
    parsed.attach_message_id(first, KiraIMSentResult(ok=False))
    assert parsed.serialize() == (
        '<msg><unknown /></msg><msg message_id=""><text> A &amp; B </text></msg>'
        '<control mode="on"> now </control><unknown /><msg message_id="sent"><video src="test" /></msg>'
    )
    parse.assert_called_once()


@pytest.mark.anyio
async def test_failed_preparation_exposes_no_partial_actions(tags):
    tags.register(
        SimpleNamespace(
            name="video",
            parent="msg",
            handle=AsyncMock(side_effect=ValueError("failed")),
        )
    )
    parsed = XMLOutputParser().parse(
        "<msg><text>ready</text></msg><msg><video/></msg>", tags
    )
    with pytest.raises(ValueError, match="failed"):
        await parsed.prepare()
    assert parsed.actions == []


@pytest.mark.anyio
async def test_deprecated_delivery_entry_points(tags):
    xml = "<msg/><msg><text>test</text></msg>"
    with pytest.warns(DeprecationWarning):
        actions = await MessageDeliveryService.parse_xml(xml, tags)
    assert len(actions) == 1 and isinstance(actions[0], MessageChain)
    with pytest.warns(DeprecationWarning):
        assert (
            MessageDeliveryService.add_message_ids(xml, [KiraIMSentResult("id")])
            == '<msg message_id="id" /><msg><text>test</text></msg>'
        )
    with pytest.warns(DeprecationWarning):
        assert MessageDeliveryService.add_message_ids("<broken", []) == "<broken"


def test_serialize_namespaces_and_mixed_text(tags):
    parsed = XMLOutputParser().parse(
        'A &amp; B<msg><x:tag xmlns:x="urn:u" /></msg> between <msg /> after', tags
    )
    root = ET.fromstring(f"<root>{parsed.serialize()}</root>")
    assert root.text == "A & B"
    first, second = root
    assert first[0].tag == "{urn:u}tag"
    assert first.tail == " between "
    assert second.tail == " after"


def test_malformed_xml_fails_before_tag_execution(tags):
    with pytest.raises(ET.ParseError):
        XMLOutputParser().parse("<msg><text>test</text></msg><broken", tags)
    tags.get("text").handle.assert_not_awaited()
