from fastapi import Depends, File, Form, HTTPException, UploadFile, status

from core.logging_manager import get_logger
from core.utils.path_utils import get_data_path
from webui.models import StickerItem, StickerUpdateRequest
from webui.routes.auth import require_auth
from webui.routes.base import RouteDefinition, Routes

logger = get_logger("webui", "blue")

# Upper bound for uploaded sticker files (20 MB)
MAX_STICKER_UPLOAD_BYTES = 20 * 1024 * 1024


class StickersRoutes(Routes):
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
        stickers: list[StickerItem] = []
        sticker_folder = get_data_path() / "sticker"
        for sticker_id, info in self.lifecycle.sticker_manager.iter_stickers():
            path = info.path
            desc = info.desc
            if not path:
                continue
            file_path = sticker_folder / path
            if not file_path.exists():
                continue
            stickers.append(
                StickerItem(
                    id=str(sticker_id),
                    desc=str(desc),
                    path=str(path),
                    enabled=info.enabled,
                )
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
        if not getattr(self.lifecycle, "sticker_manager", None):
            raise HTTPException(status_code=404, detail="Sticker manager not available")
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
        return StickerItem(id=result["id"], desc=result["desc"], path=result["path"])

    async def get_sticker(self, sticker_id: str):
        sid = str(sticker_id)
        if getattr(self.lifecycle, "sticker_manager", None):
            info = self.lifecycle.sticker_manager.get_sticker(sid)
            if info is None:
                raise HTTPException(status_code=404, detail="Sticker not found")
            path = info.path
            desc = info.desc
        else:
            raise HTTPException(status_code=404, detail="Sticker manager not available")
        if not path:
            raise HTTPException(status_code=404, detail="Sticker not found")
        file_path = get_data_path() / "sticker" / path
        if not file_path.exists():
            raise HTTPException(status_code=404, detail="Sticker not found")
        return StickerItem(id=sid, desc=str(desc), path=str(path), enabled=info.enabled)

    async def update_sticker(self, sticker_id: str, payload: StickerUpdateRequest):
        if getattr(self.lifecycle, "sticker_manager", None):
            try:
                result = await self.lifecycle.sticker_manager.update_sticker(
                    sticker_id, desc=payload.desc, enabled=payload.enabled
                )
            except KeyError:
                raise HTTPException(status_code=404, detail="Sticker not found")
            except Exception as e:
                logger.error(f"Error updating sticker {sticker_id}: {e}")
                raise HTTPException(status_code=500, detail="Failed to update sticker")
            return StickerItem(**result)
        raise HTTPException(status_code=404, detail="Sticker manager not available")

    async def delete_sticker(self, sticker_id: str, delete_file: bool = False):
        if getattr(self.lifecycle, "sticker_manager", None):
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
