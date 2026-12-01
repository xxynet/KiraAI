import asyncio
import json

import pytest

from core.plugin import manager as manager_module
from core.plugin import registry
from core.plugin.handlers import EventType, event_handler_reg

PLUGIN_ID = "multi_file_reload_plugin"


def _write_plugin(plugin_root, helper_source: str, main_source: str) -> None:
    plugin_root.mkdir(parents=True, exist_ok=True)
    (plugin_root / "manifest.json").write_text(
        json.dumps({"plugin_id": PLUGIN_ID}), encoding="utf-8"
    )
    (plugin_root / "hooks.py").write_text(helper_source, encoding="utf-8")
    (plugin_root / "main.py").write_text(main_source, encoding="utf-8")


@pytest.mark.parametrize("prepare_reload", [False, True])
def test_loading_updated_multifile_plugin_evicts_helpers_and_old_hooks(
    tmp_path, monkeypatch, prepare_reload
):
    monkeypatch.setattr(registry, "_plugin_classes", {})
    monkeypatch.setattr(registry, "_plugin_components", {})
    monkeypatch.setattr(registry, "_plugin_load_errors", {})
    monkeypatch.setattr(registry, "_plugin_manifests", {})
    monkeypatch.setattr(registry, "_plugin_module_dirs", {})
    monkeypatch.setattr(registry, "_plugin_module_paths", {})
    monkeypatch.setattr(registry, "_plugin_schemas", {})
    monkeypatch.setattr(registry, "_plugin_infos", {})
    monkeypatch.setattr(registry, "_module_to_plugin", {})
    monkeypatch.setattr(event_handler_reg, "_handlers", {})
    monkeypatch.setattr(manager_module, "PLUGIN_CONFIG_DIR", tmp_path / "config")

    plugins_dir = tmp_path / "plugins"
    plugin_root = plugins_dir / PLUGIN_ID
    helper_v1 = """
from core.plugin import on


class HookMixin:
    @on.im_message()
    async def handle_message(self, event):
        self.calls = getattr(self, "calls", 0) + 1
        self.handled_version = "v1"
"""
    main_v1 = """
from core.plugin.base import BasePlugin
from .hooks import HookMixin


class TestPlugin(HookMixin, BasePlugin):
    generation = "v1"

    async def initialize(self):
        pass

    async def terminate(self):
        pass
"""
    _write_plugin(plugin_root, helper_v1, main_v1)

    async def run_test():
        manager = manager_module.PluginManager()
        manager.plugin_dir = plugins_dir
        assert await manager.load_plugin_from_dir(plugin_root) == PLUGIN_ID

        helper_v2 = """
from core.plugin import on

NEW_MARKER = "v2"


class HookMixin:
    @on.im_message()
    async def handle_message(self, event):
        self.calls = getattr(self, "calls", 0) + 1
        self.handled_version = NEW_MARKER
"""
        main_v2 = """
from core.plugin.base import BasePlugin
from .hooks import HookMixin, NEW_MARKER


class TestPlugin(HookMixin, BasePlugin):
    generation = NEW_MARKER

    async def initialize(self):
        pass

    async def terminate(self):
        pass
"""
        _write_plugin(plugin_root, helper_v2, main_v2)

        try:
            for _ in range(2):
                old_instance = manager.get_plugin_inst(PLUGIN_ID)
                if prepare_reload:
                    await manager.prepare_plugin_reload(PLUGIN_ID)

                assert await manager.load_plugin_from_dir(plugin_root) == PLUGIN_ID
                instance = manager.get_plugin_inst(PLUGIN_ID)
                assert instance is not old_instance
                assert instance.generation == "v2"

                hooks = registry._plugin_components[PLUGIN_ID].hooks
                handlers = event_handler_reg.get_handlers(EventType.ON_IM_MESSAGE)
                assert len(hooks) == len(handlers) == 1
                assert handlers[0] is hooks[0]
                assert handlers[0].handler.__self__ is instance
                old_calls = getattr(old_instance, "calls", 0)
                await handlers[0].exec_handler(None)
                assert instance.handled_version == "v2"
                assert instance.calls == 1
                assert getattr(old_instance, "calls", 0) == old_calls
        finally:
            await manager.terminate(PLUGIN_ID)
            manager._cleanup_plugin_modules(PLUGIN_ID)

    asyncio.run(run_test())


@pytest.mark.parametrize("reload_method", ["load_plugin_from_dir", "reload"])
@pytest.mark.parametrize("fail_import", [False, True])
def test_repeated_loading_cleans_old_hooks(
    tmp_path, monkeypatch, reload_method, fail_import
):
    for name in (
        "_plugin_classes",
        "_plugin_components",
        "_plugin_load_errors",
        "_plugin_manifests",
        "_plugin_module_dirs",
        "_plugin_module_paths",
        "_plugin_schemas",
        "_plugin_infos",
        "_module_to_plugin",
    ):
        monkeypatch.setattr(registry, name, {})
    monkeypatch.setattr(event_handler_reg, "_handlers", {})
    monkeypatch.setattr(manager_module, "PLUGIN_CONFIG_DIR", tmp_path / "config")

    plugin_root = tmp_path / "plugins" / PLUGIN_ID
    main_source = """
from core.plugin import BasePlugin, on


class TestPlugin(BasePlugin):
    calls = 0
    terminations = 0

    async def initialize(self):
        pass

    async def terminate(self):
        self.terminations += 1

    @on.im_message()
    async def handle_message(self, event):
        self.calls += 1
"""
    _write_plugin(plugin_root, "", main_source)

    async def run_test():
        manager = manager_module.PluginManager()
        manager.plugin_dir = plugin_root.parent
        instances = []

        async def load_again():
            if reload_method == "reload":
                await manager.reload(PLUGIN_ID)
            else:
                await manager.load_plugin_from_dir(plugin_root, auto_install=False)

        try:
            assert (
                await manager.load_plugin_from_dir(plugin_root, auto_install=False)
                == PLUGIN_ID
            )
            for generation in range(3):
                if generation:
                    await load_again()
                instance = manager.get_plugin_inst(PLUGIN_ID)
                assert instance is not None
                assert all(instance is not old for old in instances)
                instances.append(instance)

                hooks = registry._plugin_components[PLUGIN_ID].hooks
                handlers = event_handler_reg.get_handlers(EventType.ON_IM_MESSAGE)
                assert len(hooks) == len(handlers) == 1
                assert handlers[0] is hooks[0]
                assert handlers[0].handler.__self__ is instance
                await handlers[0].exec_handler(None)
                assert [old.calls for old in instances] == [1] * len(instances)
                assert [old.terminations for old in instances] == (
                    [1] * generation + [0]
                )

            if fail_import:
                (plugin_root / "main.py").write_text(
                    'raise RuntimeError("reload import failed")\n', encoding="utf-8"
                )
                await load_again()
                assert manager.get_plugin_inst(PLUGIN_ID) is None
                assert not event_handler_reg.get_handlers(EventType.ON_IM_MESSAGE)
                assert registry._plugin_load_errors[PLUGIN_ID]["error"] == (
                    "Import error: reload import failed"
                )
                assert all(old.terminations == 1 for old in instances)
        finally:
            await manager.terminate(PLUGIN_ID)
            manager._cleanup_plugin_modules(PLUGIN_ID)

    asyncio.run(run_test())
