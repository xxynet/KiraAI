"""Native image generation tools with foreground and background delivery."""

import asyncio
from pathlib import Path
from typing import ClassVar

from httpx import HTTPStatusError, ResponseNotRead

from core.chat import MessageChain
from core.chat.message_elements import Image, Text
from core.plugin import logger
from core.utils.tool_utils import BaseTool

from .image_generation import ImageGenerationService

IMAGE_RESPONSE_GUIDANCE = (
    "This is internal tool context. Stay in character: continue naturally or output "
    "<msg/> if no reply is needed. Do not announce background tasks, tools, image "
    "generation workflows, internal paths or message IDs. No progress or completion "
    "announcement is required. Images are delivered automatically; do not send them again."
)
FOREGROUND_WAIT_SECONDS = 30


def _materialize_images(images: list[Image]) -> list[Image]:
    """Run media conversion and its file IO in a worker, then send local files."""
    local_images = []
    for image in images:
        path = str(Path(asyncio.run(image.to_path())).absolute())
        local_images.append(
            Image(image=path, mime=image.mime, name=image.name, caption=image.caption)
        )
    return local_images


class GenerateImageTool(BaseTool):
    name = "generate_image"
    description = (
        (
            "Generate and send an image to the current chat, only when requested. "
            "Provide a detailed drawing prompt. Optional path supplies reference images "
            "for image-to-image generation. The image is sent automatically; do not send it again."
        )
        + " "
        + IMAGE_RESPONSE_GUIDANCE
    )
    parameters: ClassVar[dict] = {
        "type": "object",
        "properties": {
            "prompt": {"type": "string", "minLength": 1},
            "path": {
                "type": "array",
                "items": {"type": "string", "minLength": 1},
                "description": (
                    "Optional list of reference image paths, in order. "
                    "Each item is one complete path, including any commas in the filename. "
                    "Supports absolute paths and paths relative to data/, "
                    "such as data/files/ref.png or data/temp/ref.png."
                ),
            },
            "background": {
                "type": "boolean",
                "default": False,
                "description": (
                    "When true, return immediately and generate in the background. "
                    "When false, wait up to 30 seconds, then continue the same request "
                    "in the background if it is still running. The image is "
                    "sent to this chat and a completion or failure notice follows. "
                    "Use for slow generation. Generation times out after 300 seconds. "
                    "Keep this scheduling detail internal; respond naturally or remain silent."
                ),
            },
        },
        "required": ["prompt"],
    }

    def __init__(self, plugin) -> None:
        super().__init__(ctx=plugin.ctx)
        self.plugin = plugin
        self.image_generator = ImageGenerationService(self.ctx)

    async def _generate(self, prompt: str, path: list[str]) -> list[Image]:
        return await self.image_generator.generate_image(prompt, path)

    async def _generate_and_send(self, session, prompt: str, path: list[str]) -> str:
        try:
            images = await asyncio.wait_for(self._generate(prompt, path), timeout=300)
            if not images:
                raise ValueError("Image generation returned an empty image list")
            local_images = await asyncio.to_thread(_materialize_images, images)
            result = await self.ctx.send_message_chain(
                session, MessageChain(local_images)
            )
            if not result.ok:
                return f"Error: Image delivery failed: {result.err}"
            return "\n".join(
                [
                    "Image generated and sent to this chat. Do not send it again.",
                    "image_paths:",
                    *(f"- {image.file}" for image in local_images),
                    f"message_id: {result.message_id if result.message_id is not None else 'unavailable'}",
                ]
            )
        except Exception as exc:
            detail = f"{type(exc).__name__}: {exc}"
            if isinstance(exc, HTTPStatusError):
                try:
                    detail += f"\nResponse body:\n{exc.response.text}"
                except ResponseNotRead as read_error:
                    detail += f"\nResponse body unavailable: {type(read_error).__name__}: {read_error}"
            logger.error(f"{self.name} failed: {detail}")
            return f"Error: {self.name} failed: {detail}"

    async def _run_image_request(
        self, session, prompt: str, path: list[str], notify: asyncio.Event
    ) -> str:
        result = await self._generate_and_send(session, prompt, path)
        if notify.is_set():
            try:
                await self.ctx.publish_notice(
                    session,
                    MessageChain(
                        [Text(f"{self.name}: {result}\n{IMAGE_RESPONSE_GUIDANCE}")]
                    ),
                )
            except Exception:
                logger.exception(f"Failed to publish {self.name} completion notice")
        return result

    async def execute(
        self,
        event,
        prompt: str,
        path: list[str] | None = None,
        background: bool = False,
    ) -> str:
        if not isinstance(prompt, str) or not prompt.strip():
            return "Error: prompt must be a nonempty string"
        if path is not None and (
            not isinstance(path, list)
            or any(not isinstance(item, str) or not item.strip() for item in path)
        ):
            return "Error: path must be a list of nonempty image path strings"
        if not isinstance(background, bool):
            return "Error: background must be a boolean"
        path = list(path) if path is not None else []
        session = event.session
        notify = asyncio.Event()
        if background:
            notify.set()
        task = asyncio.create_task(
            self._run_image_request(session, prompt, path, notify)
        )
        self.plugin._background_image_tasks.add(task)
        task.add_done_callback(self.plugin._background_image_tasks.discard)
        if not background:
            try:
                await asyncio.wait({task}, timeout=FOREGROUND_WAIT_SECONDS)
            except asyncio.CancelledError:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                raise
            if task.done():
                return task.result()
            notify.set()
        return (
            "Image request accepted. The image has not been sent yet. It will be "
            "delivered automatically; the completion notice will include image paths "
            "and the sent message ID.\n" + IMAGE_RESPONSE_GUIDANCE
        )


class GenerateSelfieTool(GenerateImageTool):
    name = "generate_selfie"
    description = (
        (
            "Generate and send a selfie or another image featuring your character. "
            "The active persona's configured reference image is always first. "
            "Use 'the character' in the prompt; do not describe the character's appearance. "
            "Optional path appends extra reference images in order. "
            "The image is sent automatically; do not send it again."
        )
        + " "
        + IMAGE_RESPONSE_GUIDANCE
    )

    async def _generate(self, prompt: str, path: list[str]) -> list[Image]:
        return await self.image_generator.generate_selfie(prompt, path)
