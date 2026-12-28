"""Crash-safe file replacement for in-place application updates."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from pathlib import Path
from typing import Any

JOURNAL_NAME = ".kira-update-journal.json"
BACKUP_PREFIX = ".kira-update-backup-"
STAGE_PREFIX = ".kira-update-stage-"
_VALID_PHASES = frozenset({"applying", "applied", "rolling_back", "committed"})
_LEGACY_ORIGINAL_STATES = frozenset({"moving_original", "original_moved"})
_KNOWN_STATES = frozenset(
    {"pending", "installing", "applied", "rolled_back", *_LEGACY_ORIGINAL_STATES}
)


def _is_direct_child(root: Path, path: Path, prefix: str | None = None) -> bool:
    try:
        is_child = path.resolve().parent == root.resolve()
    except OSError:
        return False
    return is_child and (prefix is None or path.name.startswith(prefix))


def _remove_path(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)


def _write_journal(root: Path, journal_name: str, data: dict[str, Any]) -> None:
    journal = root / journal_name
    fd, tmp_name = tempfile.mkstemp(prefix=f"{journal_name}.", suffix=".tmp", dir=root)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, journal)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise


class UpdateTransaction:
    """Replace direct children of an application root with crash recovery."""

    def __init__(
        self,
        root: Path,
        stage_dir: Path,
        names: list[str],
        journal_name: str = JOURNAL_NAME,
    ) -> None:
        self.root = root.resolve()
        self.stage_dir = stage_dir.resolve()
        if not _is_direct_child(self.root, self.stage_dir, STAGE_PREFIX):
            raise ValueError(
                "Update staging directory must be a direct child of the application root"
            )
        if any(not name or Path(name).name != name for name in names):
            raise ValueError(
                "Update items must be direct children of the application root"
            )
        if not journal_name or Path(journal_name).name != journal_name:
            raise ValueError("Update journal name must be a direct child filename")
        self.journal_name = journal_name

        self.backup_dir = Path(
            tempfile.mkdtemp(prefix=BACKUP_PREFIX, dir=self.root)
        ).resolve()
        self.data: dict[str, Any] = {
            "phase": "applying",
            "backup_dir": self.backup_dir.name,
            "actions": [
                {
                    "name": name,
                    "had_original": os.path.lexists(self.root / name),
                    "state": "pending",
                }
                for name in names
            ],
        }
        _write_journal(self.root, self.journal_name, self.data)

    def _save(self) -> None:
        _write_journal(self.root, self.journal_name, self.data)

    def apply(self) -> None:
        """Move staged files into place while retaining rollback backups."""
        try:
            for action in self.data["actions"]:
                name = action["name"]
                src = self.stage_dir / name
                dst = self.root / name
                backup = self.backup_dir / name
                if not src.exists():
                    raise ValueError(f"Staged update item is missing: {name}")
                if action["had_original"]:
                    backup.parent.mkdir(parents=True, exist_ok=True)
                    dst.rename(backup)
                else:
                    action["state"] = "installing"
                    self._save()
                src.rename(dst)
                action["state"] = "applied"
            self.data["phase"] = "applied"
            self._save()
        except Exception as update_error:
            rollback_errors = self.rollback()
            if rollback_errors:
                # Supervisor recovery imports this module without loading the logging stack.
                try:
                    from core.logging_manager import get_logger

                    logger = get_logger("update_transaction", "blue")
                    for message in rollback_errors:
                        logger.error(message)
                except Exception as logging_error:
                    raise update_error from logging_error
            raise

    def commit(self) -> None:
        """Finalize the transaction after all post-update checks succeed."""
        if self.data.get("phase") != "committed":
            committed = {**self.data, "phase": "committed"}
            _write_journal(self.root, self.journal_name, committed)
            self.data = committed
        _remove_path(self.backup_dir)
        (self.root / self.journal_name).unlink(missing_ok=True)

    def rollback(self) -> list[str]:
        """Restore the pre-update tree without overwriting unknown user files."""
        return _rollback_from_data(self.root, self.data, self.journal_name)


def _cleanup_committed(
    root: Path, data: dict[str, Any], journal_name: str
) -> list[str]:
    backup_dir = root / str(data.get("backup_dir") or "")
    if not _is_direct_child(root, backup_dir, BACKUP_PREFIX):
        return ["Update cleanup skipped because its backup path is unsafe."]
    try:
        _remove_path(backup_dir)
        (root / journal_name).unlink(missing_ok=True)
        return []
    except OSError as exc:
        return [f"Update cleanup failed: {exc}"]


def _rollback_from_data(
    root: Path, data: dict[str, Any], journal_name: str
) -> list[str]:
    """Roll back an uncommitted transaction or retry cleanup if committed.

    Recovery decision per action (crash right after a rename observes the prior
    journal state alongside the post-rename filesystem state):
    - state == "rolled_back": skip (already restored in an earlier pass).
    - had_original=True, known state (pending/installing/applied or legacy
      moving_original/original_moved):
        backup & dst   -> remove dst, rename backup -> dst, mark rolled_back
        backup & !dst  -> rename backup -> dst, mark rolled_back
        !backup & dst  -> keep dst (never moved or restored before save), mark rolled_back
        !backup & !dst -> ambiguous (original missing); keep journal, report error
    - had_original=False, known state:
        backup or legacy original-move state -> ambiguous; keep files, report error
        state == "pending"                   -> keep unknown dst if any, mark rolled_back
        state in {"installing", "applied"}   -> remove dst if present, mark rolled_back
    - unknown phase or unknown state -> ambiguous; preserve files, report error.
    """
    phase = data.get("phase")
    if phase == "committed":
        return _cleanup_committed(root, data, journal_name)
    if not isinstance(phase, str) or phase not in _VALID_PHASES:
        return [f"Update recovery skipped an unknown transaction phase: {phase!r}."]

    backup_dir = root / str(data.get("backup_dir") or "")
    if not _is_direct_child(root, backup_dir, BACKUP_PREFIX):
        return ["Update recovery skipped because its backup path is unsafe."]

    actions = data.get("actions")
    if not isinstance(actions, list) or not all(isinstance(a, dict) for a in actions):
        return ["Update recovery skipped invalid journal actions; preserving files."]

    errors: list[str] = []
    data["phase"] = "rolling_back"
    for action in reversed(actions):
        state = action.get("state")
        if state == "rolled_back":
            continue
        name = action.get("name")
        if not isinstance(name, str) or not name or Path(name).name != name:
            errors.append("Update recovery skipped an invalid item name.")
            continue
        if not isinstance(state, str) or state not in _KNOWN_STATES:
            errors.append(
                f"Update recovery found unknown state {state!r} for '{name}'; preserving files."
            )
            continue
        had_original = action.get("had_original")
        if not isinstance(had_original, bool):
            errors.append(
                f"Update recovery found invalid ownership flag for '{name}'; preserving files."
            )
            continue
        dst = root / name
        backup = backup_dir / name
        has_backup = os.path.lexists(backup)
        has_dst = os.path.lexists(dst)
        try:
            if had_original:
                if has_backup:
                    if has_dst:
                        _remove_path(dst)
                    backup.rename(dst)
                elif not has_dst:
                    errors.append(
                        f"Update recovery found neither backup nor destination for '{name}'; preserving state."
                    )
                    continue
            else:
                if has_backup or state in _LEGACY_ORIGINAL_STATES:
                    errors.append(
                        f"Update recovery found ambiguous state {state!r} for new item '{name}'; preserving files."
                    )
                    continue
                if state in {"installing", "applied"} and has_dst:
                    _remove_path(dst)
            action["state"] = "rolled_back"
            _write_journal(root, journal_name, data)
        except OSError as exc:
            errors.append(f"Update recovery could not restore '{name}': {exc}")

    if errors:
        return errors
    try:
        _remove_path(backup_dir)
        (root / journal_name).unlink(missing_ok=True)
    except OSError as exc:
        return [f"Update recovery cleanup failed: {exc}"]
    return []


def recover_interrupted_update(
    root: Path, journal_name: str = JOURNAL_NAME
) -> list[str]:
    """Recover or finalize the one update transaction recorded under ``root``."""
    root = root.resolve()
    if not journal_name or Path(journal_name).name != journal_name:
        return ["Update recovery skipped an unsafe journal filename."]
    journal = root / journal_name
    if not journal.exists():
        return []
    try:
        data = json.loads(journal.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("journal is not an object")
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        return [f"Update recovery skipped an unreadable journal: {exc}"]
    return _rollback_from_data(root, data, journal_name)
