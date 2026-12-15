from core.provider import BaseProvider, ModelType, RemoteModelInfo
from core.provider.model_sources import fetch_openai_models

from .model_clients import (
    VolcengineEmbeddingClient,
    VolcengineImageClient,
    VolcengineLLMClient,
    VolcengineVideoClient,
)


class VolcengineProvider(BaseProvider):
    models = {
        ModelType.LLM: VolcengineLLMClient,
        ModelType.IMAGE: VolcengineImageClient,
        ModelType.VIDEO: VolcengineVideoClient,
        ModelType.EMBEDDING: VolcengineEmbeddingClient,
    }

    def __init__(self, provider_id, provider_name, provider_config) -> None:
        super().__init__(provider_id, provider_name, provider_config)

    async def get_model_list(self, model_type: ModelType) -> list[RemoteModelInfo]:
        if model_type not in self.models:
            return []
        base_url = (
            (self.provider_config.get("base_url") or "").strip()
            or "https://ark.cn-beijing.volces.com/api/v3"
        ).rstrip("/")
        api_key = self.provider_config.get("api_key", "")
        return await fetch_openai_models(base_url, api_key)
