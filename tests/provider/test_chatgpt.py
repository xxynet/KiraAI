import asyncio
import json
import socket
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from core.config import KiraConfig, config_loader
from core.provider import (
    LLMRequest,
    ModelInfo,
    ModelType,
    ProviderAPIError,
    ProviderManager,
)
from core.provider.src.chatgpt import model_clients, oauth
from core.provider.src.chatgpt.provider import ChatGPTProvider


@pytest.fixture(autouse=True)
def storage(tmp_path, monkeypatch):
    monkeypatch.setattr(oauth, "get_data_path", lambda: tmp_path)


def tokens(**kwargs):
    return dict(
        {
            "access_token": "first",
            "refresh_token": "renew",
            "token_type": "Bearer",
            "scope": oauth.PLAN_SCOPE,
            "expires_in": 3600,
        },
        **kwargs,
    )


@pytest.mark.asyncio
async def test_chatgpt_login_ui():
    ui = await ChatGPTProvider.get_login_ui()
    assert ui["required_field"] == "account_id"
    assert ui["account_field"] == "account_email"
    fields = {
        "title",
        "start",
        "hint",
        "callback_placeholder",
        "account",
        "welcome",
        "dismiss",
    }
    assert ui["locales"]["zh"].keys() == fields
    for texts in (ui, ui["locales"]["zh"]):
        assert all(texts[field] for field in fields)
        query = parse_qs(urlsplit(texts["callback_placeholder"]).query)
        assert {"code", "state", "client_id"} <= query.keys()
        assert "{account}" in texts["account"]
        assert "](https://chatgpt.com/settings/usage)" in texts["hint"]


def test_advanced_settings():
    schema = json.loads(
        Path(oauth.__file__).with_name("schema.json").read_text(encoding="utf-8")
    )
    section = schema["provider_config"]["section_advanced"]
    assert section["collapsed"] is True
    assert list(section["fields"]) == ["proxy", "headers"]


@pytest.fixture
def advanced(monkeypatch):
    proxy = "http://127.0.0.1:7890"
    init = httpx.AsyncHTTPTransport.__init__

    def track_proxy(self, *args, **kwargs):
        self.test_proxy = kwargs.get("proxy")
        init(self, *args, **kwargs)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "__init__", track_proxy)
    return {
        "section_advanced": {
            "proxy": f" {proxy} ",
            "headers": {"X-Test": "model", "aUtHoRiZaTiOn": "ignored"},
        }
    }


@pytest.mark.asyncio
async def test_registration_and_reauthorization(monkeypatch, advanced):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
    config = {}
    host = None
    nonce = ""
    subject = "user"

    async def send(self, request):
        assert str(self.test_proxy.url) == "http://127.0.0.1:7890"
        assert "X-Test" not in request.headers
        if request.url.path == "/.well-known/jwks.json":
            return httpx.Response(200, json={"keys": [{**public, "kid": "a"}]})
        assert str(request.url) == oauth.ISSUER + "/api/accounts/oauth/token"
        form = parse_qs(request.content.decode())
        assert form["client_id"] == ["issued"]
        assert form["redirect_uri"] == [handler.redirect_uri]
        assert form["resource"] == [oauth.RESOURCE]
        assert form["grant_type"] == ["authorization_code"]
        assert form["code_verifier"]
        token = jwt.encode(
            {
                "sub": subject,
                "nonce": nonce,
                "email": "me@example.org",
                "iss": oauth.ISSUER,
                "aud": "issued",
                "exp": time.time() + 120,
            },
            key,
            algorithm="RS256",
            headers={"kid": "a"},
        )
        return httpx.Response(200, json=tokens(id_token=token))

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    for mode in ["initial", "returning", "bad_nonce", "wrong_user", "wrong_client"]:
        handler = ChatGPTProvider.create_oauth_login_handler({**config, **advanced})
        try:
            start = await handler.start()
            params = parse_qs(urlsplit(start.authorization_url).query)
            assert start.listening and urlsplit(handler.redirect_uri).port
            assert params["redirect_uri"] == [handler.redirect_uri]
            nonce = params["nonce"][0]
            callback = (
                handler.redirect_uri + "?state=" + params["state"][0] + "&code=test"
            )
            if mode == "initial":
                host = params["ext_agent_host_id"]
                assert params["agent_name_hint"] == ["KiraAI"]
                assert params["client_id"] == ["dynamic_agent_client"]
                callback += "&client_id=issued"
            else:
                assert params["ext_agent_host_id"] == host
                assert params["client_id"] == ["issued"]
                assert "agent_name_hint" not in params
            if mode == "bad_nonce":
                nonce = "wrong"
            if mode == "wrong_user":
                subject = "another"
            if mode == "wrong_client":
                callback += "&client_id=other"
            if mode in ("initial", "returning"):
                result = await handler.poll(callback_url=callback)
                assert result.status == "confirmed"
                if config:
                    assert result.config_patch == config
                config = result.config_patch
                assert set(config) == {"account_id", "account_email"}
                assert config["account_email"] == "me@example.org"
            else:
                with pytest.raises(
                    ProviderAPIError, match="nonce|account changed|client ID"
                ):
                    await handler.poll(callback_url=callback)
            assert oauth._read(oauth._path(config))["subject"] == "user"
        finally:
            await handler.close()
            with socket.socket() as sock:
                assert (
                    sock.connect_ex(("127.0.0.1", urlsplit(handler.redirect_uri).port))
                    != 0
                )


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["active", "inactive"])
async def test_delete_chatgpt_credentials(monkeypatch, tmp_path, status):
    monkeypatch.setattr(config_loader, "CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr(ProviderManager, "_registry", {"ChatGPT": ChatGPTProvider})
    manager = object.__new__(ProviderManager)
    manager._providers = {}
    manager.kira_config = KiraConfig({"providers": {}})
    configs = manager.kira_config["providers"]
    host = oauth._host_id()
    account = {"account_id": str(uuid4())}
    path = oauth._path(account)
    oauth._save(path, {"test": True})
    configs["provider"] = {
        "format": "ChatGPT",
        "status": status,
        "provider_config": account,
    }
    manager.set_provider("provider", configs["provider"])

    assert await manager.delete_provider("provider")
    assert not await manager.delete_provider("provider")
    assert not path.exists()
    assert oauth._host_id() == host
    assert not json.loads(config_loader.CONFIG_PATH.read_text())["providers"]


@pytest.mark.asyncio
async def test_delete_waits_for_credential_write():
    oauth._host_id()
    account = {"account_id": str(uuid4())}
    path = oauth._path(account)
    async with oauth._account_locks[path]:
        deletion = asyncio.create_task(ChatGPTProvider.on_delete(account))
        await asyncio.sleep(0)
        assert not deletion.done()
        oauth._save(path, {"test": True})
    await deletion
    assert not path.exists()
    await ChatGPTProvider.on_delete(account)
    await ChatGPTProvider.on_delete({})


def test_missing_plan_permission_and_invalid_registration():
    with pytest.raises(ProviderAPIError, match="not authorized"):
        oauth._credentials(tokens(scope="openid"), {})
    with pytest.raises(ProviderAPIError):
        oauth._path({"account_id": "../other"})


@pytest.mark.asyncio
async def test_no_issued_id():
    handler = oauth.ChatGPTLoginHandler({})
    with pytest.raises(ProviderAPIError, match="client ID"):
        await handler.exchange_code("unused", "unused")


@pytest.mark.asyncio
async def test_catalog_and_rotating_credentials_during_stream(
    monkeypatch, model_catalog, advanced
):
    oauth._host_id()
    config = {"account_id": str(uuid4()), "base_url": "https://invalid.example"}
    config.update(advanced)
    path = oauth._path(config)
    record = oauth._credentials(tokens(), {"client_id": "issued"})
    oauth._save(path, record)
    requests = []
    refreshes = []

    async def send(self, request):
        assert str(self.test_proxy.url) == "http://127.0.0.1:7890"
        if str(request.url) == oauth.ISSUER + "/api/accounts/oauth/token":
            assert "X-Test" not in request.headers
            form = parse_qs(request.content.decode())
            assert form == {
                "grant_type": ["refresh_token"],
                "refresh_token": ["renew"],
                "resource": [oauth.RESOURCE],
                "client_id": ["issued"],
            }
            refreshes.append(1)
            await asyncio.sleep(0.01)
            return httpx.Response(
                200, json=tokens(access_token="next", refresh_token="rotated")
            )
        assert request.headers["X-Test"] == "model"
        if str(request.url) == oauth.RESOURCE + "/models":
            assert request.headers["authorization"] == "Bearer first"
            return httpx.Response(
                200,
                json={
                    "models": [
                        {"visibility": "list", "slug": "gpt", "display_name": "GPT"},
                        {"visibility": "hide", "slug": "secret"},
                        {"visibility": "list", "slug": "m1", "display_name": "One"},
                    ]
                },
            )
        pytest.fail(f"Unexpected HTTP request: {request.url.path}")

    def model_http_client(*, proxy):
        assert proxy == "http://127.0.0.1:7890"
        return httpx.AsyncClient(transport=httpx.MockTransport(respond))

    async def respond(request):
        assert str(request.url) == oauth.RESOURCE + "/responses"
        assert request.headers["X-Test"] == "model"
        requests.append(request.headers["authorization"])
        payload = json.loads(request.content)
        assert payload["store"] is False and payload["stream"] is True
        assert payload["input"][0]["role"] == "developer"
        assert payload["tools"][0]["type"] == "namespace"
        assert payload["tools"][0]["tools"][0]["name"] == "lookup"
        assert not {
            "temperature",
            "max_output_tokens",
            "top_p",
            "previous_response_id",
        }.intersection(payload)
        events = [
            {"type": "response.output_text.delta", "delta": "hello"},
            {
                "type": "response.completed",
                "response": {
                    "status": "completed",
                    "output": [
                        {
                            "type": "function_call",
                            "name": "lookup",
                            "call_id": "call1",
                            "arguments": "{}",
                            "namespace": "kiraai",
                        }
                    ],
                    "usage": None,
                },
            },
        ]
        return httpx.Response(
            200,
            headers={"Content-Type": "text/event-stream"},
            content="".join(f"data: {json.dumps(e)}\n\n" for e in events),
        )

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    monkeypatch.setattr(model_clients, "DefaultAsyncHttpxClient", model_http_client)
    provider = ChatGPTProvider("provider", "ChatGPT", config)
    assert await provider.get_model_list(ModelType.IMAGE) == []
    models = await provider.get_model_list(ModelType.LLM)
    assert [(m.id, m.name) for m in models] == [("gpt", "GPT"), ("m1", "One")]
    assert models[1].metadata.capabilities.reasoning is True
    client = provider.models[ModelType.LLM](
        ModelInfo(ModelType.LLM, "id", "provider", "ChatGPT", config, model_name="gpt")
    )
    request = LLMRequest(
        messages=[
            {"role": "system", "content": "test"},
            {"role": "user", "content": "hello"},
        ]
    )
    request.tools = [
        {
            "type": "function",
            "function": {"name": "lookup", "parameters": {"type": "object"}},
        }
    ]
    request.tool_choice = "auto"
    await client.initialize()
    stream = client.chat_stream(
        request, temperature=1, top_p=1, max_tokens=10, previous_response_id="x"
    )
    try:
        assert (await anext(stream)).delta_text == "hello"
        oauth._save(path, {**record, "expires_at": 0})
        result, other = await asyncio.gather(
            client.chat(request), oauth.access_token(config)
        )
        assert result.text_response == "hello" and other == "next"
        assert result.tool_calls[0]["function"]["name"] == "lookup"
        assert (await anext(stream)).is_final
        assert refreshes == [1]
        assert oauth._read(path)["refresh_token"] == "rotated"
        assert requests == ["Bearer first", "Bearer next"]
    finally:
        await stream.aclose()
        await client.terminate()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error", [httpx.HTTPStatusError, httpx.ConnectError, httpx.ReadTimeout]
)
async def test_refresh_failure_allows_model_failover(monkeypatch, error):
    oauth._host_id()
    config = {"account_id": str(uuid4())}
    path = oauth._path(config)
    record = {"client_id": "issued", "refresh_token": "renew", "expires_at": 0}
    oauth._save(path, record)

    async def fail(self, request):
        if error is httpx.HTTPStatusError:
            return httpx.Response(503)
        raise error("unavailable", request=request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", fail)
    with pytest.raises(ProviderAPIError, match="token refresh failed") as exc:
        await oauth.access_token(config)
    assert isinstance(exc.value.__cause__, error)
    assert oauth._read(path) == record


@pytest.mark.asyncio
async def test_revoked_grant_keeps_registration_without_retry(monkeypatch):
    oauth._host_id()
    config = {"account_id": str(uuid4())}
    path = oauth._path(config)
    record = oauth._credentials(
        tokens(), {"client_id": "issued", "subject": "user", "id_token": "id"}
    )
    oauth._save(path, {**record, "expires_at": 0})
    calls = []

    async def revoked(self, request):
        calls.append(request.url.path)
        return httpx.Response(400, json={"error": "invalid_grant"})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", revoked)
    for _ in range(2):
        with pytest.raises(ProviderAPIError, match="Sign in again"):
            await oauth.access_token(config)
    assert len(calls) == 1
    saved = oauth._read(path)
    assert saved["client_id"] == "issued" and saved["subject"] == "user"
    assert not {"access_token", "refresh_token", "id_token"}.intersection(saved)
