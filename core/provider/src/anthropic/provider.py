from anthropic import AnthropicError

from core.provider import BaseProvider, ModelType, ProviderAPIError, RemoteModelInfo
from core.provider.model_sources import models_dev_client

from .model_clients import (
    DEFAULT_BASE_URL,
    AnthropicCompatibleLLMClient,
    build_anthropic_client,
    normalize_anthropic_base_url,
)

MODEL_PAGE_SIZE = 100
MAX_MODEL_PAGES = 20


class AnthropicProvider(BaseProvider):
    models = {ModelType.LLM: AnthropicCompatibleLLMClient}

    def __init__(self, provider_id, provider_name, provider_config) -> None:
        super().__init__(provider_id, provider_name, provider_config)

    async def get_model_list(self, model_type: ModelType) -> list[RemoteModelInfo]:
        if model_type not in self.models:
            return []
        models: list[RemoteModelInfo] = []
        try:
            async with build_anthropic_client(
                self.provider_config,
                timeout=10,
            ) as client:
                page = await client.models.list(limit=MODEL_PAGE_SIZE)
                for page_number in range(1, MAX_MODEL_PAGES + 1):
                    if page is None:
                        break
                    for item in page.data:
                        model_id = getattr(item, "id", "")
                        if not model_id:
                            continue
                        models.append(
                            RemoteModelInfo(
                                model_type=model_type,
                                id=model_id,
                                name=getattr(item, "display_name", "")
                                or getattr(item, "name", "")
                                or model_id,
                                description=getattr(item, "description", "") or "",
                            )
                        )

                    if page_number == MAX_MODEL_PAGES or not page.has_next_page():
                        break
                    page = await page.get_next_page()
        except AnthropicError as e:
            raise ProviderAPIError(str(e)) from e

        base_url = normalize_anthropic_base_url(
            self.provider_config.get("base_url", "")
        )
        provider_id = "anthropic" if base_url == DEFAULT_BASE_URL else None
        return await models_dev_client.enrich_models(
            models, base_url=base_url, provider_id=provider_id
        )
