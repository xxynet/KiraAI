import asyncio
import hashlib
from collections.abc import Callable
from contextlib import asynccontextmanager

import httpx

from core.logging_manager import get_logger
from core.utils.github import GitHubConnection, GitHubError, get_github_connection
from core.utils.network import test_url_speed

logger = get_logger("gh_api", "cyan")

GH_PROXY_LIST = [
    "https://gh-proxy.com/",
    "https://gh-proxy.org/",
    "https://hk.gh-proxy.org/",
    "https://cdn.gh-proxy.org/",
    "https://edgeone.gh-proxy.org/",
]


@asynccontextmanager
async def _release_client(proxy: str | None):
    """Use the shared GitHub login for release metadata when available."""
    headers = {}
    try:
        account = await get_github_connection().current()
    except GitHubError as exc:
        if exc.code != "disconnected":
            logger.warning(
                "GitHub authorization unavailable [%s], fetching releases anonymously: %s",
                exc.code,
                exc,
                exc_info=True,
            )
    else:
        if account.user and account.access_token:
            headers["Authorization"] = f"Bearer {account.access_token}"
    # HTTPX follows repository transfers and strips authorization across origins.
    async with httpx.AsyncClient(
        timeout=10.0, follow_redirects=True, proxy=proxy, headers=headers
    ) as client:
        yield client


async def _get_release_metadata(client: httpx.AsyncClient, url: str) -> httpx.Response:
    response = await client.get(url)
    if (
        response.status_code in (401, 403)
        and "Authorization" in response.request.headers
    ):
        try:
            GitHubConnection.check_response(response)
        except GitHubError as exc:
            if exc.code in ("disconnected", "permission"):
                logger.warning(
                    "GitHub rejected release authorization (%s): %s",
                    response.status_code,
                    exc,
                )
                # Retry public metadata once and keep subsequent pages anonymous.
                del client.headers["Authorization"]
                response = await client.get(url)
    response.raise_for_status()
    return response


def parse_github_url(url: str) -> tuple[str, str]:
    """
    Parse a GitHub URL or 'owner/repo' shorthand into (owner, repo).
    Accepted formats:
      - https://github.com/owner/repo
      - https://github.com/owner/repo/tree/branch  (extra path is ignored)
      - owner/repo
    """
    url = url.strip().rstrip("/")
    if "github.com/" in url:
        path = url.split("github.com/", 1)[1]
    elif url.startswith("http"):
        raise ValueError(f"Not a GitHub URL: {url}")
    else:
        path = url

    parts = path.strip("/").split("/")
    if len(parts) < 2 or not parts[0] or not parts[1]:
        raise ValueError(f"Cannot parse owner/repo from: {url}")
    return parts[0], parts[1]


async def get_latest_release(owner: str, repo: str, proxy: str | None = None):
    """
    dict_keys(['url', 'assets_url', 'upload_url', 'html_url', 'id', 'author',
    'node_id', 'tag_name', 'target_commitish', 'name', 'draft', 'immutable',
    'prerelease', 'created_at', 'updated_at', 'published_at', 'assets',
    'tarball_url', 'zipball_url', 'body'])
    """
    url = f"https://api.github.com/repos/{owner}/{repo}/releases/latest"
    async with _release_client(proxy) as client:
        try:
            resp = await _get_release_metadata(client, url)
        except httpx.HTTPError as e:
            logger.error(f"Failed to get latest release: {e}")
            return None

    data = resp.json()
    return {
        "tag_name": data.get("tag_name"),
        "name": data.get("name"),
        "body": data.get("body"),
        "html_url": data.get("html_url"),
        "published_at": data.get("published_at"),
        "prerelease": data.get("prerelease"),
        "draft": data.get("draft"),
    }


async def get_all_releases(
    owner: str,
    repo: str,
    proxy: str | None = None,
    per_page: int = 30,
    max_pages: int = 10,
) -> list[dict]:
    """
    Fetch all releases of a GitHub repository (paginated).

    Returns a list of release dicts, each containing:
      tag_name, name, body, html_url, published_at, prerelease, draft
    Raises httpx.HTTPError on network or API failures.

    per_page  — results per page (max 100, default 30)
    max_pages — safety cap to avoid excessive pagination
    """
    releases: list[dict] = []
    async with _release_client(proxy) as client:
        for page in range(1, max_pages + 1):
            url = (
                f"https://api.github.com/repos/{owner}/{repo}/releases"
                f"?per_page={per_page}&page={page}"
            )
            resp = await _get_release_metadata(client, url)

            data = resp.json()
            if not data:
                break

            releases.extend(
                {
                    "tag_name": item.get("tag_name"),
                    "name": item.get("name"),
                    "body": item.get("body"),
                    "html_url": item.get("html_url"),
                    "published_at": item.get("published_at"),
                    "prerelease": item.get("prerelease"),
                    "draft": item.get("draft"),
                }
                for item in data
            )

            # If fewer results than per_page, no more pages
            if len(data) < per_page:
                break

    return releases


async def get_release_assets(
    owner: str,
    repo: str,
    tag: str,
    proxy: str | None = None,
) -> list[dict]:
    """
    Fetch the assets list for a specific release (by tag name).

    Returns a list of asset dicts, each containing:
      name, size, download_url (browser_download_url), content_type, state
    Raises httpx.HTTPError on network or API failures.
    """
    url = f"https://api.github.com/repos/{owner}/{repo}/releases/tags/{tag}"
    async with _release_client(proxy) as client:
        resp = await _get_release_metadata(client, url)

    data = resp.json()
    assets: list[dict] = [
        {
            "name": item.get("name"),
            "size": item.get("size"),
            "download_url": item.get("browser_download_url"),
            "content_type": item.get("content_type"),
            "state": item.get("state"),
            "digest": item.get("digest"),
        }
        for item in data.get("assets", [])
    ]
    return assets


DownloadProgress = Callable[[int, int | None], None]


async def _read_limited_body(
    resp: httpx.Response, max_bytes: int | None, on_progress: DownloadProgress | None
) -> bytes:
    """Read a streamed response body, enforcing *max_bytes* on the bytes buffered."""
    if max_bytes is None and on_progress is None:
        return await resp.aread()

    # Decoders expand each raw chunk without an output bound (e.g. stacked
    # gzip), so only identity-encoded bodies can be limited reliably.
    encodings = [
        token.strip().lower()
        for token in resp.headers.get("Content-Encoding", "").split(",")
        if token.strip()
    ]
    if max_bytes is not None and any(token != "identity" for token in encodings):
        raise ValueError(
            f"Refusing content-encoded asset (Content-Encoding: {', '.join(encodings)})"
        )

    content_length = resp.headers.get("Content-Length", "").strip()
    size = int(content_length) if content_length.isdigit() else None
    if max_bytes is not None and size is not None and size > max_bytes:
        raise ValueError(f"Asset exceeds the {max_bytes} byte limit")

    chunks: list[bytes] = []
    total = 0
    if on_progress:
        on_progress(0, size)
    async for chunk in resp.aiter_bytes():
        total += len(chunk)
        if max_bytes is not None and total > max_bytes:
            raise ValueError(f"Asset exceeds the {max_bytes} byte limit")
        chunks.append(chunk)
        if on_progress:
            on_progress(resp.num_bytes_downloaded, size)
    return b"".join(chunks)


async def download_asset(
    download_url: str,
    proxy: str | None = None,
    max_bytes: int | None = None,
    *,
    on_progress: DownloadProgress | None = None,
    timeout: float = 120.0,
) -> bytes:
    """
    Download a release asset by its browser_download_url.

    When *max_bytes* is set, the download requests identity encoding, rejects
    content-encoded responses, and aborts as soon as the body exceeds the limit.
    Redirects are followed manually so intermediate redirect bodies are never read.

    Raises ValueError on HTTP errors, ConnectionError on network failures, and
    ValueError when max_bytes is exceeded or the response is content-encoded.
    """
    # Redirects are handled below: httpx's automatic redirect handling reads
    # each intermediate response body in full, bypassing max_bytes.
    client_kwargs: dict = {"timeout": timeout, "follow_redirects": False}
    if proxy:
        client_kwargs["proxy"] = proxy
    headers = {"Accept-Encoding": "identity"} if max_bytes is not None else None

    async with httpx.AsyncClient(**client_kwargs) as client:
        try:
            request = client.build_request("GET", download_url, headers=headers)
            redirects = 0
            while True:
                resp = await client.send(request, stream=True)
                try:
                    if resp.next_request is None:
                        resp.raise_for_status()
                        return await _read_limited_body(resp, max_bytes, on_progress)
                    redirects += 1
                    if redirects > client.max_redirects:
                        raise httpx.TooManyRedirects(
                            "Exceeded maximum allowed redirects.", request=request
                        )
                    request = resp.next_request
                finally:
                    # Close without reading so redirect bodies are never buffered
                    await resp.aclose()
        except httpx.HTTPStatusError as e:
            status = e.response.status_code
            raise ValueError(f"Failed to download asset (HTTP {status})") from e
        except httpx.HTTPError as e:
            raise ConnectionError(f"Network error while downloading asset: {e}") from e


def verify_sha256(data: bytes, expected_sha: str) -> bool:
    """
    Verify that the SHA-256 hash of *data* matches *expected_sha*.

    *expected_sha* may or may not be prefixed with "sha256:" — both formats
    (``<hex>`` and ``sha256:<hex>``) are accepted.

    Returns True on match, False otherwise.
    """
    digest = hashlib.sha256(data).hexdigest()
    expected = expected_sha.strip().removeprefix("sha256:").lower()
    return digest == expected


async def download_and_verify_asset(
    owner: str,
    repo: str,
    tag: str,
    expected_sha: str,
    asset_name: str = "dist.zip",
    proxy: str | None = None,
) -> bytes:
    """
    Download a specific release asset and verify its SHA-256 hash.

    1. Looks up assets of the given release tag.
    2. Finds the first asset whose name matches *asset_name*.
    3. Downloads the asset content.
    4. Verifies SHA-256 against *expected_sha*.

    Raises:
      ValueError      — asset not found / HTTP error / SHA mismatch
      ConnectionError — network failure

    Returns the verified file content as bytes on success.
    """
    assets = await get_release_assets(owner, repo, tag, proxy)
    if not assets:
        raise ValueError(f"No assets found for release '{tag}'")

    target = next((a for a in assets if a["name"] == asset_name), None)
    if not target:
        available = [a["name"] for a in assets]
        raise ValueError(
            f"Asset '{asset_name}' not found in release '{tag}'. Available: {available}"
        )

    content = await download_asset(target["download_url"], proxy)

    if not verify_sha256(content, expected_sha):
        raise ValueError(
            f"SHA-256 verification failed for '{asset_name}' in release '{tag}'"
        )

    return content


async def download_zipball(
    owner: str,
    repo: str,
    proxy: str | None = None,
    gh_proxy: str | None = None,
) -> bytes:
    """
    Download the default branch zip archive of a GitHub repository.

    proxy    — standard HTTP/SOCKS proxy passed to httpx (e.g. "http://127.0.0.1:7890")
    gh_proxy — GitHub reverse-proxy base URL; the direct download link is appended to it
               (e.g. "https://ghproxy.com/" → "https://ghproxy.com/https://github.com/...")

    When gh_proxy is set the direct archive URL is used instead of the API endpoint,
    because most gh_proxy services only handle github.com/* URLs.

    Raises ValueError on HTTP errors, ConnectionError on network failures.
    """
    if gh_proxy:
        base = gh_proxy.rstrip("/")
        direct_url = f"https://github.com/{owner}/{repo}/archive/HEAD.zip"
        url = f"{base}/{direct_url}"
    else:
        url = f"https://api.github.com/repos/{owner}/{repo}/zipball"

    client_kwargs: dict = {"timeout": 60.0, "follow_redirects": True}
    if proxy:
        client_kwargs["proxy"] = proxy

    async with httpx.AsyncClient(**client_kwargs) as client:
        try:
            resp = await client.get(url)
            resp.raise_for_status()
        except httpx.HTTPStatusError as e:
            status = e.response.status_code
            if status == 404:
                raise ValueError(f"Repository {owner}/{repo} not found") from e
            raise ValueError(f"GitHub returned HTTP {status}") from e
        except httpx.HTTPError as e:
            raise ConnectionError(
                f"Network error while downloading from GitHub: {e}"
            ) from e

    return resp.content


async def download_source_zipball(
    owner: str,
    repo: str,
    tag: str,
    proxy: str | None = None,
    gh_proxy: str | None = None,
) -> bytes:
    """
    Download the source code zip archive for a specific release tag.

    proxy    — standard HTTP/SOCKS proxy passed to httpx
    gh_proxy — GitHub reverse-proxy base URL

    Raises ValueError on HTTP errors, ConnectionError on network failures.
    """
    if gh_proxy:
        base = gh_proxy.rstrip("/")
        direct_url = f"https://github.com/{owner}/{repo}/archive/refs/tags/{tag}.zip"
        url = f"{base}/{direct_url}"
    else:
        url = f"https://api.github.com/repos/{owner}/{repo}/zipball/{tag}"

    client_kwargs: dict = {"timeout": 120.0, "follow_redirects": True}
    if proxy:
        client_kwargs["proxy"] = proxy

    async with httpx.AsyncClient(**client_kwargs) as client:
        try:
            resp = await client.get(url)
            resp.raise_for_status()
        except httpx.HTTPStatusError as e:
            status = e.response.status_code
            if status == 404:
                raise ValueError(f"Tag {tag} not found in {owner}/{repo}") from e
            raise ValueError(f"GitHub returned HTTP {status}") from e
        except httpx.HTTPError as e:
            raise ConnectionError(
                f"Network error while downloading from GitHub: {e}"
            ) from e

    return resp.content


async def pick_fastest_source(
    direct_url: str,
    proxy: str | None = None,
    timeout: float = 5.0,
) -> list[str]:
    """
    Speed-test all GitHub proxy candidates + direct GitHub for *direct_url*,
    return a list of download URLs ranked by latency (best first).
    Returns empty list if all fail.
    """
    # Carry the original base URL alongside each label so the fastest source
    # can be mapped back to the exact base it was derived from. Substring
    # matching on the bare host (e.g. "gh-proxy.org") is ambiguous because it
    # also matches "hk.gh-proxy.org" / "cdn.gh-proxy.org" / etc.
    candidates: list[tuple[str, str, str | None]] = [("direct", direct_url, None)]
    for base in GH_PROXY_LIST:
        label = base.rstrip("/").split("//", 1)[-1]
        candidates.append((label, f"{base.rstrip('/')}/{direct_url}", base))

    logger.info(f"Speed-testing {len(candidates)} GitHub sources ...")

    async def _probe(
        label: str, url: str, base: str | None
    ) -> tuple[str, str | None, float | None]:
        try:
            result = await test_url_speed(url, proxy=proxy, timeout=timeout)
            return label, base, result["latency"]
        except Exception:
            return label, base, None

    results = await asyncio.gather(
        *[_probe(label, url, base) for label, url, base in candidates]
    )

    for label, _base, latency in sorted(results, key=lambda x: x[2] or 999):
        if latency is not None:
            logger.info(f"  {label}: {latency:.3f}s")
        else:
            logger.warning(f"  {label}: FAILED")

    ranked: list[str] = []
    for label, base, latency in sorted(results, key=lambda x: x[2] or 999):
        if latency is None:
            continue
        if label == "direct":
            ranked.append(direct_url)
        else:
            ranked.append(f"{base.rstrip('/')}/{direct_url}")

    if ranked:
        logger.info(f"Ranked {len(ranked)} usable source(s)")
    return ranked


if __name__ == "__main__":
    print(asyncio.run(get_latest_release("KiraAI-Dev", "KiraAI")))

    # print(asyncio.run(get_all_releases("KiraAI-Dev", "KiraAI")))
