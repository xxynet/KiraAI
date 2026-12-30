"""Native image generation tools returning local paths for XML delivery."""

import asyncio
from pathlib import Path
from typing import ClassVar

from httpx import HTTPStatusError, ResponseNotRead

from core.chat import MessageChain
from core.chat.message_elements import Image, Text
from core.plugin import logger
from core.utils.path_utils import get_data_path
from core.utils.tool_utils import BaseTool

from .image_generation import ImageGenerationService

IMAGE_RESPONSE_GUIDANCE = (
    "Stay in character: respond naturally or output <msg/>. "
    "Do not announce tools, background processing or paths in text. "
    "Use <msg><img>image_path</img></msg> "
    "to send a local image."
)
FOREGROUND_WAIT_SECONDS = 30


async def _materialize_images(images: list[Image]) -> list[str]:
    """Await media conversion and return local paths."""
    paths = []
    data_root = get_data_path().resolve()
    for image in images:
        path = Path(await image.to_path()).resolve()
        try:
            relative_path = path.relative_to(data_root)
        except ValueError:
            paths.append(str(path))
        else:
            paths.append((Path("data") / relative_path).as_posix())
    return paths


class GenerateImageTool(BaseTool):
    name = "generate_image"
    description = (
        (
            "Generate an image and return its local path, only when requested. "
            "Provide a detailed drawing prompt. Optional path supplies reference images "
            "for image-to-image generation."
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
                    "True returns immediately. False waits up to 30 seconds before "
                    "continuing in the background. A completion notice returns paths "
                    "or errors. Generation times out after 300 seconds."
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

    async def _generate_result(self, prompt: str, path: list[str]) -> str:
        try:
            images = await asyncio.wait_for(self._generate(prompt, path), timeout=300)
            if not images:
                raise ValueError("Image generation returned an empty image list")
            paths = await _materialize_images(images)
            return "\n".join(
                [
                    "image_paths:",
                    *(f"- {path}" for path in paths),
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
        result = await self._generate_result(prompt, path)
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
            "Image generation is in progress. "
            "Image paths will follow in a completion notice.\n"
            + IMAGE_RESPONSE_GUIDANCE
        )


class GenerateSelfieTool(GenerateImageTool):
    name = "generate_selfie"
    description = (
        (
            "Generate a selfie or another image featuring your character and return its local path. "
            "The active persona's configured reference image is always first. "
            "Use 'the character' in the prompt; do not describe the character's appearance. "
            "Describe the pose, clothing and scene. "
            "Optional path appends extra reference images in order."
        )
        + " "
        + IMAGE_RESPONSE_GUIDANCE
    )

    async def _generate(self, prompt: str, path: list[str]) -> list[Image]:
        return await self.image_generator.generate_selfie(prompt, path)
