from core.provider import BaseProvider, ModelType, RemoteModelInfo
from core.provider.model_sources import fetch_openai_models

from .model_clients import DeepSeekLLMClient, DeepSeekSTTClient, DeepSeekTTSClient


class DeepSeekProvider(BaseProvider):
    models = {
        ModelType.LLM: DeepSeekLLMClient,
        ModelType.TTS: DeepSeekTTSClient,
        ModelType.STT: DeepSeekSTTClient,
    }

    def __init__(self, provider_id, provider_name, provider_config) -> None:
        super().__init__(provider_id, provider_name, provider_config)

    async def get_model_list(self, model_type: ModelType) -> list[RemoteModelInfo]:
        if model_type not in self.models:
            return []
        if model_type is ModelType.TTS:
            return [RemoteModelInfo(id="deepseek-tts", model_type=ModelType.TTS)]
        if model_type is ModelType.STT:
            return [RemoteModelInfo(id="deepseek-asr", model_type=ModelType.STT)]
        base_url = (
            (self.provider_config.get("base_url") or "").strip()
            or "https://api.deepseek.com"
        ).rstrip("/")
        api_key = self.provider_config.get("api_key", "")
        return await fetch_openai_models(base_url, api_key, model_type=ModelType.LLM)
