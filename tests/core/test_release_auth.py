import asyncio
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI

from core.utils import github_api
from core.utils.github import GitHubAuthorization, get_github_connection
from core.utils.github_credentials import GitHubCredentials
from webui.routes.github import GitHubRoutes

REPO = ("KiraAI-Dev", "KiraAI")


@pytest.fixture
def connection(tmp_path):
    get_github_connection.cache_clear()
    service = GitHubRoutes(FastAPI(), SimpleNamespace()).connection
    service.credentials = GitHubCredentials(tmp_path)
    service.authorization = GitHubAuthorization(
        flow_id="",
        device_code="",
        expires_at=time.monotonic() + 600,
        user={"login": "tester"},
        access_token="test-token",
    )
    yield service
    get_github_connection.cache_clear()


@pytest.fixture
def requests(monkeypatch):
    calls = []
    replies = []

    def handler(request):
        calls.append((request.url.host, request.headers.get("Authorization")))
        return replies.pop(0)

    client = httpx.AsyncClient
    monkeypatch.setattr(
        github_api.httpx,
        "AsyncClient",
        lambda **kwargs: client(transport=httpx.MockTransport(handler), **kwargs),
    )
    return calls, replies


@pytest.mark.asyncio
@pytest.mark.parametrize("state", ["pending", "expired", "refresh_failed", "corrupt"])
async def test_unavailable_login_uses_public_metadata(connection, requests, state):
    calls, replies = requests
    account = connection.authorization
    if state == "pending":
        account.user = None
    elif state == "expired":
        account.expires_at = time.monotonic() - 1
    elif state == "refresh_failed":
        account.expires_at = time.monotonic() + 10
        account.refresh_token = "refresh"
        account.refresh_expires_at = time.monotonic() + 600
        connection.request = AsyncMock(return_value=httpx.Response(503))
    else:
        connection.authorization = None
        connection.credentials.path.write_bytes(b"invalid")

    replies.append(httpx.Response(200, json=[]))
    assert await github_api.get_all_releases(*REPO) == []
    assert calls == [("api.github.com", None)]
    if state == "corrupt":
        assert connection.credentials.path.read_bytes() == b"invalid"


@pytest.mark.asyncio
async def test_shared_login_refresh_and_disconnect(connection, requests):
    calls, replies = requests
    connection.authorization.expires_at = time.monotonic() + 10
    connection.authorization.refresh_token = "refresh"
    connection.authorization.refresh_expires_at = time.monotonic() + 600
    connection.request = AsyncMock(
        return_value=httpx.Response(
            200, json={"access_token": "rotated", "refresh_token": "next"}
        )
    )
    replies.extend([httpx.Response(200, json={}), httpx.Response(200, json={})])
    await asyncio.gather(
        github_api.get_latest_release(*REPO),
        github_api.get_release_assets(*REPO, "v1"),
    )
    connection.request.assert_awaited_once()
    replies.extend(
        [httpx.Response(200, json=[{"tag_name": "v1"}]), httpx.Response(200, json=[])]
    )
    await github_api.get_all_releases(*REPO, per_page=1)
    assert calls == [("api.github.com", "Bearer rotated")] * 4
    await connection.disconnect()
    replies.append(httpx.Response(200, json=[]))
    await github_api.get_all_releases(*REPO)
    assert calls[-1] == ("api.github.com", None)


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [401, 403])
async def test_auth_rejection_retries_anonymously_for_remaining_pages(
    connection, requests, status
):
    calls, replies = requests
    replies.extend(
        [
            httpx.Response(status, json={"message": "Access denied"}),
            httpx.Response(200, json=[{"tag_name": "v1"}]),
            httpx.Response(200, json=[]),
        ]
    )
    result = await github_api.get_all_releases(*REPO, per_page=1)
    assert result[0]["tag_name"] == "v1"
    assert [auth for _, auth in calls] == ["Bearer test-token", None, None]


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [403, 429])
async def test_rate_limit_does_not_trigger_anonymous_retry(
    connection, requests, status
):
    calls, replies = requests
    replies.append(httpx.Response(status, headers={"X-RateLimit-Remaining": "0"}))
    with pytest.raises(httpx.HTTPStatusError):
        await github_api.get_all_releases(*REPO)
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_auth_across_repos_but_not_cross_origin_redirects_or_downloads(
    connection, requests
):
    calls, replies = requests
    replies.extend(
        [
            httpx.Response(
                301,
                headers={"Location": "https://api.github.com/repositories/1/releases"},
            ),
            httpx.Response(302, headers={"Location": "https://mirror.test/releases"}),
            httpx.Response(200, json=[]),
            httpx.Response(200, json=[]),
            httpx.Response(200, content=b"asset"),
        ]
    )
    await github_api.get_all_releases(*REPO)
    await github_api.get_all_releases("other", "repo")
    await github_api.download_asset("https://mirror.test/asset")
    assert calls == [
        ("api.github.com", "Bearer test-token"),
        ("api.github.com", "Bearer test-token"),
        ("mirror.test", None),
        ("api.github.com", "Bearer test-token"),
        ("mirror.test", None),
    ]
