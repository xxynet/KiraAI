import importlib
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from core.provider import (
    ModelInfo,
    ModelType,
    get_provider_base_url,
    normalize_base_url,
)
from core.provider.openai_compatible import (
    OpenAICompatibleLLMClient,
    OpenAICompatibleSTTClient,
    OpenAICompatibleTTSClient,
)
from core.provider.src.aliyun_bailian.model_clients import (
    resolve_compatible_base_url,
)
from core.provider.src.anthropic.model_clients import (
    build_anthropic_client,
    normalize_anthropic_base_url,
)
from core.provider.src.deepseek.model_clients import (
    DeepSeekLLMClient,
    _post_audio_tool,
)
from core.provider.src.deepseek.provider import DeepSeekProvider
from core.provider.src.gptsovits.model_clients import GptSovitsTTSClient
from core.provider.src.modelscope.model_clients import ModelScopeLLMClient
from core.provider.src.openai.model_clients import (
    OpenAIEmbeddingClient,
    OpenAIImageClient,
)
from core.provider.src.openai.provider import OpenAIProvider
from core.provider.src.siliconflow_cn.model_clients import (
    SiliconflowLLMClient,
    SiliconflowTTSClient,
)
from core.provider.src.typesafe.model_clients import request_json
from core.provider.src.volcengine.model_clients import (
    VolcengineEmbeddingClient,
    VolcengineImageClient,
    VolcengineLLMClient,
)
from core.provider.src.volcengine.provider import VolcengineProvider


@pytest.mark.parametrize(
    ("raw", "default", "expected"),
    [
        ("  https://api.openai.com/v1  ", None, "https://api.openai.com/v1"),
        (
            "\thttps://example.com/custom/path///\n",
            None,
            "https://example.com/custom/path",
        ),
        ("https://example.com/api/v3/", None, "https://example.com/api/v3"),
        ("", None, None),
        ("   \t\n  ", None, None),
        (" /// ", None, None),
        (None, None, None),
        (123, None, None),
        ("", "https://api.openai.com/v1/", "https://api.openai.com/v1"),
        ("   ", " https://api.deepseek.com/ ", "https://api.deepseek.com"),
        (
            None,
            "https://ark.cn-beijing.volces.com/api/v3",
            "https://ark.cn-beijing.volces.com/api/v3",
        ),
    ],
)
def test_normalize_base_url(raw, default, expected):
    assert normalize_base_url(raw, default=default) == expected


def test_get_provider_base_url_handles_missing_and_non_dict_configs():
    assert get_provider_base_url(None) is None
    assert get_provider_base_url({}) is None
    assert get_provider_base_url({"base_url": "   "}) is None
    assert (
        get_provider_base_url({"base_url": "  https://proxy.example/custom/v1/  "})
        == "https://proxy.example/custom/v1"
    )
    assert (
        get_provider_base_url({"base_url": "  "}, default="https://api.openai.com/v1")
        == "https://api.openai.com/v1"
    )


def _model_info(model_type: ModelType, base_url) -> ModelInfo:
    provider_config = {"api_key": "test-key"}
    if base_url is not ...:
        provider_config["base_url"] = base_url
    return ModelInfo(
        model_type=model_type,
        model_id="test-model-id",
        model_name="test-model",
        provider_id="test-provider",
        provider_name="Test Provider",
        provider_config=provider_config,
        model_config={},
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("client_cls", "model_type"),
    [
        (OpenAICompatibleLLMClient, ModelType.LLM),
        (OpenAICompatibleTTSClient, ModelType.TTS),
        (OpenAICompatibleSTTClient, ModelType.STT),
        (OpenAIImageClient, ModelType.IMAGE),
    ],
)
async def test_build_client_strips_base_url_and_uses_sdk_default_when_blank(
    monkeypatch, client_cls, model_type
):
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)

    padded_client = client_cls(
        _model_info(model_type, "  https://proxy.example/custom/v1///  ")
    )
    async with padded_client._build_client() as sdk_client:
        assert str(sdk_client.base_url) == "https://proxy.example/custom/v1/"

    for blank in ("", "   \t\n ", None, ...):
        blank_client = client_cls(_model_info(model_type, blank))
        async with blank_client._build_client() as sdk_client:
            assert str(sdk_client.base_url) == "https://api.openai.com/v1/"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("client_cls", "model_type", "expected_default_url"),
    [
        (DeepSeekLLMClient, ModelType.LLM, "https://api.deepseek.com"),
        (SiliconflowLLMClient, ModelType.LLM, "https://api.siliconflow.cn/v1/"),
        (SiliconflowTTSClient, ModelType.TTS, "https://api.siliconflow.cn/v1/"),
        (
            VolcengineLLMClient,
            ModelType.LLM,
            "https://ark.cn-beijing.volces.com/api/v3/",
        ),
        (
            ModelScopeLLMClient,
            ModelType.LLM,
            "https://api-inference.modelscope.cn/v1/",
        ),
    ],
)
async def test_non_openai_clients_use_provider_default_when_blank(
    monkeypatch, client_cls, model_type, expected_default_url
):
    monkeypatch.setenv("OPENAI_BASE_URL", "https://openai-env.example/v1")

    padded_client = client_cls(
        _model_info(model_type, "  https://proxy.example/custom/v1///  ")
    )
    async with padded_client._build_client() as sdk_client:
        assert str(sdk_client.base_url) == "https://proxy.example/custom/v1/"

    for blank in ("", "   \t\n ", None, ...):
        blank_client = client_cls(_model_info(model_type, blank))
        async with blank_client._build_client() as sdk_client:
            assert str(sdk_client.base_url) == expected_default_url


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("module_path", "client_cls", "raw_base_url", "expected_base_url"),
    [
        (
            "core.provider.src.openai.model_clients",
            OpenAIEmbeddingClient,
            "  https://proxy.example/openai/v1/  ",
            "https://proxy.example/openai/v1",
        ),
        (
            "core.provider.src.openai.model_clients",
            OpenAIEmbeddingClient,
            "   ",
            None,
        ),
        (
            "core.provider.src.volcengine.model_clients",
            VolcengineEmbeddingClient,
            "  https://ark.example/api/v3/  ",
            "https://ark.example/api/v3",
        ),
        (
            "core.provider.src.volcengine.model_clients",
            VolcengineEmbeddingClient,
            "",
            "https://ark.cn-beijing.volces.com/api/v3",
        ),
    ],
)
async def test_embedding_clients_pass_normalized_base_url(
    monkeypatch, module_path, client_cls, raw_base_url, expected_base_url
):
    module = importlib.import_module(module_path)
    captured: dict = {}
    sdk = MagicMock()
    sdk.embeddings.create = AsyncMock(
        return_value=SimpleNamespace(data=[SimpleNamespace(embedding=[0.1, 0.2])])
    )
    sdk.__aenter__ = AsyncMock(return_value=sdk)
    sdk.__aexit__ = AsyncMock(return_value=False)

    def fake_openai(**kwargs):
        captured.update(kwargs)
        return sdk

    monkeypatch.setattr(module, "AsyncOpenAI", fake_openai)
    client = client_cls(_model_info(ModelType.EMBEDDING, raw_base_url))

    result = await client.embed(["hello"])

    assert result == [[0.1, 0.2]]
    assert captured["base_url"] == expected_base_url


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("editing", "raw_base_url", "expected_base_url"),
    [
        (False, "  https://ark.example/api/v3/  ", "https://ark.example/api/v3"),
        (False, "   ", "https://ark.cn-beijing.volces.com/api/v3"),
        (True, "  https://ark.example/api/v3/  ", "https://ark.example/api/v3"),
        (True, "   ", "https://ark.cn-beijing.volces.com/api/v3"),
    ],
)
async def test_volcengine_image_client_passes_normalized_base_url(
    monkeypatch, editing, raw_base_url, expected_base_url
):
    module = importlib.import_module("core.provider.src.volcengine.model_clients")
    captured: dict = {}
    sdk = MagicMock()
    sdk.images.generate = AsyncMock(
        return_value=SimpleNamespace(
            data=[SimpleNamespace(url="https://img.example/a.png")]
        )
    )
    sdk.__aenter__ = AsyncMock(return_value=sdk)
    sdk.__aexit__ = AsyncMock(return_value=False)

    def fake_openai(**kwargs):
        captured.update(kwargs)
        return sdk

    monkeypatch.setattr(module, "AsyncOpenAI", fake_openai)
    client = VolcengineImageClient(_model_info(ModelType.IMAGE, raw_base_url))

    if editing:
        await client.image_to_image("draw", [])
    else:
        await client.text_to_image("draw")

    assert captured["base_url"] == expected_base_url


@pytest.mark.asyncio
async def test_anthropic_base_url_normalization_and_sdk_default(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_BASE_URL", raising=False)

    assert (
        normalize_anthropic_base_url(
            "  https://gateway.example/anthropic/v1/messages/  "
        )
        == "https://gateway.example/anthropic"
    )
    assert normalize_anthropic_base_url("  https://gateway.example/v1/  ") == (
        "https://gateway.example"
    )
    assert normalize_anthropic_base_url("") is None
    assert normalize_anthropic_base_url("   ") is None
    assert normalize_anthropic_base_url(None) is None

    async with build_anthropic_client(
        {"api_key": "test-key", "base_url": "   "}, timeout=10
    ) as sdk_client:
        assert str(sdk_client.base_url) == "https://api.anthropic.com"

    async with build_anthropic_client(
        {
            "api_key": "test-key",
            "base_url": "  https://gateway.example/anthropic/v1/  ",
        },
        timeout=10,
    ) as sdk_client:
        assert str(sdk_client.base_url) == "https://gateway.example/anthropic/"


def test_bailian_resolve_compatible_base_url_strips_and_falls_back():
    assert (
        resolve_compatible_base_url(
            {"base_url": "  https://custom.bailian.example/compatible/v1///  "}
        )
        == "https://custom.bailian.example/compatible/v1"
    )
    assert (
        resolve_compatible_base_url({"base_url": "   ", "region": "beijing"})
        == "https://dashscope.aliyuncs.com/compatible-mode/v1"
    )
    assert (
        resolve_compatible_base_url({"base_url": " /// ", "region": "singapore"})
        == "https://dashscope-intl.aliyuncs.com/compatible-mode/v1"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("provider_cls", "module_path", "default_url"),
    [
        (
            OpenAIProvider,
            "core.provider.src.openai.provider",
            "https://api.openai.com/v1/models",
        ),
        (
            DeepSeekProvider,
            "core.provider.src.deepseek.provider",
            "https://api.deepseek.com/models",
        ),
        (
            VolcengineProvider,
            "core.provider.src.volcengine.provider",
            "https://ark.cn-beijing.volces.com/api/v3/models",
        ),
    ],
)
async def test_provider_get_llm_list_strips_base_url_and_handles_blank(
    monkeypatch, provider_cls, module_path, default_url
):
    module = importlib.import_module(module_path)
    requested_urls: list[str] = []
    real_async_client = httpx.AsyncClient

    def handler(request: httpx.Request) -> httpx.Response:
        requested_urls.append(str(request.url))
        return httpx.Response(200, json={"data": [{"id": "m1"}]})

    monkeypatch.setattr(
        module.httpx,
        "AsyncClient",
        lambda **kwargs: real_async_client(
            transport=httpx.MockTransport(handler), **kwargs
        ),
    )

    custom_provider = provider_cls(
        "p1",
        "P1",
        {"api_key": "k", "base_url": "  https://proxy.example/custom/v1/  "},
    )
    blank_provider = provider_cls("p2", "P2", {"api_key": "k", "base_url": "   "})

    assert await custom_provider.get_llm_list() == [
        {"id": "m1", "name": "m1", "description": ""}
    ]
    assert await blank_provider.get_llm_list() == [
        {"id": "m1", "name": "m1", "description": ""}
    ]
    assert requested_urls == [
        "https://proxy.example/custom/v1/models",
        default_url,
    ]


@pytest.mark.asyncio
async def test_deepseek_audio_and_typesafe_strip_base_url(monkeypatch):
    deepseek_module = importlib.import_module(
        "core.provider.src.deepseek.model_clients"
    )
    typesafe_module = importlib.import_module(
        "core.provider.src.typesafe.model_clients"
    )
    requested_urls: list[str] = []
    real_async_client = httpx.AsyncClient

    def handler(request: httpx.Request) -> httpx.Response:
        requested_urls.append(str(request.url))
        return httpx.Response(200, json={"ok": True})

    for mod in (deepseek_module, typesafe_module):
        monkeypatch.setattr(
            mod.httpx,
            "AsyncClient",
            lambda **kwargs: real_async_client(
                transport=httpx.MockTransport(handler), **kwargs
            ),
        )

    await _post_audio_tool(
        _model_info(ModelType.TTS, "  https://proxy.example/deepseek/v1/  "),
        "tts",
        json={"text": "hi"},
    )
    await _post_audio_tool(
        _model_info(ModelType.TTS, "   "),
        "tts",
        json={"text": "hi"},
    )
    await request_json(
        {"api_key": "k", "base_url": "  https://proxy.example/typesafe/v1/  "},
        "GET",
        "models",
        timeout=5,
    )
    await request_json(
        {"api_key": "k", "base_url": "   "},
        "GET",
        "models",
        timeout=5,
    )

    assert requested_urls == [
        "https://proxy.example/deepseek/v1/tools/tts",
        "https://api.deepseek.com/v1/tools/tts",
        "https://proxy.example/typesafe/v1/models",
        "https://api.typesafe.ai/v1/models",
    ]


@pytest.mark.asyncio
async def test_gptsovits_strips_base_url_and_uses_default_when_blank(monkeypatch):
    gptsovits_module = importlib.import_module(
        "core.provider.src.gptsovits.model_clients"
    )
    requested_urls: list[str] = []

    class FakeContent:
        async def iter_any(self):
            yield b"wav"

    class FakeResponse:
        status = 200
        content = FakeContent()

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

    class FakeSession:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        def post(self, url, **kwargs):
            requested_urls.append(url)
            return FakeResponse()

    monkeypatch.setattr(gptsovits_module.aiohttp, "ClientSession", FakeSession)

    custom_client = GptSovitsTTSClient(
        _model_info(ModelType.TTS, "  http://127.0.0.1:9880/tts/  ")
    )
    blank_client = GptSovitsTTSClient(_model_info(ModelType.TTS, "   "))

    await custom_client.text_to_speech("hello")
    await blank_client.text_to_speech("hello")

    assert requested_urls == [
        "http://127.0.0.1:9880/tts",
        "http://127.0.0.1:9880/tts",
    ]
