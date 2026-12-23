import asyncio
import io
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path
from types import SimpleNamespace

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

    async def download_webui(_tag: str) -> bytes:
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


def test_run_update_passes_max_update_source_bytes_to_download_asset(tmp_path: Path, monkeypatch) -> None:
    assert releases.MAX_UPDATE_SOURCE_BYTES == 200 * 1024 * 1024

    captured_calls: list[tuple[str, int | None]] = []

    async def download_webui(_tag: str) -> bytes:
        return b"webui archive"

    async def fake_pick_fastest_source(direct_url: str) -> list[str]:
        return [f"https://ghproxy.example/{direct_url}", direct_url]

    async def fake_download_asset(url: str, proxy: str | None = None, max_bytes: int | None = None) -> bytes:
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
