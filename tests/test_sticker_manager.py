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


@pytest.mark.anyio
async def test_cancelled_upload_leaves_no_partial_file(tmp_path, monkeypatch):
    database = AsyncMock()
    manager = StickerManager(database)
    manager.sticker_folder = str(tmp_path)
    started = asyncio.Event()
    release = threading.Event()
    loop = asyncio.get_running_loop()
    original_write = Path.write_bytes

    def delayed_write(path, content):
        if content == b"cancelled":
            loop.call_soon_threadsafe(started.set)
            assert release.wait(10), "Timed out waiting to release sticker writer"
        return original_write(path, content)

    monkeypatch.setattr(Path, "write_bytes", delayed_write)
    task = asyncio.create_task(manager.add_sticker(b"cancelled", "same.png"))
    try:
        await asyncio.wait_for(started.wait(), timeout=5)
        task.cancel()
        await asyncio.sleep(0)
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done()
    finally:
        release.set()

    with pytest.raises(asyncio.CancelledError):
        await task
    assert [item.name for item in tmp_path.iterdir()] == [".uploading"]
    assert list((tmp_path / ".uploading").iterdir()) == []
    database.add_sticker.assert_not_awaited()


@pytest.mark.anyio
async def test_init_removes_stale_upload_files(tmp_path):
    database = AsyncMock()
    database.list_stickers.return_value = []
    manager = StickerManager(database)
    manager.sticker_folder = str(tmp_path)
    upload_dir = tmp_path / ".uploading"
    upload_dir.mkdir()
    (upload_dir / "deadbeef").write_bytes(b"partial")

    await manager.init()

    assert list(upload_dir.iterdir()) == []


@pytest.mark.anyio
async def test_concurrent_commits_with_same_id_register_once(tmp_path):
    database = AsyncMock()
    manager = StickerManager(database)
    manager.sticker_folder = str(tmp_path)
    (tmp_path / ".uploading").mkdir()
    uploads = []
    for index in range(2):
        staged = tmp_path / ".uploading" / f"u{index}"
        staged.write_bytes(f"data{index}".encode())
        uploads.append((str(staged), f"pic{index}"))

    results = await asyncio.gather(
        *[
            manager._commit_sticker(upload, name, ".png", "", "7")
            for upload, name in uploads
        ],
        return_exceptions=True,
    )

    errors = [result for result in results if isinstance(result, ValueError)]
    assert len(errors) == 1
    assert database.add_sticker.await_count == 1
    published = [item for item in tmp_path.iterdir() if item.suffix == ".png"]
    assert len(published) == 1


@pytest.mark.anyio
async def test_commit_reallocates_name_taken_after_selection(tmp_path):
    database = AsyncMock()
    manager = StickerManager(database)
    manager.sticker_folder = str(tmp_path)
    (tmp_path / "same.png").write_bytes(b"existing")
    upload = tmp_path / ".uploading" / "staged"
    upload.parent.mkdir()
    upload.write_bytes(b"new")

    filename = await manager._commit_sticker(str(upload), "same", ".png", "", "1")

    assert filename != "same.png"
    assert filename.startswith("same_") and filename.endswith(".png")
    assert (tmp_path / "same.png").read_bytes() == b"existing"
    assert (tmp_path / filename).read_bytes() == b"new"


@pytest.mark.anyio
async def test_commit_aborts_when_id_registered_meanwhile(tmp_path):
    database = AsyncMock()
    manager = StickerManager(database)
    manager.sticker_folder = str(tmp_path)
    manager._sticker_cache["1"] = {"desc": "", "path": "other.png", "extra": {}}
    upload = tmp_path / ".uploading" / "staged"
    upload.parent.mkdir()
    upload.write_bytes(b"new")

    with pytest.raises(ValueError, match="already exists"):
        await manager._commit_sticker(str(upload), "same", ".png", "", "1")

    assert not (tmp_path / "same.png").exists()
    database.add_sticker.assert_not_awaited()


@pytest.mark.anyio
async def test_scanned_registration_skips_registered_and_missing_files(tmp_path):
    database = AsyncMock()
    manager = StickerManager(database)
    manager.sticker_folder = str(tmp_path)
    (tmp_path / "new.png").write_bytes(b"new")

    assert await manager.register_scanned_sticker("new.png", "desc") is True
    assert await manager.register_scanned_sticker("new.png", "other") is False
    assert await manager.register_scanned_sticker("gone.png", "desc") is False

    database.add_sticker.assert_awaited_once()


@pytest.mark.anyio
async def test_failed_registration_keeps_file_registered_by_scanner(tmp_path):
    database = AsyncMock()
    manager = StickerManager(database)
    manager.sticker_folder = str(tmp_path)

    async def scanner_wins(*args, **kwargs):
        # The scanner registered the same path while the insert was in flight.
        manager._sticker_paths.append("same.png")
        raise RuntimeError("duplicate row")

    database.add_sticker.side_effect = scanner_wins

    with pytest.raises(RuntimeError, match="duplicate row"):
        await manager.add_sticker(b"content", "same.png")

    # The file is referenced by the scanner's row, so it must stay published.
    assert (tmp_path / "same.png").read_bytes() == b"content"
    assert list((tmp_path / ".uploading").iterdir()) == []


@pytest.mark.anyio
async def test_failed_registration_leaves_no_published_file(tmp_path):
    database = AsyncMock()
    database.add_sticker.side_effect = RuntimeError("db down")
    manager = StickerManager(database)
    manager.sticker_folder = str(tmp_path)

    with pytest.raises(RuntimeError, match="db down"):
        await manager.add_sticker(b"content", "same.png")

    assert [item.name for item in tmp_path.iterdir()] == [".uploading"]
    assert list((tmp_path / ".uploading").iterdir()) == []
