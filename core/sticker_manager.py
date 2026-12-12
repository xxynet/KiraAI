import asyncio
import contextlib
import inspect
import os
import re
import uuid
from collections.abc import Callable
from copy import deepcopy
from pathlib import Path
from typing import Any

from core.db.service import DatabaseService
from core.logging_manager import get_logger
from core.utils.async_utils import run_async, run_sync
from core.utils.path_utils import get_data_path

logger = get_logger("sticker", "orange")


class StickerManager:
    def __init__(self, db: DatabaseService) -> None:
        self.db = db
        self.sticker_folder = f"{get_data_path()}/sticker"
        self._sticker_cache: dict = {}
        self._sticker_paths: list = []
        self._sticker_index: int = 0
        self._on_registered_callbacks: list[Callable] = []
        self._write_lock = asyncio.Lock()
        # Serializes publish + register (and scanner registration) with the
        # worker that performs them. Unlike _write_lock this is acquired inside
        # the shielded commit task, so a caller that gives up waiting cannot
        # release it while the commit is still publishing.
        self._publish_lock = asyncio.Lock()

    async def init(self) -> None:
        """Load stickers from database into memory cache."""
        os.makedirs(self.sticker_folder, exist_ok=True)
        # Drop uploads interrupted by a crash; they were never committed. They
        # live in a dedicated subdirectory so a published sticker can never
        # collide with the staging name.
        upload_dir = Path(self.sticker_folder) / ".uploading"
        if upload_dir.is_dir():
            for stale in upload_dir.glob("*"):
                with contextlib.suppress(OSError):
                    stale.unlink(missing_ok=True)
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
                sid = row["id"]
                try:
                    return (0, int(sid))
                except ValueError:
                    return (1, sid)

            rows.sort(key=_sort_key)

            self._sticker_cache = {}
            self._sticker_paths = []
            numeric_ids = []
            for row in rows:
                sid = row["id"]
                self._sticker_cache[sid] = {
                    "desc": row["desc"],
                    "path": row["path"],
                    "extra": row.get("extra") or {},
                }
                self._sticker_paths.append(row["path"])
                if sid.isdigit():
                    numeric_ids.append(int(sid))
            self._sticker_index = max(numeric_ids) if numeric_ids else 0
        except Exception as e:
            logger.error(f"Error loading stickers from database: {e}")
            self._sticker_cache = {}
            self._sticker_paths = []

    @property
    def sticker_dict(self) -> dict:
        return self._sticker_cache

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

        self._sticker_cache[sid] = {"desc": desc, "path": filename, "extra": {}}
        self._sticker_paths.append(filename)

        asyncio.create_task(
            self._fire_registered(sid, {"desc": desc, "path": filename})
        )

    async def register_scanned_sticker(self, filename: str, desc: str) -> bool:
        """Register a file found by the scanner unless it is already handled.

        Uploads publish and register while holding ``_write_lock`` and
        ``_publish_lock``; taking the same locks here makes the existence +
        duplicate checks atomic with the upload commit instead of racing its
        publish/register window.
        """
        async with self._write_lock, self._publish_lock:
            if filename in self._sticker_paths:
                return False
            if not os.path.exists(os.path.join(self.sticker_folder, filename)):
                return False
            await self.register_sticker(filename, desc)
            return True

    async def update_sticker_desc(self, sticker_id: str, desc: str):
        sid = str(sticker_id)
        sticker = self._sticker_cache.get(sid)
        if not sticker:
            raise KeyError(sid)
        await self.db.update_sticker(sid, desc=desc)
        sticker["desc"] = desc
        return {
            "id": sid,
            "desc": sticker.get("desc") or "",
            "path": sticker.get("path") or "",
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
        # Serialize id/filename selection with the write so concurrent uploads
        # cannot pick the same name or register the same id.
        async with self._write_lock:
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
            os.makedirs(self.sticker_folder, exist_ok=True)
            upload_dir = os.path.join(self.sticker_folder, ".uploading")
            os.makedirs(upload_dir, exist_ok=True)
            upload_path = os.path.join(upload_dir, uuid.uuid4().hex)
            try:
                await run_sync(
                    Path(upload_path).write_bytes, file_bytes, settle_timeout=10.0
                )
                # Publish and register as one unit so a cancellation can never
                # leave a written file without its database row.
                filename = await run_async(
                    self._commit_sticker(upload_path, safe_name, ext, final_desc, sid),
                    settle_timeout=15.0,
                )
            except BaseException:
                with contextlib.suppress(OSError):
                    Path(upload_path).unlink(missing_ok=True)
                raise
            return {
                "id": sid,
                "desc": final_desc,
                "path": filename,
            }

    async def _commit_sticker(
        self,
        upload_path: str,
        safe_name: str,
        ext: str,
        desc: str,
        sid: str,
    ) -> str:
        async with self._publish_lock:
            # A commit abandoned by its caller can still be running after the
            # lock it was selected under has been released. Re-check the id and
            # the target name here so it cannot duplicate a row or overwrite a
            # sticker published in the meantime.
            if sid in self._sticker_cache:
                raise ValueError(f"Sticker id {sid} already exists")
            filename = f"{safe_name}{ext}"
            file_path = os.path.join(self.sticker_folder, filename)
            if os.path.exists(file_path):
                filename = f"{safe_name}_{uuid.uuid4().hex}{ext}"
                file_path = os.path.join(self.sticker_folder, filename)
            await run_sync(os.replace, upload_path, file_path, settle_timeout=10.0)
            try:
                await self.register_sticker(filename, desc, sid)
            except asyncio.CancelledError:
                raise
            except Exception:
                # Only roll the file back when no row references it.
                if (
                    sid not in self._sticker_cache
                    and filename not in self._sticker_paths
                ):
                    with contextlib.suppress(OSError):
                        await run_sync(
                            os.replace, file_path, upload_path, settle_timeout=10.0
                        )
                raise
            return filename
