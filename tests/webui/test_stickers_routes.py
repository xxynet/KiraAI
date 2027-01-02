from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI, HTTPException, UploadFile

from core.db.db_mgr import DatabaseManager
from core.db.service import DatabaseService
from core.plugin.builtin_plugins.sticker.main import build_sticker_tag
from core.sticker_manager import StickerManager
from webui.models import StickerUpdateRequest
from webui.routes.stickers import StickersRoutes


@pytest.mark.anyio
async def test_upload_returns_404_when_manager_is_unavailable():
    routes = StickersRoutes(FastAPI(), SimpleNamespace(sticker_manager=None))
    upload = UploadFile(BytesIO(b"image"), filename="face.png")
    with pytest.raises(HTTPException) as error:
        await routes.add_sticker(upload, id=None, description=None)
    assert error.value.status_code == 404


@pytest.mark.anyio
async def test_upload_uses_sticker_manager():
    result = {"id": "1", "desc": "happy", "path": "face.png"}
    manager = SimpleNamespace(add_sticker=AsyncMock(return_value=result))
    routes = StickersRoutes(FastAPI(), SimpleNamespace(sticker_manager=manager))
    upload = UploadFile(BytesIO(b"image"), filename="face.png")
    item = await routes.add_sticker(upload, id=" 1 ", description=" happy ")
    manager.add_sticker.assert_awaited_once_with(
        file_bytes=b"image", original_filename="face.png", sticker_id="1", desc="happy",
    )
    assert (item.id, item.desc, item.path) == ("1", "happy", "face.png")
    assert item.enabled


@pytest.mark.anyio
async def test_toggle_sticker_preserves_description_and_filters_prompt(tmp_path, monkeypatch):
    monkeypatch.setattr("webui.routes.stickers.get_data_path", lambda: tmp_path)
    (tmp_path / "sticker").mkdir()
    (tmp_path / "sticker" / "face.png").touch()
    db = DatabaseManager("sqlite+aiosqlite:///:memory:")
    await db.init()
    try:
        service = DatabaseService(db)
        await service.init_tables()
        await service.add_sticker("1", "happy", "face.png", extra={"tag": "face"})
        manager = StickerManager(service)
        await manager._load_from_db()
        routes = StickersRoutes(FastAPI(), SimpleNamespace(sticker_manager=manager))
        assert (await routes.get_sticker("1")).enabled

        item = await routes.update_sticker("1", StickerUpdateRequest(enabled=False))
        assert not item.enabled and item.desc == "happy"
        await routes.update_sticker("1", StickerUpdateRequest(desc="smiling"))
        await manager._load_from_db()
        [item] = await routes.list_stickers()
        assert not item.enabled and item.desc == "smiling"
        assert manager.get_sticker_extra("1", "tag") == "face"
        assert "[1]" not in build_sticker_tag(manager).description

        await routes.update_sticker("1", StickerUpdateRequest(enabled=True))
        await manager._load_from_db()
        assert "[1] smiling" in build_sticker_tag(manager).description
    finally:
        await db.dispose()
