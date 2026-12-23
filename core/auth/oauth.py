import asyncio
import base64
import hashlib
import secrets
from abc import abstractmethod
from dataclasses import dataclass
from urllib.parse import parse_qs, urlencode, urlsplit

from aiohttp import web

from core.logging_manager import get_logger

from .base import BaseLoginHandler, LoginInputError, LoginPollResult, LoginStartResult

logger = get_logger("auth", "blue")


@dataclass(frozen=True)
class OAuthLoginStartResult(LoginStartResult):
    authorization_url: str
    listening: bool


class OAuthLoginHandler(BaseLoginHandler[OAuthLoginStartResult]):
    """Authorization code flow with a provider-defined redirect URI."""

    def __init__(
        self,
        *,
        authorization_endpoint: str,
        client_id: str,
        redirect_uri: str,
        scope: str,
        listen_locally: bool = False,
        extra_params: dict[str, str] | None = None,
    ):
        endpoint = urlsplit(authorization_endpoint)
        if (
            endpoint.scheme != "https"
            or not endpoint.hostname
            or endpoint.query
            or endpoint.fragment
        ):
            raise ValueError(
                "Expected an HTTPS authorization endpoint without query or fragment"
            )
        self._listen_locally = listen_locally
        self.client_id = client_id
        self.redirect_uri = redirect_uri
        self._endpoint = authorization_endpoint
        self._scope = scope
        self._extra_params = extra_params or {}
        self._state = secrets.token_urlsafe(32)
        self._verifier = secrets.token_urlsafe(48)
        self._runner: web.AppRunner | None = None
        self._code = ""
        self.callback_params: dict[str, list[str]] = {}
        self._result: LoginPollResult | None = None
        self._closed = False

    async def start(self) -> OAuthLoginStartResult:
        if self._listen_locally:
            await self._start_local_listener()
        digest = hashlib.sha256(self._verifier.encode("ascii")).digest()
        params = {
            **self._extra_params,
            "client_id": self.client_id,
            "redirect_uri": self.redirect_uri,
            "response_type": "code",
            "scope": self._scope,
            "state": self._state,
            "code_challenge": base64.urlsafe_b64encode(digest)
            .rstrip(b"=")
            .decode("ascii"),
            "code_challenge_method": "S256",
        }
        return OAuthLoginStartResult(
            authorization_url=f"{self._endpoint}?{urlencode(params)}",
            listening=self._runner is not None,
        )

    async def _start_local_listener(self) -> None:
        redirect = urlsplit(self.redirect_uri)
        if (
            redirect.scheme != "http"
            or redirect.hostname not in ("127.0.0.1", "localhost")
            or redirect.port is None
        ):
            raise ValueError("Local listener requires an HTTP loopback URI with a port")
        app = web.Application()
        app.router.add_get(redirect.path or "/", self._receive, allow_head=False)
        self._runner = web.AppRunner(app, access_log=None, shutdown_timeout=1)
        await self._runner.setup()
        try:
            await web.TCPSite(self._runner, "127.0.0.1", redirect.port).start()
            if redirect.port == 0:
                port = self._runner.addresses[0][1]
                self.redirect_uri = redirect._replace(
                    netloc=f"{redirect.hostname}:{port}"
                ).geturl()
        except OSError as exc:
            logger.warning(f"OAuth callback listener unavailable: {exc}")
            await self._runner.cleanup()
            self._runner = None
            if redirect.port == 0:
                raise

    async def _receive(self, request: web.Request) -> web.Response:
        try:
            self.submit_callback(f"http://{request.host}{request.raw_path}")
        except ValueError as exc:
            return web.Response(status=400, text=str(exc))
        return web.Response(
            text="Authorization response received. Return to KiraAI.",
            headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
        )

    def submit_callback(self, url: str) -> None:
        """Accept exactly one response. Both input paths run on the same event loop."""
        if self._closed or self._code or self._result:
            raise ValueError("OAuth callback already handled")
        separator = "&" if "?" in self.redirect_uri else "?"
        prefix = self.redirect_uri + separator
        if not url.startswith(prefix) or "#" in url:
            raise ValueError("Invalid OAuth redirect URI")
        query = parse_qs(url[len(prefix) :], keep_blank_values=True, max_num_fields=32)
        if query.get("state") != [self._state]:
            raise ValueError("Invalid OAuth state")
        codes = query.get("code", [])
        errors = query.get("error", [])
        if len(codes) + len(errors) != 1 or not (codes or errors)[0]:
            raise ValueError("Expected exactly one authorization code or error")
        if errors:
            self._result = LoginPollResult(
                status="denied" if errors[0] == "access_denied" else "error",
                message=query.get("error_description", errors)[0],
            )
        else:
            self.callback_params = query
            self._code = codes[0]

    async def poll(self, *, callback_url: str | None = None) -> LoginPollResult:
        if callback_url is not None:
            try:
                self.submit_callback(callback_url)
            except ValueError as exc:
                raise LoginInputError(str(exc)) from exc
        if self._result:
            return self._result
        if not self._code:
            return LoginPollResult(status="pending")
        # Never retry a single-use code if the polling request is interrupted.
        self._result = LoginPollResult(status="error")
        patch = await asyncio.wait_for(
            self.exchange_code(self._code, self._verifier), timeout=20
        )
        self._result = LoginPollResult(status="confirmed", config_patch=patch)
        return self._result

    @abstractmethod
    async def exchange_code(self, code: str, code_verifier: str) -> dict:
        """Exchange the code for a provider-specific configuration patch."""

    async def close(self) -> None:
        self._closed = True
        if self._runner:
            await self._runner.cleanup()
            self._runner = None
