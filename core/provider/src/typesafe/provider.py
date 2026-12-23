import httpx

from core.provider import (
    BaseProvider,
    ModelType,
    ProviderAPIError,
    RemoteModelInfo,
)
from core.provider.openai_compatible import proxy_url

from .model_clients import TypeSafeDecisionClient, request_json


class TypeSafeProvider(BaseProvider):
    models = {ModelType.DECISION: TypeSafeDecisionClient}

    async def get_model_list(self, model_type: ModelType) -> list[RemoteModelInfo]:
        if model_type not in self.models:
            return []
        async with httpx.AsyncClient(
            proxy=proxy_url(self.provider_config), timeout=10
        ) as client:
            data = await request_json(
                self.provider_config, "GET", "models", timeout=10, http_client=client
            )
        if not isinstance(data, dict) or not isinstance(data.get("models"), list):
            raise ProviderAPIError("TypeSafe API returned an invalid model list")
        models = []
        for item in data["models"]:
            if (
                not isinstance(item, dict)
                or not isinstance(item.get("name"), str)
                or not item["name"]
            ):
                raise ProviderAPIError("TypeSafe API returned an invalid model list")
            models.append(
                RemoteModelInfo(
                    model_type=model_type,
                    id=item["name"],
                    name=item["name"],
                    description=item.get("description", ""),
                )
            )
        return models
