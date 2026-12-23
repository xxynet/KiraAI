import base64
import mimetypes
import os
import time
import wave
from io import BytesIO

import httpx
from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AsyncOpenAI,
    DefaultAsyncHttpxClient,
)

from core.chat.message_elements import Image, Record
from core.logging_manager import get_logger
from core.provider import (
    EmbeddingModelClient,
    ImageModelClient,
    ModelInfo,
    ProviderAPIError,
    RerankModelClient,
    STTModelClient,
)
from core.provider.llm_model import RerankResult
from core.provider.openai_compatible import (
    OpenAICompatibleLLMClient,
    OpenAICompatibleTTSClient,
)

logger = get_logger("provider", "purple")


def proxy_url(config: dict | None) -> str | None:
    advanced = (config or {}).get("section_advanced") or {}
    proxy = advanced.get("proxy") if isinstance(advanced, dict) else None
    return (proxy.strip() or None) if isinstance(proxy, str) else None


class SiliconflowLLMClient(OpenAICompatibleLLMClient):
    pass


class SiliconflowImageClient(ImageModelClient):
    def __init__(self, model: ModelInfo) -> None:
        super().__init__(model)
        self.client: httpx.AsyncClient | None = None

    async def initialize(self) -> None:
        self.client = httpx.AsyncClient(
            proxy=proxy_url(self.model.provider_config), timeout=30
        )

    async def terminate(self) -> None:
        if self.client is not None:
            client, self.client = self.client, None
            await client.aclose()

    async def text_to_image(self, prompt) -> Image:
        url = "https://api.siliconflow.cn/v1/images/generations"
        payload = {
            "model": self.model.model_name,
            "prompt": prompt,
            "image_size": self.model.model_config.get("image_size", "1024x1024"),
            "batch_size": 1,
            "num_inference_steps": self.model.model_config.get(
                "num_inference_steps", 20
            ),
            "guidance_scale": 7.5,
        }
        headers = {
            "Authorization": f"Bearer {self.model.provider_config.get('api_key', '')}",
            "Content-Type": "application/json",
        }

        response = await self.client.post(url, json=payload, headers=headers)
        response.raise_for_status()
        image_url = response.json().get("images")[0].get("url")
        return Image(image=image_url)


class SiliconflowTTSClient(OpenAICompatibleTTSClient):
    @property
    def _send_stream_parameter(self) -> bool:
        return True


class SiliconflowSTTClient(STTModelClient):
    def __init__(self, model: ModelInfo) -> None:
        super().__init__(model)
        self.client: httpx.AsyncClient | None = None

    async def initialize(self) -> None:
        self.client = httpx.AsyncClient(
            proxy=proxy_url(self.model.provider_config), timeout=30
        )

    async def terminate(self) -> None:
        if self.client is not None:
            client, self.client = self.client, None
            await client.aclose()

    async def health_check(self) -> None:
        sample = BytesIO()
        with wave.open(sample, "wb") as wav:
            wav.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            wav.writeframes(bytes(32000))
        encoded = base64.b64encode(sample.getvalue()).decode("ascii")
        record = Record(
            record=f"base64://{encoded}", name="speech.wav", mime="audio/wav"
        )
        await self._transcribe(record, validate_response=True)

    async def speech_to_text(self, record: Record, **kwargs):
        return await self._transcribe(record)

    async def _transcribe(
        self, record: Record, *, validate_response: bool = False
    ) -> str:
        url = "https://api.siliconflow.cn/v1/audio/transcriptions"

        audio_base64 = await record.to_base64()

        audio_data = base64.b64decode(audio_base64)
        audio_file = BytesIO(audio_data)
        filename = record.guess_name() or "audio.wav"
        extension = os.path.splitext(filename)[1].lower()
        mime = (
            record.mime
            or mimetypes.guess_type(filename)[0]
            or {".amr": "audio/amr", ".silk": "audio/silk"}.get(extension)
            or "application/octet-stream"
        )
        audio_file.name = filename

        files = {"file": (filename, audio_file, mime)}
        payload = {"model": self.model.model_name}
        headers = {
            "Authorization": f"Bearer {self.model.provider_config.get('api_key', '')}"
        }

        response = await self.client.post(
            url, data=payload, files=files, headers=headers
        )
        response.raise_for_status()
        resp_json = response.json()
        if validate_response and (
            not isinstance(resp_json, dict)
            or not isinstance(resp_json.get("text"), str)
        ):
            raise RuntimeError("Siliconflow STT response is missing transcript text")
        return resp_json.get("text", "")


class SiliconflowEmbeddingClient(EmbeddingModelClient):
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
        timeout_sec = (self.model.model_config or {}).get("timeout", 60)
        proxy = proxy_url(self.model.provider_config)
        return AsyncOpenAI(
            http_client=DefaultAsyncHttpxClient(proxy=proxy) if proxy else None,
            api_key=self.model.provider_config.get("api_key", ""),
            base_url="https://api.siliconflow.cn/v1",
            timeout=timeout_sec,
        )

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


class SiliconflowRerankClient(RerankModelClient):
    def __init__(self, model: ModelInfo) -> None:
        super().__init__(model)
        self.client: httpx.AsyncClient | None = None

    async def initialize(self) -> None:
        self.client = httpx.AsyncClient(
            proxy=proxy_url(self.model.provider_config), timeout=20
        )

    async def terminate(self) -> None:
        if self.client is not None:
            client, self.client = self.client, None
            await client.aclose()

    async def rerank(
        self, query: str, documents: list[str], top_n: int | None = None, **kwargs
    ) -> list[RerankResult]:

        url = "https://api.siliconflow.cn/v1/rerank"

        payload = {
            "model": self.model.model_name,
            "query": query,
            "documents": documents,
        }

        if top_n:
            payload["top_n"] = top_n

        if "return_documents" in kwargs:
            payload["return_documents"] = kwargs["return_documents"]

        if "instruction" in kwargs:
            payload["instruction"] = kwargs["instruction"]

        resp = await self.client.post(
            url,
            json=payload,
            headers={
                "Authorization": f"Bearer {self.model.provider_config.get('api_key', '')}",
                "Content-Type": "application/json",
            },
        )

        resp.raise_for_status()
        data = resp.json()

        results = [
            RerankResult(
                index=item["index"],
                score=item["relevance_score"],
                text=documents[item["index"]],
            )
            for item in data.get("results", [])
        ]

        return results
