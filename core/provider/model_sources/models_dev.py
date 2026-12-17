import asyncio
import json
import time
from collections.abc import Mapping
from dataclasses import dataclass, fields, is_dataclass, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import MappingProxyType
from typing import TypeVar
from urllib.parse import urlsplit

from pydantic import TypeAdapter

from core.logging_manager import get_logger
from core.utils.network import get_file_content
from core.utils.path_utils import get_data_path

from ..model_info import (
    ModelCapabilities,
    ModelLimits,
    ModelMetadata,
    ModelModality,
    ModelPricing,
    ModelStatus,
    ModelType,
    ReasoningEffort,
    ReasoningOptions,
    RemoteModelInfo,
)

logger = get_logger("models_dev", "cyan")

_URL = "https://models.dev/api.json?type=all"
_TYPES = {
    "chat": ModelType.LLM,
    "speech": ModelType.TTS,
    "transcription": ModelType.STT,
    "reranking": ModelType.RERANK,
    "image": ModelType.IMAGE,
    "video": ModelType.VIDEO,
    "embedding": ModelType.EMBEDDING,
    "decision": ModelType.DECISION,
}
_MODALITIES = {item.value: item for item in ModelModality}
_EFFORTS = {item.value: item for item in ReasoningEffort}
_STATUSES = {item.value: item for item in ModelStatus}
_MODEL = TypeAdapter(RemoteModelInfo)


@dataclass(frozen=True, slots=True)
class ModelsDevProvider:
    id: str
    name: str
    api: str | None
    models: Mapping[str, RemoteModelInfo]


_Catalog = dict[str, ModelsDevProvider]
_T = TypeVar(
    "_T",
    RemoteModelInfo,
    ModelMetadata,
    ModelCapabilities,
    ModelLimits,
    ModelPricing,
    ReasoningOptions,
)


def _fill_missing(primary: _T, extra: _T) -> _T:
    updates = {}
    for field in fields(primary):
        value = getattr(primary, field.name)
        fallback = getattr(extra, field.name)
        if fallback is None:
            continue
        if value is None:
            updates[field.name] = fallback
        elif is_dataclass(value):
            updates[field.name] = _fill_missing(value, fallback)
    return replace(primary, **updates)


def _parse_modalities(values: object) -> tuple[ModelModality, ...] | None:
    if values is None:
        return None
    if not isinstance(values, list) or not all(
        isinstance(item, str) for item in values
    ):
        raise ValueError("Invalid models.dev modality list")
    known = tuple(_MODALITIES[item] for item in values if item in _MODALITIES)
    # An unrecognized list does not establish that a capability is unsupported.
    return known if known or not values else None


def _parse_reasoning_options(options: object) -> ReasoningOptions | None:
    if not isinstance(options, list):
        return None
    toggle = efforts = None
    for option in options:
        if not isinstance(option, dict):
            continue
        kind = option.get("type")
        if kind == "toggle":
            toggle = True
        elif kind == "effort":
            values = option.get("values")
            if isinstance(values, list):
                efforts = (
                    tuple(
                        _EFFORTS[v]
                        for v in values
                        if isinstance(v, str) and v in _EFFORTS
                    )
                    or None
                )
    if options and not (toggle or efforts):
        return None
    return ReasoningOptions(toggle=toggle, efforts=efforts)


def _parse_model(raw: dict) -> RemoteModelInfo:
    modalities = raw.get("modalities", {})
    if not isinstance(modalities, dict):
        raise ValueError("Invalid models.dev modalities")
    return _MODEL.validate_python(
        {
            "id": raw["id"],
            "name": raw.get("name"),
            "description": raw.get("description"),
            "model_type": _TYPES.get(raw.get("type")),
            "metadata": {
                **raw,
                "status": _STATUSES.get(raw.get("status")),
                "capabilities": {
                    "reasoning": raw.get("reasoning"),
                    "tool_call": raw.get("tool_call"),
                    "structured_output": raw.get("structured_output"),
                    "temperature": raw.get("temperature"),
                    "attachment": raw.get("attachment"),
                    "input_modalities": _parse_modalities(modalities.get("input")),
                    "output_modalities": _parse_modalities(modalities.get("output")),
                },
                "reasoning_options": _parse_reasoning_options(
                    raw.get("reasoning_options")
                ),
                "limits": raw.get("limit", {}),
                "pricing": raw.get("cost"),
            },
        }
    )


def _parse_catalog(content: bytes) -> _Catalog:
    data = json.loads(content)
    if not isinstance(data, dict) or not data:
        raise ValueError("Invalid models.dev catalog")
    catalog: _Catalog = {}
    for provider_id, provider in data.items():
        if not isinstance(provider, dict) or not isinstance(
            provider.get("models"), dict
        ):
            raise ValueError(f"Invalid models.dev provider: {provider_id}")
        models = {}
        api = provider.get("api")
        catalog[provider_id] = ModelsDevProvider(
            id=provider_id,
            name=provider.get("name") or provider_id,
            api=api if isinstance(api, str) else None,
            models=MappingProxyType(models),
        )
        for key, raw in provider["models"].items():
            if not isinstance(raw, dict) or not key.strip() or raw.get("id") != key:
                raise ValueError(f"Invalid models.dev model: {provider_id}/{key}")
            models[key] = _parse_model(raw)
    return catalog


def _endpoint(url: str | None) -> tuple[str, str, int, str] | None:
    if not url or "{" in url:
        return None
    try:
        parts = urlsplit(url.strip())
        if parts.scheme not in ("http", "https") or not parts.hostname:
            return None
        port = parts.port
    except ValueError:
        return None
    if port is None:
        port = 443 if parts.scheme == "https" else 80
    return parts.scheme, parts.hostname, port, parts.path.rstrip("/")


def _providers_by_url(
    catalog: _Catalog, base_url: str | None
) -> list[ModelsDevProvider]:
    endpoint = _endpoint(base_url)
    if not endpoint:
        return []
    return [p for p in catalog.values() if _endpoint(p.api) == endpoint]


def _candidate_metadata(
    model: RemoteModelInfo,
    candidates: list[RemoteModelInfo],
    *,
    catalog: _Catalog | None,
    known_endpoint: bool,
) -> RemoteModelInfo | None:
    identities = {
        m.metadata.canonical_model_id
        for m in candidates
        if m.metadata.canonical_model_id
    }
    if len(identities) > 1:
        return None

    # Prefer the original model only for global matches, never for a known endpoint.
    preferred = ModelCapabilities()
    context = None
    pricing = None
    efforts = None
    if catalog is not None and identities:
        canonical_id = next(iter(identities))
        provider_id, _, upstream_id = canonical_id.partition("/")
        provider = catalog.get(provider_id)
        original = provider.models.get(upstream_id) if provider else None
        if original and original.metadata.canonical_model_id in (None, canonical_id):
            preferred = original.metadata.capabilities

            # Use upstream reference rates only for an exact, owner-matched proxy model.
            if (
                not known_endpoint
                and model.owned_by == provider_id
                and model.id == upstream_id
                and original.metadata.canonical_model_id == canonical_id
            ):
                pricing = original.metadata.pricing
                limit = original.metadata.limits.context
                if limit and limit > 0:
                    context = limit
                if original.metadata.reasoning_options:
                    efforts = original.metadata.reasoning_options.efforts

    agreed = {}
    for field in fields(ModelCapabilities):
        value = getattr(preferred, field.name)
        if value is not None:
            agreed[field.name] = value
            continue
        values = {
            value
            for candidate in candidates
            if (value := getattr(candidate.metadata.capabilities, field.name))
            is not None
        }
        if len(values) == 1:
            agreed[field.name] = values.pop()
    options = {
        m.metadata.reasoning_options
        for m in candidates
        if m.metadata.reasoning_options is not None
    }
    reasoning_options = (
        options.pop()
        if len(options) == 1 and agreed.get("reasoning") is not False
        else None
    )
    reasoning = model.metadata.capabilities.reasoning
    if reasoning is None:
        reasoning = agreed.get("reasoning")
    if efforts and reasoning is not False and not reasoning_options:
        reasoning_options = ReasoningOptions(efforts=efforts)
    if not agreed and reasoning_options is None and context is None and pricing is None:
        return None
    return RemoteModelInfo(
        id=model.id,
        metadata=ModelMetadata(
            capabilities=ModelCapabilities(**agreed),
            reasoning_options=reasoning_options,
            limits=ModelLimits(context=context),
            pricing=pricing,
        ),
    )


class ModelsDevClient:
    """Share one instance across providers. Only explicit lookups trigger I/O."""

    def __init__(self, *, cache_dir: Path | None = None, ttl_seconds: float = 86400):
        self._cache_dir = cache_dir
        self._ttl = ttl_seconds
        self._lock = asyncio.Lock()
        self._catalog: _Catalog | None = None
        self._expires = 0.0

    @property
    def _path(self) -> Path:
        # The shared client can be imported before the data directory is configured.
        return (self._cache_dir or get_data_path() / "cache") / "models.dev.json"

    def _read_cache(self) -> tuple[_Catalog, float] | None:
        try:
            remaining = self._ttl - max(0, time.time() - self._path.stat().st_mtime)
            return _parse_catalog(self._path.read_bytes()), remaining
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError):
            logger.warning("Cannot read models.dev cache", exc_info=True)
        return None

    def _write_cache(self, content: bytes) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=self._path.parent) as directory:
            temp = Path(directory) / self._path.name
            temp.write_bytes(content)
            temp.replace(self._path)

    async def _load(self) -> _Catalog:
        async with self._lock:
            if self._catalog is not None and time.monotonic() < self._expires:
                return self._catalog
            if self._catalog is None:
                cached = await asyncio.to_thread(self._read_cache)
                if cached is not None:
                    self._catalog, remaining = cached
                    self._expires = time.monotonic() + remaining
                    if remaining > 0:
                        return self._catalog

            try:
                content = await asyncio.wait_for(get_file_content(_URL), timeout=12)
                catalog = await asyncio.to_thread(_parse_catalog, content)
            except Exception:
                if self._catalog is None:
                    raise
                logger.warning(
                    "Cannot refresh models.dev, using stale cache", exc_info=True
                )
                # Avoid a retry for each queued request without resetting the disk TTL.
                self._expires = time.monotonic() + 60
                return self._catalog
            try:
                await asyncio.to_thread(self._write_cache, content)
            except OSError:
                logger.warning("Cannot write models.dev cache", exc_info=True)
            self._catalog = catalog
            self._expires = time.monotonic() + self._ttl
            return catalog

    async def get_provider(self, provider_id: str) -> ModelsDevProvider | None:
        return (await self._load()).get(provider_id)

    async def find_provider_by_url(self, base_url: str) -> ModelsDevProvider | None:
        """A shared endpoint alone does not identify a single provider."""
        providers = _providers_by_url(await self._load(), base_url)
        return providers[0] if len(providers) == 1 else None

    async def get_models(self, provider_id: str) -> list[RemoteModelInfo]:
        """Look up the models.dev provider slug, independent of local instance IDs."""
        provider = await self.get_provider(provider_id)
        return list(provider.models.values()) if provider else []

    async def get_model(
        self, provider_id: str, model_id: str
    ) -> RemoteModelInfo | None:
        provider = await self.get_provider(provider_id)
        return provider.models.get(model_id) if provider else None

    @staticmethod
    def _match_and_merge(
        catalog: _Catalog,
        models: list[RemoteModelInfo],
        provider_id: str | None,
        base_url: str | None,
    ) -> list[RemoteModelInfo]:
        model_ids = {model.id for model in models}
        providers = _providers_by_url(catalog, base_url)
        if not providers and provider_id is not None and provider_id in catalog:
            providers = [catalog[provider_id]]

        matches = {}
        candidates: dict[str, list[RemoteModelInfo]] = {}
        for model_id in model_ids:
            local = [p.models[model_id] for p in providers if model_id in p.models]
            if len(local) == 1:
                matches[model_id] = local[0]
            elif local:
                candidates[model_id] = local

        # Scan the catalog once for the remaining IDs, without a persistent reverse index.
        missing = model_ids - matches.keys() - candidates.keys()
        if missing:
            for provider in catalog.values():
                for model_id in missing & provider.models.keys():
                    candidates.setdefault(model_id, []).append(
                        provider.models[model_id]
                    )

        results = []
        for model in models:
            extra = matches.get(model.id)
            if model.id in candidates:
                extra = _candidate_metadata(
                    model,
                    candidates[model.id],
                    catalog=catalog if model.id in missing else None,
                    known_endpoint=bool(providers),
                )
            results.append(_fill_missing(model, extra) if extra else model)
        return results

    async def enrich_models(
        self,
        models: list[RemoteModelInfo],
        *,
        base_url: str | None = None,
        provider_id: str | None = None,
    ) -> list[RemoteModelInfo]:
        """Fill unknown fields, preserving the provider listing if enrichment fails."""
        if not models:
            return models
        try:
            return await asyncio.to_thread(
                self._match_and_merge, await self._load(), models, provider_id, base_url
            )
        except Exception:
            logger.warning(
                "Could not load models.dev metadata for %s",
                provider_id or "custom endpoint",
                exc_info=True,
            )
            return models


models_dev_client = ModelsDevClient()
