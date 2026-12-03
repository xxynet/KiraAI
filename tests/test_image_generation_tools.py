import asyncio
import importlib
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from PIL import Image as PILImage

from core.agent.tool import ToolSet
from core.chat import Session
from core.chat.message_elements import Image
from core.config.default import DEFAULT_CONFIG
from core.provider import LLMRequest
from core.tag import TagSet
from webui.routes.sessions import SessionsRoutes

main = importlib.import_module("core.plugin.builtin_plugins.kira-ai.main")
image_generation = importlib.import_module(
    "core.plugin.builtin_plugins.kira-ai.image_generation"
)
tools = importlib.import_module("core.plugin.builtin_plugins.kira-ai.tools")


def make_plugin(capabilities=None, supported_elements=None, generation_mode=None):
    ctx = SimpleNamespace(
        config=SimpleNamespace(
            get_config=lambda key, default: generation_mode or default
        ),
        get_session_capabilities=AsyncMock(return_value=capabilities or {}),
        provider_mgr=SimpleNamespace(get_default_image=lambda: object()),
        persona_mgr=SimpleNamespace(
            get_reference_image=AsyncMock(return_value=Path("persona.png"))
        ),
        send_message_chain=AsyncMock(return_value=SimpleNamespace(ok=True)),
        publish_notice=AsyncMock(),
    )
    event = SimpleNamespace(
        sid="adapter:dm:user",
        session=Session("adapter", "dm", "user", internal_id="sess_original"),
        supported_elements=["text", "img"]
        if supported_elements is None
        else supported_elements,
    )
    return main.DefaultPlugin(ctx, {}), event


@pytest.mark.anyio
@pytest.mark.parametrize("mode", [None, "tool", "tag"])
@pytest.mark.parametrize("enabled", [True, False])
@pytest.mark.parametrize("supports_images", [True, False])
async def test_generation_mode_exposes_only_selected_interface(
    mode, enabled, supports_images
):
    capability = {"enabled": enabled, "mode": "tool" if mode == "tag" else "tag"}
    plugin, event = make_plugin(
        {"image_generation": capability},
        ["text", "img"] if supports_images else ["text"],
        generation_mode=mode,
    )
    request, tag_set = LLMRequest(tool_set=ToolSet()), TagSet()
    await plugin.inject_builtin_tags(event, request, tag_set)
    available = enabled and supports_images
    for name in ("img", "selfie"):
        assert (name in tag_set) is (available and mode == "tag")
    for name in ("generate_image", "generate_selfie"):
        assert (name in request.tool_set) is (available and mode != "tag")
    for example in (
        "<msg>\n    <img>an island near sea, with seagulls, moon shining over the sea</img>\n</msg>",
        '<msg>\n    <img path="data/files/ref.png">make the character wear a red hat</img>\n</msg>',
    ):
        assert (example in tag_set.to_prompt()) is (available and mode == "tag")
    assert "text" in tag_set


def test_default_generation_mode_is_tool():
    assert DEFAULT_CONFIG["bot_config"]["image_generation"]["mode"] == "tool"
    assert (
        "mode" not in DEFAULT_CONFIG["bot_config"]["capabilities"]["image_generation"]
    )


@pytest.mark.anyio
@pytest.mark.parametrize("selfie", [False, True])
@pytest.mark.parametrize("failure", [None, ValueError("default model unavailable")])
async def test_generation_service_missing_client_does_not_generate(
    monkeypatch, selfie, failure
):
    plugin, _ = make_plugin()

    def get_client():
        if failure is not None:
            raise failure
        return None

    plugin.ctx.provider_mgr.get_default_image = get_client
    generate = AsyncMock()
    edit = AsyncMock()
    monkeypatch.setattr(image_generation, "generate_image", generate)
    monkeypatch.setattr(image_generation, "image_to_image", edit)
    service = image_generation.ImageGenerationService(plugin.ctx)
    method = service.generate_selfie if selfie else service.generate_image
    assert await method("a beach", []) == []
    generate.assert_not_awaited()
    edit.assert_not_awaited()


@pytest.mark.anyio
@pytest.mark.parametrize("selfie", [False, True])
@pytest.mark.parametrize("use_references", [False, True])
async def test_image_tools_generate_and_send_once(monkeypatch, selfie, use_references):
    plugin, event = make_plugin({"image_generation": {"enabled": True, "mode": "tag"}})
    image = Image(image="https://example.invalid/generated.png")
    generate = AsyncMock(return_value=image)
    edit = AsyncMock(return_value=image)
    references = [Image(image="https://example.invalid/ref.png")]
    load = AsyncMock(return_value=references)
    monkeypatch.setattr(image_generation, "generate_image", generate)
    monkeypatch.setattr(image_generation, "image_to_image", edit)
    monkeypatch.setattr(
        image_generation, "image_to_base64", AsyncMock(return_value="cmVm")
    )
    monkeypatch.setattr(image_generation, "_load_reference_images", load)
    tool = (tools.GenerateSelfieTool if selfie else tools.GenerateImageTool)(plugin)
    result = await tool.execute(
        event,
        "the character at the beach",
        path=["data/files/ref.png"] if use_references else [],
    )
    assert "generated and sent" in result
    plugin.ctx.send_message_chain.assert_awaited_once()
    session, chain = plugin.ctx.send_message_chain.call_args.args
    assert session is event.session
    assert chain[0] is image
    plugin.ctx.publish_notice.assert_not_awaited()
    if selfie or use_references:
        generate.assert_not_awaited()
        actual_references = edit.call_args.kwargs["image"]
        assert len(actual_references) == int(selfie) + int(use_references)
        if selfie:
            assert actual_references[0].name == "persona.png"
        if use_references:
            assert actual_references[-1] is references[0]
    else:
        generate.assert_awaited_once()
        edit.assert_not_awaited()


@pytest.mark.anyio
@pytest.mark.parametrize("selfie", [False, True])
@pytest.mark.parametrize("background", [False, True])
async def test_image_tool_path_list_preserves_order_and_commas(
    monkeypatch, tmp_path, selfie, background
):
    plugin, event = make_plugin()
    persona = tmp_path / "persona.png"
    first = tmp_path / "first, reference.png"
    second = tmp_path / "second.png"
    for file in (persona, first, second):
        PILImage.new("RGB", (2, 2)).save(file)
    plugin.ctx.persona_mgr.get_reference_image.return_value = persona
    image = Image(image="https://example.invalid/generated.png")
    edit = AsyncMock(return_value=image)
    monkeypatch.setattr(image_generation, "image_to_image", edit)
    tool = (tools.GenerateSelfieTool if selfie else tools.GenerateImageTool)(plugin)
    await tool.execute(
        event,
        "the character at the beach",
        path=[str(first), str(second)],
        background=background,
    )
    if background:
        await asyncio.wait_for(
            asyncio.gather(*plugin._background_image_tasks), timeout=1
        )
    edit.assert_awaited_once()
    names = [Path(reference.name).name for reference in edit.call_args.kwargs["image"]]
    assert names == ([persona.name] if selfie else []) + [first.name, second.name]
    plugin.ctx.send_message_chain.assert_awaited_once()


@pytest.mark.anyio
@pytest.mark.parametrize("selfie", [False, True])
@pytest.mark.parametrize("path", ["a.png,b.png", [""], ["  "], [1], {"path": "a.png"}])
async def test_image_tools_reject_invalid_path_lists(monkeypatch, selfie, path):
    plugin, event = make_plugin()
    generate = AsyncMock()
    monkeypatch.setattr(
        image_generation.ImageGenerationService,
        "generate_selfie" if selfie else "generate_image",
        generate,
    )
    tool = (tools.GenerateSelfieTool if selfie else tools.GenerateImageTool)(plugin)
    result = await tool.execute(event, "a beach", path=path, background=True)
    assert "path must be a list" in result
    generate.assert_not_awaited()
    assert not plugin._background_image_tasks


@pytest.mark.anyio
@pytest.mark.parametrize("selfie", [False, True])
@pytest.mark.parametrize("failure", [None, "generation", "delivery", "empty"])
async def test_background_returns_before_completion_and_notifies_original_session(
    monkeypatch, selfie, failure
):
    plugin, event = make_plugin()
    original_session = event.session
    started, release = asyncio.Event(), asyncio.Event()
    image = Image(image="https://example.invalid/generated.png")

    async def generate(*args, **kwargs):
        started.set()
        await release.wait()
        if failure == "generation":
            raise ValueError("provider failure detail")
        if failure == "empty":
            return []
        return [image]

    monkeypatch.setattr(
        image_generation.ImageGenerationService,
        "generate_selfie" if selfie else "generate_image",
        generate,
    )
    if failure == "delivery":
        plugin.ctx.send_message_chain.return_value = SimpleNamespace(
            ok=False, err="adapter failure detail"
        )
    tool = (tools.GenerateSelfieTool if selfie else tools.GenerateImageTool)(plugin)
    result = await tool.execute(event, "the character at the beach", background=True)
    assert "started in the background" in result
    await asyncio.wait_for(started.wait(), timeout=1)
    plugin.ctx.send_message_chain.assert_not_awaited()
    event.session = Session("adapter", "dm", "different")
    tasks = list(plugin._background_image_tasks)
    release.set()
    await asyncio.wait_for(asyncio.gather(*tasks), timeout=1)
    plugin.ctx.publish_notice.assert_awaited_once()
    session, chain = plugin.ctx.publish_notice.call_args.args
    assert session is original_session
    if failure:
        assert "Error:" in chain[0].text
        expected = {
            "generation": "provider failure detail",
            "delivery": "adapter failure detail",
            "empty": "No image was generated",
        }
        assert expected[failure] in chain[0].text
    else:
        assert "generated and sent" in chain[0].text
        assert plugin.ctx.send_message_chain.call_args.args[0] is original_session
    assert not plugin._background_image_tasks


@pytest.mark.anyio
async def test_background_generation_timeout_cancels_work_and_notifies(monkeypatch):
    plugin, event = make_plugin()
    cancelled = asyncio.Event()

    async def generate(*args, **kwargs):
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    wait_for = asyncio.wait_for

    async def short_timeout(coroutine, timeout):
        return await wait_for(coroutine, timeout=0.01)

    monkeypatch.setattr(
        image_generation.ImageGenerationService, "generate_image", generate
    )
    monkeypatch.setattr(tools.asyncio, "wait_for", short_timeout)
    await tools.GenerateImageTool(plugin).execute(event, "a beach", background=True)
    await wait_for(asyncio.gather(*plugin._background_image_tasks), timeout=1)
    assert cancelled.is_set()
    plugin.ctx.send_message_chain.assert_not_awaited()
    assert "TimeoutError" in plugin.ctx.publish_notice.call_args.args[1][0].text


@pytest.mark.anyio
async def test_plugin_termination_cancels_background_generation(monkeypatch):
    plugin, event = make_plugin()
    started, cancelled = asyncio.Event(), asyncio.Event()

    async def generate(*args, **kwargs):
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    monkeypatch.setattr(
        image_generation.ImageGenerationService, "generate_image", generate
    )
    await tools.GenerateImageTool(plugin).execute(event, "a beach", background=True)
    await asyncio.wait_for(started.wait(), timeout=1)
    await asyncio.wait_for(plugin.terminate(), timeout=1)
    assert cancelled.is_set()
    assert not plugin._background_image_tasks
    plugin.ctx.send_message_chain.assert_not_awaited()
    plugin.ctx.publish_notice.assert_not_awaited()


@pytest.mark.parametrize("mode", ["tool", "tag", "invalid", True, 1, None])
def test_session_generation_mode_override_is_rejected(mode):
    with pytest.raises(HTTPException) as exc:
        SessionsRoutes._validate_capabilities_payload(
            {"image_generation": {"mode": mode}}
        )
    assert exc.value.status_code == 400
