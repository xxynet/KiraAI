from unittest.mock import AsyncMock

import httpx
import pytest

from core.provider import ModelType, ProviderAPIError, RemoteModelInfo
from core.provider.src.aliyun_bailian.provider import BailianProvider
from core.provider.src.deepseek.provider import DeepSeekProvider
from core.provider.src.gptsovits.provider import GptSovitsProvider
from core.provider.src.modelscope.provider import ModelScopeProvider
from core.provider.src.siliconflow_cn.provider import SiliconflowCNProvider
from core.provider.src.typesafe.provider import TypeSafeProvider

pytestmark = pytest.mark.anyio


@pytest.fixture
def get(monkeypatch):
    mock = AsyncMock()
    monkeypatch.setattr(httpx.AsyncClient, "get", mock)
    return mock


@pytest.mark.parametrize(
    ("provider_cls", "url"),
    [
        (ModelScopeProvider, "https://api-inference.modelscope.cn/v1/models"),
        (SiliconflowCNProvider, "https://api.siliconflow.cn/v1/models"),
    ],
)
async def test_mixed_catalog_keeps_unknown_type(get, provider_cls, url, model_catalog):
    provider = provider_cls("p", "Test", {"api_key": "key"})
    get.return_value = httpx.Response(
        200,
        request=httpx.Request("GET", url),
        json={
            "data": [
                None,
                {"id": " "},
                {"id": "a", "name": "A", "description": "Model", "owned_by": " OpenAI "},
            ]
        },
    )
    assert await provider.get_model_list(ModelType.IMAGE) == [
        RemoteModelInfo(id="a", name="A", description="Model", owned_by="openai")
    ]
    get.assert_awaited_once_with(url, headers={"Authorization": "Bearer key"})


async def test_bailian_merges_native_models_only_after_success(get, model_catalog):
    provider = BailianProvider("p", "Test", {"api_key": "key"})
    request = httpx.Request("GET", "https://example.org/models")
    get.return_value = httpx.Response(403, request=request)
    with pytest.raises(httpx.HTTPStatusError):
        await provider.get_model_list(ModelType.TTS)
    get.return_value = httpx.Response(
        200,
        request=request,
        json={
            "models": [
                " qwen ",
                {"model_id": "cosyvoice-v3.5-plus", "name": "Remote"},
                {"id": 42},
            ]
        },
    )
    models = await provider.get_model_list(ModelType.TTS)
    assert models[0].id == "qwen"
    assert models[1] == RemoteModelInfo(
        id="cosyvoice-v3.5-plus",
        name="Remote",
        description="[TTS]",
        model_type=ModelType.TTS,
    )
    assert len({model.id for model in models}) == len(models)
    assert any(model.model_type is ModelType.STT for model in models)


async def test_bailian_native_tts_catalog_respects_provider_region(get, model_catalog):
    get.return_value = httpx.Response(
        200,
        request=httpx.Request("GET", "https://example.org/models"),
        json={
            "models": [
                "cosyvoice-future",
                "cosyvoice-v2",
                {"id": "cosyvoice-v3.5-plus", "name": "Beijing only"},
                {"id": "cosyvoice-v3-plus", "name": "Remote"},
            ]
        },
    )
    provider = BailianProvider("p", "Test", {"api_key": "key", "region": "Singapore"})
    models = await provider.get_model_list(ModelType.TTS)
    assert {m.id for m in models if m.model_type is ModelType.TTS} == {
        "cosyvoice-future",
        "cosyvoice-v3-plus",
        "cosyvoice-v3-flash",
    }
    assert next(m.name for m in models if m.id == "cosyvoice-v3-plus") == "Remote"
    provider.provider_config["region"] = "beijing"
    models = await provider.get_model_list(ModelType.TTS)
    assert {"cosyvoice-v2", "cosyvoice-v3.5-plus", "cosyvoice-v3.5-flash"} <= {
        m.id for m in models
    }


@pytest.mark.parametrize("provider_cls", [ModelScopeProvider, BailianProvider])
async def test_remote_context_limits(get, model_catalog, provider_cls):
    get.return_value = httpx.Response(
        200,
        request=httpx.Request("GET", "https://example.org/models"),
        json={"data": [
            {"id": "a", "context_length": 8192},
            {"id": "b", "context_window": "4096"},
            {"id": "c", "max_model_len": 32768},
            {"id": "d", "limits": {"context": 2048}},
            {"id": "e", "context_length": True, "max_tokens": 512, "limit": "bad"},
            {"id": "f", "context_length": -1, "limit": {"context": 1024}},
        ]},
    )
    models = await provider_cls("p", "Test", {}).get_model_list(ModelType.LLM)
    assert [m.metadata.limits.context for m in models[:6]] == [
        8192, 4096, 32768, 2048, None, 1024
    ]


async def test_metadata_failure_keeps_remote_models(get, model_catalog, monkeypatch):
    get.return_value = httpx.Response(
        200, request=httpx.Request("GET", "https://api.deepseek.com/models"),
        json={"data": [{"id": "a"}]},
    )
    load = AsyncMock(side_effect=TimeoutError("offline"))
    monkeypatch.setattr(model_catalog, "_load", load)
    models = await DeepSeekProvider("p", "Test", {}).get_model_list(ModelType.LLM)
    assert [model.id for model in models] == ["a"]
    load.assert_awaited_once_with()


async def test_typesafe_only_queries_decision_catalog(monkeypatch):
    request = AsyncMock(return_value={"models": [{"name": "choice"}]})
    monkeypatch.setattr("core.provider.src.typesafe.provider.request_json", request)
    provider = TypeSafeProvider("p", "Test", {})
    assert await provider.get_model_list(ModelType.LLM) == []
    request.assert_not_awaited()
    assert await provider.get_model_list(ModelType.DECISION) == [
        RemoteModelInfo(
            id="choice", name="choice", description="", model_type=ModelType.DECISION
        )
    ]
    request.return_value = {"models": [{"id": "missing-name"}]}
    with pytest.raises(ProviderAPIError, match="invalid model list"):
        await provider.get_model_list(ModelType.DECISION)


async def test_static_and_unsupported_lists_do_not_fetch(get):
    deepseek = DeepSeekProvider("p", "Test", {})
    assert await deepseek.get_model_list(ModelType.IMAGE) == []
    assert await deepseek.get_model_list(ModelType.STT) == [
        RemoteModelInfo(id="deepseek-asr", model_type=ModelType.STT)
    ]
    gsv = GptSovitsProvider("g", "Test", {})
    assert await gsv.get_model_list(ModelType.LLM) == []
    (model,) = await gsv.get_model_list(ModelType.TTS)
    assert model.id == "gptsovits"
    assert model.model_type is ModelType.TTS
    get.assert_not_awaited()
