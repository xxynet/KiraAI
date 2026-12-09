"""Bind plugin WebUI declarations to a specific FastAPI application."""

import asyncio
import inspect
from collections.abc import Callable
from functools import partial
from typing import TYPE_CHECKING
from urllib.parse import quote, urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import MutableHeaders
from starlette.types import Scope

from core.logging_manager import get_logger
from core.plugin.components import resolve_component_callback
from core.plugin.pages import PluginPage, PluginPageSource
from core.utils.path_utils import is_within_directory

if TYPE_CHECKING:
    from core.plugin.manager import PluginManager


logger = get_logger("plugin_manager", "cyan")


class PluginPageStaticFiles(StaticFiles):
    """Serve a folder page with per-page auth, plugin state, and no-store."""

    def __init__(self, directory: str, is_enabled: Callable[[], bool], need_auth: bool):
        super().__init__(directory=directory, html=True)
        self._is_enabled = is_enabled
        self._need_auth = need_auth

    async def __call__(self, scope, receive, send):
        async def send_with_no_store(message):
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)["cache-control"] = "no-store"
            await send(message)

        if scope["type"] == "http":
            from webui.utils import verify_session_token

            request = Request(scope)
            if not self._is_enabled():
                response = HTMLResponse(
                    content='{"detail":"Plugin disabled"}',
                    status_code=404,
                )
                await response(scope, receive, send_with_no_store)
                return
            if self._need_auth:
                token = None
                auth_header = request.headers.get("authorization", "")
                if auth_header.startswith("Bearer "):
                    token = auth_header.split(" ", 1)[1]
                if not token:
                    token = request.cookies.get("kira_token")
                if not token:
                    response = HTMLResponse(
                        content='{"detail":"Not authenticated"}',
                        status_code=401,
                    )
                    await response(scope, receive, send_with_no_store)
                    return
                try:
                    verify_session_token(token, request.app.state)
                except Exception:
                    response = HTMLResponse(
                        content='{"detail":"Invalid token"}',
                        status_code=401,
                    )
                    await response(scope, receive, send_with_no_store)
                    return
        await super().__call__(scope, receive, send_with_no_store)

    async def get_response(self, path: str, scope: Scope) -> Response:
        response = await super().get_response(path, scope)
        location = response.headers.get("location", "")
        if location.startswith(("http://", "https://")):
            # Directory URLs inside a folder page get an absolute Location built
            # from the request Host. Behind the dev proxy that is the backend
            # port, so keep the browser on the origin that requested the page.
            parsed = urlsplit(location)
            response.headers["location"] = parsed.path + (
                f"?{parsed.query}" if parsed.query else ""
            )
        return response


class PluginStaticFiles(StaticFiles):
    """Serve static assets while their owning plugin is enabled."""

    def __init__(
        self, directory: str, is_enabled: Callable[[], bool], html: bool = False
    ):
        super().__init__(directory=directory, html=html)
        self._is_enabled = is_enabled

    async def __call__(self, scope, receive, send):
        if not self._is_enabled():
            raise HTTPException(status_code=404, detail="Plugin disabled")
        await super().__call__(scope, receive, send)


class PluginWebBindings:
    """Own Web route registrations without owning plugin declarations."""

    def __init__(self, manager: "PluginManager", app: FastAPI | None):
        self.manager = manager
        self.app = app
        self._api_registered: set[str] = set()
        self._ws_registered: set[str] = set()
        self._pages_registered: set[str] = set()
        self._pages_resolving: set[str] = set()
        self._static_registered: set[str] = set()
        self._resolved_pages: dict[
            str, tuple[object, dict[int, tuple[dict, PluginPage]]]
        ] = {}
        if app is not None:
            # WS endpoints resolve the manager here to avoid dependency deepcopy.
            app.state.plugin_manager = manager

    def register_apis(self, plugin_id: str) -> None:
        if self.app is None:
            return
        comp = self.manager.get_plugin_components().get(plugin_id)
        if not comp or not comp.api_routes:
            return

        # Routes already in FastAPI: the dynamic_endpoint always looks up the
        # current instance at call time, so re-init requires no action here.
        if plugin_id in self._api_registered:
            return

        import typing

        from fastapi import Depends, HTTPException

        from webui.routes.auth import require_auth

        self._api_registered.add(plugin_id)
        mgr = self.manager

        def _make_plugin_check(pid: str):
            async def check():
                if not mgr.is_plugin_enabled(pid):
                    raise HTTPException(status_code=404, detail="Plugin disabled")

            return check

        registered: list[str] = []

        for route in comp.api_routes:
            func = route["func"]
            full_path = f"/api/plugin/{plugin_id}/{route['path'].lstrip('/')}"

            # Resolve annotations eagerly using the plugin module's own globals,
            # so `from __future__ import annotations` in plugins is handled correctly.
            try:
                resolved_hints = typing.get_type_hints(func, globalns=func.__globals__)
            except Exception:
                resolved_hints = {}

            params = [
                p.replace(annotation=resolved_hints.get(name, p.annotation))
                for name, p in inspect.signature(func).parameters.items()
                if name != "self"
            ]

            async def dynamic_endpoint(_pid=plugin_id, _func=func, _mgr=mgr, **kwargs):
                inst = _mgr.get_plugin_inst(_pid)
                if inst is None:
                    raise HTTPException(status_code=503, detail="Plugin not available")
                callback = resolve_component_callback(inst, _func)
                result = callback(**kwargs)
                return await result if inspect.isawaitable(result) else result

            dynamic_endpoint.__signature__ = inspect.Signature(params)

            dependencies = [Depends(_make_plugin_check(plugin_id))]
            if route["auth"]:
                dependencies.append(Depends(require_auth))

            self.app.add_api_route(
                path=full_path,
                endpoint=dynamic_endpoint,
                methods=[route["method"]],
                dependencies=dependencies,
                tags=[f"plugin:{plugin_id}"],
                **route["kwargs"],
            )
            registered.append(full_path)

        if registered:
            logger.info(
                f"Registered {len(registered)} API routes from {plugin_id}: {registered}"
            )

    def register_ws(self, plugin_id: str) -> None:
        """Register plugin WebSocket routes on the FastAPI app.

        Note: unlike HTTP endpoints, WS endpoints cannot use Depends with
        closures that capture non-picklable objects (e.g. PluginManager),
        because FastAPI deepcopies dependencies during WS dependency resolution.
        Instead, the manager is accessed via ``ws.app.state.plugin_manager``.
        """
        if self.app is None:
            return
        comp = self.manager.get_plugin_components().get(plugin_id)
        if not comp or not comp.ws_routes:
            return
        if plugin_id in self._ws_registered:
            return

        from fastapi import Depends, WebSocket

        from webui.routes.auth import require_ws_auth

        self._ws_registered.add(plugin_id)

        registered: list[str] = []

        for route in comp.ws_routes:
            pid = plugin_id
            full_path = f"/ws/plugin/{plugin_id}/{route['path'].lstrip('/')}"

            async def dynamic_endpoint(ws: WebSocket, _pid=pid, _path=route["path"]):
                mgr = ws.app.state.plugin_manager
                if not mgr.is_plugin_enabled(_pid):
                    await ws.close(code=1011, reason="Plugin disabled")
                    return
                inst = mgr.get_plugin_inst(_pid)
                if inst is None:
                    await ws.close(code=1011, reason="Plugin not available")
                    return
                comp = mgr.get_plugin_components().get(_pid)
                route = (
                    next(
                        (item for item in comp.ws_routes if item["path"] == _path), None
                    )
                    if comp
                    else None
                )
                if route is None:
                    await ws.close(code=1011, reason="Plugin route not available")
                    return
                callback = resolve_component_callback(inst, route["func"])
                await callback(ws)

            dependencies = []
            if route["auth"]:
                dependencies.append(Depends(require_ws_auth))

            self.app.add_api_websocket_route(
                path=full_path,
                endpoint=dynamic_endpoint,
                dependencies=dependencies,
            )
            registered.append(full_path)

        if registered:
            logger.info(
                f"Registered {len(registered)} WS routes from {plugin_id}: {registered}"
            )

    def register_pages(self, plugin_id: str) -> None:
        """Resolve both page declaration forms before mounting them."""
        if self.app is None:
            return
        comp = self.manager.get_plugin_components().get(plugin_id)
        if not comp or not comp.pages:
            self._resolved_pages.pop(plugin_id, None)
            return
        if plugin_id in self._pages_registered:
            return
        self._pages_registered.add(plugin_id)
        inst = self.manager.get_plugin_inst(plugin_id)
        cached = self._resolved_pages.get(plugin_id)
        if cached is None or cached[0] is not inst:
            self._resolved_pages[plugin_id] = (inst, {})
        resolved = self._resolved_pages[plugin_id][1]
        # Factories may change declarations. Finish resolving before mounting,
        # and defer nested refreshes to avoid publishing stale or duplicate routes.
        descriptors: dict[int, tuple[dict, PluginPage | None]] = {}
        attempted: list[tuple[str, Callable]] = []
        resolution_limit = max(128, len(comp.pages) * 2)
        failure: Exception | None = None
        self._pages_resolving.add(plugin_id)
        try:
            while True:
                page = next(
                    (page for page in comp.pages if id(page) not in descriptors), None
                )
                if page is None:
                    break
                registration = ("page", (page["route"],))
                runtime = registration in comp.runtime_registrations
                try:
                    callback = page.get("func")
                    if callback is not None:
                        factory = (page["route"], callback)
                        if (
                            attempted.count(factory) >= 8
                            or len(attempted) >= resolution_limit
                        ):
                            raise RuntimeError(
                                "Repeated or excessive page factory resolution"
                            )
                        attempted.append(factory)
                    descriptors[id(page)] = (
                        page,
                        self._resolve_page(plugin_id, page, strict=runtime),
                    )
                except Exception as exc:
                    if not runtime:
                        raise
                    # Remove only the failed live declaration, then mount valid pages.
                    comp.unregister_page(page["route"])
                    if registration in comp.runtime_registrations:
                        comp.runtime_registrations.remove(registration)
                    if failure is None:
                        failure = exc
        finally:
            self._pages_resolving.discard(plugin_id)
        live_ids = {id(page) for page in comp.pages}
        for identity in list(resolved):
            if identity not in live_ids:
                del resolved[identity]
        if not comp.pages:
            self._resolved_pages.pop(plugin_id, None)
        registered: list[str] = []
        for page in comp.pages:
            page_obj = descriptors[id(page)][1]
            if page_obj is None:
                continue
            route_path = page["route"].lstrip("/")
            full_path = f"/page/plugin/{plugin_id}/{route_path}"
            if "{" in route_path and ":path}" in route_path:
                full_path = f"/page/plugin/{plugin_id}/" + "{path:path}"
            if self._mount_page(
                plugin_id,
                full_path,
                route_path,
                page_obj,
                page["auth"],
                deferred=page.get("page") is None,
            ):
                registered.append(full_path)
        if registered:
            logger.info(
                f"Registered {len(registered)} page routes from {plugin_id}: {registered}"
            )

        if failure is not None:
            raise failure

    def _resolve_page(
        self, plugin_id: str, page: dict, *, strict: bool = False
    ) -> PluginPage | None:
        page_obj = page.get("page")
        if page_obj is not None:
            return page_obj
        if not page.get("returns_plugin_page"):
            return None
        func = page["func"]
        func_name = getattr(func, "__name__", type(func).__name__)
        inst = self.manager.get_plugin_inst(plugin_id)
        if inst is None:
            if strict:
                raise RuntimeError(
                    f"Plugin {plugin_id}: instance not available for {func_name}"
                )
            logger.error(f"Plugin {plugin_id}: instance not available for {func_name}")
            return None
        cached = self._resolved_pages.get(plugin_id)
        if cached is not None and cached[0] is inst:
            resolved = cached[1].get(id(page))
            if resolved is not None and resolved[0] is page:
                return resolved[1]
        try:
            page_obj = resolve_component_callback(inst, func)()
            if asyncio.iscoroutine(page_obj) or asyncio.isfuture(page_obj):
                logger.error(
                    f"Plugin {plugin_id}: {func_name}() is async but "
                    f"returns PluginPage — use sync def for from_folder"
                )
                if asyncio.iscoroutine(page_obj):
                    page_obj.close()
                if strict:
                    raise TypeError("PluginPage factories must be synchronous")
                return None
        except Exception as e:
            if strict:
                raise
            logger.error(f"Plugin {plugin_id}: failed to call {func_name}(): {e}")
            return None
        if not isinstance(page_obj, PluginPage):
            if strict:
                raise TypeError(
                    f"Plugin {plugin_id}: {func_name}() did not return PluginPage"
                )
            logger.error(f"Plugin {plugin_id}: {func_name}() did not return PluginPage")
            return None
        if cached is not None and cached[0] is inst:
            cached[1][id(page)] = (page, page_obj)
        return page_obj

    def _mount_page(
        self,
        plugin_id: str,
        full_path: str,
        route_path: str,
        page: PluginPage,
        need_auth: bool,
        deferred: bool,
    ) -> bool:
        from fastapi import Depends

        from webui.routes.auth import require_auth

        if page.source == PluginPageSource.FOLDER:
            plugin_root = self.manager.get_plugin_module_path(plugin_id)
            if plugin_root is None:
                logger.error(
                    f"Plugin {plugin_id}: no plugin root, cannot serve folder page"
                )
                return False
            try:
                folder_path = (plugin_root / page.source_value).resolve()
                if not is_within_directory(plugin_root, folder_path):
                    logger.error(
                        f"Plugin {plugin_id}: folder path '{page.source_value}' "
                        f"escapes plugin root — rejected"
                    )
                    return False
            except (OSError, ValueError) as e:
                logger.error(f"Plugin {plugin_id}: invalid folder path: {e}")
                return False
            if not folder_path.is_dir():
                logger.error(
                    f"Plugin {plugin_id}: folder not found: {page.source_value}"
                )
                return False
            try:
                self.app.mount(
                    full_path,
                    PluginPageStaticFiles(
                        directory=str(folder_path),
                        is_enabled=partial(self.manager.is_plugin_enabled, plugin_id),
                        need_auth=need_auth,
                    ),
                    name=f"plugin:{plugin_id}:page:{route_path}",
                )
            except Exception as e:
                logger.error(f"Plugin {plugin_id}: failed to mount folder page: {e}")
                return False
            self._register_folder_page_redirect(
                plugin_id,
                full_path if full_path.endswith("/") else full_path + "/",
            )
            return True

        dependencies = [Depends(require_auth)] if need_auth else []
        if page.source == PluginPageSource.URL:

            async def redirect_endpoint(_url=page.source_value):
                return RedirectResponse(url=_url)

            endpoint = redirect_endpoint
        elif page.source == PluginPageSource.HTML:

            async def html_endpoint(_html=page.source_value):
                return HTMLResponse(content=_html)

            endpoint = html_endpoint
        else:
            return False
        # Preserve operation names used by the existing OpenAPI schema.
        if deferred:
            endpoint.__name__ = f"deferred_{endpoint.__name__}"
        self.app.add_api_route(
            path=full_path,
            endpoint=endpoint,
            methods=["GET"],
            dependencies=dependencies,
            tags=[f"plugin:{plugin_id}"],
        )
        return True

    def _register_folder_page_redirect(self, plugin_id: str, page_path: str) -> None:
        """Add the slash-less folder URL with a *relative* redirect target.

        Mounted static directories only match paths ending in "/", so Starlette's
        redirect_slashes answers the slash-less URL with an absolute Location
        built from the Host header. Behind the Vite dev proxy (changeOrigin
        rewrites Host to the backend port) that moves the iframe to another
        origin, and with it to that origin's localStorage session. A relative
        Location keeps the browser on the origin the page was actually opened
        from.

        ``page_path`` is the mounted folder URL and must end in "/" so the
        redirect route never collides with the mount itself. The target comes
        from the concrete request path so declared path parameters (e.g.
        ``/{version:int}``) keep their values instead of the template.
        """
        redirect_path = page_path.rstrip("/")

        async def folder_page_redirect(request: Request):
            if not self.manager.is_plugin_enabled(plugin_id):
                raise HTTPException(status_code=404, detail="Plugin disabled")
            target = quote(request.scope["path"], safe="/") + "/"
            if request.url.query:
                target += "?" + request.url.query
            return RedirectResponse(url=target, status_code=307)

        self.app.add_api_route(
            path=redirect_path,
            endpoint=folder_page_redirect,
            methods=["GET", "HEAD"],
            tags=[f"plugin:{plugin_id}"],
            include_in_schema=False,
        )

    def register_static(self, plugin_id: str) -> None:
        """Mount static assets using the existing plugin state policy."""
        if self.app is None:
            return
        comp = self.manager.get_plugin_components().get(plugin_id)
        if not comp or not comp.static_dirs or plugin_id in self._static_registered:
            return
        self._static_registered.add(plugin_id)
        plugin_root = self.manager.get_plugin_module_path(plugin_id)
        if not plugin_root:
            return
        registered: list[str] = []
        for static in comp.static_dirs:
            path_prefix = static["path"].lstrip("/")
            full_path = f"/static/plugin/{plugin_id}/{path_prefix}"
            dir_path = plugin_root / static["directory"]
            runtime = ("static", (static["path"],)) in comp.runtime_registrations
            if not dir_path.exists() or not dir_path.is_dir():
                if runtime:
                    raise ValueError(f"Static directory is unavailable: {dir_path}")
                continue
            try:
                self.app.mount(
                    full_path,
                    PluginStaticFiles(
                        directory=str(dir_path),
                        is_enabled=partial(self.manager.is_plugin_enabled, plugin_id),
                        html=static.get("html", False),
                    ),
                    name=f"plugin_{plugin_id}_static_{path_prefix}",
                )
                registered.append(full_path)
            except Exception as e:
                if runtime:
                    raise
                logger.error(
                    f"Failed to mount static dir {dir_path} for plugin {plugin_id}: {e}"
                )
        if registered:
            logger.info(
                f"Registered {len(registered)} static directories from {plugin_id}: {registered}"
            )

    def get_all_widgets(self) -> list:
        """Collect widget data from all enabled plugins (called per API request)."""
        from webui.models import OverviewWidget

        widgets = []
        for pid, comp in self.manager.get_plugin_components().items():
            if not self.manager.is_plugin_enabled(pid):
                continue
            inst = self.manager.get_plugin_inst(pid)
            if not inst:
                continue
            for meta in comp.widgets:
                wid = meta["widget_id"]
                func = comp.widget_funcs.get(wid)
                if not func:
                    continue
                try:
                    result = resolve_component_callback(inst, func)()
                    content = str(result) if result is not None else ""
                    widgets.append(
                        OverviewWidget(
                            widget_id=wid,
                            label=meta["label"],
                            content=content,
                            icon=meta["icon"],
                            color=meta["color"],
                            order=meta["order"],
                            size=meta["size"],
                        )
                    )
                except Exception as e:
                    logger.error(f"Widget {wid} failed: {e}")
        widgets.sort(key=lambda w: w.order)
        return widgets

    def refresh_routes(self, plugin_id: str, kind: str) -> None:
        """Rebuild one route category while preserving resolved page factories."""
        if kind == "page" and plugin_id in self._pages_resolving:
            return
        self.remove_routes(plugin_id, kind=kind, retain_page_cache=kind == "page")
        register = {
            "api": self.register_apis,
            "ws": self.register_ws,
            "page": self.register_pages,
            "static": self.register_static,
        }[kind]
        register(plugin_id)
        self.app.openapi_schema = None

    def remove_routes(
        self,
        plugin_id: str,
        *,
        kind: str | None = None,
        retain_page_cache: bool = False,
    ) -> None:
        """Remove all FastAPI routes and mounts registered by a plugin.

        Optionally limit removal to one component kind. Reset the matching
        tracking sets so re-registration works.
        """
        if not retain_page_cache and kind in {None, "page"}:
            self._resolved_pages.pop(plugin_id, None)
        tracking = {
            "api": self._api_registered,
            "ws": self._ws_registered,
            "page": self._pages_registered,
            "static": self._static_registered,
        }
        for component_kind, registered in tracking.items():
            if kind is None or component_kind == kind:
                registered.discard(plugin_id)

        if self.app is None:
            return

        tag_prefix = f"plugin:{plugin_id}"
        page_prefix = f"/page/plugin/{plugin_id}/"
        static_prefix = f"/static/plugin/{plugin_id}/"
        ws_prefix = f"/ws/plugin/{plugin_id}/"

        routes = self.app.routes
        filtered_routes = []
        removed = 0
        for route in routes:
            if kind is not None:
                prefix = {
                    "api": f"/api/plugin/{plugin_id}/",
                    "ws": ws_prefix,
                    "page": page_prefix,
                    "static": static_prefix,
                }[kind]
                route_path = getattr(route, "path", "")
                if not (
                    route_path.startswith(prefix) or route_path == prefix.rstrip("/")
                ):
                    filtered_routes.append(route)
                    continue
            should_remove = False

            # API / page routes registered via add_api_route
            if (
                hasattr(route, "tags")
                and tag_prefix in (route.tags or [])
                or hasattr(route, "path")
                and (
                    any(
                        route.path == prefix.rstrip("/")
                        or route.path.startswith(prefix)
                        for prefix in (page_prefix, static_prefix, ws_prefix)
                    )
                )
            ):
                should_remove = True

            if should_remove:
                removed += 1
            else:
                filtered_routes.append(route)

        if removed:
            routes.clear()
            routes.extend(filtered_routes)
            # Invalidate the OpenAPI schema cache so it gets regenerated
            self.app.openapi_schema = None
            logger.debug(f"Removed {removed} route(s) for plugin {plugin_id}")
