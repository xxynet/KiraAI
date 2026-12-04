import asyncio
import contextlib
import json
import os
import re
import uuid

from fastapi import Depends, File, Form, HTTPException, UploadFile, status

from core.logging_manager import get_logger
from core.utils.async_utils import run_async, run_sync
from core.utils.path_utils import get_data_path
from webui.models import StickerItem, StickerUpdateRequest
from webui.routes.auth import require_auth
from webui.routes.base import RouteDefinition, Routes

logger = get_logger("webui", "blue")

# Upper bound for uploaded sticker files (20 MB)
MAX_STICKER_UPLOAD_BYTES = 20 * 1024 * 1024


def _write_text_durably(path, text: str) -> None:
    # Match config_loader: flush + fsync so a power loss cannot leave a
    # zero-length sticker.json that hides every existing entry.
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
        fh.flush()
        os.fsync(fh.fileno())


def _publish_config(tmp_path, config_path, blob_path) -> None:
    # Runs in the worker thread so cleanup still happens when the caller has
    # stopped waiting: on failure this upload's temp and blob are unreferenced.
    try:
        os.replace(tmp_path, config_path)
    except BaseException:
        for path in (tmp_path, blob_path):
            with contextlib.suppress(OSError):
                path.unlink(missing_ok=True)
        raise


class StickersRoutes(Routes):
    def __init__(self, app, lifecycle=None):
        super().__init__(app, lifecycle)
        # Serialize fallback uploads: id/filename selection and the shared
        # sticker config read-modify-write must not interleave.
        self._upload_lock = asyncio.Lock()
        # Remove temp files left behind by an interrupted upload in a previous
        # process; in-flight uploads use unique names and hold the lock.
        with contextlib.suppress(OSError):
            for stale in (get_data_path() / "config").glob("sticker.json.*.tmp"):
                stale.unlink(missing_ok=True)

    def get_routes(self):
        return [
            RouteDefinition(
                path="/api/stickers",
                methods=["GET"],
                endpoint=self.list_stickers,
                response_model=list[StickerItem],
                tags=["stickers"],
                dependencies=[Depends(require_auth)],
            ),
            RouteDefinition(
                path="/api/stickers",
                methods=["POST"],
                endpoint=self.add_sticker,
                response_model=StickerItem,
                tags=["stickers"],
                dependencies=[Depends(require_auth)],
            ),
            RouteDefinition(
                path="/api/stickers/{sticker_id}",
                methods=["GET"],
                endpoint=self.get_sticker,
                response_model=StickerItem,
                tags=["stickers"],
                dependencies=[Depends(require_auth)],
            ),
            RouteDefinition(
                path="/api/stickers/{sticker_id}",
                methods=["PUT"],
                endpoint=self.update_sticker,
                response_model=StickerItem,
                tags=["stickers"],
                dependencies=[Depends(require_auth)],
            ),
            RouteDefinition(
                path="/api/stickers/{sticker_id}",
                methods=["DELETE"],
                endpoint=self.delete_sticker,
                status_code=status.HTTP_204_NO_CONTENT,
                tags=["stickers"],
                dependencies=[Depends(require_auth)],
            ),
        ]

    async def list_stickers(self):
        data = self.lifecycle.sticker_manager.sticker_dict

        stickers: list[StickerItem] = []
        if not isinstance(data, dict):
            return stickers
        sticker_folder = get_data_path() / "sticker"
        for sticker_id, info in data.items():
            if not isinstance(info, dict):
                continue
            path = info.get("path")
            desc = info.get("desc") or ""
            if not path:
                continue
            file_path = sticker_folder / path
            if not file_path.exists():
                continue
            stickers.append(
                StickerItem(id=str(sticker_id), desc=str(desc), path=str(path))
            )
        return stickers

    async def add_sticker(
        self,
        file: UploadFile = File(...),
        id: str | None = Form(None),
        description: str | None = Form(None),
    ):
        if not file or not file.filename:
            raise HTTPException(status_code=400, detail="Sticker file is required")
        try:
            file_bytes = await file.read(MAX_STICKER_UPLOAD_BYTES + 1)
        except Exception as e:
            logger.error(f"Failed to read uploaded sticker file: {e}")
            raise HTTPException(status_code=500, detail="Failed to read sticker file")
        if len(file_bytes) > MAX_STICKER_UPLOAD_BYTES:
            raise HTTPException(
                status_code=413, detail="Sticker file exceeds the size limit"
            )
        sticker_id = id.strip() if id else None
        desc = description.strip() if description else None
        if self.lifecycle and getattr(self.lifecycle, "sticker_manager", None):
            try:
                result = await self.lifecycle.sticker_manager.add_sticker(
                    file_bytes=file_bytes,
                    original_filename=file.filename,
                    sticker_id=sticker_id,
                    desc=desc,
                )
            except ValueError as e:
                raise HTTPException(status_code=400, detail=str(e))
            except Exception as e:
                logger.error(f"Error adding sticker: {e}")
                raise HTTPException(status_code=500, detail="Failed to add sticker")
            return StickerItem(
                id=result["id"], desc=result["desc"], path=result["path"]
            )

        return await run_async(
            self._add_sticker_fallback(file_bytes, file.filename, sticker_id, desc),
            settle_timeout=10.0,
        )

    async def _add_sticker_fallback(
        self,
        file_bytes: bytes,
        original_filename: str,
        sticker_id: str | None,
        desc: str | None,
    ):
        # Run the whole read-modify-write as one shielded unit: on cancellation
        # the caller waits until it has fully committed, so the lock is never
        # released while a worker still mutates these files.
        async with self._upload_lock:
            sticker_config_path = get_data_path() / "config" / "sticker.json"
            try:
                if sticker_config_path.exists():
                    content = await run_sync(
                        sticker_config_path.read_text,
                        encoding="utf-8",
                        settle_timeout=10.0,
                    )
                    data = json.loads(content) if content.strip() else {}
                else:
                    data = {}
            except Exception as e:
                logger.error(f"Failed to load stickers from {sticker_config_path}: {e}")
                raise HTTPException(status_code=500, detail="Failed to load stickers")
            if not isinstance(data, dict):
                data = {}
            sid = None
            if sticker_id:
                if sticker_id in data:
                    raise HTTPException(
                        status_code=400, detail="Sticker id already exists"
                    )
                sid = sticker_id
            else:
                numeric_ids = []
                for key in data:
                    if isinstance(key, str) and key.isdigit():
                        try:
                            numeric_ids.append(int(key))
                        except Exception:
                            continue
                next_id = max(numeric_ids) + 1 if numeric_ids else 1
                sid = str(next_id)
            sticker_folder = get_data_path() / "sticker"
            try:
                sticker_folder.mkdir(parents=True, exist_ok=True)
            except Exception as e:
                logger.error(f"Failed to create sticker folder {sticker_folder}: {e}")
                raise HTTPException(
                    status_code=500, detail="Failed to prepare sticker folder"
                )
            from pathlib import Path as _Path

            base_name = _Path(original_filename).name
            name_only = _Path(base_name).stem
            ext = _Path(base_name).suffix
            if not ext:
                ext = ".png"
            # Sanitize the name to prevent path traversal (e.g. "../secret")
            safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", name_only)
            if not safe_name or safe_name in (".", ".."):
                safe_name = "file"
            filename = f"{safe_name}{ext}"
            file_path = sticker_folder / filename
            if file_path.exists():
                filename = f"{safe_name}_{uuid.uuid4().hex}{ext}"
                file_path = sticker_folder / filename
            try:
                await run_sync(file_path.write_bytes, file_bytes, settle_timeout=10.0)
            except Exception as e:
                logger.error(f"Failed to save sticker file {file_path}: {e}")
                raise HTTPException(
                    status_code=500, detail="Failed to save sticker file"
                )
            except BaseException:
                with contextlib.suppress(OSError):
                    file_path.unlink(missing_ok=True)
                raise
            final_desc = desc or ""
            data[sid] = {"desc": final_desc, "path": filename}
            # Unique per attempt: if a cancelled worker outlives its settle
            # deadline, a later upload must not share (and have stolen) its
            # staging file.
            tmp_config = sticker_config_path.with_name(
                f"{sticker_config_path.name}.{uuid.uuid4().hex}.tmp"
            )
            replace_started = False
            try:
                sticker_config_path.parent.mkdir(parents=True, exist_ok=True)
                await run_sync(
                    _write_text_durably,
                    tmp_config,
                    json.dumps(data, indent=4, ensure_ascii=False),
                    settle_timeout=10.0,
                )
                replace_started = True
                await run_sync(
                    _publish_config,
                    tmp_config,
                    sticker_config_path,
                    file_path,
                    settle_timeout=10.0,
                )
            except Exception as e:
                with contextlib.suppress(OSError):
                    tmp_config.unlink(missing_ok=True)
                with contextlib.suppress(OSError):
                    file_path.unlink(missing_ok=True)
                logger.error(f"Failed to save stickers to {sticker_config_path}: {e}")
                raise HTTPException(status_code=500, detail="Failed to save stickers")
            except BaseException:
                # Before the replace starts nothing references either file, so
                # both can go. Once it has started the publish worker owns the
                # outcome: it either commits the config (keeping the blob
                # referenced) or removes both files on failure.
                if not replace_started:
                    with contextlib.suppress(OSError):
                        tmp_config.unlink(missing_ok=True)
                    with contextlib.suppress(OSError):
                        file_path.unlink(missing_ok=True)
                raise
            return StickerItem(id=sid, desc=final_desc, path=filename)

    async def get_sticker(self, sticker_id: str):
        sid = str(sticker_id)
        if self.lifecycle and getattr(self.lifecycle, "sticker_manager", None):
            sticker = self.lifecycle.sticker_manager.sticker_dict.get(sid)
            if not isinstance(sticker, dict):
                raise HTTPException(status_code=404, detail="Sticker not found")
            path = sticker.get("path") or ""
            desc = sticker.get("desc") or ""
        else:
            raise HTTPException(status_code=404, detail="Sticker manager not available")
        if not path:
            raise HTTPException(status_code=404, detail="Sticker not found")
        file_path = get_data_path() / "sticker" / path
        if not file_path.exists():
            raise HTTPException(status_code=404, detail="Sticker not found")
        return StickerItem(id=sid, desc=str(desc), path=str(path))

    async def update_sticker(self, sticker_id: str, payload: StickerUpdateRequest):
        desc = payload.desc or ""
        if self.lifecycle and getattr(self.lifecycle, "sticker_manager", None):
            try:
                result = await self.lifecycle.sticker_manager.update_sticker_desc(
                    sticker_id, desc
                )
            except KeyError:
                raise HTTPException(status_code=404, detail="Sticker not found")
            except Exception as e:
                logger.error(f"Error updating sticker {sticker_id}: {e}")
                raise HTTPException(status_code=500, detail="Failed to update sticker")
            return StickerItem(
                id=result["id"], desc=result["desc"], path=result["path"]
            )
        raise HTTPException(status_code=404, detail="Sticker manager not available")

    async def delete_sticker(self, sticker_id: str, delete_file: bool = False):
        if self.lifecycle and getattr(self.lifecycle, "sticker_manager", None):
            try:
                await self.lifecycle.sticker_manager.delete_sticker(
                    sticker_id, delete_file=delete_file
                )
            except KeyError:
                raise HTTPException(status_code=404, detail="Sticker not found")
            except Exception as e:
                logger.error(f"Error deleting sticker {sticker_id}: {e}")
                raise HTTPException(status_code=500, detail="Failed to delete sticker")
            return
        raise HTTPException(status_code=404, detail="Sticker manager not available")
