import base64
import importlib
import json
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from fastapi import FastAPI, HTTPException, UploadFile
from PIL import Image
from sqlalchemy import text

from core.config import config_loader
from core.db import migrate_to_db
from core.db.db_mgr import DatabaseManager
from core.db.service import DatabaseService
from core.persona import reference_image
from core.persona.model import PersonaInfo
from core.persona.persona_manager import PersonaManager
from core.tag import TagSet
from core.workflow.src.im.message_delivery import MessageDeliveryService
from webui.routes.auth import require_auth
from webui.routes.personas import PersonasRoutes

image_generation = importlib.import_module("core.plugin.builtin_plugins.kira-ai.image_generation")


def image_bytes(image_format="PNG", color="red"):
    output = BytesIO()
    Image.new("RGB", (16, 16), color).save(output, format=image_format)
    return output.getvalue()


@pytest.fixture
async def image_manager(tmp_path, monkeypatch):
    monkeypatch.setattr(reference_image, "get_data_path", lambda: tmp_path / "data")
    database = DatabaseManager("sqlite+aiosqlite:///:memory:")
    await database.init()
    service = DatabaseService(database)
    await service.init_tables()
    manager = PersonaManager(service)
    await manager.create_persona(PersonaInfo(id="p1", name="First", content="Original"))
    await manager.create_persona(PersonaInfo(id="p2", name="Second", content="Other"))
    yield manager
    await database.dispose()


@pytest.mark.anyio
async def test_reference_image_replacement_preserves_extension_and_isolates_personas(image_manager):
    manager = image_manager
    original = await manager.set_reference_image("p1", image_bytes(), "portrait.PNG")
    other = await manager.set_reference_image("p2", image_bytes(), "other.png")
    assert original.name == "p1.PNG"
    assert original.parent.name == "selfie_refs"
    assert original.read_bytes() == image_bytes()
    replacement = await manager.set_reference_image("p1", image_bytes("JPEG"), "replacement.jpeg")
    assert replacement.name == "p1.jpeg"
    assert not original.exists()
    assert other.exists()
    assert await manager.get_reference_image("p1") == replacement
    assert (await manager.get_persona("p1")).content == "Original"
    await manager.set_active_persona("p1")
    assert await manager.get_reference_image() == replacement


@pytest.mark.anyio
async def test_reference_image_same_extension_replaces_bytes(image_manager):
    first = await image_manager.set_reference_image("p1", image_bytes(), "first.png")
    replacement_bytes = image_bytes(color="blue")
    second = await image_manager.set_reference_image("p1", replacement_bytes, "second.png")
    assert first == second
    assert second.read_bytes() == replacement_bytes
    assert list(second.parent.iterdir()) == [second]


@pytest.mark.anyio
async def test_reference_image_delete_and_active_persona_guard(image_manager):
    path = await image_manager.set_reference_image("p1", image_bytes(), "portrait.png")
    await image_manager.set_active_persona("p1")
    with pytest.raises(ValueError, match="active persona"):
        await image_manager.delete_persona("p1")
    assert path.exists()
    await image_manager.set_active_persona("p2")
    assert await image_manager.delete_persona("p1")
    assert not path.exists()
    assert await image_manager.get_reference_image("p1") is None


@pytest.mark.anyio
async def test_missing_persona_image_cannot_be_saved(image_manager):
    assert await image_manager.get_reference_image("missing") is None
    assert await image_manager.get_reference_image("p1") is None
    with pytest.raises(LookupError):
        await image_manager.set_reference_image("missing", image_bytes(), "image.png")


@pytest.mark.anyio
@pytest.mark.parametrize("filename,content", [
    ("image.svg", b"<svg></svg>"),
    ("image.gif", image_bytes("GIF")),
    ("image.GIF", image_bytes("GIF")),
    ("image.png", image_bytes("GIF")),
    ("image.webp", image_bytes("GIF")),
    ("image.png", b"not an image"),
    ("image.png", b""),
])
async def test_invalid_upload_keeps_existing_image(image_manager, filename, content):
    original = await image_manager.set_reference_image("p1", image_bytes(), "original.png")
    with pytest.raises(ValueError):
        await image_manager.set_reference_image("p1", content, filename)
    assert original.read_bytes() == image_bytes()
    assert list(original.parent.iterdir()) == [original]


@pytest.mark.parametrize("persona_id", ["../outside", "a/b", "a\\b", "p1:stream", "..", "CON", "CON.txt", "NUL", "trailing."])
def test_reference_image_rejects_unsafe_ids(tmp_path, monkeypatch, persona_id):
    monkeypatch.setattr(reference_image, "get_data_path", lambda: tmp_path)
    with pytest.raises(ValueError):
        reference_image.save_reference_image(persona_id, image_bytes(), "image.png")
    assert not list(tmp_path.iterdir())


@pytest.mark.anyio
async def test_reference_image_api_auth_upload_preview_and_errors(image_manager, monkeypatch):
    app = FastAPI()
    PersonasRoutes(app, SimpleNamespace(persona_manager=image_manager)).register()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        endpoint = "/api/personas/p1/reference-image"
        assert (await client.get(endpoint)).status_code == 401
        assert (await client.put(endpoint, files={"file": ("image.png", image_bytes(), "image/png")})).status_code == 401
        app.dependency_overrides[require_auth] = lambda: "admin"
        assert (await client.get(endpoint)).status_code == 404
        response = await client.put(endpoint, files={"file": ("portrait.PNG", image_bytes(), "image/png")})
        assert response.status_code == 200
        assert response.json() == {"filename": "p1.PNG"}
        preview = await client.get(endpoint)
        assert preview.status_code == 200
        assert preview.content == image_bytes()
        assert preview.headers["content-type"] == "image/png"
        assert preview.headers["cache-control"] == "no-store"
        invalid = await client.put(endpoint, files={"file": ("invalid.png", b"invalid", "image/png")})
        assert invalid.status_code == 400
        missing = await client.put("/api/personas/missing/reference-image", files={"file": ("image.png", image_bytes(), "image/png")})
        assert missing.status_code == 404
        monkeypatch.setattr("webui.routes.personas.MAX_REFERENCE_IMAGE_BYTES", 4)
        oversized = await client.put(endpoint, files={"file": ("image.png", image_bytes(), "image/png")})
        assert oversized.status_code == 413
        assert (await client.get(endpoint)).content == image_bytes()

@pytest.mark.anyio
@pytest.mark.parametrize("extension,image_format", [(".jpg", "JPEG"), (".webp", "WEBP")])
async def test_reference_image_supported_formats(image_manager, extension, image_format):
    data = image_bytes(image_format)
    path = await image_manager.set_reference_image("p1", data, "portrait" + extension)
    assert path.name == "p1" + extension
    assert path.read_bytes() == data


@pytest.mark.anyio
async def test_reference_image_failed_write_preserves_original(image_manager, monkeypatch):
    original = await image_manager.set_reference_image("p1", image_bytes(), "original.png")

    def fail_replace(*args):
        raise OSError("Simulated write failure")

    monkeypatch.setattr(reference_image.os, "replace", fail_replace)
    with pytest.raises(OSError, match="Simulated"):
        await image_manager.set_reference_image("p1", image_bytes("JPEG"), "replacement.jpg")
    assert original.read_bytes() == image_bytes()
    assert list(original.parent.iterdir()) == [original]

@pytest.mark.anyio
async def test_reference_image_path_persisted_and_crud_preserves_it(image_manager):
    path = await image_manager.set_reference_image("p1", image_bytes(), "portrait.PNG")
    expected = "selfie_refs/p1.PNG"
    assert (await image_manager.db.get_persona("p1"))["reference_image_path"] == expected
    await image_manager.update_persona(PersonaInfo(id="p1", name="Renamed", content="Updated", format="markdown"))
    assert (await image_manager.get_persona("p1")).reference_image_path == expected
    assert next(p for p in await image_manager.list_personas() if p.id == "p1").reference_image_path == expected
    await image_manager.set_active_persona("p1")
    assert (await image_manager.get_active_persona()).reference_image_path == expected
    assert await image_manager.get_reference_image() == path
    fresh_manager = PersonaManager(image_manager.db)
    assert await fresh_manager.get_reference_image("p1") == path
    routes = PersonasRoutes(None, SimpleNamespace(persona_manager=fresh_manager))
    assert (await routes.get_persona("p1")).reference_image_path == expected
    assert (await routes.get_active_persona()).reference_image_path == expected
    assert next(p for p in await routes.list_personas() if p.id == "p1").reference_image_path == expected


@pytest.mark.anyio
async def test_reference_image_operations_do_not_scan_directory(image_manager, monkeypatch):
    path = await image_manager.set_reference_image("p1", image_bytes(), "portrait.png")

    def forbid_scan(*args):
        raise AssertionError("Reference image operations must not scan directories")

    monkeypatch.setattr(Path, "iterdir", forbid_scan)
    assert await image_manager.get_reference_image("p1") == path
    replacement = await image_manager.set_reference_image("p1", image_bytes("JPEG"), "portrait.jpg")
    assert not path.exists()
    assert await image_manager.get_reference_image("p1") == replacement
    assert (await image_manager.get_persona("p1")).reference_image_path == "selfie_refs/p1.jpg"
    assert await image_manager.delete_persona("p1")
    assert not replacement.exists()


@pytest.mark.anyio
async def test_reference_image_missing_file_has_no_directory_fallback(image_manager):
    path = await image_manager.set_reference_image("p1", image_bytes(), "portrait.png")
    path.unlink()
    (path.parent / "p1.jpg").write_bytes(image_bytes("JPEG"))
    assert await image_manager.get_reference_image("p1") is None
    assert (await image_manager.get_persona("p1")).reference_image_path == "selfie_refs/p1.png"


@pytest.mark.anyio
@pytest.mark.parametrize("extension,image_format", [(".png", "PNG"), (".jpg", "JPEG")])
@pytest.mark.parametrize("old_extension", [".png", ".PNG"])
async def test_reference_image_failed_database_update_restores_old_file(image_manager, monkeypatch, extension, image_format, old_extension):
    path = await image_manager.set_reference_image("p1", image_bytes(), "old" + old_extension)

    async def fail_update(*args, **kwargs):
        raise RuntimeError("Simulated database failure")

    monkeypatch.setattr(image_manager.db, "update_persona", fail_update)
    with pytest.raises(RuntimeError, match="database failure"):
        await image_manager.set_reference_image("p1", image_bytes(image_format, "blue"), "new" + extension)
    assert path.read_bytes() == image_bytes()
    assert list(path.parent.iterdir()) == [path]
    assert (await image_manager.get_persona("p1")).reference_image_path == "selfie_refs/p1" + old_extension


@pytest.mark.anyio
@pytest.mark.parametrize("database_result", ["success", "exception", "missing"])
async def test_reference_image_alias_preserves_image_on_replace_and_rollback(image_manager, monkeypatch, database_result):
    original_bytes = image_bytes()
    original = await image_manager.set_reference_image("p1", original_bytes, "original.png")
    save_image = reference_image.save_reference_image

    def save_with_alias(*args):
        path = save_image(*args)
        # Use real filesystem aliases to exercise identity independently of path equality.
        alias = path.parent / ".." / path.parent.name / path.name
        assert alias != path
        assert alias.samefile(path)
        return alias

    monkeypatch.setattr("core.persona.persona_manager.save_reference_image", save_with_alias)
    if database_result == "exception":
        monkeypatch.setattr(image_manager.db, "update_persona", AsyncMock(side_effect=RuntimeError("Simulated database failure")))
    elif database_result == "missing":
        monkeypatch.setattr(image_manager.db, "update_persona", AsyncMock(return_value=False))

    replacement_bytes = image_bytes(color="blue")
    if database_result == "success":
        await image_manager.set_reference_image("p1", replacement_bytes, "mismatched.jpg")
        expected_bytes = replacement_bytes
    else:
        error_type = RuntimeError if database_result == "exception" else LookupError
        with pytest.raises(error_type):
            await image_manager.set_reference_image("p1", replacement_bytes, "mismatched.jpg")
        expected_bytes = original_bytes

    assert original.read_bytes() == expected_bytes
    assert (await image_manager.get_persona("p1")).reference_image_path == "selfie_refs/p1.png"
    assert await image_manager.get_reference_image("p1") == original
    assert list(original.parent.iterdir()) == [original]


@pytest.mark.parametrize("stored_path", ["../outside.png", "selfie_refs/p2.png", "selfie_refs/p1.txt", "selfie_refs/../p1.png", "selfie_refs/p1.gif", "selfie_refs/p1.GIF"])
def test_recorded_reference_image_path_rejects_invalid_locations(stored_path):
    with pytest.raises(ValueError):
        reference_image.get_reference_image_path("p1", stored_path)


@pytest.fixture
async def legacy_image_database(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    directory = data_dir / "selfie_refs"
    directory.mkdir(parents=True)
    (directory / "p1.PNG").write_bytes(image_bytes())
    (directory / "unknown.png").write_bytes(image_bytes())
    (directory / "p2.txt").write_text("Not an image", encoding="utf-8")
    monkeypatch.setattr(reference_image, "get_data_path", lambda: data_dir)
    monkeypatch.setattr(migrate_to_db, "get_data_path", lambda: data_dir)
    database = DatabaseManager(f"sqlite+aiosqlite:///{tmp_path / 'legacy.db'}")
    await database.init()
    async with database.engine.begin() as conn:
        await conn.execute(text("CREATE TABLE personas (id TEXT PRIMARY KEY, name TEXT NOT NULL, format TEXT NOT NULL, content TEXT NOT NULL, created_at BIGINT NOT NULL, is_active BOOLEAN)"))
        await conn.execute(text("INSERT INTO personas VALUES ('p1', 'First', 'text', 'Original', 1, 1), ('p2', 'Second', 'text', 'Other', 2, 0)"))
    yield DatabaseService(database), directory
    await database.dispose()


@pytest.mark.anyio
async def test_reference_image_schema_migration_does_not_scan_or_backfill(legacy_image_database, monkeypatch):
    service, directory = legacy_image_database

    def forbid_scan(*args):
        raise AssertionError("Intermediate selfie_refs files must not be scanned")

    monkeypatch.setattr(Path, "iterdir", forbid_scan)
    await migrate_to_db.migrate_persona_reference_image_path(service)
    await migrate_to_db.migrate_persona_reference_image_path(service)
    await migrate_to_db.migrate_persona_chat_rules(service)
    first = await service.get_persona("p1")
    assert first["content"] == "Original"
    assert first["is_active"] is True
    assert first["reference_image_path"] is None
    assert (await service.get_persona("p2"))["reference_image_path"] is None
    assert (directory / "p1.PNG").read_bytes() == image_bytes()
    assert await PersonaManager(service).get_reference_image("p1") is None


@pytest.fixture
def legacy_selfie_config(tmp_path, monkeypatch):
    config_path = tmp_path / "system_config.json"
    monkeypatch.setattr(config_loader, "CONFIG_PATH", config_path)
    monkeypatch.setattr(migrate_to_db, "get_data_path", lambda: tmp_path / "data")

    def create(path):
        config_path.write_text(json.dumps({
            "bot_config": {"selfie": {"path": path}, "agent": {"max_tool_loop": 5}},
        }), encoding="utf-8")
        return config_loader.KiraConfig(default_config={"bot_config": {}}), config_path

    return create


@pytest.mark.anyio
@pytest.mark.parametrize("path_style", ["absolute", "relative", "data_prefix", "backslashes"])
async def test_configured_selfie_migration_copies_to_active_persona_once(
    image_manager, legacy_selfie_config, tmp_path, monkeypatch, path_style,
):
    source = tmp_path / "data" / "old" / "portrait.PNG"
    source.parent.mkdir(parents=True)
    source.write_bytes(image_bytes())
    configured_path = {
        "absolute": str(source), "relative": "old/portrait.PNG",
        "data_prefix": "data/old/portrait.PNG", "backslashes": r"data\old\portrait.PNG",
    }[path_style]
    config, config_path = legacy_selfie_config(configured_path)
    await image_manager.set_active_persona("p2")

    def forbid_scan(*args):
        raise AssertionError("Legacy config migration must not scan selfie_refs")

    monkeypatch.setattr(Path, "iterdir", forbid_scan)
    await migrate_to_db.migrate_selfie_reference_image(image_manager, config)
    expected_path = source.parent.parent / "selfie_refs" / "p2.PNG"
    assert source.read_bytes() == image_bytes()
    assert expected_path.read_bytes() == image_bytes()
    assert (await image_manager.get_persona("p2")).reference_image_path == "selfie_refs/p2.PNG"
    assert (await image_manager.get_persona("p1")).reference_image_path is None
    assert (await image_manager.get_persona("p2")).content == "Other"
    assert await image_manager.get_reference_image() == expected_path
    saved_config = json.loads(config_path.read_text(encoding="utf-8"))
    assert saved_config == {"bot_config": {"agent": {"max_tool_loop": 5}}}
    assert "selfie" not in config["bot_config"]
    await image_manager.set_active_persona("p1")
    await migrate_to_db.migrate_selfie_reference_image(image_manager, config)
    assert (await image_manager.get_persona("p1")).reference_image_path is None


@pytest.mark.anyio
@pytest.mark.parametrize("extension,image_format", [(".jpg", "JPEG"), (".WebP", "WEBP")])
async def test_configured_selfie_migration_preserves_original_extension(
    image_manager, legacy_selfie_config, tmp_path, extension, image_format,
):
    source = tmp_path / ("portrait" + extension)
    source.write_bytes(image_bytes(image_format))
    config, _ = legacy_selfie_config(str(source))
    await image_manager.set_active_persona("p1")
    await migrate_to_db.migrate_selfie_reference_image(image_manager, config)
    path = await image_manager.get_reference_image()
    assert path.name == "p1" + extension
    assert path.read_bytes() == source.read_bytes()


@pytest.mark.anyio
async def test_configured_selfie_migration_preserves_existing_persona_reference(
    image_manager, legacy_selfie_config, tmp_path, monkeypatch,
):
    existing = await image_manager.set_reference_image("p1", image_bytes("JPEG"), "selected.jpg")
    await image_manager.set_active_persona("p1")
    config, config_path = legacy_selfie_config(str(tmp_path / "missing-old.png"))

    def forbid_read(*args):
        raise AssertionError("Existing persona selection must take precedence")

    monkeypatch.setattr(migrate_to_db, "_read_configured_selfie_image", forbid_read)
    await migrate_to_db.migrate_selfie_reference_image(image_manager, config)
    assert await image_manager.get_reference_image() == existing
    assert existing.read_bytes() == image_bytes("JPEG")
    assert "selfie" not in json.loads(config_path.read_text())["bot_config"]


@pytest.mark.anyio
@pytest.mark.parametrize("source_state", ["missing", "invalid", "database_failure", "write_failure"])
async def test_configured_selfie_migration_failure_preserves_source_and_can_retry(
    image_manager, legacy_selfie_config, tmp_path, monkeypatch, source_state,
):
    source = tmp_path / "portrait.png"
    if source_state != "missing":
        source.write_bytes(b"invalid" if source_state == "invalid" else image_bytes())
    config, config_path = legacy_selfie_config(str(source))
    await image_manager.set_active_persona("p1")
    original_update = image_manager.db.update_persona
    original_replace = reference_image.os.replace

    async def fail_update(*args, **kwargs):
        raise RuntimeError("Simulated database failure")

    def fail_replace(*args):
        raise OSError("Simulated write failure")

    if source_state == "database_failure":
        monkeypatch.setattr(image_manager.db, "update_persona", fail_update)
    elif source_state == "write_failure":
        monkeypatch.setattr(reference_image.os, "replace", fail_replace)
    await migrate_to_db.migrate_selfie_reference_image(image_manager, config)
    assert config["bot_config"]["selfie"]["path"] == str(source)
    assert json.loads(config_path.read_text())["bot_config"]["selfie"]["path"] == str(source)
    assert (await image_manager.get_persona("p1")).reference_image_path is None
    if source_state != "missing":
        assert source.read_bytes() == (b"invalid" if source_state == "invalid" else image_bytes())
    source.write_bytes(image_bytes())
    monkeypatch.setattr(image_manager.db, "update_persona", original_update)
    monkeypatch.setattr(reference_image.os, "replace", original_replace)
    await migrate_to_db.migrate_selfie_reference_image(image_manager, config)
    assert (await image_manager.get_reference_image()).read_bytes() == source.read_bytes()
    assert "selfie" not in config["bot_config"]


@pytest.mark.anyio
async def test_configured_selfie_migration_cleanup_failure_retries_without_copy(
    image_manager, legacy_selfie_config, tmp_path, monkeypatch,
):
    source = tmp_path / "portrait.png"
    source.write_bytes(image_bytes())
    config, config_path = legacy_selfie_config(str(source))
    await image_manager.set_active_persona("p1")
    original_save = config_loader.KiraConfig.save_config

    def fail_save(self, **kwargs):
        raise OSError("Simulated config save failure")

    monkeypatch.setattr(config_loader.KiraConfig, "save_config", fail_save)
    await migrate_to_db.migrate_selfie_reference_image(image_manager, config)
    migrated = await image_manager.get_reference_image()
    assert migrated.read_bytes() == source.read_bytes()
    assert config["bot_config"]["selfie"]["path"] == str(source)
    assert json.loads(config_path.read_text())["bot_config"]["selfie"]["path"] == str(source)

    def forbid_read(*args):
        raise AssertionError("Retry must not copy a persisted reference again")

    monkeypatch.setattr(migrate_to_db, "_read_configured_selfie_image", forbid_read)
    monkeypatch.setattr(config_loader.KiraConfig, "save_config", original_save)
    await migrate_to_db.migrate_selfie_reference_image(image_manager, config)
    assert "selfie" not in json.loads(config_path.read_text())["bot_config"]
    assert await image_manager.get_reference_image() == migrated


@pytest.mark.anyio
async def test_configured_selfie_migration_waits_for_active_persona(
    image_manager, legacy_selfie_config, tmp_path,
):
    source = tmp_path / "portrait.png"
    source.write_bytes(image_bytes())
    config, _ = legacy_selfie_config(str(source))
    await migrate_to_db.migrate_selfie_reference_image(image_manager, config)
    assert config["bot_config"]["selfie"]["path"] == str(source)
    assert (await image_manager.get_persona("p1")).reference_image_path is None
    await image_manager.set_active_persona("p1")
    await migrate_to_db.migrate_selfie_reference_image(image_manager, config)
    assert (await image_manager.get_persona("p1")).reference_image_path == "selfie_refs/p1.png"


@pytest.mark.anyio
async def test_configured_selfie_migration_works_after_default_persona_initialization(
    image_manager, legacy_selfie_config, tmp_path,
):
    await image_manager.delete_persona("p1")
    await image_manager.delete_persona("p2")
    source = tmp_path / "portrait.png"
    source.write_bytes(image_bytes())
    config, _ = legacy_selfie_config(str(source))
    await image_manager.init_persona()
    await migrate_to_db.migrate_selfie_reference_image(image_manager, config)
    assert (await image_manager.get_active_persona()).id == "default"
    assert (await image_manager.get_reference_image()).name == "default.png"


@pytest.mark.anyio
async def test_empty_legacy_selfie_config_is_removed(image_manager, legacy_selfie_config):
    config, config_path = legacy_selfie_config(None)
    await migrate_to_db.migrate_selfie_reference_image(image_manager, config)
    assert "selfie" not in config["bot_config"]
    assert "selfie" not in json.loads(config_path.read_text())["bot_config"]


@pytest.mark.anyio
async def test_selfie_tag_uses_current_persona_reference(image_manager, monkeypatch):
    tags = importlib.import_module("core.plugin.builtin_plugins.kira-ai.tags")
    first = await image_manager.set_reference_image("p1", image_bytes(), "first.png")
    second = await image_manager.set_reference_image("p2", image_bytes("JPEG"), "second.jpg")
    client = object()
    output = tags.Image(image="https://example.invalid/result.png")
    encode = AsyncMock(return_value="cmVmZXJlbmNl")
    generate = AsyncMock(return_value=output)
    monkeypatch.setattr(image_generation, "image_to_base64", encode)
    monkeypatch.setattr(image_generation, "image_to_image", generate)
    tag = tags.SelfieTag(SimpleNamespace(
        persona_mgr=image_manager,
        provider_mgr=SimpleNamespace(get_default_image=lambda: client),
    ))
    for persona_id, expected, mime in [("p1", first, "image/png"), ("p2", second, "image/jpeg")]:
        await image_manager.set_active_persona(persona_id)
        assert await tag.handle("the character smiling") == [output]
        encode.assert_awaited_with(str(expected))
        assert generate.await_args.args == (client, "the character smiling")
        references = generate.await_args.kwargs["image"]
        assert len(references) == 1
        reference = references[0]
        assert reference.image == "cmVmZXJlbmNl"
        assert reference.name == expected.name
        assert reference.mime == mime


@pytest.mark.anyio
@pytest.mark.parametrize("tag_name", ["selfie", "img"])
@pytest.mark.parametrize("path_style", ["absolute", "data_prefix", "data_relative", "backslashes"])
async def test_image_tags_preserve_reference_order_from_xml(
    image_manager, tmp_path, monkeypatch, tag_name, path_style,
):
    tags = importlib.import_module("core.plugin.builtin_plugins.kira-ai.tags")
    data_root = tmp_path / "custom_data"
    monkeypatch.setattr(image_generation, "get_data_path", lambda: data_root)
    persona_reference = await image_manager.set_reference_image("p1", image_bytes(), "portrait.png")
    await image_manager.set_active_persona("p1")
    extra_files = [data_root / "files" / "scene one.png", data_root / "temp" / "pose.jpg"]
    contents = [image_bytes(color="blue"), image_bytes("JPEG", color="green")]
    for target, content in zip(extra_files, contents):
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    if path_style == "absolute":
        paths = [str(target) for target in extra_files]
    else:
        paths = [target.relative_to(data_root).as_posix() for target in extra_files]
        if path_style == "data_prefix":
            paths = [f"data/{path}" for path in paths]
        elif path_style == "backslashes":
            paths = [f"data/{path}".replace("/", "\\") for path in paths]
    client = object()
    output = tags.Image(image="https://example.invalid/result.png")
    generate = AsyncMock(return_value=output)
    monkeypatch.setattr(image_generation, "image_to_image", generate)
    tag_class = tags.SelfieTag if tag_name == "selfie" else tags.ImgTag
    tag_set = TagSet()
    tag_set.register(tag_class(SimpleNamespace(
        persona_mgr=image_manager,
        provider_mgr=SimpleNamespace(get_default_image=lambda: client),
    )))
    path = f" , {paths[0]}, data/files/missing.png, , {paths[1]}, "
    actions = await MessageDeliveryService.parse_xml(
        f'<msg><{tag_name} path="{path}">the character smiling</{tag_name}></msg>', tag_set,
    )
    assert len(actions) == 1
    assert list(actions[0]) == [output]
    assert generate.await_args.args == (client, "the character smiling")
    references = generate.await_args.kwargs["image"]
    expected_contents = ([persona_reference.read_bytes()] if tag_name == "selfie" else []) + contents
    assert [base64.b64decode(reference.image) for reference in references] == expected_contents
    assert [reference.mime for reference in references] == (
        (["image/png"] if tag_name == "selfie" else []) + ["image/png", "image/jpeg"]
    )


@pytest.mark.anyio
@pytest.mark.parametrize("path", ["", " , , ", "data/files/missing.png", "data/files"])
async def test_selfie_tag_invalid_extra_paths_keep_persona_reference(
    image_manager, tmp_path, monkeypatch, path,
):
    tags = importlib.import_module("core.plugin.builtin_plugins.kira-ai.tags")
    monkeypatch.setattr(image_generation, "get_data_path", lambda: tmp_path / "data")
    (tmp_path / "data" / "files").mkdir(parents=True, exist_ok=True)
    reference = await image_manager.set_reference_image("p1", image_bytes(), "portrait.png")
    await image_manager.set_active_persona("p1")
    output = tags.Image(image="https://example.invalid/result.png")
    generate = AsyncMock(return_value=output)
    monkeypatch.setattr(image_generation, "image_to_image", generate)
    tag = tags.SelfieTag(SimpleNamespace(
        persona_mgr=image_manager,
        provider_mgr=SimpleNamespace(get_default_image=lambda: object()),
    ))
    assert await tag.handle("the character smiling", path=path) == [output]
    references = generate.await_args.kwargs["image"]
    assert len(references) == 1
    assert base64.b64decode(references[0].image) == reference.read_bytes()


@pytest.mark.anyio
@pytest.mark.parametrize("tag_name", ["selfie", "img"])
@pytest.mark.parametrize("with_valid_extras", [False, True])
@pytest.mark.parametrize("failure", ["removed", "permission", "text", "fake_png", "empty", "truncated"])
async def test_image_tags_skip_unusable_extra_references(
    image_manager, tmp_path, monkeypatch, tag_name, with_valid_extras, failure,
):
    """Bad references must not discard a reply or prevent valid image generation."""
    tags = importlib.import_module("core.plugin.builtin_plugins.kira-ai.tags")
    persona_reference = await image_manager.set_reference_image("p1", image_bytes(), "portrait.png")
    await image_manager.set_active_persona("p1")
    bad_file = tmp_path / ("bad.txt" if failure == "text" else "bad.png")
    bad_content = image_bytes(color="blue")
    if failure in {"text", "fake_png"}:
        bad_content = b"This is not an image"
    elif failure == "empty":
        bad_content = b""
    elif failure == "truncated":
        bad_content = bad_content[:50]
    bad_file.write_bytes(bad_content)
    original_encode = image_generation.image_to_base64

    async def encode(path):
        if Path(path) == bad_file:
            if failure == "removed":
                bad_file.unlink()
            elif failure == "permission":
                raise PermissionError("Reference read denied for regression test")
        return await original_encode(path)

    monkeypatch.setattr(image_generation, "image_to_base64", encode)
    warning = Mock()
    monkeypatch.setattr(image_generation.logger, "warning", warning)
    expected_contents = [persona_reference.read_bytes()] if tag_name == "selfie" else []
    paths = [str(bad_file)]
    if with_valid_extras:
        first, last = tmp_path / "first.png", tmp_path / "last.jpg"
        first_content, last_content = image_bytes(color="green"), image_bytes("JPEG", color="blue")
        first.write_bytes(first_content)
        last.write_bytes(last_content)
        paths = [str(first), *paths, str(last)]
        expected_contents.extend([first_content, last_content])
    client = object()
    output = tags.Image(image="https://example.invalid/result.png")
    generate = AsyncMock(return_value=output)
    text_generate = AsyncMock(return_value=output)
    monkeypatch.setattr(image_generation, "image_to_image", generate)
    monkeypatch.setattr(image_generation, "generate_image", text_generate)
    tag_class = tags.SelfieTag if tag_name == "selfie" else tags.ImgTag
    tag_set = TagSet()
    tag_set.register(tags.TextTag(), tag_class(SimpleNamespace(
        persona_mgr=image_manager,
        provider_mgr=SimpleNamespace(get_default_image=lambda: client),
    )))
    path_attribute = ",".join(paths)
    actions = await MessageDeliveryService.parse_xml(
        f'<msg><text>before</text><{tag_name} path="{path_attribute}">the character smiling</{tag_name}></msg>',
        tag_set,
    )
    assert len(actions) == 1
    assert len(actions[0]) == 2
    assert actions[0][0].text == "before"
    assert actions[0][1] is output
    if expected_contents:
        references = generate.await_args.kwargs["image"]
        assert [base64.b64decode(reference.image) for reference in references] == expected_contents
        text_generate.assert_not_awaited()
    else:
        generate.assert_not_awaited()
        text_generate.assert_awaited_once_with(client, "the character smiling")
    load_warnings = [args.args[0] for args in warning.call_args_list if "could not be loaded" in args.args[0]]
    assert len(load_warnings) == 1
    assert str(bad_file).replace("\\", "/") in load_warnings[0].replace("\\", "/")
    if failure == "permission":
        assert "Reference read denied for regression test" in load_warnings[0]


@pytest.mark.anyio
@pytest.mark.parametrize("tag_name", ["selfie", "img"])
async def test_image_tags_use_actual_reference_mime(image_manager, tmp_path, monkeypatch, tag_name):
    """A valid image with a misleading extension must keep its actual format."""
    tags = importlib.import_module("core.plugin.builtin_plugins.kira-ai.tags")
    await image_manager.set_reference_image("p1", image_bytes(), "portrait.png")
    await image_manager.set_active_persona("p1")
    extra_file = tmp_path / "photo.txt"
    content = image_bytes("JPEG")
    extra_file.write_bytes(content)
    output = tags.Image(image="https://example.invalid/result.png")
    generate = AsyncMock(return_value=output)
    monkeypatch.setattr(image_generation, "image_to_image", generate)
    tag_class = tags.SelfieTag if tag_name == "selfie" else tags.ImgTag
    tag = tag_class(SimpleNamespace(
        persona_mgr=image_manager,
        provider_mgr=SimpleNamespace(get_default_image=lambda: object()),
    ))
    assert await tag.handle("the character smiling", path=str(extra_file)) == [output]
    reference = generate.await_args.kwargs["image"][-1]
    assert reference.mime == "image/jpeg"
    assert base64.b64decode(reference.image) == content


@pytest.mark.anyio
@pytest.mark.parametrize("with_extra_path", [False, True])
async def test_selfie_tag_missing_reference_does_not_generate(
    image_manager, tmp_path, monkeypatch, with_extra_path,
):
    tags = importlib.import_module("core.plugin.builtin_plugins.kira-ai.tags")
    generate = AsyncMock()
    monkeypatch.setattr(image_generation, "image_to_image", generate)
    tag = tags.SelfieTag(SimpleNamespace(persona_mgr=image_manager))
    await image_manager.set_active_persona("p1")
    extra_file = tmp_path / "extra.png"
    extra_file.write_bytes(image_bytes())
    kwargs = {"path": str(extra_file)} if with_extra_path else {}
    assert await tag.handle("the character smiling", **kwargs) == []
    generate.assert_not_awaited()


@pytest.mark.anyio
async def test_remove_reference_image_clears_database_and_only_recorded_file(image_manager, monkeypatch):
    removed = await image_manager.set_reference_image("p1", image_bytes(), "portrait.PNG")
    kept = await image_manager.set_reference_image("p2", image_bytes("JPEG"), "other.jpg")
    unrecorded = removed.parent / "p1.gif"
    unrecorded.write_bytes(image_bytes("GIF"))
    await image_manager.set_active_persona("p1")

    def forbid_scan(*args):
        raise AssertionError("Removing a reference must not scan directories")

    monkeypatch.setattr(Path, "iterdir", forbid_scan)
    await image_manager.remove_reference_image("p1")
    assert not removed.exists()
    assert kept.exists()
    assert unrecorded.exists()
    assert (await image_manager.get_persona("p1")).reference_image_path is None
    assert (await image_manager.get_active_persona()).is_active is True
    assert (await image_manager.get_persona("p1")).content == "Original"
    assert await image_manager.get_reference_image() is None
    assert await PersonaManager(image_manager.db).get_reference_image("p1") is None
    await image_manager.remove_reference_image("p1")
    await image_manager.set_reference_image("p1", image_bytes(), "new.png")
    assert (await image_manager.get_reference_image()).read_bytes() == image_bytes()


@pytest.mark.anyio
async def test_remove_reference_image_missing_file_still_clears_database(image_manager):
    path = await image_manager.set_reference_image("p1", image_bytes(), "portrait.png")
    path.unlink()
    await image_manager.remove_reference_image("p1")
    assert (await image_manager.get_persona("p1")).reference_image_path is None
    with pytest.raises(LookupError):
        await image_manager.remove_reference_image("missing")


@pytest.mark.anyio
async def test_remove_reference_image_database_failure_keeps_file(image_manager, monkeypatch):
    path = await image_manager.set_reference_image("p1", image_bytes(), "portrait.png")

    async def fail_clear(*args):
        raise RuntimeError("Simulated database failure")

    monkeypatch.setattr(image_manager.db, "clear_persona_reference_image", fail_clear)
    with pytest.raises(RuntimeError, match="database failure"):
        await image_manager.remove_reference_image("p1")
    assert path.read_bytes() == image_bytes()
    assert (await image_manager.get_persona("p1")).reference_image_path == "selfie_refs/p1.png"


@pytest.mark.anyio
async def test_remove_reference_image_file_failure_restores_database(image_manager, monkeypatch):
    path = await image_manager.set_reference_image("p1", image_bytes(), "portrait.png")

    def fail_delete(*args):
        raise OSError("Simulated delete failure")

    monkeypatch.setattr("core.persona.persona_manager.delete_reference_image", fail_delete)
    with pytest.raises(OSError, match="delete failure"):
        await image_manager.remove_reference_image("p1")
    assert path.read_bytes() == image_bytes()
    assert (await image_manager.get_persona("p1")).reference_image_path == "selfie_refs/p1.png"


@pytest.mark.anyio
async def test_remove_reference_image_api_auth_idempotency_and_preview(image_manager):
    app = FastAPI()
    PersonasRoutes(app, SimpleNamespace(persona_manager=image_manager)).register()
    path = await image_manager.set_reference_image("p1", image_bytes(), "portrait.png")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        endpoint = "/api/personas/p1/reference-image"
        assert (await client.delete(endpoint)).status_code == 401
        assert path.exists()
        app.dependency_overrides[require_auth] = lambda: "admin"
        response = await client.delete(endpoint)
        assert response.status_code == 204
        assert response.content == b""
        assert not path.exists()
        assert (await client.get(endpoint)).status_code == 404
        assert (await client.get("/api/personas/p1")).json()["reference_image_path"] is None
        assert (await client.delete(endpoint)).status_code == 204
        assert (await client.delete("/api/personas/missing/reference-image")).status_code == 404


@pytest.mark.anyio
@pytest.mark.parametrize("filename,mime", [
    ("portrait.gif", "image/gif"),
    ("portrait.GIF", "image/gif"),
    ("portrait.png", "image/png"),
])
async def test_reference_image_api_rejects_gif_and_keeps_existing_image(image_manager, filename, mime):
    original = await image_manager.set_reference_image("p1", image_bytes(), "original.png")
    app = FastAPI()
    PersonasRoutes(app, SimpleNamespace(persona_manager=image_manager)).register()
    app.dependency_overrides[require_auth] = lambda: "admin"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        endpoint = "/api/personas/p1/reference-image"
        response = await client.put(endpoint, files={"file": (filename, image_bytes("GIF"), mime)})
        assert response.status_code == 400
        assert (await client.get(endpoint)).content == image_bytes()
    assert original.read_bytes() == image_bytes()
    assert (await image_manager.get_persona("p1")).reference_image_path == "selfie_refs/p1.png"


@pytest.mark.anyio
@pytest.mark.parametrize("operation", ["remove", "replace"])
async def test_gif_reference_path_is_rejected_for_remove_or_replace(image_manager, tmp_path, operation):
    path = tmp_path / "data" / "selfie_refs" / "p1.gif"
    path.parent.mkdir(parents=True)
    path.write_bytes(image_bytes("GIF"))
    await image_manager.db.update_persona("p1", reference_image_path="selfie_refs/p1.gif")
    with pytest.raises(ValueError, match="Invalid reference image path"):
        if operation == "remove":
            await image_manager.remove_reference_image("p1")
        else:
            await image_manager.set_reference_image("p1", image_bytes(), "portrait.png")
    assert path.exists()

@pytest.mark.anyio
@pytest.mark.parametrize("filename,image_format,extension", [
    ("portrait.jpg", "PNG", ".png"),
    ("portrait.webp", "PNG", ".png"),
    ("portrait.png", "JPEG", ".jpg"),
    ("portrait.webp", "JPEG", ".jpg"),
    ("portrait.png", "WEBP", ".webp"),
    ("portrait.jpeg", "WEBP", ".webp"),
    ("portrait.txt", "PNG", ".png"),
    ("portrait", "JPEG", ".jpg"),
])
async def test_reference_image_api_corrects_extension_from_content(image_manager, filename, image_format, extension):
    original = await image_manager.set_reference_image("p1", image_bytes(), "original.PNG")
    data = image_bytes(image_format, "blue")
    app = FastAPI()
    PersonasRoutes(app, SimpleNamespace(persona_manager=image_manager)).register()
    app.dependency_overrides[require_auth] = lambda: "admin"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        endpoint = "/api/personas/p1/reference-image"
        response = await client.put(endpoint, files={"file": (filename, data, "application/octet-stream")})
        assert response.status_code == 200
        assert response.json() == {"filename": "p1" + extension}
        preview = await client.get(endpoint)
        assert preview.content == data
        assert preview.headers["content-type"] == Image.MIME[image_format]
    path = await image_manager.get_reference_image("p1")
    assert path.name == "p1" + extension
    assert (await image_manager.get_persona("p1")).reference_image_path == "selfie_refs/p1" + extension
    assert list(path.parent.iterdir()) == [path]
    if original.exists():
        assert original.samefile(path)


@pytest.mark.anyio
@pytest.mark.parametrize("failure,status_code,reason", [
    ("unavailable", 404, "Persona manager not available"),
    ("filename", 400, "Reference image file is required"),
    ("oversized", 413, "Reference image exceeds the 10 MB limit"),
    ("missing", 404, "persona not found"),
    ("invalid", 400, "Invalid reference image"),
    ("unsupported", 400, "Supported reference image formats"),
])
async def test_reference_image_upload_logs_rejections(image_manager, monkeypatch, failure, status_code, reason):
    log = Mock()
    monkeypatch.setattr("webui.routes.personas.logger", log)
    lifecycle = None if failure == "unavailable" else SimpleNamespace(persona_manager=image_manager)
    route = PersonasRoutes(None, lifecycle)
    data = b"invalid" if failure == "invalid" else image_bytes("GIF" if failure == "unsupported" else "PNG")
    upload = UploadFile(filename=None if failure == "filename" else "private-filename.png", file=BytesIO(data))
    if failure == "oversized":
        monkeypatch.setattr("webui.routes.personas.MAX_REFERENCE_IMAGE_BYTES", 4)
    with pytest.raises(HTTPException) as error:
        await route.upload_reference_image("missing" if failure == "missing" else "p1", upload)
    assert error.value.status_code == status_code
    log.warning.assert_called_once()
    args = log.warning.call_args.args
    message = args[0] % args[1:]
    assert reason in message
    assert "private-filename" not in message
    log.error.assert_not_called()
    assert upload.file.closed


@pytest.mark.anyio
@pytest.mark.parametrize("failure,error_type", [
    ("read", OSError),
    ("write", OSError),
    ("database", RuntimeError),
])
async def test_reference_image_upload_logs_unexpected_failures(image_manager, monkeypatch, failure, error_type):
    original = await image_manager.set_reference_image("p1", image_bytes(), "original.png")
    log = Mock()
    monkeypatch.setattr("webui.routes.personas.logger", log)
    upload = UploadFile(filename="private-filename.jpg", file=BytesIO(image_bytes("JPEG")))
    error = error_type("private exception details")
    if failure == "read":
        monkeypatch.setattr(upload, "read", AsyncMock(side_effect=error))
    elif failure == "write":
        monkeypatch.setattr(reference_image.os, "replace", Mock(side_effect=error))
    else:
        monkeypatch.setattr(image_manager.db, "update_persona", AsyncMock(side_effect=error))
    route = PersonasRoutes(None, SimpleNamespace(persona_manager=image_manager))
    with pytest.raises(HTTPException) as result:
        await route.upload_reference_image("p1", upload)
    assert result.value.status_code == 500
    assert result.value.detail == "Failed to upload reference image"
    log.error.assert_called_once()
    args = log.error.call_args.args
    message = args[0] % args[1:]
    assert error_type.__name__ in message
    assert "private" not in message
    assert upload.file.closed
    assert original.read_bytes() == image_bytes()
    assert (await image_manager.get_persona("p1")).reference_image_path == "selfie_refs/p1.png"
    assert list(original.parent.iterdir()) == [original]
