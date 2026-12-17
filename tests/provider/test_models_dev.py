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
    ReasoningEffort,
    ReasoningOptions,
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


async def test_cache_path_resolved_after_client_creation(
    tmp_path, download, monkeypatch
):
    client = ModelsDevClient()
    monkeypatch.setattr(models_dev, "get_data_path", lambda: tmp_path)
    await client.get_models("lab")
    assert (
        tmp_path / "cache" / "models.dev.json"
    ).read_bytes() == download.return_value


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
    assert await client.enrich_models([], provider_id="lab") == []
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
    result = await client.enrich_models([custom, api, custom], provider_id="lab")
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
    assert await client.get_models("lab") == original
    assert await client.get_models("lab") == original
    assert download.await_count == 2
    download.side_effect = httpx.ReadTimeout("timeout")
    restarted = ModelsDevClient(cache_dir=tmp_path, ttl_seconds=0)
    assert await restarted.get_models("lab") == original
    assert await ModelsDevClient(cache_dir=tmp_path).get_models("lab") == original
    assert download.await_count == 3
    download.side_effect = None
    download.return_value = b'{"lab":{"models":{"new":{"id":"new"}}}}'
    restarted._expires = 0
    assert await restarted.get_models("lab") == [RemoteModelInfo(id="new")]


async def test_failed_first_load_and_cancellation(tmp_path, download):
    client = ModelsDevClient(cache_dir=tmp_path, ttl_seconds=0)
    download.side_effect = httpx.ReadTimeout("offline")
    with pytest.raises(httpx.ReadTimeout):
        await client.get_models("lab")
    download.side_effect = None
    assert await client.get_models("lab")
    download.side_effect = asyncio.CancelledError()
    with pytest.raises(asyncio.CancelledError):
        await client.get_models("lab")


async def test_url_lookup_and_exact_match_before_global(tmp_path, download):
    data = json.loads(download.return_value)
    data["lab"].update(name="My Lab", api="https://LAB.example:443/Api/v1/")
    download.return_value = json.dumps(data).encode()
    client = ModelsDevClient(cache_dir=tmp_path)
    url = "https://lab.example/Api/v1"
    provider = await client.find_provider_by_url(url)
    assert provider is await client.get_provider("lab")
    assert provider.name == "My Lab"
    assert await client.find_provider_by_url(url.lower()) is None
    assert await client.find_provider_by_url("https://lab.example") is None
    (result,) = await client.enrich_models(
        [RemoteModelInfo(id="a")], base_url=url, provider_id="other"
    )
    assert result == provider.models["a"]
    assert result.metadata.pricing.input == 1
    download.assert_awaited_once()


async def test_global_match_only_fills_agreed_capabilities(tmp_path, download):
    data = json.loads(download.return_value)
    data["other"]["models"]["a"].update(reasoning=False, tool_call=True)
    data["lab"]["models"]["b"].update(attachment=True, limit={"context": 42})
    download.return_value = json.dumps(data).encode()
    client = ModelsDevClient(cache_dir=tmp_path)
    models = [RemoteModelInfo(id=key) for key in ["a", "b", "unknown", "a"]]
    a, b, unknown, duplicate = await client.enrich_models(
        models, base_url="https://custom.example/v1"
    )
    assert a == duplicate
    assert a.metadata.capabilities.reasoning is None
    assert a.metadata.capabilities.tool_call is True
    assert a.name is a.metadata.pricing is a.model_type is None
    assert b.metadata.capabilities.attachment is True
    assert b.metadata.limits == ModelLimits()
    assert unknown == models[2]
    assert (await client.enrich_models([models[1]], provider_id="other"))[0] == b


async def test_global_match_prefers_original_capabilities(tmp_path, download):
    data = json.loads(download.return_value)
    data["lab"]["models"]["a"].update(canonical_model_id="lab/a", attachment=True)
    data["other"].update(api="https://limited.example/v1")
    data["other"]["models"]["a"].update(
        canonical_model_id="lab/a",
        modalities={"input": ["text"]},
        attachment=False,
        structured_output=True,
    )
    download.return_value = json.dumps(data).encode()
    client = ModelsDevClient(cache_dir=tmp_path)
    model = RemoteModelInfo(
        id="a", metadata=ModelMetadata(capabilities=ModelCapabilities(reasoning=False))
    )
    (result,) = await client.enrich_models([model], base_url="https://proxy.example")
    caps = result.metadata.capabilities
    assert caps.vision is True
    assert caps.attachment is True
    assert caps.structured_output is True
    assert caps.reasoning is False
    assert result.metadata.pricing is None
    assert result.metadata.limits == ModelLimits()
    (limited,) = await client.enrich_models([model], base_url=data["other"]["api"])
    assert limited.metadata.capabilities.vision is False
    assert limited.metadata.capabilities.attachment is False


async def test_proxy_context_and_pricing_require_matching_owner_and_id(
    tmp_path, download
):
    data = json.loads(download.return_value)
    data["lab"]["models"]["a"]["canonical_model_id"] = "lab/a"
    data["other"]["models"]["a"].update(
        canonical_model_id="lab/a", limit={"context": 500}, cost={"input": 7}
    )
    download.return_value = json.dumps(data).encode()
    client = ModelsDevClient(cache_dir=tmp_path)
    proxy = RemoteModelInfo(id="a", owned_by="lab")
    explicit = RemoteModelInfo(
        id="a",
        owned_by="lab",
        metadata=ModelMetadata(
            limits=ModelLimits(context=400), pricing=ModelPricing(input=0)
        ),
    )
    inferred, direct, unknown, wrong = await client.enrich_models(
        [
            proxy,
            explicit,
            RemoteModelInfo(id="a"),
            RemoteModelInfo(id="a", owned_by="other"),
        ],
        base_url="https://proxy.example/v1",
    )
    assert inferred.metadata.limits == ModelLimits(context=1000)
    assert inferred.metadata.pricing == ModelPricing(input=1, output=2, cache_read=0)
    assert direct.metadata.pricing == ModelPricing(input=0, output=2, cache_read=0)
    assert unknown.metadata.pricing is wrong.metadata.pricing is None
    assert "owned_by" not in inferred.to_public_dict()
    assert direct.metadata.limits.context == 400
    assert unknown.metadata.limits.context is wrong.metadata.limits.context is None
    (matched,) = await client.enrich_models([proxy], provider_id="other")
    assert matched.metadata.limits.context == 500
    assert matched.metadata.pricing == ModelPricing(input=7)

    data["other"]["models"]["a"]["canonical_model_id"] = "other/a"
    download.return_value = json.dumps(data).encode()
    conflict = ModelsDevClient(cache_dir=tmp_path / "conflict")
    (result,) = await conflict.enrich_models([proxy])
    assert result.metadata.limits.context is None
    assert result.metadata.pricing is None


async def test_proxy_efforts_with_existing_context_and_conflicting_levels(tmp_path, download):
    data = json.loads(download.return_value)
    for provider, levels in (("lab", ["low", "high"]), ("other", ["low"])):
        data[provider]["models"]["a"].update(
            canonical_model_id="lab/a",
            reasoning_options=[{"type": "effort", "values": levels}],
        )
    download.return_value = json.dumps(data).encode()
    client = ModelsDevClient(cache_dir=tmp_path)
    models = [
        RemoteModelInfo(id="a", owned_by="lab", metadata=metadata)
        for metadata in (
            ModelMetadata(limits=ModelLimits(context=400)),
            ModelMetadata(reasoning_options=ReasoningOptions(efforts=(ReasoningEffort.HIGH,))),
            ModelMetadata(capabilities=ModelCapabilities(reasoning=False)),
        )
    ]
    inferred, explicit, disabled, unknown = await client.enrich_models(
        [*models, RemoteModelInfo(id="a")]
    )
    assert inferred.metadata.limits.context == 400
    assert inferred.metadata.reasoning_options.efforts == (ReasoningEffort.LOW, ReasoningEffort.HIGH)
    assert explicit.metadata.reasoning_options.efforts == (ReasoningEffort.HIGH,)
    assert disabled.metadata.reasoning_options is None
    assert unknown.metadata.reasoning_options is None


async def test_global_alias_resolves_original_with_nested_id(tmp_path, download):
    data = json.loads(download.return_value)
    data["lab"]["models"]["base/v1"] = {"id": "base/v1", "tool_call": True}
    data["other"]["models"]["alias"] = {
        "id": "alias",
        "canonical_model_id": "lab/base/v1",
        "tool_call": False,
    }
    download.return_value = json.dumps(data).encode()
    client = ModelsDevClient(cache_dir=tmp_path)
    (result,) = await client.enrich_models([RemoteModelInfo(id="alias")])
    assert result.id == "alias"
    assert result.metadata.capabilities.tool_call is True


async def test_shared_endpoint_and_conflicting_identities(tmp_path, download):
    data = json.loads(download.return_value)
    url = "https://shared.example/v1"
    for provider in data.values():
        provider["api"] = url
    data["other"]["models"]["a"].update(canonical_model_id="other/base", tool_call=True)
    data["lab"]["models"]["b"].update(cost={"input": 2})
    download.return_value = json.dumps(data).encode()
    client = ModelsDevClient(cache_dir=tmp_path)
    assert await client.find_provider_by_url(url) is None
    models = [RemoteModelInfo(id="a"), RemoteModelInfo(id="b")]
    a, b = await client.enrich_models(models, base_url=url)
    assert a == models[0]
    assert b.metadata.pricing.input == 2
    assert (await client.enrich_models(models))[0] == models[0]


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


async def test_reasoning_options_round_trip(tmp_path, download):
    data = json.loads(download.return_value)
    models = data["lab"]["models"]
    models["a"]["reasoning_options"] = [
        {"type": "toggle"},
        {"type": "effort", "values": ["none", "future", "xhigh", "max"]},
        {"type": "future"},
    ]
    models["b"]["reasoning_options"] = []
    models["c"] = {"id": "c", "reasoning_options": [{"type": "budget_tokens"}]}
    models["d"] = {"id": "d", "reasoning_options": [{"type": "effort", "values": ["future"]}]}
    download.return_value = json.dumps(data).encode()
    client = ModelsDevClient(cache_dir=tmp_path)
    a, b, c, d = await client.get_models("lab")
    assert a.metadata.reasoning_options == ReasoningOptions(
        toggle=True,
        efforts=(ReasoningEffort.NONE, ReasoningEffort.XHIGH, ReasoningEffort.MAX),
    )
    assert b.metadata.reasoning_options == ReasoningOptions()
    assert c.metadata.reasoning_options is None
    assert d.metadata.reasoning_options is None
    for model in (a, b, c, d):
        saved = json.loads(json.dumps(model.metadata.to_dict()))
        assert ModelMetadata.from_dict(saved) == model.metadata


async def test_reasoning_options_respect_endpoint_and_provider(tmp_path, download):
    data = json.loads(download.return_value)
    for provider, level in (("lab", "low"), ("other", "high")):
        data[provider]["models"]["a"]["reasoning_options"] = [
            {"type": "effort", "values": [level]}, {"type": "toggle"}
        ]
    download.return_value = json.dumps(data).encode()
    client = ModelsDevClient(cache_dir=tmp_path)
    (unknown,) = await client.enrich_models([RemoteModelInfo(id="a")])
    assert unknown.metadata.reasoning_options is None
    local = RemoteModelInfo(id="a", metadata=ModelMetadata(
        reasoning_options=ReasoningOptions(toggle=False)
    ))
    (known,) = await client.enrich_models([local], provider_id="lab")
    assert known.metadata.reasoning_options == ReasoningOptions(
        toggle=False, efforts=(ReasoningEffort.LOW,)
    )
