import asyncio
import threading
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from core.sticker_manager import StickerManager


@pytest.mark.anyio
@pytest.mark.parametrize("write_fails", [False, True])
async def test_cancelled_upload_keeps_lock_until_writer_finishes(
    tmp_path, monkeypatch, write_fails,
):
    database = AsyncMock()
    manager = StickerManager(database)
    manager.sticker_folder = str(tmp_path)
    started = asyncio.Event()
    release = threading.Event()
    loop = asyncio.get_running_loop()
    original_write = Path.write_bytes

    def delayed_write(path, content):
        if content == b"cancelled-upload":
            loop.call_soon_threadsafe(started.set)
            assert release.wait(10), "Timed out waiting to release sticker writer"
            if write_fails:
                raise OSError("Cancelled sticker write failed")
        return original_write(path, content)

    monkeypatch.setattr(Path, "write_bytes", delayed_write)
    first = asyncio.create_task(manager.add_sticker(b"cancelled-upload", "same.png"))
    second = None
    try:
        await asyncio.wait_for(started.wait(), timeout=5)
        first.cancel()
        await asyncio.sleep(0)
        first.cancel()
        await asyncio.sleep(0)
        assert not first.done()
        second = asyncio.create_task(manager.add_sticker(b"successful-upload", "same.png"))
        await asyncio.sleep(0)
        assert not second.done()
    finally:
        release.set()
        results = await asyncio.gather(
            *([first, second] if second is not None else [first]),
            return_exceptions=True,
        )

    assert isinstance(results[0], asyncio.CancelledError)
    registered = results[1]
    assert isinstance(registered, dict)
    assert (tmp_path / registered["path"]).read_bytes() == b"successful-upload"
    assert list(manager.sticker_dict) == [registered["id"]]
    database.add_sticker.assert_awaited_once_with(
        registered["id"], "", registered["path"], extra={},
    )
