import asyncio
import json
from unittest.mock import AsyncMock

import httpx
import pytest

from core.provider import (
    ModelCapabilities,
    ModelInfo,
    ModelLimits,
    ModelMetadata,
    ModelModality,
    ModelPricing,
    ModelStatus,
    ModelType,
    RemoteModelInfo,
)
from core.provider.model_sources import ModelsDevClient, models_dev

pytestmark = pytest.mark.anyio


@pytest.fixture
def download(monkeypatch):
    data = {
        "lab": {
            "models": {
                "a": {
                    "id": "a",
                    "name": "Alpha",
                    "type": "chat",
                    "status": "beta",
                    "description": "Example",
                    "modalities": {"input": ["text", "image"], "output": ["text"]},
                    "reasoning": True,
                    "tool_call": True,
                    "open_weights": False,
                    "limit": {"context": 1000, "output": 200},
                    "cost": {"input": 1, "output": 2, "cache_read": 0},
                    "canonical_model_id": "lab/base",
                    "extra": 1,
                },
                "b": {"id": "b"},
            }
        },
        "other": {"models": {"a": {"id": "a", "name": "Other"}}},
    }
    mock = AsyncMock(return_value=json.dumps(data).encode())
    monkeypatch.setattr(models_dev, "get_file_content", mock)
    return mock


async def test_lookup_and_shared_cache(tmp_path, download):
    client = ModelsDevClient(cache_dir=tmp_path)
    models, model = await asyncio.gather(
        client.get_models("lab"), client.get_model("lab", "a")
    )
    assert models == [model, RemoteModelInfo(id="b")]
    assert model.model_type == ModelType.LLM
    assert model.metadata.canonical_model_id == "lab/base"
    assert model.metadata.open_weights is False
    assert model.metadata.capabilities.vision is True
    assert model.metadata.status is ModelStatus.BETA
    assert model.metadata.capabilities.input_modalities[1] is ModelModality.IMAGE
    assert model.metadata.capabilities.output_modalities[0] is ModelModality.TEXT
    assert model.metadata.limits == ModelLimits(context=1000, output=200)
    assert model.metadata.pricing == ModelPricing(input=1, output=2, cache_read=0)
    assert models[1].metadata.capabilities.vision is None
    assert await client.get_models("missing") == []
    assert await client.get_model("lab", "unknown") is None
    assert (await client.get_model("other", "a")).name == "Other"
    assert await ModelsDevClient(cache_dir=tmp_path).get_models("lab") == models
    download.assert_awaited_once()


async def test_metadata_can_be_shared_without_changing_local_identity(
    tmp_path, download
):
    remote = await ModelsDevClient(cache_dir=tmp_path).get_model("lab", "a")
    local = ModelInfo(
        ModelType.LLM, "local-id", "instance", "My provider", model_name=remote.id
    )
    assert local.metadata == ModelMetadata()
    local.metadata = remote.metadata
    assert local.metadata is remote.metadata
    assert local.metadata.capabilities.vision is True
    assert local.model_id == "local-id"
    assert local.model_name == "a"


async def test_enrichment_preserves_provider_values_and_membership(tmp_path, download):
    client = ModelsDevClient(cache_dir=tmp_path)
    assert await client.enrich_models("lab", []) == []
    download.assert_not_awaited()
    custom = RemoteModelInfo(id="custom")
    api = RemoteModelInfo(
        id="a",
        name="Local",
        metadata=ModelMetadata(
            capabilities=ModelCapabilities(
                reasoning=False, input_modalities=(ModelModality.TEXT,)
            ),
            pricing=ModelPricing(input=0),
            limits=ModelLimits(output=100),
        ),
    )
    result = await client.enrich_models("lab", [custom, api, custom])
    assert [m.id for m in result] == ["custom", "a", "custom"]
    assert result[0] == result[2] == custom
    enriched = result[1]
    assert enriched.name == "Local"
    assert enriched.description == "Example"
    assert enriched.metadata.capabilities.reasoning is False
    assert enriched.metadata.capabilities.vision is False
    assert enriched.metadata.capabilities.tool_call is True
    assert enriched.metadata.pricing == ModelPricing(input=0, output=2, cache_read=0)
    assert enriched.metadata.limits == ModelLimits(context=1000, output=100)
    assert api.description is None


async def test_expiry_and_failed_refresh_preserve_disk_cache(tmp_path, download):
    client = ModelsDevClient(cache_dir=tmp_path, ttl_seconds=0)
    original = await client.get_models("lab")
    download.return_value = b'{"lab":{"models":{"a":{"id":"wrong"}}}}'
    with pytest.raises(ValueError, match="lab/a"):
        await client.get_models("lab")
    download.side_effect = httpx.ReadTimeout("timeout")
    with pytest.raises(httpx.ReadTimeout):
        await client.get_models("lab")
    assert await ModelsDevClient(cache_dir=tmp_path).get_models("lab") == original
    assert download.await_count == 3


async def test_corrupt_cache_is_replaced(tmp_path, download):
    path = tmp_path / "models.dev.json"
    path.write_bytes(b"broken")
    assert await ModelsDevClient(cache_dir=tmp_path).get_models("lab")
    assert path.read_bytes() == download.return_value


async def test_specialized_types(tmp_path, download):
    types = {
        "speech": ModelType.TTS,
        "transcription": ModelType.STT,
        "reranking": ModelType.RERANK,
        "decision": ModelType.DECISION,
        "embedding": ModelType.EMBEDDING,
        "image": ModelType.IMAGE,
        "video": ModelType.VIDEO,
        "unknown": None,
    }
    models = {k: {"id": k, "type": k} for k in types}
    download.return_value = json.dumps({"lab": {"models": models}}).encode()
    result = await ModelsDevClient(cache_dir=tmp_path).get_models("lab")
    assert {m.id: m.model_type for m in result} == types


async def test_unknown_catalog_values_preserve_known_modalities(tmp_path, download):
    models = {
        "mixed": {
            "id": "mixed",
            "status": "preview",
            "modalities": {
                "input": ["audio", "future", "pdf"],
                "output": ["video", "future"],
            },
        },
        "unknown": {"id": "unknown", "modalities": {"input": ["future"], "output": []}},
        "old": {"id": "old", "status": "deprecated"},
        "new": {"id": "new", "status": "alpha"},
    }
    download.return_value = json.dumps({"lab": {"models": models}}).encode()
    mixed, unknown, old, new = await ModelsDevClient(cache_dir=tmp_path).get_models(
        "lab"
    )
    assert mixed.metadata.status is None
    caps = mixed.metadata.capabilities
    assert caps.input_modalities == (ModelModality.AUDIO, ModelModality.PDF)
    assert caps.output_modalities == (ModelModality.VIDEO,)
    assert unknown.metadata.capabilities.input_modalities is None
    assert unknown.metadata.capabilities.vision is None
    assert unknown.metadata.capabilities.output_modalities == ()
    assert old.metadata.status is ModelStatus.DEPRECATED
    assert new.metadata.status is ModelStatus.ALPHA
    assert json.loads(json.dumps([new.metadata.status, caps.input_modalities])) == [
        "alpha",
        ["audio", "pdf"],
    ]
