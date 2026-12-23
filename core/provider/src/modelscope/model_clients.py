import asyncio
import base64
import time

import httpx
from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AsyncOpenAI,
    DefaultAsyncHttpxClient,
)

from core.chat.message_elements import Image
from core.logging_manager import get_logger
from core.provider import (
    EmbeddingModelClient,
    ImageModelClient,
    ModelInfo,
    ProviderAPIError,
)
from core.provider.openai_compatible import (
    OpenAICompatibleLLMClient,
)

logger = get_logger("provider", "purple")


def proxy_url(config: dict | None) -> str | None:
    advanced = (config or {}).get("section_advanced") or {}
    proxy = advanced.get("proxy") if isinstance(advanced, dict) else None
    return (proxy.strip() or None) if isinstance(proxy, str) else None


class ImageGenerationTimeoutError(TimeoutError):
    def __init__(self, message: str = "Image generation timed out") -> None:
        super().__init__(message)


class ModelScopeLLMClient(OpenAICompatibleLLMClient):
    pass


class ModelScopeImageClient(ImageModelClient):
    def __init__(self, model: ModelInfo) -> None:
        super().__init__(model)
        self.client: httpx.AsyncClient | None = None

    async def initialize(self) -> None:
        self.client = httpx.AsyncClient(
            proxy=proxy_url(self.model.provider_config), timeout=self.timeout
        )

    async def terminate(self) -> None:
        if self.client is not None:
            client, self.client = self.client, None
            await client.aclose()

    @property
    def timeout(self) -> int:
        try:
            return int((self.model.model_config or {}).get("timeout", 30))
        except (TypeError, ValueError):
            return 30

    async def text_to_image(self, prompt) -> Image:
        base_url = "https://api-inference.modelscope.cn/"
        api_key = self.model.provider_config.get("api_key", "")

        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

        timeout_seconds = self.timeout
        # 提交生成任务
        resp = await self.client.post(
            f"{base_url}v1/images/generations",
            headers={**headers, "X-ModelScope-Async-Mode": "true"},
            json={
                "model": self.model.model_name,
                "prompt": prompt,
            },
        )
        resp.raise_for_status()
        task_id = resp.json()["task_id"]

        start_time = time.time()

        # 轮询任务状态
        while time.time() - start_time < timeout_seconds:
            result = await self.client.get(
                f"{base_url}v1/tasks/{task_id}",
                headers={**headers, "X-ModelScope-Task-Type": "image_generation"},
            )
            result.raise_for_status()
            data = result.json()

            status = data.get("task_status")

            if status == "SUCCEED":
                image_url = data["output_images"][0]
                image_resp = await self.client.get(image_url)
                image_resp.raise_for_status()

                image_base64 = base64.b64encode(image_resp.content).decode("utf-8")
                return Image(image=image_base64)

            if status == "FAILED":
                raise RuntimeError("Image Generation Failed")

            await asyncio.sleep(2)

        raise ImageGenerationTimeoutError()


class ModelScopeEmbeddingClient(EmbeddingModelClient):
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
        timeout_sec = embedding_cfg.get(
            "timeout",
            model_cfg.get("timeout", 60) if isinstance(model_cfg, dict) else 60,
        )
        proxy = proxy_url(self.model.provider_config)
        return AsyncOpenAI(
            http_client=DefaultAsyncHttpxClient(proxy=proxy) if proxy else None,
            api_key=self.model.provider_config.get("api_key", ""),
            base_url="https://api-inference.modelscope.cn/v1",
            timeout=timeout_sec,
        )

    async def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []

        model_cfg = self.model.model_config or {}
        embedding_cfg = (
            model_cfg.get("embedding", {}) if isinstance(model_cfg, dict) else {}
        )

        slow_threshold = embedding_cfg.get(
            "slow_request_threshold",
            model_cfg.get("slow_request_threshold", None)
            if isinstance(model_cfg, dict)
            else None,
        )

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
