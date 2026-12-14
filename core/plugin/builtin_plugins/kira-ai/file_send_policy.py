"""Send policy for shared attachments, session workspaces and full file access.

Extra read paths share the data/files session list.
The agent config is read directly to keep attachment sending independent of the
agent plugin instance.
"""

import json
import ntpath
import os
import posixpath
import re
from pathlib import Path

from core.agent.workspace import (
    get_workspace_root,
    resolve_workspace_path,
)
from core.logging_manager import get_logger
from core.plugin.builtin_plugins.agent.file_access import (
    get_full_access_sessions,
    is_extra_path_allowed,
    is_shared_file_session_allowed,
)
from core.utils.path_utils import get_config_path, get_data_path

message_logger = get_logger("message", "cyan")

# Shared attachment directories. Access to data/files requires its session grant.
FILE_TAG_BASE_PATHS = ("data/files", "data/temp")

# Mirrors the restricted keyword list of the agent plugin's read_file tool
# (core/plugin/builtin_plugins/agent/main.py); keep the two lists in sync.
RESTRICTED_PATHS = [
    "~/.ssh/",
    "~/.gnupg/",
    "~/.aws/",
    "~/.config/gh/",
    ".pem",
    ".p12",
    "key",
    "secret",
    "password",
    "token",
    "credential",
]

# Windows drive-letter and UNC forms, normalized with ntpath instead of
# posixpath (see normalize_send_path).
_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:")


def read_agent_file_access() -> dict:
    """Read the agent plugin's ``file_access`` section straight from its config file.

    Reading ``plugins/agent.json`` keeps the <file> tag decoupled from the
    agent plugin instance. A missing or unreadable file yields an empty dict,
    which disables full access and shared-files grants, but keeps temp and workspaces.
    """
    config_path = get_config_path() / "plugins" / "agent.json"
    try:
        with config_path.open("r", encoding="utf-8") as f:
            cfg = json.load(f)
    except FileNotFoundError:
        return {}
    except Exception as e:
        message_logger.warning(
            f"Failed to read agent plugin config for <file> tag: {e}"
        )
        return {}
    if not isinstance(cfg, dict):
        return {}
    section = cfg.get("file_access")
    return section if isinstance(section, dict) else {}


def normalize_send_path(path: str) -> str | None:
    """Normalize a send path and reject ``..`` traversal, mirroring read_file.

    Windows drive/UNC forms are normalized with ntpath: posixpath would
    collapse a leading ``..`` past the drive letter, so ``C:/../data/files``
    would alias into the local data root instead of staying a ``C:/`` path.
    """
    if _WINDOWS_DRIVE_RE.match(path) or path.startswith("\\\\"):
        normalized = ntpath.normpath(path).replace("\\", "/")
    else:
        normalized = posixpath.normpath(path.replace("\\", "/"))
    if normalized.startswith("../") or normalized == "..":
        return None
    return normalized


def path_matches_prefixes(path: str, prefixes: list[str]) -> bool:
    for prefix in prefixes:
        prefix = str(prefix).replace("\\", "/").rstrip("/")
        if path == prefix or path.startswith(prefix + "/"):
            return True
    return False


def resolve_local_send_path(value: str, sid: str = "") -> str | None:
    """Return an authorized absolute path, without checking file existence.

    Temp attachments and the caller workspace are available by default. Only
    explicit full-access sessions bypass root and restricted keyword checks.
    """
    normalized = normalize_send_path(value)
    if normalized is None:
        message_logger.warning(f"<file> tag rejected path traversal: {value}")
        return None

    section = read_agent_file_access()
    full_access = bool(sid) and sid in get_full_access_sessions(section)
    if not full_access:
        for rp in RESTRICTED_PATHS:
            if rp in normalized:
                message_logger.warning(
                    f"<file> tag rejected restricted path: {normalized}"
                )
                return None

    data_root = get_data_path()
    if normalized.startswith("data/"):
        abs_path = str(data_root / normalized.removeprefix("data/"))
    elif os.path.isabs(normalized):
        abs_path = normalized
    elif sid:
        abs_path = str(resolve_workspace_path(sid, normalized, data_root=data_root))
    else:
        return None
    abs_path = abs_path.replace("\\", "/")

    if full_access:
        return abs_path

    if sid:
        workspace = get_workspace_root(sid, data_root=data_root)
        candidate = Path(abs_path)
        if candidate.is_relative_to(workspace):
            try:
                if (
                    workspace.resolve() == workspace
                    and candidate.resolve().is_relative_to(workspace)
                ):
                    return str(candidate.resolve())
            except (OSError, RuntimeError, ValueError):
                pass
            message_logger.warning(
                f"<file> tag rejected redirected workspace path: {normalized}"
            )
            return None

    try:
        in_shared_files = (
            Path(abs_path).resolve().is_relative_to((data_root / "files").resolve())
        )
    except (OSError, RuntimeError, ValueError):
        return None
    shared = is_shared_file_session_allowed(sid, section)
    if in_shared_files and not shared:
        message_logger.warning(
            f"<file> tag rejected data/files access for session {sid or 'unknown'}"
        )
        return None

    base_prefixes = [
        str(data_root / base.removeprefix("data/")).replace("\\", "/")
        for base in FILE_TAG_BASE_PATHS
    ]
    if not path_matches_prefixes(abs_path, base_prefixes):
        if shared and is_extra_path_allowed(Path(abs_path), section, data_root):
            return abs_path
        message_logger.warning(
            f"<file> tag rejected path outside send policy: {normalized}"
        )
        return None

    return abs_path
