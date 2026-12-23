import asyncio
import copy
import importlib.util
import inspect
import json
import os
import sys
import traceback
import types
import uuid
from functools import cached_property
from pathlib import Path

from deprecated import deprecated

from core.adapter.capability_registry import AdapterCapabilityRegistry
from core.config import KiraConfig
from core.config.config_field import BaseConfigField, build_fields
from core.logging_manager import get_logger
from core.utils.path_utils import resolve_manifest_icon_path

from .adapter_info import AdapterError, AdapterInfo
from .base import BaseAdapter
from .context import AdapterContext

logger = get_logger("adapter", "blue")

ADAPTER_STOP_TIMEOUT = 15.0


class AdapterManager:
    _registry: dict[str, type[BaseAdapter]] = {}
    _manifests: dict[str, dict] = {}
    _manifest_dirs: dict[str, Path] = {}
    _schemas: dict[str, list[BaseConfigField]] = {}

    def __init__(self, kira_config: KiraConfig, event_queue: asyncio.Queue) -> None:
        self.kira_config = kira_config
        self._adapters: dict[str, BaseAdapter] = {}
        self._adapter_tasks: dict[str, asyncio.Task] = {}
        self._builtin_names: set[str] = set()
        self.adas_config: dict = kira_config.get("adapters", {}) or {}
        self.event_queue = event_queue

        src_dir = os.path.join(os.path.dirname(__file__), "src")
        self.scan_adapters(src_dir)

    @cached_property
    def _adapter_errors(self) -> dict[str, AdapterError]:
        return {}

    @cached_property
    def capability_registry(self) -> AdapterCapabilityRegistry:
        """Own capability bindings and shared native/extension lifecycles."""
        from .capability_registry import AdapterCapabilityRegistry

        return AdapterCapabilityRegistry(self)

    @classmethod
    def get_adapter_class(cls, platform: str) -> type[BaseAdapter] | None:
        return cls._registry.get(platform)

    @classmethod
    def get_adapter_types(cls) -> list[str]:
        return list(cls._registry.keys())

    @classmethod
    def get_schema(cls, platform: str) -> list[BaseConfigField]:
        return cls._schemas.get(platform, [])

    @classmethod
    def get_manifest(cls, platform: str) -> dict:
        return cls._manifests.get(platform, {}).copy()

    @classmethod
    def get_icon_path(cls, platform: str, dark: bool = False) -> Path | None:
        manifest_dir = cls._manifest_dirs.get(platform)
        manifest = cls._manifests.get(platform, {})
        if not manifest_dir:
            return None
        return resolve_manifest_icon_path(
            manifest_dir,
            manifest.get("icon-dark" if dark else "icon"),
        )

    @classmethod
    def register_adapter_type(
        cls,
        platform: str,
        adapter_cls: type[BaseAdapter],
        manifest: dict,
        manifest_dir: Path,
        schema: list[BaseConfigField] | None = None,
    ) -> None:
        """Register an Adapter type supplied by a plugin."""
        if not isinstance(platform, str) or not platform.strip():
            raise ValueError("Adapter platform must be a non-empty string")
        if not inspect.isclass(adapter_cls) or not issubclass(adapter_cls, BaseAdapter):
            raise TypeError("Adapter class must inherit from BaseAdapter")
        if not isinstance(manifest, dict) or (
            schema is not None and not isinstance(schema, list)
        ):
            raise TypeError("Adapter manifest must be a dict and schema must be a list")
        platform = platform.strip()
        existing = cls._registry.get(platform)
        if existing is not None and existing is not adapter_cls:
            raise ValueError(f"Adapter platform '{platform}' is already registered")
        cls._registry[platform] = adapter_cls
        cls._manifests[platform] = manifest.copy()
        cls._manifest_dirs[platform] = Path(manifest_dir)
        cls._schemas[platform] = copy.deepcopy(schema) if schema else []

    @classmethod
    def unregister_adapter_type(
        cls, platform: str, adapter_cls: type[BaseAdapter]
    ) -> bool:
        """Remove a plugin Adapter type without affecting another owner."""
        if cls._registry.get(platform) is not adapter_cls:
            return False
        cls._registry.pop(platform, None)
        cls._manifests.pop(platform, None)
        cls._manifest_dirs.pop(platform, None)
        cls._schemas.pop(platform, None)
        return True

    async def stop_adapter_instances_by_platform(self, platform: str) -> int:
        """Stop runtime instances while preserving their stored configuration."""
        stopped = 0
        for name, adapter in list(self._adapters.items()):
            if getattr(getattr(adapter, "info", None), "platform", None) == platform:
                await self.stop_adapter(name)
                stopped += 1
        return stopped

    def get_adapter_info(self, adapter_id: str) -> AdapterInfo | None:
        adapters_config = self.kira_config.get("adapters", {})
        config_entry = adapters_config.get(adapter_id)
        if not isinstance(config_entry, dict):
            return None

        enabled = bool(config_entry.get("enabled", False))
        name = config_entry.get("name") or adapter_id
        platform = config_entry.get("platform") or ""
        description = config_entry.get("desc") or ""
        config = config_entry.get("config") or {}

        return AdapterInfo(
            adapter_id=adapter_id,
            enabled=enabled,
            name=name,
            platform=platform,
            description=description,
            config=config,
            error=self._adapter_errors.get(adapter_id),
        )

    @deprecated("get_adapter_infos deprecated, use get_adapters_info instead")
    def get_adapter_infos(self) -> list[AdapterInfo]:
        return self.get_adapters_info()

    def get_adapters_info(self) -> list[AdapterInfo]:
        adapters_config = self.kira_config.get("adapters", {})
        if not isinstance(adapters_config, dict):
            return []

        infos: list[AdapterInfo] = []
        for adapter_id, config_entry in adapters_config.items():
            if not isinstance(config_entry, dict):
                continue

            enabled = bool(config_entry.get("enabled", False))
            name = config_entry.get("name") or adapter_id
            platform = config_entry.get("platform") or ""
            description = config_entry.get("desc") or ""
            config = config_entry.get("config") or {}

            infos.append(
                AdapterInfo(
                    adapter_id=adapter_id,
                    enabled=enabled,
                    name=name,
                    platform=platform,
                    description=description,
                    config=config,
                    error=self._adapter_errors.get(adapter_id),
                )
            )

        return infos

    @classmethod
    def scan_adapters(cls, src_dir: str) -> None:
        if not os.path.exists(src_dir):
            logger.error(f"Adapter source directory not found: {src_dir}")
            return

        base_package = "core.adapter.src"
        if base_package not in sys.modules:
            pkg = types.ModuleType(base_package)
            pkg.__path__ = [src_dir]
            sys.modules[base_package] = pkg

        for entry in os.listdir(src_dir):
            if entry.startswith("__"):
                continue

            adapter_dir = os.path.join(src_dir, entry)
            if not os.path.isdir(adapter_dir):
                continue

            manifest = {}
            manifest_path = os.path.join(adapter_dir, "manifest.json")
            if os.path.exists(manifest_path):
                try:
                    with open(manifest_path, encoding="utf-8") as f:
                        manifest = json.load(f)
                except Exception as e:
                    logger.warning(f"Failed to load manifest from {manifest_path}: {e}")

            platform_name = manifest.get("name") if isinstance(manifest, dict) else None

            schema_fields: list[BaseConfigField] = []
            schema_path = os.path.join(adapter_dir, "schema.json")
            if os.path.exists(schema_path):
                try:
                    with open(schema_path, encoding="utf-8") as f:
                        raw_schema = json.load(f)
                    if isinstance(raw_schema, dict):
                        schema_fields = build_fields(raw_schema)
                except Exception as e:
                    logger.warning(f"Failed to load schema for {platform_name}: {e}")

            script_path = None
            candidates = [
                os.path.join(adapter_dir, f"{entry}.py"),
                os.path.join(adapter_dir, "adapter.py"),
                os.path.join(adapter_dir, "__init__.py"),
            ]
            for candidate in candidates:
                if os.path.exists(candidate):
                    script_path = candidate
                    break

            if not script_path:
                logger.warning(f"No adapter module found in {adapter_dir}")
                continue

            package_name = f"{base_package}.{entry}"
            if package_name not in sys.modules:
                sub_pkg = types.ModuleType(package_name)
                sub_pkg.__path__ = [adapter_dir]
                sys.modules[package_name] = sub_pkg

            module_name = f"{package_name}.{entry}"
            spec = importlib.util.spec_from_file_location(module_name, script_path)
            if not spec or not spec.loader:
                logger.warning(
                    f"Failed to create spec for adapter module in {adapter_dir}"
                )
                continue

            try:
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
            except Exception as e:
                logger.error(f"Error loading adapter from {adapter_dir}: {e}")
                continue

            found = False
            for _attr_name, attr_value in inspect.getmembers(module):
                if (
                    inspect.isclass(attr_value)
                    and issubclass(attr_value, BaseAdapter)
                    and attr_value is not BaseAdapter
                ):
                    cls._registry[platform_name] = attr_value
                    cls._manifests[platform_name] = manifest
                    cls._manifest_dirs[platform_name] = Path(adapter_dir)
                    cls._schemas[platform_name] = schema_fields
                    logger.info(f"Registered adapter: {platform_name}")
                    found = True
                    break

            if not found:
                logger.warning(f"No adapter class found in {adapter_dir}")

    async def register_builtin_adapter(self, adapter: BaseAdapter) -> None:
        """Start an application-owned instance without exposing a catalog entry."""
        name = adapter.info.name
        if name in self._adapters or not self._check_name_unique(name):
            raise ValueError(f"Adapter name '{name}' is already in use")
        self._builtin_names.add(name)
        try:
            await self.capability_registry.attach(adapter)
            self._adapters[name] = adapter
            await self.start_adapter(name)
        except BaseException:
            try:
                await self._cleanup_failed_adapter(name, adapter)
            finally:
                self._builtin_names.discard(name)
            raise

    async def initialize(self) -> None:
        for adapter_id in self.adas_config:
            info = self.get_adapter_info(adapter_id)
            if not info:
                continue
            try:
                await self.register_adapter(info)
            except Exception as e:
                logger.error(f"Failed to register adapter {adapter_id}: {e}")
        logger.info(f"Adapters set: {list(self._adapters.keys())}")

    def _check_name_unique(self, name: str, exclude_id: str | None = None) -> bool:
        """Check if adapter name is unique across all adapters (including disabled).
        Returns True if name is available, False if already in use."""
        adapters_config = self.kira_config.get("adapters", {}) or {}
        if name in getattr(self, "_builtin_names", ()):
            return False
        for aid, entry in adapters_config.items():
            if not isinstance(entry, dict):
                continue
            if exclude_id and aid == exclude_id:
                continue
            if entry.get("name") == name:
                return False
        return True

    @staticmethod
    def _validate_adapter_name(name: str) -> None:
        """Reject adapter names that cannot be represented in session IDs."""
        if ":" in name:
            raise ValueError("Adapter name must not contain ':'")

    def generate_adapter_config(self, platform: str, name: str) -> str | None:
        schema_fields = self.get_schema(platform)
        if not schema_fields:
            logger.error(f"No schema found for adapter platform: {platform}")
            return None

        adapter_id = uuid.uuid4().hex[:12]
        config_fields: dict[str, object] = {}
        for field in schema_fields:
            if isinstance(field, BaseConfigField):
                config_fields[field.key] = field.default

        adapters_root = self.kira_config.get("adapters", {}) or {}
        adapters_root[adapter_id] = {
            "enabled": False,
            "name": name,
            "platform": platform,
            "desc": "",
            "config": config_fields,
        }
        self.kira_config["adapters"] = adapters_root
        try:
            self.kira_config.save_config()
        except Exception as e:
            logger.error(f"Failed to save generated adapter config for {platform}: {e}")
            return None

        self.adas_config = self.kira_config.get("adapters", {}) or {}
        logger.info(f"Generated adapter config for {name} ({platform})")
        return adapter_id

    async def create_adapter(
        self,
        name: str,
        platform: str,
        status: str,
        description: str | None = None,
        config: dict | None = None,
    ) -> AdapterInfo | None:
        if not name or not platform:
            logger.error("Adapter name and platform are required for creation")
            return None

        self._validate_adapter_name(name)

        if not self._check_name_unique(name):
            raise ValueError(f"Adapter name '{name}' is already in use")

        adapter_id = self.generate_adapter_config(platform, name)
        if not adapter_id:
            return None

        adapters_config = self.kira_config.get("adapters", {}) or {}
        config_entry = adapters_config.get(adapter_id)
        if not isinstance(config_entry, dict):
            logger.error(f"Adapter config not found after generation for {adapter_id}")
            return None

        old_entry = copy.deepcopy(config_entry)

        if config:
            entry_config = config_entry.get("config") or {}
            entry_config.update(config)
            config_entry["config"] = entry_config

        config_entry["name"] = name
        if description is not None:
            config_entry["desc"] = description

        enabled = status == "active"
        config_entry["enabled"] = enabled

        if enabled:
            try:
                info = self.get_adapter_info(adapter_id)
                if not info:
                    raise RuntimeError(f"Failed to read adapter info for {adapter_id}")
                await self.register_adapter(info)
            except Exception:
                if adapter_id not in self._adapter_errors:
                    adapters_config[adapter_id] = old_entry
                    self.kira_config["adapters"] = adapters_config
                    self.adas_config = adapters_config
                    raise

        adapters_config[adapter_id] = config_entry
        self.kira_config["adapters"] = adapters_config
        try:
            self.kira_config.save_config()
        except Exception as e:
            logger.error(f"Failed to save adapter config for {adapter_id}: {e}")
            return None

        self.adas_config = adapters_config

        info = self.get_adapter_info(adapter_id)
        if not info:
            logger.error(f"Failed to read adapter info after creating {adapter_id}")
            return None
        return info

    async def update_adapter_config(self, adapter: BaseAdapter, patch: dict) -> None:
        """Save a running adapter's own changes without re-registering it."""
        info = adapter.info

        if self._adapters.get(info.name or info.adapter_id) is not adapter:
            raise RuntimeError("Adapter is no longer active")

        def publish(config: dict) -> None:
            info.config = adapter.config = config

        await self.kira_config.update_config(
            ("adapters", info.adapter_id, "config"),
            patch,
            on_update=publish,
        )

    async def update_adapter(
        self,
        adapter_id: str,
        name: str | None = None,
        platform: str | None = None,
        status: str | None = None,
        description: str | None = None,
        config: dict | None = None,
    ) -> AdapterInfo | None:
        adapters_config = self.kira_config.get("adapters", {}) or {}
        config_entry = adapters_config.get(adapter_id)
        if not isinstance(config_entry, dict):
            return None

        old_enabled = bool(config_entry.get("enabled", False))
        old_entry = copy.deepcopy(config_entry)
        old_config = copy.deepcopy(config_entry.get("config") or {})
        old_name = config_entry.get("name") or adapter_id
        old_desc = config_entry.get("desc") or ""

        new_name_for_check = name or old_name
        if name:
            self._validate_adapter_name(name)
        if (
            name
            and old_name != new_name_for_check
            and not self._check_name_unique(new_name_for_check, exclude_id=adapter_id)
        ):
            raise ValueError(f"Adapter name '{new_name_for_check}' is already in use")

        if name:
            config_entry["name"] = name
        if platform:
            config_entry["platform"] = platform
        if description is not None:
            config_entry["desc"] = description
        if config:
            entry_config = config_entry.get("config") or {}
            entry_config.update(config)
            config_entry["config"] = entry_config

        if status:
            config_entry["enabled"] = status == "active"

        new_enabled = bool(config_entry.get("enabled", False))
        name_for_runtime = config_entry.get("name") or adapter_id

        if new_enabled and not old_enabled:
            try:
                info = self.get_adapter_info(adapter_id)
                if not info:
                    raise RuntimeError(f"Failed to read adapter info for {adapter_id}")
                await self.register_adapter(info)
            except Exception:
                if adapter_id not in self._adapter_errors:
                    adapters_config[adapter_id] = old_entry
                    self.kira_config["adapters"] = adapters_config
                    self.adas_config = adapters_config
                    raise

        adapters_config[adapter_id] = config_entry
        self.kira_config["adapters"] = adapters_config
        try:
            self.kira_config.save_config()
        except Exception as e:
            logger.error(
                f"Failed to save adapter config for {adapter_id} on update: {e}"
            )
            return None

        self.adas_config = adapters_config

        if old_enabled and new_enabled:
            new_config = config_entry.get("config") or {}
            new_desc = config_entry.get("desc") or ""
            config_changed = config and new_config != old_config
            name_changed = old_name != name_for_runtime
            desc_changed = old_desc != new_desc
            if (
                config_changed
                or name_changed
                or desc_changed
                or name_for_runtime not in self._adapters
            ):
                try:
                    await self.stop_adapter(old_name)
                    info = self.get_adapter_info(adapter_id)
                    if info:
                        await self.register_adapter(info)
                    logger.info(f"Reloaded adapter {name_for_runtime} after update")
                except Exception as e:
                    logger.error(
                        f"Failed to reload adapter {adapter_id} after config update: {e}"
                    )

        if old_enabled and not new_enabled:
            try:
                await self.stop_adapter(name_for_runtime)
            except Exception as e:
                logger.error(f"Failed to stop adapter {adapter_id} after update: {e}")

        if not new_enabled:
            self._adapter_errors.pop(adapter_id, None)

        info = self.get_adapter_info(adapter_id)
        if not info:
            logger.error(f"Failed to read adapter info after updating {adapter_id}")
            return None
        return info

    def _handle_adapter_run_failure(
        self,
        name: str,
        adapter: BaseAdapter,
        error: BaseException,
    ) -> None:
        """Record the failed run without changing the configured enabled state."""
        if self._adapters.get(name) is not adapter:
            return
        self._adapters.pop(name, None)

        self._record_adapter_error(adapter.info.adapter_id, name, error)

    def _record_adapter_error(
        self, adapter_id: str, name: str, error: BaseException
    ) -> None:
        self._adapter_errors[adapter_id] = AdapterError(
            message="".join(traceback.format_exception_only(error)).strip(),
            traceback="".join(traceback.format_exception(error)),
        )
        logger.error(
            f"Adapter {name} failed: {error}",
            exc_info=(type(error), error, error.__traceback__),
        )

    def _handle_adapter_run_completion(
        self,
        name: str,
        adapter: BaseAdapter,
        task: asyncio.Task,
    ) -> None:
        """Observe one run without allowing stale tasks to change a replacement."""
        current = (
            self._adapter_tasks.get(name) is task
            and self._adapters.get(name) is adapter
        )
        if self._adapter_tasks.get(name) is task:
            self._adapter_tasks.pop(name, None)
        if task.cancelled():
            if current:
                self._adapters.pop(name, None)
            logger.info(f"Adapter {name} run task was cancelled")
            return
        try:
            task.result()
        except Exception as exc:
            if current:
                self._handle_adapter_run_failure(name, adapter, exc)
            return
        if not current:
            return
        self._adapters.pop(name, None)
        logger.info(f"Adapter {name} run finished")

    async def register_adapter(self, info: AdapterInfo):
        platform = info.platform
        name = info.name or info.adapter_id
        builtin_names = getattr(self, "_builtin_names", ())
        if name in builtin_names:
            raise ValueError("Cannot replace an application-owned adapter")
        self._adapter_errors.pop(info.adapter_id, None)
        if not info.enabled:
            return

        try:
            if not platform:
                raise ValueError(f"Adapter {name} has no platform configured")
            adapter_cls = self.get_adapter_class(platform)
            if not adapter_cls:
                raise ValueError(f"No adapter registered for platform {platform}")
        except ValueError as exc:
            self._record_adapter_error(info.adapter_id, name, exc)
            raise

        try:
            instance = adapter_cls(
                AdapterContext(
                    info=info,
                    event_queue=self.event_queue,
                    config_updater=self.update_adapter_config,
                )
            )
        except Exception as e:
            self._record_adapter_error(info.adapter_id, name, e)
            raise RuntimeError(f"Failed to instantiate adapter {name}") from e

        if name in self._adapters:
            await self.stop_adapter(name)
        try:
            await self.capability_registry.attach(instance)
            if name in builtin_names:
                raise ValueError("Cannot replace an application-owned adapter")
            self._adapters[name] = instance
            await self.start_adapter(name)
        except asyncio.CancelledError:
            await self._cleanup_failed_adapter(name, instance)
            raise
        except Exception as exc:
            if info.adapter_id not in self._adapter_errors:
                self._record_adapter_error(info.adapter_id, name, exc)
            await self._cleanup_failed_adapter(name, instance)
            raise

    async def start_adapter(self, name: str):
        """Schedule a run; returning does not indicate login or connection readiness."""
        adapter = self._adapters.get(name)
        if not adapter:
            raise KeyError(f"Adapter {name} is not registered")

        existing = self._adapter_tasks.get(name)
        if existing and not existing.done():
            return
        self._adapter_errors.pop(adapter.info.adapter_id, None)
        task = asyncio.create_task(self._run_adapter(adapter), name=f"adapter:{name}")
        self._adapter_tasks[name] = task
        task.add_done_callback(
            lambda completed_task: self._handle_adapter_run_completion(
                name, adapter, completed_task
            )
        )
        try:
            await asyncio.sleep(0)
            if task.done():
                self._handle_adapter_run_completion(name, adapter, task)
                task.result()
        except BaseException:
            if task.done():
                await self.capability_registry.detach(adapter)
            raise

    async def _cleanup_failed_adapter(self, name: str, adapter: BaseAdapter):
        if self._adapters.get(name) is adapter:
            await self.stop_adapter(name)
            return
        await self.capability_registry.detach(adapter)
        try:
            await asyncio.wait_for(adapter.stop(), timeout=ADAPTER_STOP_TIMEOUT)
        except (Exception, asyncio.CancelledError) as exc:
            logger.error(
                f"Adapter {name} startup cleanup failed ({type(exc).__name__})"
            )

    async def _run_adapter(self, adapter: BaseAdapter):
        try:
            await self.capability_registry.initialize_native(adapter)
            await adapter.start()
        finally:
            await self.capability_registry.detach(adapter)

    async def stop_adapter(self, name: str):
        """Cancel and join the run before stopping any remaining owned resources."""
        task = self._adapter_tasks.pop(name, None)
        if task and not task.done():
            task.cancel()
            try:
                await asyncio.wait_for(
                    asyncio.shield(task), timeout=ADAPTER_STOP_TIMEOUT
                )
            except asyncio.TimeoutError:
                logger.error(
                    f"Adapter {name} run task did not finish after cancellation within "
                    f"{ADAPTER_STOP_TIMEOUT:.0f}s; continuing application shutdown"
                )
            except asyncio.CancelledError:
                pass
            except Exception as exc:
                logger.error(
                    f"Adapter {name} failed while stopping its run task ({type(exc).__name__})"
                )

        adapter = self._adapters.get(name)
        if adapter:
            try:
                await asyncio.wait_for(adapter.stop(), timeout=ADAPTER_STOP_TIMEOUT)
            except asyncio.TimeoutError:
                logger.error(
                    f"Adapter {name} stop timed out after {ADAPTER_STOP_TIMEOUT:.0f}s; "
                    "continuing application shutdown"
                )
            except Exception as exc:
                logger.error(f"Adapter {name} failed while stopping: {exc}")
            finally:
                await self.capability_registry.detach(adapter)
                if self._adapters.get(name) is adapter:
                    self._adapters.pop(name, None)
            logger.info(f"Stopped adapter {name}")

    async def delete_adapter(self, adapter_id: str) -> bool:
        adapters_config = self.kira_config.get("adapters", {}) or {}
        config_entry = adapters_config.get(adapter_id)
        if not isinstance(config_entry, dict):
            return False

        name_value = config_entry.get("name") or adapter_id

        if name_value in self._adapters:
            try:
                await self.stop_adapter(name_value)
            except Exception as e:
                logger.error(
                    f"Failed to stop adapter {adapter_id} before deletion: {e}"
                )

        del adapters_config[adapter_id]
        self.kira_config["adapters"] = adapters_config
        try:
            self.kira_config.save_config()
        except Exception as e:
            logger.error(
                f"Failed to save config after deleting adapter {adapter_id}: {e}"
            )
            return False

        self.adas_config = adapters_config
        self._adapter_errors.pop(adapter_id, None)
        logger.info(f"Deleted adapter: {name_value}")
        return True

    async def stop_adapters(self) -> None:
        """stop all running adapters"""
        for name in list(self._adapters):
            await self.stop_adapter(name)

    def get_adapters(self) -> dict[str, BaseAdapter]:
        """return the entire dict where adapters are registered"""
        return self._adapters

    def get_adapter(self, name: str) -> BaseAdapter | None:
        """get an adapter instance by specified adapter name"""
        return self._adapters.get(name)
