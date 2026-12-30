import json
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from core import version


@pytest.fixture
def version_path(tmp_path, monkeypatch):
    data_dir = tmp_path / "custom-data"
    monkeypatch.setattr(version, "get_data_path", lambda: data_dir)
    monkeypatch.setattr(version, "VERSION", "v3.4.2")
    monkeypatch.setattr(version.time, "time", lambda: 1800000000.5)
    return data_dir / "version.json"


def test_first_startup(version_path):
    version.record_startup_version()

    record = json.loads(version_path.read_text(encoding="utf-8"))
    updated_at = datetime.fromisoformat(record["updated_at"])
    assert updated_at.utcoffset() is not None
    assert updated_at.timestamp() == 1800000000
    assert record == {
        "current_version": "3.4.2",
        "previous_version": None,
        "updated_at": updated_at.isoformat(timespec="seconds"),
        "update_notice_seen": False,
    }


def test_version_transitions_and_restarts(version_path, monkeypatch):
    version.record_startup_version()
    for current, previous in [("v3.5.0", "v3.4.2"), ("v3.4.2", "v3.5.0")]:
        monkeypatch.setattr(version, "VERSION", current)
        monkeypatch.setattr(version.time, "time", lambda: 1800000100.0)
        version.record_startup_version()
        record = json.loads(version_path.read_text(encoding="utf-8"))
        updated_at = datetime.fromisoformat(record["updated_at"])
        assert updated_at.utcoffset() is not None
        assert updated_at.timestamp() == 1800000100
        assert record == {
            "current_version": str(version.Version(current)),
            "previous_version": str(version.Version(previous)),
            "updated_at": updated_at.isoformat(timespec="seconds"),
            "update_notice_seen": False,
        }

        record["update_notice_seen"] = True
        version_path.write_text(json.dumps(record), encoding="utf-8")
        unchanged = version_path.read_bytes()
        monkeypatch.setattr(version.time, "time", lambda: 1800000200.0)
        with monkeypatch.context() as restart:
            restart.setattr(version.os, "replace", pytest.fail)
            version.record_startup_version()
        assert version_path.read_bytes() == unchanged


@pytest.mark.parametrize(
    "content",
    [
        "{",
        "null",
        "[]",
        "{}",
        '{"current_version": 1}',
        '{"current_version": "invalid", "updated_at": "2026-12-09T22:30:00+08:00"}',
    ],
)
def test_invalid_record_is_preserved(version_path, content):
    version_path.parent.mkdir()
    version_path.write_text(content, encoding="utf-8")
    with pytest.raises(ValueError):
        version.record_startup_version()
    assert version_path.read_text(encoding="utf-8") == content


def test_version_store_json_round_trip():
    record = version.VersionStore(
        current_version=version.Version("v3.4.2"),
        previous_version=version.Version("3.4.1"),
        updated_at=datetime.fromisoformat("2026-12-09T22:30:00+08:00"),
        update_notice_seen=True,
    )
    restored = version.VersionStore.model_validate_json(record.model_dump_json())
    assert restored == record
    assert isinstance(restored.current_version, version.Version)
    assert isinstance(restored.previous_version, version.Version)


def test_save_creates_record_and_persists_seen_flag_without_changing_history(
    version_path,
):
    record = version.VersionStore(
        current_version=version.Version("3.4.2"),
        previous_version=version.Version("3.4.1"),
        updated_at=datetime.fromisoformat("2026-12-09T22:30:00+08:00"),
    )
    record.save()
    original = json.loads(version_path.read_text(encoding="utf-8"))

    record.update_notice_seen = True
    record.save()

    assert json.loads(version_path.read_text(encoding="utf-8")) == {
        **original,
        "update_notice_seen": True,
    }
    assert (
        version.VersionStore.model_validate_json(
            version_path.read_text(encoding="utf-8")
        )
        == record
    )


def test_equivalent_version_keeps_seen_flag_and_timestamp(version_path, monkeypatch):
    version.record_startup_version()
    record = json.loads(version_path.read_text(encoding="utf-8"))
    record["update_notice_seen"] = True
    version_path.write_text(json.dumps(record), encoding="utf-8")
    unchanged = version_path.read_bytes()
    monkeypatch.setattr(version, "VERSION", "3.4.2")

    version.record_startup_version()

    assert version_path.read_bytes() == unchanged


def test_failed_replace_preserves_record_and_cleans_temporary_file(
    version_path, monkeypatch
):
    version.record_startup_version()
    original = version_path.read_bytes()
    monkeypatch.setattr(version, "VERSION", "v3.5.0")

    def fail_replace(*args):
        raise OSError("replacement failed")

    monkeypatch.setattr(version.os, "replace", fail_replace)
    with pytest.raises(OSError, match="replacement failed"):
        version.record_startup_version()
    assert version_path.read_bytes() == original
    assert list(version_path.parent.iterdir()) == [version_path]


@pytest.mark.parametrize("write_fails", [False, True])
def test_child_records_version_before_launcher_starts(
    version_path, monkeypatch, write_fails
):
    from core import child

    logger = Mock()
    monkeypatch.setattr(child, "_install_child_signal_handlers", Mock())
    monkeypatch.setattr("core.utils.path_utils.init_paths", Mock())
    monkeypatch.setattr(
        "core.utils.path_utils.get_data_path", lambda: version_path.parent
    )
    monkeypatch.setattr("core.logging_manager.get_logger", lambda *args: logger)

    async def start():
        if write_fails:
            logger.exception.assert_called_once_with(
                "Failed to record KiraAI startup version"
            )
        else:
            assert json.loads(version_path.read_text(encoding="utf-8"))[
                "current_version"
            ] == str(version.Version(version.VERSION))

    launcher = SimpleNamespace(start=AsyncMock(side_effect=start))
    monkeypatch.setattr("core.launcher.KiraLauncher", lambda **kwargs: launcher)
    if write_fails:
        monkeypatch.setattr(
            version, "record_startup_version", Mock(side_effect=OSError("disk full"))
        )

    child.run_child(
        SimpleNamespace(
            env=None,
            telemetry_server=None,
            data_dir=str(version_path.parent),
            webui_dir=None,
            disable_webui_auth=False,
            ignore_webui_version_check=False,
        )
    )

    launcher.start.assert_awaited_once()
    if not write_fails:
        logger.exception.assert_not_called()
