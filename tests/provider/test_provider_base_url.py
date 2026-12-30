import importlib
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from core.provider import ModelInfo, ModelType, RemoteModelInfo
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
    OpenAIDecisionClient,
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
        (OpenAICompatibleSTTClient, ModelType.STT),
        (OpenAIImageClient, ModelType.IMAGE),
        (DeepSeekLLMClient, ModelType.LLM),
        (SiliconflowLLMClient, ModelType.LLM),
        (VolcengineLLMClient, ModelType.LLM),
        (ModelScopeLLMClient, ModelType.LLM),
    ],
)
async def test_build_client_strips_whitespace_and_preserves_slashes(
    client_cls, model_type
):
    model = _model_info(model_type, "  https://proxy.example/custom/v1///  ")
    async with client_cls(model)._build_client() as sdk_client:
        assert str(sdk_client.base_url) == "https://proxy.example/custom/v1///"
    assert model.provider_config["base_url"] == "  https://proxy.example/custom/v1///  "


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "client_cls", [OpenAICompatibleTTSClient, SiliconflowTTSClient]
)
async def test_tts_strips_whitespace_without_changing_slashes(monkeypatch, client_cls):
    module = importlib.import_module("core.provider.openai_compatible")
    captured = {}

    class ClientCreated(Exception):
        pass

    def fake_openai(**kwargs):
        captured.update(kwargs)
        raise ClientCreated

    monkeypatch.setattr(module, "AsyncOpenAI", fake_openai)
    client = client_cls(_model_info(ModelType.TTS, "  https://proxy.example/v1/  "))
    with pytest.raises(ClientCreated):
        await client.initialize()
    assert captured["base_url"] == "https://proxy.example/v1/"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("client_cls", "model_type", "expected"),
    [
        (OpenAIImageClient, ModelType.IMAGE, "https://api.openai.com/v1/"),
        (DeepSeekLLMClient, ModelType.LLM, "https://api.deepseek.com"),
    ],
)
@pytest.mark.parametrize("blank", ["", " \t\n ", None, ...])
async def test_specific_clients_use_default_when_blank(
    monkeypatch, client_cls, model_type, expected, blank
):
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    async with client_cls(_model_info(model_type, blank))._build_client() as sdk_client:
        assert str(sdk_client.base_url) == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("client_cls", "model_type", "default_timeout"),
    [
        (OpenAIEmbeddingClient, ModelType.EMBEDDING, 60),
        (OpenAIDecisionClient, ModelType.DECISION, 30),
    ],
)
@pytest.mark.parametrize("timeout", [None, 17])
async def test_openai_client_initialization(
    start_client, client_cls, model_type, default_timeout, timeout
):
    model = _model_info(model_type, "  https://proxy.example/v1/  ")
    if timeout is not None:
        model.model_config["timeout"] = timeout
    client = await start_client(client_cls(model))
    assert str(client.client.base_url) == "https://proxy.example/v1/"
    assert client.client.timeout == (default_timeout if timeout is None else timeout)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("module_path", "client_cls", "raw_base_url", "expected_base_url"),
    [
        (
            "core.provider.src.openai.model_clients",
            OpenAIEmbeddingClient,
            "  https://proxy.example/openai/v1/  ",
            "https://proxy.example/openai/v1/",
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
            "https://ark.example/api/v3/",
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
    start_client, monkeypatch, module_path, client_cls, raw_base_url, expected_base_url
):
    module = importlib.import_module(module_path)
    captured: dict = {}
    sdk = MagicMock()
    sdk.embeddings.create = AsyncMock(
        return_value=SimpleNamespace(data=[SimpleNamespace(embedding=[0.1, 0.2])])
    )
    sdk.close = AsyncMock()

    def fake_openai(**kwargs):
        captured.update(kwargs)
        return sdk

    monkeypatch.setattr(module, "AsyncOpenAI", fake_openai)
    client = client_cls(_model_info(ModelType.EMBEDDING, raw_base_url))

    await start_client(client)
    result = await client.embed(["hello"])

    assert result == [[0.1, 0.2]]
    assert captured["base_url"] == expected_base_url


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("editing", "raw_base_url", "expected_base_url"),
    [
        (False, "  https://ark.example/api/v3/  ", "https://ark.example/api/v3/"),
        (False, "   ", "https://ark.cn-beijing.volces.com/api/v3"),
        (True, "  https://ark.example/api/v3/  ", "https://ark.example/api/v3/"),
        (True, "   ", "https://ark.cn-beijing.volces.com/api/v3"),
    ],
)
async def test_volcengine_image_client_passes_normalized_base_url(
    start_client, monkeypatch, editing, raw_base_url, expected_base_url
):
    module = importlib.import_module("core.provider.src.volcengine.model_clients")
    captured: dict = {}
    sdk = MagicMock()
    sdk.images.generate = AsyncMock(
        return_value=SimpleNamespace(
            data=[SimpleNamespace(url="https://img.example/a.png")]
        )
    )
    sdk.close = AsyncMock()

    def fake_openai(**kwargs):
        captured.update(kwargs)
        return sdk

    monkeypatch.setattr(module, "AsyncOpenAI", fake_openai)
    client = VolcengineImageClient(_model_info(ModelType.IMAGE, raw_base_url))

    await start_client(client)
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
    assert normalize_anthropic_base_url("") == "https://api.anthropic.com"
    assert normalize_anthropic_base_url("   ") == "https://api.anthropic.com"
    assert normalize_anthropic_base_url(None) == "https://api.anthropic.com"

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
        resolve_compatible_base_url({"base_url": "   ", "region": "singapore"})
        == "https://dashscope-intl.aliyuncs.com/compatible-mode/v1"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("provider_cls", "default_url"),
    [
        (
            OpenAIProvider,
            "https://api.openai.com/v1/models",
        ),
        (
            DeepSeekProvider,
            "https://api.deepseek.com/models",
        ),
        (
            VolcengineProvider,
            "https://ark.cn-beijing.volces.com/api/v3/models",
        ),
    ],
)
async def test_provider_get_model_list_strips_base_url_and_handles_blank(
    monkeypatch, provider_cls, default_url, model_catalog
):
    requested_urls: list[str] = []
    real_async_client = httpx.AsyncClient

    def handler(request: httpx.Request) -> httpx.Response:
        requested_urls.append(str(request.url))
        return httpx.Response(200, json={"data": [{"id": "m1"}]})

    monkeypatch.setattr(
        httpx,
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

    expected = RemoteModelInfo(
        id="m1", name="m1", description="",
        model_type=ModelType.LLM if provider_cls is DeepSeekProvider else None,
    )
    (custom,) = await custom_provider.get_model_list(ModelType.LLM)
    assert custom.id == expected.id
    assert custom.model_type == expected.model_type
    assert custom.metadata.capabilities.reasoning is False
    (listed,) = await blank_provider.get_model_list(ModelType.LLM)
    if provider_cls is OpenAIProvider:
        assert listed.id == expected.id
        assert listed.metadata.capabilities.reasoning is True
    else:
        assert listed == expected
    assert requested_urls == [
        "https://proxy.example/custom/v1/models",
        default_url,
    ]


@pytest.mark.asyncio
async def test_deepseek_audio_and_typesafe_strip_base_url():
    requested_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested_urls.append(str(request.url))
        return httpx.Response(200, json={"ok": True})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        await _post_audio_tool(
            _model_info(ModelType.TTS, "  https://proxy.example/deepseek/v1/  "),
            "tts",
            http_client=http_client,
            json={"text": "hi"},
        )
        await _post_audio_tool(
            _model_info(ModelType.TTS, "   "),
            "tts",
            http_client=http_client,
            json={"text": "hi"},
        )
        await request_json(
            {"api_key": "k", "base_url": "  https://proxy.example/typesafe/v1/  "},
            "GET",
            "models",
            http_client=http_client,
            timeout=5,
        )
        await request_json(
            {"api_key": "k", "base_url": "   "},
            "GET",
            "models",
            http_client=http_client,
            timeout=5,
        )

    assert requested_urls == [
        "https://proxy.example/deepseek/v1/tools/tts",
        "https://api.deepseek.com/v1/tools/tts",
        "https://proxy.example/typesafe/v1/models",
        "https://api.typesafe.ai/v1/models",
    ]


@pytest.mark.asyncio
async def test_gptsovits_strips_base_url_and_uses_default_when_blank(start_client, monkeypatch):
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

        async def close(self):
            pass

        def post(self, url, **kwargs):
            requested_urls.append(url)
            return FakeResponse()

    monkeypatch.setattr(gptsovits_module.aiohttp, "TCPConnector", MagicMock())
    monkeypatch.setattr(gptsovits_module.aiohttp, "ClientSession", FakeSession)

    custom_client = GptSovitsTTSClient(
        _model_info(ModelType.TTS, "  http://127.0.0.1:9880/tts/  ")
    )
    blank_client = GptSovitsTTSClient(_model_info(ModelType.TTS, "   "))

    await start_client(custom_client)
    await start_client(blank_client)
    await custom_client.text_to_speech("hello")
    await blank_client.text_to_speech("hello")

    assert requested_urls == [
        "http://127.0.0.1:9880/tts/",
        "http://127.0.0.1:9880/tts",
    ]
