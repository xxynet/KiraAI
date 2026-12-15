from core.provider import BaseProvider, ModelType, RemoteModelInfo
from core.provider.model_sources import fetch_openai_models
from core.provider.openai_compatible import (
    OpenAICompatibleLLMClient,
    OpenAICompatibleSTTClient,
    OpenAICompatibleTTSClient,
)

from .model_clients import OpenAIEmbeddingClient, OpenAIImageClient


class OpenAIProvider(BaseProvider):
    models = {
        ModelType.LLM: OpenAICompatibleLLMClient,
        ModelType.TTS: OpenAICompatibleTTSClient,
        ModelType.STT: OpenAICompatibleSTTClient,
        ModelType.IMAGE: OpenAIImageClient,
        ModelType.EMBEDDING: OpenAIEmbeddingClient,
    }

    def __init__(self, provider_id, provider_name, provider_config) -> None:
        super().__init__(provider_id, provider_name, provider_config)

    async def get_model_list(self, model_type: ModelType) -> list[RemoteModelInfo]:
        if model_type not in self.models:
            return []
        base_url = (
            (self.provider_config.get("base_url") or "").strip()
            or "https://api.openai.com/v1"
        ).rstrip("/")
        api_key = self.provider_config.get("api_key", "")
        return await fetch_openai_models(base_url, api_key)
