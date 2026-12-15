"""Database operations for plugin_sources."""

from sqlalchemy import select

from ..db_mgr import DatabaseManager
from ..models import PluginStoreSource


class PluginSourceMixin:
    db: DatabaseManager

    async def add_plugin_store_source(
        self,
        source_id: str,
        name: str,
        url: str,
        cache_file: str | None = None,
        updated_at: int = 0,
        is_current: bool = False,
        created_at: int = 0,
    ) -> None:
        async with self.db.transaction() as session:
            if is_current:
                # Unset all other current flags
                result = await session.execute(
                    select(PluginStoreSource).where(PluginStoreSource.is_current)
                )
                for row in result.scalars().all():
                    row.is_current = False
            session.add(
                PluginStoreSource(
                    id=source_id,
                    name=name,
                    url=url,
                    cache_file=cache_file,
                    updated_at=updated_at,
                    is_current=is_current,
                    created_at=created_at,
                )
            )

    async def get_plugin_store_source(self, source_id: str) -> PluginStoreSource | None:
        stmt = select(PluginStoreSource).where(PluginStoreSource.id == source_id)
        return await self.db.fetch_scalar(stmt)

    async def get_plugin_store_source_by_url(
        self, url: str
    ) -> PluginStoreSource | None:
        stmt = select(PluginStoreSource).where(PluginStoreSource.url == url)
        return await self.db.fetch_scalar(stmt)

    async def list_plugin_store_sources(self) -> list[PluginStoreSource]:
        stmt = select(PluginStoreSource).order_by(PluginStoreSource.created_at)
        return await self.db.fetch_scalars(stmt)

    async def update_plugin_store_source(
        self,
        source_id: str,
        name: str | None = None,
        url: str | None = None,
        cache_file: str | None = None,
        updated_at: int | None = None,
        is_current: bool | None = None,
    ) -> bool:
        async with self.db.transaction() as session:
            result = await session.execute(
                select(PluginStoreSource).where(PluginStoreSource.id == source_id)
            )
            item = result.scalar_one_or_none()
            if item is None:
                return False
            if name is not None:
                item.name = name
            if url is not None:
                item.url = url
            if cache_file is not None:
                item.cache_file = cache_file
            if updated_at is not None:
                item.updated_at = updated_at
            if is_current is not None:
                if is_current:
                    # Unset all other current flags
                    others = await session.execute(
                        select(PluginStoreSource).where(
                            PluginStoreSource.is_current,
                            PluginStoreSource.id != source_id,
                        )
                    )
                    for row in others.scalars().all():
                        row.is_current = False
                item.is_current = is_current
            return True

    async def delete_plugin_store_source(self, source_id: str) -> bool:
        async with self.db.transaction() as session:
            result = await session.execute(
                select(PluginStoreSource).where(PluginStoreSource.id == source_id)
            )
            item = result.scalar_one_or_none()
            if item is None:
                return False
            await session.delete(item)
            return True
