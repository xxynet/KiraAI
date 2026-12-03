"""Image generation and reference loading shared by tools and XML tags."""

import asyncio
import base64
import os
import warnings
from io import BytesIO
from pathlib import Path
from typing import TYPE_CHECKING

from PIL import Image as PILImage

from core.chat.message_elements import Image
from core.plugin import logger
from core.utils.common_utils import generate_image, image_to_base64, image_to_image
from core.utils.path_utils import get_data_path

if TYPE_CHECKING:
    from core.plugin import PluginContext
    from core.provider import ImageModelClient


def _reference_image_mime(encoded: str) -> str:
    """Validate reference image bytes and return their actual MIME type."""
    content = base64.b64decode(encoded, validate=True)
    with warnings.catch_warnings():
        warnings.simplefilter("error", PILImage.DecompressionBombWarning)
        with PILImage.open(BytesIO(content)) as image:
            mime = PILImage.MIME.get(image.format)
            if not mime:
                raise ValueError(f"Unknown image MIME type for format {image.format}")
            image.verify()
        with PILImage.open(BytesIO(content)) as image:
            image.load()
    return mime


async def _load_reference_images(paths: list[str]) -> list[Image]:
    """Load local references in order using KiraAI's data path rules."""
    ref_images = []
    for p in paths:
        p = p.strip().replace("\\", "/")
        if not p:
            continue
        if os.path.isabs(p):
            ref_file = Path(p)
        elif p.startswith("data/"):
            ref_file = get_data_path() / p.removeprefix("data/")
        else:
            ref_file = get_data_path() / p
        try:
            if not await asyncio.to_thread(ref_file.is_file):
                logger.warning(f"Image reference not found: {ref_file}, skipped")
                continue
            bs64 = await image_to_base64(str(ref_file))
            mime = await asyncio.to_thread(_reference_image_mime, bs64)
        except (
            OSError,
            ValueError,
            SyntaxError,
            PILImage.DecompressionBombError,
            PILImage.DecompressionBombWarning,
        ) as exc:
            logger.warning(
                f"Image reference could not be loaded: {ref_file}, skipped: {exc}"
            )
            continue
        ref_images.append(Image(image=bs64, name=p, mime=mime))
    return ref_images


class ImageGenerationService:
    """Generate images without depending on tool or tag protocols or delivery."""

    def __init__(self, ctx: "PluginContext") -> None:
        self.ctx = ctx

    def _get_image_client(self) -> "ImageModelClient | None":
        try:
            client = self.ctx.provider_mgr.get_default_image()
        except ValueError as exc:
            logger.error(f"Failed to get image client: {exc}")
            return None
        if not client:
            logger.error(
                "Failed to get image client, please set default image model in Configuration"
            )
        return client

    async def generate_image(self, prompt: str, paths: list[str]) -> list[Image]:
        """Use valid references for image editing or fall back to text-to-image."""
        has_references = any(path.strip() for path in paths)
        references = await _load_reference_images(paths) if has_references else []
        client = self._get_image_client()
        if not client:
            return []
        if references:
            result = await image_to_image(client, prompt, image=references)
        else:
            if has_references:
                logger.warning(
                    "No valid reference images found, falling back to text-to-image"
                )
            result = await generate_image(client, prompt)
        return [result] if result else []

    async def generate_selfie(self, prompt: str, paths: list[str]) -> list[Image]:
        """Keep the active persona's reference first, followed by extra references."""
        try:
            ref_file = await self.ctx.persona_mgr.get_reference_image()
            if ref_file is None:
                logger.warning(
                    "Active persona selfie reference image not set or missing, skipped generation"
                )
                return []
            client = self._get_image_client()
            if not client:
                return []
            bs64 = await image_to_base64(str(ref_file))
            references = [Image(image=bs64, name=ref_file.name)]
            if paths:
                references.extend(await _load_reference_images(paths))
            result = await image_to_image(client, prompt, image=references)
            if result:
                return [result]
            logger.warning("Invalid selfie image result")
        except Exception as exc:
            logger.exception(f"Failed to generate selfie: {exc}")
        return []
