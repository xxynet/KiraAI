import importlib
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from core.agent import workspace
from core.agent.subagent_event import SubAgentEvent
from core.agent.tool import ToolSet
from core.chat.session import Session
from core.plugin.builtin_plugins.agent import main as agent_main
from core.provider import LLMRequest

file_policy = importlib.import_module("core.plugin.builtin_plugins.kira-ai.file_send_policy")
SID = "test:dm:1"


@pytest.fixture
async def workspace_plugin(tmp_path, monkeypatch):
    data = tmp_path / "data"
    monkeypatch.setattr(agent_main, "get_data_path", lambda: data)
    monkeypatch.setattr(workspace, "get_data_path", lambda: data)
    monkeypatch.setattr(file_policy, "get_data_path", lambda: data)
    monkeypatch.setattr(file_policy, "get_config_path", lambda: tmp_path / "config")
    plugin = agent_main.AgentPlugin(Mock(skills_mgr=SimpleNamespace(skills_info=[])), {
        "file_access": {"session_list": [SID, "test:dm:2"]},
        "exec_access": {"session_list": [SID]},
    })
    await plugin.initialize()
    yield plugin
    await plugin.terminate()


@pytest.mark.anyio
async def test_workspace_files_and_subagent_share_permission_scope(workspace_plugin):
    plugin = workspace_plugin
    parent = Session("test", "dm", "1")
    child = SubAgentEvent(session=parent, agent_session=Session("subagent", "dm", "child"), content="")
    assert await plugin.write_file(SimpleNamespace(sid=SID), "notes/report.txt", "hello") == "File written successfully"
    assert await plugin.read_file(child, "notes/report.txt") == "hello"
    assert (workspace.get_workspace_root(SID) / "notes/report.txt").read_text() == "hello"
    assert (await plugin.edit_file(child, "notes/report.txt", "hello", "updated")).startswith("Successfully edited file:")
    assert await plugin.read_file(child, "notes/report.txt") == "updated"


@pytest.mark.anyio
async def test_workspace_session_isolation_and_authorization(workspace_plugin):
    plugin = workspace_plugin
    await plugin.write_file(SimpleNamespace(sid=SID), "note.txt", "private")
    target = workspace.get_workspace_root(SID) / "note.txt"
    assert (await plugin.read_file(SimpleNamespace(sid="test:dm:2"), str(target))).startswith("Permission denied")
    assert await plugin.write_file(SimpleNamespace(sid="test:dm:3"), "note.txt", "allowed") == "File written successfully"
    assert (await plugin.read_file(SimpleNamespace(sid=SID), "../note.txt")).startswith("Permission denied")
    assert workspace.get_workspace_root(SID).name == "test_dm_1"
    assert workspace.get_workspace_root("test:dm:a/b").name == "test_dm_a%2Fb"
    assert workspace.get_workspace_root("test:dm:a/b") != workspace.get_workspace_root("test:dm:a%2Fb")
    assert not workspace.get_workspace_root("test:dm:token").exists()


@pytest.mark.anyio
async def test_colon_and_underscore_sessions_have_separate_workspaces(workspace_plugin):
    plugin = workspace_plugin
    colon_sid, underscore_sid = "test:dm:a:b", "test:dm:a_b"
    colon_event = SimpleNamespace(sid=colon_sid)
    underscore_event = SimpleNamespace(sid=underscore_sid)
    colon_root = workspace.get_workspace_root(colon_sid)
    assert workspace.get_workspace_root(Session.from_sid(colon_sid)) == colon_root
    underscore_root = workspace.get_workspace_root(underscore_sid)
    assert colon_root.name == "test_dm_a%3Ab"
    assert underscore_root.name == "test_dm_a%5Fb"
    assert await plugin.write_file(colon_event, "report.txt", "colon session") == "File written successfully"
    assert await plugin.write_file(underscore_event, "report.txt", "underscore session") == "File written successfully"
    assert await plugin.read_file(colon_event, "report.txt") == "colon session"
    assert await plugin.read_file(underscore_event, "report.txt") == "underscore session"
    for event, other_root in ((colon_event, underscore_root), (underscore_event, colon_root)):
        other_file = str(other_root / "report.txt")
        assert (await plugin.read_file(event, other_file)).startswith("Permission denied")
        assert (await plugin.write_file(event, other_file, "overwritten")).startswith("Permission denied")
        assert file_policy.resolve_local_send_path(other_file, event.sid) is None
    assert workspace.get_workspace_root("test:dm:a%3Ab") not in (colon_root, underscore_root)


@pytest.mark.anyio
@pytest.mark.parametrize("use_rg", [False, True])
async def test_workspace_search_and_file_send(workspace_plugin, monkeypatch, use_rg):
    plugin = workspace_plugin
    if use_rg and not plugin._has_ripgrep():
        pytest.skip("ripgrep is unavailable")
    monkeypatch.setattr(plugin, "_has_ripgrep", lambda: use_rg)
    event = SimpleNamespace(sid=SID)
    await plugin.write_file(event, "report.txt", "workspace result")
    assert "report.txt" in await plugin.list_files(event, ".")
    assert "report.txt" in await plugin.search_files(event, "*.txt")
    assert "workspace result" in await plugin.grep(event, "workspace", ".", output_mode="content")
    target = workspace.get_workspace_root(SID) / "report.txt"
    assert Path(file_policy.resolve_local_send_path("report.txt", SID)) == target
    assert Path(file_policy.resolve_local_send_path(str(target), SID)) == target
    assert file_policy.resolve_local_send_path(str(target), "test:dm:2") is None
    assert file_policy.resolve_local_send_path("report.txt") is None


@pytest.mark.anyio
async def test_empty_workspace_and_legacy_data_paths(workspace_plugin):
    plugin = workspace_plugin
    event = SimpleNamespace(sid=SID)
    assert await plugin.search_files(event, "*.txt") == "No files found."
    assert await plugin.list_files(event, ".") == "No files found."
    assert await plugin.write_file(event, "data/files/legacy.txt", "legacy") == "File written successfully"
    assert await plugin.read_file(event, "data/files/legacy.txt") == "legacy"
    assert not (workspace.get_workspace_root(SID) / "data/files/legacy.txt").exists()
    assert (await plugin.write_file(event, "data/skills/demo.txt", "denied")).startswith("Permission denied")


@pytest.mark.anyio
async def test_exec_uses_workspace_and_relative_work_dir(workspace_plugin, monkeypatch):
    plugin = workspace_plugin
    run = AsyncMock(return_value="done")
    monkeypatch.setattr(plugin, "_run_shell_command", run)
    event = SimpleNamespace(sid=SID)
    assert await plugin.exec(event, "echo hello") == "done"
    root = workspace.get_workspace_root(SID)
    assert root.is_dir()
    assert run.await_args.args[-1] == root
    (root / "nested").mkdir()
    await plugin.exec(event, "echo hello", work_dir="nested")
    assert run.await_args.args[-1] == root / "nested"


@pytest.mark.anyio
async def test_workspace_prompt_is_request_only_and_not_duplicated(workspace_plugin):
    plugin = workspace_plugin
    request = LLMRequest(tool_set=ToolSet())
    event = SimpleNamespace(sid=SID)
    await plugin.inject_workspace_prompt(event, request)
    await plugin.inject_workspace_prompt(event, request)
    assert len(request.system_prompt) == 1
    assert "Current workspace: data/workspaces/test_dm_1\n" in request.system_prompt[0].content
    assert not request.system_prompt[0].persist


@pytest.mark.anyio
async def test_shell_output_is_readable_from_workspace(workspace_plugin):
    plugin = workspace_plugin
    event = SimpleNamespace(sid=SID)
    result = await plugin.exec(event, 'python -B -c "from pathlib import Path; Path(\'generated.txt\').write_text(\'hello\')"')
    assert "error" not in result.lower()
    assert await plugin.read_file(event, "generated.txt") == "hello"


@pytest.mark.anyio
async def test_workspace_symlink_escape_is_denied(workspace_plugin, tmp_path):
    plugin = workspace_plugin
    root = workspace.get_workspace_root(SID)
    root.mkdir(parents=True)
    outside = tmp_path / "outside.txt"
    outside.write_text("outside")
    link = root / "link.txt"
    try:
        link.symlink_to(outside)
    except OSError as exc:
        pytest.skip(f"Symlinks unavailable: {exc}")
    event = SimpleNamespace(sid=SID)
    assert (await plugin.read_file(event, "link.txt")).startswith("Permission denied")
    assert (await plugin.write_file(event, "link.txt", "changed")).startswith("Permission denied")
    assert file_policy.resolve_local_send_path("link.txt", SID) is None
    assert "outside" not in plugin._grep_with_python("outside", str(root), ".")
    assert "link.txt" not in await plugin.search_files(event, "*.txt")
    assert outside.read_text() == "outside"


@pytest.mark.anyio
async def test_full_access_grants_all_file_tools_and_subagents(workspace_plugin, tmp_path):
    plugin = workspace_plugin
    plugin.full_access_sessions = [SID]
    parent = Session("test", "dm", "1")
    child = SubAgentEvent(session=parent, agent_session=Session("subagent", "dm", "child"), content="")
    outside = tmp_path / "outside"
    target = outside / "api_token.txt"
    assert await plugin.write_file(child, str(target), "first") == "File written successfully"
    assert await plugin.read_file(child, str(target)) == "first"
    assert (await plugin.edit_file(child, str(target), "first", "second")).startswith("Successfully edited file")
    assert "api_token.txt" in await plugin.list_files(child, str(outside))
    assert "api_token.txt" in await plugin.search_files(child, "*.txt", str(outside))
    assert "second" in await plugin.grep(child, "second", str(outside), output_mode="content")
    other = SimpleNamespace(sid="test:dm:2")
    assert (await plugin.read_file(other, str(target))).startswith("Permission denied")
    assert (await plugin.write_file(other, str(target), "changed")).startswith("Permission denied")
    assert (await plugin.list_files(other, str(outside))).startswith("Permission denied")
    assert (await plugin.search_files(other, "*.txt", str(outside))).startswith("Permission denied")
    assert (await plugin.grep(other, "second", str(outside))).startswith("Permission denied")
    assert (await plugin.exec(other, "echo blocked")).startswith("Permission denied")


@pytest.mark.anyio
@pytest.mark.parametrize("mode", ["allow_list", "deny_list"])
async def test_legacy_file_lists_do_not_grant_full_access(workspace_plugin, tmp_path, mode):
    plugin = workspace_plugin
    plugin.plugin_cfg["file_access"].update(
        permission_mode=mode,
        extra_read_paths=[str(tmp_path / "extra")],
        extra_write_paths=[str(tmp_path / "extra")],
    )
    await plugin.initialize()
    event = SimpleNamespace(sid=SID)
    outside = tmp_path / "outside.txt"
    outside.write_text("private")
    assert (await plugin.read_file(event, str(outside))).startswith("Permission denied")
    assert await plugin.write_file(event, "own.txt", "own") == "File written successfully"
    assert await plugin.read_file(event, "own.txt") == "own"
    other_sid = "test:dm:2"
    await plugin.write_file(SimpleNamespace(sid=other_sid), "other.txt", "other")
    other_path = workspace.get_workspace_root(other_sid) / "other.txt"
    assert (await plugin.read_file(event, str(other_path))).startswith("Permission denied")
    plugin.full_access_sessions = [SID]
    assert await plugin.read_file(event, str(other_path)) == "other"


@pytest.mark.anyio
@pytest.mark.parametrize("value", [None, "test:dm:1", {"test:dm:1": True}, [None, True, {}, []]])
async def test_malformed_full_access_list_does_not_open_host(workspace_plugin, value, tmp_path):
    plugin = workspace_plugin
    plugin.plugin_cfg["file_access"]["full_access_sessions"] = value
    await plugin.initialize()
    outside = tmp_path / "outside.txt"
    outside.write_text("private")
    event = SimpleNamespace(sid=SID)
    assert (await plugin.read_file(event, str(outside))).startswith("Permission denied")
    assert await plugin.write_file(event, "own.txt", "own") == "File written successfully"


@pytest.mark.anyio
@pytest.mark.parametrize("mode, listed, allowed", [
    ("allow_list", True, True), ("allow_list", False, False),
    ("deny_list", True, False), ("deny_list", False, True),
])
async def test_original_list_controls_shared_files_only(workspace_plugin, mode, listed, allowed):
    plugin = workspace_plugin
    plugin.plugin_cfg["file_access"].update(
        permission_mode=mode, session_list=[SID] if listed else [],
    )
    await plugin.initialize()
    target = agent_main.get_data_path() / "files" / "shared.txt"
    target.parent.mkdir(parents=True)
    target.write_text("shared")
    child = SubAgentEvent(session=Session("test", "dm", "1"), agent_session=Session("subagent", "dm", "child"), content="")
    for event in (SimpleNamespace(sid=SID), child):
        for path in ("data/files/shared.txt", str(target)):
            read = await plugin.read_file(event, path)
            assert (read == "shared") is allowed
            assert (await plugin.write_file(event, path, "shared") == "File written successfully") is allowed
            edited = await plugin.edit_file(event, path, "shared", "shared")
            assert (not edited.startswith("Permission denied")) is allowed
        for result in (
            await plugin.list_files(event, "data/files"),
            await plugin.search_files(event, "*.txt", "data/files"),
            await plugin.grep(event, "shared", "data/files"),
        ):
            assert (not result.startswith("Permission denied")) is allowed
        assert await plugin.write_file(event, "own.txt", "own") == "File written successfully"
        assert await plugin.write_file(event, "data/temp/temp.txt", "temp") == "File written successfully"
    plugin.full_access_sessions = [SID]
    assert await plugin.read_file(child, str(target)) == "shared"
    assert await plugin.write_file(child, str(target), "full") == "File written successfully"


@pytest.mark.anyio
@pytest.mark.parametrize("mode", ["allow_list", "deny_list"])
async def test_extra_paths_follow_session_and_operation(workspace_plugin, tmp_path, mode):
    plugin = workspace_plugin
    source = tmp_path / "input" / "note.txt"
    source.parent.mkdir()
    source.write_text("hello")
    output = tmp_path / "data" / "output" / "note.txt"
    plugin.plugin_cfg["file_access"].update(
        permission_mode=mode,
        session_list=[SID],
        extra_read_paths=[None, "", str(source.parent)],
        extra_write_paths=["data/output"],
    )
    await plugin.initialize()
    allowed, blocked = SimpleNamespace(sid=SID), SimpleNamespace(sid="test:dm:2")
    if mode == "deny_list":
        allowed, blocked = blocked, allowed
    assert await plugin.read_file(allowed, str(source)) == "hello"
    assert "note.txt" in await plugin.list_files(allowed, str(source.parent))
    assert "note.txt" in await plugin.search_files(allowed, "*.txt", str(source.parent))
    assert "hello" in await plugin.grep(allowed, "hello", str(source.parent), output_mode="content")
    assert (await plugin.write_file(allowed, str(source), "bad")).startswith("Permission denied")
    assert (await plugin.read_file(blocked, str(source))).startswith("Permission denied")
    assert (await plugin.write_file(blocked, str(output), "bad")).startswith("Permission denied")
    assert await plugin.write_file(allowed, "data/output/note.txt", "first") == "File written successfully"
    assert (await plugin.edit_file(allowed, str(output), "first", "second")).startswith("Successfully edited")
    assert output.read_text() == "second"
    assert (await plugin.read_file(allowed, str(output))).startswith("Permission denied")
