import asyncio
import io
import json
import logging
import os
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.utils import dist_checker
from core.utils.update_transaction import (
    JOURNAL_NAME,
    STAGE_PREFIX,
    UpdateTransaction,
    recover_interrupted_update,
)
from webui.routes import releases


def test_apply_update_replaces_files_and_leaves_legacy_backups_untouched(tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "app"
    root.mkdir()
    (root / "config.json").write_text("old config", encoding="utf-8")
    (root / "assets").mkdir()
    (root / "assets" / "old.txt").write_text("old asset", encoding="utf-8")

    stale_dir_artifact = root / "config.json.bak"
    stale_dir_artifact.mkdir()
    (stale_dir_artifact / "stale.txt").write_text("stale", encoding="utf-8")
    stale_file_artifact = root / "assets.bak"
    stale_file_artifact.write_text("stale", encoding="utf-8")

    archive = tmp_path / "update.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("KiraAI-release/config.json", "new config")
        zf.writestr("KiraAI-release/assets/new.txt", "new asset")

    monkeypatch.setattr(releases, "get_root_path", lambda: root)

    releases.ReleasesRoutes._apply_update(archive)

    assert (root / "config.json").read_text(encoding="utf-8") == "new config"
    assert (root / "assets" / "new.txt").read_text(encoding="utf-8") == "new asset"
    assert stale_dir_artifact.exists()
    assert stale_file_artifact.exists()


def test_apply_update_never_replaces_runtime_data(tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "app"
    root.mkdir()
    (root / "main.py").write_text("old application", encoding="utf-8")
    (root / "data" / "config").mkdir(parents=True)
    (root / "data" / "config" / "settings.json").write_text("user settings", encoding="utf-8")

    archive = tmp_path / "update.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("KiraAI-release/main.py", "new application")
        zf.writestr("KiraAI-release/Data/plugins/example/manifest.json", "release data")

    monkeypatch.setattr(releases, "get_root_path", lambda: root)
    monkeypatch.setattr(releases, "get_data_path", lambda: root / "data")
    monkeypatch.setattr(releases, "get_configured_data_path", lambda: root / "data")

    releases.ReleasesRoutes._apply_update(archive)

    assert (root / "main.py").read_text(encoding="utf-8") == "new application"
    assert (root / "data" / "config" / "settings.json").read_text(encoding="utf-8") == "user settings"
    assert not (root / "data" / "plugins" / "example").exists()


def test_apply_update_never_replaces_custom_runtime_data(tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "app"
    root.mkdir()
    (root / "data" / "config").mkdir(parents=True)
    (root / "data" / "config" / "settings.json").write_text("default user settings", encoding="utf-8")
    runtime_data = root / "runtime-state"
    (runtime_data / "config").mkdir(parents=True)
    (runtime_data / "config" / "settings.json").write_text("user settings", encoding="utf-8")

    archive = tmp_path / "update.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("KiraAI-release/main.py", "new application")
        zf.writestr("KiraAI-release/Data/config/settings.json", "release default data")
        zf.writestr("KiraAI-release/runtime-state/config/settings.json", "release data")

    monkeypatch.setattr(releases, "get_root_path", lambda: root)
    monkeypatch.setattr(releases, "get_data_path", lambda: runtime_data)
    monkeypatch.setattr(releases, "get_configured_data_path", lambda: runtime_data)

    releases.ReleasesRoutes._apply_update(archive)

    assert (root / "main.py").read_text(encoding="utf-8") == "new application"
    assert (root / "data" / "config" / "settings.json").read_text(encoding="utf-8") == "default user settings"
    assert (runtime_data / "config" / "settings.json").read_text(encoding="utf-8") == "user settings"


def test_apply_update_never_replaces_data_dir_alias(tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "app"
    root.mkdir()
    runtime_data = root / "data"
    (runtime_data / "config").mkdir(parents=True)
    (runtime_data / "config" / "settings.json").write_text("user settings", encoding="utf-8")
    data_alias = root / "data-alias"

    archive = tmp_path / "update.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("KiraAI-release/main.py", "new application")
        zf.writestr("KiraAI-release/data-alias/config/settings.json", "release data")

    monkeypatch.setattr(releases, "get_root_path", lambda: root)
    monkeypatch.setattr(releases, "get_data_path", lambda: runtime_data)
    monkeypatch.setattr(releases, "get_configured_data_path", lambda: data_alias)

    releases.ReleasesRoutes._apply_update(archive)

    assert (root / "main.py").read_text(encoding="utf-8") == "new application"
    assert (runtime_data / "config" / "settings.json").read_text(encoding="utf-8") == "user settings"
    assert not data_alias.exists()


def test_repository_does_not_track_runtime_data() -> None:
    project_root = Path(__file__).resolve().parents[2]
    git_executable = shutil.which("git")
    if git_executable is None:
        raise RuntimeError("git executable is required for this test")
    tracked_paths = subprocess.run(
        [git_executable, "ls-files"],
        cwd=project_root,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.splitlines()

    runtime_data_paths = [path for path in tracked_paths if path.partition("/")[0].casefold() == "data"]
    assert not runtime_data_paths


def test_apply_update_stages_on_application_filesystem(tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "app"
    root.mkdir()
    archive = tmp_path / "update.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("KiraAI-release/main.py", "print('updated')")

    created_stage_dirs: list[Path] = []
    real_mkdtemp = tempfile.mkdtemp

    def record_mkdtemp(*args, **kwargs):
        path = Path(real_mkdtemp(*args, **kwargs))
        if kwargs.get("prefix") == STAGE_PREFIX:
            created_stage_dirs.append(path)
        return str(path)

    monkeypatch.setattr(releases.tempfile, "mkdtemp", record_mkdtemp)
    monkeypatch.setattr(releases, "get_root_path", lambda: root)

    releases.ReleasesRoutes._apply_update(archive)

    assert created_stage_dirs
    assert all(stage.parent == root for stage in created_stage_dirs)


def test_recovery_replaces_new_destination_with_backup_after_interrupted_update(tmp_path: Path) -> None:
    root = tmp_path / "app"
    root.mkdir()
    target = root / "AGENTS.md"
    target.write_text("before", encoding="utf-8")
    stage = Path(tempfile.mkdtemp(prefix=STAGE_PREFIX, dir=root))
    (stage / "AGENTS.md").write_text("after", encoding="utf-8")

    transaction = UpdateTransaction(root, stage, ["AGENTS.md"])
    transaction.apply()
    transaction.data["actions"][0]["state"] = "original_moved"
    transaction._save()

    assert target.read_text(encoding="utf-8") == "after"
    assert (root / JOURNAL_NAME).exists()

    assert recover_interrupted_update(root) == []
    assert target.read_text(encoding="utf-8") == "before"
    assert not (root / JOURNAL_NAME).exists()


def test_committed_transaction_keeps_new_file_and_removes_backup(tmp_path: Path) -> None:
    root = tmp_path / "app"
    root.mkdir()
    target = root / "AGENTS.md"
    target.write_text("before", encoding="utf-8")
    stage = Path(tempfile.mkdtemp(prefix=STAGE_PREFIX, dir=root))
    (stage / "AGENTS.md").write_text("after", encoding="utf-8")

    transaction = UpdateTransaction(root, stage, ["AGENTS.md"])
    transaction.apply()
    transaction.data["phase"] = "committed"
    transaction._save()

    assert recover_interrupted_update(root) == []
    assert target.read_text(encoding="utf-8") == "after"
    assert not (root / JOURNAL_NAME).exists()


def test_prepared_webui_archive_can_be_rolled_back(tmp_path: Path, monkeypatch) -> None:
    dist_dir = tmp_path / "data" / "dist"
    dist_dir.mkdir(parents=True)
    (dist_dir / "index.html").write_text("before", encoding="utf-8")
    (dist_dir / ".version").write_text("v1.0.0", encoding="utf-8")

    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("dist/index.html", "after")
        zf.writestr("dist/assets/app.js", "console.log('updated')")

    monkeypatch.setattr(dist_checker, "get_dist_dir", lambda: dist_dir)
    transaction = dist_checker.apply_dist_archive(archive.getvalue(), "v2.0.0", keep_backup=True)

    assert transaction is not None
    assert (dist_dir / "index.html").read_text(encoding="utf-8") == "after"
    assert (dist_dir / ".version").read_text(encoding="utf-8") == "v2.0.0"
    assert transaction.rollback() == []
    assert (dist_dir / "index.html").read_text(encoding="utf-8") == "before"
    assert (dist_dir / ".version").read_text(encoding="utf-8") == "v1.0.0"


def test_update_marks_task_failed_when_rollback_raises(tmp_path: Path, monkeypatch) -> None:
    class BrokenTransaction:
        def rollback(self) -> list[str]:
            raise RuntimeError("rollback failed")

    async def download_webui(_tag: str, *, on_progress) -> bytes:
        return b"webui archive"

    routes = releases.ReleasesRoutes(None, SimpleNamespace(kira_config={}))
    task_id = "task"
    routes._progress[task_id] = routes._new_progress(task_id, "v2.0.0")
    updates_dir = tmp_path / "updates"
    updates_dir.mkdir()
    (updates_dir / "v2.0.0.zip").write_bytes(b"placeholder")

    monkeypatch.setattr(releases, "get_data_path", lambda: tmp_path)
    monkeypatch.setattr(releases, "download_dist_archive", download_webui)
    monkeypatch.setattr(releases.ReleasesRoutes, "_apply_update", staticmethod(lambda *_args: BrokenTransaction()))
    monkeypatch.setattr(releases, "apply_dist_archive", lambda *_args: (_ for _ in ()).throw(RuntimeError("apply failed")))

    asyncio.run(routes._run_update(task_id, "v2.0.0"))

    progress = routes._progress[task_id]
    assert progress["status"] == "failed"
    assert progress["stage"] == "failed"
    assert "rollback encountered errors" in progress["message"]


def test_update_marks_task_failed_when_rollback_returns_errors(tmp_path: Path, monkeypatch) -> None:
    class CleanupErrorTransaction:
        def rollback(self) -> list[str]:
            return ["Update recovery cleanup failed: busy"]

    async def download_webui(_tag: str, *, on_progress) -> bytes:
        return b"webui archive"

    routes = releases.ReleasesRoutes(None, None)
    task_id = "task"
    routes._progress[task_id] = routes._new_progress(task_id, "v2.0.0")
    updates_dir = tmp_path / "updates"
    updates_dir.mkdir()
    (updates_dir / "v2.0.0.zip").write_bytes(b"placeholder")

    monkeypatch.setattr(releases, "get_data_path", lambda: tmp_path)
    monkeypatch.setattr(releases, "download_dist_archive", download_webui)
    monkeypatch.setattr(releases.ReleasesRoutes, "_apply_update", staticmethod(lambda *_args: CleanupErrorTransaction()))
    monkeypatch.setattr(releases, "apply_dist_archive", lambda *_args: (_ for _ in ()).throw(RuntimeError("apply failed")))

    asyncio.run(routes._run_update(task_id, "v2.0.0"))

    progress = routes._progress[task_id]
    assert progress["status"] == "failed"
    assert progress["stage"] == "failed"
    assert "rollback encountered errors" in progress["message"]


def test_run_update_passes_max_update_source_bytes_to_download_asset(tmp_path: Path, monkeypatch) -> None:
    assert releases.MAX_UPDATE_SOURCE_BYTES == 200 * 1024 * 1024

    captured_calls: list[tuple[str, int | None]] = []

    async def download_webui(_tag: str, *, on_progress) -> bytes:
        return b"webui archive"

    async def fake_pick_fastest_source(direct_url: str) -> list[str]:
        return [f"https://ghproxy.example/{direct_url}", direct_url]

    async def fake_download_asset(
        url: str, proxy: str | None = None, max_bytes: int | None = None, *, on_progress
    ) -> bytes:
        captured_calls.append((url, max_bytes))
        raise ValueError(f"Asset exceeds the {max_bytes} byte limit")

    routes = releases.ReleasesRoutes(None, SimpleNamespace(kira_config={}))
    task_id = "task"
    routes._progress[task_id] = routes._new_progress(task_id, "v2.0.0")

    monkeypatch.setattr(releases, "get_data_path", lambda: tmp_path)
    monkeypatch.setattr(releases, "download_dist_archive", download_webui)
    monkeypatch.setattr(releases, "pick_fastest_source", fake_pick_fastest_source)
    monkeypatch.setattr(releases, "download_asset", fake_download_asset)

    asyncio.run(routes._run_update(task_id, "v2.0.0"))

    assert captured_calls == [
        (
            "https://ghproxy.example/https://github.com/KiraAI-Dev/KiraAI/archive/refs/tags/v2.0.0.zip",
            releases.MAX_UPDATE_SOURCE_BYTES,
        ),
        (
            "https://github.com/KiraAI-Dev/KiraAI/archive/refs/tags/v2.0.0.zip",
            releases.MAX_UPDATE_SOURCE_BYTES,
        ),
    ]
    assert routes._progress[task_id]["status"] == "failed"
    assert not (tmp_path / "updates" / "v2.0.0.zip").exists()


def test_partial_rollback_retry_preserves_already_restored_files(tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "app"
    root.mkdir()
    (root / "first.py").write_text("old first", encoding="utf-8")
    (root / "second.py").write_text("old second", encoding="utf-8")
    stage = Path(tempfile.mkdtemp(prefix=STAGE_PREFIX, dir=root))
    for name, text in (("first.py", "new first"), ("second.py", "new second"), ("added.py", "new added")):
        (stage / name).write_text(text, encoding="utf-8")

    tx = UpdateTransaction(root, stage, ["first.py", "second.py", "added.py"])
    tx.apply()
    real_rename = Path.rename

    def fail_first_restore(self: Path, target: Path):
        if self.parent == tx.backup_dir and self.name == "first.py":
            raise OSError("locked")
        return real_rename(self, target)

    monkeypatch.setattr(Path, "rename", fail_first_restore)
    assert len(tx.rollback()) == 1
    assert (root / "second.py").read_text(encoding="utf-8") == "old second" and not (root / "added.py").exists()
    states = {a["name"]: a["state"] for a in json.loads((root / JOURNAL_NAME).read_text(encoding="utf-8"))["actions"]}
    assert states == {"first.py": "applied", "second.py": "rolled_back", "added.py": "rolled_back"}

    monkeypatch.undo()
    assert recover_interrupted_update(root) == []
    assert (root / "first.py").read_text(encoding="utf-8") == "old first"
    assert (root / "second.py").read_text(encoding="utf-8") == "old second"
    assert not (root / "added.py").exists() and not (root / JOURNAL_NAME).exists() and not tx.backup_dir.exists()


def test_recovery_preserves_restored_file_when_backup_missing_before_journal_save(tmp_path: Path) -> None:
    root = tmp_path / "app"
    root.mkdir()
    target = root / "core_file.py"
    target.write_text("old core", encoding="utf-8")
    stage = Path(tempfile.mkdtemp(prefix=STAGE_PREFIX, dir=root))
    (stage / "core_file.py").write_text("new core", encoding="utf-8")
    tx = UpdateTransaction(root, stage, ["core_file.py"])
    tx.apply()
    target.unlink()
    (tx.backup_dir / "core_file.py").rename(target)
    assert recover_interrupted_update(root) == []
    assert target.read_text(encoding="utf-8") == "old core" and not (root / JOURNAL_NAME).exists()


def test_apply_failure_logs_rollback_errors(tmp_path: Path, monkeypatch) -> None:
    from core.logging_manager import get_logger

    root = tmp_path / "app"
    root.mkdir()
    tx = UpdateTransaction(root, Path(tempfile.mkdtemp(prefix=STAGE_PREFIX, dir=root)), ["missing.py"])
    monkeypatch.setattr(tx, "rollback", lambda: ["Update recovery could not restore 'x': locked"])
    records: list[str] = []

    class _CaptureHandler(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(record.getMessage())

    tx_logger = get_logger("update_transaction", "blue")
    handler = _CaptureHandler(level=logging.ERROR)
    tx_logger.addHandler(handler)
    try:
        with pytest.raises(ValueError, match="missing.py"):
            tx.apply()
    finally:
        tx_logger.removeHandler(handler)
    assert "Update recovery could not restore 'x': locked" in records


def test_apply_preserves_update_error_when_logger_fails(
    tmp_path: Path, monkeypatch
) -> None:
    stage = Path(tempfile.mkdtemp(prefix=STAGE_PREFIX, dir=tmp_path))
    tx = UpdateTransaction(tmp_path, stage, ["missing.py"])
    monkeypatch.setattr(
        tx, "rollback", lambda: ["Update recovery cleanup failed: busy"]
    )

    def fail_logger(name, color):
        raise RuntimeError("logger unavailable")

    monkeypatch.setattr("core.logging_manager.get_logger", fail_logger)
    with pytest.raises(ValueError, match="missing.py") as exc:
        tx.apply()
    assert isinstance(exc.value.__cause__, RuntimeError)
    assert str(exc.value.__cause__) == "logger unavailable"


def test_rollback_preserves_original_dangling_symlink(tmp_path: Path) -> None:
    root = tmp_path / "app"
    root.mkdir()
    link = root / "dangling"
    try:
        link.symlink_to("nonexistent-target")
    except OSError as exc:
        pytest.skip(f"symlinks unavailable on this host: {exc}")

    stage = Path(tempfile.mkdtemp(prefix=STAGE_PREFIX, dir=root))
    staged_dir = stage / "dangling"
    staged_dir.mkdir()
    (staged_dir / "file.txt").write_text("new", encoding="utf-8")

    tx = UpdateTransaction(root, stage, ["dangling", "missing.py"])
    assert tx.data["actions"][0]["had_original"] is True
    with pytest.raises(ValueError, match="missing.py"):
        tx.apply()

    assert link.is_symlink()
    assert os.readlink(link) == "nonexistent-target"
    assert not (root / JOURNAL_NAME).exists()


def test_apply_skips_redundant_journal_writes_for_existing_items(tmp_path: Path, monkeypatch) -> None:
    from core.utils import update_transaction

    root = tmp_path / "app"
    root.mkdir()
    (root / "a.py").write_text("old a", encoding="utf-8")
    (root / "b.py").write_text("old b", encoding="utf-8")
    stage = Path(tempfile.mkdtemp(prefix=STAGE_PREFIX, dir=root))
    for name in ("a.py", "b.py", "new.py"):
        (stage / name).write_text(f"new {name}", encoding="utf-8")

    writes: list[tuple[str, list[str]]] = []
    real_write = update_transaction._write_journal

    def record_write(r: Path, jn: str, data: dict) -> None:
        writes.append((data["phase"], [a["state"] for a in data["actions"]]))
        real_write(r, jn, data)

    monkeypatch.setattr(update_transaction, "_write_journal", record_write)
    tx = UpdateTransaction(root, stage, ["a.py", "b.py", "new.py"])
    tx.apply()
    assert writes == [
        ("applying", ["pending", "pending", "pending"]),
        ("applying", ["applied", "applied", "installing"]),
        ("applied", ["applied", "applied", "applied"]),
    ]


@pytest.mark.parametrize(
    "interrupt",
    [
        "before_backup",
        "after_backup",
        "after_install",
        "before_install_new",
        "after_install_new",
        "before_restore",
        "after_restore",
    ],
)
def test_recovery_handles_rename_interrupts_and_double_pass(tmp_path: Path, interrupt: str) -> None:
    root = tmp_path / "app"
    root.mkdir()
    (root / "orig.py").write_text("old", encoding="utf-8")
    stage = Path(tempfile.mkdtemp(prefix=STAGE_PREFIX, dir=root))
    (stage / "orig.py").write_text("new", encoding="utf-8")
    (stage / "added.py").write_text("added", encoding="utf-8")
    tx = UpdateTransaction(root, stage, ["orig.py", "added.py"])

    if interrupt == "after_backup":
        (root / "orig.py").rename(tx.backup_dir / "orig.py")
    elif interrupt == "after_install":
        (root / "orig.py").rename(tx.backup_dir / "orig.py")
        (stage / "orig.py").rename(root / "orig.py")
    elif interrupt == "before_install_new":
        (root / "orig.py").rename(tx.backup_dir / "orig.py")
        (stage / "orig.py").rename(root / "orig.py")
        tx.data["actions"][1]["state"] = "installing"
        tx._save()
    elif interrupt == "after_install_new":
        (root / "orig.py").rename(tx.backup_dir / "orig.py")
        (stage / "orig.py").rename(root / "orig.py")
        tx.data["actions"][1]["state"] = "installing"
        tx._save()
        (stage / "added.py").rename(root / "added.py")
    elif interrupt == "before_restore":
        tx.apply()
        (root / "orig.py").unlink()
        tx.data["phase"] = "rolling_back"
        tx._save()
    elif interrupt == "after_restore":
        tx.apply()
        (root / "orig.py").unlink()
        (tx.backup_dir / "orig.py").rename(root / "orig.py")

    assert recover_interrupted_update(root) == []
    assert recover_interrupted_update(root) == []
    assert (root / "orig.py").read_text(encoding="utf-8") == "old"
    assert not (root / "added.py").exists() and not (root / JOURNAL_NAME).exists()


def test_recovery_preserves_files_on_ambiguous_states_and_handles_legacy(tmp_path: Path) -> None:
    root = tmp_path / "app"
    root.mkdir()
    (root / "orig.py").write_text("old", encoding="utf-8")
    stage = Path(tempfile.mkdtemp(prefix=STAGE_PREFIX, dir=root))
    tx = UpdateTransaction(root, stage, ["orig.py", "new.py"])
    (root / "orig.py").unlink()
    (tx.backup_dir / "new.py").write_text("unexpected backup", encoding="utf-8")
    (root / "new.py").write_text("user file", encoding="utf-8")

    errors = recover_interrupted_update(root)
    assert len(errors) == 2 and (root / "new.py").read_text(encoding="utf-8") == "user file"
    assert (root / JOURNAL_NAME).exists()

    tx.data["actions"][0]["state"] = "unknown_state"
    tx.data["actions"][1]["state"] = "original_moved"
    (tx.backup_dir / "orig.py").write_text("old", encoding="utf-8")
    (tx.backup_dir / "new.py").unlink()
    tx._save()
    assert len(recover_interrupted_update(root)) == 2
    assert (root / "new.py").read_text(encoding="utf-8") == "user file"

    tx.data["actions"][0]["state"] = "moving_original"
    tx.data["actions"][1]["state"] = "pending"
    tx._save()
    assert recover_interrupted_update(root) == []
    assert (root / "orig.py").read_text(encoding="utf-8") == "old"
    assert (root / "new.py").read_text(encoding="utf-8") == "user file"


def test_committed_cleanup_failure_retries_without_rolling_back(tmp_path: Path, monkeypatch) -> None:
    from core.utils import update_transaction

    root = tmp_path / "app"
    root.mkdir()
    (root / "app.py").write_text("before", encoding="utf-8")
    stage = Path(tempfile.mkdtemp(prefix=STAGE_PREFIX, dir=root))
    (stage / "app.py").write_text("after", encoding="utf-8")
    tx = UpdateTransaction(root, stage, ["app.py"])
    tx.apply()

    monkeypatch.setattr(update_transaction, "_remove_path", lambda _p: (_ for _ in ()).throw(OSError("busy")))
    with pytest.raises(OSError, match="busy"):
        tx.commit()
    assert tx.rollback() == ["Update cleanup failed: busy"]
    assert (root / "app.py").read_text(encoding="utf-8") == "after"

    monkeypatch.undo()
    assert recover_interrupted_update(root) == []
    assert (root / "app.py").read_text(encoding="utf-8") == "after"
    assert not (root / JOURNAL_NAME).exists() and not tx.backup_dir.exists()


def test_failed_commit_keeps_original_recoverable(tmp_path: Path, monkeypatch) -> None:
    item = tmp_path / "app.py"
    item.write_text("old", encoding="utf-8")
    stage = Path(tempfile.mkdtemp(prefix=STAGE_PREFIX, dir=tmp_path))
    (stage / item.name).write_text("new", encoding="utf-8")
    tx = UpdateTransaction(tmp_path, stage, [item.name])
    tx.apply()

    def fail_replace(src, dst):
        raise OSError("journal busy")

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", fail_replace)
        for _ in range(2):
            with pytest.raises(OSError, match="journal busy"):
                tx.commit()
            assert tx.data["phase"] == "applied"

    assert tx.rollback() == []
    assert item.read_text(encoding="utf-8") == "old"


@pytest.mark.parametrize(
    "field,value",
    [
        ("phase", []),
        ("phase", {}),
        ("state", []),
        ("state", {}),
        ("actions", None),
        ("actions", {}),
        ("actions", [None]),
    ],
)
def test_invalid_journal_types_preserve_files(tmp_path: Path, field, value) -> None:
    item = tmp_path / "app.py"
    item.write_text("old", encoding="utf-8")
    stage = Path(tempfile.mkdtemp(prefix=STAGE_PREFIX, dir=tmp_path))
    (stage / item.name).write_text("new", encoding="utf-8")
    tx = UpdateTransaction(tmp_path, stage, [item.name])
    tx.apply()
    if field == "state":
        tx.data["actions"][0]["state"] = value
    else:
        tx.data[field] = value
    tx._save()

    assert recover_interrupted_update(tmp_path)
    assert (tmp_path / JOURNAL_NAME).exists()
    assert item.read_text(encoding="utf-8") == "new"
    assert (tx.backup_dir / item.name).read_text(encoding="utf-8") == "old"


def test_update_download_progress_resets_on_retry():
    routes = object.__new__(releases.ReleasesRoutes)
    progress = routes._new_progress("task", "v2")
    routes._progress = {"task": progress}
    for stage, start, end in [("webui", 5, 30), ("download", 35, 55)]:
        report = routes._download_progress("task", stage, start, end)
        report(50, 100)
        assert progress["overall_percent"] == (start + end) // 2
        report(0, None)
        report(25, None)
        assert progress["overall_percent"] == start
        assert progress["stages"][stage]["downloaded_bytes"] == 25
        assert progress["stages"][stage]["total_bytes"] is None
