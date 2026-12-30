import asyncio
import shlex
import sys
from concurrent.futures import ThreadPoolExecutor
from time import monotonic
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import psutil
import pytest
from PIL import Image as PILImage

from core.agent.subagent_event import SubAgentEvent
from core.agent.tool import ToolResult
from core.chat.session import Session
from core.image_desc_cache import ImageDescCache
from core.plugin.builtin_plugins.agent import main as agent_main
from core.plugin.builtin_plugins.agent.main import AgentPlugin, BackgroundExecTask
from core.utils import image_compression, media_refs
from tests.im_workflow_helpers import make_session_manager


@pytest.fixture(autouse=True)
def isolated_plugin_data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(agent_main, "get_data_path", lambda: tmp_path / "data")


class FakeBackgroundProcess:
    def __init__(self, stdout: str = "", stderr: str = "", delay: float = 0):
        self.stdout = asyncio.StreamReader()
        self.stderr = asyncio.StreamReader()
        self.stdout.feed_data(stdout.encode())
        self.stdout.feed_eof()
        self.stderr.feed_data(stderr.encode())
        self.stderr.feed_eof()
        self.delay = delay
        self.pid = 12345
        self.returncode = None
        self._stopped = asyncio.Event()

    async def wait(self):
        if self.returncode is None and self.delay:
            try:
                await asyncio.wait_for(self._stopped.wait(), timeout=self.delay)
            except asyncio.TimeoutError:
                self.returncode = 0
        elif self.returncode is None:
            self.returncode = 0
        return self.returncode

    def terminate(self):
        self.returncode = -15
        self._stopped.set()

    def kill(self):
        self.terminate()


class ResistantProcess:
    """Fake process that stays alive until it is explicitly killed or exits.

    Unlike ``FakeBackgroundProcess``, ``kill()`` is distinguishable from a
    spontaneous exit, so a test can tell whether the code had to force it.
    """

    def __init__(self):
        self.pid = 12345
        self.returncode = None
        self._finished = asyncio.Event()
        self.killed = False
        self.wait_count = 0

    async def wait(self):
        self.wait_count += 1
        await self._finished.wait()
        return self.returncode

    def kill(self):
        self.killed = True
        self.returncode = -9
        self._finished.set()

    def exit(self, returncode: int = 0):
        """Simulate the process exiting on its own, e.g. after a working taskkill."""
        self.returncode = returncode
        self._finished.set()


class FakeKillerProcess:
    def __init__(self, returncode: int):
        self.returncode = returncode

    async def wait(self):
        return self.returncode


@pytest.fixture
def agent_plugin():
    plugin = AgentPlugin.__new__(AgentPlugin)
    plugin.ctx = SimpleNamespace(skills_mgr=SimpleNamespace(skills_info=[]))
    plugin.full_access_sessions = []
    plugin._file_access = {"session_list": ["test:dm:1"]}
    plugin.exec_permission_mode = "allow_list"
    plugin.exec_sessions = ["test:dm:1"]
    plugin.exec_command_deny_list = []
    plugin._exec_timeout = 30
    plugin._background_exec_timeout = 30
    plugin._background_exec_wait_seconds = 2
    plugin._background_exec_tasks = {}
    plugin._background_notice_tasks = set()
    return plugin


def make_media_ctx(mode="vlm_description", enabled=True, stt_enabled=True, compression=None, db=None):
    """Build a minimal plugin ctx for image/audio read tests.

    Compression defaults to disabled so tests opt in explicitly; the db mock
    backs the shared VLM description cache used by read_file.
    """
    db = db or SimpleNamespace(
        get_image_desc_cache=AsyncMock(return_value=None),
        add_image_desc_cache=AsyncMock(),
        update_image_desc_cache=AsyncMock(),
    )
    config_values = {
        "bot_config.image_compression": compression or {"enabled": False},
    }
    return SimpleNamespace(
        skills_mgr=SimpleNamespace(skills_info=[]),
        get_session_capabilities=AsyncMock(
            return_value={
                "image_recognition": {"mode": mode, "enabled": enabled},
                "stt": {"enabled": stt_enabled},
            }
        ),
        config=SimpleNamespace(
            get_config=lambda key, default=None: config_values.get(key, default)
        ),
        provider_mgr=SimpleNamespace(
            get_default_vlm=Mock(return_value=object()),
            get_default_stt=Mock(return_value=object()),
        ),
        get_lang=Mock(return_value="en"),
        db=db,
        image_desc_cache=ImageDescCache(db),
    )


@pytest.mark.anyio
async def test_initialize_loads_exec_timeouts():
    plugin = AgentPlugin(
        Mock(),
        {
            "exec_access": {
                "timeout": 10,
                "background_timeout": 60,
                "background_wait_seconds": 3,
            },
        },
    )

    await plugin.initialize()

    assert plugin._exec_timeout == 10
    assert plugin._background_exec_timeout == 60
    assert plugin._background_exec_wait_seconds == 3


@pytest.mark.anyio
async def test_initialize_loads_sectioned_permissions_and_paths():
    plugin = AgentPlugin(
        Mock(),
        {
            "file_access": {
                "permission_mode": "deny_list",
                "session_list": ["dc:dm:1"],
                "full_access_sessions": ["dc:dm:9", 42, None, True, "  "],
                "extra_read_paths": ["E:/read"],
                "extra_write_paths": ["E:/write"],
            },
            "exec_access": {
                "permission_mode": "DENY_LIST",
                "session_list": ["tg:dm:2"],
                "command_deny_list": ["rm -rf"],
            },
        },
    )

    await plugin.initialize()

    assert plugin.full_access_sessions == ["dc:dm:9", "42"]
    assert plugin.exec_permission_mode == "deny_list"
    assert plugin.exec_sessions == ["tg:dm:2"]
    assert plugin.exec_command_deny_list == ["rm -rf"]
    assert "E:/read" not in plugin.allowed_read_paths
    assert "E:/write" not in plugin.allowed_write_paths
    assert "E:/write" not in plugin.allowed_read_paths
    assert "data/files" in plugin.allowed_read_paths


@pytest.mark.anyio
async def test_initialize_falls_back_to_allow_list_for_an_unknown_mode():
    plugin = AgentPlugin(Mock(), {"exec_access": {"permission_mode": "nonsense"}})

    await plugin.initialize()

    assert plugin.exec_permission_mode == "allow_list"


@pytest.mark.anyio
async def test_initialize_ignores_malformed_sections_and_session_entries():
    plugin = AgentPlugin(
        Mock(),
        {
            "file_access": ["not", "a", "section"],
            "exec_access": {
                "session_list": ["dc:dm:1", 42, None, "  ", True],
            },
        },
    )

    await plugin.initialize()

    assert plugin.full_access_sessions == []
    assert plugin.exec_permission_mode == "allow_list"
    assert plugin.exec_sessions == ["dc:dm:1", "42"]
    assert plugin._exec_timeout == 30


def test_full_file_access_grants_only_listed_sessions(agent_plugin):
    agent_plugin.full_access_sessions = ["dc:dm:1"]
    assert agent_plugin._has_full_file_access("dc:dm:1") is True
    assert agent_plugin._has_full_file_access("dc:dm:2") is False
    assert agent_plugin._is_file_session_allowed("dc:dm:2") is True


def test_session_permission_allow_list_grants_nobody_without_sessions(agent_plugin):
    agent_plugin.exec_permission_mode = "allow_list"
    agent_plugin.exec_sessions = []

    assert agent_plugin._is_exec_session_allowed("dc:dm:1") is False


def test_session_permission_deny_list_grants_everybody_without_sessions(agent_plugin):
    agent_plugin.exec_permission_mode = "deny_list"
    agent_plugin.exec_sessions = []

    assert agent_plugin._is_exec_session_allowed("dc:dm:1") is True


def test_file_and_exec_permissions_are_independent(agent_plugin):
    agent_plugin.full_access_sessions = ["dc:dm:1"]
    agent_plugin.exec_permission_mode = "allow_list"
    agent_plugin.exec_sessions = ["tg:dm:2"]

    assert agent_plugin._has_full_file_access("dc:dm:1") is True
    assert agent_plugin._is_exec_session_allowed("dc:dm:1") is False
    assert agent_plugin._has_full_file_access("tg:dm:2") is False
    assert agent_plugin._is_exec_session_allowed("tg:dm:2") is True


@pytest.mark.anyio
async def test_ordinary_sessions_can_read_shared_paths(
    agent_plugin, tmp_path, monkeypatch
):
    monkeypatch.setattr(agent_main, "restricted_paths", [])
    agent_plugin.allowed_read_paths = (str(tmp_path),)
    target = tmp_path / "note.txt"
    target.write_text("hello", encoding="utf-8")
    assert await agent_plugin.read_file(SimpleNamespace(sid="test:dm:1"), str(target)) == "hello"
    assert await agent_plugin.read_file(SimpleNamespace(sid="test:dm:9"), str(target)) == "hello"


@pytest.mark.anyio
async def test_exec_is_denied_by_deny_list_session_permission(agent_plugin):
    agent_plugin.exec_permission_mode = "deny_list"
    agent_plugin.exec_sessions = ["test:dm:1"]

    result = await agent_plugin.exec(SimpleNamespace(sid="test:dm:1"), "echo test")

    assert result == "Permission denied: current session not allowed to execute shell commands"


@pytest.mark.anyio
@pytest.mark.parametrize("enabled, expected", [
    (["exec"], {"exec", "manage_background_exec"}),
    (["read_file", "manage_background_exec"], {"read_file"}),
    ([], set()),
    (None, {"read_file", "write_file", "edit_file", "list_files", "grep", "search_files", "exec", "manage_background_exec"}),
])
async def test_register_enabled_tools(enabled, expected):
    ctx = Mock()
    plugin = AgentPlugin(ctx, {} if enabled is None else {"tools": {"enabled_tools": enabled}})
    await plugin.initialize()
    tools = [call.args[0] for call in ctx.register_tool.call_args_list]
    assert {tool.name for tool in tools} == expected
    assert len(tools) == len(expected)
    for tool in tools:
        assert tool.get_schema()["name"] == tool.name
        assert tool.ctx is ctx
        event = SimpleNamespace(sid="test:dm:1")
        handler = AsyncMock(return_value="ok")
        setattr(plugin, tool.name, handler)
        assert await tool.execute(event, value=1) == "ok"
        handler.assert_awaited_once_with(event, value=1)


@pytest.mark.anyio
async def test_exec_uses_resolved_work_dir(agent_plugin, tmp_path):
    event = SimpleNamespace(sid="test:dm:1")
    result = await agent_plugin.exec(event, 'python -B -c "import os; print(os.getcwd())"', str(tmp_path))

    assert result == f"Shell command output:\n{tmp_path.resolve()}\n"


@pytest.mark.anyio
async def test_exec_rejects_missing_work_dir(agent_plugin, tmp_path):
    event = SimpleNamespace(sid="test:dm:1")
    missing_dir = tmp_path / "missing"

    with patch.object(agent_plugin, "_run_shell_command") as run:
        result = await agent_plugin.exec(event, "echo test", str(missing_dir))

    assert result == f"Working directory not found: {missing_dir}"
    run.assert_not_called()


@pytest.mark.anyio
@pytest.mark.skipif(sys.platform != "win32", reason="Requires Windows Job Objects")
@pytest.mark.parametrize("parent_exits", [False, True])
async def test_foreground_exec_timeout_kills_windows_descendants(agent_plugin, tmp_path, parent_exits):
    event = SimpleNamespace(sid="test:dm:1")
    agent_plugin._exec_timeout = 3
    asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(max_workers=1))
    pid_file = tmp_path / "child.pid"
    script = tmp_path / "launch.py"
    script.write_text(
        "import subprocess, sys\n"
        "from pathlib import Path\n"
        "child = subprocess.Popen([sys._base_executable, '-B', '-c', 'import time; time.sleep(12)'])\n"
        "Path('child.pid').write_text(str(child.pid), encoding='ascii')\n"
        "if sys.argv[1] == 'wait':\n"
        "    child.wait()\n",
        encoding="utf-8",
    )
    started = monotonic()
    mode = "exit" if parent_exits else "wait"
    task = asyncio.create_task(agent_plugin.exec(event, f"python -B launch.py {mode}", str(tmp_path)))
    child = None
    try:
        while not pid_file.exists() or not pid_file.stat().st_size:
            assert not task.done(), task.result()
            await asyncio.sleep(0.02)
        child = psutil.Process(int(pid_file.read_text(encoding="ascii")))
        assert await asyncio.wait_for(asyncio.to_thread(lambda: 42), timeout=1) == 42
        result = await asyncio.wait_for(asyncio.shield(task), timeout=4)
        assert result.startswith("Shell command timed out after 3 seconds:")
        assert monotonic() - started < 5
        await asyncio.to_thread(child.wait, timeout=1)
    finally:
        if child is not None and child.is_running():
            child.kill()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.anyio
@pytest.mark.skipif(sys.platform == "win32", reason="Requires POSIX process groups")
@pytest.mark.parametrize("parent_exits", [False, True])
async def test_foreground_exec_timeout_kills_posix_descendants(agent_plugin, tmp_path, parent_exits):
    event = SimpleNamespace(sid="test:dm:1")
    agent_plugin._exec_timeout = 1
    pid_file = tmp_path / "child.pid"
    command = "sleep 12 & echo $! > child.pid" + ("" if parent_exits else "; wait")
    started = monotonic()
    task = asyncio.create_task(agent_plugin.exec(event, command, str(tmp_path)))
    child = None
    try:
        while not pid_file.exists() or not pid_file.stat().st_size:
            assert not task.done(), task.result()
            await asyncio.sleep(0.02)
        child = psutil.Process(int(pid_file.read_text(encoding="ascii")))
        result = await asyncio.wait_for(asyncio.shield(task), timeout=4)
        assert result.startswith("Shell command timed out after 1 seconds:")
        assert monotonic() - started < 5
        await asyncio.to_thread(child.wait, timeout=1)
    finally:
        if child is not None and child.is_running():
            child.kill()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.anyio
@pytest.mark.skipif(sys.platform == "win32", reason="Requires POSIX sessions")
async def test_foreground_exec_timeout_with_detached_pipe_holder(agent_plugin, tmp_path):
    event = SimpleNamespace(sid="test:dm:1")
    agent_plugin._exec_timeout = 1
    pid_file = tmp_path / "detached.pid"
    script = (
        "import os, pathlib, time; os.setsid(); "
        "pathlib.Path('detached.pid').write_text(str(os.getpid())); time.sleep(12)"
    )
    command = shlex.join([sys.executable, "-c", script]) + " & wait"
    try:
        result = await asyncio.wait_for(agent_plugin.exec(event, command, str(tmp_path)), timeout=5)
        assert result.startswith("Shell command timed out after 1 seconds:")
        assert pid_file.exists()
    finally:
        if pid_file.exists():
            child = psutil.Process(int(pid_file.read_text(encoding="ascii")))
            if child.is_running():
                child.kill()


@pytest.mark.anyio
@pytest.mark.skipif(sys.platform == "win32", reason="Requires POSIX shell semantics")
async def test_foreground_exec_returns_output_and_exit_status(agent_plugin, tmp_path):
    event = SimpleNamespace(sid="test:dm:1")

    ok = await agent_plugin.exec(event, "echo out; echo err >&2", str(tmp_path))
    failed = await agent_plugin.exec(event, "echo oops; exit 3", str(tmp_path))

    assert ok == "Shell command output:\nout\nerr\n"
    assert failed == "Shell command failed (exit 3):\noops\n"


@pytest.mark.anyio
async def test_exec_background_returns_immediate_result_when_command_finishes_quickly(agent_plugin):
    event = SimpleNamespace(sid="test:dm:1")
    agent_plugin._background_exec_timeout = 45
    process = FakeBackgroundProcess(stdout="ok")

    with patch(
        "core.plugin.builtin_plugins.agent.main.asyncio.create_subprocess_shell",
        new=AsyncMock(return_value=process),
    ):
        result = await agent_plugin.exec(event, "echo test", background=True)

    assert result == "Shell command output:\nok"
    assert agent_plugin._background_exec_tasks == {}


@pytest.mark.anyio
async def test_exec_background_publishes_result_after_wait_timeout(agent_plugin):
    event = SimpleNamespace(sid="test:dm:1")
    agent_plugin.ctx = SimpleNamespace(publish_notice=AsyncMock())
    agent_plugin._background_exec_wait_seconds = 0.01
    process = FakeBackgroundProcess(stdout="finished", delay=0.05)

    with patch(
        "core.plugin.builtin_plugins.agent.main.asyncio.create_subprocess_shell",
        new=AsyncMock(return_value=process),
    ):
        result = await agent_plugin.exec(event, "echo test", background=True)

    assert "Shell command is running in the background (task_id: exec-" in result
    for _ in range(10):
        if agent_plugin.ctx.publish_notice.await_count:
            break
        await asyncio.sleep(0.02)

    agent_plugin.ctx.publish_notice.assert_awaited_once()
    args = agent_plugin.ctx.publish_notice.await_args
    assert args.args[0] == event.sid
    assert args.kwargs["is_mentioned"] is True
    assert "Background shell command completed (task_id: exec-" in args.args[1][0].text
    assert "Shell command output:\nfinished" in args.args[1][0].text


@pytest.mark.anyio
async def test_manage_background_exec_lists_output_and_stops_own_task(agent_plugin):
    event = SimpleNamespace(sid="test:dm:1")
    agent_plugin.ctx = SimpleNamespace(publish_notice=AsyncMock())
    agent_plugin._background_exec_wait_seconds = 0.01
    process = FakeBackgroundProcess(stdout="started\n", delay=1)

    async def terminate_process(fake_process):
        fake_process.terminate()
        await fake_process.wait()

    with patch(
        "core.plugin.builtin_plugins.agent.main.asyncio.create_subprocess_shell",
        new=AsyncMock(return_value=process),
    ), patch.object(
        agent_plugin,
        "_terminate_background_process",
        new=AsyncMock(side_effect=terminate_process),
    ):
        result = await agent_plugin.exec(event, "echo test", background=True)
        task_id = result.split("task_id: ", maxsplit=1)[1].split(")", maxsplit=1)[0]

        await asyncio.sleep(0)
        listed = await agent_plugin.manage_background_exec(event, "list")
        output = await agent_plugin.manage_background_exec(event, "output", task_id)
        stopped = await agent_plugin.manage_background_exec(event, "stop", task_id)

    assert task_id in listed
    assert "started" in output
    assert stopped == f"Stop requested for background task {task_id}."
    for _ in range(10):
        if task_id not in agent_plugin._background_exec_tasks:
            break
        await asyncio.sleep(0.01)

    assert task_id not in agent_plugin._background_exec_tasks
    agent_plugin.ctx.publish_notice.assert_not_awaited()


@pytest.mark.anyio
async def test_background_exec_stop_before_wait_returns_captured_output(agent_plugin, tmp_path):
    background_task = BackgroundExecTask(
        task_id="exec-test",
        session="test:dm:1",
        work_dir=tmp_path,
        timeout=30,
        stop_requested=True,
    )
    process = FakeBackgroundProcess(stdout="started\n", delay=1)

    async def terminate_process(fake_process):
        fake_process.terminate()
        await fake_process.wait()

    with patch(
        "core.plugin.builtin_plugins.agent.main.asyncio.create_subprocess_shell",
        new=AsyncMock(return_value=process),
    ), patch.object(
        agent_plugin,
        "_terminate_background_process",
        new=AsyncMock(side_effect=terminate_process),
    ):
        result = await agent_plugin._run_background_shell_command(
            "echo test", background_task, {}
        )

    assert result == "Shell command stopped by request:\nstarted\n"


@pytest.mark.anyio
async def test_cancelled_background_exec_cleans_up_task(agent_plugin):
    event = SimpleNamespace(sid="test:dm:1")
    agent_plugin.ctx = SimpleNamespace(publish_notice=AsyncMock())
    agent_plugin._background_exec_wait_seconds = 1
    process = FakeBackgroundProcess(delay=1)

    async def terminate_process(fake_process):
        fake_process.terminate()
        await fake_process.wait()

    with patch(
        "core.plugin.builtin_plugins.agent.main.asyncio.create_subprocess_shell",
        new=AsyncMock(return_value=process),
    ), patch.object(
        agent_plugin,
        "_terminate_background_process",
        new=AsyncMock(side_effect=terminate_process),
    ):
        exec_call = asyncio.create_task(agent_plugin.exec(event, "echo test", background=True))
        async def wait_for_process():
            while process is not next((task.process for task in agent_plugin._background_exec_tasks.values()), None):
                await asyncio.sleep(0.01)

        await asyncio.wait_for(wait_for_process(), timeout=2)
        exec_call.cancel()
        with pytest.raises(asyncio.CancelledError):
            await exec_call

    assert process.returncode == -15
    assert agent_plugin._background_exec_tasks == {}
    agent_plugin.ctx.publish_notice.assert_not_awaited()


@pytest.mark.anyio
async def test_terminate_stops_and_clears_background_tasks(agent_plugin):
    event = SimpleNamespace(sid="test:dm:1")
    agent_plugin.ctx = SimpleNamespace(publish_notice=AsyncMock())
    agent_plugin._background_exec_wait_seconds = 0.01
    process = FakeBackgroundProcess(delay=1)

    async def terminate_process(fake_process):
        fake_process.terminate()
        await fake_process.wait()

    with patch(
        "core.plugin.builtin_plugins.agent.main.asyncio.create_subprocess_shell",
        new=AsyncMock(return_value=process),
    ), patch.object(
        agent_plugin,
        "_terminate_background_process",
        new=AsyncMock(side_effect=terminate_process),
    ):
        result = await agent_plugin.exec(event, "echo test", background=True)
        assert "task_id: exec-" in result
        await agent_plugin.terminate()

    assert process.returncode == -15
    assert agent_plugin._background_exec_tasks == {}
    assert agent_plugin._background_notice_tasks == set()
    agent_plugin.ctx.publish_notice.assert_not_awaited()


@pytest.mark.anyio
async def test_terminate_background_process_force_kills_posix_process_group(monkeypatch):
    process = ResistantProcess()
    signals = []
    sigkill = getattr(agent_main.signal, "SIGKILL", 9)

    def killpg(pid, signal_value):
        signals.append((pid, signal_value))
        if signal_value == sigkill:
            process.returncode = -9
            process._finished.set()

    monkeypatch.setattr(agent_main, "PROCESS_TERMINATION_GRACE_SECONDS", 0.01)
    monkeypatch.setattr(agent_main.signal, "SIGKILL", sigkill, raising=False)
    with patch("core.plugin.builtin_plugins.agent.main.os.name", "posix"), patch(
        "core.plugin.builtin_plugins.agent.main.os.killpg",
        side_effect=killpg,
        create=True,
    ):
        await AgentPlugin._terminate_background_process(process)

    assert signals == [
        (process.pid, agent_main.signal.SIGTERM),
        (process.pid, sigkill),
    ]


@pytest.mark.anyio
async def test_terminate_background_process_kills_when_taskkill_fails():
    process = ResistantProcess()
    killer = FakeKillerProcess(returncode=1)
    exec_mock = AsyncMock(return_value=killer)

    with patch("core.plugin.builtin_plugins.agent.main.os.name", "nt"), patch(
        "core.plugin.builtin_plugins.agent.main.asyncio.create_subprocess_exec",
        new=exec_mock,
    ):
        await AgentPlugin._terminate_background_process(process)

    exec_mock.assert_awaited_once()
    assert exec_mock.await_args.args == (
        "taskkill", "/PID", str(process.pid), "/T", "/F",
    )
    # taskkill reported failure, so the shell process itself had to be killed
    assert process.killed is True
    assert process.returncode == -9
    # Killed as soon as taskkill failed: the process must not be waited on until
    # the grace period expires, which would be a second wait() call
    assert process.wait_count == 1


@pytest.mark.anyio
async def test_terminate_background_process_accepts_taskkill_success():
    process = ResistantProcess()
    killer = FakeKillerProcess(returncode=0)

    async def run_taskkill(*_, **__):
        # A successful taskkill takes the process down with it
        process.exit(returncode=0)
        return killer

    exec_mock = AsyncMock(side_effect=run_taskkill)

    with patch("core.plugin.builtin_plugins.agent.main.os.name", "nt"), patch(
        "core.plugin.builtin_plugins.agent.main.asyncio.create_subprocess_exec",
        new=exec_mock,
    ):
        await AgentPlugin._terminate_background_process(process)

    assert exec_mock.await_count == 1
    assert process.killed is False
    assert process.returncode == 0
    assert process.wait_count == 1


def _png_file(tmp_path, name="photo.png", size=(4, 4)):
    target = tmp_path / name
    PILImage.new("RGB", size, "red").save(target)
    return target


@pytest.mark.anyio
async def test_read_file_returns_vlm_description_for_images(agent_plugin, tmp_path, monkeypatch):
    monkeypatch.setattr(agent_main, "restricted_paths", [])
    agent_plugin.allowed_read_paths = (str(tmp_path),)
    db = SimpleNamespace(
        get_image_desc_cache=AsyncMock(return_value=None),
        add_image_desc_cache=AsyncMock(),
        update_image_desc_cache=AsyncMock(),
    )
    agent_plugin.ctx = make_media_ctx(mode="vlm_description", db=db)
    target = _png_file(tmp_path)

    with patch.object(agent_main, "desc_img", AsyncMock(return_value="a red square")) as desc_img:
        result = await agent_plugin.read_file(SimpleNamespace(sid="test:dm:1"), str(target))

    normalized = str(target).replace("\\", "/")
    assert result == f"[Image a red square, file_path: {normalized}]"
    desc_img.assert_awaited_once()
    db.add_image_desc_cache.assert_awaited_once()


@pytest.mark.anyio
async def test_read_file_reuses_cached_image_description(agent_plugin, tmp_path, monkeypatch):
    monkeypatch.setattr(agent_main, "restricted_paths", [])
    agent_plugin.allowed_read_paths = (str(tmp_path),)
    db = SimpleNamespace(
        get_image_desc_cache=AsyncMock(
            return_value={"description": "cached desc", "count": 1}
        ),
        add_image_desc_cache=AsyncMock(),
        update_image_desc_cache=AsyncMock(),
    )
    agent_plugin.ctx = make_media_ctx(mode="vlm_description", db=db)
    target = _png_file(tmp_path)

    with patch.object(agent_main, "desc_img", AsyncMock()) as desc_img:
        result = await agent_plugin.read_file(SimpleNamespace(sid="test:dm:1"), str(target))

    assert "cached desc" in result
    desc_img.assert_not_awaited()
    db.add_image_desc_cache.assert_not_awaited()


@pytest.mark.anyio
async def test_read_file_reports_recognition_disabled_for_images(
    agent_plugin, tmp_path, monkeypatch
):
    monkeypatch.setattr(agent_main, "restricted_paths", [])
    agent_plugin.allowed_read_paths = (str(tmp_path),)
    agent_plugin.ctx = make_media_ctx(mode="vlm_description", enabled=False)
    target = _png_file(tmp_path)

    with patch.object(agent_main, "desc_img", AsyncMock()) as desc_img:
        result = await agent_plugin.read_file(SimpleNamespace(sid="test:dm:1"), str(target))

    normalized = str(target).replace("\\", "/")
    assert result == f"[Image (recognition disabled), file_path: {normalized}]"
    desc_img.assert_not_awaited()


@pytest.mark.anyio
async def test_read_file_reports_unavailable_description_when_vlm_fails(
    agent_plugin, tmp_path, monkeypatch
):
    monkeypatch.setattr(agent_main, "restricted_paths", [])
    agent_plugin.allowed_read_paths = (str(tmp_path),)
    agent_plugin.ctx = make_media_ctx(mode="vlm_description")
    agent_plugin.ctx.provider_mgr.get_default_vlm = Mock(
        side_effect=RuntimeError("no vlm model")
    )
    target = _png_file(tmp_path)

    with patch.object(agent_main, "desc_img", AsyncMock()) as desc_img:
        result = await agent_plugin.read_file(SimpleNamespace(sid="test:dm:1"), str(target))

    normalized = str(target).replace("\\", "/")
    assert result == f"[Image (description unavailable), file_path: {normalized}]"
    desc_img.assert_not_awaited()


@pytest.mark.anyio
@pytest.mark.parametrize("is_subagent", [False, True])
async def test_read_file_attaches_raw_image_in_native_mode(agent_plugin, tmp_path, monkeypatch, is_subagent):
    monkeypatch.setattr(agent_main, "restricted_paths", [])
    monkeypatch.setattr(media_refs, "get_data_path", lambda: tmp_path)
    agent_plugin.allowed_read_paths = (str(tmp_path),)
    agent_plugin.ctx = make_media_ctx(mode="native")
    target = _png_file(tmp_path)
    if is_subagent:
        child = Session("subagent", "dm", "child", kind="subagent")
        event = SubAgentEvent(
            session=Session("test", "dm", "1"),
            agent_session=child,
            content="read image",
        )
        media_sid, message_id = child.sid, event.messages[-1].message_id
    else:
        media_sid, message_id = "test:dm:1", "msg-1"
        event = SimpleNamespace(
            sid=media_sid,
            messages=[SimpleNamespace(message_id=message_id)],
        )

    with patch.object(agent_main, "desc_img", AsyncMock()) as desc_img:
        result = await agent_plugin.read_file(event, str(target))

    assert isinstance(result, ToolResult)
    assert "Image file:" in result.text
    assert len(result.media_refs) == 1
    ref = result.media_refs[0]
    assert ref["type"] == media_refs.MEDIA_REF_TYPE
    assert ref["mime_type"] == "image/png"
    stored = tmp_path / ref["path"]
    assert stored.parent == media_refs._message_directory(media_sid, message_id)
    assert stored.read_bytes() == target.read_bytes()
    desc_img.assert_not_awaited()


@pytest.mark.anyio
async def test_read_file_compresses_image_in_native_mode_per_settings(
    agent_plugin, tmp_path, monkeypatch
):
    monkeypatch.setattr(agent_main, "restricted_paths", [])
    monkeypatch.setattr(image_compression, "get_data_path", lambda: tmp_path)
    monkeypatch.setattr(media_refs, "get_data_path", lambda: tmp_path)
    agent_plugin.allowed_read_paths = (str(tmp_path),)
    agent_plugin.ctx = make_media_ctx(
        mode="native",
        compression={"enabled": True, "max_size": 100, "quality": 80, "min_file_size_mb": 0},
    )
    target = _png_file(tmp_path, name="big.png", size=(2000, 1000))
    event = SimpleNamespace(
        sid="test:dm:1", messages=[SimpleNamespace(message_id="msg-1")]
    )

    result = await agent_plugin.read_file(event, str(target))

    assert isinstance(result, ToolResult)
    stored = tmp_path / result.media_refs[0]["path"]
    with PILImage.open(stored) as compressed:
        assert max(compressed.size) == 100
    _assert_no_temp_leftovers(tmp_path)


@pytest.mark.anyio
async def test_read_file_cleans_compressed_temp_in_vlm_mode(
    agent_plugin, tmp_path, monkeypatch
):
    monkeypatch.setattr(agent_main, "restricted_paths", [])
    monkeypatch.setattr(image_compression, "get_data_path", lambda: tmp_path)
    monkeypatch.setattr(media_refs, "get_data_path", lambda: tmp_path)
    agent_plugin.allowed_read_paths = (str(tmp_path),)
    agent_plugin.ctx = make_media_ctx(
        mode="vlm_description",
        db=SimpleNamespace(
            get_image_desc_cache=AsyncMock(return_value=None),
            add_image_desc_cache=AsyncMock(),
            update_image_desc_cache=AsyncMock(),
        ),
        compression={"enabled": True, "max_size": 100, "quality": 80, "min_file_size_mb": 0},
    )
    target = _png_file(tmp_path, name="big.png", size=(2000, 1000))

    with patch.object(agent_main, "desc_img", AsyncMock(return_value="a big red image")):
        result = await agent_plugin.read_file(SimpleNamespace(sid="test:dm:1"), str(target))

    assert result == f"[Image a big red image, file_path: {str(target).replace(chr(92), '/')}]"
    _assert_no_temp_leftovers(tmp_path)


def _assert_no_temp_leftovers(tmp_path):
    temp_dir = tmp_path / "temp"
    assert not temp_dir.exists() or not [p for p in temp_dir.iterdir() if p.is_file()]


@pytest.mark.anyio
async def test_read_file_reports_missing_image_file(agent_plugin, tmp_path, monkeypatch):
    monkeypatch.setattr(agent_main, "restricted_paths", [])
    agent_plugin.allowed_read_paths = (str(tmp_path),)
    agent_plugin.ctx = make_media_ctx()
    missing = tmp_path / "missing.png"

    result = await agent_plugin.read_file(SimpleNamespace(sid="test:dm:1"), str(missing))

    normalized = str(missing).replace("\\", "/")
    assert result == f"[Failed to read file: file not found: {normalized}]"


@pytest.mark.anyio
async def test_read_file_rejects_symlink_escaping_allowed_roots(
    agent_plugin, tmp_path, monkeypatch
):
    monkeypatch.setattr(agent_main, "restricted_paths", [])
    allowed = tmp_path / "files"
    allowed.mkdir()
    secret_dir = tmp_path / "secret"
    secret_dir.mkdir()
    secret = secret_dir / "note.txt"
    secret.write_text("top secret", encoding="utf-8")
    link = allowed / "link.txt"
    try:
        link.symlink_to(secret)
    except (OSError, NotImplementedError):
        pytest.skip("symlink creation requires privileges on this platform")
    agent_plugin.allowed_read_paths = (str(allowed),)

    inside = allowed / "real.txt"
    inside.write_text("hello", encoding="utf-8")
    denied = await agent_plugin.read_file(SimpleNamespace(sid="test:dm:1"), str(link))
    allowed_result = await agent_plugin.read_file(SimpleNamespace(sid="test:dm:1"), str(inside))

    assert denied == f"Permission denied: Path must start with one of: {', '.join(agent_plugin.allowed_read_paths)}"
    assert allowed_result == "hello"


@pytest.mark.anyio
async def test_read_file_still_blocks_svg_and_non_media_files(agent_plugin, tmp_path, monkeypatch):
    monkeypatch.setattr(agent_main, "restricted_paths", [])
    agent_plugin.allowed_read_paths = (str(tmp_path),)
    agent_plugin.ctx = make_media_ctx()

    svg = tmp_path / "icon.svg"
    svg.write_text("<svg></svg>", encoding="utf-8")
    video = tmp_path / "video.mp4"
    video.write_bytes(b"\x00" * 8)
    archive = tmp_path / "bundle.zip"
    archive.write_bytes(b"\x00" * 8)

    svg_result = await agent_plugin.read_file(SimpleNamespace(sid="test:dm:1"), str(svg))
    video_result = await agent_plugin.read_file(SimpleNamespace(sid="test:dm:1"), str(video))
    archive_result = await agent_plugin.read_file(SimpleNamespace(sid="test:dm:1"), str(archive))

    assert svg_result == "Multimedia and binary files are not allowed"
    assert video_result == "Multimedia and binary files are not allowed"
    assert archive_result == "Multimedia and binary files are not allowed"


@pytest.mark.anyio
async def test_read_file_transcribes_audio_files(agent_plugin, tmp_path, monkeypatch):
    monkeypatch.setattr(agent_main, "restricted_paths", [])
    agent_plugin.allowed_read_paths = (str(tmp_path),)
    agent_plugin.ctx = make_media_ctx()
    target = tmp_path / "voice.mp3"
    target.write_bytes(b"ID3 fake mp3 payload")

    with patch.object(
        agent_main, "speech_to_text", AsyncMock(return_value="hello world")
    ) as speech_to_text_mock:
        result = await agent_plugin.read_file(SimpleNamespace(sid="test:dm:1"), str(target))

    normalized = str(target).replace("\\", "/")
    assert result == f"[Record hello world, file_path: {normalized}]"
    speech_to_text_mock.assert_awaited_once()
    record = speech_to_text_mock.await_args.kwargs["record"]
    assert record.file_type == "path"


@pytest.mark.anyio
async def test_read_file_transcribes_m4a_files_outside_blocked_list(
    agent_plugin, tmp_path, monkeypatch
):
    monkeypatch.setattr(agent_main, "restricted_paths", [])
    agent_plugin.allowed_read_paths = (str(tmp_path),)
    agent_plugin.ctx = make_media_ctx()
    target = tmp_path / "voice.m4a"
    target.write_bytes(b"\x00" * 8)

    with patch.object(
        agent_main, "speech_to_text", AsyncMock(return_value="m4a transcript")
    ):
        result = await agent_plugin.read_file(SimpleNamespace(sid="test:dm:1"), str(target))

    normalized = str(target).replace("\\", "/")
    assert result == f"[Record m4a transcript, file_path: {normalized}]"


@pytest.mark.anyio
async def test_read_file_reports_disabled_speech_recognition(agent_plugin, tmp_path, monkeypatch):
    monkeypatch.setattr(agent_main, "restricted_paths", [])
    agent_plugin.allowed_read_paths = (str(tmp_path),)
    agent_plugin.ctx = make_media_ctx(stt_enabled=False)
    target = tmp_path / "voice.mp3"
    target.write_bytes(b"ID3 fake mp3 payload")

    with patch.object(agent_main, "speech_to_text", AsyncMock()) as speech_to_text_mock:
        result = await agent_plugin.read_file(SimpleNamespace(sid="test:dm:1"), str(target))

    normalized = str(target).replace("\\", "/")
    assert result == f"[Record (speech recognition disabled), file_path: {normalized}]"
    speech_to_text_mock.assert_not_awaited()


@pytest.mark.anyio
async def test_read_file_reports_unavailable_transcription_on_stt_failure(
    agent_plugin, tmp_path, monkeypatch
):
    monkeypatch.setattr(agent_main, "restricted_paths", [])
    agent_plugin.allowed_read_paths = (str(tmp_path),)
    agent_plugin.ctx = make_media_ctx()
    agent_plugin.ctx.provider_mgr.get_default_stt = Mock(
        side_effect=RuntimeError("no stt model")
    )
    target = tmp_path / "voice.mp3"
    target.write_bytes(b"ID3 fake mp3 payload")

    with patch.object(agent_main, "speech_to_text", AsyncMock()) as speech_to_text_mock:
        result = await agent_plugin.read_file(SimpleNamespace(sid="test:dm:1"), str(target))

    normalized = str(target).replace("\\", "/")
    assert result == f"[Record (speech recognition unavailable), file_path: {normalized}]"
    speech_to_text_mock.assert_not_awaited()


@pytest.mark.anyio
async def test_tool_result_build_content_embeds_media_refs():
    ref = {
        "type": "kira_image_ref",
        "path": "session_media/a/b.png",
        "mime_type": "image/png",
    }
    plain = ToolResult(text="plain result")
    media = ToolResult(text="image result", media_refs=[ref])

    assert plain.build_content(await plain.assemble_result()) == "plain result"
    assert media.build_content(await media.assemble_result()) == [
        {"type": "text", "text": "image result"},
        ref,
    ]

@pytest.mark.asyncio
async def test_background_result_reaches_real_notice_api_without_im(agent_plugin):
    from core.plugin.plugin_context import PluginContext
    from tests.adapter.test_bilibili_adapter import make_adapter

    adapter = make_adapter(enable_im=False)
    ctx = object.__new__(PluginContext)
    ctx.adapter_mgr = SimpleNamespace(get_adapter=lambda name: adapter)
    ctx.event_bus = SimpleNamespace(publish=AsyncMock())
    ctx.session_mgr = make_session_manager()
    agent_plugin.ctx = ctx
    completed = asyncio.get_running_loop().create_future()
    completed.set_result("finished")
    await agent_plugin._publish_background_exec_result(
        "test-task", "bili-test:dm:123", "completed", completed,
    )
    ctx.event_bus.publish.assert_awaited_once()
    event = ctx.event_bus.publish.await_args.args[0]
    assert event.session.sid == "bili-test:dm:123"
    assert event.is_notice and event.is_mentioned
    assert event.message.chain[0].text == "Background shell command completed (task_id: test-task):\nfinished"
