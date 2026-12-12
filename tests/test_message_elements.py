import asyncio
import base64
import copy
import os
import tempfile
import threading

import pytest

from core.chat import message_elements as me
from core.chat.message_elements import (
    At,
    ElementType,
    Emoji,
    File,
    Image,
    Json,
    Notice,
    Poke,
    Record,
    Reply,
    Sticker,
    Text,
    Video,
    _build_temp_file_path,
    _infer_mime_from_bytes,
    _move_no_clobber,
    check_base64,
)

# ── _move_no_clobber ─────────────────────────────────────────────

def test_move_no_clobber_increments_from_original_candidate(tmp_path):
    source = tmp_path / "source"
    source.write_bytes(b"new")
    candidate = tmp_path / "download.png"
    candidate.write_bytes(b"original")
    (tmp_path / "download_1.png").write_bytes(b"first duplicate")

    result = _move_no_clobber(str(source), str(candidate))

    assert result == str(tmp_path / "download_2.png")
    assert not source.exists()
    assert candidate.read_bytes() == b"original"
    assert (tmp_path / "download_1.png").read_bytes() == b"first duplicate"
    assert (tmp_path / "download_2.png").read_bytes() == b"new"


# ── _infer_mime_from_bytes ──────────────────────────────────────────

def test_infer_png():
    data = b'\x89PNG\r\n\x1a\n' + b'\x00' * 8
    assert _infer_mime_from_bytes(data) == "image/png"


def test_infer_gif():
    data = b'GIF89a' + b'\x00' * 8
    assert _infer_mime_from_bytes(data) == "image/gif"


def test_infer_webp():
    data = b'RIFF' + b'\x00' * 4 + b'WEBP' + b'\x00' * 4
    assert _infer_mime_from_bytes(data) == "image/webp"


def test_infer_jpeg():
    data = b'\xff\xd8\xff\xe0' + b'\x00' * 8
    assert _infer_mime_from_bytes(data) == "image/jpeg"


def test_infer_bmp():
    data = b'BM' + b'\x00' * 10
    assert _infer_mime_from_bytes(data) == "image/bmp"


def test_infer_unknown():
    data = b'\x00\x01\x02\x03\x04'
    assert _infer_mime_from_bytes(data) is None


def test_infer_short_data():
    assert _infer_mime_from_bytes(b'\x00\x01') is None


def test_infer_empty():
    assert _infer_mime_from_bytes(b'') is None


# ── check_base64 ────────────────────────────────────────────────────

def test_check_base64_valid():
    encoded = base64.b64encode(b"hello world").decode()
    assert check_base64(encoded) is True


def test_check_base64_invalid():
    assert check_base64("not!!!valid!!!base64!!!") is False


def test_check_base64_empty():
    assert check_base64("") is True


# ── Text / At / Reply / Emoji / Notice / Poke elements ─────────────

def test_text_element():
    t = Text("hello")
    assert t.type == ElementType.Text
    assert t.repr == "hello"


def test_at_element():
    a = At("123", nickname="Alice")
    assert a.type == ElementType.At
    assert a.repr == "[At Alice(123)]"


def test_at_element_no_nickname():
    a = At("456")
    assert a.repr == "[At 456]"


def test_reply_element():
    r = Reply("msg_001")
    assert r.type == ElementType.Reply
    assert r.repr == "[Reply msg_001]"


def test_emoji_element():
    e = Emoji("emoji_123", emoji_desc="smile")
    assert e.repr == "[Emoji smile(ID: emoji_123)]"


def test_emoji_element_no_desc():
    e = Emoji("emoji_123")
    assert e.repr == "[Emoji emoji_123]"


def test_notice_element():
    n = Notice("system notice")
    assert n.type == ElementType.Notice
    assert n.repr == "[Notice system notice]"


def test_poke_element():
    p = Poke("user_1")
    assert p.type == ElementType.Poke
    assert p.repr == "[Poke user_1]"


# ── Json element ────────────────────────────────────────────────────

def test_json_element():
    data = {"app": "com.tencent.miniapp_01", "title": "哔哩哔哩", "desc": "test"}
    j = Json(data)
    assert j.type == ElementType.Json
    assert j.data == data
    assert '"app": "com.tencent.miniapp_01"' in j.repr
    assert '"title": "哔哩哔哩"' in j.repr


def test_json_element_rejects_non_dict():
    with pytest.raises(TypeError, match="Json expects a dict"):
        Json("not a dict")


# ── BaseMediaElement.check_file_type ────────────────────────────────

def test_check_file_type_url():
    img = Image("https://example.com/pic.png")
    assert img.file_type == "url"


def test_check_file_type_data_url():
    img = Image("data:image/png;base64,AAAA")
    assert img.file_type == "data_url"


def test_check_file_type_base64_prefix():
    b64 = base64.b64encode(b"test").decode()
    img = Image(f"base64://{b64}")
    assert img.file_type == "base64"


def test_check_file_type_file_url():
    with tempfile.NamedTemporaryFile(delete=False, suffix=".png") as tmp:
        tmp.write(b'\x89PNG\r\n\x1a\n' + b'\x00' * 16)
        tmp_path = tmp.name
    try:
        img = Image(f"file:///{tmp_path}")
        assert img.file_type == "path"
    finally:
        os.unlink(tmp_path)


def test_check_file_type_local_path():
    with tempfile.NamedTemporaryFile(delete=False, suffix=".png") as tmp:
        tmp.write(b'\x89PNG\r\n\x1a\n' + b'\x00' * 16)
        tmp_path = tmp.name
    try:
        img = Image(tmp_path)
        assert img.file_type == "path"
    finally:
        os.unlink(tmp_path)


def test_check_file_type_unknown_raises():
    with pytest.raises(ValueError, match="Unknown file type"):
        Image("not_a_real_file_xyz")


# ── BaseMediaElement._guess_mime ────────────────────────────────────

def test_guess_mime_from_data_url():
    img = Image("data:image/png;base64,AAAA")
    assert img.mime == "image/png"


def test_guess_mime_from_url_extension():
    img = Image("https://example.com/photo.jpg")
    assert img.mime == "image/jpeg"


def test_base64_mime_left_unknown_until_use():
    b64 = base64.b64encode(b"random").decode()
    img = Image(f"base64://{b64}")
    assert img.mime is None


# ── BaseMediaElement.guess_name ─────────────────────────────────────

def test_guess_name_explicit():
    img = Image("https://example.com/a.png", name="my_photo.png")
    assert img.guess_name() == "my_photo.png"


def test_guess_name_from_url():
    img = Image("https://example.com/path/to/image.png")
    assert img.guess_name() == "image.png"


# ── Image element ───────────────────────────────────────────────────

def test_image_repr():
    img = Image("https://example.com/pic.png")
    assert img.repr == "[Image]"


@pytest.mark.asyncio
async def test_image_data_url_falls_back_to_jpeg():
    b64 = base64.b64encode(b"random").decode()
    img = Image(f"base64://{b64}")
    data_url = await img.to_data_url()
    assert data_url.startswith("data:image/jpeg;base64,")


@pytest.mark.asyncio
async def test_to_data_url_sniffs_real_format_from_base64():
    png_b64 = base64.b64encode(b'\x89PNG\r\n\x1a\n' + b'\x00' * 16).decode()
    img = Image(f"base64://{png_b64}")
    data_url = await img.to_data_url()
    assert data_url.startswith("data:image/png;base64,")
    assert img.mime == "image/png"


@pytest.mark.asyncio
async def test_to_base64_sniffs_real_format_from_base64():
    gif_b64 = base64.b64encode(b'GIF89a' + b'\x00' * 16).decode()
    img = Image(f"base64://{gif_b64}")
    assert await img.to_base64() == gif_b64
    assert img.mime == "image/gif"


@pytest.mark.asyncio
async def test_to_path_records_content_type_for_extensionless_url(tmp_path, monkeypatch):
    monkeypatch.setattr("core.chat.message_elements.get_data_path", lambda: tmp_path)
    png_bytes = b'\x89PNG\r\n\x1a\n' + b'\x00' * 16

    class FakeResponse:
        headers = {"Content-Type": "image/png"}

    async def fake_download_file(url, path, *args, **kwargs):
        with open(path, "wb") as f:
            f.write(png_bytes)
        return FakeResponse()

    monkeypatch.setattr("core.chat.message_elements.download_file", fake_download_file)
    img = Image("https://multimedia.example.com/download?fid=abc&rkey=xyz")
    assert img.mime is None

    file_path = await img.to_path()

    assert img.mime == "image/png"
    assert file_path.endswith(".png")
    with open(file_path, "rb") as f:
        assert f.read() == png_bytes


@pytest.mark.asyncio
async def test_to_path_extension_rename_does_not_clobber_cached_file(tmp_path, monkeypatch):
    monkeypatch.setattr("core.chat.message_elements.get_data_path", lambda: tmp_path)
    payloads = [b'\x89PNG\r\n\x1a\n' + b'A' * 8, b'\x89PNG\r\n\x1a\n' + b'B' * 8]
    downloads = {"count": 0}

    class FakeResponse:
        headers = {"Content-Type": "image/png"}

    async def fake_download_file(url, path, *args, **kwargs):
        with open(path, "wb") as f:
            f.write(payloads[downloads["count"]])
        downloads["count"] += 1
        return FakeResponse()

    monkeypatch.setattr("core.chat.message_elements.download_file", fake_download_file)
    first = Image("https://multimedia.example.com/download?fid=1")
    second = Image("https://multimedia.example.com/download?fid=2")

    first_path = await first.to_path()
    second_path = await second.to_path()

    assert first_path != second_path
    assert first_path.endswith(".png")
    assert second_path.endswith(".png")
    with open(first_path, "rb") as f:
        assert f.read() == payloads[0]
    with open(second_path, "rb") as f:
        assert f.read() == payloads[1]


@pytest.mark.asyncio
async def test_to_path_content_type_overrides_url_extension_guess(tmp_path, monkeypatch):
    monkeypatch.setattr("core.chat.message_elements.get_data_path", lambda: tmp_path)
    png_bytes = b'\x89PNG\r\n\x1a\n' + b'\x00' * 16

    class FakeResponse:
        headers = {"Content-Type": "image/png"}

    async def fake_download_file(url, path, *args, **kwargs):
        with open(path, "wb") as f:
            f.write(png_bytes)
        return FakeResponse()

    monkeypatch.setattr("core.chat.message_elements.download_file", fake_download_file)
    img = Image("https://example.com/photo.jpg")
    assert img.mime == "image/jpeg"  # guessed from the URL extension

    file_path = await img.to_path()

    assert img.mime == "image/png"
    assert file_path.endswith(".jpg")


@pytest.mark.asyncio
async def test_to_path_preserves_explicit_caller_mime(tmp_path, monkeypatch):
    monkeypatch.setattr("core.chat.message_elements.get_data_path", lambda: tmp_path)
    png_bytes = b'\x89PNG\r\n\x1a\n' + b'\x00' * 16

    class FakeResponse:
        headers = {"Content-Type": "image/png"}

    async def fake_download_file(url, path, *args, **kwargs):
        with open(path, "wb") as f:
            f.write(png_bytes)
        return FakeResponse()

    monkeypatch.setattr("core.chat.message_elements.download_file", fake_download_file)
    img = Image("https://example.com/photo.jpg", mime="image/gif")

    await img.to_path()

    assert img.mime == "image/gif"


@pytest.mark.asyncio
async def test_to_data_url_sniff_overrides_url_extension_guess(monkeypatch):
    png_bytes = b'\x89PNG\r\n\x1a\n' + b'\x00' * 16

    async def fake_get_file_content(url, *args, **kwargs):
        return png_bytes

    monkeypatch.setattr("core.chat.message_elements.get_file_content", fake_get_file_content)
    img = Image("https://example.com/photo.jpg")
    assert img.mime == "image/jpeg"

    data_url = await img.to_data_url()

    assert data_url.startswith("data:image/png;base64,")
    assert img.mime == "image/png"


@pytest.mark.asyncio
async def test_to_data_url_sniff_overrides_path_extension_guess(tmp_path):
    png_bytes = b'\x89PNG\r\n\x1a\n' + b'\x00' * 16
    source = tmp_path / "photo.jpg"
    source.write_bytes(png_bytes)
    img = Image(str(source))
    assert img.mime == "image/jpeg"

    data_url = await img.to_data_url()

    assert data_url.startswith("data:image/png;base64,")
    assert img.mime == "image/png"


@pytest.mark.asyncio
async def test_to_path_content_disposition_rename_does_not_clobber(tmp_path, monkeypatch):
    monkeypatch.setattr("core.chat.message_elements.get_data_path", lambda: tmp_path)
    payloads = [b'A' * 8, b'B' * 8]
    downloads = {"count": 0}

    class FakeResponse:
        headers = {
            "Content-Type": "application/octet-stream",
            "Content-Disposition": 'attachment; filename="photo.png"',
        }

    async def fake_download_file(url, path, *args, **kwargs):
        # The path must already be reserved exclusively while awaiting the
        # network, so a concurrent allocator cannot pick the same name.
        assert os.path.exists(path), "download path not reserved before download"
        assert _build_temp_file_path("download", None) != path, "reserved path not exclusive"
        with open(path, "wb") as f:
            f.write(payloads[downloads["count"]])
        downloads["count"] += 1
        return FakeResponse()

    monkeypatch.setattr("core.chat.message_elements.download_file", fake_download_file)
    first = Image("https://example.com/?fid=1")
    second = Image("https://example.com/?fid=2")

    first_path = await first.to_path()
    second_path = await second.to_path()

    assert first_path != second_path
    assert first_path.endswith("photo.png")
    assert second_path.endswith("photo_1.png")
    with open(first_path, "rb") as f:
        assert f.read() == payloads[0]
    with open(second_path, "rb") as f:
        assert f.read() == payloads[1]


# ── Sticker element ─────────────────────────────────────────────────

def test_sticker_repr_with_id():
    s = Sticker(sticker_id="abc", sticker="https://example.com/s.png")
    assert s.repr == "[Sticker abc]"


def test_sticker_repr_no_id():
    s = Sticker(sticker="https://example.com/s.png")
    assert s.repr == "[Sticker]"


# ── Record element ──────────────────────────────────────────────────

def test_record_repr():
    r = Record(record="https://example.com/audio.mp3")
    assert r.repr == "[Record]"


# ── File element ────────────────────────────────────────────────────

def test_file_repr_with_name():
    f = File(file="https://example.com/doc.pdf", name="doc.pdf")
    assert f.repr == "[File doc.pdf]"


def test_file_repr_no_name():
    f = File(file="https://example.com/file")
    assert f.repr == "[File]"


# ── Video element ───────────────────────────────────────────────────

def test_video_repr_with_name():
    v = Video(file="https://example.com/vid.mp4", name="vid.mp4")
    assert v.repr == "[Video vid.mp4]"


# ── Element __repr__ ────────────────────────────────────────────────

def test_element_dunder_repr():
    t = Text("hello")
    assert repr(t) == "Text(hello)"


@pytest.mark.parametrize("source", ["", " ", "\t\n", "base64://", "base64:// "])
@pytest.mark.parametrize("media_type", [Image, Sticker, File])
def test_media_rejects_empty_source(source, media_type):
    with pytest.raises(ValueError, match="Media source is empty"):
        if media_type is Sticker:
            Sticker(sticker=source)
        else:
            media_type(source)


@pytest.mark.asyncio
async def test_concurrent_to_path_waits_for_complete_file(tmp_path, monkeypatch):
    monkeypatch.setattr(me, "get_data_path", lambda: tmp_path)
    payload = b"\x89PNG\r\n\x1a\n" + b"A" * 16
    started = asyncio.Event()
    release = asyncio.Event()

    class FakeResponse:
        headers = {"Content-Type": "image/png"}

    async def fake_download_file(url, path, *args, **kwargs):
        started.set()
        await release.wait()
        with open(path, "wb") as f:
            f.write(payload)
        return FakeResponse()

    monkeypatch.setattr(me, "download_file", fake_download_file)
    img = Image("https://example.test/a.png")
    first = asyncio.create_task(img.to_path())
    second = None
    try:
        await asyncio.wait_for(started.wait(), timeout=5)
        second = asyncio.create_task(img.to_path())
        await asyncio.sleep(0)
        assert not second.done(), "second caller observed an incomplete file"
    finally:
        release.set()

    first_path = await first
    assert await second == first_path
    with open(first_path, "rb") as f:
        assert f.read() == payload


@pytest.mark.asyncio
async def test_cancelled_base64_write_discards_temp_file(tmp_path, monkeypatch):
    monkeypatch.setattr(me, "get_data_path", lambda: tmp_path)
    started = asyncio.Event()
    release = threading.Event()
    loop = asyncio.get_running_loop()
    original_write = me._write_base64_file

    def delayed_write(path, b64):
        loop.call_soon_threadsafe(started.set)
        assert release.wait(10), "Timed out waiting to release media writer"
        return original_write(path, b64)

    monkeypatch.setattr(me, "_write_base64_file", delayed_write)
    png_b64 = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\x00" * 8).decode()
    img = Image(f"base64://{png_b64}")
    task = asyncio.create_task(img.to_path())
    try:
        await asyncio.wait_for(started.wait(), timeout=5)
        task.cancel()
        await asyncio.sleep(0)
    finally:
        release.set()

    with pytest.raises(asyncio.CancelledError):
        await task
    # Under the old to_thread path the worker could recreate the file after the
    # task finished; give it a moment before asserting nothing survives.
    await asyncio.sleep(0.2)
    assert img._temp_path is None
    temp_dir = tmp_path / "temp"
    assert not temp_dir.exists() or list(temp_dir.iterdir()) == []


@pytest.mark.asyncio
async def test_invalid_data_url_discards_placeholder(tmp_path, monkeypatch):
    monkeypatch.setattr(me, "get_data_path", lambda: tmp_path)
    img = Image("data:image/png;base64")

    with pytest.raises(ValueError, match="Invalid data URL"):
        await img.to_path()

    assert img._temp_path is None
    temp_dir = tmp_path / "temp"
    assert not temp_dir.exists() or list(temp_dir.iterdir()) == []


@pytest.mark.asyncio
async def test_reservation_exhaustion_keeps_foreign_placeholder(tmp_path, monkeypatch):
    monkeypatch.setattr(me, "get_data_path", lambda: tmp_path)
    foreign = tmp_path / "temp" / "same.png"
    foreign.parent.mkdir(parents=True)
    foreign.write_bytes(b"foreign")
    monkeypatch.setattr(me, "_build_temp_file_path", lambda name, mime: str(foreign))

    img = Image("https://example.test/a.png")
    with pytest.raises(OSError, match="Unable to reserve"):
        await img.to_path()

    assert foreign.read_bytes() == b"foreign"
    assert img._temp_path is None


@pytest.mark.asyncio
async def test_cancelled_url_download_discards_temp_file(tmp_path, monkeypatch):
    monkeypatch.setattr(me, "get_data_path", lambda: tmp_path)
    started = asyncio.Event()
    release = asyncio.Event()

    async def blocking_download(url, path, *args, **kwargs):
        started.set()
        await release.wait()
        return None

    monkeypatch.setattr(me, "download_file", blocking_download)
    img = Image("https://example.test/a.png")
    task = asyncio.create_task(img.to_path())
    try:
        await asyncio.wait_for(started.wait(), timeout=5)
        task.cancel()
        await asyncio.sleep(0)
    finally:
        release.set()

    with pytest.raises(asyncio.CancelledError):
        await task
    assert img._temp_path is None
    temp_dir = tmp_path / "temp"
    assert not temp_dir.exists() or list(temp_dir.iterdir()) == []


@pytest.mark.asyncio
async def test_deepcopy_of_contended_element_drops_loop_bound_lock():
    img = Image("https://example.test/a.png")
    holder_started = asyncio.Event()
    release = asyncio.Event()

    async def hold():
        async with img._path_lock:
            holder_started.set()
            await release.wait()

    holder = asyncio.create_task(hold())
    waiter = None
    try:
        await holder_started.wait()
        # Contention binds the lock to this loop, which previously made any
        # deepcopy of the element (message-history snapshots) fail.
        waiter = asyncio.create_task(img._path_lock.acquire())
        await asyncio.sleep(0)
        clone = copy.deepcopy(img)
    finally:
        release.set()
        if waiter is not None:
            await waiter
            img._path_lock.release()
        await holder

    assert clone._path_lock is not img._path_lock
    assert not clone._path_lock.locked()


@pytest.mark.asyncio
async def test_mid_write_deepcopy_forgets_partial_temp_path(tmp_path, monkeypatch):
    monkeypatch.setattr(me, "get_data_path", lambda: tmp_path)
    started = asyncio.Event()
    never = asyncio.Event()

    async def blocking_download(url, path, *args, **kwargs):
        started.set()
        await never.wait()

    monkeypatch.setattr(me, "download_file", blocking_download)
    img = Image("https://example.test/a.png")
    task = asyncio.create_task(img.to_path())
    try:
        await asyncio.wait_for(started.wait(), timeout=5)
        assert img._temp_path, "temp path should be reserved before the download"
        clone = copy.deepcopy(img)
        # The clone must not carry the half-written path (and must not be
        # missing the attribute, which used to crash on later use).
        assert clone._temp_path is None
        assert not clone._path_lock.locked()
    finally:
        task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task


@pytest.mark.asyncio
async def test_colliding_temp_candidate_is_reallocated(tmp_path, monkeypatch):
    monkeypatch.setattr(me, "get_data_path", lambda: tmp_path)
    candidate = tmp_path / "temp" / "same.png"
    original_build = me._build_temp_file_path
    calls = {"n": 0}

    def shared_candidate_build(name, mime):
        # Pretend both elements picked the same name before either reserved it.
        if calls["n"] < 2:
            calls["n"] += 1
            return str(candidate)
        return original_build(name, mime)

    monkeypatch.setattr(me, "_build_temp_file_path", shared_candidate_build)
    started = asyncio.Event()
    release = asyncio.Event()

    class FakeResponse:
        headers = {"Content-Type": "image/png"}

    async def fake_download(url, path, *args, **kwargs):
        started.set()
        await release.wait()
        with open(path, "wb") as f:
            f.write(b"A" if url.endswith("a.png") else b"B")
        return FakeResponse()

    monkeypatch.setattr(me, "download_file", fake_download)
    first = Image("https://example.test/a.png")
    second = Image("https://example.test/b.png")
    first_task = asyncio.create_task(first.to_path())
    second_task = None
    try:
        await asyncio.wait_for(started.wait(), timeout=5)
        second_task = asyncio.create_task(second.to_path())
        await asyncio.sleep(0)
    finally:
        release.set()

    first_path = await first_task
    second_path = await second_task
    assert first_path != second_path
    with open(first_path, "rb") as f:
        assert f.read() == b"A"
    with open(second_path, "rb") as f:
        assert f.read() == b"B"
