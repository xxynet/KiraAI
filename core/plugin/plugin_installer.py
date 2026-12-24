"""
Utilities for installing plugins at runtime from a GitHub URL or a zip archive.

Flow
----
  GitHub  : URL → stream-download to data/.plugin-downloads/<uuid>.zip
                  → extract to data/temp/extract_<id>/
                  → move   to data/plugins/<plugin_id>/
                  → delete data/.plugin-downloads/<uuid>.zip

  Upload  : zip bytes → write to data/temp/upload_<uuid>.zip
                       → (same extract / move / delete steps)

After installation call PluginManager.load_plugin_from_dir() to activate the plugin.
"""

import asyncio
import contextlib
import json
import shutil
import sys
import uuid
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.version import InvalidVersion, Version

from core.config import VERSION
from core.logging_manager import get_logger
from core.utils.github_api import parse_github_url, pick_fastest_source
from core.utils.network import download_file
from core.utils.path_utils import get_data_path, is_within_directory

logger = get_logger("plugin_installer", "cyan")

PLUGIN_REQUIREMENTS_TIMEOUT_SECONDS = 300
# Runtime install entry points share one event loop and Python environment.
_requirements_install_lock = asyncio.Lock()
MAX_PLUGIN_ARCHIVE_BYTES = 50 * 1024 * 1024
MAX_PLUGIN_ARCHIVE_FILE_COUNT = 10_000
MAX_PLUGIN_ARCHIVE_COMPRESSION_RATIO = 100
MAX_PLUGIN_ARCHIVE_CENTRAL_DIRECTORY_BYTES = 512 * 1024


def check_core_version(core_version_spec: str) -> str | None:
    """Check if the current KiraAI version satisfies the given specifier string.

    Returns None if compatible, or an error message string if not.
    """
    try:
        spec = SpecifierSet(core_version_spec, prereleases=True)
    except InvalidSpecifier:
        return f"Invalid core_version specifier: {core_version_spec}"

    current = VERSION.lstrip("v")
    try:
        ver = Version(current)
    except InvalidVersion:
        return f"Cannot parse current KiraAI version: {VERSION}"

    if ver not in spec:
        return f"Requires KiraAI {core_version_spec}, but current version is {VERSION}"
    return None


class PluginVersionMismatch(Exception):
    def __init__(self, required: str, error: str):
        super().__init__(error)
        self.required = required
        self.current = VERSION
        self.archive: Path | None = None


class PluginAlreadyInstalledError(ValueError):
    """Raised when an archive declares a plugin already registered at runtime."""


def _temp_dir() -> Path:
    p = get_data_path() / "temp"
    p.mkdir(parents=True, exist_ok=True)
    return p


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------
async def _run_thread_worker(func: Callable, *args) -> Any:
    """Run blocking work in a thread and settle it before propagating cancellation."""
    worker = asyncio.create_task(asyncio.to_thread(func, *args))
    try:
        return await asyncio.shield(worker)
    except asyncio.CancelledError:
        while not worker.done():
            try:
                await asyncio.shield(worker)
            except asyncio.CancelledError:
                continue
            except Exception as exc:
                logger.warning(
                    f"Background plugin installer worker failed during cancellation: {exc}"
                )
                break
        raise


def _plugin_download_dir() -> Path:
    return get_data_path() / ".plugin-downloads"


def remove_plugin_download(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        logger.exception(f"Failed to remove plugin download {path}")


def cleanup_plugin_downloads() -> None:
    """Discard downloads from the previous process before accepting plugin tasks."""
    directory = _plugin_download_dir()
    for path in directory.glob("*.zip"):
        remove_plugin_download(path)


async def install_from_github(
    repo_url: str,
    plugins_dir: Path,
    proxy: str | None = None,
    gh_proxy: str | None = None,
    commit_sha: str | None = None,
    is_plugin_installed: Callable[[str], bool] | None = None,
    target_dir: Path | None = None,
    expected_plugin_id: str | None = None,
    approved_core_version: str | None = None,
    cached_archive: Path | None = None,
) -> Path:
    """
    Download a plugin from GitHub, extract it, and move it into plugins_dir.

    proxy    — HTTP/SOCKS proxy forwarded to download_file
    gh_proxy — GitHub reverse-proxy URL prefix (e.g. "https://ghproxy.com/")
               The direct archive link is appended to this prefix.
    commit_sha — optional immutable 40-character Git commit SHA. When omitted,
                 the repository HEAD archive is downloaded for backward compatibility.
    is_plugin_installed — callback used to reject an archive whose manifest
                          declares an already registered plugin ID.
    target_dir — existing plugin directory to replace. Used by updates when
                 its folder name differs from the plugin ID.
    expected_plugin_id — plugin ID expected by an update request. The archive
                         is rejected before replacing target_dir if it differs.

    Returns the installed plugin directory.
    Raises ValueError for bad URL / missing manifest.
    Raises ConnectionError for network failures.
    """
    owner, repo = parse_github_url(repo_url)
    if commit_sha is not None:
        commit_sha = commit_sha.strip().lower()
        if len(commit_sha) != 40 or any(
            char not in "0123456789abcdef" for char in commit_sha
        ):
            raise ValueError("commit_sha must be a full 40-character Git commit SHA")
    temp_zip = cached_archive or await _download_github_archive(
        owner, repo, commit_sha, proxy, gh_proxy
    )
    return await _extract_and_install(
        temp_zip,
        plugins_dir,
        preferred_name=repo,
        is_plugin_installed=is_plugin_installed,
        target_dir=target_dir,
        expected_plugin_id=expected_plugin_id,
        approved_core_version=approved_core_version,
    )


async def _download_github_archive(owner, repo, commit_sha, proxy, gh_proxy) -> Path:
    archive_ref = commit_sha or "HEAD"
    direct_url = f"https://github.com/{owner}/{repo}/archive/{archive_ref}.zip"

    if gh_proxy == "auto":
        ranked = await pick_fastest_source(direct_url, proxy=proxy)
        url = ranked[0] if ranked else direct_url
        logger.info(f"Auto-selected fastest source: {url}")
    elif gh_proxy:
        url = f"{gh_proxy.rstrip('/')}/{direct_url}"
    else:
        url = direct_url

    directory = _plugin_download_dir()
    await asyncio.to_thread(directory.mkdir, parents=True, exist_ok=True)
    temp_zip = directory / f"{uuid.uuid4().hex}.zip"
    logger.info(f"Downloading plugin {owner}/{repo} → {temp_zip.name}")
    if gh_proxy and gh_proxy != "auto":
        logger.info(f"Proxy: {gh_proxy}")

    try:
        await download_file(
            url,
            str(temp_zip),
            proxy=proxy,
            max_bytes=MAX_PLUGIN_ARCHIVE_BYTES,
        )
    except (asyncio.CancelledError, ValueError):
        await asyncio.to_thread(remove_plugin_download, temp_zip)
        raise
    except Exception as e:
        await asyncio.to_thread(remove_plugin_download, temp_zip)
        raise ConnectionError(f"Failed to download from GitHub: {e}") from e

    return temp_zip


async def install_from_zip(
    zip_bytes: bytes,
    plugins_dir: Path,
    preferred_name: str = "",
    is_plugin_installed: Callable[[str], bool] | None = None,
    target_dir: Path | None = None,
    expected_plugin_id: str | None = None,
    approved_core_version: str | None = None,
) -> Path:
    """
    Install a plugin from an uploaded zip archive.

    Writes the bytes to data/temp/ first so large uploads are not kept in
    memory during extraction, then extracts and moves to plugins_dir.

    is_plugin_installed — callback used to reject an archive whose manifest
                          declares an already registered plugin ID.
    target_dir — existing plugin directory to replace.
    expected_plugin_id — plugin ID expected by an update request.

    Returns the installed plugin directory.
    Raises ValueError if the archive is invalid or manifest.json is missing.
    """
    if len(zip_bytes) > MAX_PLUGIN_ARCHIVE_BYTES:
        raise ValueError("Plugin archive exceeds the 50 MiB size limit")

    temp_zip = _temp_dir() / f"upload_{uuid.uuid4().hex[:8]}.zip"
    try:
        await _run_thread_worker(temp_zip.write_bytes, zip_bytes)
    except asyncio.CancelledError:
        temp_zip.unlink(missing_ok=True)
        raise
    except Exception as e:
        temp_zip.unlink(missing_ok=True)
        raise OSError(f"Failed to write uploaded zip to temp: {e}") from e

    return await _extract_and_install(
        temp_zip,
        plugins_dir,
        preferred_name=preferred_name,
        is_plugin_installed=is_plugin_installed,
        target_dir=target_dir,
        expected_plugin_id=expected_plugin_id,
        approved_core_version=approved_core_version,
    )


async def install_requirements(
    plugin_dir: Path, pypi_mirror: str | None = None
) -> list[str]:
    """
    Install dependencies listed in the plugin's requirements.txt using pip.

    Returns a list of warning strings (empty if everything succeeded).
    All runtime callers serialize pip execution through the same lock.
    Queue time does not consume the pip timeout. Failures return warnings;
    cancellation propagates after the subprocess has been stopped and reaped.
    """
    if not (plugin_dir / "requirements.txt").exists():
        return []
    async with _requirements_install_lock:
        return await _install_requirements(plugin_dir, pypi_mirror)


async def _install_requirements(plugin_dir: Path, pypi_mirror: str | None) -> list[str]:
    """Run one pip operation while the public entry point holds the install lock."""
    req_file = plugin_dir / "requirements.txt"
    if not req_file.exists():
        return []

    logger.info(f"Installing requirements from {req_file}")
    pip_cmd = [sys.executable, "-m", "pip", "install", "-r", str(req_file)]
    if pypi_mirror:
        if pypi_mirror.startswith(("http://", "https://")):
            pip_cmd.extend(["-i", pypi_mirror])
        else:
            logger.warning(
                f"Ignoring invalid pypi_mirror (must start with http:// or https://): {pypi_mirror}"
            )
    spawn_task = asyncio.create_task(
        asyncio.create_subprocess_exec(
            *pip_cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    )
    try:
        # Cancellation during process creation must not leave an untracked pip.
        proc = await asyncio.shield(spawn_task)
        try:
            _, stderr = await asyncio.wait_for(
                proc.communicate(), PLUGIN_REQUIREMENTS_TIMEOUT_SECONDS
            )
        except asyncio.TimeoutError:
            await _stop_requirements_process(spawn_task)
            return [
                f"Dependency installation timed out after {PLUGIN_REQUIREMENTS_TIMEOUT_SECONDS}s"
            ]
    except asyncio.CancelledError:
        await _stop_requirements_process(spawn_task)
        raise
    except Exception as e:
        await _stop_requirements_process(spawn_task)
        return [f"Failed to run pip: {e}"]

    if proc.returncode != 0:
        msg = stderr.decode(errors="replace").strip()
        logger.warning(f"pip install failed for {plugin_dir.name}: {msg}")
        return [f"pip install failed (exit {proc.returncode}): {msg}"]

    logger.info(f"Requirements installed for plugin '{plugin_dir.name}'")
    return []


async def _stop_requirements_process(spawn_task):
    """Keep the install slot until process creation and cleanup settle, even if cancelled again."""

    async def stop():
        try:
            proc = await spawn_task
        except Exception:
            return
        if proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
        await proc.communicate()

    cleanup = asyncio.create_task(stop())
    cancelled = False
    while not cleanup.done():
        try:
            await asyncio.shield(cleanup)
        except asyncio.CancelledError:
            cancelled = True
    cleanup.result()
    if cancelled:
        raise asyncio.CancelledError()


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _validate_zip_directory(temp_zip: Path) -> None:
    """Reject oversized ZIP directories before ``ZipFile`` parses their entries."""
    with temp_zip.open("rb") as archive:
        end_record = zipfile._EndRecData(archive)

    if not end_record:
        raise zipfile.BadZipFile("File is not a zip file")
    if end_record[zipfile._ECD_ENTRIES_TOTAL] > MAX_PLUGIN_ARCHIVE_FILE_COUNT:
        raise ValueError(
            f"Plugin archive exceeds the {MAX_PLUGIN_ARCHIVE_FILE_COUNT} file limit"
        )
    if end_record[zipfile._ECD_SIZE] > MAX_PLUGIN_ARCHIVE_CENTRAL_DIRECTORY_BYTES:
        raise ValueError(
            "Plugin archive central directory exceeds the 512 KiB size limit"
        )


async def _extract_and_install(
    temp_zip: Path,
    plugins_dir: Path,
    preferred_name: str = "",
    is_plugin_installed: Callable[[str], bool] | None = None,
    target_dir: Path | None = None,
    expected_plugin_id: str | None = None,
    approved_core_version: str | None = None,
) -> Path:
    """Extract and install a plugin archive without blocking the event loop."""
    try:
        return await _run_thread_worker(
            _extract_and_install_sync,
            temp_zip,
            plugins_dir,
            preferred_name,
            is_plugin_installed,
            target_dir,
            expected_plugin_id,
            approved_core_version,
        )
    except asyncio.CancelledError:
        # A mismatch may have occurred in the worker after cancellation.
        await asyncio.to_thread(remove_plugin_download, temp_zip)
        raise


def _extract_and_install_sync(
    temp_zip: Path,
    plugins_dir: Path,
    preferred_name: str = "",
    is_plugin_installed: Callable[[str], bool] | None = None,
    target_dir: Path | None = None,
    expected_plugin_id: str | None = None,
    approved_core_version: str | None = None,
) -> Path:
    """
    Extract temp_zip into a staging directory under data/temp/, move the result
    to plugins_dir/<plugin_id>/.

    Only retain the archive when a task needs user confirmation.
    """
    retained = False
    staging: Path | None = None
    try:
        try:
            if temp_zip.stat().st_size > MAX_PLUGIN_ARCHIVE_BYTES:
                raise ValueError("Plugin archive exceeds the 50 MiB size limit")
            _validate_zip_directory(temp_zip)
            zf = zipfile.ZipFile(temp_zip)
        except zipfile.BadZipFile as e:
            raise ValueError(f"Not a valid zip archive: {e}") from e

        with zf:
            members = zf.infolist()
            if len(members) > MAX_PLUGIN_ARCHIVE_FILE_COUNT:
                raise ValueError(
                    f"Plugin archive exceeds the {MAX_PLUGIN_ARCHIVE_FILE_COUNT} file limit"
                )

            total_uncompressed_size = 0
            for item in members:
                if item.is_dir():
                    continue
                if item.file_size > MAX_PLUGIN_ARCHIVE_BYTES:
                    raise ValueError(
                        "A plugin archive file exceeds the 50 MiB size limit"
                    )
                if item.file_size and (
                    item.compress_size == 0
                    or item.file_size / item.compress_size
                    > MAX_PLUGIN_ARCHIVE_COMPRESSION_RATIO
                ):
                    raise ValueError(
                        f"Plugin archive entry exceeds the {MAX_PLUGIN_ARCHIVE_COMPRESSION_RATIO}:1 compression ratio limit"
                    )
                total_uncompressed_size += item.file_size
                if total_uncompressed_size > MAX_PLUGIN_ARCHIVE_BYTES:
                    raise ValueError(
                        "Plugin archive exceeds the 50 MiB uncompressed size limit"
                    )

            names = [item.filename for item in members]

            # Detect a single wrapping top-level directory (GitHub archive style)
            top_entries = {n.split("/")[0] for n in names if n.split("/")[0]}
            prefix = next(iter(top_entries)) + "/" if len(top_entries) == 1 else ""

            manifest_entry = f"{prefix}manifest.json"
            if manifest_entry not in names:
                raise ValueError("Plugin archive does not contain manifest.json")

            try:
                manifest = json.loads(zf.read(manifest_entry).decode("utf-8"))
            except Exception as e:
                raise ValueError(f"Failed to parse manifest.json: {e}") from e

            plugin_id: str = manifest.get("plugin_id") or preferred_name
            if not plugin_id:
                raise ValueError(
                    "manifest.json does not contain 'plugin_id' and no name could be inferred"
                )
            if expected_plugin_id and plugin_id != expected_plugin_id:
                raise ValueError(
                    f"Plugin identity changed: expected '{expected_plugin_id}', got '{plugin_id}'"
                )
            if is_plugin_installed and is_plugin_installed(plugin_id):
                raise PluginAlreadyInstalledError(
                    f"Plugin '{plugin_id}' is already installed. Use the update action instead."
                )

            required = str(manifest.get("core_version") or "")
            error = check_core_version(required) if required else None
            if error and required != approved_core_version:
                raise PluginVersionMismatch(required, error)

            staging = _temp_dir() / f"extract_{uuid.uuid4().hex[:8]}_{plugin_id}"
            staging.mkdir(parents=True, exist_ok=True)

            for item in members:
                rel_path = item.filename[len(prefix) :]
                if not rel_path or rel_path.endswith("/"):
                    continue
                target = staging / rel_path
                # Reject members whose path escapes the staging dir (Zip-Slip).
                if not is_within_directory(staging, target):
                    raise ValueError(
                        f"Unsafe path in plugin archive (zip-slip blocked): {item.filename}"
                    )
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(zf.read(item.filename))

        if (
            json.loads((staging / "manifest.json").read_text(encoding="utf-8"))
            != manifest
        ):
            raise ValueError("Extracted manifest differs from the validated manifest")

        # Updates may preserve a legacy directory name. New installs always
        # use plugins_dir/<plugin_id>/.
        plugins_dir.mkdir(parents=True, exist_ok=True)
        if target_dir is None:
            dest = plugins_dir / plugin_id
        else:
            dest = target_dir
            if dest.resolve().parent != plugins_dir.resolve():
                raise ValueError(
                    "Plugin update target must be a direct child of the plugins directory"
                )
        if dest.exists():
            shutil.rmtree(dest)
        shutil.move(str(staging), str(dest))
        staging = None  # moved successfully — skip cleanup

        logger.info(f"Plugin '{plugin_id}' installed to {dest}")
        return dest

    except PluginVersionMismatch as exc:
        # Upload tasks already retain their original bytes.
        if temp_zip.parent == _plugin_download_dir():
            exc.archive = temp_zip
            retained = True
        raise
    finally:
        if not retained:
            remove_plugin_download(temp_zip)
        # Remove staging dir if the move didn't happen (failure path)
        if staging and staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
