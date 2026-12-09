from __future__ import annotations

from core.chat import Session
from core.provider import (
    EmbeddingModelClient,
    LLMModelClient,
    ModelType,
    ProviderManager,
)


class ModelClientMixin:
    provider_mgr: ProviderManager

    def get_default_llm_client(self, session: Session | None = None) -> LLMModelClient:
        """Get the session's selected LLM or the global default if unavailable.

        Pass a session loaded from session_mgr; incoming event sessions may
        contain routing information only.
        """
        return self.provider_mgr.get_default_llm(session=session)

    def get_default_fast_llm_client(self) -> LLMModelClient:
        client = self.get_llm_client(llm_type="fast")
        return client

    def get_llm_client(
        self, model_uuid: str | None = None, llm_type: str | None = None
    ) -> LLMModelClient | None:
        """
        Get LLMModelClient object by model uuid
        :param model_uuid: provider_id:model_id
        :param llm_type: default or fast or None
        :return: LLMModelClient
        """
        if llm_type and llm_type == "default":
            client = self.provider_mgr.get_default_llm()
            if isinstance(client, LLMModelClient):
                return client

        if llm_type and llm_type == "fast":
            client = self.provider_mgr.get_default_fast_llm()
            if isinstance(client, LLMModelClient):
                return client
        try:
            parts = model_uuid.split(":")
            provider_id = parts[0]
            model_id = ":".join(parts[1:])
            client = self.provider_mgr.get_model_client(
                provider_id, model_id, ModelType.LLM
            )
        except Exception:
            return
        if isinstance(client, LLMModelClient):
            return client
        return

    def get_default_embedding_client(self) -> EmbeddingModelClient | None:
        client = self.provider_mgr.get_default_embedding()
        if isinstance(client, EmbeddingModelClient):
            return client

    def get_embedding_client(
        self, model_uuid: str, default: bool = False
    ) -> EmbeddingModelClient | None:
        if default:
            client = self.provider_mgr.get_default_embedding()
            if isinstance(client, EmbeddingModelClient):
                return client
            return
        try:
            parts = model_uuid.split(":")
            provider_id = parts[0]
            model_id = ":".join(parts[1:])
            client = self.provider_mgr.get_model_client(
                provider_id, model_id, ModelType.EMBEDDING
            )
        except Exception:
            return
        if isinstance(client, EmbeddingModelClient):
            return client
        return
