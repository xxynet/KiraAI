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
                {"id": "a", "name": "A", "description": "Model"},
            ]
        },
    )
    assert await provider.get_model_list(ModelType.IMAGE) == [
        RemoteModelInfo(id="a", name="A", description="Model")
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
