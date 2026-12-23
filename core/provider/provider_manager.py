from __future__ import annotations

import asyncio
import copy
import importlib.util
import inspect
import json
import os
import time
import uuid
from contextlib import aclosing, contextmanager
from functools import cached_property, wraps
from pathlib import Path
from typing import TYPE_CHECKING

from core.agent.message import OpenAIMessage
from core.config import KiraConfig, config_loader
from core.config.config_field import BaseConfigField, build_fields
from core.db.service import DatabaseService
from core.logging_manager import get_logger
from core.utils.media_refs import resolve_media_references
from core.utils.path_utils import resolve_manifest_icon_path

if TYPE_CHECKING:
    from core.chat.session import Session

from .llm_model import LLMRequest
from .model_identity import (
    DEFAULT_MODEL_TYPES,
    MODEL_CONFIG_VERSION,
    generate_model_id,
    resolve_model_entry,
    validate_model_names,
)
from .model_info import ModelInfo, ModelMetadata, ModelType, RemoteModelInfo
from .model_migration import migrate_model_config_file, migrate_provider_models
from .model_sources import models_dev_client
from .provider import (
    BaseModelClient,
    BaseProvider,
    DecisionModelClient,
    EmbeddingModelClient,
    ImageModelClient,
    LLMModelClient,
    ProviderAPIError,
    ProviderInfo,
    RerankModelClient,
    STTModelClient,
    TTSModelClient,
    VideoModelClient,
)

logger = get_logger("provider_manager", "cyan")


class ProviderManager:
    """管理所有 Provider"""

    _instance = None
    _providers: dict[str, BaseProvider] = {}  # Provider instances
    _provider_configs: dict[str, dict]

    # Registry data
    _registry: dict[str, type[BaseProvider]] = {}  # Provider classes
    _manifests: dict[str, dict] = {}
    _manifest_dirs: dict[str, Path] = {}
    _schemas: dict[str, dict] = {}

    def __new__(cls, db: DatabaseService, kira_config: KiraConfig):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self, db: DatabaseService, kira_config: KiraConfig):
        if not hasattr(self, "_initialized"):
            self._initialized = True
            self._providers = {}

            # Load providers from src directory using Registry logic
            src_dir = os.path.join(os.path.dirname(__file__), "src")
            self.scan_providers(src_dir)

            self.db = db
            self.kira_config = kira_config

            self.providers_config = kira_config.get("providers", {})
            self._load_providers()

    @classmethod
    def get_provider_class(cls, name: str) -> type | None:
        return cls._registry.get(name)

    @classmethod
    def get_provider_types(cls) -> list[str]:
        return list(cls._registry.keys())

    @classmethod
    def get_schema(cls, name: str) -> dict:
        schema = cls._schemas.get(name, {})
        return copy.deepcopy(schema) if schema else {}

    @classmethod
    def get_manifest(cls, name: str) -> dict:
        manifest = cls._manifests.get(name, {})
        return copy.deepcopy(manifest) if manifest else {}

    @classmethod
    def get_icon_path(cls, name: str, dark: bool = False) -> Path | None:
        manifest_dir = cls._manifest_dirs.get(name)
        manifest = cls._manifests.get(name, {})
        if not manifest_dir:
            return None
        return resolve_manifest_icon_path(
            manifest_dir,
            manifest.get("icon-dark" if dark else "icon"),
        )

    @classmethod
    def register_provider_type(
        cls,
        provider_format: str,
        provider_cls: type[BaseProvider],
        manifest: dict,
        manifest_dir: Path,
        schema: dict | None = None,
    ) -> None:
        """Register a Provider type supplied by a plugin."""
        if not isinstance(provider_format, str) or not provider_format.strip():
            raise ValueError("Provider format must be a non-empty string")
        if not inspect.isclass(provider_cls) or not issubclass(
            provider_cls, BaseProvider
        ):
            raise TypeError("Provider class must inherit from BaseProvider")
        if not isinstance(manifest, dict) or (
            schema is not None and not isinstance(schema, dict)
        ):
            raise TypeError("Provider manifest and schema must be dictionaries")
        provider_format = provider_format.strip()
        existing = cls._registry.get(provider_format)
        if existing is not None and existing is not provider_cls:
            raise ValueError(
                f"Provider format '{provider_format}' is already registered"
            )
        cls._registry[provider_format] = provider_cls
        cls._manifests[provider_format] = manifest.copy()
        cls._manifest_dirs[provider_format] = Path(manifest_dir)
        cls._schemas[provider_format] = copy.deepcopy(schema) if schema else {}

    @classmethod
    def unregister_provider_type(
        cls, provider_format: str, provider_cls: type[BaseProvider]
    ) -> bool:
        """Remove a plugin Provider type without affecting another owner."""
        if cls._registry.get(provider_format) is not provider_cls:
            return False
        cls._registry.pop(provider_format, None)
        cls._manifests.pop(provider_format, None)
        cls._manifest_dirs.pop(provider_format, None)
        cls._schemas.pop(provider_format, None)
        return True

    async def delete_provider(self, provider_id: str) -> bool:
        configs = self.kira_config.get("providers", {})
        config = configs.pop(provider_id, None)
        if config is None and provider_id not in self._providers:
            return False
        self._providers.pop(provider_id, None)
        self.reload_model_clients(provider_id, remove=True)
        if config is not None:
            await self.kira_config.save_config_async()
        await self.wait_for_client_cleanup()
        if config is None:
            return True

        provider_cls = self.get_provider_class(config.get("format"))
        if provider_cls:
            try:
                await provider_cls.on_delete(config.get("provider_config") or {})
            except Exception:
                logger.exception("Failed to clean up deleted provider %s", provider_id)
        return True

    def remove_provider_instances_by_format(self, provider_format: str) -> int:
        """Remove runtime instances while preserving their stored configuration."""
        removed = 0
        configs = self.kira_config.get("providers", {}) or {}
        for provider_id in list(configs):
            if (
                isinstance(configs.get(provider_id), dict)
                and configs[provider_id].get("format") == provider_format
            ):
                removed += int(self._providers.pop(provider_id, None) is not None)
                self.reload_model_clients(provider_id, remove=True)
        return removed

    @cached_property
    def _model_clients(self) -> dict[tuple[str, ModelType, str], BaseModelClient]:
        return {}

    @cached_property
    def _closing_clients(self) -> set[asyncio.Task]:
        return set()

    def reload_model_clients(self, provider_id: str, *, remove: bool = False):
        """Publish new settings synchronously and serialize shutdown with first use."""
        provider = self.get_provider(provider_id)
        for key, client in list(self._model_clients.items()):
            if key[0] != provider_id:
                continue
            info = None if remove else self.get_model_info(provider_id, key[2], key[1])
            if info is None or (
                provider and provider.models.get(key[1]) is not type(client)
            ):
                del self._model_clients[key]
            else:
                changed = client.reload(copy.deepcopy(info))
                if provider and not changed:
                    continue
            if not client._initialized and not client._lifecycle_lock.locked():
                continue
            if client._closing and not client._closing.done():
                continue
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                asyncio.run(self._close_client(client))
            else:
                task = loop.create_task(self._close_client(client))
                client._closing = task
                self._closing_clients.add(task)
                task.add_done_callback(self._closing_clients.discard)

    async def _close_client(self, client: BaseModelClient):
        async with client._lifecycle_lock:
            if not client._initialized:
                return
            client._initialized = False
            try:
                await client.terminate()
            except Exception:
                logger.exception(
                    "Failed to release model client %s", client.model.model_id
                )

    async def wait_for_client_cleanup(self):
        if self._closing_clients:
            await asyncio.gather(*map(asyncio.shield, self._closing_clients))

    async def terminate(self):
        self._providers.clear()
        for provider_id in {key[0] for key in self._model_clients}:
            self.reload_model_clients(provider_id, remove=True)
        await self.wait_for_client_cleanup()

    def get_model_client(
        self,
        provider_id: str,
        model_id: str,
        model_type: ModelType | str | None = None,
    ) -> BaseModelClient | None:
        provider = self._require_provider_available(provider_id)
        model_info = self.get_model_info(provider_id, model_id, model_type)
        if not model_info:
            return
        model_type_enum = model_info.model_type

        if model_type_enum not in provider.models:
            raise ValueError(f"Unsupported model type {model_type_enum.value}")

        model_cls = provider.models[model_type_enum]
        key = provider_id, model_type_enum, model_info.model_id
        if key in self._model_clients:
            return self._model_clients[key]
        model_client = model_cls(copy.deepcopy(model_info))
        # Recheck at invocation time for clients retained by plugins or agent loops.
        for name, method in inspect.getmembers(model_client, callable):
            if (
                name not in {"initialize", "terminate", "reload"}
                and not name.startswith("_")
                and (
                    inspect.iscoroutinefunction(method)
                    or inspect.isasyncgenfunction(method)
                )
            ):
                setattr(
                    model_client,
                    name,
                    self._guard_model_call(key, model_client, method, name),
                )
        self._model_clients[key] = model_client
        return model_client

    def _require_provider_available(self, provider_id: str) -> BaseProvider:
        config = self.kira_config.get("providers", {}).get(provider_id, {})
        if config.get("status", "active") != "active":
            raise ProviderAPIError(f"Provider {provider_id} is disabled")
        provider = self.get_provider(provider_id)
        if provider is None:
            raise ValueError(f"Provider {provider_id} is not available")
        return provider

    def _guard_model_call(self, key, client: BaseModelClient, method, name: str):
        async def prepare_call(args, kwargs):
            if isinstance(client, LLMModelClient) and name in {"chat", "chat_stream"}:
                request = args[0] if args else kwargs.get("request")
                if isinstance(request, LLMRequest):
                    # Keep persistent references in the caller's request and history.
                    prepared = copy.copy(request)
                    prepared.messages = [
                        OpenAIMessage(**message)
                        for message in await resolve_media_references(request.messages)
                    ]
                    if args:
                        args = (prepared, *args[1:])
                    else:
                        kwargs = {**kwargs, "request": prepared}
            while True:
                async with client._lifecycle_lock:
                    if self._model_clients.get(key) is not client:
                        raise ProviderAPIError("Model client is no longer available")
                    self._require_provider_available(key[0])
                    closing = client._closing
                    if not closing or closing.done():
                        if client._initialized:
                            break
                        try:
                            await client.initialize()
                        except BaseException:
                            try:
                                await client.terminate()
                            except Exception:
                                logger.exception(
                                    "Failed to clean up incomplete client initialization"
                                )
                            raise
                        client._initialized = True
                        # Availability may have changed while initialization was pending.
                        continue
                await asyncio.shield(closing)
            return args, kwargs

        if inspect.isasyncgenfunction(method):

            @wraps(method)
            async def guarded_stream(*args, **kwargs):
                args, kwargs = await prepare_call(args, kwargs)
                async with aclosing(method(*args, **kwargs)) as stream:
                    async for chunk in stream:
                        yield chunk

            return guarded_stream

        @wraps(method)
        async def guarded_call(*args, **kwargs):
            args, kwargs = await prepare_call(args, kwargs)
            return await method(*args, **kwargs)

        return guarded_call

    def get_llm(self, reference: str) -> LLMModelClient:
        """Resolve a configured LLM reference to an available client."""
        if not isinstance(reference, str):
            raise ValueError("Invalid LLM model reference")
        provider_id, separator, model_id = reference.partition(":")
        if not separator or not provider_id or not model_id:
            raise ValueError("Invalid LLM model reference")
        model_client = self.get_model_client(provider_id, model_id, ModelType.LLM)
        if not isinstance(model_client, LLMModelClient):
            raise ValueError(f"LLM model unavailable: {reference}")
        return model_client

    def get_default_llm(self, session: Session | None = None) -> LLMModelClient:
        """Use the stored session's LLM, falling back to the global default if unavailable."""
        if session is not None:
            reference = session.data.get("llm_model")
            if reference is not None:
                try:
                    return self.get_llm(reference)
                except (ValueError, ProviderAPIError) as exc:
                    logger.warning(
                        "Session %s LLM %s is unavailable; using the global default: %s",
                        session.sid,
                        reference,
                        exc,
                    )
        model_info = self.get_default_model_info("default_llm")
        model_client = self.get_model_client(
            model_info.provider_id, model_info.model_id, model_info.model_type
        )
        if not isinstance(model_client, LLMModelClient):
            raise TypeError(
                f"Expected LLMModelClient, got {type(model_client).__name__}"
            )
        return model_client

    def get_default_fast_llm(self) -> LLMModelClient:
        model_info = self.get_default_model_info("default_fast_llm")
        model_client = self.get_model_client(
            model_info.provider_id, model_info.model_id, model_info.model_type
        )
        if not isinstance(model_client, LLMModelClient):
            raise TypeError(
                f"Expected LLMModelClient, got {type(model_client).__name__}"
            )
        return model_client

    def get_default_vlm(self) -> LLMModelClient:
        model_info = self.get_default_model_info("default_vlm")
        model_client = self.get_model_client(
            model_info.provider_id, model_info.model_id, model_info.model_type
        )
        if not isinstance(model_client, LLMModelClient):
            raise TypeError(
                f"Expected LLMModelClient, got {type(model_client).__name__}"
            )
        return model_client

    def get_default_tts(self) -> TTSModelClient:
        model_info = self.get_default_model_info("default_tts")
        model_client = self.get_model_client(
            model_info.provider_id, model_info.model_id, model_info.model_type
        )
        if not isinstance(model_client, TTSModelClient):
            raise TypeError(
                f"Expected TTSModelClient, got {type(model_client).__name__}"
            )
        return model_client

    def get_default_stt(self) -> STTModelClient:
        try:
            model_info = self.get_default_model_info("default_stt")
        except ValueError:
            logger.error(
                "default_stt not configured, please configure it in Configuration"
            )
            raise
        model_client = self.get_model_client(
            model_info.provider_id, model_info.model_id, model_info.model_type
        )
        if not isinstance(model_client, STTModelClient):
            raise TypeError(
                f"Expected STTModelClient, got {type(model_client).__name__}"
            )
        return model_client

    def get_default_image(self) -> ImageModelClient:
        model_info = self.get_default_model_info("default_image")
        model_client = self.get_model_client(
            model_info.provider_id, model_info.model_id, model_info.model_type
        )
        if not isinstance(model_client, ImageModelClient):
            raise TypeError(
                f"Expected ImageModelClient, got {type(model_client).__name__}"
            )
        return model_client

    def get_default_video(self) -> VideoModelClient:
        model_info = self.get_default_model_info("default_video")
        model_client = self.get_model_client(
            model_info.provider_id, model_info.model_id, model_info.model_type
        )
        if not isinstance(model_client, VideoModelClient):
            raise TypeError(
                f"Expected VideoModelClient, got {type(model_client).__name__}"
            )
        return model_client

    def get_default_embedding(self) -> EmbeddingModelClient:
        model_info = self.get_default_model_info("default_embedding")
        model_client = self.get_model_client(
            model_info.provider_id, model_info.model_id, model_info.model_type
        )
        if not isinstance(model_client, EmbeddingModelClient):
            raise TypeError(
                f"Expected EmbeddingModelClient, got {type(model_client).__name__}"
            )
        return model_client

    def get_default_rerank(self) -> RerankModelClient:
        model_info = self.get_default_model_info("default_rerank")
        model_client = self.get_model_client(
            model_info.provider_id, model_info.model_id, model_info.model_type
        )
        if not isinstance(model_client, RerankModelClient):
            raise TypeError(
                f"Expected RerankModelClient, got {type(model_client).__name__}"
            )
        return model_client

    def get_default_decision(self) -> DecisionModelClient:
        model_info = self.get_default_model_info("default_decision")
        model_client = self.get_model_client(
            model_info.provider_id, model_info.model_id, model_info.model_type
        )
        if not isinstance(model_client, DecisionModelClient):
            raise TypeError(
                f"Expected DecisionModelClient, got {type(model_client).__name__}"
            )
        return model_client

    def get_default_model_info(self, model_key: str):
        reference = self.kira_config.get_config(f"models.{model_key}")
        if not reference or ":" not in reference:
            raise ValueError(f"{model_key} not set")
        provider_id, model_id = reference.split(":", 1)
        info = self.get_model_info(
            provider_id, model_id, DEFAULT_MODEL_TYPES[model_key]
        )
        if info is None:
            raise ValueError(f"{model_key} model not found")
        return info

    def get_provider_info(self, provider_id: str) -> ProviderInfo | None:
        providers_config = self.kira_config.get("providers", {})
        config = providers_config.get(provider_id)
        if not config:
            return None
        provider_config = config.get("provider_config", {}) or {}
        provider_type = config.get("format", "unknown")
        provider_name = config.get("name", provider_id)
        return ProviderInfo(
            provider_name=provider_name,
            provider_id=provider_id,
            provider_type=provider_type,
            provider_config=provider_config,
        )

    def get_provider_infos(self) -> list[ProviderInfo]:
        """Return configured providers, including inactive and unloaded ones."""
        return [
            info
            for provider_id in self.kira_config.get("providers") or {}
            if (info := self.get_provider_info(provider_id)) is not None
        ]

    def register_provider(self, name: str, provider_name: str):
        """
        Register a provider instance
        :param name: name of the provider instance, e.g. openai-official, nvidia
        :param provider_name: which provider to load from, e.g. OpenAI
        :return:
        """
        if provider_name in self._registry:
            provider_id = uuid.uuid4().hex[:8]
            provider_config = self.generate_provider_config(
                provider_name, provider_id, name=name
            )
            if provider_config is None:
                return False
            self.set_provider(provider_id, provider_config)
            return provider_id in self._providers
        else:
            return False

    async def update_provider_config(self, provider: BaseProvider, patch: dict) -> None:
        provider_id = provider.provider_id

        if self.get_provider(provider_id) is not provider:
            raise ProviderAPIError("Provider is no longer active")

        def publish(config: dict) -> None:
            provider.provider_config = config
            self.reload_model_clients(provider_id)

        await self.kira_config.update_config(
            ("providers", provider_id, "provider_config"),
            patch,
            on_update=publish,
        )

    def _save_provider_models(self, provider_id: str, provider_config: dict):
        """Persist model changes without replacing the provider instance."""
        original = self.kira_config["providers"][provider_id]
        self.kira_config["providers"][provider_id] = provider_config
        try:
            self.kira_config.save_config(raise_on_error=True)
        except Exception:
            self.kira_config["providers"][provider_id] = original
            raise
        self.reload_model_clients(provider_id)

    def _model_defaults(self, provider_config: dict, model_type: str) -> dict:
        fields = (self.get_schema(provider_config.get("format")) or {}).get(
            "model_config", {}
        )
        return {
            field.key: copy.deepcopy(field.default)
            for field in fields.get(model_type, [])
            if isinstance(field, BaseConfigField)
        }

    def register_model(
        self,
        provider_id: str,
        model_type: str,
        model_name: str,
        config: dict | None = None,
        metadata: ModelMetadata | None = None,
    ):
        """Register an upstream model under a generated, immutable internal ID."""
        ModelType(model_type)
        model_name = model_name.strip()
        if not model_name:
            raise ValueError("model_name must not be empty")
        original = self.kira_config.get("providers", {}).get(provider_id)
        if not original:
            return None
        provider = copy.deepcopy(original)
        migrate_provider_models(provider)
        model_id = generate_model_id(provider)
        model_config = self._model_defaults(provider, model_type)
        model_config.update(config or {})
        models = provider["model_config"].setdefault(model_type, {})
        entry = {"model_name": model_name, "config": model_config}
        if metadata and (data := metadata.to_dict()):
            entry["metadata"] = data
        models[model_id] = entry
        validate_model_names(models)
        self._save_provider_models(provider_id, provider)
        return model_id

    def get_models(self, provider_id: str) -> dict:
        """Return model entries keyed by internal ID, with API names and parameters."""
        models = {}
        for info in self.get_model_infos(provider_id):
            entry = {"model_name": info.model_name, "config": info.model_config}
            if data := info.metadata.to_dict():
                entry["metadata"] = data
            models.setdefault(info.model_type.value, {})[info.model_id] = entry
        return models

    def _build_model_info(
        self, provider_id: str, provider: dict, kind: str, model_id: str, entry: dict
    ):
        modern = provider.get("model_config_version") == MODEL_CONFIG_VERSION
        return ModelInfo(
            model_type=ModelType(kind),
            model_id=model_id,
            model_name=entry["model_name"] if modern else model_id,
            provider_id=provider_id,
            provider_name=provider.get("name", provider_id),
            provider_config=provider.get("provider_config") or {},
            model_config=(entry.get("config") or {}) if modern else entry,
            metadata=ModelMetadata.from_dict(entry["metadata"])
            if modern and entry.get("metadata")
            else ModelMetadata(),
        )

    def get_model_info(
        self,
        provider_id: str,
        model_id: str,
        model_type: ModelType | str | None = None,
    ) -> ModelInfo | None:
        provider = self.kira_config.get("providers", {}).get(provider_id) or {}
        if isinstance(model_type, str):
            model_type = ModelType(model_type)
        resolved = resolve_model_entry(provider, model_id, model_type)
        if resolved:
            kind, internal_id, entry = resolved
            return self._build_model_info(
                provider_id, provider, kind, internal_id, entry
            )
        return None

    def get_model_infos(self, provider_id: str) -> list[ModelInfo]:
        provider = self.kira_config.get("providers", {}).get(provider_id) or {}
        return [
            self._build_model_info(provider_id, provider, kind, model_id, entry)
            for kind, models in (provider.get("model_config") or {}).items()
            if isinstance(models, dict)
            for model_id, entry in models.items()
            if isinstance(entry, dict)
        ]

    def update_model(
        self,
        provider_id: str,
        model_type: str,
        model_id: str,
        config: dict | None = None,
        model_name: str | None = None,
        metadata: ModelMetadata | None = None,
    ) -> bool:
        ModelType(model_type)
        original = self.kira_config.get("providers", {}).get(provider_id)
        if not original:
            return False
        provider = copy.deepcopy(original)
        migrate_provider_models(provider)
        resolved = resolve_model_entry(provider, model_id, model_type)
        if not resolved:
            return False
        entry = resolved[2]
        if model_name is not None:
            model_name = model_name.strip()
            if not model_name:
                raise ValueError("model_name must not be empty")
            if model_name != entry["model_name"]:
                entry.pop("metadata", None)
                entry["model_name"] = model_name
        if config is not None:
            entry["config"] = copy.deepcopy(config)
        if metadata is not None:
            if data := metadata.to_dict():
                entry["metadata"] = data
            else:
                entry.pop("metadata", None)
        validate_model_names(provider["model_config"][model_type])
        self._save_provider_models(provider_id, provider)
        return True

    def delete_model(self, provider_id: str, model_type: str, model_id: str) -> bool:
        ModelType(model_type)
        original = self.kira_config.get("providers", {}).get(provider_id)
        if not original:
            return False
        provider = copy.deepcopy(original)
        migrate_provider_models(provider)
        resolved = resolve_model_entry(provider, model_id, model_type)
        if not resolved:
            return False
        del provider["model_config"][model_type][resolved[1]]
        self._save_provider_models(provider_id, provider)
        return True

    def sync_models(
        self,
        provider_id: str,
        model_type: str,
        add_models: list[RemoteModelInfo],
        delete_ids: list[str],
        config: dict | None = None,
    ) -> dict:
        """Sync upstream names while preserving IDs and configs of retained entries."""
        ModelType(model_type)
        original = self.kira_config.get("providers", {}).get(provider_id)
        if not original:
            return {"added": 0, "removed": 0, "errors": ["Provider not found"]}
        provider = copy.deepcopy(original)
        migrate_provider_models(provider)
        models = provider["model_config"].setdefault(model_type, {})
        additions = {model.id.strip(): model.metadata for model in add_models}
        names_to_delete = {name.strip() for name in delete_ids}
        if "" in additions or additions.keys() & names_to_delete:
            raise ValueError("Invalid model sync selection")
        added = removed = 0
        for name, metadata in additions.items():
            if any(entry["model_name"] == name for entry in models.values()):
                continue
            model_config = self._model_defaults(provider, model_type)
            model_config.update(config or {})
            entry = {"model_name": name, "config": model_config}
            if data := metadata.to_dict():
                entry["metadata"] = data
            models[generate_model_id(provider)] = entry
            added += 1
        for model_id, entry in list(models.items()):
            if entry["model_name"] in names_to_delete:
                del models[model_id]
                removed += 1
        if added or removed:
            self._save_provider_models(provider_id, provider)
        return {"added": added, "removed": removed, "errors": []}

    async def health_check(
        self, provider_id: str, model_type: str, model_id: str
    ) -> dict:
        """
        Test model availability by sending a simple prompt.
        :return: {"success": bool, "latency": int (ms), "error": str | None}
        """
        try:
            model_client = self.get_model_client(provider_id, model_id, model_type)
        except Exception as e:
            return {"success": False, "latency": None, "error": str(e)}
        if not model_client:
            return {
                "success": False,
                "latency": None,
                "error": "Model client not found",
            }

        try:
            start = time.time()

            await model_client.health_check()

            latency = round((time.time() - start) * 1000)
            return {"success": True, "latency": latency, "error": None}
        except Exception as e:
            return {"success": False, "latency": None, "error": str(e)}

    @classmethod
    def scan_providers(cls, src_dir: str):
        """
        Scan subdirectories in src_dir for manifest.json and provider.py
        """
        if not os.path.exists(src_dir):
            logger.error(f"Provider source directory not found: {src_dir}")
            return

        for entry in os.listdir(src_dir):
            provider_dir = os.path.join(src_dir, entry)
            if not os.path.isdir(provider_dir):
                continue

            manifest_path = os.path.join(provider_dir, "manifest.json")
            if not os.path.exists(manifest_path):
                continue

            try:
                with open(manifest_path, encoding="utf-8") as f:
                    manifest = json.load(f)

                provider_name = manifest.get("name")
                if not provider_name:
                    logger.warning(f"Manifest in {provider_dir} missing 'name'")
                    continue

                # Load schema if exists
                schema_path = os.path.join(provider_dir, "schema.json")
                schema: dict = {}
                if os.path.exists(schema_path):
                    try:
                        with open(schema_path, encoding="utf-8") as f:
                            raw_schema = json.load(f)
                        if isinstance(raw_schema, dict):
                            provider_fields: list[BaseConfigField] = []
                            model_fields: dict[str, list[BaseConfigField]] = {}
                            provider_config_schema = (
                                raw_schema.get("provider_config") or {}
                            )
                            if isinstance(provider_config_schema, dict):
                                provider_fields = build_fields(provider_config_schema)
                            model_config_schema = raw_schema.get("model_config") or {}
                            if isinstance(model_config_schema, dict):
                                for (
                                    model_type,
                                    fields_schema,
                                ) in model_config_schema.items():
                                    if isinstance(fields_schema, dict):
                                        model_fields[model_type] = build_fields(
                                            fields_schema
                                        )
                            schema = {
                                "provider_config": provider_fields,
                                "model_config": model_fields,
                            }
                    except Exception as e:
                        logger.warning(
                            f"Failed to load schema for {provider_name}: {e}"
                        )

                provider_script = None
                module_name = None
                candidate_files = [
                    (
                        os.path.join(provider_dir, f"{entry}.py"),
                        f"core.provider.src.{entry}.{entry}",
                    ),
                    (
                        os.path.join(provider_dir, "provider.py"),
                        f"core.provider.src.{entry}.provider",
                    ),
                    (
                        os.path.join(provider_dir, "__init__.py"),
                        f"core.provider.src.{entry}",
                    ),
                ]
                for script_path, candidate_module in candidate_files:
                    if os.path.exists(script_path):
                        provider_script = script_path
                        module_name = candidate_module
                        break
                if not provider_script or not module_name:
                    logger.warning(
                        f"No {entry}.py, provider.py or __init__.py found in {provider_dir}"
                    )
                    continue

                # Import the module
                spec = importlib.util.spec_from_file_location(
                    module_name, provider_script
                )
                if spec and spec.loader:
                    module = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(module)

                    # Find the provider class
                    found = False
                    for _attr_name, attr_value in inspect.getmembers(module):
                        if (
                            inspect.isclass(attr_value)
                            and issubclass(attr_value, BaseProvider)
                            and attr_value is not BaseProvider
                        ):
                            # Register it using the manifest name
                            key = provider_name
                            cls._registry[key] = attr_value
                            cls._manifests[key] = manifest
                            cls._manifest_dirs[key] = Path(provider_dir)
                            cls._schemas[key] = schema
                            logger.info(f"Registered provider: {provider_name}")
                            found = True
                            break

                    if not found:
                        logger.warning(
                            f"No class inheriting from BaseProvider found in {provider_dir}"
                        )

            except Exception as e:
                logger.error(f"Error loading provider from {provider_dir}: {e}")

    @staticmethod
    def _deep_fill_defaults(target: dict, defaults: dict) -> bool:
        """
        Recursively fill *target* dict with missing keys from *defaults*.
        If both sides have a dict value for the same key, recurse into it.
        Returns True if any changes were made.
        """
        changed = False
        for key, default_value in defaults.items():
            if key not in target:
                if isinstance(default_value, (dict, list)):
                    target[key] = copy.deepcopy(default_value)
                else:
                    target[key] = default_value
                changed = True
            elif isinstance(default_value, dict) and isinstance(target[key], dict):
                if ProviderManager._deep_fill_defaults(target[key], default_value):
                    changed = True
        return changed

    def _backfill_provider_config(
        self, provider_id: str, provider_config: dict
    ) -> bool:
        """
        Compare provider config and model configs against the schema,
        fill in any missing keys (including nested dict keys) with their
        default values.  Returns True if any changes were made.
        """
        changed = False
        provider_format = provider_config.get("format")
        if not provider_format:
            return False

        schema = self.get_schema(provider_format)
        if not schema:
            return False

        # 1. Backfill provider_config
        provider_fields = schema.get("provider_config") or []
        provider_config_value = provider_config.get("provider_config")
        if not isinstance(provider_config_value, dict):
            provider_config["provider_config"] = {}
        instance_config = provider_config["provider_config"]
        for field in provider_fields:
            if isinstance(field, BaseConfigField):
                if field.key not in instance_config:
                    if isinstance(field.default, (dict, list)):
                        instance_config[field.key] = copy.deepcopy(field.default)
                    else:
                        instance_config[field.key] = field.default
                    changed = True
                elif isinstance(field.default, dict) and isinstance(
                    instance_config.get(field.key), dict
                ):
                    if self._deep_fill_defaults(
                        instance_config[field.key], field.default
                    ):
                        changed = True

        # 2. Backfill model configs
        model_fields_root = schema.get("model_config") or {}
        model_config_root = provider_config.get("model_config") or {}
        for model_type, type_fields in model_fields_root.items():
            if not isinstance(type_fields, list):
                continue
            type_models = model_config_root.get(model_type)
            if not isinstance(type_models, dict):
                continue
            for model_entry in type_models.values():
                if not isinstance(model_entry, dict):
                    continue
                model_cfg = (
                    model_entry.get("config")
                    if provider_config.get("model_config_version")
                    == MODEL_CONFIG_VERSION
                    else model_entry
                )
                if not isinstance(model_cfg, dict):
                    continue
                for field in type_fields:
                    if not isinstance(field, BaseConfigField):
                        continue
                    if field.key not in model_cfg:
                        if isinstance(field.default, (dict, list)):
                            model_cfg[field.key] = copy.deepcopy(field.default)
                        else:
                            model_cfg[field.key] = field.default
                        changed = True
                    elif isinstance(field.default, dict) and isinstance(
                        model_cfg.get(field.key), dict
                    ):
                        if self._deep_fill_defaults(
                            model_cfg[field.key], field.default
                        ):
                            changed = True

        return changed

    def _load_providers(self):
        """从配置加载所有 providers，同时补充 schema 中新增的配置项"""
        migrate_model_config_file(self.kira_config, config_loader.CONFIG_PATH)
        self.providers_config = self.kira_config.get("providers", {})
        providers_config = self.providers_config
        need_save = False
        for provider_id, provider in providers_config.items():
            if self._backfill_provider_config(provider_id, provider):
                need_save = True
            self.set_provider(provider_id, provider)
        if need_save:
            self.kira_config.save_config()

    def _build_provider_config(self, provider_format: str, provider_id: str):
        schema = self.get_schema(provider_format)
        if not schema:
            logger.error(f"No schema found for provider format: {provider_format}")
            return

        provider_fields = schema.get("provider_config") or []
        generated_config = {
            "format": provider_format,
            "status": "active",
            "model_config_version": MODEL_CONFIG_VERSION,
            "name": provider_id,
            "provider_config": {},
            "model_config": {
                # model_type: { internal_id: { model_name, config } }
            },
        }

        for field in provider_fields:
            if isinstance(field, BaseConfigField):
                generated_config["provider_config"][field.key] = field.default

        return generated_config

    @contextmanager
    def _pending_provider_config(self, provider_id: str, config: dict):
        configs = self.kira_config["providers"]
        original = configs.get(provider_id)
        configs[provider_id] = config
        try:
            yield
        except Exception:
            if configs.get(provider_id) is config:
                if original is None:
                    del configs[provider_id]
                else:
                    configs[provider_id] = original
            raise

    def generate_provider_config(
        self, provider_format: str, provider_id: str, *, name: str | None = None
    ):
        config = self._build_provider_config(provider_format, provider_id)
        if config is None:
            return None
        config["name"] = name or provider_id
        with self._pending_provider_config(provider_id, config):
            self.kira_config.save_config(raise_on_error=True)
        return config

    async def _save_provider(self, provider_id: str, config: dict) -> None:
        with self._pending_provider_config(provider_id, config):
            await self.kira_config.save_config_async()
        configs = self.kira_config["providers"]
        if configs.get(provider_id) is config:
            self.set_provider(provider_id, config)
        await self.wait_for_client_cleanup()

    async def create_provider(
        self, provider_format: str, name: str, settings: dict | None, status: str
    ) -> str | None:
        provider_id = uuid.uuid4().hex[:12]
        config = self._build_provider_config(provider_format, provider_id)
        if config is None:
            return None
        config["name"] = name or provider_id
        config["status"] = status
        config["provider_config"].update(settings or {})
        await self._save_provider(provider_id, config)
        return provider_id

    @cached_property
    def _edit_lock(self) -> asyncio.Lock:
        return asyncio.Lock()

    async def update_provider(
        self,
        provider_id: str,
        *,
        name: str | None = None,
        settings: dict | None = None,
        status: str | None = None,
    ) -> bool:
        """User edits replace the instance only after a successful save."""
        async with self._edit_lock:
            original = self.kira_config["providers"].get(provider_id)
            if original is None:
                return False
            config = copy.deepcopy(original)
            if settings:
                config["provider_config"].update(settings)
            if name:
                config["name"] = name
            if status is not None:
                config["status"] = status
            await self._save_provider(provider_id, config)
        return True

    def set_provider(self, provider_id: str, provider: dict):
        if provider.get("status", "active") != "active":
            self._providers.pop(provider_id, None)
            self.reload_model_clients(provider_id)
            return
        provider.get("type")
        provider_format = provider.get("format")
        provider_name = provider.get("name", provider_id)

        provider_inst = None

        # Try registry first
        provider_cls = self.get_provider_class(provider_format)
        if provider_cls:
            try:
                provider_inst = provider_cls(
                    provider_id,
                    provider_name,
                    provider.get("provider_config", {}) or {},
                )
                logger.info(f"Loaded provider {provider_name} ({provider_id})")
            except Exception as e:
                logger.error(
                    f"Failed to instantiate provider {provider_name} ({provider_id}): {e}"
                )

        if provider_inst:
            provider_inst._config_updater = self.update_provider_config
            self._providers[provider_id] = provider_inst
        else:
            self._providers.pop(provider_id, None)
        self.reload_model_clients(provider_id)

    def get_provider(self, provider_id: str) -> BaseProvider | None:
        """获取指定的 provider"""
        config = self.kira_config.get("providers", {}).get(provider_id, {})
        if config.get("status", "active") != "active":
            return None
        return self._providers.get(provider_id)

    def get_all_providers(self) -> dict[str, BaseProvider]:
        """获取所有 providers"""
        return self._providers.copy()

    async def lookup_model_metadata(
        self, provider_id: str, model_type: ModelType, model_name: str
    ) -> ModelMetadata:
        info = self.get_provider_info(provider_id)
        if not info:
            raise ValueError(f"Provider {provider_id} not found")
        if self.get_provider(provider_id):
            try:
                models = await self.fetch_remote_models(provider_id, model_type)
            except Exception:
                logger.warning(
                    "Falling back to models.dev for %s", model_name, exc_info=True
                )
            else:
                for model in models:
                    if (
                        model.id == model_name
                        and model.model_type in (None, model_type)
                        and model.metadata != ModelMetadata()
                    ):
                        return model.metadata

        base_url = info.provider_config.get("base_url")
        (model,) = await models_dev_client.enrich_models(
            [RemoteModelInfo(id=model_name)],
            base_url=base_url,
            provider_id=None if base_url else info.provider_type,
        )
        return (
            model.metadata
            if model.model_type in (None, model_type)
            else ModelMetadata()
        )

    async def fetch_remote_models(
        self, provider_id: str, model_type: ModelType = ModelType.LLM
    ) -> list[RemoteModelInfo]:
        """Delegate model discovery to the configured provider instance."""
        provider = self._require_provider_available(provider_id)
        try:
            return await provider.get_model_list(model_type)
        except Exception as e:
            logger.error(
                f"Failed to fetch remote models for provider {provider_id}: {e}"
            )
            raise
