"""Plugin-owned public loggers retain native logging behavior."""

import asyncio
import json
import logging
import sys
from types import ModuleType

import pytest

import core.logging_manager as logging_manager
import core.plugin as public_api
from core.plugin import builtin_plugins, registry
from core.plugin import manager as manager_module


@pytest.fixture
def isolated_plugins(tmp_path, monkeypatch):
    for name in (
        "_plugin_classes",
        "_plugin_manifests",
        "_plugin_module_dirs",
        "_plugin_module_paths",
        "_module_to_plugin",
        "_plugin_schemas",
        "_plugin_components",
        "_plugin_load_errors",
        "_plugin_infos",
    ):
        monkeypatch.setattr(registry, name, {})
    monkeypatch.setattr(manager_module, "PLUGIN_CONFIG_DIR", tmp_path / "config")
    monkeypatch.setattr(manager_module, "PLUGIN_STATE_FILE", tmp_path / "state.json")
    cache = logging_manager.LogCacheManager()
    monkeypatch.setattr(logging_manager, "log_cache_manager", cache)
    monkeypatch.setattr(logging_manager, "_created_by_get_logger", set())
    monkeypatch.setattr(logging_manager, "logger_color_mapping", {})
    old_names = set(logging.Logger.manager.loggerDict)
    yield cache
    for name in set(logging.Logger.manager.loggerDict) - old_names:
        entry = logging.Logger.manager.loggerDict.pop(name)
        if isinstance(entry, logging.Logger):
            entry.handlers.clear()


def import_logger(monkeypatch, name, path, source="from core.plugin import logger"):
    module = ModuleType(name)
    module.__file__ = str(path)
    monkeypatch.setitem(sys.modules, name, module)
    exec(compile(source, str(path), "exec"), module.__dict__)
    return module


def test_distinct_plugins_and_nested_helpers_receive_owned_loggers(
    tmp_path, monkeypatch, isolated_plugins
):
    registry._plugin_module_paths.update(
        {
            "logging_first": tmp_path / "first-folder",
            "logging_second": tmp_path / "second-folder",
        }
    )
    first = import_logger(
        monkeypatch, "plugins.first.main", tmp_path / "first-folder/main.py"
    )
    helper = import_logger(
        monkeypatch,
        "plugins.first.helpers.jobs",
        tmp_path / "first-folder/helpers/jobs.py",
    )
    second = import_logger(
        monkeypatch, "plugins.second.main", tmp_path / "second-folder/main.py"
    )
    assert first.logger.name == "plugin.logging_first"
    assert helper.logger is first.logger
    assert second.logger.name == "plugin.logging_second"
    assert first.logger is not second.logger
    assert isinstance(first.logger, logging.Logger)
    first.logger.info("first %s", "message")
    second.logger.warning("second message")
    assert [(row["name"], row["message"]) for row in isolated_plugins.get_cache()] == [
        ("plugin.logging_first", "first message"),
        ("plugin.logging_second", "second message"),
    ]


def test_module_access_preserves_traceback_and_native_call_site(
    tmp_path, monkeypatch, isolated_plugins
):
    root = tmp_path / "owner"
    registry._plugin_module_paths["logging_exception"] = root
    module = import_logger(
        monkeypatch,
        "plugins.logging_exception.main",
        root / "main.py",
        """
import core.plugin as api
logger = api.logger
try:
    raise ValueError("plugin failure")
except ValueError:
    logger.exception("operation failed")
""",
    )
    assert module.logger.name == "plugin.logging_exception"
    message = isolated_plugins.get_cache()[-1]["message"]
    assert "Traceback (most recent call last)" in message
    assert "ValueError: plugin failure" in message
    assert str(root / "main.py") in message


def test_unowned_callers_keep_default_and_explicit_factory(isolated_plugins):
    assert public_api.logger.name == "plugin"
    assert public_api.get_logger is logging_manager.get_logger
    with pytest.raises(AttributeError, match="missing_plugin_attribute"):
        _ = public_api.missing_plugin_attribute


PLUGIN_SOURCE = """
from core.plugin import BasePlugin, logger
from .helper import logger as helper_logger
logger.info("imported")

class LoggingPlugin(BasePlugin):
    async def initialize(self):
        assert logger is helper_logger
        self.logger = logger
        logger.info("initialized")

    async def terminate(self):
        pass
"""


@pytest.mark.parametrize("builtin", [False, True])
def test_loader_resolves_manifest_id_before_import_and_reuses_logger_after_reload(
    tmp_path, monkeypatch, isolated_plugins, builtin
):
    root = tmp_path / "plugins"
    folder = root / "logging_folder"
    folder.mkdir(parents=True)
    (folder / "manifest.json").write_text(
        json.dumps({"plugin_id": "logging_manifest_id"}), encoding="utf-8"
    )
    (folder / "main.py").write_text(PLUGIN_SOURCE, encoding="utf-8")
    (folder / "helper.py").write_text(
        "from core.plugin import logger\n", encoding="utf-8"
    )
    prefix = (
        "core.plugin.builtin_plugins.logging_folder"
        if builtin
        else "plugins.logging_folder"
    )
    monkeypatch.setattr(
        manager_module, "BUILTIN_PLUGINS_DIR", root if builtin else tmp_path / "builtin"
    )
    monkeypatch.setattr(builtin_plugins, "__path__", [str(root)])
    manager = manager_module.PluginManager()
    manager.plugin_dir = root

    async def run():
        if builtin:
            await manager._discover_builtin_plugins()
            await manager.init_plugin("logging_manifest_id")
        else:
            assert await manager.load_plugin_from_dir(folder) == "logging_manifest_id"
        instance = manager.get_plugin_inst("logging_manifest_id")
        assert instance.logger.name == "plugin.logging_manifest_id"
        original = instance.logger
        await manager.terminate("logging_manifest_id")
        manager._cleanup_plugin_modules("logging_manifest_id")
        if builtin:
            await manager._discover_builtin_plugins()
            await manager.init_plugin("logging_manifest_id")
        else:
            assert await manager.load_plugin_from_dir(folder) == "logging_manifest_id"
        assert manager.get_plugin_inst("logging_manifest_id").logger is original
        await manager.terminate("logging_manifest_id")

    try:
        asyncio.run(run())
        logs = isolated_plugins.get_cache()
        assert len(logs) == 4
        assert {row["name"] for row in logs} == {"plugin.logging_manifest_id"}
    finally:
        for name in list(sys.modules):
            if name == prefix or name.startswith(prefix + "."):
                sys.modules.pop(name, None)
