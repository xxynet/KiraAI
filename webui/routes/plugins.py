import asyncio
import shutil
import time
from collections.abc import Callable
from contextlib import asynccontextmanager
from functools import partial
from typing import Any
from urllib.parse import quote
from uuid import uuid4

from fastapi import Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse

from core.logging_manager import get_logger
from core.plugin.manager import PLUGIN_CONFIG_DIR, PLUGIN_DATA_DIR, _compare_versions
from core.plugin.plugin_installer import (
    MAX_PLUGIN_ARCHIVE_BYTES,
    PluginAlreadyInstalledError,
    PluginVersionMismatch,
    install_from_github,
    install_from_zip,
    install_requirements,
)
from core.plugin.store import PluginStore, extract_plugins
from webui.models import (
    PageMenu,
    PluginComponent,
    PluginConfigUpdateRequest,
    PluginInstallGithubRequest,
    PluginInstallResult,
    PluginInstallTask,
    PluginItem,
    PluginTask,
    PluginUpdateCheckItem,
    PluginUpdateQueueRequest,
    PluginUpdateRequest,
    PluginUpdateTask,
)
from webui.routes.auth import require_auth
from webui.routes.base import RouteDefinition, Routes
from webui.utils import schema_to_dict

logger = get_logger("webui", "blue")
MAX_RETAINED_PLUGIN_TASKS = 100
MAX_PENDING_PLUGIN_TASKS = 100


class PluginsRoutes(Routes):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._plugin_install_lock = asyncio.Lock()
        self._plugin_tasks: dict[str, dict[str, Any]] = {}
        self._plugin_task_worker: asyncio.Task | None = None

    def get_routes(self):
        return [
            RouteDefinition(
                path="/api/plugins/webui/theme",
                methods=["GET"],
                endpoint=self.get_webui_theme,
                tags=["plugins"],
                dependencies=[Depends(require_auth)],
            ),
            RouteDefinition(
                path="/api/plugins/tasks/install/github",
                methods=["POST"],
                endpoint=self.enqueue_github_install,
                response_model=PluginTask,
                tags=["plugins"],
                dependencies=[Depends(require_auth)],
            ),
            RouteDefinition(
                path="/api/plugins/tasks/install/upload",
                methods=["POST"],
                endpoint=self.enqueue_upload_install,
                response_model=PluginTask,
                tags=["plugins"],
                dependencies=[Depends(require_auth)],
            ),
            RouteDefinition(
                path="/api/plugins/tasks/updates",
                methods=["POST"],
                endpoint=self.enqueue_task_updates,
                response_model=list[PluginTask],
                tags=["plugins"],
                dependencies=[Depends(require_auth)],
            ),
            RouteDefinition(
                path="/api/plugins/tasks",
                methods=["GET"],
                endpoint=self.list_plugin_tasks,
                response_model=list[PluginTask],
                tags=["plugins"],
                dependencies=[Depends(require_auth)],
            ),
            RouteDefinition(
                path="/api/plugins/tasks",
                methods=["DELETE"],
                endpoint=self.clear_finished_plugin_tasks,
                response_model=list[PluginTask],
                tags=["plugins"],
                dependencies=[Depends(require_auth)],
            ),
            RouteDefinition(
                path="/api/plugins/tasks/{task_id}/confirm/{confirmation_id}",
                methods=["POST"],
                endpoint=self.confirm_plugin_task,
                response_model=PluginTask,
                tags=["plugins"],
                dependencies=[Depends(require_auth)],
            ),
            RouteDefinition(
                path="/api/plugins/tasks/{task_id}/cancel",
                methods=["POST"],
                endpoint=self.cancel_plugin_task,
                response_model=PluginTask,
                tags=["plugins"],
                dependencies=[Depends(require_auth)],
            ),
            RouteDefinition(
                path="/api/plugins/tasks/{task_id}/retry",
                methods=["POST"],
                endpoint=self.retry_plugin_task,
                response_model=PluginTask,
                tags=["plugins"],
                dependencies=[Depends(require_auth)],
            ),
            RouteDefinition(
                path="/api/plugins",
                methods=["GET"],
                endpoint=self.list_plugins,
                response_model=list[PluginItem],
                tags=["plugins"],
                dependencies=[Depends(require_auth)],
            ),
            RouteDefinition(
                path="/api/plugins/{plugin_id}/icon",
                methods=["GET"],
                endpoint=self.get_plugin_icon,
                tags=["plugins"],
                dependencies=[Depends(require_auth)],
            ),
            RouteDefinition(
                path="/api/plugins/{plugin_id}/menu-icon/{page_route:path}",
                methods=["GET"],
                endpoint=self.get_plugin_menu_icon,
                tags=["plugins"],
                dependencies=[Depends(require_auth)],
            ),
            RouteDefinition(
                path="/api/plugins/{plugin_id}/config",
                methods=["GET"],
                endpoint=self.get_plugin_config,
                tags=["plugins"],
                dependencies=[Depends(require_auth)],
            ),
            RouteDefinition(
                path="/api/plugins/{plugin_id}/config",
                methods=["PUT"],
                endpoint=self.update_plugin_config,
                tags=["plugins"],
                dependencies=[Depends(require_auth)],
            ),
            RouteDefinition(
                path="/api/plugins/{plugin_id}/enabled",
                methods=["POST"],
                endpoint=self.set_plugin_enabled,
                tags=["plugins"],
                dependencies=[Depends(require_auth)],
            ),
            RouteDefinition(
                path="/api/plugins/{plugin_id}/reload",
                methods=["POST"],
                endpoint=self.reload_plugin,
                tags=["plugins"],
                dependencies=[Depends(require_auth)],
            ),
            RouteDefinition(
                path="/api/plugins/{plugin_id}/components",
                methods=["GET"],
                endpoint=self.get_plugin_components,
                response_model=list[PluginComponent],
                tags=["plugins"],
                dependencies=[Depends(require_auth)],
            ),
            RouteDefinition(
                path="/api/plugins/{plugin_id}/readme",
                methods=["GET"],
                endpoint=self.get_plugin_readme,
                tags=["plugins"],
                dependencies=[Depends(require_auth)],
            ),
            RouteDefinition(
                path="/api/plugins/{plugin_id}",
                methods=["DELETE"],
                endpoint=self.delete_plugin,
                tags=["plugins"],
                dependencies=[Depends(require_auth)],
            ),
            RouteDefinition(
                path="/api/plugins/install/github",
                methods=["POST"],
                endpoint=self.install_from_github,
                response_model=PluginInstallResult,
                tags=["plugins"],
                dependencies=[Depends(require_auth)],
            ),
            RouteDefinition(
                path="/api/plugins/install/upload",
                methods=["POST"],
                endpoint=self.install_from_upload,
                response_model=PluginInstallResult,
                tags=["plugins"],
                dependencies=[Depends(require_auth)],
            ),
            RouteDefinition(
                path="/api/plugins/install/github/tasks",
                methods=["POST"],
                endpoint=self.start_github_install_task,
                response_model=PluginInstallTask,
                tags=["plugins"],
                dependencies=[Depends(require_auth)],
            ),
            RouteDefinition(
                path="/api/plugins/install/tasks/active",
                methods=["GET"],
                endpoint=self.get_active_install_task,
                response_model=PluginInstallTask | None,
                tags=["plugins"],
                dependencies=[Depends(require_auth)],
            ),
            RouteDefinition(
                path="/api/plugins/install/tasks/{task_id}",
                methods=["GET"],
                endpoint=self.get_install_task,
                response_model=PluginInstallTask,
                tags=["plugins"],
                dependencies=[Depends(require_auth)],
            ),
            RouteDefinition(
                path="/api/plugins/install/tasks/{task_id}/cancel",
                methods=["POST"],
                endpoint=self.cancel_install_task,
                response_model=PluginInstallTask,
                tags=["plugins"],
                dependencies=[Depends(require_auth)],
            ),
            RouteDefinition(
                path="/api/plugins/updates/check",
                methods=["POST"],
                endpoint=self.check_plugin_updates,
                response_model=list[PluginUpdateCheckItem],
                tags=["plugins"],
                dependencies=[Depends(require_auth)],
            ),
            RouteDefinition(
                path="/api/plugins/updates/tasks",
                methods=["POST"],
                endpoint=self.enqueue_plugin_updates,
                response_model=list[PluginUpdateTask],
                tags=["plugins"],
                dependencies=[Depends(require_auth)],
            ),
            RouteDefinition(
                path="/api/plugins/updates/tasks",
                methods=["GET"],
                endpoint=self.list_update_tasks,
                response_model=list[PluginUpdateTask],
                tags=["plugins"],
                dependencies=[Depends(require_auth)],
            ),
            RouteDefinition(
                path="/api/plugins/updates/tasks",
                methods=["DELETE"],
                endpoint=self.clear_finished_update_tasks,
                response_model=list[PluginUpdateTask],
                tags=["plugins"],
                dependencies=[Depends(require_auth)],
            ),
            RouteDefinition(
                path="/api/plugins/updates/tasks/{task_id}/cancel",
                methods=["POST"],
                endpoint=self.cancel_update_task,
                response_model=PluginUpdateTask,
                tags=["plugins"],
                dependencies=[Depends(require_auth)],
            ),
            RouteDefinition(
                path="/api/plugins/{plugin_id}/update",
                methods=["POST"],
                endpoint=self.update_plugin,
                response_model=PluginInstallResult,
                tags=["plugins"],
                dependencies=[Depends(require_auth)],
            ),
        ]

    async def get_webui_theme(self):
        manager = getattr(self.lifecycle, "plugin_manager", None)
        return manager.get_webui_theme() if manager else {"light": {}, "dark": {}}

    async def list_plugins(self):
        if not getattr(self.lifecycle, "plugin_manager", None):
            return []
        try:
            plugin_manager = self.lifecycle.plugin_manager
            all_components = plugin_manager.get_plugin_components()
            items: list[PluginItem] = []
            for info in plugin_manager.list_plugins():
                if info.hidden:
                    continue
                pid = info.plugin_id
                # Collect menu entries from registered pages
                menus: list[PageMenu] = []
                comp = all_components.get(pid)
                if comp:
                    for page in comp.pages:
                        menu_cfg = page.get("menu")
                        if not menu_cfg:
                            continue
                        # A menu icon may reference an SVG file inside the
                        # plugin root; expose it through the menu-icon endpoint.
                        icon_value = menu_cfg.icon
                        if plugin_manager.get_page_menu_icon_path(pid, page["route"]):
                            icon_value = (
                                f"/api/plugins/{quote(pid, safe='')}"
                                f"/menu-icon/{page['route'].lstrip('/')}"
                            )
                        menus.append(
                            PageMenu(
                                route=f"/page/plugin/{pid}/{page['route'].lstrip('/')}",
                                label=menu_cfg.label,
                                icon=icon_value,
                                order=menu_cfg.order,
                            )
                        )
                    menus.sort(key=lambda m: m.order)
                items.append(
                    PluginItem(
                        id=pid,
                        name=info.display_name,
                        version=info.version,
                        author=info.author,
                        description=info.description,
                        repo=info.repo,
                        enabled=plugin_manager.is_plugin_enabled(pid),
                        builtin=info.builtin,
                        uninstallable=info.uninstallable,
                        locales=info.locales,
                        tags=info.tags,
                        core_version=info.core_version,
                        error=info.error,
                        status=info.status,
                        menus=menus,
                        icon=(
                            f"/api/plugins/{quote(pid, safe='')}/icon"
                            if info.icon
                            else None
                        ),
                        icon_dark=(
                            f"/api/plugins/{quote(pid, safe='')}/icon?dark=true"
                            if info.icon_dark
                            else None
                        ),
                    )
                )
            return items
        except Exception as e:
            logger.error(f"Failed to list plugins: {e}")
            raise HTTPException(status_code=500, detail="Failed to list plugins")

    async def get_plugin_icon(self, plugin_id: str, dark: bool = False):
        if not getattr(self.lifecycle, "plugin_manager", None):
            raise HTTPException(status_code=404, detail="Plugin manager not available")
        plugin_info = self.lifecycle.plugin_manager.get_plugin_info(plugin_id)
        icon_path = None
        if plugin_info:
            icon_path = plugin_info.icon_dark if dark else plugin_info.icon
        if not icon_path:
            raise HTTPException(status_code=404, detail="Plugin icon not found")
        return FileResponse(icon_path, headers={"Cache-Control": "no-cache"})

    async def get_plugin_menu_icon(self, plugin_id: str, page_route: str):
        """Serve the sidebar menu icon file of a plugin page.

        Only SVG files can resolve as menu icons.  The file path is looked up
        from the page's registered menu config, so the URL itself never
        carries a filesystem path.
        """
        if not getattr(self.lifecycle, "plugin_manager", None):
            raise HTTPException(status_code=404, detail="Plugin manager not available")
        plugin_manager = self.lifecycle.plugin_manager
        icon_path = plugin_manager.get_page_menu_icon_path(plugin_id, page_route)
        if not icon_path:
            raise HTTPException(status_code=404, detail="Plugin menu icon not found")
        # Pin the media type: guessing from the file suffix can pick up a
        # wrong .svg mapping from the Windows registry.
        return FileResponse(
            icon_path, media_type="image/svg+xml", headers={"Cache-Control": "no-cache"}
        )

    async def get_plugin_config(self, plugin_id: str):
        if not getattr(self.lifecycle, "plugin_manager", None):
            raise HTTPException(status_code=503, detail="Plugin manager not available")
        try:
            plugin_manager = self.lifecycle.plugin_manager
            if not plugin_manager.has_plugin(plugin_id):
                raise HTTPException(status_code=404, detail="Plugin not found")
            schema_fields = plugin_manager.get_plugin_schema(plugin_id) or []
            config = plugin_manager.get_plugin_config(plugin_id)
            return {"schema": schema_to_dict(schema_fields), "config": config}
        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"Failed to get config for plugin {plugin_id}: {e}")
            raise HTTPException(status_code=500, detail="Failed to load plugin config")

    async def update_plugin_config(
        self,
        plugin_id: str,
        payload: PluginConfigUpdateRequest,
    ):
        if not getattr(self.lifecycle, "plugin_manager", None):
            raise HTTPException(status_code=503, detail="Plugin manager not available")
        try:
            plugin_manager = self.lifecycle.plugin_manager
            if not plugin_manager.has_plugin(plugin_id):
                raise HTTPException(status_code=404, detail="Plugin not found")
            updated_config = await plugin_manager.update_plugin_config(
                plugin_id, payload.config or {}
            )
            schema_fields = plugin_manager.get_plugin_schema(plugin_id) or []
            return {"schema": schema_to_dict(schema_fields), "config": updated_config}
        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"Failed to update config for plugin {plugin_id}: {e}")
            raise HTTPException(status_code=500, detail="Failed to save plugin config")

    async def get_plugin_components(self, plugin_id: str):
        """Expose registered component summaries without runtime objects or local paths."""
        if not getattr(self.lifecycle, "plugin_manager", None):
            raise HTTPException(status_code=503, detail="Plugin manager not available")
        plugin_manager = self.lifecycle.plugin_manager
        if not plugin_manager.has_plugin(plugin_id):
            raise HTTPException(status_code=404, detail="Plugin not found")
        comp = plugin_manager.get_plugin_components().get(plugin_id)
        if comp is None:
            return []

        items: list[PluginComponent] = []
        items.extend(
            PluginComponent(
                type="tool", name=tool["name"], description=tool["description"]
            )
            for tool in comp.tools.values()
        )
        items.extend(
            PluginComponent(
                type="tag", name=tag["name"], description=tag["description"]
            )
            for tag in comp.tags
        )
        for hook in comp.hooks:
            event = (
                getattr(hook.handler, "_custom_event_name", None)
                or hook.event_type.value
            )
            handler = hook.handler
            while isinstance(handler, partial) and not getattr(
                handler, "__name__", None
            ):
                handler = handler.func
            handler_name = getattr(handler, "__name__", None) or type(handler).__name__
            items.append(
                PluginComponent(
                    type="hook",
                    name=f"{event}: {handler_name}",
                    description=hook.desc or "",
                )
            )
        for page in comp.pages:
            menu = page.get("menu")
            items.append(
                PluginComponent(
                    type="page",
                    name=page["route"],
                    description=menu.label if menu else "",
                )
            )
        items.extend(
            PluginComponent(type="api", name=f"{route['method']} {route['path']}")
            for route in comp.api_routes
        )
        items.extend(
            PluginComponent(type="websocket", name=route["path"])
            for route in comp.ws_routes
        )
        items.extend(
            PluginComponent(type="static", name=directory["path"])
            for directory in comp.static_dirs
        )
        items.extend(
            PluginComponent(
                type="widget", name=widget["widget_id"], description=widget["label"]
            )
            for widget in comp.widgets
        )
        items.extend(
            PluginComponent(type="provider", name=name) for name in comp.providers
        )
        items.extend(
            PluginComponent(type="adapter", name=name) for name in comp.adapters
        )
        for platform, capability in sorted(
            comp.adapter_capabilities,
            key=lambda item: (item[0], item[1].__name__),
        ):
            items.append(
                PluginComponent(
                    type="adapter_capability",
                    name=f"{platform}: {capability.__name__}",
                )
            )
        return items

    async def get_plugin_readme(self, plugin_id: str):
        """Return the optional README from an installed plugin directory."""
        if not getattr(self.lifecycle, "plugin_manager", None):
            raise HTTPException(status_code=503, detail="Plugin manager not available")

        plugin_manager = self.lifecycle.plugin_manager
        if not plugin_manager.has_plugin(plugin_id):
            raise HTTPException(status_code=404, detail="Plugin not found")

        plugin_dir = plugin_manager.get_plugin_module_path(plugin_id)
        if not plugin_dir:
            return {"readme": None}

        def read_readme() -> str | None:
            for name in ("README.md", "README.MD", "README"):
                readme_path = plugin_dir / name
                if readme_path.is_file():
                    return readme_path.read_text(encoding="utf-8", errors="replace")[
                        :1_000_000
                    ]
            return None

        try:
            return {"readme": await asyncio.to_thread(read_readme)}
        except OSError as e:
            logger.warning(f"Failed to read README for plugin {plugin_id}: {e}")
            return {"readme": None}

    async def set_plugin_enabled(self, plugin_id: str, payload: dict):
        async with self._plugin_install_guard():
            if not getattr(self.lifecycle, "plugin_manager", None):
                raise HTTPException(
                    status_code=503, detail="Plugin manager not available"
                )
            try:
                enabled = bool(payload.get("enabled"))
            except Exception:
                raise HTTPException(status_code=400, detail="Invalid payload")
            try:
                plugin_manager = self.lifecycle.plugin_manager
                if not plugin_manager.has_plugin(plugin_id):
                    raise HTTPException(status_code=404, detail="Plugin not found")
                if enabled and plugin_id in plugin_manager.get_plugin_load_errors():
                    raise HTTPException(
                        status_code=400,
                        detail="Cannot enable a plugin that failed to load",
                    )
                await plugin_manager.set_plugin_enabled(plugin_id, enabled)
                return {"plugin_id": plugin_id, "enabled": enabled}
            except HTTPException:
                raise
            except Exception as e:
                logger.error(f"Failed to set plugin enabled state for {plugin_id}: {e}")
                raise HTTPException(
                    status_code=500, detail="Failed to update plugin state"
                )

    async def reload_plugin(self, plugin_id: str):
        async with self._plugin_install_guard():
            if not getattr(self.lifecycle, "plugin_manager", None):
                raise HTTPException(
                    status_code=503, detail="Plugin manager not available"
                )
            try:
                plugin_manager = self.lifecycle.plugin_manager
                if not plugin_manager.has_plugin(plugin_id):
                    raise HTTPException(status_code=404, detail="Plugin not found")
                if plugin_manager.is_builtin_plugin(plugin_id):
                    raise HTTPException(
                        status_code=400, detail="Built-in plugins cannot be reloaded"
                    )
                await plugin_manager.reload(plugin_id)
                # Check if the plugin reloaded successfully
                if plugin_id in plugin_manager.get_registered_plugins():
                    return {"plugin_id": plugin_id, "reloaded": True}
                # Plugin failed to reload — get the error
                errors = plugin_manager.get_plugin_load_errors()
                error_msg = errors.get(plugin_id, {}).get("error", "Unknown error")
                return {"plugin_id": plugin_id, "reloaded": False, "error": error_msg}
            except HTTPException:
                raise
            except Exception as e:
                logger.error(f"Failed to reload plugin {plugin_id}: {e}")
                raise HTTPException(
                    status_code=500, detail=f"Failed to reload plugin: {e}"
                )

    async def delete_plugin(
        self,
        plugin_id: str,
        delete_config: bool = Query(False),
        delete_data: bool = Query(False),
    ):
        async with self._plugin_install_guard():
            if not getattr(self.lifecycle, "plugin_manager", None):
                raise HTTPException(
                    status_code=503, detail="Plugin manager not available"
                )

            plugin_manager = self.lifecycle.plugin_manager

            if not plugin_manager.has_plugin(plugin_id):
                raise HTTPException(status_code=404, detail="Plugin not found")

            if not plugin_manager.is_plugin_uninstallable(plugin_id):
                raise HTTPException(
                    status_code=400, detail="This built-in plugin cannot be deleted"
                )

            plugin_dir = plugin_manager.get_plugin_module_path(plugin_id)
            if not plugin_dir:
                # Failed plugins may not have a registered path; try the plugins directory
                plugin_dir = plugin_manager.plugin_dir / plugin_id
                if not plugin_dir.exists():
                    raise HTTPException(
                        status_code=500, detail="Could not resolve plugin path"
                    )

            try:
                await plugin_manager.uninstall_plugin(plugin_id)
            except Exception as e:
                logger.error(f"Failed to uninstall plugin {plugin_id}: {e}")
                raise HTTPException(
                    status_code=500, detail=f"Failed to uninstall plugin: {e}"
                )

            try:
                shutil.rmtree(plugin_dir)
            except Exception as e:
                logger.error(f"Failed to delete plugin directory {plugin_dir}: {e}")
                raise HTTPException(
                    status_code=500,
                    detail=f"Plugin unregistered but directory deletion failed: {e}",
                )

            if delete_config:
                config_file = PLUGIN_CONFIG_DIR / f"{plugin_id}.json"
                try:
                    if config_file.exists():
                        config_file.unlink()
                except Exception as e:
                    logger.warning(f"Failed to delete plugin config {config_file}: {e}")

            if delete_data:
                data_dir = PLUGIN_DATA_DIR / plugin_id
                try:
                    if data_dir.exists():
                        shutil.rmtree(data_dir)
                except Exception as e:
                    logger.warning(f"Failed to delete plugin data {data_dir}: {e}")

            return {"plugin_id": plugin_id, "deleted": True}

    async def install_from_github(
        self, payload: PluginInstallGithubRequest
    ) -> PluginInstallResult:
        task = await self.enqueue_github_install(payload)
        return await self._wait_for_plugin_task(task.task_id)

    async def _install_from_github_locked(
        self,
        payload: PluginInstallGithubRequest,
        plugin_manager,
        on_stage: Callable[[str], None] | None = None,
        approved_core_version: str | None = None,
    ) -> PluginInstallResult:
        try:
            plugin_dir = await install_from_github(
                payload.repo_url,
                plugin_manager.plugin_dir,
                proxy=payload.proxy,
                gh_proxy=payload.gh_proxy,
                commit_sha=payload.commit_sha,
                is_plugin_installed=plugin_manager.has_plugin,
                approved_core_version=approved_core_version,
            )
        except PluginAlreadyInstalledError as e:
            raise HTTPException(status_code=409, detail=str(e)) from e
        except (ValueError, ConnectionError) as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
        return await self._load_installed_plugin(plugin_dir, plugin_manager, on_stage)

    async def _load_installed_plugin(
        self, plugin_dir, plugin_manager, on_stage=None
    ) -> PluginInstallResult:
        try:
            if on_stage:
                on_stage("installing_dependencies")
            warnings = await install_requirements(
                plugin_dir, pypi_mirror=self._get_pypi_mirror()
            )
            if on_stage:
                on_stage("loading")
            plugin_id = await plugin_manager.load_plugin_from_dir(plugin_dir)
            if not plugin_id:
                raise HTTPException(
                    status_code=500,
                    detail="Plugin files were installed but failed to load",
                )
            return self._build_install_result(plugin_manager, plugin_id, warnings)
        except asyncio.CancelledError:
            await asyncio.to_thread(shutil.rmtree, plugin_dir, ignore_errors=True)
            raise

    async def start_github_install_task(
        self, payload: PluginInstallGithubRequest
    ) -> PluginInstallTask:
        task = await self.enqueue_github_install(payload)
        return await self.get_install_task(task.task_id)

    async def get_active_install_task(self) -> PluginInstallTask | None:
        task = next(
            (
                task
                for task in self._pending_plugin_tasks()
                if task["operation"] == "install" and not task.get("confirmation_id")
            ),
            None,
        )
        return self._serialize_install_task(task) if task else None

    async def get_install_task(self, task_id: str) -> PluginInstallTask:
        return self._serialize_install_task(self._get_plugin_task(task_id, "install"))

    async def cancel_install_task(self, task_id: str) -> PluginInstallTask:
        self._get_plugin_task(task_id, "install")
        await self.cancel_plugin_task(task_id)
        return await self.get_install_task(task_id)

    @staticmethod
    def _serialize_install_task(task_data: dict[str, Any]) -> PluginInstallTask:
        values = {key: task_data.get(key) for key in PluginInstallTask.model_fields}
        values["repo_url"] = task_data.get("repo_url") or ""
        if task_data.get("confirmation_id"):
            values.update(status="failed", stage="failed")
        # Legacy clients treat all pending installation work as installing.
        if values["status"] in {"queued", "running"}:
            values["status"] = "installing"
        if values["stage"] in {"queued", "extracting"}:
            values["stage"] = "downloading"
        return PluginInstallTask(**values)

    def _ensure_plugin_install_available(self) -> None:
        if self._plugin_install_lock.locked() or any(
            not task.get("confirmation_id") for task in self._pending_plugin_tasks()
        ):
            raise HTTPException(
                status_code=409,
                detail="Another plugin installation or update is already in progress",
            )

    @asynccontextmanager
    async def _plugin_install_guard(self):
        self._ensure_plugin_install_available()
        async with self._plugin_install_lock:
            yield

    async def install_from_upload(
        self, file: UploadFile = File(...)
    ) -> PluginInstallResult:
        task = await self.enqueue_upload_install(file)
        return await self._wait_for_plugin_task(task.task_id)

    async def _install_from_upload_locked(
        self,
        zip_bytes: bytes,
        plugin_manager,
        on_stage=None,
        approved_core_version=None,
    ) -> PluginInstallResult:
        try:
            plugin_dir = await install_from_zip(
                zip_bytes,
                plugin_manager.plugin_dir,
                is_plugin_installed=plugin_manager.has_plugin,
                approved_core_version=approved_core_version,
            )
        except PluginAlreadyInstalledError as e:
            raise HTTPException(status_code=409, detail=str(e)) from e
        except (OSError, ValueError) as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
        return await self._load_installed_plugin(plugin_dir, plugin_manager, on_stage)

    def _get_pypi_mirror(self) -> str | None:
        config = self.lifecycle.kira_config
        return (config.get("network") or {}).get("pypi_mirror") or None

    @staticmethod
    def _build_install_result(
        plugin_manager, plugin_id: str, warnings: list[str]
    ) -> PluginInstallResult:
        info = plugin_manager.get_plugin_info(plugin_id)
        return PluginInstallResult(
            id=plugin_id,
            name=info.display_name if info else plugin_id,
            version=info.version if info else "",
            author=info.author if info else "",
            description=info.description if info else "",
            repo=info.repo if info else None,
            enabled=plugin_manager.is_plugin_enabled(plugin_id),
            tags=info.tags if info else [],
            core_version=info.core_version if info else None,
            error=info.error if info else None,
            status=info.status if info else "pending",
            icon=(
                f"/api/plugins/{quote(plugin_id, safe='')}/icon"
                if info and info.icon
                else None
            ),
            icon_dark=(
                f"/api/plugins/{quote(plugin_id, safe='')}/icon?dark=true"
                if info and info.icon_dark
                else None
            ),
            warnings=warnings,
        )

    async def check_plugin_updates(self) -> list[PluginUpdateCheckItem]:
        if not getattr(self.lifecycle, "plugin_manager", None):
            return []

        plugin_manager = self.lifecycle.plugin_manager
        db_service = getattr(self.lifecycle, "db_service", None)

        # Get store version map from the current store source (with 10-min cache)
        store_versions: dict[str, tuple[str, str | None]] = {}
        store_fetch_error: str | None = None
        if db_service:
            try:
                sources = await db_service.list_plugin_store_sources()
                current = next((s for s in sources if s.is_current), None)
                if current and current.url:
                    fetched = await PluginStore(current).fetch(
                        persist_cache=True,
                        strict_cache=True,
                    )
                    if fetched.cache_file is not None:
                        await db_service.update_plugin_store_source(
                            current.id,
                            cache_file=fetched.cache_file,
                            updated_at=fetched.updated_at,
                        )

                    for item in extract_plugins(fetched.data):
                        if item.version and item.id:
                            store_versions[item.id] = (item.version, item.commit_sha)
            except Exception as e:
                store_fetch_error = f"Failed to fetch store data: {e}"
                logger.warning(store_fetch_error)

        results: list[PluginUpdateCheckItem] = []
        for info in plugin_manager.list_plugins():
            if info.builtin or info.hidden:
                continue

            pid = info.plugin_id
            installed_ver = info.version
            latest_ver: str | None = None
            commit_sha: str | None = None
            err: str | None = None

            if pid in store_versions:
                store_ver, store_commit_sha = store_versions[pid]
                try:
                    if _compare_versions(installed_ver, store_ver):
                        latest_ver = store_ver
                        commit_sha = store_commit_sha
                except Exception as e:
                    err = str(e)
            elif store_fetch_error:
                err = store_fetch_error

            results.append(
                PluginUpdateCheckItem(
                    plugin_id=pid,
                    current_version=installed_ver,
                    latest_version=latest_ver,
                    commit_sha=commit_sha,
                    has_update=latest_ver is not None,
                    error=err,
                )
            )

        return results

    def _pending_plugin_tasks(self) -> list[dict[str, Any]]:
        return [
            task
            for task in self._plugin_tasks.values()
            if task["status"] in {"queued", "running"}
        ]

    def _require_plugin_manager(self):
        if not getattr(self.lifecycle, "plugin_manager", None):
            raise HTTPException(status_code=503, detail="Plugin manager not available")
        return self.lifecycle.plugin_manager

    def _check_queue_capacity(self, count=1):
        if len(self._pending_plugin_tasks()) + count > MAX_PENDING_PLUGIN_TASKS:
            raise HTTPException(status_code=409, detail="Plugin task queue is full")

    def _get_plugin_task(self, task_id, operation=None):
        task = self._plugin_tasks.get(task_id)
        if task is None or (operation and task["operation"] != operation):
            raise HTTPException(status_code=404, detail="Plugin task not found")
        return task

    @staticmethod
    def _serialize_plugin_task(task_data) -> PluginTask:
        return PluginTask(
            **{
                key: task_data[key]
                for key in PluginTask.model_fields
                if key in task_data
            }
        )

    @staticmethod
    def _serialize_update_task(task_data) -> PluginUpdateTask:
        if task_data.get("confirmation_id"):
            task_data = dict(task_data, status="failed", stage="failed")
        return PluginUpdateTask(
            **{
                key: task_data[key]
                for key in PluginUpdateTask.model_fields
                if key in task_data
            }
        )

    def _add_plugin_task(self, operation, source, name, payload):
        task = {
            "task_id": uuid4().hex,
            "operation": operation,
            "source": source,
            "name": name,
            "plugin_id": None,
            "repo_url": None,
            "commit_sha": None,
            "status": "queued",
            "stage": "queued",
            "error": None,
            "warnings": [],
            "payload": payload,
            "done": asyncio.Event(),
        }
        self._plugin_tasks[task["task_id"]] = task
        self._start_plugin_worker()
        return task

    def _start_plugin_worker(self):
        if self._plugin_task_worker is None or self._plugin_task_worker.done():
            self._plugin_task_worker = asyncio.create_task(self._run_plugin_queue())

    async def enqueue_github_install(
        self, payload: PluginInstallGithubRequest
    ) -> PluginTask:
        self._require_plugin_manager()
        repo_url = payload.repo_url.strip().rstrip("/")
        display_name = (payload.display_name or "").strip()
        for task in self._pending_plugin_tasks():
            if task["operation"] == "install" and task["repo_url"] == repo_url:
                if display_name and task["name"] == repo_url:
                    task["name"] = display_name
                    task["payload"] = task["payload"].model_copy(
                        update={"display_name": display_name}
                    )
                return self._serialize_plugin_task(task)
        self._check_queue_capacity()
        task = self._add_plugin_task(
            "install", "github", display_name or repo_url, payload
        )
        task.update(repo_url=repo_url, commit_sha=payload.commit_sha)
        return self._serialize_plugin_task(task)

    async def enqueue_upload_install(self, file: UploadFile = File(...)) -> PluginTask:
        self._require_plugin_manager()
        self._check_queue_capacity()
        if not file.filename or not file.filename.lower().endswith(".zip"):
            raise HTTPException(status_code=400, detail="Only .zip files are accepted")
        zip_bytes = await file.read(MAX_PLUGIN_ARCHIVE_BYTES + 1)
        if len(zip_bytes) > MAX_PLUGIN_ARCHIVE_BYTES:
            raise HTTPException(
                status_code=413, detail="Plugin archive exceeds the 50 MiB size limit"
            )
        self._check_queue_capacity()
        retained_bytes = sum(
            len(task["payload"])
            for task in self._pending_plugin_tasks()
            if task["source"] == "upload"
        )
        if retained_bytes + len(zip_bytes) > 2 * MAX_PLUGIN_ARCHIVE_BYTES:
            raise HTTPException(
                status_code=409,
                detail="Plugin upload queue exceeds the 100 MiB size limit",
            )
        task = self._add_plugin_task("install", "upload", file.filename, zip_bytes)
        return self._serialize_plugin_task(task)

    async def enqueue_task_updates(
        self, payload: PluginUpdateQueueRequest
    ) -> list[PluginTask]:
        manager = self._require_plugin_manager()
        pending = {
            task["plugin_id"]: task
            for task in self._pending_plugin_tasks()
            if task["operation"] == "update"
        }
        new_items = {
            item.plugin_id: item
            for item in payload.items
            if item.plugin_id not in pending
        }
        self._check_queue_capacity(len(new_items))
        infos = {
            plugin_id: self._validate_plugin_update(plugin_id, manager)
            for plugin_id in new_items
        }
        created = []
        seen = set()
        for item in payload.items:
            if item.plugin_id in seen:
                continue
            seen.add(item.plugin_id)
            task = pending.get(item.plugin_id)
            if task is None:
                info = infos[item.plugin_id]
                task = self._add_plugin_task(
                    "update",
                    "github",
                    info.display_name or item.plugin_id,
                    PluginUpdateRequest(
                        gh_proxy=item.gh_proxy, commit_sha=item.commit_sha
                    ),
                )
                task.update(
                    plugin_id=item.plugin_id,
                    repo_url=info.repo,
                    commit_sha=item.commit_sha,
                )
            created.append(self._serialize_plugin_task(task))
        return created

    async def enqueue_plugin_updates(
        self, payload: PluginUpdateQueueRequest
    ) -> list[PluginUpdateTask]:
        tasks = await self.enqueue_task_updates(payload)
        return [
            self._serialize_update_task(self._plugin_tasks[task.task_id])
            for task in tasks
        ]

    async def list_plugin_tasks(self) -> list[PluginTask]:
        return [
            self._serialize_plugin_task(task) for task in self._plugin_tasks.values()
        ]

    async def list_update_tasks(self) -> list[PluginUpdateTask]:
        return [
            self._serialize_update_task(task)
            for task in self._plugin_tasks.values()
            if task["operation"] == "update"
        ]

    async def clear_finished_plugin_tasks(self) -> list[PluginTask]:
        self._clear_finished_tasks()
        return await self.list_plugin_tasks()

    def _clear_finished_tasks(self, operation=None):
        finished = [
            task_id
            for task_id, task in self._plugin_tasks.items()
            if task["status"] not in {"queued", "running"}
            and (operation is None or task["operation"] == operation)
        ]
        for task_id in finished:
            self._plugin_tasks.pop(task_id, None)

    async def clear_finished_update_tasks(self) -> list[PluginUpdateTask]:
        self._clear_finished_tasks("update")
        return await self.list_update_tasks()

    async def cancel_update_task(self, task_id: str) -> PluginUpdateTask:
        self._get_plugin_task(task_id, "update")
        await self.cancel_plugin_task(task_id)
        return self._serialize_update_task(self._plugin_tasks[task_id])

    async def confirm_plugin_task(
        self, task_id: str, confirmation_id: str
    ) -> PluginTask:
        task = self._get_plugin_task(task_id)
        if task.get("confirmation_id") != confirmation_id:
            raise HTTPException(
                status_code=409, detail="Plugin confirmation is no longer valid"
            )
        task.update(
            stage="queued",
            done=asyncio.Event(),
            approved_core_version=task["required_core_version"],
        )
        self._clear_version_warning(task)
        self._start_plugin_worker()
        return self._serialize_plugin_task(task)

    @staticmethod
    def _clear_version_warning(task):
        task["error"] = None
        for key in (
            "required_core_version",
            "current_core_version",
            "confirmation_id",
            "error_status",
        ):
            task.pop(key, None)

    async def cancel_plugin_task(self, task_id: str) -> PluginTask:
        task = self._get_plugin_task(task_id)
        if task["status"] == "queued":
            self._clear_version_warning(task)
            self._finish_plugin_task(task, status="cancelled", stage="cancelled")
        elif task["status"] == "running":
            if task["operation"] == "update" or task["stage"] == "loading":
                raise HTTPException(
                    status_code=409,
                    detail="This running plugin task can no longer be cancelled",
                )
            if not task.get("cancel_requested"):
                task["cancel_requested"] = True
                task["task"].cancel()
        return self._serialize_plugin_task(task)

    async def retry_plugin_task(self, task_id: str) -> PluginTask:
        task = self._get_plugin_task(task_id)
        if task["status"] not in {"failed", "cancelled"}:
            raise HTTPException(
                status_code=409, detail="Only failed or cancelled tasks can be retried"
            )
        if task["source"] == "upload":
            raise HTTPException(
                status_code=409,
                detail="Select the ZIP file again to retry installation",
            )
        if task["operation"] == "install":
            return await self.enqueue_github_install(task["payload"])
        request = PluginUpdateQueueRequest(
            items=[dict(plugin_id=task["plugin_id"], **task["payload"].model_dump())]
        )
        return (await self.enqueue_task_updates(request))[0]

    def _finish_plugin_task(self, task_data, **values):
        task_data.update(values)
        task_data["completed_at"] = time.monotonic()
        task_data.pop("task", None)
        if task_data.get("source") == "upload":
            task_data.pop("payload", None)
        if "done" in task_data:
            task_data["done"].set()
        terminal = sorted(
            (
                task
                for task in self._plugin_tasks.values()
                if task["status"] not in {"queued", "running"}
            ),
            key=lambda task: task.get("completed_at", 0),
        )
        for task in terminal[:-MAX_RETAINED_PLUGIN_TASKS]:
            self._plugin_tasks.pop(task["task_id"], None)

    async def _wait_for_plugin_task(self, task_id) -> PluginInstallResult:
        task = self._get_plugin_task(task_id)
        await task["done"].wait()
        if "result" in task:
            return task["result"]
        raise HTTPException(
            status_code=task.get("error_status", 500),
            detail=task["error"] or "Plugin task cancelled",
        )

    async def _execute_plugin_task(self, task):
        manager = self._require_plugin_manager()

        def on_stage(stage):
            return task.update(stage=stage)

        options = {"on_stage": on_stage}
        if approved := task.pop("approved_core_version", None):
            options["approved_core_version"] = approved
        if task["operation"] == "update":
            return await self._update_plugin_locked(
                task["plugin_id"], task["payload"], manager, **options
            )
        if task["source"] == "upload":
            return await self._install_from_upload_locked(
                task["payload"], manager, **options
            )
        return await self._install_from_github_locked(
            task["payload"], manager, **options
        )

    async def _run_plugin_queue(self) -> None:
        try:
            while any(
                task["stage"] == "queued" for task in self._plugin_tasks.values()
            ):
                async with self._plugin_install_lock:
                    task = next(
                        (
                            task
                            for task in self._plugin_tasks.values()
                            if task["stage"] == "queued"
                        ),
                        None,
                    )
                    if task is None:
                        break
                    task.update(
                        status="running",
                        stage="extracting"
                        if task["source"] == "upload"
                        else "downloading",
                    )
                    task["task"] = asyncio.create_task(self._execute_plugin_task(task))
                    try:
                        result = await task["task"]
                        task["result"] = result
                        task.update(plugin_id=result.id, name=result.name)
                        if result.error or result.status == "error":
                            self._finish_plugin_task(
                                task,
                                status="failed",
                                stage="failed",
                                error=result.error or "Plugin failed to initialize",
                                warnings=result.warnings,
                            )
                        else:
                            self._finish_plugin_task(
                                task,
                                status="completed",
                                stage="completed",
                                plugin_id=result.id,
                                warnings=result.warnings,
                            )
                    except asyncio.CancelledError:
                        if task.get("cancel_requested"):
                            self._finish_plugin_task(
                                task, status="cancelled", stage="cancelled"
                            )
                        else:
                            self._finish_plugin_task(
                                task,
                                status="failed",
                                stage="failed",
                                error="Plugin task was interrupted",
                            )
                            raise
                    except PluginVersionMismatch as exc:
                        task.pop("task", None)
                        task.update(
                            status="queued",
                            stage="awaiting_confirmation",
                            error=str(exc),
                            error_status=409,
                            required_core_version=exc.required,
                            current_core_version=exc.current,
                            confirmation_id=uuid4().hex,
                        )
                        task["done"].set()
                    except HTTPException as e:
                        self._finish_plugin_task(
                            task,
                            status="failed",
                            stage="failed",
                            error=str(e.detail),
                            error_status=e.status_code,
                        )
                    except Exception as e:
                        logger.exception("Queued plugin task failed")
                        self._finish_plugin_task(
                            task, status="failed", stage="failed", error=str(e)
                        )
        finally:
            self._plugin_task_worker = None

    @staticmethod
    def _validate_plugin_update(plugin_id: str, plugin_manager):
        info = plugin_manager.get_plugin_info(plugin_id)
        if not info:
            raise HTTPException(status_code=404, detail="Plugin not found")
        if info.builtin:
            raise HTTPException(
                status_code=400, detail="Built-in plugins cannot be updated"
            )
        if not info.repo:
            raise HTTPException(
                status_code=400, detail="Plugin has no repo URL configured"
            )
        if not plugin_manager.get_plugin_module_path(plugin_id):
            raise HTTPException(
                status_code=500, detail="Could not resolve installed plugin directory"
            )
        return info

    async def update_plugin(
        self, plugin_id: str, payload: PluginUpdateRequest
    ) -> PluginInstallResult:
        tasks = await self.enqueue_task_updates(
            PluginUpdateQueueRequest(
                items=[dict(plugin_id=plugin_id, **payload.model_dump())]
            )
        )
        return await self._wait_for_plugin_task(tasks[0].task_id)

    async def _update_plugin_locked(
        self,
        plugin_id: str,
        payload: PluginUpdateRequest,
        plugin_manager,
        on_stage: Callable[[str], None] | None = None,
        approved_core_version: str | None = None,
    ) -> PluginInstallResult:
        info = self._validate_plugin_update(plugin_id, plugin_manager)
        plugin_dir = plugin_manager.get_plugin_module_path(plugin_id)
        if not plugin_dir:
            raise HTTPException(
                status_code=500, detail="Could not resolve installed plugin directory"
            )

        try:
            plugin_dir = await install_from_github(
                info.repo,
                plugin_manager.plugin_dir,
                gh_proxy=payload.gh_proxy,
                commit_sha=payload.commit_sha,
                target_dir=plugin_dir,
                expected_plugin_id=plugin_id,
                approved_core_version=approved_core_version,
            )
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e))
        except ConnectionError as e:
            raise HTTPException(status_code=422, detail=str(e))

        if on_stage:
            on_stage("installing_dependencies")
        warnings = await install_requirements(
            plugin_dir, pypi_mirror=self._get_pypi_mirror()
        )

        if on_stage:
            on_stage("loading")
        await plugin_manager.prepare_plugin_reload(plugin_id)

        new_plugin_id = await plugin_manager.load_plugin_from_dir(plugin_dir)
        if not new_plugin_id:
            raise HTTPException(
                status_code=500,
                detail="Plugin files were installed but failed to load after update",
            )
        if new_plugin_id != plugin_id:
            raise HTTPException(
                status_code=500,
                detail=f"Plugin identity changed after update: requested '{plugin_id}' but loaded '{new_plugin_id}'",
            )

        return self._build_install_result(plugin_manager, new_plugin_id, warnings)
