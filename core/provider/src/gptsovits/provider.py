from core.provider import BaseProvider, ModelType, RemoteModelInfo

from .model_clients import GptSovitsTTSClient


class GptSovitsProvider(BaseProvider):
    models = {
        ModelType.TTS: GptSovitsTTSClient,
    }

    def __init__(self, provider_id, provider_name, provider_config) -> None:
        super().__init__(provider_id, provider_name, provider_config)

    async def get_model_list(self, model_type: ModelType) -> list[RemoteModelInfo]:
        if model_type not in self.models:
            return []
        return [
            RemoteModelInfo(
                model_type=model_type,
                id="gptsovits",
                name="GPT-SoVITS",
                description="GPT-SoVITS TTS 模型，适用于v2及以上的版本",
            ),
        ]
