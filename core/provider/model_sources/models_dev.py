import asyncio
import json
import time
from dataclasses import fields, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TypeVar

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
_STATUSES = {item.value: item for item in ModelStatus}
_MODEL = TypeAdapter(RemoteModelInfo)
_Catalog = dict[str, dict[str, RemoteModelInfo]]
_T = TypeVar(
    "_T", RemoteModelInfo, ModelMetadata, ModelCapabilities, ModelLimits, ModelPricing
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
        elif isinstance(
            value, (ModelMetadata, ModelCapabilities, ModelLimits, ModelPricing)
        ):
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
        models = catalog[provider_id] = {}
        for key, raw in provider["models"].items():
            if not isinstance(raw, dict) or not key.strip() or raw.get("id") != key:
                raise ValueError(f"Invalid models.dev model: {provider_id}/{key}")
            models[key] = _parse_model(raw)
    return catalog


class ModelsDevClient:
    """Share one instance across providers. Only explicit lookups trigger I/O."""

    def __init__(self, *, cache_dir: Path | None = None, ttl_seconds: float = 86400):
        self._path = (cache_dir or get_data_path() / "cache") / "models.dev.json"
        self._ttl = ttl_seconds
        self._lock = asyncio.Lock()
        self._catalog: _Catalog | None = None
        self._expires = 0.0

    def _read_cache(self) -> tuple[_Catalog, float] | None:
        try:
            remaining = self._ttl - max(0, time.time() - self._path.stat().st_mtime)
            if remaining > 0:
                return _parse_catalog(self._path.read_bytes()), remaining
        except FileNotFoundError:
            pass
        except (OSError, ValueError):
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
                    return self._catalog

            content = await get_file_content(_URL, timeout=60)
            catalog = await asyncio.to_thread(_parse_catalog, content)
            try:
                await asyncio.to_thread(self._write_cache, content)
            except OSError:
                logger.warning("Cannot write models.dev cache", exc_info=True)
            self._catalog = catalog
            self._expires = time.monotonic() + self._ttl
            return catalog

    async def get_models(self, provider_id: str) -> list[RemoteModelInfo]:
        """Look up the models.dev provider slug, independent of local instance IDs."""
        return list((await self._load()).get(provider_id, {}).values())

    async def get_model(
        self, provider_id: str, model_id: str
    ) -> RemoteModelInfo | None:
        return (await self._load()).get(provider_id, {}).get(model_id)

    async def enrich_models(
        self, provider_id: str, models: list[RemoteModelInfo]
    ) -> list[RemoteModelInfo]:
        """Fill unknown fields on exact matches without changing list membership."""
        if not models:
            return []
        index = (await self._load()).get(provider_id, {})
        return [
            _fill_missing(model, index[model.id]) if model.id in index else model
            for model in models
        ]
