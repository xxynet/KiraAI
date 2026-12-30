import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException

from core.adapter.adapter_info import AdapterInfo
from core.adapter.context import AdapterContext
from core.adapter.src.bilibili import qr_login as bili
from core.adapter.src.qq_official.qr_login import QQOfficialQRCodeLoginHandler
from core.adapter.src.weixin_oc.qr_login import WeixinOCQRCodeLoginHandler
from core.adapter.src.weixin_oc.weixin_oc import WeixinOCAdapter
from core.auth import (
    LoginPollResult,
    LoginSessionManager,
    QRCodeLoginHandler,
    QRCodeLoginStartResult,
)
from webui.models import QRCodeLoginStartRequest
from webui.routes.adapters import AdaptersRoutes


@pytest.mark.asyncio
async def test_qq_official_qrcode_handler_returns_config_patch():
    calls = []

    async def post_binding_json(path, payload):
        calls.append((path, payload))
        if path == "/lite/create_bind_task":
            return {"task_id": "task-id"}
        return {
            "status": 2,
            "bot_appid": "app-id",
            "bot_encrypt_secret": "encrypted-secret",
            "user_openid": "scanner-openid",
        }

    handler = QQOfficialQRCodeLoginHandler(
        {"permission_mode": "allow_list", "user_allow_list": ["existing"]},
        bind_host="q.qq.com",
        generate_bind_key=lambda: "bind-key",
        post_binding_json=post_binding_json,
        decrypt_secret=lambda encrypted, key: f"secret:{encrypted}:{key}",
    )

    started = await handler.start()
    result = await handler.poll()

    assert started.qr_content == (
        "https://q.qq.com/qqbot/openclaw/connect.html?task_id=task-id&_wv=2"
    )
    assert started.poll_interval == 2
    assert result.status == "confirmed"
    assert result.config_patch == {
        "app_id": "app-id",
        "app_secret": "secret:encrypted-secret:bind-key",
        "user_allow_list": ["existing", "scanner-openid"],
    }
    assert calls == [
        ("/lite/create_bind_task", {"key": "bind-key"}),
        ("/lite/poll_bind_result", {"task_id": "task-id"}),
    ]


@pytest.mark.asyncio
async def test_weixin_oc_qrcode_handler_returns_config_patch(monkeypatch):
    handler = WeixinOCQRCodeLoginHandler({})
    responses = [
        {"qrcode": "qr-id", "qrcode_img_content": "weixin-login-content"},
        {
            "status": "confirmed",
            "bot_token": "bot-token",
            "ilink_bot_id": "account-id",
            "baseurl": "https://example.weixin.test/",
        },
    ]
    closed = 0

    async def request_json(*args, **kwargs):
        return responses.pop(0)

    async def close():
        nonlocal closed
        closed += 1

    monkeypatch.setattr(handler.client, "request_json", request_json)
    monkeypatch.setattr(handler.client, "close", close)

    started = await handler.start()
    result = await handler.poll()

    assert started.qr_content == "weixin-login-content"
    assert started.poll_interval == 1
    assert result.status == "confirmed"
    assert result.config_patch == {
        "weixin_oc_token": "bot-token",
        "weixin_oc_account_id": "account-id",
        "weixin_oc_base_url": "https://example.weixin.test",
    }
    assert closed == 2


@pytest.mark.asyncio
async def test_weixin_oc_empty_token_does_not_start_adapter(monkeypatch):
    adapter = WeixinOCAdapter(
        AdapterContext(
            info=AdapterInfo(
                adapter_id="weixin-oc-test",
                enabled=True,
                name="weixin_oc",
                platform="weixin_oc",
                config={},
            ),
            event_queue=asyncio.Queue(),
        )
    )
    run_loop_started = False

    async def fake_run_loop():
        nonlocal run_loop_started
        run_loop_started = True

    monkeypatch.setattr(adapter, "_run_loop", fake_run_loop)

    with pytest.raises(ValueError, match="token is required"):
        await adapter.start()
    await asyncio.sleep(0)

    assert adapter.token is None
    assert not run_loop_started
    await adapter.client.close()


class _FakeQRCodeLoginHandler(QRCodeLoginHandler):
    def __init__(self):
        self.closed = False

    async def start(self):
        return QRCodeLoginStartResult(
            qr_content="test-content",
            poll_interval=3,
            expires_in=120,
        )

    async def poll(self):
        return LoginPollResult(
            status="confirmed",
            config_patch={"token": "filled"},
        )

    async def close(self):
        self.closed = True


@pytest.mark.asyncio
async def test_adapter_routes_manage_qrcode_login_session():
    handler = _FakeQRCodeLoginHandler()

    class FakeAdapter:
        @classmethod
        def create_qrcode_login_handler(cls, config):
            assert config == {"existing": "value"}
            return handler

    class FakeAdapterManager:
        @staticmethod
        def get_manifest(platform):
            assert platform == "fake"
            return {"login_method": "qrcode"}

        @staticmethod
        def get_adapter_class(platform):
            assert platform == "fake"
            return FakeAdapter

    routes = AdaptersRoutes(
        None,
        SimpleNamespace(
            adapter_manager=FakeAdapterManager(),
            login_session_manager=LoginSessionManager(),
        ),
    )

    started = await routes.start_qrcode_login(
        "fake",
        QRCodeLoginStartRequest(config={"existing": "value"}),
    )
    polled = await routes.poll_qrcode_login(started["session_id"])

    assert started["qrcode_image"].startswith("data:image/svg+xml;base64,")
    assert started["poll_interval"] == 3
    assert polled == {
        "status": "confirmed",
        "config_patch": {"token": "filled"},
        "message": "",
    }
    assert handler.closed
    assert await routes.poll_qrcode_login(started["session_id"]) == polled
    await routes.cancel_qrcode_login(started["session_id"])
    with pytest.raises(HTTPException) as error:
        await routes.poll_qrcode_login(started["session_id"])
    assert error.value.status_code == 404


@pytest.mark.parametrize("platform", ["qq_official", "weixin_oc", "bilibili"])
def test_qrcode_login_manifest_matches_adapter_factory(platform):
    adapter_root = Path(__file__).parents[2] / "core" / "adapter" / "src" / platform
    manifest = json.loads((adapter_root / "manifest.json").read_text(encoding="utf-8"))

    assert manifest["login_method"] == "qrcode"


@pytest.mark.asyncio
async def test_bilibili_qrcode_login(monkeypatch):
    async def get_buvid():
        return "device", "device4"

    def respond(request):
        if request.url.path.endswith("/generate"):
            return httpx.Response(
                200, json={"code": 0, "data": {"qrcode_key": "key", "url": "scan"}}
            )
        assert request.url.params["qrcode_key"] == "key"
        return httpx.Response(
            200,
            headers=[
                ("set-cookie", "SESSDATA=session"),
                ("set-cookie", "bili_jct=csrf"),
            ],
            json={"code": 0, "data": {"code": 0, "refresh_token": "refresh"}},
        )

    monkeypatch.setattr(bili, "get_bilibili_client", lambda: None)
    monkeypatch.setattr(bili.network, "get_buvid", get_buvid)
    manager = LoginSessionManager()
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        handler = bili.BiliBiliQRCodeLoginHandler(http_client=client)
        session_id, started = await manager.start(handler)
        result = await manager.poll(session_id)
        await manager.close()
        assert not client.cookies
    assert started.qr_content == "scan"
    assert result.status == "confirmed"
    assert result.config_patch["sessdata"] == "session"
    assert result.config_patch["bili_jct"] == "csrf"
    assert result.config_patch["ac_time_value"] == "refresh"


@pytest.mark.asyncio
async def test_routes_preserve_local_and_platform_expiry_messages():
    manager = LoginSessionManager()
    routes = AdaptersRoutes(None, SimpleNamespace(login_session_manager=manager))
    session_id, _ = await manager.start(_FakeQRCodeLoginHandler())
    manager._sessions[session_id].expires_at = 0
    assert await routes.poll_qrcode_login(session_id) == {
        "status": "expired",
        "config_patch": {},
        "message": "QR code expired",
    }

    class ExpiredHandler(_FakeQRCodeLoginHandler):
        async def poll(self):
            return LoginPollResult(status="expired")

    session_id, _ = await manager.start(ExpiredHandler())
    assert (await routes.poll_qrcode_login(session_id))["message"] == ""
    await manager.close()
