"""Session workspaces shared by agents and their permission-scoped children."""

import re
from pathlib import Path

from core.chat.session import Session
from core.utils.path_utils import get_data_path


def get_workspace_root(sid: Session | str, *, data_root: Path | None = None) -> Path:
    """Return a stable workspace derived from the complete permission session ID."""
    if not sid:
        raise ValueError("A session ID is required to resolve a workspace")
    # Reserve underscores for routing separators and escape each component separately.
    name = "_".join(
        re.sub(
            r'[_:<>"/\\|?*%\x00-\x1f]|[ .]+$',
            lambda match: "".join(
                f"%{byte:02X}" for byte in match.group().encode("utf-8")
            ),
            part,
        )
        for part in str(sid).split(":", 2)
    )
    root = data_root if data_root is not None else get_data_path()
    # Keep the root lexical so containment checks detect redirected session roots.
    return root.resolve() / "workspaces" / name


def resolve_workspace_path(
    sid: Session | str, path: str, *, data_root: Path | None = None
) -> Path:
    """Resolve relative paths in the workspace, preserving explicit data paths."""
    root = data_root if data_root is not None else get_data_path()
    if path.startswith("data/"):
        return root / path.removeprefix("data/")
    candidate = Path(path)
    return (
        candidate
        if candidate.is_absolute()
        else get_workspace_root(sid, data_root=root) / candidate
    )


def build_workspace_prompt(sid: Session | str) -> str:
    """Describe the shared path conventions for main agents and subagents."""
    return (
        f"Current workspace: data/workspaces/{get_workspace_root(sid).name}\n"
        "File tools and shell commands resolve ordinary relative paths from this workspace. "
        "Store task files here and use relative paths such as report.txt. "
        "Subagents sharing this permission session use the same workspace. "
        "Explicit data/... file paths still refer to the application data directory. "
        "Existing file and command permissions still apply. "
        "Use workspace-relative paths or absolute workspace paths when sending files."
    )
