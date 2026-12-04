import asyncio
import builtins
import threading

import httpx
import pytest

from core.utils import network


@pytest.mark.anyio
async def test_download_file_rejects_oversized_content_length(tmp_path, monkeypatch):
    transport = httpx.MockTransport(
        lambda request: httpx.Response(200, headers={"content-length": "6"}, content=b"123456")
    )
    original_client = httpx.AsyncClient
    monkeypatch.setattr(
        network.httpx,
        "AsyncClient",
        lambda **kwargs: original_client(transport=transport, **kwargs),
    )
    target = tmp_path / "plugin.zip"

    with pytest.raises(ValueError, match="byte limit"):
        await network.download_file("https://example.test/plugin.zip", str(target), max_bytes=5)

    assert not target.exists()


@pytest.mark.anyio
@pytest.mark.parametrize("stage", ["open", "write", "close"])
async def test_cancelled_download_settles_file_io_before_caller_cleanup(
    tmp_path, monkeypatch, stage,
):
    started = asyncio.Event()
    release = threading.Event()
    loop = asyncio.get_running_loop()
    target = tmp_path / "plugin.zip"
    opened = []
    writing = threading.Event()

    def pause(operation):
        if operation == stage:
            loop.call_soon_threadsafe(started.set)
            assert release.wait(10), "Timed out waiting to release file IO"

    class OutputFile:
        def __init__(self, path, mode):
            self.file = builtins.open(path, mode)

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            self.close()

        def write(self, chunk):
            writing.set()
            try:
                pause("write")
                return self.file.write(chunk)
            finally:
                writing.clear()

        def close(self):
            assert not writing.is_set(), "Closed file while a write was still running"
            pause("close")
            self.file.close()

    def open_output(path, mode):
        pause("open")
        output = OutputFile(path, mode)
        opened.append(output)
        return output

    transport = httpx.MockTransport(lambda request: httpx.Response(200, content=b"archive"))
    original_client = httpx.AsyncClient
    monkeypatch.setattr(
        network.httpx, "AsyncClient",
        lambda **kwargs: original_client(transport=transport, **kwargs),
    )
    monkeypatch.setattr(network, "open", open_output, raising=False)

    async def download_and_clean():
        try:
            await network.download_file("https://example.test/plugin.zip", str(target))
        finally:
            target.unlink(missing_ok=True)

    task = asyncio.create_task(download_and_clean())
    try:
        await asyncio.wait_for(started.wait(), timeout=5)
        task.cancel()
        await asyncio.sleep(0)
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done()
    finally:
        release.set()
        result, = await asyncio.gather(task, return_exceptions=True)
        closed_before_cleanup = all(output.file.closed for output in opened)
        for output in opened:
            if not output.file.closed:
                output.file.close()

    assert isinstance(result, asyncio.CancelledError)
    assert len(opened) == 1
    assert closed_before_cleanup
    assert not target.exists()


@pytest.mark.anyio
async def test_download_file_propagates_open_error(tmp_path, monkeypatch):
    def failing_open(*args):
        raise PermissionError("Cannot open download target")

    transport = httpx.MockTransport(lambda request: httpx.Response(200, content=b"archive"))
    original_client = httpx.AsyncClient
    monkeypatch.setattr(
        network.httpx, "AsyncClient",
        lambda **kwargs: original_client(transport=transport, **kwargs),
    )
    monkeypatch.setattr(network, "open", failing_open, raising=False)

    with pytest.raises(PermissionError, match="Cannot open download target"):
        await network.download_file("https://example.test/plugin.zip", str(tmp_path / "plugin.zip"))


@pytest.mark.anyio
async def test_download_file_enforces_limit_while_streaming(tmp_path, monkeypatch):
    class Chunks(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"123"
            yield b"456"

    transport = httpx.MockTransport(lambda request: httpx.Response(200, stream=Chunks()))
    original_client = httpx.AsyncClient
    monkeypatch.setattr(
        network.httpx, "AsyncClient",
        lambda **kwargs: original_client(transport=transport, **kwargs),
    )
    target = tmp_path / "plugin.zip"

    with pytest.raises(ValueError, match="byte limit"):
        await network.download_file("https://example.test/plugin.zip", str(target), max_bytes=5)

    assert target.read_bytes() == b"123"


@pytest.mark.anyio
async def test_download_close_error_does_not_mask_stream_error(tmp_path, monkeypatch):
    class BrokenStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"123"
            raise RuntimeError("stream broke")

    transport = httpx.MockTransport(
        lambda request: httpx.Response(200, stream=BrokenStream())
    )
    original_client = httpx.AsyncClient
    monkeypatch.setattr(
        network.httpx, "AsyncClient",
        lambda **kwargs: original_client(transport=transport, **kwargs),
    )

    def open_with_failing_close(path, mode):
        handle = builtins.open(path, mode)

        class Output:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                self.close()

            def write(self, chunk):
                return handle.write(chunk)

            def close(self):
                handle.close()
                raise OSError("close failed")

        return Output()

    monkeypatch.setattr(network, "open", open_with_failing_close, raising=False)

    with pytest.raises(RuntimeError, match="stream broke"):
        await network.download_file(
            "https://example.test/plugin.zip", str(tmp_path / "plugin.zip")
        )
