from core.provider import BaseProvider, ModelType, RemoteModelInfo
from core.provider.model_sources import fetch_openai_models, models_dev_client
from core.provider.openai_compatible import proxy_url

from .model_clients import (
    VolcengineEmbeddingClient,
    VolcengineImageClient,
    VolcengineLLMClient,
    VolcengineVideoClient,
)

DEFAULT_BASE_URL = "https://ark.cn-beijing.volces.com/api/v3"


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
            (self.provider_config.get("base_url") or "").strip() or DEFAULT_BASE_URL
        ).rstrip("/")
        api_key = self.provider_config.get("api_key", "")
        models = await fetch_openai_models(
            base_url, api_key, proxy=proxy_url(self.provider_config)
        )
        provider_id = "volcengine" if base_url == DEFAULT_BASE_URL else None
        return await models_dev_client.enrich_models(
            models, base_url=base_url, provider_id=provider_id
        )
