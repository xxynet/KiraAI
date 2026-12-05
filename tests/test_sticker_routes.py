import asyncio
import io
import json
import threading

import pytest
from fastapi import FastAPI, HTTPException
from starlette.datastructures import UploadFile

from webui.routes import stickers as stickers_module
from webui.routes.stickers import StickersRoutes


@pytest.fixture
def routes(tmp_path, monkeypatch):
    monkeypatch.setattr(stickers_module, "get_data_path", lambda: tmp_path)
    return StickersRoutes(FastAPI(), None)


def _upload(filename="same.png", data=b"img"):
    return UploadFile(file=io.BytesIO(data), filename=filename)


def test_publish_config_commits_and_consumes_temp(tmp_path):
    tmp_config = tmp_path / "sticker.json.abc.tmp"
    blob = tmp_path / "a.png"
    target = tmp_path / "sticker.json"
    tmp_config.write_text('{"1": {"path": "a.png"}}', encoding="utf-8")
    blob.write_bytes(b"img")

    stickers_module._publish_config(tmp_config, target, blob)

    assert json.loads(target.read_text(encoding="utf-8")) == {"1": {"path": "a.png"}}
    assert not tmp_config.exists()
    assert blob.exists()


def test_publish_config_removes_owned_files_on_failure(tmp_path, monkeypatch):
    tmp_config = tmp_path / "sticker.json.abc.tmp"
    blob = tmp_path / "a.png"
    target = tmp_path / "sticker.json"
    tmp_config.write_text('{"1": {}}', encoding="utf-8")
    blob.write_bytes(b"img")
    target.write_text("{}", encoding="utf-8")

    def locked(*args, **kwargs):
        raise OSError("locked")

    monkeypatch.setattr(stickers_module.os, "replace", locked)
    with pytest.raises(OSError, match="locked"):
        stickers_module._publish_config(tmp_config, target, blob)

    assert not tmp_config.exists()
    assert not blob.exists()
    assert json.loads(target.read_text(encoding="utf-8")) == {}


def test_sticker_route_init_sweeps_stale_config_temps(tmp_path, monkeypatch):
    monkeypatch.setattr(stickers_module, "get_data_path", lambda: tmp_path)
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    stale = config_dir / "sticker.json.deadbeef.tmp"
    stale.write_text("{}", encoding="utf-8")

    StickersRoutes(FastAPI(), None)

    assert not stale.exists()


@pytest.mark.anyio
async def test_concurrent_fallback_uploads_keep_every_entry(routes, tmp_path):
    first, second = await asyncio.gather(
        routes.add_sticker(file=_upload(), id=None, description=None),
        routes.add_sticker(file=_upload(), id=None, description=None),
    )

    config = json.loads(
        (tmp_path / "config" / "sticker.json").read_text(encoding="utf-8")
    )
    assert sorted(config) == ["1", "2"]
    assert first.path != second.path
    for item in (first, second):
        assert (tmp_path / "sticker" / item.path).read_bytes() == b"img"


@pytest.mark.anyio
async def test_fallback_duplicate_id_maps_to_400(routes, tmp_path):
    await routes.add_sticker(file=_upload(), id="1", description=None)
    config_path = tmp_path / "config" / "sticker.json"
    config_before = json.loads(config_path.read_text(encoding="utf-8"))
    files_before = sorted(item.name for item in (tmp_path / "sticker").iterdir())

    with pytest.raises(HTTPException) as exc:
        await routes.add_sticker(file=_upload(), id="1", description=None)

    assert exc.value.status_code == 400
    assert exc.value.detail == "Sticker id already exists"
    assert json.loads(config_path.read_text(encoding="utf-8")) == config_before
    assert sorted(item.name for item in (tmp_path / "sticker").iterdir()) == files_before


@pytest.mark.anyio
async def test_cancelled_fallback_during_config_write_keeps_no_blob(
    routes, tmp_path, monkeypatch
):
    started = asyncio.Event()
    release = threading.Event()
    loop = asyncio.get_running_loop()
    original_write = stickers_module._write_text_durably

    def delayed_write(path, text):
        if path.name.startswith("sticker.json.") and path.name.endswith(".tmp"):
            loop.call_soon_threadsafe(started.set)
            assert release.wait(10), "Timed out waiting to release config writer"
        return original_write(path, text)

    monkeypatch.setattr(stickers_module, "_write_text_durably", delayed_write)
    task = asyncio.create_task(
        routes._add_sticker_fallback(b"img", "same.png", None, None)
    )
    try:
        await asyncio.wait_for(started.wait(), timeout=5)
        task.cancel()
        await asyncio.sleep(0)
    finally:
        release.set()

    with pytest.raises(asyncio.CancelledError):
        await task
    # Nothing was committed yet, so neither the blob nor the temp survives.
    assert list((tmp_path / "sticker").iterdir()) == []
    config_dir = tmp_path / "config"
    assert not config_dir.exists() or list(config_dir.glob("*.tmp")) == []


@pytest.mark.anyio
async def test_cancelled_fallback_during_publish_keeps_committed_blob(
    routes, tmp_path, monkeypatch
):
    started = asyncio.Event()
    release = threading.Event()
    loop = asyncio.get_running_loop()
    original_publish = stickers_module._publish_config

    def delayed_publish(tmp_path_arg, config_path, blob_path):
        loop.call_soon_threadsafe(started.set)
        assert release.wait(10), "Timed out waiting to release config publish"
        return original_publish(tmp_path_arg, config_path, blob_path)

    monkeypatch.setattr(stickers_module, "_publish_config", delayed_publish)
    task = asyncio.create_task(
        routes._add_sticker_fallback(b"img", "same.png", None, None)
    )
    try:
        await asyncio.wait_for(started.wait(), timeout=5)
        task.cancel()
        await asyncio.sleep(0)
    finally:
        release.set()

    with pytest.raises(asyncio.CancelledError):
        await task
    # The publish worker completed, so the config row must keep its blob.
    config = json.loads(
        (tmp_path / "config" / "sticker.json").read_text(encoding="utf-8")
    )
    assert config == {"1": {"desc": "", "path": "same.png"}}
    assert (tmp_path / "sticker" / "same.png").read_bytes() == b"img"
    assert list((tmp_path / "config").glob("*.tmp")) == []


@pytest.mark.anyio
async def test_cancelled_fallback_upload_settles_before_release(
    routes, tmp_path, monkeypatch
):
    started = asyncio.Event()
    release = threading.Event()
    loop = asyncio.get_running_loop()
    original_write = stickers_module._write_text_durably

    def delayed_write(path, text):
        if path.name.startswith("sticker.json.") and path.name.endswith(".tmp"):
            loop.call_soon_threadsafe(started.set)
            assert release.wait(10), "Timed out waiting to release config writer"
        return original_write(path, text)

    monkeypatch.setattr(stickers_module, "_write_text_durably", delayed_write)
    task = asyncio.create_task(
        routes.add_sticker(file=_upload(), id=None, description=None)
    )
    try:
        await asyncio.wait_for(started.wait(), timeout=5)
        task.cancel()
        await asyncio.sleep(0)
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done(), "fallback upload released before config commit"
    finally:
        release.set()

    with pytest.raises(asyncio.CancelledError):
        await task

    # The shielded block committed fully: exactly one entry and one file, with
    # no config temp file left behind.
    config = json.loads(
        (tmp_path / "config" / "sticker.json").read_text(encoding="utf-8")
    )
    assert sorted(config) == ["1"]
    files = list((tmp_path / "sticker").iterdir())
    assert [item.name for item in files] == [config["1"]["path"]]
    assert list((tmp_path / "config").glob("*.tmp")) == []
