from core.provider import BaseProvider, ModelType, RemoteModelInfo
from core.provider.model_sources import fetch_openai_models, models_dev_client
from core.provider.openai_compatible import proxy_url

from .model_clients import (
    SiliconflowEmbeddingClient,
    SiliconflowImageClient,
    SiliconflowLLMClient,
    SiliconflowRerankClient,
    SiliconflowSTTClient,
    SiliconflowTTSClient,
)


class SiliconflowCNProvider(BaseProvider):
    models = {
        ModelType.LLM: SiliconflowLLMClient,
        ModelType.IMAGE: SiliconflowImageClient,
        ModelType.TTS: SiliconflowTTSClient,
        ModelType.STT: SiliconflowSTTClient,
        ModelType.EMBEDDING: SiliconflowEmbeddingClient,
        ModelType.RERANK: SiliconflowRerankClient,
    }

    def __init__(self, provider_id, provider_name, provider_config) -> None:
        super().__init__(provider_id, provider_name, provider_config)

    async def get_model_list(self, model_type: ModelType) -> list[RemoteModelInfo]:
        if model_type not in self.models:
            return []
        base_url = "https://api.siliconflow.cn/v1"
        api_key = self.provider_config.get("api_key", "")
        models = await fetch_openai_models(
            base_url, api_key, proxy=proxy_url(self.provider_config)
        )
        return await models_dev_client.enrich_models(
            models, base_url=base_url, provider_id="siliconflow-cn"
        )
