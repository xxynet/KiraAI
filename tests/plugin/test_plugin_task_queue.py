import asyncio
import json
import sys
import zipfile
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI, HTTPException, UploadFile

import webui.routes.plugins as plugin_routes
from core.plugin import manager as manager_module
from core.plugin import plugin_installer, registry
from webui.models import (
    PluginInstallGithubRequest,
    PluginInstallResult,
    PluginUpdateQueueRequest,
)
from webui.routes.auth import require_auth
from webui.routes.plugins import PluginsRoutes


def result(plugin_id, **values):
    return PluginInstallResult(id=plugin_id, name=plugin_id, version="1.0", author="", description="", enabled=False, **values)


def github(name="new", **values):
    return PluginInstallGithubRequest(repo_url=f"https://github.com/example/{name}", **values)


def updates(*ids):
    return PluginUpdateQueueRequest(items=[{"plugin_id": plugin_id} for plugin_id in ids])


def upload(data=b"archive", name="plugin.zip"):
    return UploadFile(file=BytesIO(data), filename=name)


@pytest.fixture
def routes(tmp_path, monkeypatch):
    info = SimpleNamespace(builtin=False, repo="https://github.com/example/existing", display_name="Existing")
    manager = SimpleNamespace(plugin_dir=tmp_path, get_plugin_info=lambda _: info, get_plugin_module_path=lambda _: tmp_path / "existing")
    routes = PluginsRoutes(FastAPI(), SimpleNamespace(plugin_manager=manager, kira_config={}))
    routes.calls = []

    async def install(payload, manager, on_stage=None):
        routes.calls.append(("install", payload.repo_url))
        on_stage("installing_dependencies")
        return result(payload.repo_url.rsplit("/", 1)[-1])

    async def update(plugin_id, payload, manager, on_stage=None):
        routes.calls.append(("update", plugin_id))
        return result(plugin_id)

    async def install_upload(data, manager, on_stage=None):
        routes.calls.append(("upload", data))
        return result("uploaded")

    monkeypatch.setattr(routes, "_install_from_github_locked", install)
    monkeypatch.setattr(routes, "_update_plugin_locked", update)
    monkeypatch.setattr(routes, "_install_from_upload_locked", install_upload)
    return routes


@pytest.mark.asyncio
@pytest.mark.parametrize("first", ["install", "update", "upload"])
async def test_mixed_tasks_share_fifo_and_only_one_executes(routes, monkeypatch, first):
    started, release = asyncio.Event(), asyncio.Event()
    execute = routes._execute_plugin_task
    active = 0

    async def blocked(task):
        nonlocal active
        active += 1
        assert active == 1
        assert routes._plugin_install_lock.locked()
        if not started.is_set():
            started.set()
            await release.wait()
        try:
            return await execute(task)
        finally:
            active -= 1

    monkeypatch.setattr(routes, "_execute_plugin_task", blocked)
    enqueue = {
        "install": lambda: routes.enqueue_github_install(github()),
        "update": lambda: routes.enqueue_task_updates(updates("existing")),
        "upload": lambda: routes.enqueue_upload_install(upload()),
    }
    order = [first, *(name for name in enqueue if name != first)]
    await enqueue[first]()
    worker = routes._plugin_task_worker
    try:
        await asyncio.wait_for(started.wait(), 2)
        for name in order[1:]:
            await enqueue[name]()
        tasks = await routes.list_plugin_tasks()
        assert [task.status for task in tasks] == ["running", "queued", "queued"]
        assert len(routes.calls) == 0
    finally:
        release.set()
        await asyncio.wait_for(worker, 2)
    assert [call[0] for call in routes.calls] == order
    assert all(task.status == "completed" for task in await routes.list_plugin_tasks())
    assert (await routes.list_plugin_tasks())[-1].plugin_id


@pytest.mark.asyncio
async def test_shared_capacity_deduplication_and_cancel_release_upload(routes, monkeypatch):
    monkeypatch.setattr(plugin_routes, "MAX_PENDING_PLUGIN_TASKS", 3)
    async with routes._plugin_install_lock:
        install = await routes.enqueue_github_install(github(commit_sha="a" * 40))
        duplicate = await routes.enqueue_github_install(github(commit_sha="b" * 40))
        assert duplicate.task_id == install.task_id
        assert duplicate.commit_sha == "a" * 40
        archive = await routes.enqueue_upload_install(upload())
        await routes.enqueue_task_updates(updates("existing"))
        with pytest.raises(HTTPException) as error:
            await routes.enqueue_github_install(github("other"))
        assert error.value.status_code == 409
        assert (await routes.cancel_plugin_task(archive.task_id)).status == "cancelled"
        assert "payload" not in routes._plugin_tasks[archive.task_id]
        await routes.enqueue_github_install(github("other"))
        remaining = await routes.clear_finished_plugin_tasks()
        assert len(remaining) == 3
        assert all(task.status == "queued" for task in remaining)
        worker = routes._plugin_task_worker
    await asyncio.wait_for(worker, 2)
    assert [call[0] for call in routes.calls] == ["install", "update", "install"]


@pytest.mark.asyncio
async def test_cancel_running_install_keeps_queue_alive_and_cleans_directory(tmp_path, monkeypatch):
    started = asyncio.Event()
    install_dir = tmp_path / "new"
    install_dir.mkdir()
    manager = SimpleNamespace(plugin_dir=tmp_path, has_plugin=lambda _: False)
    routes = PluginsRoutes(FastAPI(), SimpleNamespace(plugin_manager=manager, kira_config={}))

    async def download(*args, **kwargs):
        return install_dir

    async def dependencies(*args, **kwargs):
        started.set()
        await asyncio.Event().wait()

    async def later(*args, **kwargs):
        return result("later")

    monkeypatch.setattr(plugin_routes, "install_from_github", download)
    monkeypatch.setattr(plugin_routes, "install_requirements", dependencies)
    task = await routes.enqueue_github_install(github())
    worker = routes._plugin_task_worker
    await asyncio.wait_for(started.wait(), 2)
    await routes.cancel_plugin_task(task.task_id)
    await routes.cancel_plugin_task(task.task_id)
    monkeypatch.setattr(routes, "_install_from_upload_locked", later)
    await routes.enqueue_upload_install(upload())
    await asyncio.wait_for(worker, 2)
    assert not install_dir.exists()
    assert [task.status for task in await routes.list_plugin_tasks()] == ["cancelled", "completed"]


@pytest.mark.asyncio
async def test_loading_install_cannot_be_cancelled(routes, monkeypatch):
    started, release = asyncio.Event(), asyncio.Event()

    async def load(*args, on_stage=None, **kwargs):
        on_stage("loading")
        started.set()
        await release.wait()
        return result("new")

    monkeypatch.setattr(routes, "_install_from_github_locked", load)
    task = await routes.enqueue_github_install(github())
    worker = routes._plugin_task_worker
    try:
        await asyncio.wait_for(started.wait(), 2)
        with pytest.raises(HTTPException) as error:
            await routes.cancel_plugin_task(task.task_id)
        assert error.value.status_code == 409
    finally:
        release.set()
        await asyncio.wait_for(worker, 2)


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["exception", "initialization"])
async def test_install_failure_continues_queue_and_retry_keeps_commit(routes, monkeypatch, failure):
    install = routes._install_from_github_locked
    attempts = []

    async def fail_once(payload, manager, on_stage=None):
        attempts.append(payload)
        if len(attempts) == 1:
            if failure == "exception":
                raise HTTPException(422, "Download failed")
            return result("new", error="Initialization failed", status="error")
        return await install(payload, manager, on_stage)

    monkeypatch.setattr(routes, "_install_from_github_locked", fail_once)
    first = await routes.enqueue_github_install(github(commit_sha="a" * 40, gh_proxy="auto"))
    await routes.enqueue_upload_install(upload())
    await routes.enqueue_task_updates(updates("existing"))
    await asyncio.wait_for(routes._plugin_task_worker, 2)
    tasks = await routes.list_plugin_tasks()
    assert [task.status for task in tasks] == ["failed", "completed", "completed"]
    retried = await routes.retry_plugin_task(first.task_id)
    assert retried.task_id != first.task_id
    await asyncio.wait_for(routes._plugin_task_worker, 2)
    assert (await routes.list_plugin_tasks())[-1].status == "completed"
    assert attempts[1].commit_sha == "a" * 40
    assert attempts[1].gh_proxy == "auto"
    assert tasks[2].plugin_id == "existing"


@pytest.mark.asyncio
async def test_upload_byte_budget_and_retry_requires_file(routes, monkeypatch):
    monkeypatch.setattr(plugin_routes, "MAX_PLUGIN_ARCHIVE_BYTES", 4)
    async with routes._plugin_install_lock:
        first = await routes.enqueue_upload_install(upload(b"1234"))
        await routes.enqueue_upload_install(upload(b"5678"))
        with pytest.raises(HTTPException) as error:
            await routes.enqueue_upload_install(upload(b"9"))
        assert error.value.status_code == 409
        with pytest.raises(HTTPException) as error:
            await routes.enqueue_upload_install(upload(b"12345"))
        assert error.value.status_code == 413
        await routes.cancel_plugin_task(first.task_id)
        with pytest.raises(HTTPException) as error:
            await routes.retry_plugin_task(first.task_id)
        assert error.value.status_code == 409
        await routes.enqueue_upload_install(upload(b"9"))
        worker = routes._plugin_task_worker
    await asyncio.wait_for(worker, 2)
    assert all("payload" not in task for task in routes._plugin_tasks.values())


@pytest.mark.asyncio
async def test_unified_api_auth_restore_cancel_retry_and_private_fields(routes):
    routes.register()
    transport = httpx.ASGITransport(app=routes.app)
    async with routes._plugin_install_lock:
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            requests = [
                ("GET", "/api/plugins/tasks", {}), ("DELETE", "/api/plugins/tasks", {}),
                ("POST", "/api/plugins/tasks/install/github", {"json": github().model_dump()}),
                ("POST", "/api/plugins/tasks/install/upload", {"files": {"file": ("p.zip", b"data")}}),
                ("POST", "/api/plugins/tasks/updates", {"json": updates("existing").model_dump()}),
                ("POST", "/api/plugins/tasks/missing/cancel", {}),
                ("POST", "/api/plugins/tasks/missing/retry", {}),
            ]
            for method, path, kwargs in requests:
                assert (await client.request(method, path, **kwargs)).status_code == 401
            routes.app.dependency_overrides[require_auth] = lambda: "test-user"
            installed = await client.post("/api/plugins/tasks/install/github", json=github(commit_sha="A" * 40).model_dump())
            assert installed.status_code == 200
            task = installed.json()
            assert task["operation"] == "install" and task["status"] == "queued"
            assert task["commit_sha"] == "a" * 40
            assert not {"payload", "done", "task", "result"}.intersection(task)
            updated = await client.post("/api/plugins/tasks/updates", json=updates("existing").model_dump())
            archive = await client.post("/api/plugins/tasks/install/upload", files={"file": ("p.zip", b"data")})
            assert archive.status_code == 200
            restored = (await client.get("/api/plugins/tasks")).json()
            assert [item["operation"] for item in restored] == ["install", "update", "install"]
            assert restored[1]["task_id"] == updated.json()[0]["task_id"]
            assert (await client.post(f"/api/plugins/tasks/{task['task_id']}/cancel")).json()["status"] == "cancelled"
            retry = await client.post(f"/api/plugins/tasks/{task['task_id']}/retry")
            assert retry.status_code == 200 and retry.json()["task_id"] != task["task_id"]
            remaining = (await client.delete("/api/plugins/tasks")).json()
            assert len(remaining) == 3
            worker = routes._plugin_task_worker
    await asyncio.wait_for(worker, 2)
    assert [call[0] for call in routes.calls] == ["update", "upload", "install"]


@pytest.mark.asyncio
async def test_install_display_name_is_available_while_queued_running_and_retrying(routes, monkeypatch):
    started, release = asyncio.Event(), asyncio.Event()

    async def fail_download(*args, **kwargs):
        started.set()
        await release.wait()
        raise HTTPException(422, "Download failed")

    monkeypatch.setattr(routes, "_install_from_github_locked", fail_download)
    created = await routes.enqueue_github_install(github(display_name=" Astrbook "))
    assert created.status == "queued" and created.name == "Astrbook"
    worker = routes._plugin_task_worker
    try:
        await asyncio.wait_for(started.wait(), 2)
        restored = (await routes.list_plugin_tasks())[0]
        assert restored.status == "running" and restored.name == "Astrbook"
        assert restored.plugin_id is None
    finally:
        release.set()
        await asyncio.wait_for(worker, 2)
    retried = await routes.retry_plugin_task(created.task_id)
    assert retried.task_id != created.task_id and retried.name == "Astrbook"
    await asyncio.wait_for(routes._plugin_task_worker, 2)


@pytest.mark.asyncio
async def test_duplicate_install_can_supply_missing_name_without_changing_commit(routes):
    async with routes._plugin_install_lock:
        first = await routes.enqueue_github_install(github(commit_sha="a" * 40))
        named = await routes.enqueue_github_install(github(display_name="Astrbook", commit_sha="b" * 40))
        assert named.task_id == first.task_id and named.name == "Astrbook"
        assert named.commit_sha == "a" * 40
        await routes.cancel_plugin_task(first.task_id)
        retried = await routes.retry_plugin_task(first.task_id)
        assert retried.name == "Astrbook" and retried.commit_sha == "a" * 40
        worker = routes._plugin_task_worker
    await asyncio.wait_for(worker, 2)


@pytest.mark.asyncio
async def test_install_name_api_restores_hint_and_records_final_manifest_name(routes, monkeypatch):
    async def install(*args, **kwargs):
        installed = result("astrbook")
        installed.name = "Astrbook"
        return installed

    monkeypatch.setattr(routes, "_install_from_github_locked", install)
    routes.register()
    routes.app.dependency_overrides[require_auth] = lambda: "test-user"
    transport = httpx.ASGITransport(app=routes.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        async with routes._plugin_install_lock:
            response = await client.post("/api/plugins/tasks/install/github", json=github(display_name="Astrbook").model_dump())
            assert response.status_code == 200 and response.json()["name"] == "Astrbook"
            restored = await client.get("/api/plugins/tasks")
            assert restored.json()[0]["name"] == "Astrbook"
            invalid = await client.post("/api/plugins/tasks/install/github", json=github().model_dump() | {"display_name": "x" * 201})
            assert invalid.status_code == 422
            worker = routes._plugin_task_worker
        await asyncio.wait_for(worker, 2)
        completed = (await client.get("/api/plugins/tasks")).json()[0]
        assert completed["name"] == "Astrbook" and completed["plugin_id"] == "astrbook"


def versioned_archive(required, content="new"):
    stream = BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        archive.writestr("manifest.json", json.dumps({"plugin_id": "existing", "core_version": required}))
        archive.writestr("main.py", content)
    return stream.getvalue()


@pytest.fixture
def offline_github_sources(monkeypatch):
    async def rank_sources(url, **kwargs):
        return [url]

    monkeypatch.setattr(plugin_installer, "pick_fastest_source", rank_sources)


@pytest.mark.usefixtures("offline_github_sources")
@pytest.mark.asyncio
@pytest.mark.parametrize("source", ["upload", "github", "update"])
@pytest.mark.parametrize("approve", [False, True])
async def test_plugin_version_confirmation(tmp_path, monkeypatch, source, approve):
    monkeypatch.setattr(plugin_installer, "get_data_path", lambda: tmp_path)
    archive = versioned_archive(">=9999")
    root = tmp_path / "plugins"
    target = root / "existing"
    if source == "update":
        target.mkdir(parents=True)
        (target / "main.py").write_text("old")
    calls = []
    downloads = []

    async def download(url, path, **kwargs):
        downloads.append(Path(path))
        Path(path).write_bytes(archive)

    async def requirements(path, **kwargs):
        calls.append("dependencies")
        return []

    async def prepare(plugin_id):
        calls.append("reload")

    async def load(path):
        assert {item.name for item in path.iterdir()} == {"manifest.json", "main.py"}
        calls.append("load")
        return "existing"

    info = SimpleNamespace(builtin=False, repo="https://github.com/example/existing", display_name="Existing")
    manager = SimpleNamespace(plugin_dir=root, has_plugin=lambda _: False, get_plugin_info=lambda _: info,
                              get_plugin_module_path=lambda _: target, prepare_plugin_reload=prepare, load_plugin_from_dir=load)
    routes = PluginsRoutes(FastAPI(), SimpleNamespace(plugin_manager=manager, kira_config={}))
    monkeypatch.setattr(plugin_installer, "download_file", download)
    monkeypatch.setattr(plugin_routes, "install_requirements", requirements)
    monkeypatch.setattr(routes, "_build_install_result", lambda *args: result("existing"))
    if source == "upload":
        await routes.enqueue_upload_install(upload(archive))
    elif source == "github":
        await routes.enqueue_github_install(github())
    else:
        await routes.enqueue_task_updates(updates("existing"))
    await asyncio.wait_for(routes._plugin_task_worker, 2)
    warning, = await routes.clear_finished_plugin_tasks()
    assert warning.stage == "awaiting_confirmation"
    assert warning.required_core_version == ">=9999"
    assert warning.current_core_version == plugin_installer.VERSION
    assert warning.confirmation_id
    if source == "upload":
        assert not list((tmp_path / "temp").glob("upload_*.zip"))
    else:
        assert len(downloads) == 1 and downloads[0].read_bytes() == archive
    assert not calls
    if source == "update":
        assert (target / "main.py").read_text() == "old"
    else:
        assert not target.exists()
    with pytest.raises(HTTPException) as stale:
        await routes.confirm_plugin_task(warning.task_id, "wrong")
    assert stale.value.status_code == 409
    if approve:
        await routes.confirm_plugin_task(warning.task_id, warning.confirmation_id)
        await asyncio.wait_for(routes._plugin_task_worker, 2)
        assert (await routes.list_plugin_tasks())[0].status == "completed"
        assert (target / "main.py").read_text() == "new"
        assert calls == (["dependencies", "reload", "load"] if source == "update" else ["dependencies", "load"])
    else:
        assert (await routes.cancel_plugin_task(warning.task_id)).status == "cancelled"
        assert not calls
    with pytest.raises(HTTPException):
        await routes.confirm_plugin_task(warning.task_id, warning.confirmation_id)
    if source == "upload":
        assert "payload" not in routes._plugin_tasks[warning.task_id]
    else:
        assert len(downloads) == 1 and not downloads[0].exists()


@pytest.mark.usefixtures("offline_github_sources")
@pytest.mark.asyncio
async def test_cached_update_removed_if_target_disappears(tmp_path, monkeypatch):
    monkeypatch.setattr(plugin_installer, "get_data_path", lambda: tmp_path)
    downloads = []

    async def download(url, path, **kwargs):
        downloads.append(Path(path))
        Path(path).write_bytes(versioned_archive(">=9999"))

    monkeypatch.setattr(plugin_installer, "download_file", download)
    info = SimpleNamespace(builtin=False, repo="https://github.com/example/existing", display_name="Existing")
    manager = SimpleNamespace(plugin_dir=tmp_path, get_plugin_info=lambda _: info, get_plugin_module_path=lambda _: tmp_path / "existing")
    routes = PluginsRoutes(FastAPI(), SimpleNamespace(plugin_manager=manager, kira_config={}))
    await routes.enqueue_task_updates(updates("existing"))
    await asyncio.wait_for(routes._plugin_task_worker, 2)
    warning, = await routes.list_plugin_tasks()
    assert downloads[0].exists()
    manager.get_plugin_info = lambda _: None
    await routes.confirm_plugin_task(warning.task_id, warning.confirmation_id)
    await asyncio.wait_for(routes._plugin_task_worker, 2)
    assert (await routes.list_plugin_tasks())[0].status == "failed"
    assert len(downloads) == 1 and not downloads[0].exists()


def test_cleanup_removes_only_plugin_downloads(tmp_path, monkeypatch):
    monkeypatch.setattr(plugin_installer, "get_data_path", lambda: tmp_path)
    archive = tmp_path / ".plugin-downloads" / "stale.zip"
    archive.parent.mkdir()
    archive.touch()
    other = tmp_path / "other.zip"
    other.touch()
    plugin_installer.cleanup_plugin_downloads()
    assert not archive.exists()
    assert other.exists()


@pytest.mark.asyncio
async def test_version_warning_does_not_block_batch(routes, monkeypatch):
    async def update(plugin_id, payload, manager, on_stage=None):
        if plugin_id == "a":
            raise plugin_installer.PluginVersionMismatch(">9999", "mismatch")
        return result(plugin_id)

    monkeypatch.setattr(routes, "_update_plugin_locked", update)
    await routes.enqueue_task_updates(updates("a", "b"))
    await asyncio.wait_for(routes._plugin_task_worker, 2)
    first, second = await routes.list_plugin_tasks()
    assert first.stage == "awaiting_confirmation"
    assert second.status == "completed"


@pytest.mark.asyncio
async def test_confirmation_applies_to_same_core_requirement(tmp_path, monkeypatch):
    monkeypatch.setattr(plugin_installer, "get_data_path", lambda: tmp_path)
    root = tmp_path / "plugins"
    with pytest.raises(plugin_installer.PluginVersionMismatch) as warning:
        await plugin_installer.install_from_zip(versioned_archive(">=9999"), root)
    with pytest.raises(plugin_installer.PluginVersionMismatch):
        await plugin_installer.install_from_zip(
            versioned_archive(">=9998"), root, approved_core_version=warning.value.required
        )
    assert not root.exists()
    path = await plugin_installer.install_from_zip(
        versioned_archive(">=9999", "changed"), root, approved_core_version=warning.value.required
    )
    assert (path / "main.py").read_text() == "changed"


def test_incompatible_plugin_load_only_warns(tmp_path, monkeypatch):
    for field in ("_plugin_module_dirs", "_plugin_module_paths", "_plugin_manifests",
                  "_plugin_infos", "_plugin_load_errors"):
        monkeypatch.setattr(registry, field, {})
    warnings = []
    monkeypatch.setattr(manager_module.logger, "warning", warnings.append)
    (tmp_path / "manifest.json").write_text(
        json.dumps({"plugin_id": "existing", "core_version": ">=9999"}), encoding="utf-8"
    )
    manager = manager_module.PluginManager()
    assert manager._load_plugin_meta(tmp_path, "existing") == "existing"
    assert "existing" not in registry._plugin_load_errors
    assert any("existing" in msg and ">=9999" in msg for msg in warnings)


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["__init__", "initialize"])
async def test_initialization_failure_marks_plugin_and_install_task_failed(tmp_path, monkeypatch, method):
    for field in ("_plugin_module_dirs", "_plugin_module_paths", "_plugin_manifests",
                  "_plugin_infos", "_plugin_load_errors", "_plugin_components",
                  "_plugin_classes", "_module_to_plugin", "_plugin_schemas"):
        monkeypatch.setattr(registry, field, {})
    for name in ("plugins", "plugins.existing", "plugins.existing.main"):
        monkeypatch.setitem(sys.modules, name, None)
        sys.modules.pop(name)
    monkeypatch.setattr(plugin_installer, "get_data_path", lambda: tmp_path)
    monkeypatch.setattr(manager_module, "PLUGIN_CONFIG_DIR", tmp_path / "config")
    manager = manager_module.PluginManager()
    manager.plugin_dir = tmp_path / "plugins"
    routes = PluginsRoutes(FastAPI(), SimpleNamespace(plugin_manager=manager, kira_config={}))
    source = f'''
from core.plugin.base import BasePlugin

class Example(BasePlugin):
    fail = True

    def __init__(self, ctx, cfg):
        if self.fail and "{method}" == "__init__":
            raise RuntimeError("constructor failed")

    async def initialize(self):
        if self.fail:
            raise RuntimeError("initialize failed")

    async def terminate(self):
        pass
'''
    await routes.enqueue_upload_install(upload(versioned_archive(">=0", source)))
    await asyncio.wait_for(routes._plugin_task_worker, 2)
    task, = await routes.list_plugin_tasks()
    info = manager.get_plugin_info("existing")
    assert info.status == "error"
    assert task.status == "failed" and task.error == info.error
    expected = "constructor failed" if method == "__init__" else "initialize failed"
    assert expected in task.error
    assert "existing" not in manager.plugin_instances
    registry._plugin_classes["existing"].fail = False
    await manager.init_plugin("existing")
    assert info.status == "ready" and info.error is None
    await manager.terminate("existing")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("network", "override", "expected"),
    [
        ({}, {}, "auto"),
        ({"github_mirror": "none"}, {}, None),
        ({"github_mirror": "https://gh-proxy.org/"}, {}, "https://gh-proxy.org/"),
        ({"github_mirror": "auto"}, {"gh_proxy": None}, None),
        ({"github_mirror": "none"}, {"gh_proxy": "auto"}, "auto"),
    ],
)
async def test_github_mirror_at_enqueue(routes, network, override, expected):
    routes.lifecycle.kira_config["network"] = network
    install = await routes.enqueue_github_install(github(**override))
    updates_request = PluginUpdateQueueRequest(
        items=[{"plugin_id": name, **override} for name in ("a", "b")]
    )
    batch = await routes.enqueue_task_updates(updates_request)
    routes.lifecycle.kira_config["network"] = {"github_mirror": "none"}
    for task in [install, *batch]:
        assert routes._plugin_tasks[task.task_id]["github_mirror"] == expected
    await asyncio.wait_for(routes._plugin_task_worker, 2)


@pytest.mark.asyncio
@pytest.mark.parametrize("override", [{}, {"gh_proxy": None}, {"gh_proxy": "auto"}])
async def test_retry_refreshes_only_inherited_mirrors(routes, monkeypatch, override):
    attempts = []

    async def fail_download(*args, **kwargs):
        attempts.append(args[-2].gh_proxy)
        raise HTTPException(422, "Download failed")

    monkeypatch.setattr(routes, "_install_from_github_locked", fail_download)
    monkeypatch.setattr(routes, "_update_plugin_locked", fail_download)
    network = {"github_mirror": "https://a.example/"}
    routes.lifecycle.kira_config["network"] = network
    install = await routes.enqueue_github_install(github(**override))
    (update,) = await routes.enqueue_task_updates(
        PluginUpdateQueueRequest(items=[{"plugin_id": "existing", **override}])
    )
    network["github_mirror"] = "https://b.example/"
    await asyncio.wait_for(routes._plugin_task_worker, 2)
    await routes.retry_plugin_task(install.task_id)
    await routes.retry_plugin_task(update.task_id)
    await asyncio.wait_for(routes._plugin_task_worker, 2)
    assert attempts == [
        override.get("gh_proxy", mirror)
        for mirror in ("https://a.example/", "https://b.example/")
        for _ in range(2)
    ]
