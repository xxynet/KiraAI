import importlib
import json
import os
from pathlib import Path

import pytest

from core.chat.message_elements import File, Image

kira_tags = importlib.import_module("core.plugin.builtin_plugins.kira-ai.tags")
file_send_policy = importlib.import_module(
    "core.plugin.builtin_plugins.kira-ai.file_send_policy"
)


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    """Isolate the data root and the agent plugin config file per test."""
    data_root = tmp_path / "data"
    config_root = tmp_path / "config"
    for sub in ("files", "temp"):
        (data_root / sub).mkdir(parents=True)
    (config_root / "plugins").mkdir(parents=True)
    monkeypatch.setattr(file_send_policy, "get_data_path", lambda: data_root)
    monkeypatch.setattr(file_send_policy, "get_config_path", lambda: config_root)
    return data_root, config_root


def write_agent_config(config_root: Path, file_access: dict):
    config_path = config_root / "plugins" / "agent.json"
    config_path.write_text(
        json.dumps({"file_access": file_access}, ensure_ascii=False),
        encoding="utf-8",
    )


def build_tag(sid: str = ""):
    return kira_tags.build_file_tag(sid=sid)()


@pytest.mark.anyio
async def test_image_path_tag_uses_session_send_policy(sandbox):
    data_root, config_root = sandbox
    target = data_root / "files" / "ref, image.png"
    target.write_bytes(b"image")
    tag = kira_tags.build_image_path_tag(sid="test:dm:1")()
    assert await tag.handle(str(target)) == []
    write_agent_config(config_root, {"session_list": ["test:dm:1"]})
    images = await tag.handle(str(target))
    assert len(images) == 1
    assert isinstance(images[0], Image)
    assert Path(images[0].file) == target


@pytest.mark.anyio
@pytest.mark.parametrize(
    "value",
    ["a drawing prompt", "data/temp/missing.png", "data/temp", "../outside.png"],
)
async def test_image_path_tag_rejects_invalid_paths(sandbox, value):
    data_root, _ = sandbox
    (data_root.parent / "outside.png").write_bytes(b"image")
    assert await kira_tags.build_image_path_tag()().handle(value) == []


@pytest.mark.anyio
async def test_data_temp_relative_send_allowed(sandbox):
    data_root, _ = sandbox
    target = data_root / "temp" / "report.txt"
    target.write_text("hello", encoding="utf-8")

    result = await build_tag().handle("data/temp/report.txt")

    assert len(result) == 1
    assert isinstance(result[0], File)
    assert Path(result[0].file) == target


@pytest.mark.anyio
async def test_absolute_under_data_files_allowed(sandbox):
    data_root, config_root = sandbox
    write_agent_config(config_root, {"session_list": ["test:dm:1"]})
    target = data_root / "files" / "a.txt"
    target.write_text("content", encoding="utf-8")

    result = await build_tag(sid="test:dm:1").handle(str(target))

    assert len(result) == 1
    assert isinstance(result[0], File)


@pytest.mark.anyio
async def test_path_traversal_rejected(sandbox):
    data_root, _ = sandbox
    outside = data_root.parent / "outside.txt"
    outside.write_text("content", encoding="utf-8")

    assert await build_tag().handle("../outside.txt") == []
    assert await build_tag().handle("data/../outside.txt") == []


@pytest.mark.anyio
async def test_data_paths_outside_base_dirs_rejected(sandbox):
    data_root, _ = sandbox
    agent_json = data_root / "config" / "plugins" / "agent.json"
    agent_json.parent.mkdir(parents=True)
    agent_json.write_text("{}", encoding="utf-8")

    # The agent plugin config itself must never be sendable...
    assert await build_tag().handle("data/config/plugins/agent.json") == []
    # ...including via ``..`` segments that normalize inside the data prefix.
    assert await build_tag().handle("data/files/../config/plugins/agent.json") == []
    # The bare data root is not a sendable file either.
    assert await build_tag().handle("data") == []
    # Directories are not sendable, only regular files.
    assert await build_tag().handle("data/files") == []


@pytest.mark.anyio
async def test_restricted_keyword_rejected(sandbox):
    data_root, _ = sandbox
    target = data_root / "files" / "token.txt"
    target.write_text("content", encoding="utf-8")

    assert await build_tag().handle("data/files/token.txt") == []


@pytest.mark.anyio
async def test_external_path_allowed_for_full_access_session(sandbox):
    data_root, config_root = sandbox
    extra_dir = data_root.parent / "extra"
    extra_dir.mkdir()
    target = extra_dir / "doc.txt"
    target.write_text("doc", encoding="utf-8")
    write_agent_config(config_root, {
        "permission_mode": "allow_list",
        "full_access_sessions": ["test:dm:1"],
        "extra_read_paths": [str(extra_dir)],
    })

    result = await build_tag(sid="test:dm:1").handle(str(target))

    assert len(result) == 1
    assert isinstance(result[0], File)


@pytest.mark.anyio
async def test_external_path_denied_for_other_session(sandbox):
    data_root, config_root = sandbox
    extra_dir = data_root.parent / "extra"
    extra_dir.mkdir()
    target = extra_dir / "doc.txt"
    target.write_text("doc", encoding="utf-8")
    write_agent_config(config_root, {
        "permission_mode": "allow_list",
        "full_access_sessions": ["test:dm:1"],
        "extra_read_paths": [str(extra_dir)],
    })

    assert await build_tag(sid="test:dm:2").handle(str(target)) == []
    # An unknown session context never qualifies for extra paths.
    assert await build_tag().handle(str(target)) == []


@pytest.mark.anyio
@pytest.mark.parametrize("mode", ["allow_list", "deny_list"])
async def test_extra_send_requires_read_path_and_session_grant(sandbox, mode):
    data_root, config_root = sandbox
    source = data_root / "input" / "note.txt"
    source.parent.mkdir()
    source.write_text("hello")
    output = data_root / "input2" / "out.txt"
    output.parent.mkdir()
    output.write_text("private")
    write_agent_config(config_root, {
        "permission_mode": mode,
        "session_list": ["test:dm:1"],
        "extra_read_paths": ["data/input"],
        "extra_write_paths": [str(output.parent)],
    })
    allowed, blocked = "test:dm:1", "test:dm:2"
    if mode == "deny_list":
        allowed, blocked = blocked, allowed
    result = await build_tag(sid=allowed).handle(str(source))
    assert len(result) == 1 and Path(result[0].file) == source
    assert await build_tag(sid=blocked).handle(str(source)) == []
    assert await build_tag().handle(str(source)) == []
    assert await build_tag(sid=allowed).handle(str(output)) == []
    assert await build_tag(sid=allowed).handle("data/input/../input2/out.txt") == []
    sensitive = source.with_name("api_token.txt")
    sensitive.write_text("private")
    assert await build_tag(sid=allowed).handle(str(sensitive)) == []


@pytest.mark.anyio
async def test_missing_agent_config_keeps_temp_but_denies_shared_files(sandbox):
    data_root, _config_root = sandbox
    target = data_root / "files" / "a.txt"
    target.write_text("content", encoding="utf-8")

    assert await build_tag(sid="test:dm:1").handle("data/files/a.txt") == []
    temp = data_root / "temp" / "a.txt"
    temp.write_text("temporary")
    assert len(await build_tag(sid="test:dm:1").handle("data/temp/a.txt")) == 1

    outside = data_root.parent / "doc.txt"
    outside.write_text("doc", encoding="utf-8")
    assert await build_tag(sid="test:dm:1").handle(str(outside)) == []


@pytest.mark.anyio
async def test_url_bypasses_path_checks(sandbox):
    result = await build_tag().handle("https://example.com/audio.mp3")

    assert len(result) == 1
    assert isinstance(result[0], File)
    assert result[0].file == "https://example.com/audio.mp3"
    assert result[0].name is None


@pytest.mark.anyio
async def test_type_image_returns_image_element(sandbox):
    data_root, _ = sandbox
    target = data_root / "temp" / "pic.png"
    target.write_bytes(b"\x89PNG")

    result = await build_tag().handle("data/temp/pic.png", type="image")

    assert len(result) == 1
    assert isinstance(result[0], Image)


@pytest.mark.anyio
async def test_bare_relative_path_rejected(sandbox):
    data_root, _ = sandbox
    target = data_root / "report.txt"
    target.write_text("content", encoding="utf-8")

    assert await build_tag().handle("report.txt") == []


@pytest.mark.anyio
async def test_missing_file_returns_empty(sandbox):
    assert await build_tag().handle("data/temp/ghost.txt") == []


@pytest.mark.anyio
async def test_drive_relative_dotdot_not_aliased_into_data_root(sandbox):
    data_root, _ = sandbox
    (data_root / "files" / "a.txt").write_text("decoy", encoding="utf-8")
    drive = os.path.splitdrive(str(data_root))[0]
    if not drive:
        pytest.skip("no drive letters on this platform")
    value = f"{drive}:/../{data_root.name}/files/a.txt"

    # ``D:/../data/files/a.txt`` must be judged as a D:/ path, not aliased
    # into the sandboxed data root by posix normalization.
    assert await build_tag().handle(value) == []


@pytest.mark.anyio
async def test_full_access_covers_whole_data_root(sandbox):
    data_root, config_root = sandbox
    target = data_root / "memory" / "note.txt"
    target.parent.mkdir(parents=True)
    target.write_text("note", encoding="utf-8")
    write_agent_config(config_root, {
        "permission_mode": "allow_list",
        "full_access_sessions": ["test:dm:1"],
        "extra_read_paths": ["data"],
    })

    # Full-access sessions can send from any directory in the data root.
    assert len(await build_tag(sid="test:dm:1").handle(str(target))) == 1
    assert await build_tag(sid="test:dm:2").handle(str(target)) == []


@pytest.mark.anyio
async def test_full_access_sends_outside_paths_without_extra_prefixes(sandbox):
    data_root, config_root = sandbox
    target = data_root.parent / "api_token.txt"
    target.write_text("content", encoding="utf-8")
    write_agent_config(config_root, {"full_access_sessions": ["test:dm:1"]})
    result = await build_tag(sid="test:dm:1").handle(str(target))
    assert len(result) == 1 and Path(result[0].file) == target
    assert await build_tag(sid="test:dm:2").handle(str(target)) == []
    assert await build_tag().handle(str(target)) == []


@pytest.mark.anyio
@pytest.mark.parametrize("mode, listed, allowed", [
    ("allow_list", True, True), ("allow_list", False, False),
    ("deny_list", True, False), ("deny_list", False, True),
    ("invalid", False, False),
])
async def test_shared_files_send_uses_original_session_list(sandbox, mode, listed, allowed):
    data_root, config_root = sandbox
    target = data_root / "files" / "shared.txt"
    target.write_text("shared", encoding="utf-8")
    write_agent_config(config_root, {
        "permission_mode": mode,
        "session_list": ["test:dm:1"] if listed else [],
    })
    for value in ("data/files/shared.txt", str(target)):
        result = await build_tag(sid="test:dm:1").handle(value)
        assert bool(result) is allowed
        assert await build_tag().handle(value) == []
    write_agent_config(config_root, {
        "permission_mode": "deny_list", "session_list": ["test:dm:1"],
        "full_access_sessions": ["test:dm:1"],
    })
    assert len(await build_tag(sid="test:dm:1").handle(str(target))) == 1
