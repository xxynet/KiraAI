import asyncio
import copy
import json
import os
import stat
import tempfile
import threading
from collections.abc import Callable
from typing import Any, Optional
from zoneinfo import ZoneInfo

from core.logging_manager import get_logger
from core.utils.path_utils import get_config_path

from .default import DEFAULT_CONFIG

logger = get_logger("config", "green")

CONFIG_PATH = get_config_path() / "system_config.json"


class ConfigError(Exception):
    def __init__(self, message: str = "failed to load KiraAI config") -> None:
        super().__init__(f"ConfigError: {message}")


class KiraConfig(dict):
    _snapshot_lock = threading.Lock()
    _commit_lock = threading.Lock()
    _committed_revision = 0
    _revision = 0

    def __init__(self, default_config: dict | None = None) -> None:
        super().__init__()
        object.__setattr__(self, "default_config", default_config or DEFAULT_CONFIG)

        self._load_config()

    def _load_config(self):
        """Load config from JSON. Raises ConfigError if file is corrupt or unreadable.
        On first launch (file missing), creates a default config file."""
        if not os.path.exists(CONFIG_PATH):
            logger.warning(f"Config file not found, creating default: {CONFIG_PATH}")
            self.update(copy.deepcopy(self.default_config))
            self.save_config()
            return

        try:
            with open(CONFIG_PATH, encoding="utf-8") as f:
                data = json.load(f)
        except json.JSONDecodeError as e:
            logger.error(f"Invalid JSON in config file: {e}")
            raise ConfigError(f"invalid JSON in config file: {e}") from e
        except OSError as e:
            logger.error(f"Cannot read config file: {e}")
            raise ConfigError(f"cannot read config file: {e}") from e

        if not isinstance(data, dict):
            logger.error(
                f"Config file root must be a JSON object, got {type(data).__name__}"
            )
            raise ConfigError(
                f"config file root must be a JSON object, got {type(data).__name__}"
            )

        self.update(copy.deepcopy(self.default_config))
        self._deep_update(self, data)
        # Only persist when merging defaults actually changed the config (e.g.
        # newly-added default keys). An unchanged config must not be rewritten
        # on every boot.
        if dict(self) != data:
            self.save_config()

    def _deep_update(self, target: dict, source: dict) -> None:
        """Recursively update target dict with source dict"""
        for key, value in source.items():
            if (
                key in target
                and isinstance(target[key], dict)
                and isinstance(value, dict)
            ):
                self._deep_update(target[key], value)
            else:
                target[key] = value

    def save_config(self, *, raise_on_error: bool = False) -> None:
        """Save configuration atomically, optionally raising on write failure.

        Existing callers retain log-only handling unless they opt in. Writing
        to a sibling temporary file and replacing the target prevents a failed
        serialization or ENOSPC from truncating the live configuration.
        """
        self._write_config(*self._snapshot(), raise_on_error=raise_on_error)

    def _snapshot(self) -> tuple[dict, int]:
        with self._snapshot_lock:
            snapshot = copy.deepcopy(dict(self))
            object.__setattr__(self, "_revision", self._revision + 1)
            return snapshot, self._revision

    async def save_config_async(self) -> bool:
        """Return False if a newer snapshot was already committed."""
        return await asyncio.to_thread(
            self._write_config, *self._snapshot(), raise_on_error=True
        )

    async def update_config(
        self,
        path: tuple[str, ...],
        patch: dict,
        *,
        on_update: Callable[[dict], None] | None = None,
    ) -> dict:
        """Publish changes immediately and retain them if persistence fails."""
        if (
            not path
            or not isinstance(path, tuple)
            or not all(isinstance(k, str) for k in path)
        ):
            raise ValueError("Expected a non-empty tuple of configuration keys")
        if not isinstance(patch, dict):
            raise TypeError("Config patch must be a dictionary")
        target: dict = self
        for key in path:
            target = target.get(key)
            if not isinstance(target, dict):
                raise ConfigError(f"Missing or invalid config section: {path!r}")

        if any(k not in target or target[k] != v for k, v in patch.items()):
            target.update(copy.deepcopy(patch))
            if on_update:
                on_update(target)
        elif self._revision == self._committed_revision:
            return target

        await self.save_config_async()
        return target

    def _write_config(self, data: dict, revision: int, *, raise_on_error: bool) -> bool:
        temporary: str | None = None
        try:
            target = os.path.realpath(CONFIG_PATH)
            directory = os.path.dirname(target)
            os.makedirs(directory, exist_ok=True)
            try:
                mode = stat.S_IMODE(os.stat(target).st_mode)
            except FileNotFoundError:
                mode = None
            fd, temporary = tempfile.mkstemp(
                prefix=".system_config.",
                suffix=".tmp",
                dir=directory,
            )
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                if mode is not None:
                    os.chmod(temporary, mode)
                json.dump(data, f, indent=4, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            # Serialize only the commit, not JSON encoding or fsync.
            with self._commit_lock:
                if revision <= self._committed_revision:
                    return False
                os.replace(temporary, target)
                temporary = None
                object.__setattr__(self, "_committed_revision", revision)
                return True
        except Exception as e:
            logger.error(f"Failed to save config to JSON: {e}")
            if raise_on_error:
                raise ConfigError("failed to save configuration") from e
            return False
        finally:
            if temporary is not None:
                try:
                    if os.name == "nt":
                        os.chmod(temporary, stat.S_IWRITE)
                    os.unlink(temporary)
                except OSError as cleanup_error:
                    logger.error(
                        f"Failed to remove temporary config file {temporary}: {cleanup_error}"
                    )

    def get_config(self, key: str, default: Optional = None, splitter: str = "."):
        keys = key.split(splitter)
        v = self
        for k in keys:
            if isinstance(v, dict) and k in v:
                v = v[k]
            else:
                return default
        return v

    def get_timezone(self) -> None | ZoneInfo:
        """Read locale.TZ from config and return a ZoneInfo object.

        Returns a ZoneInfo for the configured IANA timezone when valid.
        Returns None if the config value is empty, invalid, or not set
        — callers should fall back to datetime.now() in that case.
        """
        tz_str = self.get_config("locale.TZ", "")
        if not tz_str:
            return None
        try:
            return ZoneInfo(tz_str)
        except (KeyError, TypeError):
            logger.warning(f"Invalid timezone in config: '{tz_str}'")
            return None

    def __setattr__(self, key: str, value: Any) -> None:
        """set an attribute"""
        self[key] = value

    def __getattr__(self, key: str) -> Any:
        """get an attribute，raise AttributeError if not exists"""
        try:
            return self[key]
        except KeyError as err:
            raise AttributeError(
                f"'{self.__class__.__name__}' object has no attribute '{key}'"
            ) from err

    def __delattr__(self, key: str) -> None:
        """delete an attribute"""
        try:
            del self[key]
        except KeyError:
            raise AttributeError(
                f"'{self.__class__.__name__}' object has no attribute '{key}'"
            ) from None
