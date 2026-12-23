import asyncio
import json
import os
import secrets
import tempfile
import time
from collections import defaultdict
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import jwt

from core.auth import OAuthLoginHandler, OAuthLoginStartResult
from core.provider import ProviderAPIError
from core.provider.openai_compatible import proxy_url
from core.utils.path_utils import get_data_path

ISSUER = "https://auth.openai.com"
RESOURCE = "https://api.openai.com/v1"
DYNAMIC_CLIENT = "dynamic_agent_client"
PLAN_SCOPE = "chatgpt.tokens.use.direct"


_host_lock = asyncio.Lock()
_account_locks: defaultdict[Path, asyncio.Lock] = defaultdict(asyncio.Lock)


def _directory() -> Path:
    return get_data_path() / "credentials" / "chatgpt"


def _host_id() -> str:
    directory = _directory()
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = directory / "host_id"
    if not path.exists():
        path.write_text(uuid4().urn, encoding="ascii")
    return path.read_text(encoding="ascii")


def _path(config: dict) -> Path:
    try:
        account = UUID(str(config.get("account_id")))
    except ValueError as exc:
        raise ProviderAPIError("Sign in with ChatGPT first") from exc
    return _directory() / f"{account}.json"


def _read(path: Path) -> dict:
    if not path.is_file():
        raise ProviderAPIError("ChatGPT credentials missing. Sign in again.")
    return json.loads(path.read_text(encoding="utf-8"))


def _save(path: Path, record: dict) -> None:
    # mkstemp creates an owner-only file on POSIX.
    fd, name = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(record, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


class _AuthorizationExpired(ProviderAPIError):
    def __init__(self):
        super().__init__("ChatGPT authorization expired. Sign in again.")


async def _tokens(client_id: str, proxy: str | None, **grant: str) -> dict:
    async with httpx.AsyncClient(timeout=15, proxy=proxy) as client:
        response = await client.post(
            f"{ISSUER}/api/accounts/oauth/token",
            data={"client_id": client_id, "resource": RESOURCE, **grant},
        )
        if response.status_code in (400, 401) and "json" in response.headers.get(
            "content-type", ""
        ):
            error = response.json().get("error")
            if isinstance(error, dict):
                error = error.get("code")
            if error in (
                "invalid_grant",
                "invalid_refresh_token",
                "token_expired",
                "refresh_token_expired",
                "refresh_token_invalidated",
                "refresh_token_reused",
            ):
                raise _AuthorizationExpired()
        response.raise_for_status()
        return response.json()


def _credentials(tokens: dict, previous: dict) -> dict:
    scopes = (
        tokens["scope"].split() if "scope" in tokens else previous.get("scopes", [])
    )
    if PLAN_SCOPE not in scopes:
        raise ProviderAPIError("ChatGPT plan usage was not authorized")
    refresh = tokens.get("refresh_token") or previous.get("refresh_token")
    if (
        not tokens.get("access_token")
        or not refresh
        or tokens.get("token_type", "").lower() != "bearer"
        or int(tokens.get("expires_in", 0)) <= 0
    ):
        raise ProviderAPIError("Invalid ChatGPT token response")
    return {
        **previous,
        "scopes": scopes,
        "access_token": tokens["access_token"],
        "refresh_token": refresh,
        "expires_at": time.time() + int(tokens["expires_in"]),
    }


async def delete_credentials(config: dict) -> None:
    if not config.get("account_id"):
        return
    path = _path(config)
    async with _account_locks[path]:
        await asyncio.to_thread(path.unlink, missing_ok=True)


async def access_token(config: dict) -> str:
    path = _path(config)
    record = await asyncio.to_thread(_read, path)
    if not record.get("refresh_token"):
        raise _AuthorizationExpired()
    if record["expires_at"] > time.time() + 60:
        return record["access_token"]
    # Another model may have rotated this token while we waited.
    async with _account_locks[path]:
        record = await asyncio.to_thread(_read, path)
        if not record.get("refresh_token"):
            raise _AuthorizationExpired()
        if record["expires_at"] <= time.time() + 60:
            try:
                tokens = await _tokens(
                    record["client_id"],
                    proxy=proxy_url(config),
                    grant_type="refresh_token",
                    refresh_token=record["refresh_token"],
                )
            except httpx.HTTPError as exc:
                raise ProviderAPIError(f"ChatGPT token refresh failed: {exc}") from exc
            except _AuthorizationExpired:
                for field in ("access_token", "refresh_token", "id_token"):
                    record.pop(field, None)
                await asyncio.to_thread(_save, path, record)
                raise
            record = _credentials(tokens, record)
            await asyncio.to_thread(_save, path, record)
        return record["access_token"]


async def _identity(token: str, client_id: str, nonce: str, proxy: str | None) -> dict:
    kid = jwt.get_unverified_header(token)["kid"]
    async with httpx.AsyncClient(timeout=10, proxy=proxy) as client:
        response = await client.get(f"{ISSUER}/.well-known/jwks.json")
        response.raise_for_status()
        key = jwt.PyJWKSet.from_dict(response.json())[kid]
    claims = jwt.decode(
        token,
        key.key,
        algorithms=["RS256"],
        issuer=ISSUER,
        audience=client_id,
        options={"require": ["exp", "sub", "nonce"]},
    )
    if not claims["sub"] or claims["nonce"] != nonce:
        raise ProviderAPIError("Invalid ChatGPT identity or nonce")
    return claims


class ChatGPTLoginHandler(OAuthLoginHandler):
    def __init__(self, config: dict):
        self._path = _path(config) if config.get("account_id") else None
        self._proxy = proxy_url(config)
        self._subject = None
        self._nonce = secrets.token_urlsafe(32)
        super().__init__(
            authorization_endpoint=f"{ISSUER}/api/accounts/authorize",
            client_id=DYNAMIC_CLIENT,
            redirect_uri="http://127.0.0.1:0/auth/callback",
            scope=f"openid profile email offline_access resource.invoke {PLAN_SCOPE}",
            listen_locally=True,
            extra_params={"nonce": self._nonce, "resource": RESOURCE},
        )

    async def start(self) -> OAuthLoginStartResult:
        async with _host_lock:
            self._extra_params["ext_agent_host_id"] = await asyncio.to_thread(_host_id)
        if self._path:
            saved = await asyncio.to_thread(_read, self._path)
            self.client_id = saved["client_id"]
            self._subject = saved["subject"]
            if saved.get("email"):
                self._extra_params["login_hint"] = saved["email"]
        else:
            self._extra_params["agent_name_hint"] = "KiraAI"
        return await super().start()

    async def exchange_code(self, code: str, code_verifier: str) -> dict:
        ids = self.callback_params.get("client_id", [self.client_id])
        if (
            len(ids) != 1
            or not ids[0]
            or ids[0] == DYNAMIC_CLIENT
            or (self._path and ids[0] != self.client_id)
        ):
            raise ProviderAPIError("Missing or mismatched ChatGPT client ID")
        client_id = ids[0]
        tokens = await _tokens(
            client_id,
            proxy=self._proxy,
            grant_type="authorization_code",
            code=code,
            code_verifier=code_verifier,
            redirect_uri=self.redirect_uri,
        )
        claims = await _identity(
            tokens["id_token"], client_id, self._nonce, self._proxy
        )
        if self._path and claims["sub"] != self._subject:
            raise ProviderAPIError("ChatGPT account changed during sign-in")
        record = _credentials(
            tokens,
            {
                "client_id": client_id,
                "subject": claims["sub"],
                "email": claims.get("email", ""),
                "id_token": tokens["id_token"],
            },
        )
        path = self._path or _directory() / f"{uuid4()}.json"
        async with _account_locks[path]:
            if self._path and not await asyncio.to_thread(path.exists):
                raise ProviderAPIError("ChatGPT credentials missing. Sign in again.")
            await asyncio.to_thread(_save, path, record)
        return {"account_id": path.stem, "account_email": record["email"]}
