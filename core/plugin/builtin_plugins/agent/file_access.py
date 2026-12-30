"""Agent plugin file permissions shared with attachment sending."""

from pathlib import Path

from core.utils.path_utils import is_within_directory


def _get_sessions(section: dict, key: str) -> list[str]:
    entries = section.get(key)
    if not isinstance(entries, list):
        return []
    return [
        str(entry).strip()
        for entry in entries
        if not isinstance(entry, bool)
        and isinstance(entry, (str, int))
        and str(entry).strip()
    ]


def get_full_access_sessions(section: dict) -> list[str]:
    """Read only explicit full-access grants, never shared-files permissions."""
    return _get_sessions(section, "full_access_sessions")


def is_shared_file_session_allowed(sid: str, section: dict) -> bool:
    """Apply the session list to data/files and configured extra paths."""
    if not sid:
        return False
    listed = sid in _get_sessions(section, "session_list")
    mode = str(section.get("permission_mode", "allow_list")).strip().lower()
    return not listed if mode == "deny_list" else listed


def is_extra_path_allowed(
    path: Path, section: dict, data_root: Path, *, write: bool = False
) -> bool:
    """Check additional roots after the caller has verified the session grant."""
    entries = section.get("extra_write_paths" if write else "extra_read_paths")
    if not isinstance(entries, list):
        return False
    for entry in entries:
        if not isinstance(entry, str) or not entry.strip():
            continue
        root = Path(entry.strip().replace("\\", "/"))
        if ".." in root.parts:
            continue
        if root.parts[:1] == ("data",):
            relative = root.relative_to("data")
            if relative.anchor:
                continue
            root = data_root / relative
        elif not root.is_absolute():
            continue
        try:
            if is_within_directory(root, path):
                return True
        except (OSError, RuntimeError, ValueError):
            continue
    return False
