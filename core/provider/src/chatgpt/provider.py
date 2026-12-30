import asyncio
import json
from pathlib import Path

import httpx

from core.provider import BaseProvider, ModelType, RemoteModelInfo
from core.provider.model_sources import models_dev_client
from core.provider.openai_compatible import proxy_url

from .model_clients import ChatGPTLLMClient
from .oauth import RESOURCE, ChatGPTLoginHandler, access_token, delete_credentials
from .request_options import model_headers


class ChatGPTProvider(BaseProvider):
    models = {ModelType.LLM: ChatGPTLLMClient}

    @classmethod
    async def get_login_ui(cls) -> dict:
        path = Path(__file__).with_name("login_ui.json")
        return json.loads(await asyncio.to_thread(path.read_text, encoding="utf-8"))

    @classmethod
    def create_oauth_login_handler(cls, config: dict) -> ChatGPTLoginHandler:
        return ChatGPTLoginHandler(config)

    @classmethod
    async def on_delete(cls, config: dict) -> None:
        await delete_credentials(config)

    async def get_model_list(self, model_type: ModelType) -> list[RemoteModelInfo]:
        if model_type not in self.models:
            return []
        token = await access_token(self.provider_config)
        async with httpx.AsyncClient(
            timeout=15,
            proxy=proxy_url(self.provider_config),
            headers=model_headers(self.provider_config),
        ) as client:
            response = await client.get(
                f"{RESOURCE}/models", headers={"Authorization": f"Bearer {token}"}
            )
            response.raise_for_status()
            models = [
                RemoteModelInfo(
                    id=item["slug"],
                    name=item.get("display_name"),
                    model_type=model_type,
                )
                for item in response.json()["models"]
                if item.get("visibility") == "list" and item.get("slug")
            ]
        return await models_dev_client.enrich_models(
            models, base_url=RESOURCE, provider_id="openai"
        )
