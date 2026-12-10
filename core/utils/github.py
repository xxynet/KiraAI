"""Shared GitHub device authorization and user actions for the WebUI."""

import asyncio
import json
import re
import secrets
import time
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import httpx

from core.logging_manager import get_logger
from core.utils.github_api import parse_github_url
from core.utils.github_credentials import GitHubCredentials

logger = get_logger("github", "blue")

GITHUB_CLIENT_ID = "Iv23limZO733MNXsDFfP"


class GitHubError(Exception):
    def __init__(self, code: str, message: str = "", status: int = 400):
        super().__init__(message or code)
        self.code = code
        self.message = message
        self.status = status


def repository_path(url: str) -> str:
    """Accept only GitHub repository URLs, never arbitrary API destinations."""
    parsed = urlsplit(url)
    if (
        parsed.scheme not in {"http", "https"}
        or parsed.netloc.lower() not in {"github.com", "www.github.com"}
        or parsed.username
        or parsed.password
    ):
        raise GitHubError("invalid_repo")
    owner, repo = parse_github_url(parsed.path.lstrip("/"))
    repo = repo.removesuffix(".git")
    if (
        not re.fullmatch(r"[A-Za-z0-9-]+", owner)
        or not re.fullmatch(r"[A-Za-z0-9_.-]+", repo)
        or repo in {".", ".."}
    ):
        raise GitHubError("invalid_repo")
    return f"{owner}/{repo}"


@dataclass
class GitHubAuthorization:
    flow_id: str
    expires_at: float
    device_code: str = field(repr=False)
    interval: int = 5
    next_poll: float = 0
    access_token: str = field(default="", repr=False)
    user: dict | None = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False)
    star_lock: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False)
    stars: dict[str, tuple[bool, float]] = field(default_factory=dict, repr=False)


class GitHubConnection:
    """Manage one encrypted GitHub account shared by authenticated WebUI clients."""

    def __init__(self, credentials: GitHubCredentials | None = None):
        self.authorization: GitHubAuthorization | None = None
        self.credentials = (
            credentials if credentials is not None else GitHubCredentials()
        )
        self.storage_lock = asyncio.Lock()

    async def request(
        self, method: str, path: str, *, token: str = "", data=None, json=None
    ):
        base = (
            "https://github.com"
            if path.startswith("/login/")
            else "https://api.github.com"
        )
        headers = {"Accept": "application/json", "User-Agent": "KiraAI-WebUI"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        try:
            async with httpx.AsyncClient(timeout=15, follow_redirects=False) as client:
                response = await client.request(
                    method, base + path, headers=headers, data=data, json=json
                )
        except httpx.RequestError as exc:
            raise GitHubError("network", str(exc), 502) from exc
        return response

    @staticmethod
    def check_response(response: httpx.Response):
        if response.is_success:
            return
        if response.status_code == 401:
            raise GitHubError("disconnected", status=409)
        try:
            message = response.json().get("message", response.text)
        except ValueError:
            message = response.text
        limited = response.status_code == 429 or (
            response.status_code == 403
            and (
                response.headers.get("x-ratelimit-remaining") == "0"
                or "retry-after" in response.headers
                or "rate limit" in str(message).lower()
            )
        )
        code = (
            "rate_limit"
            if limited
            else "permission"
            if response.status_code == 403
            else "api"
        )
        diagnostics = []
        try:
            request = response.request
        except RuntimeError:
            pass
        else:
            diagnostics.append(f"Request: {request.method} {request.url}")
        diagnostics.extend(
            f"{header}: {value}"
            for header in ("x-accepted-github-permissions", "x-github-request-id")
            if (value := response.headers.get(header))
        )
        if diagnostics:
            message = str(message) + "\n" + "\n".join(diagnostics)
        raise GitHubError(code, message, 502)

    async def storage(self, operation, *args):
        task = asyncio.create_task(asyncio.to_thread(operation, *args))
        try:
            try:
                return await asyncio.shield(task)
            except asyncio.CancelledError:
                # Finish the disk operation before releasing storage_lock.
                await task
                raise
        except (OSError, ValueError, TypeError, KeyError, OverflowError) as exc:
            raise GitHubError("storage", str(exc), 500) from exc

    async def _current(self) -> GitHubAuthorization:
        """Resolve the shared authorization while storage_lock is held."""
        if self.authorization is None:
            payload = await self.storage(self.credentials.load)
            if payload is not None:
                try:
                    remaining = float(payload["expires_at"]) - time.time()
                    token = payload["access_token"]
                    user = payload["user"]
                    if remaining <= 0:
                        await self.storage(self.credentials.delete)
                        raise GitHubError("expired", status=409)
                    if (
                        not isinstance(token, str)
                        or not token
                        or not isinstance(user, dict)
                        or not isinstance(user.get("login"), str)
                        or not isinstance(user.get("avatar_url"), str)
                        or not 0 < remaining <= 28800
                    ):
                        raise ValueError("Invalid GitHub credential payload")
                    self.authorization = GitHubAuthorization(
                        flow_id="",
                        expires_at=time.monotonic() + remaining,
                        device_code="",
                        access_token=token,
                        user=user,
                    )
                except (ValueError, TypeError, KeyError, OverflowError) as exc:
                    raise GitHubError("storage", str(exc), 500) from exc
        authorization = self.authorization
        if authorization is None:
            raise GitHubError("disconnected", status=409)
        if authorization.expires_at <= time.monotonic():
            await self.storage(self.credentials.delete)
            self.authorization = None
            raise GitHubError("expired", status=409)
        return authorization

    async def current(self) -> GitHubAuthorization:
        async with self.storage_lock:
            return await self._current()

    async def disconnect(self):
        async with self.storage_lock:
            await self.storage(self.credentials.delete)
            self.authorization = None

    async def cancel(self, flow_id: str):
        async with self.storage_lock:
            # A late cancellation must not remove a newer authorization.
            if self.authorization and self.authorization.flow_id == flow_id:
                await self.storage(self.credentials.delete)
                self.authorization = None

    async def start(self) -> dict:
        async with self.storage_lock:
            try:
                current = await self._current()
            except GitHubError as exc:
                if exc.code not in {"disconnected", "expired"}:
                    raise
            else:
                if current.user:
                    return {"status": "connected", "user": current.user}
            response = await self.request(
                "POST",
                "/login/device/code",
                data={"client_id": GITHUB_CLIENT_ID},
            )
            self.check_response(response)
            result = response.json()
            if result.get("error"):
                raise GitHubError(
                    "authorization", result.get("error_description", result["error"])
                )
            if not all(
                result.get(key) for key in ("device_code", "user_code", "expires_in")
            ):
                raise GitHubError("api", "Incomplete GitHub device response", 502)
            flow_id = secrets.token_urlsafe(32)
            interval = max(5, int(result.get("interval", 5)))
            self.authorization = GitHubAuthorization(
                flow_id=flow_id,
                expires_at=time.monotonic() + min(int(result["expires_in"]), 900),
                device_code=result["device_code"],
                interval=interval,
                next_poll=time.monotonic() + interval,
            )
            return {
                "flow_id": flow_id,
                "user_code": result["user_code"],
                "verification_uri": "https://github.com/login/device",
                "expires_in": min(int(result["expires_in"]), 900),
                "interval": interval,
            }

    async def poll(self, flow_id: str) -> dict:
        authorization = await self.current()
        async with authorization.lock:
            if (
                await self.current() is not authorization
                or authorization.flow_id != flow_id
            ):
                raise GitHubError("disconnected", status=409)
            if authorization.user:
                return {"status": "connected", "user": authorization.user}
            if time.monotonic() < authorization.next_poll:
                return {"status": "pending", "interval": authorization.interval}
            authorization.next_poll = time.monotonic() + authorization.interval
            response = await self.request(
                "POST",
                "/login/oauth/access_token",
                data={
                    "client_id": GITHUB_CLIENT_ID,
                    "device_code": authorization.device_code,
                    "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                },
            )
            self.check_response(response)
            result = response.json()
            error = result.get("error")
            if error in {"authorization_pending", "slow_down"}:
                if error == "slow_down":
                    authorization.interval += 5
                authorization.next_poll = time.monotonic() + authorization.interval
                return {"status": "pending", "interval": authorization.interval}
            if error:
                await self.cancel(flow_id)
                code = {"expired_token": "expired", "access_denied": "denied"}.get(
                    error, "authorization"
                )
                raise GitHubError(code, result.get("error_description", error))
            token = result.get("access_token")
            if not token:
                raise GitHubError("api", "GitHub did not return an access token", 502)
            user_response = await self.request("GET", "/user", token=token)
            self.check_response(user_response)
            user = user_response.json()
            # Serialize persistence with disconnect so late responses cannot restore a login.
            async with self.storage_lock:
                if await self._current() is not authorization:
                    raise GitHubError("disconnected", status=409)
                lifetime = min(int(result.get("expires_in", 28800)), 28800)
                if lifetime <= 0:
                    raise GitHubError("expired", status=409)
                profile = {"login": user["login"], "avatar_url": user["avatar_url"]}
                await self.storage(
                    self.credentials.save,
                    {
                        "access_token": token,
                        "user": profile,
                        "expires_at": time.time() + lifetime,
                    },
                )
                authorization.access_token = token
                authorization.device_code = ""
                authorization.expires_at = time.monotonic() + lifetime
                authorization.user = profile
            return {"status": "connected", "user": authorization.user}

    async def check_star_response(self, authorization, response):
        async with self.storage_lock:
            if await self._current() is not authorization:
                raise GitHubError("disconnected", status=409)
            try:
                self.check_response(response)
            except GitHubError as exc:
                if exc.code == "disconnected":
                    await self.storage(self.credentials.delete)
                    self.authorization = None
                raise

    async def star_statuses(self, repos: list[str]) -> dict:
        paths = {repo: repository_path(repo).lower() for repo in repos}
        authorization = await self.current()
        if not authorization.access_token:
            raise GitHubError("disconnected", status=409)
        async with authorization.star_lock:
            if await self.current() is not authorization:
                raise GitHubError("disconnected", status=409)
            now = time.monotonic()
            authorization.stars = {
                path: entry
                for path, entry in authorization.stars.items()
                if entry[1] > now
            }
            missing = list(
                dict.fromkeys(
                    path for path in paths.values() if path not in authorization.stars
                )
            )
            results = {}
            for offset in range(0, len(missing), 50):
                batch = missing[offset : offset + 50]
                fields = []
                for index, path in enumerate(batch):
                    owner, name = path.split("/")
                    fields.append(
                        f"r{index}: repository(owner: {json.dumps(owner)}, "
                        f"name: {json.dumps(name)}) {{ viewerHasStarred }}"
                    )
                response = await self.request(
                    "POST",
                    "/graphql",
                    token=authorization.access_token,
                    json={"query": "query { " + " ".join(fields) + " }"},
                )
                await self.check_star_response(authorization, response)
                try:
                    payload = response.json()
                    data = payload.get("data") or {}
                    errors = payload.get("errors") or []
                    if (
                        not isinstance(data, dict)
                        or not isinstance(errors, list)
                        or any(
                            not isinstance(error, dict)
                            or (
                                error.get("path") is not None
                                and not isinstance(error["path"], list)
                            )
                            for error in errors
                        )
                    ):
                        raise ValueError("Invalid GitHub GraphQL response")
                except (ValueError, AttributeError) as exc:
                    raise GitHubError("api", response.text, 502) from exc
                for index, path in enumerate(batch):
                    alias = f"r{index}"
                    relevant = [
                        error
                        for error in errors
                        if not error.get("path") or error["path"][0] == alias
                    ]
                    node = data.get(alias)
                    if (
                        not relevant
                        and isinstance(node, dict)
                        and isinstance(node.get("viewerHasStarred"), bool)
                    ):
                        starred = node["viewerHasStarred"]
                        authorization.stars[path] = (starred, time.monotonic() + 600)
                    else:
                        code = (
                            "rate_limit"
                            if any(
                                error.get("type") == "RATE_LIMITED"
                                for error in relevant
                            )
                            else "api"
                        )
                        results[path] = {
                            "error": {
                                "code": code,
                                "message": json.dumps(relevant, ensure_ascii=False)
                                if relevant
                                else f"Repository unavailable: {path}",
                            }
                        }
            for path, result in results.items():
                error = result["error"]
                logger.warning(
                    "GitHub query Star status for %s failed [%s]: %s",
                    path,
                    error["code"],
                    error["message"],
                )
            return {
                "results": {
                    repo: results[path]
                    if path in results
                    else {"starred": authorization.stars[path][0]}
                    for repo, path in paths.items()
                }
            }

    async def star(self, repo: str, starred: bool) -> dict:
        path = repository_path(repo).lower()
        authorization = await self.current()
        if not authorization.access_token:
            raise GitHubError("disconnected", status=409)
        async with authorization.star_lock:
            if await self.current() is not authorization:
                raise GitHubError("disconnected", status=409)
            try:
                response = await self.request(
                    "PUT" if starred else "DELETE",
                    f"/user/starred/{path}",
                    token=authorization.access_token,
                )
                await self.check_star_response(authorization, response)
            except BaseException:
                authorization.stars.pop(path, None)
                raise
            authorization.stars[path] = (starred, time.monotonic() + 600)
        return {"starred": starred}
