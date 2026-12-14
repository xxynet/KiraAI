"""Agent plugin file permissions shared with attachment sending."""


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


def is_data_files_session_allowed(sid: str, section: dict) -> bool:
    """Apply the original file session list only to the shared files directory."""
    if not sid:
        return False
    listed = sid in _get_sessions(section, "session_list")
    mode = str(section.get("permission_mode", "allow_list")).strip().lower()
    return not listed if mode == "deny_list" else listed
