import asyncio
import time
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import uuid4

from sqlalchemy import inspect, text

from core.logging_manager import get_logger
from core.persona.reference_image import MAX_REFERENCE_IMAGE_BYTES
from core.utils.path_utils import get_data_path

if TYPE_CHECKING:
    from core.config import KiraConfig
    from core.persona import PersonaManager

from .service import DatabaseService

logger = get_logger("db_migration", "cyan")


async def migrate_plugin_store_sources(db_service: DatabaseService) -> None:
    """Seed the default Official plugin store source if the table is empty."""
    sources = await db_service.list_plugin_store_sources()
    if sources:
        logger.info("Plugin store sources table is not empty, skipping default seed")
        return

    now = int(time.time())
    await db_service.add_plugin_store_source(
        source_id=uuid4().hex,
        name="Official",
        url="https://plugins.kira-ai.top/api/plugins/all",
        updated_at=now,
        is_current=True,
        created_at=now,
    )
    logger.info("Seeded default 'Official' plugin store source")


async def migrate_persona_is_active(db_service: DatabaseService) -> None:
    """Add is_active column to personas table if it doesn't exist."""
    logger.info("Checking if is_active column needs to be added to personas table")
    try:
        # Use raw connection for DDL operations
        async with db_service.db.engine.begin() as conn:
            # Check if is_active column exists
            result = await conn.execute(text("PRAGMA table_info(personas)"))
            columns = [row.name for row in result.fetchall()]
            logger.info(f"Current persona columns: {columns}")

            if "is_active" not in columns:
                logger.info("Adding is_active column to personas table")
                await conn.execute(
                    text("ALTER TABLE personas ADD COLUMN is_active BOOLEAN DEFAULT 0")
                )

                # Check if any persona is already active (won't be the case for new column)
                # Since this is a new column, all values default to 0
                # Set the first persona as active only if none are active
                result = await conn.execute(
                    text("SELECT COUNT(*) FROM personas WHERE is_active = 1")
                )
                if result.scalar() == 0:
                    # No active persona, set the first one as active
                    logger.info(
                        "No active persona found, setting first persona as active"
                    )
                    await conn.execute(
                        text(
                            "UPDATE personas SET is_active = 1 WHERE id = (SELECT id FROM personas ORDER BY created_at LIMIT 1)"
                        )
                    )
                else:
                    logger.info("Active persona already exists, skipping activation")

                logger.info("Successfully added is_active column to personas table")
            else:
                logger.info("is_active column already exists, skipping")
    except Exception as e:
        logger.error(f"Failed to add is_active column: {e}")
        raise


async def migrate_persona_reference_image_path(db_service: DatabaseService) -> None:
    """Add the reference image column without inspecting intermediate image files."""
    async with db_service.db.engine.begin() as conn:
        columns = await conn.run_sync(
            lambda sync_conn: {
                column["name"] for column in inspect(sync_conn).get_columns("personas")
            }
        )
        if "reference_image_path" in columns:
            return
        await conn.execute(
            text("ALTER TABLE personas ADD COLUMN reference_image_path TEXT")
        )
    logger.info("Added persona reference image path column")


async def migrate_persona_chat_rules(db_service: DatabaseService) -> None:
    """Add separate chat rules while preserving existing persona content."""
    async with db_service.db.engine.begin() as conn:
        columns = await conn.run_sync(
            lambda sync_conn: {
                column["name"] for column in inspect(sync_conn).get_columns("personas")
            }
        )
        for column in ("chat_rules", "private_chat_rules", "group_chat_rules"):
            if column not in columns:
                await conn.execute(
                    text(
                        f"ALTER TABLE personas ADD COLUMN {column} TEXT NOT NULL DEFAULT ''"
                    )
                )


def _read_configured_selfie_image(configured_path: str) -> tuple[bytes, str]:
    """Resolve the legacy path using the same rules as the former selfie tag."""
    normalized = configured_path.replace("\\", "/")
    source = Path(normalized)
    if not source.is_absolute():
        source = get_data_path() / normalized.removeprefix("data/")
    with source.open("rb") as image:
        return image.read(MAX_REFERENCE_IMAGE_BYTES + 1), source.name


async def migrate_selfie_reference_image(
    persona_manager: "PersonaManager", config: "KiraConfig"
) -> None:
    """Copy the legacy configured selfie image to the active persona once."""
    bot_config = config.get("bot_config", {})
    selfie_config = bot_config.get("selfie")
    if not isinstance(selfie_config, dict) or "path" not in selfie_config:
        return

    configured_path = selfie_config["path"]
    if configured_path:
        persona = await persona_manager.get_active_persona()
        if not persona:
            logger.warning("Selfie reference migration deferred: no active persona")
            return
        # Preserve a reference already saved through the persona editor.
        if not persona.reference_image_path:
            try:
                content, filename = await asyncio.to_thread(
                    _read_configured_selfie_image, configured_path
                )
                await persona_manager.set_reference_image(persona.id, content, filename)
            except Exception as exc:
                logger.warning(
                    "Selfie reference migration deferred (%s)", type(exc).__name__
                )
                return
            logger.info("Copied configured selfie reference to the active persona")

    remaining_config = {
        key: value for key, value in selfie_config.items() if key != "path"
    }
    if remaining_config:
        bot_config["selfie"] = remaining_config
    else:
        bot_config.pop("selfie")
    try:
        await asyncio.to_thread(config.save_config, raise_on_error=True)
    except Exception as exc:
        bot_config["selfie"] = selfie_config
        logger.warning(
            "Selfie reference migration config cleanup deferred (%s)",
            type(exc).__name__,
        )


async def run_migrations(db_service: DatabaseService) -> None:
    """Run all data migrations."""
    await migrate_persona_is_active(db_service)
    await migrate_persona_reference_image_path(db_service)
    await migrate_persona_chat_rules(db_service)
    await migrate_plugin_store_sources(db_service)
