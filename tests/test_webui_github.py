import asyncio
import time
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from core.utils.github import (
    GITHUB_CLIENT_ID,
    GitHubAuthorization,
    GitHubConnection,
    GitHubError,
    repository_path,
)
from core.utils.github_credentials import GitHubCredentials
from webui.routes.auth import require_auth
from webui.routes.github import GitHubRoutes


def response(status=200, **data):
    return httpx.Response(status, json=data)


@pytest.fixture
def connection(tmp_path):
    service = GitHubConnection(GitHubCredentials(tmp_path / "data" / "github"))
    service.request = AsyncMock()
    return service


def connected_authorization(connection):
    connection.authorization = GitHubAuthorization(
        flow_id="flow",
        device_code="",
        expires_at=time.monotonic() + 100,
        access_token="private-token",
        user={
            "login": "octocat",
            "avatar_url": "https://avatars.githubusercontent.com/u/1",
        },
    )


@pytest.mark.parametrize(
    "url",
    [
        "https://github.com/owner/repo.git",
        "https://www.github.com/owner/repo/tree/main",
        "http://github.com/owner/repo",
    ],
)
def test_repository_normalization(url):
    assert repository_path(url) == "owner/repo"


@pytest.mark.parametrize(
    "url",
    [
        "https://github.com.evil.test/owner/repo",
        "https://evil.test/github.com/owner/repo",
        "https://github.com@evil.test/owner/repo",
        "https://user@github.com/owner/repo",
        "https://github.com:9999/owner/repo",
        "file:///owner/repo",
        "https://github.com/owner",
        "https://github.com/owner/repo%2Fetc",
        "https://github.com/owner/.git",
        "https://github.com/owner/..",
    ],
)
def test_invalid_repository_destinations(url):
    with pytest.raises((GitHubError, ValueError)):
        repository_path(url)


@pytest.mark.asyncio
async def test_device_flow_keeps_credentials_server_side_and_obeys_poll_interval(
    connection,
):
    connection.request.side_effect = [
        response(
            device_code="private-device",
            user_code="ABCD-EFGH",
            expires_in=900,
            interval=5,
        ),
        response(error="authorization_pending"),
        response(error="slow_down"),
        response(
            access_token="private-token",
            expires_in=3600,
            refresh_token="private-refresh",
        ),
        response(
            login="octocat", avatar_url="https://avatars.githubusercontent.com/u/1"
        ),
    ]
    started = await connection.start()
    assert "private-device" not in str(started)
    key = started["flow_id"]
    assert await connection.poll(key) == {"status": "pending", "interval": 5}
    assert connection.request.call_count == 1
    assert connection.request.call_args.kwargs["data"] == {
        "client_id": GITHUB_CLIENT_ID
    }
    authorization = connection.authorization
    authorization.next_poll = 0
    assert (await connection.poll(key))["interval"] == 5
    authorization.next_poll = 0
    assert (await connection.poll(key))["interval"] == 10
    authorization.next_poll = 0
    result = await connection.poll(key)
    assert result["user"]["login"] == "octocat"
    assert not any(
        secret in str(result) for secret in ["private-token", "private-refresh"]
    )
    assert authorization.access_token == "private-token"
    assert authorization.device_code == ""
    assert connection.request.call_args_list[-2].kwargs["data"] == {
        "client_id": GITHUB_CLIENT_ID,
        "device_code": "private-device",
        "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
    }
    assert 3590 < authorization.expires_at - time.monotonic() <= 3600
    assert connection.request.call_args.kwargs["token"] == "private-token"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error,code", [("access_denied", "denied"), ("expired_token", "expired")]
)
async def test_denied_and_expired_flows_are_removed(connection, error, code):
    connection.request.side_effect = [
        response(device_code="device", user_code="ABCD-EFGH", expires_in=900),
        response(error=error, error_description="Full upstream error"),
    ]
    key = (await connection.start())["flow_id"]
    connection.authorization.next_poll = 0
    with pytest.raises(GitHubError) as captured:
        await connection.poll(key)
    assert captured.value.code == code
    assert captured.value.message == "Full upstream error"
    assert connection.authorization is None


@pytest.mark.asyncio
async def test_shared_connection_expiry_and_disconnect(connection):
    connected_authorization(connection)
    assert (await connection.current()).user["login"] == "octocat"
    connection.authorization.expires_at = 0
    with pytest.raises(GitHubError, match="expired"):
        await connection.current()
    assert connection.authorization is None
    connected_authorization(connection)
    await connection.disconnect()
    assert connection.authorization is None


@pytest.mark.asyncio
async def test_cancel_during_oauth_response_does_not_restore_session(connection):
    started = asyncio.Event()
    release = asyncio.Event()
    connected_authorization(connection)
    authorization = connection.authorization
    authorization.user = None
    authorization.access_token = ""

    async def request(method, path, **kwargs):
        if path.endswith("/access_token"):
            started.set()
            await release.wait()
            return response(access_token="private-token")
        return response(login="octocat", avatar_url="avatar")

    connection.request = request
    task = asyncio.create_task(connection.poll("flow"))
    await started.wait()
    await connection.disconnect()
    release.set()
    with pytest.raises(GitHubError):
        await task
    assert connection.authorization is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "starred,status,method,expected",
    [
        (True, 204, "PUT", True),
        (False, 204, "DELETE", False),
    ],
)
async def test_star_uses_current_users_identity(
    connection, starred, status, method, expected
):
    connected_authorization(connection)
    connection.request.return_value = response(status)
    assert await connection.star("https://github.com/author/plugin.git", starred) == {
        "starred": expected
    }
    connection.request.assert_awaited_once_with(
        method, "/user/starred/author/plugin", token="private-token"
    )


@pytest.mark.asyncio
async def test_revoked_github_token_removes_connection_without_webui_401(connection):
    connected_authorization(connection)
    connection.request.return_value = response(401, message="Bad credentials")
    with pytest.raises(GitHubError) as captured:
        await connection.star("https://github.com/author/plugin", True)
    assert captured.value.status == 409
    assert captured.value.code == "disconnected"
    assert connection.authorization is None


@pytest.mark.asyncio
async def test_github_permission_errors_preserve_upstream_message(connection):
    connected_authorization(connection)
    connection.request.return_value = response(
        403, message="Resource not accessible by integration"
    )
    with pytest.raises(GitHubError) as captured:
        await connection.star("https://github.com/author/plugin", True)
    assert captured.value.code == "permission"
    assert captured.value.message == "Resource not accessible by integration"


def test_routes_require_webui_auth_and_do_not_return_tokens(monkeypatch, tmp_path):
    app = FastAPI()
    routes = GitHubRoutes(app)
    routes.connection = GitHubConnection(
        GitHubCredentials(tmp_path / "data" / "github")
    )
    routes.register()
    client = TestClient(app)
    assert client.get("/api/github/status").status_code == 401
    assert (
        client.post("/api/github/device", json={"client_id": "client"}).status_code
        == 401
    )
    assert (
        client.put(
            "/api/github/star", json={"repo": "https://github.com/a/b", "starred": True}
        ).status_code
        == 401
    )
    app.dependency_overrides[require_auth] = lambda: "admin"
    monkeypatch.setenv("KIRAAI_GITHUB_CLIENT_ID", "configured-client")
    routes.connection.request = AsyncMock(
        return_value=response(
            device_code="secret-device", user_code="ABCD-EFGH", expires_in=900
        )
    )
    started = client.post("/api/github/device", json={"client_id": "browser-override"})
    assert started.status_code == 200
    assert (
        routes.connection.request.call_args.kwargs["data"]["client_id"]
        == GITHUB_CLIENT_ID
        == "Iv23limZO733MNXsDFfP"
    )
    assert routes.connection.request.call_args.kwargs["data"] == {
        "client_id": GITHUB_CLIENT_ID
    }
    assert "secret-device" not in started.text
    flow_id = started.json()["flow_id"]
    assert flow_id
    authorization = routes.connection.authorization
    authorization.access_token = "secret-token"
    authorization.user = {"login": "octocat", "avatar_url": "avatar"}
    status = client.get("/api/github/status")
    assert status.json()["user"]["login"] == "octocat"
    assert status.headers["cache-control"] == "no-store"
    assert "secret-token" not in status.text
    assert (
        client.get(
            "/api/github/status", headers={"Authorization": "Bearer other-login"}
        ).json()
        == status.json()
    )
    assert client.delete("/api/github/connection").status_code == 200
    assert routes.connection.authorization is None


@pytest.mark.asyncio
async def test_authenticated_http_never_uses_download_mirrors_or_redirects(monkeypatch):
    original_client = httpx.AsyncClient
    seen = []

    async def handle(request):
        seen.append(request)
        return httpx.Response(204)

    def client(**kwargs):
        assert kwargs["timeout"] == 15
        assert kwargs["follow_redirects"] is False
        return original_client(transport=httpx.MockTransport(handle), **kwargs)

    monkeypatch.setattr("core.utils.github.httpx.AsyncClient", client)
    await GitHubConnection().request("PUT", "/user/starred/a/b", token="private-token")
    assert str(seen[0].url) == "https://api.github.com/user/starred/a/b"
    assert seen[0].headers["Authorization"] == "Bearer private-token"
    assert seen[0].headers["Content-Length"] == "0"


async def authorize(connection):
    connection.request.side_effect = [
        response(device_code="private-device", user_code="ABCD-EFGH", expires_in=900),
        response(access_token="private-token", expires_in=3600),
        response(login="octocat", avatar_url="avatar"),
    ]
    flow_id = (await connection.start())["flow_id"]
    assert not connection.credentials.directory.exists()
    connection.authorization.next_poll = 0
    await connection.poll(flow_id)
    return flow_id


@pytest.mark.asyncio
async def test_credentials_use_shared_directory_and_restore_without_browser_state(
    connection,
):
    await authorize(connection)
    blob = connection.credentials.path.read_bytes()
    assert all(
        value not in blob for value in [b"private-token", b"octocat", b"access_token"]
    )
    assert connection.credentials.path.suffix == ".key"
    assert len(connection.credentials.master_path.read_bytes()) == 32
    restored = GitHubConnection(connection.credentials)
    authorization = await restored.current()
    assert authorization.access_token == "private-token"
    assert authorization.user["login"] == "octocat"
    assert 3590 < authorization.expires_at - time.monotonic() <= 3600
    restored.request = AsyncMock(
        return_value=response(data={"r0": {"viewerHasStarred": True}})
    )
    assert (await restored.star_statuses(["https://github.com/a/b"]))["results"] == {
        "https://github.com/a/b": {"starred": True}
    }
    assert restored.request.call_args.args == ("POST", "/graphql")
    assert restored.request.call_args.kwargs["token"] == "private-token"


@pytest.mark.asyncio
async def test_shared_credentials_disconnect_without_browser_identity(connection):
    await authorize(connection)
    restored = GitHubConnection(connection.credentials)
    assert (await restored.current()).user["login"] == "octocat"
    await restored.disconnect()
    assert not connection.credentials.path.exists()
    with pytest.raises(GitHubError, match="disconnected"):
        await GitHubConnection(connection.credentials).current()


@pytest.mark.asyncio
@pytest.mark.parametrize("damage", ["ciphertext", "master", "missing_master", "format"])
async def test_corrupt_credentials_fail_without_silent_overwrite(connection, damage):
    await authorize(connection)
    path = connection.credentials.path
    if damage == "ciphertext":
        blob = path.read_bytes()
        path.write_bytes(blob[:-1] + bytes([blob[-1] ^ 1]))
    elif damage == "master":
        connection.credentials.master_path.write_bytes(b"x" * 32)
    elif damage == "missing_master":
        connection.credentials.master_path.unlink()
    else:
        path.write_bytes(b"invalid credential format")
    damaged = path.read_bytes()
    with pytest.raises(GitHubError) as captured:
        await GitHubConnection(connection.credentials).current()
    assert captured.value.code == "storage"
    assert path.read_bytes() == damaged


@pytest.mark.asyncio
async def test_expired_persisted_credentials_are_deleted(connection):
    await authorize(connection)
    payload = connection.credentials.load()
    payload["expires_at"] = time.time() - 1
    connection.credentials.save(payload)
    with pytest.raises(GitHubError, match="expired"):
        await GitHubConnection(connection.credentials).current()
    assert not connection.credentials.path.exists()


@pytest.mark.asyncio
async def test_revocation_deletes_persisted_credentials(connection):
    await authorize(connection)
    restored = GitHubConnection(connection.credentials)
    restored.request = AsyncMock(return_value=response(401))
    with pytest.raises(GitHubError, match="disconnected"):
        await restored.star("https://github.com/a/b", True)
    assert not connection.credentials.path.exists()
    assert restored.authorization is None


@pytest.mark.asyncio
async def test_write_failure_does_not_publish_connected_state(connection, monkeypatch):
    def fail(*args):
        raise OSError("disk full")

    monkeypatch.setattr(connection.credentials, "save", fail)
    with pytest.raises(GitHubError) as captured:
        await authorize(connection)
    assert captured.value.code == "storage"
    assert captured.value.message == "disk full"
    authorization = connection.authorization
    assert authorization.user is None
    assert not authorization.access_token


@pytest.mark.asyncio
async def test_disconnect_waits_for_save_and_removes_completed_file(
    connection, monkeypatch
):
    import threading

    started = threading.Event()
    release = threading.Event()
    original = connection.credentials.save

    def delayed(*args):
        started.set()
        assert release.wait(5)
        original(*args)

    monkeypatch.setattr(connection.credentials, "save", delayed)
    login = asyncio.create_task(authorize(connection))
    try:
        assert await asyncio.to_thread(started.wait, 5)
        logout = asyncio.create_task(connection.disconnect())
        await asyncio.sleep(0)
        assert not logout.done()
    finally:
        release.set()
    await login
    await logout
    assert connection.authorization is None
    assert not connection.credentials.path.exists()


def test_status_reports_storage_errors(tmp_path):
    app = FastAPI()
    routes = GitHubRoutes(app)
    routes.connection = GitHubConnection(
        GitHubCredentials(tmp_path / "data" / "github")
    )
    routes.register()
    app.dependency_overrides[require_auth] = lambda: "admin"
    routes.connection.credentials.directory.mkdir(parents=True)
    routes.connection.credentials.path.write_bytes(b"corrupt")
    result = TestClient(app).get("/api/github/status")
    assert result.status_code == 500
    assert result.json()["detail"]["code"] == "storage"


@pytest.mark.asyncio
async def test_missing_master_is_not_replaced_when_credentials_exist(connection):
    await authorize(connection)
    master = connection.credentials.master_path
    master.unlink()
    blob = connection.credentials.path.read_bytes()
    with pytest.raises(FileNotFoundError, match="master key is missing"):
        connection.credentials.save({"access_token": "another-token"})
    assert not master.exists()
    assert connection.credentials.path.read_bytes() == blob


@pytest.mark.asyncio
async def test_delete_failure_is_reported_and_connection_can_retry(
    connection, monkeypatch
):
    await authorize(connection)
    original = connection.credentials.delete

    def fail(*args):
        raise PermissionError("file is locked")

    monkeypatch.setattr(connection.credentials, "delete", fail)
    with pytest.raises(GitHubError) as captured:
        await connection.disconnect()
    assert captured.value.code == "storage"
    assert captured.value.message == "file is locked"
    assert connection.credentials.path.exists()
    assert connection.authorization is not None
    monkeypatch.setattr(connection.credentials, "delete", original)
    await connection.disconnect()
    assert not connection.credentials.path.exists()


def test_default_credentials_directory_and_fixed_filenames(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "core.utils.github_credentials.get_data_path", lambda: tmp_path / "data"
    )
    credentials = GitHubCredentials()
    assert credentials.path == tmp_path / "data" / "github" / "github.key"
    assert (
        credentials.master_path == tmp_path / "data" / "github" / ".github_master.key"
    )


@pytest.mark.asyncio
async def test_start_reuses_shared_login_without_reauthorizing_or_overwriting_file(
    connection,
):
    await authorize(connection)
    blob = connection.credentials.path.read_bytes()
    restored = GitHubConnection(connection.credentials)
    restored.request = AsyncMock()
    result = await restored.start()
    assert result == {
        "status": "connected",
        "user": {"login": "octocat", "avatar_url": "avatar"},
    }
    restored.request.assert_not_called()
    assert connection.credentials.path.read_bytes() == blob


@pytest.mark.asyncio
async def test_old_device_cancellation_does_not_remove_new_authorization(connection):
    connection.request.return_value = response(
        device_code="device", user_code="ABCD-EFGH", expires_in=900
    )
    old = (await connection.start())["flow_id"]
    new = (await connection.start())["flow_id"]
    assert new != old
    await connection.cancel(old)
    assert connection.authorization.flow_id == new
    with pytest.raises(GitHubError, match="disconnected"):
        await connection.poll(old)
    await connection.cancel(new)
    assert connection.authorization is None


@pytest.mark.asyncio
async def test_cancelling_completed_own_flow_removes_saved_credentials(connection):
    flow_id = await authorize(connection)
    await connection.cancel(flow_id)
    assert connection.authorization is None
    assert not connection.credentials.path.exists()


@pytest.mark.asyncio
async def test_old_star_response_cannot_disconnect_a_new_account(connection):
    started = asyncio.Event()
    release = asyncio.Event()
    connected_authorization(connection)

    async def request(*args, **kwargs):
        started.set()
        await release.wait()
        return response(401)

    connection.request = request
    task = asyncio.create_task(connection.star("https://github.com/a/b", True))
    await started.wait()
    await connection.disconnect()
    connected_authorization(connection)
    newer = connection.authorization
    release.set()
    with pytest.raises(GitHubError, match="disconnected"):
        await task
    assert connection.authorization is newer


def test_device_poll_and_cancel_routes_use_only_temporary_flow_id(tmp_path):
    app = FastAPI()
    routes = GitHubRoutes(app)
    routes.connection = GitHubConnection(
        GitHubCredentials(tmp_path / "data" / "github")
    )
    routes.register()
    client = TestClient(app)
    assert (
        client.post("/api/github/device/poll", json={"flow_id": "flow"}).status_code
        == 401
    )
    assert (
        client.delete("/api/github/device", params={"flow_id": "flow"}).status_code
        == 401
    )
    assert client.delete("/api/github/connection").status_code == 401
    app.dependency_overrides[require_auth] = lambda: "admin"
    routes.connection.request = AsyncMock(
        return_value=response(
            device_code="private-device", user_code="ABCD-EFGH", expires_in=900
        )
    )
    flow_id = client.post("/api/github/device").json()["flow_id"]
    assert (
        client.post("/api/github/device/poll", json={"flow_id": flow_id}).json()[
            "status"
        ]
        == "pending"
    )
    assert (
        client.delete("/api/github/device", params={"flow_id": "old-flow"}).status_code
        == 200
    )
    assert routes.connection.authorization is not None
    assert (
        client.delete("/api/github/device", params={"flow_id": flow_id}).status_code
        == 200
    )
    assert routes.connection.authorization is None
    assert client.post("/api/github/device/poll", json={}).status_code == 422
    assert client.delete("/api/github/device").status_code == 422


@pytest.mark.asyncio
async def test_star_batch_deduplicates_repositories_and_shares_cached_results(
    connection,
):
    connected_authorization(connection)
    connection.request.return_value = response(
        data={
            "r0": {"viewerHasStarred": True},
            "r1": {"viewerHasStarred": False},
        }
    )
    repos = [
        "https://github.com/A/B",
        "https://github.com/a/b.git",
        "https://github.com/c/d",
    ]
    result = await connection.star_statuses(repos)
    assert result["results"] == {
        repos[0]: {"starred": True},
        repos[1]: {"starred": True},
        repos[2]: {"starred": False},
    }
    assert (await connection.star_statuses(repos)) == result
    connection.request.assert_awaited_once()
    query = connection.request.call_args.kwargs["json"]["query"]
    assert query.count("viewerHasStarred") == 2
    assert "starredRepositories" not in query


@pytest.mark.asyncio
async def test_expired_star_cache_is_queried_again(connection):
    connected_authorization(connection)
    connection.authorization.stars["a/b"] = (False, 0)
    connection.request.return_value = response(data={"r0": {"viewerHasStarred": True}})
    assert (await connection.star_statuses(["https://github.com/a/b"]))["results"][
        "https://github.com/a/b"
    ] == {"starred": True}
    connection.request.assert_awaited_once()


@pytest.mark.asyncio
async def test_concurrent_star_reads_reuse_first_response(connection):
    connected_authorization(connection)
    started, release = asyncio.Event(), asyncio.Event()

    async def request(*args, **kwargs):
        started.set()
        await release.wait()
        return response(data={"r0": {"viewerHasStarred": True}})

    connection.request.side_effect = request
    first = asyncio.create_task(connection.star_statuses(["https://github.com/a/b"]))
    await started.wait()
    second = asyncio.create_task(connection.star_statuses(["https://github.com/a/b"]))
    release.set()
    assert await first == await second
    connection.request.assert_awaited_once()


@pytest.mark.asyncio
async def test_partial_graphql_error_does_not_cache_missing_repository_as_unstarred(
    connection,
):
    connected_authorization(connection)
    error = {"type": "NOT_FOUND", "path": ["r1"], "message": "Repository unavailable"}
    connection.request.return_value = response(
        data={"r0": {"viewerHasStarred": True}, "r1": None},
        errors=[error],
    )
    result = (
        await connection.star_statuses(
            ["https://github.com/a/b", "https://github.com/c/d"]
        )
    )["results"]
    assert result["https://github.com/a/b"] == {"starred": True}
    assert result["https://github.com/c/d"]["error"]["code"] == "api"
    assert (
        "Repository unavailable" in result["https://github.com/c/d"]["error"]["message"]
    )
    assert "c/d" not in connection.authorization.stars
    connection.request.return_value = response(data={"r0": {"viewerHasStarred": False}})
    result = (await connection.star_statuses(["https://github.com/c/d"]))["results"]
    assert result["https://github.com/c/d"] == {"starred": False}
    assert connection.request.await_count == 2


@pytest.mark.asyncio
async def test_graphql_rate_limit_leaves_all_states_unknown(connection):
    connected_authorization(connection)
    connection.request.return_value = response(
        errors=[
            {
                "type": "RATE_LIMITED",
                "message": "API rate limit exceeded",
            }
        ]
    )
    result = (await connection.star_statuses(["https://github.com/a/b"]))["results"]
    assert result["https://github.com/a/b"]["error"]["code"] == "rate_limit"
    assert not connection.authorization.stars


@pytest.mark.asyncio
async def test_star_mutation_updates_cache_and_failed_write_invalidates_it(connection):
    connected_authorization(connection)
    connection.request.return_value = response(204)
    repo = "https://github.com/a/b"
    await connection.star(repo, True)
    assert (await connection.star_statuses([repo]))["results"][repo] == {
        "starred": True
    }
    connection.request.assert_awaited_once()
    connection.request.return_value = response(500, message="Write failed")
    with pytest.raises(GitHubError):
        await connection.star(repo, False)
    assert "a/b" not in connection.authorization.stars


@pytest.mark.asyncio
async def test_inflight_read_cannot_overwrite_later_mutation(connection):
    connected_authorization(connection)
    started, release = asyncio.Event(), asyncio.Event()

    async def request(method, *args, **kwargs):
        if method == "POST":
            started.set()
            await release.wait()
            return response(data={"r0": {"viewerHasStarred": False}})
        return response(204)

    connection.request.side_effect = request
    repo = "https://github.com/a/b"
    read = asyncio.create_task(connection.star_statuses([repo]))
    await started.wait()
    write = asyncio.create_task(connection.star(repo, True))
    release.set()
    await read
    await write
    assert (await connection.star_statuses([repo]))["results"][repo] == {
        "starred": True
    }
    assert connection.request.await_count == 2


@pytest.mark.asyncio
async def test_stale_batch_cannot_publish_or_disconnect_new_account(connection):
    connected_authorization(connection)
    old = connection.authorization
    started, release = asyncio.Event(), asyncio.Event()

    async def request(*args, **kwargs):
        started.set()
        await release.wait()
        return response(401)

    connection.request.side_effect = request
    task = asyncio.create_task(connection.star_statuses(["https://github.com/a/b"]))
    await started.wait()
    await connection.disconnect()
    connected_authorization(connection)
    release.set()
    with pytest.raises(GitHubError, match="disconnected"):
        await task
    assert connection.authorization is not old
    assert not connection.authorization.stars


def test_batch_routes_auth_validation_and_cache_headers(tmp_path):
    app = FastAPI()
    routes = GitHubRoutes(app)
    routes.connection = GitHubConnection(GitHubCredentials(tmp_path / "github"))
    routes.register()
    client = TestClient(app)
    repo = "https://github.com/a/b"
    assert client.post("/api/github/stars", json={"repos": [repo]}).status_code == 401
    app.dependency_overrides[require_auth] = lambda: "admin"
    connected_authorization(routes.connection)
    routes.connection.request = AsyncMock(
        return_value=response(
            data={
                "r0": {"viewerHasStarred": False},
            }
        )
    )
    result = client.post("/api/github/stars", json={"repos": [repo]})
    assert result.status_code == 200
    assert result.headers["cache-control"] == "no-store"
    assert result.json() == {"results": {repo: {"starred": False}}}
    assert "private-token" not in result.text
    for repos in [[], [repo] * 51, [""], ["x" * 2049]]:
        assert (
            client.post("/api/github/stars", json={"repos": repos}).status_code == 422
        )
    assert (
        client.post(
            "/api/github/stars", json={"repos": ["https://evil.test/a/b"]}
        ).status_code
        == 400
    )


@pytest.mark.asyncio
async def test_graphql_http_request_uses_json(monkeypatch):
    original_client = httpx.AsyncClient
    seen = []

    async def handle(request):
        seen.append(request)
        return response(data={"r0": {"viewerHasStarred": False}})

    def client(**kwargs):
        return original_client(transport=httpx.MockTransport(handle), **kwargs)

    monkeypatch.setattr("core.utils.github.httpx.AsyncClient", client)
    service = GitHubConnection()
    connected_authorization(service)
    result = await service.star_statuses(["https://github.com/a/b"])
    assert result["results"]["https://github.com/a/b"] == {"starred": False}
    assert str(seen[0].url) == "https://api.github.com/graphql"
    assert seen[0].headers["Content-Type"] == "application/json"
    assert seen[0].headers["Authorization"] == "Bearer private-token"
    assert b"viewerHasStarred" in seen[0].content


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "payload", [{"data": [], "errors": ["invalid"]}, {"errors": [{"path": 42}]}]
)
async def test_malformed_graphql_response_is_reported_without_caching(
    connection, payload
):
    connected_authorization(connection)
    connection.request.return_value = response(**payload)
    with pytest.raises(GitHubError) as captured:
        await connection.star_statuses(["https://github.com/a/b"])
    assert captured.value.code == "api"
    assert not connection.authorization.stars


@pytest.mark.asyncio
async def test_revoked_token_during_batch_disconnects(connection):
    connected_authorization(connection)
    connection.request.return_value = response(401)
    with pytest.raises(GitHubError) as captured:
        await connection.star_statuses(["https://github.com/a/b"])
    assert captured.value.code == "disconnected"
    assert captured.value.status == 409
    assert connection.authorization is None


@pytest.mark.parametrize(
    "status,headers,message,code",
    [
        (403, {}, "Resource not accessible by integration", "permission"),
        (
            403,
            {"x-ratelimit-remaining": "4999"},
            "Resource not accessible by integration",
            "permission",
        ),
        (403, {"x-ratelimit-remaining": "0"}, "API rate limit exceeded", "rate_limit"),
        (403, {"retry-after": "60"}, "Request throttled", "rate_limit"),
        (403, {}, "You have exceeded a secondary rate limit", "rate_limit"),
        (429, {}, "Too many requests", "rate_limit"),
        (500, {}, "Server error", "api"),
    ],
)
def test_http_errors_distinguish_permissions_from_rate_limits(
    status, headers, message, code
):
    upstream = httpx.Response(status, headers=headers, json={"message": message})
    with pytest.raises(GitHubError) as captured:
        GitHubConnection.check_response(upstream)
    assert captured.value.code == code
    assert captured.value.message == message


def test_permission_error_includes_request_and_github_diagnostics_without_token():
    upstream = httpx.Response(
        403,
        request=httpx.Request(
            "PUT",
            "https://api.github.com/user/starred/owner/plugin",
            headers={"Authorization": "Bearer private-token"},
        ),
        headers={
            "x-accepted-github-permissions": "metadata=read,starring=write",
            "x-github-request-id": "diagnostic-id",
        },
        json={"message": "Resource not accessible by integration"},
    )
    with pytest.raises(GitHubError) as captured:
        GitHubConnection.check_response(upstream)
    assert captured.value.code == "permission"
    assert (
        "PUT https://api.github.com/user/starred/owner/plugin" in captured.value.message
    )
    assert "metadata=read,starring=write" in captured.value.message
    assert "diagnostic-id" in captured.value.message
    assert "private-token" not in captured.value.message


@pytest.fixture
def github_logs(caplog):
    from core.utils.github import logger

    logger.addHandler(caplog.handler)
    try:
        yield caplog
    finally:
        logger.removeHandler(caplog.handler)


@pytest.mark.parametrize(
    "method,url,payload,operation,context",
    [
        ("GET", "/api/github/status", None, "current", "status"),
        ("POST", "/api/github/device", None, "start", "start device authorization"),
        (
            "POST",
            "/api/github/device/poll",
            {"flow_id": "private-flow"},
            "poll",
            "poll device authorization",
        ),
        (
            "DELETE",
            "/api/github/device?flow_id=private-flow",
            None,
            "cancel",
            "cancel device authorization",
        ),
        ("DELETE", "/api/github/connection", None, "disconnect", "disconnect"),
        (
            "POST",
            "/api/github/stars",
            {"repos": ["https://github.com/a/b"]},
            "star_statuses",
            "query Star statuses",
        ),
        (
            "PUT",
            "/api/github/star",
            {"repo": "https://github.com/a/b", "starred": False},
            "star",
            "unstar https://github.com/a/b",
        ),
    ],
)
def test_route_failures_log_details_and_exception_chain(
    github_logs, method, url, payload, operation, context
):
    app = FastAPI()
    routes = GitHubRoutes(app)
    routes.register()
    app.dependency_overrides[require_auth] = lambda: "admin"
    try:
        raise OSError("Original storage failure")
    except OSError as cause:
        error = GitHubError("storage", "Full storage error", 500)
        error.__cause__ = cause
    setattr(routes.connection, operation, AsyncMock(side_effect=error))
    result = TestClient(app).request(method, url, json=payload)
    assert result.status_code == 500
    assert result.json()["detail"] == {
        "code": "storage",
        "message": "Full storage error",
    }
    assert context in github_logs.text
    assert "[storage]: Full storage error" in github_logs.text
    assert "Original storage failure" in github_logs.text
    assert "private-flow" not in github_logs.text


def test_star_permission_failure_logs_request_diagnostics(github_logs, connection):
    app = FastAPI()
    routes = GitHubRoutes(app)
    routes.connection = connection
    routes.register()
    app.dependency_overrides[require_auth] = lambda: "admin"
    connected_authorization(connection)
    connection.request.return_value = httpx.Response(
        403,
        json={"message": "Resource not accessible by integration"},
        headers={
            "x-accepted-github-permissions": "starring=write",
            "x-github-request-id": "test-request-id",
        },
        request=httpx.Request(
            "PUT",
            "https://api.github.com/user/starred/a/b",
            headers={"Authorization": "Bearer private-token"},
        ),
    )
    result = TestClient(app).put(
        "/api/github/star", json={"repo": "https://github.com/a/b", "starred": True}
    )
    assert result.status_code == 502
    for detail in (
        "Star https://github.com/a/b",
        "[permission]",
        "Resource not accessible by integration",
        "PUT https://api.github.com/user/starred/a/b",
        "starring=write",
        "test-request-id",
    ):
        assert detail in github_logs.text
    assert "private-token" not in github_logs.text
    assert "Authorization" not in github_logs.text


@pytest.mark.asyncio
async def test_partial_star_failures_are_logged(github_logs, connection):
    connected_authorization(connection)
    connection.request.return_value = response(
        data={"r0": {"viewerHasStarred": True}, "r1": None},
        errors=[
            {"type": "NOT_FOUND", "path": ["r1"], "message": "Full repository error"}
        ],
    )
    await connection.star_statuses(["https://github.com/a/b", "https://github.com/c/d"])
    assert "c/d failed [api]" in github_logs.text
    assert "Full repository error" in github_logs.text
    assert "NOT_FOUND" in github_logs.text
    assert "private-token" not in github_logs.text
    assert len(github_logs.records) == 1


@pytest.mark.asyncio
async def test_pending_authorization_does_not_log_failure(github_logs, connection):
    connection.request.side_effect = [
        response(device_code="private-device", user_code="ABCD-EFGH", expires_in=900),
        response(error="authorization_pending"),
    ]
    started = await connection.start()
    connection.authorization.next_poll = 0
    assert (await connection.poll(started["flow_id"]))["status"] == "pending"
    assert not github_logs.records
