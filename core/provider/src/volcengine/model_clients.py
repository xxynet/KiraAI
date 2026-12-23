import asyncio
import math
import time

import httpx
from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AsyncOpenAI,
    DefaultAsyncHttpxClient,
)

from core.chat.message_elements import Image, Video
from core.logging_manager import get_logger
from core.provider import (
    EmbeddingModelClient,
    ImageModelClient,
    ModelInfo,
    ProviderAPIError,
    VideoModelClient,
)
from core.provider.openai_compatible import (
    OpenAICompatibleLLMClient,
)

logger = get_logger("provider", "purple")


def proxy_url(config: dict | None) -> str | None:
    advanced = (config or {}).get("section_advanced") or {}
    proxy = advanced.get("proxy") if isinstance(advanced, dict) else None
    return (proxy.strip() or None) if isinstance(proxy, str) else None


class VolcengineLLMClient(OpenAICompatibleLLMClient):
    pass


class VolcengineImageClient(ImageModelClient):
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
        proxy = proxy_url(self.model.provider_config)
        return AsyncOpenAI(
            http_client=DefaultAsyncHttpxClient(proxy=proxy) if proxy else None,
            base_url=(self.model.provider_config.get("base_url") or "").strip()
            or "https://ark.cn-beijing.volces.com/api/v3",
            api_key=self.model.provider_config.get("api_key", ""),
        )

    async def text_to_image(self, prompt) -> Image:
        image_size = self.model.model_config.get("size", None)
        images_response = await self.client.images.generate(
            model=self.model.model_name,
            prompt=prompt,
            size=image_size if image_size else None,
            response_format="url",
            extra_body={
                "watermark": False,
            },
        )

        if not isinstance(getattr(images_response, "data", None), list):
            raise ProviderAPIError(
                f"Invalid OpenAI-compatible API response ({type(images_response).__name__}): {images_response!r}"
            )
        return Image(image=images_response.data[0].url)

    async def image_to_image(self, prompt: str, image: Image | list[Image]) -> Image:
        if isinstance(image, Image):
            image = [image]
        ref_imgs = [await img.to_data_url() for img in image]

        image_size = self.model.model_config.get("size", None)
        images_response = await self.client.images.generate(
            model=self.model.model_name,
            prompt=prompt,
            size=image_size if image_size else None,
            response_format="url",
            extra_body={"image": ref_imgs, "watermark": False},
        )
        if not isinstance(getattr(images_response, "data", None), list):
            raise ProviderAPIError(
                f"Invalid OpenAI-compatible API response ({type(images_response).__name__}): {images_response!r}"
            )
        return Image(image=images_response.data[0].url)


class VolcengineVideoClient(VideoModelClient):
    DEFAULT_TIMEOUT = 300.0
    REQUEST_TIMEOUT = 30.0
    POLL_INTERVAL = 2.0

    def __init__(self, model: ModelInfo) -> None:
        super().__init__(model)
        self.client: httpx.AsyncClient | None = None

    async def initialize(self) -> None:
        self.client = httpx.AsyncClient(
            proxy=proxy_url(self.model.provider_config),
            timeout=min(self.REQUEST_TIMEOUT, self._resolve_timeout()),
        )

    async def terminate(self) -> None:
        if self.client is not None:
            client, self.client = self.client, None
            await client.aclose()

    def _resolve_timeout(self, timeout_override: object = None) -> float:
        model_cfg = (
            self.model.model_config if isinstance(self.model.model_config, dict) else {}
        )
        video_cfg = model_cfg.get("video")
        if timeout_override is not None:
            raw = timeout_override
        elif isinstance(video_cfg, dict) and video_cfg.get("timeout") is not None:
            raw = video_cfg["timeout"]
        else:
            raw = model_cfg.get("timeout")
        if raw is None:
            return self.DEFAULT_TIMEOUT
        try:
            if isinstance(raw, bool):
                raise TypeError
            value = float(raw)
            if not math.isfinite(value) or value <= 0:
                raise ValueError
            return value
        except (TypeError, ValueError, OverflowError):
            logger.warning(
                f"Invalid video timeout '{raw}', fallback to {int(self.DEFAULT_TIMEOUT)}"
            )
            return self.DEFAULT_TIMEOUT

    async def generate_video(
        self, prompt: str, ref: list[Image] | None = None, duration: int = 5, **kwargs
    ) -> Video:
        poll_timeout = self._resolve_timeout(kwargs.get("timeout"))
        # A per-request timeout override must not change the shared transport.
        timeout = min(self.REQUEST_TIMEOUT, poll_timeout)
        task_id = await self._create_task(
            timeout=timeout, text=prompt, ref=ref, duration=duration
        )

        start_ts = time.monotonic()

        data = None

        while True:
            remaining = poll_timeout - (time.monotonic() - start_ts)
            if remaining <= 0:
                break

            try:
                data = await asyncio.wait_for(
                    self._get_task(timeout=timeout, task_id=task_id),
                    timeout=remaining,
                )
            except asyncio.TimeoutError:
                break

            status = data.get("status")

            if status == "succeeded":
                url = data.get("content", {}).get("video_url")
                if not url:
                    logger.error(
                        f"Video generation succeeded but returned no video_url: {data}"
                    )
                    raise RuntimeError(
                        "Volcengine video generation succeeded but returned no video_url"
                    )
                logger.info(f"火山方舟视频生成耗时：{time.monotonic() - start_ts}")
                return Video(file=url)

            # Break out early on terminal failure statuses instead of busy-spinning.
            if status in ("failed", "canceled", "expired"):
                logger.error(f"Video generation failed with status '{status}': {data}")
                raise RuntimeError(
                    f"Volcengine video generation failed with status: {status}"
                )

            remaining = poll_timeout - (time.monotonic() - start_ts)
            if remaining <= 0:
                break

            # Avoid busy-spinning: wait before polling the task status again.
            await asyncio.sleep(min(self.POLL_INTERVAL, remaining))

        logger.error(f"Timeout while generating video: {data}")
        raise TimeoutError(
            f"Volcengine video generation timed out after {poll_timeout}s"
        )

    async def _create_task(
        self,
        timeout: float,
        text: str,
        ref: list[Image] | None = None,
        duration: int = 5,
    ) -> str:
        url = "https://ark.cn-beijing.volces.com/api/v3/contents/generations/tasks"
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.model.provider_config.get('api_key', '')}",
        }
        json_data = {
            "model": self.model.model_name,
            "content": [{"type": "text", "text": text}],
            "ratio": "16:9",
            "duration": duration,
            "watermark": False,
        }

        resp = await self.client.post(
            url, headers=headers, json=json_data, timeout=timeout
        )
        resp.raise_for_status()

        data = resp.json()

        task_id = data.get("id")
        return task_id

    async def _get_task(self, timeout: float, task_id: str):
        url = f"https://ark.cn-beijing.volces.com/api/v3/contents/generations/tasks/{task_id}"
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.model.provider_config.get('api_key', '')}",
        }

        resp = await self.client.get(url, headers=headers, timeout=timeout)
        resp.raise_for_status()

        data = resp.json()

        return data


class VolcengineEmbeddingClient(EmbeddingModelClient):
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
        model_cfg = self.model.model_config or {}
        embedding_cfg = model_cfg.get("embedding", {})
        timeout_raw = embedding_cfg.get(
            "timeout",
            model_cfg.get("timeout", 60) if isinstance(model_cfg, dict) else 60,
        )
        try:
            validated_timeout = float(timeout_raw)
            if validated_timeout < 0:
                logger.warning(
                    f"Invalid negative embedding timeout '{timeout_raw}', fallback to 60"
                )
                validated_timeout = 60.0
        except (TypeError, ValueError):
            logger.warning(f"Invalid embedding timeout '{timeout_raw}', fallback to 60")
            validated_timeout = 60.0

        proxy = proxy_url(self.model.provider_config)
        return AsyncOpenAI(
            http_client=DefaultAsyncHttpxClient(proxy=proxy) if proxy else None,
            api_key=self.model.provider_config.get("api_key", ""),
            base_url=(self.model.provider_config.get("base_url") or "").strip()
            or "https://ark.cn-beijing.volces.com/api/v3",
            timeout=validated_timeout,
        )

    async def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []

        model_cfg = self.model.model_config or {}
        embedding_cfg = (
            model_cfg.get("embedding", {}) if isinstance(model_cfg, dict) else {}
        )

        slow_threshold_raw = embedding_cfg.get(
            "slow_request_threshold",
            model_cfg.get("slow_request_threshold", 5.0)
            if isinstance(model_cfg, dict)
            else 5.0,
        )
        try:
            slow_threshold = (
                None if slow_threshold_raw is None else float(slow_threshold_raw)
            )
        except (TypeError, ValueError):
            slow_threshold = None

        try:
            start_time = time.perf_counter()
            response = await self.client.embeddings.create(
                model=self.model.model_name, input=texts
            )
            elapsed = round(time.perf_counter() - start_time, 2)
            if slow_threshold is not None and elapsed > slow_threshold:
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
