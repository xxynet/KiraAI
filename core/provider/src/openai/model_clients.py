import base64
import binascii
import json
import math
import re
import time
from collections.abc import AsyncGenerator
from contextlib import aclosing
from typing import Literal

from openai import (
    APIConnectionError,
    APIError,
    APIStatusError,
    APITimeoutError,
    AsyncOpenAI,
    DefaultAsyncHttpxClient,
)

from core.chat.message_elements import Image
from core.logging_manager import get_logger
from core.provider import (
    ChoiceResponse,
    DecisionContent,
    DecisionModelClient,
    DecisionUsage,
    EmbeddingModelClient,
    ImageModelClient,
    LLMRequest,
    LLMResponse,
    LLMStreamChunk,
    ModelInfo,
    NoulResponse,
    ProviderAPIError,
    ScoreResponse,
)
from core.provider.decision_model import validate_decision_content
from core.provider.openai_compatible import (
    OpenAICompatibleLLMClient,
    OpenAILLMClientBase,
    proxy_url,
)
from core.provider.openai_responses import OpenAICompatibleResponsesClient

logger = get_logger("provider", "purple")


class OpenAILLMModelClient(OpenAICompatibleLLMClient, OpenAICompatibleResponsesClient):
    """Select the protocol per model while sharing a single SDK client."""

    @property
    def _protocol(self) -> type[OpenAILLMClientBase]:
        endpoint = (self.model.model_config or {}).get("endpoint")
        if not endpoint or endpoint == "inherit":
            endpoint = (self.model.provider_config or {}).get("endpoint")
        if endpoint == "v1/responses":
            return OpenAICompatibleResponsesClient
        return OpenAICompatibleLLMClient

    async def chat(self, request: LLMRequest, **kwargs) -> LLMResponse:
        return await self._protocol.chat(self, request, **kwargs)

    async def chat_stream(
        self, request: LLMRequest, **kwargs
    ) -> AsyncGenerator[LLMStreamChunk, None]:
        async with aclosing(
            self._protocol.chat_stream(self, request, **kwargs)
        ) as stream:
            async for chunk in stream:
                yield chunk


class OpenAIImageClient(ImageModelClient):
    """Image generation client with two on-the-wire shapes.

    The OpenAI image mode uses ``/v1/images/generations`` for text-to-image
    and ``/v1/images/edits`` for image-to-image. ``/v1/chat/completions``
    mode handles the increasingly
    common pattern where multimodal chat models (e.g. some Tongyi /
    Doubao / 3rd-party-compatible APIs) return images embedded in
    chat content — either as Markdown ``![alt](url)``, data URIs, or
    typed ``output_image`` / ``image_url`` content parts.

    The chat path is kept defensively conservative:
      * Bare URLs in text content are NEVER promoted to images
        (would let prompt injection fabricate result URLs).
      * ``type="text"`` content parts are explicitly skipped before
        URL extraction.
      * Data URIs must literally start with ``data:image/``.
    """

    # Markdown image regex: ![alt](url). Used only inside chat mode,
    # only when the entire content is a string AND no structured part
    # was found. Bare text URLs are still ignored.
    _MD_IMAGE_RE = re.compile(
        r"!\[.*?\]\((?P<url>https?://[^\s)]+|data:image/[^)]+)\)",
        re.DOTALL,
    )

    _IMAGE_EXTENSIONS = {
        "image/png": ".png",
        "image/jpeg": ".jpg",
        "image/webp": ".webp",
    }

    def __init__(self, model: ModelInfo) -> None:
        super().__init__(model)
        self.client: AsyncOpenAI | None = None

    async def initialize(self) -> None:
        self.client = self._build_client()

    async def terminate(self) -> None:
        if self.client is not None:
            client, self.client = self.client, None
            await client.close()

    def _build_client(self) -> AsyncOpenAI:
        """Build the AsyncOpenAI client (shared by both modes)."""
        from openai import Timeout

        section_advanced = self.model.provider_config.get("section_advanced")
        default_headers = (
            section_advanced.get("headers", {})
            if isinstance(section_advanced, dict)
            else {}
        )
        if not isinstance(default_headers, dict) or not default_headers:
            default_headers = None
        timeout_val = self.model.model_config.get("timeout", 120)
        timeout = Timeout(timeout_val, connect=10)
        proxy = proxy_url(self.model.provider_config)
        return AsyncOpenAI(
            http_client=DefaultAsyncHttpxClient(proxy=proxy) if proxy else None,
            base_url=(self.model.provider_config.get("base_url") or "").strip() or None,
            api_key=self.model.provider_config.get("api_key", ""),
            default_headers=default_headers,
            timeout=timeout,
        )

    @staticmethod
    def _image_from_response(images_response, operation: str) -> Image:
        """Return the first image from either URL or Base64 API output."""
        if not isinstance(getattr(images_response, "data", None), list):
            raise ProviderAPIError(
                f"Invalid OpenAI-compatible API response ({type(images_response).__name__}): {images_response!r}"
            )
        if not images_response.data:
            raise ValueError(f"{operation} API returned empty data")

        result = images_response.data[0]
        url = getattr(result, "url", None)
        if url:
            return Image(image=url)

        b64_json = getattr(result, "b64_json", None)
        if b64_json:
            return Image(image=b64_json)

        raise ValueError(f"{operation} API returned neither url nor b64_json")

    @classmethod
    def _image_file_from_data_url(
        cls, data_url: str, index: int
    ) -> tuple[str, bytes, str]:
        """Convert a Base64 image Data URL to an OpenAI upload tuple."""
        header, separator, encoded_data = data_url.partition(",")
        if not separator or not header.startswith("data:image/"):
            raise ValueError("Image input must be an image Data URL")

        mime_type, *parameters = header.removeprefix("data:").split(";")
        mime_type = mime_type.lower()
        if mime_type == "image/jpg":
            mime_type = "image/jpeg"
        if "base64" not in {parameter.lower() for parameter in parameters}:
            raise ValueError("Image Data URL must contain Base64 data")

        extension = cls._IMAGE_EXTENSIONS.get(mime_type)
        if extension is None:
            raise ValueError(f"Unsupported image MIME type: {mime_type}")

        try:
            image_bytes = base64.b64decode(encoded_data, validate=True)
        except (binascii.Error, ValueError) as e:
            raise ValueError("Image Data URL contains invalid Base64 data") from e
        if not image_bytes:
            raise ValueError("Image Data URL contains empty image data")

        return f"image_{index}{extension}", image_bytes, mime_type

    async def text_to_image(self, prompt) -> Image:
        endpoint = self.model.model_config.get("endpoint", "v1/image")
        if endpoint == "v1/chat":
            return await self._text_to_image_via_chat(prompt)
        return await self._text_to_image_via_generations(prompt)

    # ──────── Mode A: /v1/images/generations ────────

    async def _text_to_image_via_generations(self, prompt: str) -> Image:
        image_size = self.model.model_config.get("size", None)
        try:
            images_response = await self.client.images.generate(
                model=self.model.model_name,
                prompt=prompt,
                size=image_size if image_size else None,
            )
            return self._image_from_response(images_response, "Image generation")
        except (APIStatusError, APITimeoutError, APIConnectionError) as e:
            logger.error(f"Image generation API error: {e}")
            raise
        except Exception as e:
            logger.error(f"Image generation error: {e}")
            raise

    # ──────── Mode B: /v1/chat/completions (non-stream) ────────

    async def _text_to_image_via_chat(self, prompt: str) -> Image:
        messages = [{"role": "user", "content": prompt}]

        try:
            response = await self.client.chat.completions.create(
                model=self.model.model_name,
                messages=messages,
            )
        except (APIStatusError, APITimeoutError, APIConnectionError) as e:
            logger.error(f"Image generation (chat) API error: {e}")
            raise
        except Exception as e:
            logger.error(f"Image generation (chat) error: {e}")
            raise

        if not isinstance(getattr(response, "choices", None), list):
            raise ProviderAPIError(
                f"Invalid OpenAI-compatible API response ({type(response).__name__}): {response!r}"
            )
        if not response.choices:
            raise ValueError("Chat completions returned empty choices")

        message = response.choices[0].message
        image_result = self._extract_image_from_message(message)
        if image_result is not None:
            return image_result

        raise ValueError(
            "Chat completions response carried no recognisable image."
            f" content={getattr(message, 'content', None)!r}"
        )

    # ──────── image extraction helpers ────────

    def _extract_image_from_message(self, message) -> Image | None:
        """
        Walk a ChatCompletionMessage in the most-specific-first order:
          1. content as multimodal list (list[content_part])
          2. model_extra.content (some SDKs / 3rd-party APIs stash here)
          3. content as plain string —
             a) starts with data:image/  → wrap as data URI
             b) contains Markdown ![alt](url) → extract URL
             Bare URLs / plain text NEVER become images.
        """
        content = message.content

        # 1) content itself is a multimodal list
        if isinstance(content, list):
            img = self._scan_parts(content)
            if img:
                return img

        # 2) model_extra.content (SDK version / 3rd-party-compat fallback)
        if hasattr(message, "model_extra") and isinstance(message.model_extra, dict):
            extra_content = message.model_extra.get("content")
            if isinstance(extra_content, list):
                img = self._scan_parts(extra_content)
                if img:
                    return img

        # 3) plain string fallbacks
        if isinstance(content, str):
            stripped = content.strip()

            # 3a) entire content is a data:image/ base64 URI
            if stripped.startswith("data:image/"):
                return Image(image=stripped)

            # 3b) Markdown image syntax — extract URL only from this
            # syntax, never from random URLs in text content
            md_match = self._MD_IMAGE_RE.search(stripped)
            if md_match:
                url = md_match.group("url")
                if url.startswith("data:image/"):
                    url = re.sub(r"\s+", "", url)
                return Image(image=url)

        return None

    def _scan_parts(self, parts: list) -> Image | None:
        """Return the first extractable image among content parts."""
        for part in parts:
            img = self._try_extract_image_part(part)
            if img:
                return img
        return None

    def _try_extract_image_part(self, part) -> Image | None:
        """
        Pull an image out of one content part.
        ``part`` may be a dict (raw JSON) or a pydantic model (parsed SDK).
        Explicitly skip ``type="text"`` to avoid hoisting URLs from text.
        """
        # Normalise to dict
        if hasattr(part, "model_dump"):
            part = part.model_dump()
        elif not isinstance(part, dict) and hasattr(part, "__dict__"):
            part = vars(part)
        if not isinstance(part, dict):
            return None

        part_type = part.get("type", "")

        # type=text — never extract URLs from this
        if part_type == "text":
            return None

        # ── image_url ──
        if part_type == "image_url":
            url = self._get_nested_url(part, "image_url")
            if url and self._is_valid_image_source(url):
                return Image(image=url)

        # ── output_image ──
        if part_type == "output_image":
            # url field first
            url = part.get("url", "")
            if url and self._is_valid_image_source(url):
                return Image(image=url)
            # fall back to base64 / data field → build data URI
            b64 = part.get("base64", "") or part.get("data", "")
            if b64:
                media_type = (
                    part.get("media_type") or part.get("content_type") or "image/png"
                )
                return Image(image=f"data:{media_type};base64,{b64}")

        return None

    @staticmethod
    def _get_nested_url(part: dict, key: str) -> str:
        """Read url from a possibly-nested dict-or-attr structure."""
        obj = part.get(key, {})
        if isinstance(obj, dict):
            return obj.get("url", "")
        if hasattr(obj, "url"):
            return obj.url or ""
        return ""

    @staticmethod
    def _is_valid_image_source(url: str) -> bool:
        """Accept only data:image/ base64 URIs and HTTP(S) URLs."""
        return url.startswith(("data:image/", "http://", "https://"))

    async def image_to_image(self, prompt: str, image: Image | list[Image]) -> Image:
        if isinstance(image, Image):
            image = [image]
        endpoint = self.model.model_config.get("endpoint", "v1/image")
        if endpoint == "v1/chat":
            return await self._image_to_image_via_chat(prompt, image)
        return await self._image_to_image_via_edits(prompt, image)

    # ──────── image-to-image Mode A: /v1/images/edits ────────

    async def _image_to_image_via_edits(
        self, prompt: str, images: list[Image]
    ) -> Image:
        image_size = self.model.model_config.get("size", None)
        try:
            image_files = [
                self._image_file_from_data_url(await image.to_data_url(), index)
                for index, image in enumerate(images)
            ]
            if not image_files:
                raise ValueError("Image edit requires at least one input image")
            image_input = image_files[0] if len(image_files) == 1 else image_files

            images_response = await self.client.images.edit(
                model=self.model.model_name,
                prompt=prompt,
                image=image_input,
                size=image_size if image_size else None,
            )
            return self._image_from_response(images_response, "Image edit")
        except (APIStatusError, APITimeoutError, APIConnectionError) as e:
            logger.error(f"Image edit API error: {e}")
            raise
        except Exception as e:
            logger.error(f"Image edit error: {e}")
            raise

    # ──────── image-to-image Mode B: /v1/chat/completions ────────

    async def _image_to_image_via_chat(self, prompt: str, images: list[Image]) -> Image:
        content = [{"type": "text", "text": prompt}]
        for img in images:
            image_data_url = await img.to_data_url()
            content.append({"type": "image_url", "image_url": {"url": image_data_url}})
        messages = [{"role": "user", "content": content}]
        try:
            response = await self.client.chat.completions.create(
                model=self.model.model_name,
                messages=messages,
            )
        except (APIStatusError, APITimeoutError, APIConnectionError) as e:
            logger.error(f"Image-to-image (chat) API error: {e}")
            raise
        except Exception as e:
            logger.error(f"Image-to-image (chat) error: {e}")
            raise
        if not isinstance(getattr(response, "choices", None), list):
            raise ProviderAPIError(
                f"Invalid OpenAI-compatible API response ({type(response).__name__}): {response!r}"
            )
        if not response.choices:
            raise ValueError("Chat completions returned empty choices")
        message = response.choices[0].message
        image_result = self._extract_image_from_message(message)
        if image_result is not None:
            return image_result
        raise ValueError(
            "Chat completions response carried no recognisable image."
            f" content={getattr(message, 'content', None)!r}"
        )


def build_openai_client(model: ModelInfo, default_timeout: int) -> AsyncOpenAI:
    timeout_sec = (model.model_config or {}).get("timeout", default_timeout)
    section_advanced = model.provider_config.get("section_advanced")
    default_headers = (
        section_advanced.get("headers", {})
        if isinstance(section_advanced, dict)
        else {}
    )
    if not isinstance(default_headers, dict) or not default_headers:
        default_headers = None

    proxy = proxy_url(model.provider_config)
    return AsyncOpenAI(
        http_client=DefaultAsyncHttpxClient(proxy=proxy) if proxy else None,
        api_key=model.provider_config.get("api_key", ""),
        base_url=(model.provider_config.get("base_url") or "").strip() or None,
        timeout=timeout_sec,
        default_headers=default_headers,
    )


class OpenAIEmbeddingClient(EmbeddingModelClient):
    def __init__(self, model: ModelInfo) -> None:
        super().__init__(model)
        self.client: AsyncOpenAI | None = None

    async def initialize(self) -> None:
        self.client = build_openai_client(self.model, default_timeout=60)

    async def terminate(self) -> None:
        if self.client is not None:
            client, self.client = self.client, None
            await client.close()

    async def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []

        slow_threshold = (
            self.model.model_config.get("slow_request_threshold", 5.0)
            if self.model.model_config
            else 5.0
        )

        try:
            start_time = time.perf_counter()
            response = await self.client.embeddings.create(
                model=self.model.model_name, input=texts
            )
            elapsed = round(time.perf_counter() - start_time, 2)
            if elapsed > slow_threshold:
                logger.warning(
                    f"Slow embedding request: {elapsed}s (threshold: {slow_threshold}s, model: {self.model.model_name})"
                )
            if not isinstance(getattr(response, "data", None), list):
                raise ProviderAPIError(
                    f"Invalid OpenAI-compatible API response ({type(response).__name__}): {response!r}"
                )
            return [item.embedding for item in response.data]
        except (APIStatusError, APITimeoutError, APIConnectionError) as e:
            logger.error(f"Embedding API error: {e}")
            return []
        except Exception as e:
            logger.error(f"Embedding error: {e}")
            return []


class OpenAIDecisionClient(DecisionModelClient):
    def __init__(self, model: ModelInfo) -> None:
        super().__init__(model)
        self.client: AsyncOpenAI | None = None

    async def initialize(self) -> None:
        self.client = build_openai_client(self.model, default_timeout=30)

    async def terminate(self) -> None:
        if self.client is not None:
            client, self.client = self.client, None
            await client.close()

    @staticmethod
    def _decision_text(content: DecisionContent) -> str:
        validate_decision_content(content)
        if isinstance(content, str):
            return content
        return json.dumps(content, ensure_ascii=False, allow_nan=False)

    async def noul(
        self,
        state: DecisionContent,
        instructions: DecisionContent | None = None,
        *,
        criteria: dict[Literal["true", "false"], DecisionContent | None] | None = None,
    ) -> NoulResponse:
        validate_decision_content(state)
        if criteria is not None and not isinstance(criteria, dict):
            raise ValueError("Noul criteria must be a dictionary")
        parts = [self._decision_text(instructions)] if instructions is not None else []
        for key, description in (criteria or {}).items():
            if key not in ("true", "false"):
                raise ValueError("Noul criteria must use only 'true' and 'false' keys")
            if description is not None:
                parts.append(f"{key}: {self._decision_text(description)}")
        prompt = "\n".join(parts).strip()
        if not prompt:
            raise ValueError("Noul requires instructions or a true/false criterion")
        return await self._request(state, {"type": "predicate", "instructions": prompt})

    async def choice(
        self,
        state: DecisionContent,
        instructions: DecisionContent | None = None,
        *,
        criteria: dict[str, DecisionContent | None],
    ) -> ChoiceResponse:
        validate_decision_content(state)
        if not isinstance(criteria, dict) or not 2 <= len(criteria) <= 255:
            raise ValueError("Choice requires between 2 and 255 options")
        choices = []
        for value, description in criteria.items():
            if not isinstance(value, str):
                raise ValueError("Choice keys must be strings")
            option = {"value": value}
            if description is not None:
                option["description"] = self._decision_text(description)
            choices.append(option)
        return await self._request(
            state,
            {
                "type": "choice",
                "instructions": self._decision_text(instructions)
                if instructions is not None
                else "Select the best matching choice.",
                "choices": choices,
            },
        )

    async def score(
        self,
        state: DecisionContent,
        instructions: DecisionContent | None = None,
        *,
        criteria: list[DecisionContent],
    ) -> ScoreResponse:
        validate_decision_content(state)
        if not isinstance(criteria, list) or not 2 <= len(criteria) <= 10:
            raise ValueError("Score requires between 2 and 10 levels")
        legend = {}
        levels = []
        for index, level in enumerate(criteria):
            label = str(index)
            legend[label] = level
            levels.append({"label": label, "description": self._decision_text(level)})
        return await self._request(
            state,
            {
                "type": "score",
                "instructions": self._decision_text(instructions)
                if instructions is not None
                else "Rate the input against the ordered levels.",
                "levels": levels,
            },
            legend=legend,
        )

    async def _request(self, state: DecisionContent, question: dict, *, legend=None):
        evidence = (
            state
            if isinstance(state, str)
            else [{"role": "user", "content": [{"type": "input_json", "data": state}]}]
        )
        try:
            response = await self.client.decisions.create(
                model=self.model.model_name, input=evidence, questions=[question]
            )
        except (APIError, json.JSONDecodeError) as exc:
            raise ProviderAPIError(f"OpenAI Decisions API error: {exc}") from exc

        try:
            (answer,) = response.answers
            if answer.type == "refusal":
                raise ProviderAPIError("OpenAI refused the decision question")
            if answer.type != question["type"]:
                raise ValueError("Unexpected decision answer type")
            metadata = {
                "model": response.model,
                "usage": DecisionUsage(
                    input_tokens=response.usage.input_tokens,
                    output_tokens=response.usage.output_tokens,
                ),
            }
            if answer.type == "predicate":
                return NoulResponse(type="noul", noul=answer.probability, **metadata)

            if answer.type == "choice":
                expected = {item["value"] for item in question["choices"]}
                probabilities = {p.value: p.probability for p in answer.probabilities}
                if answer.choice not in expected:
                    raise ValueError("Unknown choice")
                result = ChoiceResponse(
                    type="choice",
                    choice=answer.choice,
                    confidence=answer.confidence,
                    probabilities=probabilities,
                    **metadata,
                )
            else:
                expected = set(legend)
                probabilities = {}
                for item in answer.probabilities:
                    if item.label != str(item.value):
                        raise ValueError("Mismatched score label")
                    probabilities[item.label] = item.probability
                if answer.score > len(legend) - 1:
                    raise ValueError("Score exceeds the highest level")
                result = ScoreResponse(
                    type="score",
                    score=answer.score,
                    legend=legend,
                    confidence=answer.confidence,
                    probabilities=probabilities,
                    **metadata,
                )
            if (
                len(answer.probabilities) != len(expected)
                or result.probabilities.keys() != expected
                or not math.isclose(sum(result.probabilities.values()), 1, abs_tol=0.01)
            ):
                raise ValueError("Invalid decision probability distribution")
            return result
        except (AttributeError, TypeError, ValueError) as exc:
            raise ProviderAPIError(f"Invalid OpenAI decision response: {exc}") from exc
