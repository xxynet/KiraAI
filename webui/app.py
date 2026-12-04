"""
KiraAI WebUI Application
Provides a web-based admin panel for managing KiraAI system
"""

import asyncio
import mimetypes
import os
from pathlib import Path

import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from core.lifecycle import KiraLifecycle
from core.utils.path_utils import get_data_path, get_webui_dist_path
from webui.middleware import (
    MAX_PLUGIN_UPLOAD_BYTES,
    PluginBridgeInjectionMiddleware,
    PluginUploadSizeLimitMiddleware,
)
from webui.routes.adapters import AdaptersRoutes
from webui.routes.auth import AuthRoutes
from webui.routes.config import ConfigRoutes
from webui.routes.logs import LogsRoutes
from webui.routes.mcp import McpRoutes
from webui.routes.overview import OverviewRoutes
from webui.routes.personas import PersonasRoutes
from webui.routes.plugin_store import PluginStoreRoutes
from webui.routes.plugins import PluginsRoutes
from webui.routes.providers import ProvidersRoutes
from webui.routes.releases import ReleasesRoutes
from webui.routes.scope import ScopeRoutes
from webui.routes.sessions import SessionsRoutes
from webui.routes.settings import SettingsRoutes
from webui.routes.skills import SkillsRoutes
from webui.routes.stickers import StickersRoutes
from webui.routes.subagents import SubAgentsRoutes
from webui.routes.system import SystemRoutes
from webui.routes.webchat import WebChatRoutes
from webui.utils import _get_or_generate_access_token


class KiraWebUI:
    """
    WebUI class for KiraAI admin panel
    Holds lifecycle instance for accessing system components
    """

    def __init__(
        self,
        lifecycle: KiraLifecycle,
        dist_dir: Path | None = None,
        disable_auth: bool = False,
    ):
        # Ensure proper MIME types on Windows (fixes .js served as text/plain)
        mimetypes.add_type("application/javascript", ".js")
        mimetypes.add_type("text/javascript", ".js")
        mimetypes.add_type("text/css", ".css")
        mimetypes.add_type("application/json", ".json")
        mimetypes.add_type("image/svg+xml", ".svg")

        self.lifecycle = lifecycle
        self.disable_auth = disable_auth
        self.access_token_generated = False
        if disable_auth:
            self.access_token = "disabled"
        else:
            self.access_token, self.access_token_generated = (
                _get_or_generate_access_token()
            )
        self.is_prod = os.environ.get("KIRA_ENV", "prod").lower() == "prod"
        fastapi_kwargs: dict = {
            "title": "KiraAI Admin Panel",
            "description": "Administration panel for KiraAI system",
            "version": "1.0.0",
        }
        if not self.is_prod:
            fastapi_kwargs["openapi_url"] = "/api/openapi.json"
            fastapi_kwargs["docs_url"] = "/api/docs"
        else:
            fastapi_kwargs["openapi_url"] = None
            fastapi_kwargs["docs_url"] = None
            fastapi_kwargs["redoc_url"] = None
        self.app = FastAPI(**fastapi_kwargs)
        # require_auth reads this to detect mode-mismatched JWTs.
        self.app.state.disable_auth = disable_auth
        self.app.state.access_token = self.access_token

        # Paths
        self.webui_dir = Path(__file__).parent
        self.dist_dir = dist_dir or get_webui_dist_path()
        self.sticker_dir = get_data_path() / "sticker"

        self.app.add_middleware(
            PluginUploadSizeLimitMiddleware,
            max_bytes=MAX_PLUGIN_UPLOAD_BYTES,
        )

        # Setup CORS.
        # Auth is carried by the Authorization: Bearer header (and a
        # same-origin, SameSite=Lax kira_token cookie for iframe/plugin pages),
        # so cross-origin *credentialed* access is never needed. Combining
        # allow_origins=["*"] with allow_credentials=True is the classic unsafe
        # CORS misconfiguration (Starlette reflects the request Origin and sets
        # Allow-Credentials: true, letting any site make credentialed calls and
        # read the responses). Keep the wildcard for convenience but disable
        # credentials so the wildcard stays a true, non-reflecting "*".
        self.app.add_middleware(
            CORSMiddleware,
            allow_origins=["*"],
            allow_credentials=False,
            allow_methods=["*"],
            allow_headers=["*"],
        )

        self.app.add_middleware(PluginBridgeInjectionMiddleware)

        # Mount user sticker library
        if self.sticker_dir.exists():
            self.app.mount(
                "/sticker", StaticFiles(directory=str(self.sticker_dir)), name="sticker"
            )

        # Mount Vue SPA build output. /assets holds content-hashed JS/CSS chunks,
        # /monacoeditorwork holds Monaco Editor web-worker bundles.
        dist_assets = self.dist_dir / "assets"
        dist_monaco = self.dist_dir / "monacoeditorwork"
        if dist_assets.exists():
            self.app.mount(
                "/assets", StaticFiles(directory=str(dist_assets)), name="dist_assets"
            )
        if dist_monaco.exists():
            self.app.mount(
                "/monacoeditorwork",
                StaticFiles(directory=str(dist_monaco)),
                name="dist_monaco",
            )

        # Register routes
        self._register_routes()

        # Store app reference on lifecycle so plugin_manager can pick it up
        # after it is initialized in init_and_run_system()
        self.lifecycle.webui_app = self.app

    def _register_routes(self):
        auth_routes = AuthRoutes(
            self.app,
            self.lifecycle,
            self.access_token,
            self.dist_dir,
            self.disable_auth,
        )
        auth_routes.register()
        OverviewRoutes(self.app, self.lifecycle).register()
        LogsRoutes(self.app, self.lifecycle).register()
        PersonasRoutes(self.app, self.lifecycle).register()
        McpRoutes(self.app, self.lifecycle).register()
        AdaptersRoutes(self.app, self.lifecycle).register()
        PluginsRoutes(self.app, self.lifecycle).register()
        PluginStoreRoutes(self.app, self.lifecycle).register()
        ProvidersRoutes(self.app, self.lifecycle).register()
        SessionsRoutes(self.app, self.lifecycle).register()
        WebChatRoutes(self.app, self.lifecycle).register()
        ConfigRoutes(self.app, self.lifecycle).register()
        StickersRoutes(self.app, self.lifecycle).register()
        SkillsRoutes(self.app, self.lifecycle).register()
        SubAgentsRoutes(self.app, self.lifecycle).register()
        ScopeRoutes(self.app, self.lifecycle).register()
        SettingsRoutes(self.app, self.lifecycle).register()
        SystemRoutes(self.app, self.lifecycle).register()
        ReleasesRoutes(self.app, self.lifecycle).register()

        # SPA catch-all must be registered last
        auth_routes.register_spa_fallback()

    async def _run_app(self, scope, receive, send) -> None:
        if scope["type"] == "lifespan":
            self.lifespan_task = asyncio.current_task()
        await self.app(scope, receive, send)

    async def run(self, host: str, port: int):
        self.lifespan_task: asyncio.Task | None = None
        config = uvicorn.Config(
            self._run_app,
            interface="asgi3",
            host=host,
            port=port,
            log_level="warning" if self.is_prod else "info",
            loop="asyncio",
            access_log=not self.is_prod,
        )
        self.server = uvicorn.Server(config)
        self.lifecycle.uvicorn_server = self.server
        await self.server.serve()

    def get_app(self) -> FastAPI:
        """Get the FastAPI application instance"""
        return self.app


# Note: this module is intentionally not a standalone entrypoint.
# `main.py` is the canonical launcher — it runs `KiraLauncher.start()` which
# awaits `KiraLifecycle.init_and_run_system()` before serving. Instantiating
# `KiraLifecycle` directly here and passing it to `uvicorn.run()` leaves
# `db_manager`, `provider_manager`, `plugin_manager`, etc. as `None` and
# most API routes will return 500.
