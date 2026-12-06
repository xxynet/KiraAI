import asyncio
import base64
import importlib
from html import escape
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import HTTPException
from PIL import Image as PILImage

from core.agent.config import ToolExecutionConfig
from core.agent.im_tool_executor import IMToolExecutor
from core.agent.tool import ToolSet
from core.chat import Session
from core.chat.message_elements import Image
from core.config.default import DEFAULT_CONFIG
from core.prompt_manager import Prompt
from core.prompts.agent_tmpl import get_agent_templates
from core.provider import LLMRequest, LLMResponse, ProviderAPIError
from core.tag import TagSet
from core.workflow.src.im.message_delivery import MessageDeliveryService
from webui.routes.sessions import SessionsRoutes

main = importlib.import_module("core.plugin.builtin_plugins.kira-ai.main")
image_generation = importlib.import_module(
    "core.plugin.builtin_plugins.kira-ai.image_generation"
)
tools = importlib.import_module("core.plugin.builtin_plugins.kira-ai.tools")


@pytest.fixture
def generated_image(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "get_data_path", lambda: tmp_path)
    path = tmp_path / "generated.png"
    PILImage.new("RGB", (2, 2)).save(path)
    return Image(image=str(path))


@pytest.mark.anyio
async def test_image_outside_data_directory_keeps_usable_absolute_path(
    monkeypatch, tmp_path
):
    monkeypatch.setattr(tools, "get_data_path", lambda: tmp_path / "data")
    path = tmp_path / "provider-output.png"
    PILImage.new("RGB", (2, 2)).save(path)
    assert await tools._materialize_images([Image(image=str(path))]) == [
        str(path.resolve())
    ]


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
        send_message_chain=AsyncMock(),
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
@pytest.mark.parametrize("lang", ["zh", "en"])
async def test_generation_mode_exposes_only_selected_interface(
    mode, enabled, supports_images, lang
):
    capability = {"enabled": enabled, "mode": "tool" if mode == "tag" else "tag"}
    plugin, event = make_plugin(
        {"image_generation": capability},
        ["text", "img"] if supports_images else ["text"],
        generation_mode=mode,
    )
    request, tag_set = LLMRequest(tool_set=ToolSet()), TagSet()
    await plugin.inject_builtin_tags(event, request, tag_set)
    prompt = Prompt(
        get_agent_templates(lang)["format"],
        render_template=True,
        message_types=tag_set.to_prompt(),
        root_tags=tag_set.to_root_prompt(),
    ).to_string()
    available = enabled and supports_images
    assert ("img" in tag_set) is available
    assert ("selfie" in tag_set) is (available and mode == "tag")
    for example in (
        "<img>image_path</img>",
        "<msg><img>data/temp/photo.png</img></msg>",
    ):
        assert (example in prompt) is (available and mode != "tag")
    assert "<msg><img>图片路径</img></msg>" not in prompt
    for name in ("generate_image", "generate_selfie"):
        assert (name in request.tool_set) is (available and mode != "tag")
    for example in (
        "<msg>\n    <img>an island near sea, with seagulls, moon shining over the sea</img>\n</msg>",
        '<msg>\n    <img path="data/files/ref.png">make the character wear a red hat</img>\n</msg>',
    ):
        assert (example in prompt) is (available and mode == "tag")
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
    with pytest.raises(ValueError) as error:
        await method("a beach", [])
    assert str(error.value) == (
        str(failure)
        if failure is not None
        else "No default image model is configured; set the default image model in Configuration"
    )
    generate.assert_not_awaited()
    edit.assert_not_awaited()


@pytest.mark.anyio
@pytest.mark.parametrize("mode", ["text", "edit", "selfie"])
@pytest.mark.parametrize("background", [False, True])
@pytest.mark.parametrize("failure", ["exception", "http", "empty"])
async def test_provider_failure_reaches_tool_result_without_losing_details(
    monkeypatch, mode, background, failure
):
    plugin, event = make_plugin()
    detail = "HTTP 429: quota exhausted\n" + "provider response details; " * 40
    error = None
    if failure == "exception":
        error = ProviderAPIError(detail)
    elif failure == "http":
        request = httpx.Request("POST", "https://example.invalid/images")
        response = httpx.Response(429, text=detail, request=request)
        error = httpx.HTTPStatusError("HTTP 429", request=request, response=response)
    client = SimpleNamespace(
        model=SimpleNamespace(provider_name="test-provider", model_name="image-model"),
        text_to_image=AsyncMock(
            side_effect=error,
            return_value=None,
        ),
        image_to_image=AsyncMock(
            side_effect=error,
            return_value=None,
        ),
    )
    plugin.ctx.provider_mgr.get_default_image = lambda: client
    monkeypatch.setattr(
        image_generation,
        "_load_reference_images",
        AsyncMock(return_value=[Image(image="https://example.invalid/ref.png")]),
    )
    monkeypatch.setattr(
        image_generation, "image_to_base64", AsyncMock(return_value="cmVm")
    )
    tool = (tools.GenerateSelfieTool if mode == "selfie" else tools.GenerateImageTool)(
        plugin
    )
    result = await tool.execute(
        event,
        "a beach",
        path=["reference.png"] if mode == "edit" else [],
        background=background,
    )
    if background:
        await asyncio.wait_for(
            asyncio.gather(*plugin._background_image_tasks), timeout=1
        )
        result = plugin.ctx.publish_notice.call_args.args[1][0].text
    assert "Error:" in result
    if error is not None:
        assert type(error).__name__ in result
        assert detail in result
    else:
        operation = "text-to-image" if mode == "text" else "image-to-image"
        assert f"returned no image for {operation}" in result
        assert "test-provider" in result
        assert "image-model" in result
    plugin.ctx.send_message_chain.assert_not_awaited()


@pytest.mark.anyio
@pytest.mark.parametrize("background", [False, True])
async def test_missing_selfie_reference_is_reported_to_model(background):
    plugin, event = make_plugin()
    plugin.ctx.persona_mgr.get_reference_image.return_value = None
    result = await tools.GenerateSelfieTool(plugin).execute(
        event, "a beach", background=background
    )
    if background:
        await asyncio.wait_for(
            asyncio.gather(*plugin._background_image_tasks), timeout=1
        )
        result = plugin.ctx.publish_notice.call_args.args[1][0].text
    assert "Error:" in result
    assert "Active persona selfie reference image is not set or is missing" in result
    plugin.ctx.send_message_chain.assert_not_awaited()


@pytest.mark.anyio
@pytest.mark.parametrize("name", ["img", "selfie"])
async def test_failed_image_tag_preserves_other_message_elements(monkeypatch, name):
    plugin, _ = make_plugin()
    tags = importlib.import_module("core.plugin.builtin_plugins.kira-ai.tags")
    monkeypatch.setattr(
        image_generation.ImageGenerationService,
        "generate_selfie" if name == "selfie" else "generate_image",
        AsyncMock(side_effect=ProviderAPIError("provider failure detail")),
    )
    tag_set = TagSet()
    tag_set.register(
        tags.TextTag(),
        (tags.SelfieTag if name == "selfie" else tags.ImgTag)(plugin.ctx),
    )
    messages = await MessageDeliveryService.parse_xml(
        f"<msg><text>before</text><{name}>a beach</{name}><text>after</text></msg>",
        tag_set,
    )
    assert [element.text for element in messages[0]] == ["before", "after"]


@pytest.mark.anyio
@pytest.mark.parametrize("selfie", [False, True])
@pytest.mark.parametrize("use_references", [False, True])
async def test_image_tools_return_paths_without_sending(
    monkeypatch, selfie, use_references, generated_image
):
    plugin, event = make_plugin({"image_generation": {"enabled": True, "mode": "tag"}})
    image = generated_image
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
    assert result == "image_paths:\n- data/generated.png"
    plugin.ctx.send_message_chain.assert_not_awaited()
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
    monkeypatch, tmp_path, selfie, background, generated_image
):
    plugin, event = make_plugin()
    persona = tmp_path / "persona.png"
    first = tmp_path / "first, reference.png"
    second = tmp_path / "second.png"
    for file in (persona, first, second):
        PILImage.new("RGB", (2, 2)).save(file)
    plugin.ctx.persona_mgr.get_reference_image.return_value = persona
    image = generated_image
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
    plugin.ctx.send_message_chain.assert_not_awaited()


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
@pytest.mark.parametrize("failure", [None, "generation", "materialization", "empty"])
async def test_background_returns_before_completion_and_notifies_original_session(
    monkeypatch, selfie, failure, generated_image
):
    plugin, event = make_plugin()
    original_session = event.session
    started, release = asyncio.Event(), asyncio.Event()
    image = generated_image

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
    if failure == "materialization":

        async def fail_materialization(images):
            raise OSError("image save failure detail")

        monkeypatch.setattr(tools, "_materialize_images", fail_materialization)
    tool = (tools.GenerateSelfieTool if selfie else tools.GenerateImageTool)(plugin)
    result = await tool.execute(event, "the character at the beach", background=True)
    assert result.startswith("Image generation is in progress.")
    assert "Stay in character" in result
    assert "<msg/>" in result
    assert "image_paths:" not in result
    assert "message_id:" not in result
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
            "materialization": "image save failure detail",
            "empty": "Image generation returned an empty image list",
        }
        assert expected[failure] in chain[0].text
    else:
        completed = chain[0].text
        assert "image_paths:\n- data/generated.png\n" in completed
        assert "message_id" not in completed
        assert "history_id" not in completed
    plugin.ctx.send_message_chain.assert_not_awaited()
    assert not plugin._background_image_tasks


@pytest.mark.anyio
@pytest.mark.parametrize("source_type", ["path", "base64", "data_url", "url"])
@pytest.mark.parametrize("background", [False, True])
async def test_tool_result_path_can_be_sent_with_img_tag_without_regenerating(
    monkeypatch, tmp_path, source_type, background
):
    plugin, event = make_plugin()
    output = BytesIO()
    PILImage.new("RGB", (2, 2), "blue").save(output, format="PNG")
    content = output.getvalue()
    elements = importlib.import_module("core.chat.message_elements")
    monkeypatch.setattr(elements, "get_data_path", lambda: tmp_path)
    monkeypatch.setattr(tools, "get_data_path", lambda: tmp_path)
    policy = importlib.import_module(
        "core.plugin.builtin_plugins.kira-ai.file_send_policy"
    )
    monkeypatch.setattr(policy, "get_data_path", lambda: tmp_path)
    monkeypatch.setattr(policy, "read_agent_file_access", lambda: {})
    current_loop = asyncio.get_running_loop()
    download_count = 0

    async def download(url, path):
        nonlocal download_count
        download_count += 1
        assert asyncio.get_running_loop() is current_loop
        Path(path).write_bytes(content)
        return SimpleNamespace(headers={"Content-Type": "image/png"})

    monkeypatch.setattr(elements, "download_file", download)
    encoded = base64.b64encode(content).decode()
    if source_type == "path":
        file = tmp_path / "temp" / "original, image & square.png"
        file.parent.mkdir()
        file.write_bytes(content)
        source = str(file)
    elif source_type == "base64":
        source = encoded
    elif source_type == "data_url":
        source = f"data:image/png;base64,{encoded}"
    else:
        source = "https://example.invalid/output.png"
    image = Image(image=source, mime="image/png")
    generate = AsyncMock(return_value=[image])
    monkeypatch.setattr(
        image_generation.ImageGenerationService,
        "generate_image",
        generate,
    )
    result = await tools.GenerateImageTool(plugin).execute(
        event, "a blue square", background=background
    )
    if background:
        await asyncio.wait_for(
            asyncio.gather(*plugin._background_image_tasks), timeout=3
        )
        result = plugin.ctx.publish_notice.call_args.args[1][0].text
    returned_path = next(
        line[2:] for line in result.splitlines() if line.startswith("- ")
    )
    assert returned_path.startswith("data/temp/")
    assert not Path(returned_path).is_absolute()
    stored_path = tmp_path / returned_path.removeprefix("data/")
    assert stored_path.read_bytes() == content
    plugin.ctx.send_message_chain.assert_not_awaited()
    assert "message_id" not in result
    tag_set = TagSet()
    await plugin.inject_builtin_tags(event, LLMRequest(), tag_set)
    messages = await MessageDeliveryService.parse_xml(
        f"<msg><img>{escape(returned_path)}</img></msg>", tag_set
    )
    assert len(messages) == 1
    assert len(messages[0]) == 1
    sent_image = messages[0][0]
    assert isinstance(sent_image, Image)
    assert sent_image.file_type == "path"
    assert Path(sent_image.file) == stored_path
    assert await sent_image.to_path() == str(stored_path)
    generate.assert_awaited_once()
    assert download_count == (1 if source_type == "url" else 0)


@pytest.mark.anyio
async def test_foreground_result_contains_only_paths(
    monkeypatch, generated_image, tmp_path
):
    plugin, event = make_plugin()
    second_path = tmp_path / "second.png"
    PILImage.new("RGB", (2, 2)).save(second_path)
    monkeypatch.setattr(
        image_generation.ImageGenerationService,
        "generate_image",
        AsyncMock(return_value=[generated_image, Image(image=str(second_path))]),
    )
    result = await tools.GenerateImageTool(plugin).execute(event, "a square")
    assert result == "image_paths:\n- data/generated.png\n- data/second.png"
    plugin.ctx.send_message_chain.assert_not_awaited()


@pytest.mark.anyio
@pytest.mark.parametrize("selfie", [False, True])
@pytest.mark.parametrize("failure", [False, True])
async def test_foreground_wait_hands_off_same_generation_and_notifies_once(
    monkeypatch, generated_image, selfie, failure
):
    plugin, event = make_plugin()
    original_session = event.session
    release, cancelled = asyncio.Event(), asyncio.Event()
    requests = []

    async def generate(self, prompt, paths):
        requests.append((prompt, paths))
        try:
            await release.wait()
            if failure:
                raise ProviderAPIError("delayed provider error detail")
            return [generated_image]
        except asyncio.CancelledError:
            cancelled.set()
            raise

    monkeypatch.setattr(tools, "FOREGROUND_WAIT_SECONDS", 0.01)
    monkeypatch.setattr(
        image_generation.ImageGenerationService,
        "generate_selfie" if selfie else "generate_image",
        generate,
    )
    tool = (tools.GenerateSelfieTool if selfie else tools.GenerateImageTool)(plugin)
    result = await asyncio.wait_for(
        tool.execute(event, "a beach", path=["ref, one.png"], background=False),
        timeout=1,
    )
    assert result.startswith("Image generation is in progress.")
    assert requests == [("a beach", ["ref, one.png"])]
    assert not cancelled.is_set()
    assert len(plugin._background_image_tasks) == 1
    plugin.ctx.send_message_chain.assert_not_awaited()
    plugin.ctx.publish_notice.assert_not_awaited()
    event.session = Session("adapter", "dm", "different")
    tasks = list(plugin._background_image_tasks)
    release.set()
    await asyncio.wait_for(asyncio.gather(*tasks), timeout=1)
    plugin.ctx.publish_notice.assert_awaited_once()
    target, chain = plugin.ctx.publish_notice.call_args.args
    assert target is original_session
    if failure:
        assert "delayed provider error detail" in chain[0].text
        plugin.ctx.send_message_chain.assert_not_awaited()
    else:
        plugin.ctx.send_message_chain.assert_not_awaited()
        assert "- data/generated.png" in chain[0].text
        assert "message_id" not in chain[0].text
    assert len(requests) == 1
    assert not plugin._background_image_tasks


@pytest.mark.anyio
async def test_foreground_completion_at_wait_boundary_returns_result_without_notice(
    monkeypatch, generated_image
):
    plugin, event = make_plugin()
    real_wait = asyncio.wait

    async def finish_before_resume(tasks, timeout):
        assert timeout == 30
        await real_wait(tasks, timeout=1)
        return set(), tasks

    monkeypatch.setattr(tools.asyncio, "wait", finish_before_resume)
    monkeypatch.setattr(
        image_generation.ImageGenerationService,
        "generate_image",
        AsyncMock(return_value=[generated_image]),
    )
    result = await tools.GenerateImageTool(plugin).execute(event, "a beach")
    assert result == "image_paths:\n- data/generated.png"
    plugin.ctx.send_message_chain.assert_not_awaited()
    plugin.ctx.publish_notice.assert_not_awaited()
    assert not plugin._background_image_tasks


@pytest.mark.anyio
async def test_cancelling_foreground_wait_cancels_generation(monkeypatch):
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
    call = asyncio.create_task(
        tools.GenerateImageTool(plugin).execute(event, "a beach")
    )
    await asyncio.wait_for(started.wait(), timeout=1)
    call.cancel()
    with pytest.raises(asyncio.CancelledError):
        await call
    assert cancelled.is_set()
    assert not plugin._background_image_tasks
    plugin.ctx.send_message_chain.assert_not_awaited()
    plugin.ctx.publish_notice.assert_not_awaited()


@pytest.mark.anyio
async def test_foreground_handoff_returns_through_default_tool_executor(
    monkeypatch, generated_image
):
    plugin, event = make_plugin()
    release, cancelled = asyncio.Event(), asyncio.Event()

    async def generate(*args, **kwargs):
        try:
            await release.wait()
            return [generated_image]
        except asyncio.CancelledError:
            cancelled.set()
            raise

    monkeypatch.setattr(tools, "FOREGROUND_WAIT_SECONDS", 0.01)
    monkeypatch.setattr(
        image_generation.ImageGenerationService, "generate_image", generate
    )
    tool = tools.GenerateImageTool(plugin)
    response = LLMResponse(
        text_response="",
        tool_calls=[
            {
                "id": "image-call",
                "type": "function",
                "function": {"name": tool.name, "arguments": '{"prompt":"a beach"}'},
            }
        ],
    )
    await asyncio.wait_for(
        IMToolExecutor(event).execute_tools(
            response, ToolSet([tool]), config=ToolExecutionConfig()
        ),
        timeout=1,
    )
    assert response.tool_results[0]["content"].startswith(
        "Image generation is in progress."
    )
    assert not cancelled.is_set()
    release.set()
    await asyncio.wait_for(asyncio.gather(*plugin._background_image_tasks), timeout=1)
    plugin.ctx.send_message_chain.assert_not_awaited()
    plugin.ctx.publish_notice.assert_awaited_once()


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
