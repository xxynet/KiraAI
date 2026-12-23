import asyncio
import base64
import hashlib
import socket
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi import FastAPI

from core.auth import LoginSessionManager, OAuthLoginHandler
from core.provider.provider import BaseProvider
from webui.routes.auth import require_auth
from webui.routes.providers import ProvidersRoutes


class ExampleLogin(OAuthLoginHandler):
    def __init__(self, redirect_uri, *, listen_locally=False):
        super().__init__(
            authorization_endpoint="https://example.org/authorize",
            client_id="example",
            redirect_uri=redirect_uri,
            listen_locally=listen_locally,
            scope="openid profile",
            extra_params={"prompt": "login", "state": "overridden"},
        )
        self.calls = []

    async def exchange_code(self, code, code_verifier):
        self.calls.append((code, code_verifier))
        return {"access_token": "token", "refresh_token": "refresh"}


@pytest.fixture
def redirect():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    yield f"http://127.0.0.1:{port}/callback"
    with socket.socket() as sock:
        sock.settimeout(0.25)
        assert sock.connect_ex(("127.0.0.1", port)) != 0


@pytest.mark.asyncio
async def test_loopback_pkce_and_single_exchange(redirect):
    manager = LoginSessionManager()
    handler = ExampleLogin(redirect, listen_locally=True)
    try:
        sid, started = await manager.start(handler)
        assert started.listening
        params = parse_qs(urlsplit(started.authorization_url).query)
        assert params["redirect_uri"] == [redirect]
        assert params["scope"] == ["openid profile"]
        assert params["prompt"] == ["login"]
        assert params["code_challenge_method"] == ["S256"]
        assert "code_verifier" not in params
        state = params["state"][0]
        assert state != "overridden"
        callback = f"{redirect}?state={state}&code=a%2Bb"
        async with httpx.AsyncClient(trust_env=False) as client:
            assert (await client.get(redirect + "?state=bad&code=a")).status_code == 400
            assert (await manager.poll(sid)).status == "pending"
            assert (await client.get(callback)).status_code == 200
            assert (await client.get(callback)).status_code == 400
        first, second = await asyncio.gather(manager.poll(sid), manager.poll(sid))
        assert first == second
        assert first.status == "confirmed"
        assert first.config_patch["access_token"] == "token"
        [(code, verifier)] = handler.calls
        assert code == "a+b"
        digest = hashlib.sha256(verifier.encode()).digest()
        assert params["code_challenge"] == [
            base64.urlsafe_b64encode(digest).decode().rstrip("=")
        ]
    finally:
        await manager.close()


@pytest.mark.asyncio
async def test_manual_fallback_denial_and_cancel(redirect):
    manager = LoginSessionManager()
    first = ExampleLogin(redirect, listen_locally=True)
    second = ExampleLogin(redirect, listen_locally=True)
    try:
        first_id, first_result = await manager.start(first)
        sid, started = await manager.start(second)
        assert first_result.listening and not started.listening
        state = parse_qs(urlsplit(started.authorization_url).query)["state"][0]
        url = f"{redirect}?state={state}&code=x"
        for bad in [
            url.replace("/callback", "/other"),
            url.replace("127.0.0.1", "localhost"),
            url + "&state=y",
            url + "&code=y",
            url + "&error=access_denied",
            url + "#extra",
            url[:-1],
        ]:
            with pytest.raises(ValueError):
                second.submit_callback(bad)
        with pytest.raises(ValueError):
            first.submit_callback(url)
        second.submit_callback(f"{redirect}?state={state}&error=access_denied")
        assert (await manager.poll(sid)).status == "denied"
        assert not second.calls
        await manager.cancel(first_id)
        with pytest.raises(ValueError, match="already handled"):
            first.submit_callback(url)
    finally:
        await manager.close()


@pytest.mark.asyncio
async def test_provider_oauth_api(redirect):
    class Provider(BaseProvider):
        @classmethod
        async def get_login_ui(cls):
            return {"start": "Continue"}

        @classmethod
        def create_oauth_login_handler(cls, config):
            assert config == {"region": "test"}
            return ExampleLogin(redirect)

    manager = LoginSessionManager()
    providers = SimpleNamespace(
        get_provider_class=lambda name: Provider if name == "example" else BaseProvider,
        get_manifest=lambda name: {"login_method": "oauth"} if name == "example" else {},
        get_schema=lambda name: {"provider_config": []},
    )
    app = FastAPI()
    lifecycle = SimpleNamespace(
        provider_manager=providers, login_session_manager=manager
    )
    ProvidersRoutes(app, lifecycle).register()
    base = "/api/providers/login/oauth"
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            assert (await client.post(base + "/example", json={})).status_code in (
                401,
                403,
            )
            app.dependency_overrides[require_auth] = lambda: True
            schema = (await client.get("/api/providers/schema/example")).json()
            assert schema["login_method"] == "oauth"
            assert schema["login_ui"] == {"start": "Continue"}
            other = (await client.get("/api/providers/schema/other")).json()
            assert other["login_ui"] is None
            assert (await client.post(base + "/other", json={})).status_code == 400
            data = (
                await client.post(
                    base + "/example", json={"config": {"region": "test"}}
                )
            ).json()
            path = f"{base}/session/{data['session_id']}"
            assert (await client.post(path, json={})).json()["status"] == "pending"
            assert (
                await client.post(path, json={"callback_url": "wrong"})
            ).status_code == 400
            state = parse_qs(urlsplit(data["authorization_url"]).query)["state"][0]
            callback = f"{redirect}?code=code&state={state}"
            result = (await client.post(path, json={"callback_url": callback})).json()
            assert result["status"] == "confirmed"
            assert result["config_patch"] == {
                "access_token": "token",
                "refresh_token": "refresh",
            }
            assert (await client.delete(path)).is_success
            assert (await client.post(path, json={})).status_code == 404
    finally:
        await manager.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("uri", "separator"),
    [
        ("https://example.org/callback", "?"),
        ("https://example.org/callback?tenant=demo", "&"),
        ("example-app:/callback", "?"),
        ("http://localhost:1455/callback", "?"),
    ],
)
async def test_provider_controls_redirect_without_opening_listener(
    uri, separator, monkeypatch
):
    handler = ExampleLogin(uri)

    async def unexpected_listener():
        pytest.fail("No listener requested")

    monkeypatch.setattr(handler, "_start_local_listener", unexpected_listener)
    manager = LoginSessionManager()
    try:
        sid, started = await manager.start(handler)
        assert not started.listening
        params = parse_qs(urlsplit(started.authorization_url).query)
        assert params["redirect_uri"] == [uri]
        suffix = f"{separator}state={params['state'][0]}&code=abc"
        with pytest.raises(ValueError, match="redirect URI"):
            await manager.poll(sid, callback_url=uri + "-other" + suffix)
        assert (await manager.poll(sid)).status == "pending"
        result = await manager.poll(sid, callback_url=uri + suffix)
        assert result.status == "confirmed"
    finally:
        await manager.close()


@pytest.mark.asyncio
async def test_remote_redirect_cannot_bind_local_port():
    handler = ExampleLogin("https://example.org/callback", listen_locally=True)
    with pytest.raises(ValueError, match="Local listener"):
        await LoginSessionManager().start(handler)
