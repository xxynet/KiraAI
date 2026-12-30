from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import FastAPI, HTTPException, Request

from core.config.default import DEFAULT_CONFIG
from webui.login_security import LoginSecurity
from webui.models import TokenLoginRequest
from webui.routes import auth as auth_routes
from webui.routes.auth import AuthRoutes


LIMITS = DEFAULT_CONFIG["security"]["login_rate_limit"]


def test_security_defaults_for_empty_and_partial_configuration():
    defaults = DEFAULT_CONFIG["security"]
    assert LoginSecurity.model_validate({}).model_dump() == defaults
    policy = LoginSecurity.model_validate({"login_rate_limit": {"max_failures": 2}})
    assert policy.login_rate_limit.model_dump() == {
        **defaults["login_rate_limit"],
        "max_failures": 2,
    }
    assert not policy.trust_proxy_headers


def make_routes(token="secret-token"):
    app = FastAPI()
    app.state.access_token = token
    app.state.disable_auth = False
    return AuthRoutes(app, None, token, Path(".")), app


def make_request(app, host="203.0.113.10"):
    return SimpleNamespace(app=app, client=SimpleNamespace(host=host))


@pytest.fixture
def clock(monkeypatch):
    state = {"now": 1000.0}
    monkeypatch.setattr(auth_routes, "monotonic", lambda: state["now"])
    return state


async def fail_login(routes, request, token="wrong"):
    with pytest.raises(HTTPException) as exc_info:
        await routes.token_login(TokenLoginRequest(access_token=token), request)
    return exc_info.value


@pytest.mark.anyio
async def test_login_rejects_non_ascii_token():
    routes, app = make_routes()
    assert (
        await fail_login(routes, make_request(app), "中文令牌123")
    ).status_code == 401


@pytest.mark.anyio
async def test_login_failures_are_rate_limited_per_client(clock):
    routes, app = make_routes()
    request = make_request(app)

    for _ in range(LIMITS["max_failures"]):
        assert (await fail_login(routes, request)).status_code == 401

    limited = await fail_login(routes, request)
    assert limited.status_code == 429
    assert limited.headers["Retry-After"] == "60"

    with patch.object(auth_routes, "_tokens_match") as compare:
        blocked = await fail_login(routes, request, "secret-token")
        assert blocked.status_code == 429
        assert blocked.headers == limited.headers
        compare.assert_not_called()

    # Another client still gets ordinary 401s.
    assert (
        await fail_login(routes, make_request(app, host="198.51.100.7"))
    ).status_code == 401

    clock["now"] = 1059.5
    assert (await fail_login(routes, request)).status_code == 429

    clock["now"] = 1060.0
    assert (await fail_login(routes, request)).status_code == 401


@pytest.mark.anyio
async def test_login_failures_are_rate_limited_across_many_clients(clock):
    routes, app = make_routes()

    hosts = LIMITS["global_max_failures"] // LIMITS["max_failures"]
    for index in range(hosts):
        request = make_request(app, host=f"198.51.100.{index + 1}")
        for _ in range(LIMITS["max_failures"]):
            assert (await fail_login(routes, request)).status_code == 401

    limited = await fail_login(routes, make_request(app, host="203.0.113.99"))
    assert limited.status_code == 429
    assert limited.headers["Retry-After"] == "60"

    request = make_request(app, host="203.0.113.99")
    blocked = await fail_login(routes, request, "secret-token")
    assert blocked.status_code == 429
    assert blocked.headers == limited.headers

    clock["now"] += LIMITS["window_seconds"]
    response = await routes.token_login(
        TokenLoginRequest(access_token="secret-token"), request
    )
    assert "kira_token=" in response.headers["set-cookie"]


@pytest.mark.anyio
async def test_retry_after_covers_both_failure_budgets(clock):
    routes, app = make_routes()
    first = make_request(app, host="203.0.113.10")
    for _ in range(LIMITS["max_failures"]):
        assert (await fail_login(routes, first)).status_code == 401

    clock["now"] = 1050.0
    extra = LIMITS["global_max_failures"] - LIMITS["max_failures"]
    for index in range(extra):
        request = make_request(app, host=f"198.51.100.{index + 1}")
        assert (await fail_login(routes, request)).status_code == 401

    clock["now"] = 1055.0
    limited = await fail_login(routes, first)
    assert limited.status_code == 429
    assert limited.headers["Retry-After"] == "5"


@pytest.mark.anyio
async def test_retry_after_waits_for_the_later_of_the_two_windows(clock):
    routes, app = make_routes()

    # Global window starts first...
    for index in range(LIMITS["global_max_failures"] - LIMITS["max_failures"]):
        assert (
            await fail_login(routes, make_request(app, host=f"198.51.100.{index + 1}"))
        ).status_code == 401

    # ...the per-client window starts ten seconds later.
    clock["now"] = 1010.0
    first = make_request(app, host="203.0.113.10")
    for _ in range(LIMITS["max_failures"]):
        assert (await fail_login(routes, first)).status_code == 401

    clock["now"] = 1015.0
    limited = await fail_login(routes, first)
    assert limited.status_code == 429
    # The client bucket clears at 1070, the global one at 1060: report the later.
    assert limited.headers["Retry-After"] == "55"


@pytest.mark.anyio
async def test_successful_login_clears_failure_budget(clock):
    routes, app = make_routes()
    request = make_request(app)

    for _ in range(LIMITS["max_failures"] - 1):
        assert (await fail_login(routes, request)).status_code == 401

    response = await routes.token_login(
        TokenLoginRequest(access_token="secret-token"), request
    )
    assert "kira_token=" in response.headers["set-cookie"]

    for _ in range(LIMITS["max_failures"] - 1):
        assert (await fail_login(routes, request)).status_code == 401


@pytest.mark.anyio
async def test_login_security_changes_apply_without_restart(clock):
    routes, app = make_routes()
    security = deepcopy(DEFAULT_CONFIG["security"])
    routes.lifecycle = SimpleNamespace(kira_config={"security": security})
    limit = security["login_rate_limit"]
    limit.update(
        window_seconds=7, max_failures=1, global_enabled=False, global_max_failures=1
    )
    first, other = make_request(app), make_request(app, "203.0.113.11")
    assert (await fail_login(routes, first)).status_code == 401
    assert (await fail_login(routes, first)).headers["Retry-After"] == "7"
    assert (await fail_login(routes, other)).status_code == 401
    clock["now"] += 7
    assert (await fail_login(routes, first)).status_code == 401
    limit["enabled"] = False
    for _ in range(3):
        assert (await fail_login(routes, first)).status_code == 401
    limit.update(enabled=True, global_enabled=True)
    assert (await fail_login(routes, first)).status_code == 401
    assert (await fail_login(routes, other)).status_code == 429


@pytest.mark.parametrize(
    "enabled,proxies,peer,xff,real,expected",
    [
        (False, ["127.0.0.1"], "127.0.0.1", "192.0.2.1", "192.0.2.2", "127.0.0.1"),
        (True, [], "127.0.0.1", "192.0.2.1", None, "127.0.0.1"),
        (True, ["127.0.0.1"], "192.0.2.3", "192.0.2.1", "192.0.2.2", "192.0.2.3"),
        (True, ["127.0.0.1"], "127.0.0.1", None, "192.0.2.2", "192.0.2.2"),
        (True, ["127.0.0.1"], "127.0.0.1", "invalid", "192.0.2.2", "127.0.0.1"),
        (
            True,
            ["127.0.0.1", "10.0.0.0/8"],
            "127.0.0.1",
            "192.0.2.1, 192.0.2.4, 10.0.0.1",
            "192.0.2.2",
            "192.0.2.4",
        ),
        (True, ["::1"], "::1", "2001:db8::1", None, "2001:db8::1"),
    ],
)
def test_login_client_address(enabled, proxies, peer, xff, real, expected):
    security = LoginSecurity.model_validate(
        {
            **DEFAULT_CONFIG["security"],
            "trust_proxy_headers": enabled,
            "trusted_proxies": proxies,
        }
    )
    headers = [
        (name, value.encode())
        for name, value in [(b"x-forwarded-for", xff), (b"x-real-ip", real)]
        if value
    ]
    request = Request({"type": "http", "client": (peer, 1234), "headers": headers})
    assert security.client_key(request) == expected


@pytest.mark.anyio
async def test_webui_keeps_socket_peer(monkeypatch):
    from unittest.mock import AsyncMock
    from webui.app import KiraWebUI

    monkeypatch.setenv("FORWARDED_ALLOW_IPS", "*")
    ui = SimpleNamespace(app=FastAPI(), is_prod=True, lifecycle=SimpleNamespace())
    with patch("webui.app.uvicorn.Server.serve", new_callable=AsyncMock):
        await KiraWebUI.run(ui, "127.0.0.1", 5267)
    assert ui.server.config.proxy_headers is False


@pytest.mark.anyio
async def test_proxy_policy_controls_login_buckets(clock):
    routes, app = make_routes()
    security = deepcopy(DEFAULT_CONFIG["security"])
    security["login_rate_limit"]["max_failures"] = 1
    routes.lifecycle = SimpleNamespace(kira_config={"security": security})

    def forwarded(ip):
        return Request(
            {
                "type": "http",
                "app": app,
                "client": ("127.0.0.1", 1234),
                "headers": [(b"x-forwarded-for", ip)],
            }
        )

    first = forwarded(b"192.0.2.1")
    second = forwarded(b"192.0.2.2")
    assert (await fail_login(routes, first)).status_code == 401
    assert (await fail_login(routes, second)).status_code == 429

    security.update(trust_proxy_headers=True, trusted_proxies=["127.0.0.1"])
    assert (await fail_login(routes, first)).status_code == 401
    assert (await fail_login(routes, second)).status_code == 401
    assert (
        await fail_login(routes, forwarded(b"192.0.2.3, 192.0.2.1"))
    ).status_code == 429
