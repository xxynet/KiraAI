import contextlib
import time
from contextlib import ExitStack
from typing import Any

import httpx

from core.logging_manager import get_logger
from core.utils.async_utils import run_sync

logger = get_logger("network", "cyan")

# Bound how long cancellation waits for a stuck file worker before giving up.
_CANCEL_SETTLE_TIMEOUT = 5.0


async def get_json(url: str, timeout: float = 60.0) -> Any:
    """Fetch and decode a JSON response, propagating HTTP and decoding errors."""
    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.get(url)
        resp.raise_for_status()
        return resp.json()


async def download_file(
    url: str,
    path: str,
    proxy: str | None = None,
    timeout: float = 60.0,
    max_bytes: int | None = None,
):
    if max_bytes is not None and max_bytes <= 0:
        raise ValueError("max_bytes must be a positive integer")

    client_kwargs: dict = {"follow_redirects": True, "timeout": timeout}
    if proxy:
        client_kwargs["proxy"] = proxy
    async with httpx.AsyncClient(**client_kwargs) as client:
        async with client.stream("GET", url) as resp:
            resp.raise_for_status()
            content_length = resp.headers.get("content-length")
            if max_bytes is not None and content_length:
                try:
                    declared_size = int(content_length)
                except ValueError:
                    declared_size = None
                if declared_size is not None and declared_size > max_bytes:
                    raise ValueError(f"Download exceeds the {max_bytes} byte limit")

            downloaded_bytes = 0
            output_stack = ExitStack()

            def open_output():
                return output_stack.enter_context(open(path, "wb"))

            ok = False
            try:
                # Register cleanup before the file handle crosses the await.
                f = await run_sync(open_output, settle_timeout=_CANCEL_SETTLE_TIMEOUT)
                async for chunk in resp.aiter_bytes():
                    downloaded_bytes += len(chunk)
                    if max_bytes is not None and downloaded_bytes > max_bytes:
                        raise ValueError(f"Download exceeds the {max_bytes} byte limit")
                    await run_sync(
                        f.write, chunk, settle_timeout=_CANCEL_SETTLE_TIMEOUT
                    )
                ok = True
            finally:
                # A close/flush failure must not mask the exception that is
                # already propagating (e.g. a size-limit or network error).
                if ok:
                    await run_sync(
                        output_stack.close, settle_timeout=_CANCEL_SETTLE_TIMEOUT
                    )
                else:
                    with contextlib.suppress(BaseException):
                        await run_sync(
                            output_stack.close, settle_timeout=_CANCEL_SETTLE_TIMEOUT
                        )
        return resp


async def get_file_content(
    url: str, proxy: str | None = None, timeout: float = 60.0
) -> bytes:
    client_kwargs: dict = {"follow_redirects": True, "timeout": timeout}
    if proxy:
        client_kwargs["proxy"] = proxy
    async with httpx.AsyncClient(**client_kwargs) as client:
        resp = await client.get(url)
        resp.raise_for_status()
        return resp.content


async def test_url_speed(
    url: str,
    proxy: str | None = None,
    timeout: float = 10.0,
) -> dict:
    """
    Test the connection speed to a URL by sending a HEAD request.
    Only measures latency (TTFB); does NOT download the response body.

    Returns a dict with:
      url            — the tested URL
      status_code    — HTTP status code
      latency        — time (seconds) until response headers are received
      error          — error message if the request failed, else None
    """
    result: dict = {
        "url": url,
        "status_code": None,
        "latency": None,
        "error": None,
    }

    client_kwargs: dict = {"follow_redirects": True, "timeout": timeout}
    if proxy:
        client_kwargs["proxy"] = proxy

    try:
        async with httpx.AsyncClient(**client_kwargs) as client:
            start = time.monotonic()
            resp = await client.head(url)
            latency = time.monotonic() - start
            resp.raise_for_status()

        result["status_code"] = resp.status_code
        result["latency"] = round(latency, 4)

    except httpx.HTTPStatusError as e:
        result["status_code"] = e.response.status_code
        result["error"] = f"HTTP {e.response.status_code}"
    except httpx.TimeoutException:
        result["error"] = f"Timeout after {timeout}s"
    except httpx.HTTPError as e:
        result["error"] = str(e)

    return result


if __name__ == "__main__":
    import asyncio

    proxies = [
        "https://gh-proxy.com/",
        "https://gh-proxy.org/",
        "https://hk.gh-proxy.org/",
        "https://cdn.gh-proxy.org/",
        "https://edgeone.gh-proxy.org/",
    ]

    test_url = "https://github.com/KiraAI-Dev/KiraAI/archive/refs/tags/v2.9.1.zip"

    result = asyncio.run(test_url_speed(test_url))
    logger.info(result)

    for proxy_url in proxies:
        url = f"{proxy_url.rstrip('/')}/https://github.com/KiraAI-Dev/KiraAI/archive/refs/tags/v2.9.1.zip"
        result = asyncio.run(test_url_speed(url))
        logger.info(result)
