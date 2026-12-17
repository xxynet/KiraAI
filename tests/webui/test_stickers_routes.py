from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI, HTTPException, UploadFile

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
