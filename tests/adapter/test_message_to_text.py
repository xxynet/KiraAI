from __future__ import annotations

import asyncio
import inspect
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from core.chat import message_elements
from core.chat.message_elements import (
    At,
    BaseMessageElement,
    Emoji,
    File,
    Forward,
    Image,
    Json,
    MessageElementContext,
    Notice,
    Poke,
    Record,
    Reply,
    Text,
    Video,
)
from core.chat.message_utils import MessageChain
from core.workflow.src.im.message_formatter import MessageFormatter

pytestmark = pytest.mark.asyncio


async def test_message_elements_and_chain_share_to_text_signature():
    expected = inspect.signature(BaseMessageElement.to_text)
    assert inspect.signature(MessageChain.to_text) == expected
    for _, cls in inspect.getmembers(message_elements, inspect.isclass):
        if issubclass(cls, BaseMessageElement):
            assert inspect.signature(cls.to_text) == expected, cls.__name__


def config(key, default=None):
    return "zh" if key == "locale.lang" else default


async def test_chain_dispatches_in_order_without_using_log_repr():
    context = MessageElementContext()

    class Custom(BaseMessageElement):
        repr = "log"

        async def to_text(self, ctx: MessageElementContext) -> str:
            assert ctx is context
            return "custom"

    chain = MessageChain(
        [
            Text("a"),
            At(1, "nick"),
            Emoji(2, "smile"),
            Notice("b"),
            Poke(3),
            Json({"a": "é"}),
            Custom(),
            Reply("4", "quoted"),
        ]
    )
    assert await chain.to_text(context) == (
        'a[At 1(nickname: nick)][Emoji smile (ID: 2)]b[Json card {"a": "é"}]'
        "custom[Reply ID: 4 content: quoted]"
    )


async def test_nested_chains_skip_same_kind_and_preserve_spacing():
    reply = Reply("1", chain=MessageChain([Text("x"), Reply("2")]))
    forward = Forward(
        chains=[MessageChain([reply, Forward()]), MessageChain([Text("y")])]
    )
    assert (
        await forward.to_text(MessageElementContext())
        == "[Forward [Reply ID: 1 content: x]\n\ny]"
    )
    assert await Forward().to_text(MessageElementContext()) == ""


@pytest.mark.parametrize("cls", [File, Video])
async def test_attachment_limits_and_path(cls, tmp_path, monkeypatch):
    monkeypatch.setattr("core.utils.path_utils._data_dir", tmp_path)
    item = cls("base64://aGVsbG8=", name="sample", size=str(10 * 1024 * 1024))
    item.to_path = AsyncMock(return_value=str(tmp_path / "sample"))
    label = cls.__name__
    assert (
        await item.to_text(MessageElementContext())
        == f"[{label} name: sample, file_path: data/sample]"
    )
    item.size = str(10 * 1024 * 1024 + 1)
    assert (
        await item.to_text(MessageElementContext())
        == f"[{label} name: sample ({label} size over 10MB, not cached)]"
    )
    item.to_path.assert_awaited_once()


async def test_session_image_description_uses_prompt_and_populates_cache(monkeypatch):
    describe = AsyncMock(return_value="caption")
    monkeypatch.setattr("core.utils.common_utils.desc_img", describe)
    cache = SimpleNamespace(get=AsyncMock(return_value=None), set=AsyncMock())
    sessions = SimpleNamespace(
        get_effective_capabilities=AsyncMock(
            return_value={"image_recognition": {"desc_prompt": " prompt "}}
        )
    )
    provider = Mock()
    formatter = MessageFormatter(
        SimpleNamespace(get_config=config), provider, sessions, cache
    )
    image = Image("base64://aGVsbG8=")
    image.hash_image = AsyncMock(return_value="key")
    image.to_path = AsyncMock(side_effect=OSError("unavailable"))
    nested = Reply("1", chain=MessageChain([Forward(chains=[MessageChain([image])])]))
    assert (
        await formatter.format_to_text(MessageChain([nested]), "sid")
        == "[Reply ID: 1 content: [Forward [Image caption]]]"
    )
    sessions.get_effective_capabilities.assert_awaited_once_with("sid", {})
    describe.assert_awaited_once_with(
        client=provider.get_default_vlm.return_value,
        image=image,
        prompt="prompt",
        lang="zh",
    )
    cache.set.assert_awaited_once_with("key", "caption")
    assert image.caption == "caption"


async def test_concurrent_formats_isolate_record_settings(monkeypatch):
    class Pause(Text):
        async def to_text(self, ctx: MessageElementContext) -> str:
            await asyncio.sleep(0)
            return ""

    recognize = AsyncMock(return_value="hello")
    monkeypatch.setattr("core.utils.common_utils.speech_to_text", recognize)
    provider = Mock()
    formatter = MessageFormatter(SimpleNamespace(get_config=config), provider)
    records = [Record("base64://aGVsbG8=") for _ in range(2)]
    results = await asyncio.gather(
        *(
            formatter.format_to_text(
                MessageChain([Pause(""), record]),
                capabilities={"stt": {"enabled": i == 0}},
            )
            for i, record in enumerate(records)
        )
    )
    assert results == ["[Record hello]", "[Record [Speech recognition disabled]]"]
    assert [record.transcript for record in records] == [
        "hello",
        "[Speech recognition disabled]",
    ]
    recognize.assert_awaited_once_with(
        client=provider.get_default_stt.return_value, record=records[0]
    )


async def test_format_options_are_local_to_each_call():
    class Broken(Text):
        async def to_text(self, ctx: MessageElementContext) -> str:
            raise RuntimeError("failed")

    formatter = MessageFormatter(SimpleNamespace(get_config=config))
    disabled = {"forward_parsing": {"enabled": False}}
    forward = Forward(chains=[MessageChain([Text("x")])])
    assert (
        await formatter.format_to_text(MessageChain([forward]), capabilities=disabled)
        == "[Forward message]"
    )
    with pytest.raises(RuntimeError, match="failed"):
        await formatter.format_to_text(
            MessageChain([Broken("")]), capabilities=disabled
        )
    assert (
        await forward.to_text(MessageElementContext(capabilities=disabled))
        == "[Forward message]"
    )
    assert await forward.to_text(MessageElementContext()) == "[Forward x]"
    assert disabled == {"forward_parsing": {"enabled": False}}
