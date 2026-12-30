"""Database operations for image_cache."""

import time

from sqlalchemy import LargeBinary, and_, cast, delete, func, or_, select

from ..db_mgr import DatabaseManager
from ..models import ImageDescCache


class ImageCacheMixin:
    db: DatabaseManager

    async def add_image_desc_cache(
        self,
        md5: str,
        description: str,
        count: int = 0,
        last_seen: int = 0,
    ) -> None:
        async with self.db.transaction() as session:
            session.add(
                ImageDescCache(
                    md5=md5,
                    description=description,
                    count=count,
                    last_seen=last_seen,
                )
            )

    async def get_image_desc_cache(self, md5: str) -> dict | None:
        # Plugins read this public result via both subscription and dict.get().
        stmt = select(
            ImageDescCache.md5,
            ImageDescCache.description,
            ImageDescCache.count,
            ImageDescCache.last_seen,
        ).where(ImageDescCache.md5 == md5)
        row = await self.db.fetch_one(stmt)
        return dict(row) if row is not None else None

    async def update_image_desc_cache(
        self,
        md5: str,
        description: str | None = None,
        count: int | None = None,
        last_seen: int | None = None,
    ) -> bool:
        async with self.db.transaction() as session:
            result = await session.execute(
                select(ImageDescCache).where(ImageDescCache.md5 == md5)
            )
            item = result.scalar_one_or_none()
            if item is None:
                return False
            if description is not None:
                item.description = description
            if count is not None:
                item.count = count
            if last_seen is not None:
                item.last_seen = last_seen
            return True

    async def delete_image_desc_cache(self, md5: str) -> bool:
        async with self.db.transaction() as session:
            result = await session.execute(
                select(ImageDescCache).where(ImageDescCache.md5 == md5)
            )
            item = result.scalar_one_or_none()
            if item is None:
                return False
            await session.delete(item)
            return True

    async def cleanup_expired_image_desc_cache(self) -> int:
        """Remove entries older than 15 days with count < 2 or older than 30 days with count < 3."""
        now = int(time.time())
        fifteen_days = 15 * 24 * 60 * 60
        thirty_days = 30 * 24 * 60 * 60

        async with self.db.get_session() as session:
            stmt = delete(ImageDescCache).where(
                or_(
                    and_(
                        ImageDescCache.last_seen < now - fifteen_days,
                        ImageDescCache.count < 2,
                    ),
                    and_(
                        ImageDescCache.last_seen < now - thirty_days,
                        ImageDescCache.count < 3,
                    ),
                )
            )
            result = await session.execute(stmt)
            await session.commit()
            return result.rowcount

    async def get_image_desc_cache_usage(self) -> dict[str, int]:
        """Report description payload bytes, excluding database page overhead."""
        async with self.db.get_session() as session:
            row = (
                await session.execute(
                    select(
                        func.count(),
                        func.coalesce(
                            func.sum(
                                func.length(
                                    cast(ImageDescCache.description, LargeBinary)
                                )
                            ),
                            0,
                        ),
                    ).select_from(ImageDescCache)
                )
            ).one()
            return {"item_count": row[0], "size_bytes": row[1]}

    async def clear_image_desc_cache(self) -> int:
        """Clear cached descriptions without touching stickers or other tables."""
        async with self.db.transaction() as session:
            result = await session.execute(delete(ImageDescCache))
            return result.rowcount
