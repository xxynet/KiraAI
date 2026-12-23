import json
from pathlib import Path

import aiohttp
import httpx
import pytest
from openai import DefaultAsyncHttpxClient

from core.provider import ModelInfo, ModelType
from core.provider.openai_compatible import proxy_url
from core.provider.src.anthropic.provider import AnthropicProvider
from core.provider.src.deepseek.provider import DeepSeekProvider
from core.provider.src.gptsovits.provider import GptSovitsProvider
from core.provider.src.modelscope.provider import ModelScopeProvider
from core.provider.src.openai.provider import OpenAIProvider
from core.provider.src.siliconflow_cn.provider import SiliconflowCNProvider
from core.provider.src.typesafe.provider import TypeSafeProvider
from core.provider.src.volcengine.provider import VolcengineProvider

PROVIDERS = {
    "anthropic": AnthropicProvider,
    "deepseek": DeepSeekProvider,
    "gptsovits": GptSovitsProvider,
    "modelscope": ModelScopeProvider,
    "openai": OpenAIProvider,
    "siliconflow_cn": SiliconflowCNProvider,
    "typesafe": TypeSafeProvider,
    "volcengine": VolcengineProvider,
}
PROXY = "http://localhost:7890"


@pytest.mark.parametrize(
    "config",
    [
        None,
        {},
        {"section_advanced": "bad"},
        {"section_advanced": {"proxy": 42}},
        {"section_advanced": {"proxy": "  "}},
    ],
)
def test_missing_or_invalid_proxy(config):
    assert proxy_url(config) is None


@pytest.mark.parametrize("name", PROVIDERS)
def test_provider_proxy_schema(name):
    path = Path(__file__).parents[2] / "core/provider/src" / name / "schema.json"
    section = json.loads(path.read_text(encoding="utf-8"))["provider_config"][
        "section_advanced"
    ]
    assert section["collapsed"] is True
    assert next(iter(section["fields"])) == "proxy"
    field = section["fields"]["proxy"]
    assert field["type"] == "string" and field["default"] == ""
    assert field["locales"].get("zh", field)["name"] == "代理地址"
    assert field["locales"].get("en", field)["name"] == "Proxy URL"


@pytest.fixture
def proxies(monkeypatch):
    proxies = []

    def track(cls):
        init = cls.__init__

        def capture(self, *args, **kwargs):
            proxies.append(kwargs.get("proxy"))
            init(self, *args, **kwargs)

        monkeypatch.setattr(cls, "__init__", capture)

    track(httpx.AsyncClient)
    if not issubclass(DefaultAsyncHttpxClient, httpx.AsyncClient):
        track(DefaultAsyncHttpxClient)
    track(aiohttp.ClientSession)
    return proxies


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", PROVIDERS.values())
async def test_model_listing_proxy(monkeypatch, provider, proxies, model_catalog):
    async def respond(self, request):
        assert request.url.path.endswith("/models")
        return httpx.Response(200, json={"models": [], "data": [], "has_more": False})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", respond)
    config = {"api_key": "test", "section_advanced": {"proxy": PROXY}}
    instance = provider("id", "test", config)
    kind = (
        ModelType.LLM
        if ModelType.LLM in provider.models
        else next(iter(provider.models))
    )
    await instance.get_model_list(kind)
    assert proxies == ([] if provider is GptSovitsProvider else [PROXY])


@pytest.mark.asyncio
@pytest.mark.parametrize("proxy", [PROXY, ""])
async def test_anthropic_proxy_precedence(monkeypatch, model_catalog, proxy):
    env_proxy = "http://localhost:7891"
    monkeypatch.delenv("https_proxy", raising=False)
    monkeypatch.delenv("no_proxy", raising=False)
    monkeypatch.setenv("HTTPS_PROXY", env_proxy)
    monkeypatch.setenv("NO_PROXY", "")
    init = httpx.AsyncHTTPTransport.__init__
    routes = []

    def track(self, *args, **kwargs):
        self.test_proxy = kwargs.get("proxy")
        init(self, *args, **kwargs)

    async def respond(self, request):
        routes.append(str(self.test_proxy.url))
        return httpx.Response(200, json={"data": [], "has_more": False})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "__init__", track)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", respond)
    config = {"api_key": "test", "section_advanced": {"proxy": proxy}}
    await AnthropicProvider("id", "test", config).get_model_list(ModelType.LLM)
    assert routes == [proxy or env_proxy]


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", PROVIDERS.values())
async def test_model_clients_use_instance_proxy(provider, proxies):
    for kind, client_type in provider.models.items():
        for value in (PROXY, ""):
            config = {
                "api_key": "test",
                "base_url": "https://example.org/v1",
                "section_advanced": {"proxy": f" {value} "},
            }
            model = ModelInfo(
                kind,
                "id",
                "provider",
                "test",
                config,
                model_name="test",
                model_config={},
            )
            client = client_type(model)
            proxies.clear()
            await client.initialize()
            try:
                assert proxies == [value or None], client_type
            finally:
                await client.terminate()


def test_bailian_has_no_instance_proxy():
    path = Path(__file__).parents[2] / "core/provider/src/aliyun_bailian/schema.json"
    config = json.loads(path.read_text(encoding="utf-8"))["provider_config"]
    assert "proxy" not in config["section_advanced"]["fields"]
