"""Shared GitHub device authorization and user actions for the WebUI."""

from __future__ import annotations

import asyncio
import secrets
import time
from dataclasses import dataclass, field
from functools import cache

import httpx

from core.utils.github_credentials import GitHubCredentials

GITHUB_CLIENT_ID = "Iv23limZO733MNXsDFfP"


class GitHubError(Exception):
    def __init__(self, code: str, message: str = "", status: int = 400):
        super().__init__(message or code)
        self.code = code
        self.message = message
        self.status = status


@dataclass
class GitHubAuthorization:
    flow_id: str
    expires_at: float
    device_code: str = field(repr=False)
    interval: int = 5
    next_poll: float = 0
    access_token: str = field(default="", repr=False)
    refresh_token: str = field(default="", repr=False)
    refresh_expires_at: float = 0
    user: dict | None = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False)


@cache
def get_github_connection() -> GitHubConnection:
    """Share account state and token rotation between startup and the WebUI."""
    return GitHubConnection()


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

    async def _current(self, *, refresh=True) -> GitHubAuthorization:
        """Resolve the shared authorization while storage_lock is held."""
        if self.authorization is None:
            payload = await self.storage(self.credentials.load)
            if payload is not None:
                try:
                    remaining = float(payload["expires_at"]) - time.time()
                    token = payload["access_token"]
                    user = payload["user"]
                    refresh_token = payload.get("refresh_token", "")
                    refresh_remaining = (
                        float(payload.get("refresh_expires_at", 0)) - time.time()
                    )
                    if remaining <= 0 and not (refresh_token and refresh_remaining > 0):
                        await self.storage(self.credentials.delete)
                        raise GitHubError("expired", status=409)
                    if (
                        not isinstance(token, str)
                        or not token
                        or not isinstance(user, dict)
                        or not isinstance(user.get("login"), str)
                        or not isinstance(user.get("avatar_url"), str)
                        or remaining > 28800
                        or not isinstance(refresh_token, str)
                        or refresh_remaining > 15897600
                    ):
                        raise ValueError("Invalid GitHub credential payload")
                    self.authorization = GitHubAuthorization(
                        flow_id="",
                        expires_at=time.monotonic() + remaining,
                        device_code="",
                        access_token=token,
                        refresh_token=refresh_token,
                        refresh_expires_at=time.monotonic() + refresh_remaining,
                        user=user,
                    )
                except (ValueError, TypeError, KeyError, OverflowError) as exc:
                    raise GitHubError("storage", str(exc), 500) from exc
        authorization = self.authorization
        if authorization is None:
            raise GitHubError("disconnected", status=409)
        if (
            refresh
            and authorization.user
            and authorization.refresh_token
            and authorization.refresh_expires_at > time.monotonic()
            and authorization.expires_at <= time.monotonic() + 60
        ):
            task = asyncio.create_task(self._refresh(authorization))
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                await task
                raise
        if authorization.expires_at <= time.monotonic():
            await self.storage(self.credentials.delete)
            self.authorization = None
            raise GitHubError("expired", status=409)
        return authorization

    async def _save_tokens(self, authorization, result, profile):
        try:
            token = result["access_token"]
            lifetime = min(int(result.get("expires_in", 28800)), 28800)
            refresh = result.get("refresh_token", "")
            refresh_lifetime = (
                min(int(result.get("refresh_token_expires_in", 15897600)), 15897600)
                if refresh
                else 0
            )
            if (
                not isinstance(token, str)
                or not token
                or not isinstance(refresh, str)
                or lifetime <= 0
                or (refresh and refresh_lifetime <= 0)
            ):
                raise ValueError("Invalid GitHub token response")
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            raise GitHubError("api", str(exc), 502) from exc
        await self.storage(
            self.credentials.save,
            {
                "access_token": token,
                "user": profile,
                "expires_at": time.time() + lifetime,
                "refresh_token": refresh,
                "refresh_expires_at": time.time() + refresh_lifetime,
            },
        )
        authorization.access_token = token
        authorization.refresh_token = refresh
        authorization.refresh_expires_at = time.monotonic() + refresh_lifetime
        authorization.expires_at = time.monotonic() + lifetime
        authorization.device_code = ""
        authorization.user = profile

    async def _refresh(self, authorization):
        """Rotate and persist tokens while storage_lock serializes account operations."""
        response = await self.request(
            "POST",
            "/login/oauth/access_token",
            data={
                "client_id": GITHUB_CLIENT_ID,
                "grant_type": "refresh_token",
                "refresh_token": authorization.refresh_token,
            },
        )
        self.check_response(response)
        try:
            result = response.json()
            if not isinstance(result, dict):
                raise ValueError("Invalid GitHub refresh response")
        except ValueError as exc:
            raise GitHubError("api", response.text, 502) from exc
        if result.get("error"):
            if result["error"] == "bad_refresh_token":
                await self.storage(self.credentials.delete)
                self.authorization = None
                raise GitHubError(
                    "expired", result.get("error_description", result["error"]), 409
                )
            raise GitHubError(
                "authorization", result.get("error_description", result["error"]), 502
            )
        if not result.get("refresh_token"):
            raise GitHubError(
                "api", "GitHub did not return a rotated refresh token", 502
            )
        await self._save_tokens(authorization, result, authorization.user)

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
                profile = {"login": user["login"], "avatar_url": user["avatar_url"]}
                await self._save_tokens(authorization, result, profile)
            return {"status": "connected", "user": authorization.user}

    async def check_authorized_response(self, authorization, response):
        async with self.storage_lock:
            if await self._current(refresh=False) is not authorization:
                raise GitHubError("disconnected", status=409)
            try:
                self.check_response(response)
            except GitHubError as exc:
                if exc.code == "disconnected":
                    await self.storage(self.credentials.delete)
                    self.authorization = None
                raise
