"""Database operations for stickers."""

from sqlalchemy import select

from ..db_mgr import DatabaseManager
from ..models import Sticker


class StickerMixin:
    db: DatabaseManager

    async def add_sticker(
        self,
        sticker_id: str,
        desc: str,
        path: str,
        extra: dict | None = None,
    ) -> None:
        async with self.db.transaction() as session:
            session.add(Sticker(id=sticker_id, desc=desc, path=path, extra=extra))

    async def get_sticker(self, sticker_id: str) -> Sticker | None:
        stmt = select(Sticker).where(Sticker.id == sticker_id)
        return await self.db.fetch_scalar(stmt)

    async def list_stickers(self) -> list[Sticker]:
        stmt = select(Sticker).order_by(Sticker.id)
        return await self.db.fetch_scalars(stmt)

    async def update_sticker(
        self,
        sticker_id: str,
        desc: str | None = None,
        path: str | None = None,
        extra: dict | None = None,
        enabled: bool | None = None,
    ) -> bool:
        async with self.db.transaction() as session:
            result = await session.execute(
                select(Sticker).where(Sticker.id == sticker_id)
            )
            item = result.scalar_one_or_none()
            if item is None:
                return False
            if desc is not None:
                item.desc = desc
            if path is not None:
                item.path = path
            if extra is not None:
                item.extra = extra
            if enabled is not None:
                item.extra = {**(item.extra or {}), "enabled": enabled}
            return True

    async def delete_sticker(self, sticker_id: str) -> bool:
        async with self.db.transaction() as session:
            result = await session.execute(
                select(Sticker).where(Sticker.id == sticker_id)
            )
            item = result.scalar_one_or_none()
            if item is None:
                return False
            await session.delete(item)
            return True
