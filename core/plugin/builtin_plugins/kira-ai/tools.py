"""Native image generation tools with foreground and background delivery."""

import asyncio
from typing import ClassVar

from core.chat import MessageChain
from core.chat.message_elements import Image, Text
from core.plugin import logger
from core.utils.tool_utils import BaseTool

from .image_generation import ImageGenerationService


class GenerateImageTool(BaseTool):
    name = "generate_image"
    description = (
        "Generate and send an image to the current chat, only when requested. "
        "Provide a detailed drawing prompt. Optional path supplies reference images "
        "for image-to-image generation. The image is sent automatically; do not send it again."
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
                    "Return immediately and generate in the background. The image is "
                    "sent to this chat and a completion or failure notice follows. "
                    "Use for slow generation. Generation times out after 300 seconds."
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
                return (
                    "Error: No image was generated. Check the default image model, "
                    "reference images, and provider logs."
                )
            result = await self.ctx.send_message_chain(session, MessageChain(images))
            if not result.ok:
                return f"Error: Image delivery failed: {result.err}"
            return "Image generated and sent to this chat. Do not send it again."
        except Exception as exc:
            logger.exception(f"{self.name} failed")
            return f"Error: {self.name} failed: {type(exc).__name__}: {exc}"

    async def _run_background(self, session, prompt: str, path: list[str]) -> None:
        result = await self._generate_and_send(session, prompt, path)
        try:
            await self.ctx.publish_notice(
                session, MessageChain([Text(f"{self.name}: {result}")])
            )
        except Exception:
            logger.exception(f"Failed to publish {self.name} completion notice")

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
        if not background:
            return await self._generate_and_send(session, prompt, path)
        task = asyncio.create_task(self._run_background(session, prompt, path))
        self.plugin._background_image_tasks.add(task)
        task.add_done_callback(self.plugin._background_image_tasks.discard)
        return (
            "Image generation started in the background. The image will be sent "
            "to this chat automatically; wait for the completion or failure notice."
        )


class GenerateSelfieTool(GenerateImageTool):
    name = "generate_selfie"
    description = (
        "Generate and send a selfie or another image featuring your character. "
        "The active persona's configured reference image is always first. "
        "Use 'the character' in the prompt; do not describe the character's appearance. "
        "Optional path appends extra reference images in order. "
        "The image is sent automatically; do not send it again."
    )

    async def _generate(self, prompt: str, path: list[str]) -> list[Image]:
        return await self.image_generator.generate_selfie(prompt, path)
