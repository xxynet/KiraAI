import asyncio
import contextlib
import inspect
import os
import re
import uuid
from collections.abc import Callable, Iterator, MutableMapping
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any

from deprecated import deprecated

from core.db.service import DatabaseService
from core.logging_manager import get_logger
from core.utils.path_utils import get_data_path

logger = get_logger("sticker", "orange")


@dataclass(eq=False)
class StickerInfo(MutableMapping[str, Any]):
    """Expose metadata fields through the mapping API used by older plugins."""

    desc: str = ""
    path: str = ""
    extra: dict = field(default_factory=dict)

    def __getitem__(self, key: str) -> Any:
        return vars(self)[key]

    def __setitem__(self, key: str, value: Any) -> None:
        vars(self)[key] = value

    def __delitem__(self, key: str) -> None:
        del vars(self)[key]

    def __iter__(self) -> Iterator[str]:
        return iter(vars(self))

    def __len__(self) -> int:
        return len(vars(self))

    def copy(self) -> dict:
        return vars(self).copy()

    @property
    def enabled(self) -> bool:
        return (self.get("extra") or {}).get("enabled", True)

    @enabled.setter
    def enabled(self, value: bool) -> None:
        self.setdefault("extra", {})["enabled"] = value


class StickerManager:
    def __init__(self, db: DatabaseService) -> None:
        self.db = db
        self.sticker_folder = f"{get_data_path()}/sticker"
        self._sticker_cache: dict[str, StickerInfo | dict] = {}
        self._sticker_paths: list = []
        self._sticker_index: int = 0
        self._on_registered_callbacks: list[Callable] = []

    async def init(self) -> None:
        """Load stickers from database into memory cache."""
        os.makedirs(self.sticker_folder, exist_ok=True)
        await self._load_from_db()

    def on_sticker_registered(self, callback: Callable) -> None:
        self._on_registered_callbacks.append(callback)

    def off_sticker_registered(self, callback: Callable) -> None:
        with contextlib.suppress(ValueError):
            self._on_registered_callbacks.remove(callback)

    async def _fire_registered(self, sid: str, info: dict) -> None:
        for cb in self._on_registered_callbacks:
            try:
                if inspect.iscoroutinefunction(cb):
                    await cb(sid, info)
                else:
                    cb(sid, info)
            except Exception as e:
                logger.error(f"Sticker registered callback error: {e}")

    async def _load_from_db(self) -> None:
        try:
            rows = await self.db.list_stickers()

            # Sort by numeric id so stickers display in creation order
            def _sort_key(row):
                sid = row.id
                try:
                    return (0, int(sid))
                except ValueError:
                    return (1, sid)

            rows.sort(key=_sort_key)

            self._sticker_cache = {}
            self._sticker_paths = []
            numeric_ids = []
            for row in rows:
                sid = row.id
                self._sticker_cache[sid] = StickerInfo(
                    desc=row.desc, path=row.path, extra=row.extra or {}
                )
                self._sticker_paths.append(row.path)
                if sid.isdigit():
                    numeric_ids.append(int(sid))
            self._sticker_index = max(numeric_ids) if numeric_ids else 0
        except Exception as e:
            logger.error(f"Error loading stickers from database: {e}")
            self._sticker_cache = {}
            self._sticker_paths = []

    @property
    def sticker_dict(self) -> dict[str, StickerInfo | dict]:
        return self._sticker_cache

    def get_sticker(self, sticker_id: str) -> StickerInfo | None:
        """Return a detached copy, including nested plugin metadata."""
        return deepcopy(self._get_sticker(sticker_id))

    def _get_sticker(self, sticker_id: str) -> StickerInfo | None:
        info = self._sticker_cache.get(sticker_id)
        if isinstance(info, dict):
            # Older plugins may insert plain dictionaries and retain references.
            return StickerInfo(
                desc=info.get("desc") or "",
                path=info.get("path") or "",
                extra=info.get("extra") or {},
            )
        return info

    def iter_stickers(self) -> Iterator[tuple[str, StickerInfo]]:
        for sid in self._sticker_cache:
            info = self.get_sticker(sid)
            if info is not None:
                yield sid, info

    @property
    def sticker_paths(self) -> list:
        return self._sticker_paths

    async def register_sticker(
        self, filename: str, desc: str, sticker_id: str | None = None
    ):
        if sticker_id:
            sid = str(sticker_id)
        else:
            self._sticker_index += 1
            sid = str(self._sticker_index)

        await self.db.add_sticker(sid, desc, filename, extra={})

        self._sticker_cache[sid] = StickerInfo(desc=desc, path=filename)
        self._sticker_paths.append(filename)

        asyncio.create_task(
            self._fire_registered(sid, {"desc": desc, "path": filename})
        )

    @deprecated("Use update_sticker(sticker_id, desc=desc) instead")
    async def update_sticker_desc(self, sticker_id: str, desc: str):
        result = await self.update_sticker(sticker_id, desc=desc)
        return {key: result[key] for key in ("id", "desc", "path")}

    async def update_sticker(
        self, sticker_id: str, *, desc: str | None = None, enabled: bool | None = None
    ):
        sid = str(sticker_id)
        if sid not in self._sticker_cache:
            raise KeyError(sid)
        if not await self.db.update_sticker(sid, desc=desc, enabled=enabled):
            raise KeyError(sid)
        info = self._get_sticker(sid)
        if info is None:
            raise KeyError(sid)
        if desc is not None:
            info.desc = desc
        if enabled is not None:
            info.enabled = enabled
        sticker = self._sticker_cache[sid]
        if isinstance(sticker, dict):
            sticker.update(info)
        return {
            "id": sid,
            "desc": info.desc,
            "path": info.path,
            "enabled": info.enabled,
        }

    async def delete_sticker(self, sticker_id: str, delete_file: bool = False):
        sid = str(sticker_id)
        sticker = self._sticker_cache.pop(sid, None)
        if not sticker:
            raise KeyError(sid)
        path = sticker.get("path")
        if path:
            self._sticker_paths = [p for p in self._sticker_paths if p != path]
            file_path = os.path.join(self.sticker_folder, path)
            if delete_file and os.path.exists(file_path):
                try:
                    os.remove(file_path)
                except Exception as e:
                    logger.error(f"Error deleting sticker file {file_path}: {e}")
        await self.db.delete_sticker(sid)

    def set_sticker_extra(self, sticker_id: str, key: int | str, value: Any):
        sticker_info_dict = self._sticker_cache.get(sticker_id)
        if sticker_info_dict:
            if key is None:
                return False
            sticker_info_dict.setdefault("extra", {})[key] = value
            return True
        return False

    def get_sticker_extra(self, sticker_id: str, key: int | str | None = None):
        sticker_info_dict = self._sticker_cache.get(sticker_id)
        if sticker_info_dict is None:
            raise KeyError(sticker_id)

        if key is None:
            return deepcopy(sticker_info_dict.get("extra", {}))

        value = sticker_info_dict.get("extra", {}).get(key)
        return deepcopy(value)

    async def add_sticker(
        self,
        file_bytes: bytes,
        original_filename: str,
        sticker_id: str | None = None,
        desc: str | None = None,
    ):
        if not original_filename:
            raise ValueError("File name is required")
        base_name = os.path.basename(original_filename)
        name_only, ext = os.path.splitext(base_name)
        if not ext:
            ext = ".png"
        final_desc = desc or ""
        # Resolve the sticker id before building the stored filename so the id
        # can be used to keep filenames unique.
        if sticker_id and str(sticker_id).strip():
            sid = str(sticker_id).strip()
            if sid in self._sticker_cache:
                raise ValueError(f"Sticker id {sid} already exists")
            if sid.isdigit():
                try:
                    numeric_id = int(sid)
                    self._sticker_index = max(self._sticker_index, numeric_id)
                except Exception:
                    pass
        else:
            self._sticker_index += 1
            sid = str(self._sticker_index)
        # Sanitize the name to prevent path traversal (e.g. "../secret")
        safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", name_only)
        if not safe_name or safe_name in (".", ".."):
            safe_name = "file"
        filename = f"{safe_name}{ext}"
        os.makedirs(self.sticker_folder, exist_ok=True)
        file_path = os.path.join(self.sticker_folder, filename)
        if os.path.exists(file_path):
            filename = f"{safe_name}_{uuid.uuid4().hex}{ext}"
            file_path = os.path.join(self.sticker_folder, filename)
        with open(file_path, "wb") as f:
            f.write(file_bytes)
        await self.register_sticker(filename, final_desc, sid)
        return {
            "id": sid,
            "desc": final_desc,
            "path": filename,
        }
