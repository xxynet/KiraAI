"""Database persistence for LLM session records and their legacy import."""

import time
from copy import deepcopy
from uuid import uuid4

from sqlalchemy import case, delete, func, select, update

from core.config import VERSION

from ..db_mgr import DatabaseManager
from ..models import ChatSessionRecord, DatabaseMigration

CHAT_MEMORY_MIGRATION = "chat_memory_json_to_sessions"
_FIELD_UNSET = object()


class ChatSessionMixin:
    db: DatabaseManager

    async def is_chat_memory_imported(self) -> bool:
        async with self.db.get_session() as session:
            return (
                await session.get(DatabaseMigration, CHAT_MEMORY_MIGRATION) is not None
            )

    async def import_chat_sessions(self, records: dict) -> None:
        """Import legacy fields once without overwriting or reviving sessions."""
        imported_at = int(time.time())
        async with self.db.transaction() as session:
            if await session.get(DatabaseMigration, CHAT_MEMORY_MIGRATION) is not None:
                return
            existing = set(
                (await session.scalars(select(ChatSessionRecord.session_key))).all()
            )
            for session_key, record in records.items():
                if session_key in existing:
                    continue
                data = deepcopy(record)
                if isinstance(data, list):
                    data = {"memory": data}
                title, description, content, updated_at = "", "", [], imported_at
                if isinstance(data, dict):
                    title = data.pop("title", "")
                    description = data.pop("description", "")
                    content = data.pop("memory", [])
                    timestamp = data.pop("timestamp", None)
                    if timestamp is not None:
                        updated_at = timestamp
                # Keep unrecognized fields and malformed records for manual repair.
                session.add(
                    ChatSessionRecord(
                        id=f"sess_{uuid4().hex}",
                        session_key=session_key,
                        title=title,
                        description=description,
                        content=content,
                        created_at=imported_at,
                        updated_at=updated_at,
                        data=data,
                    )
                )
            await session.flush()
            session.add(
                DatabaseMigration(
                    name=CHAT_MEMORY_MIGRATION,
                    app_version=VERSION,
                    executed_at=int(time.time()),
                )
            )

    @staticmethod
    def _chat_session_query(*, include_content: bool):
        """Always select metadata; load message content only when requested."""
        columns = [
            ChatSessionRecord.id,
            ChatSessionRecord.session_key,
            ChatSessionRecord.title,
            ChatSessionRecord.description,
            ChatSessionRecord.kind,
            ChatSessionRecord.parent_id,
            ChatSessionRecord.created_at,
            ChatSessionRecord.updated_at,
            ChatSessionRecord.data,
        ]
        if include_content:
            columns.append(ChatSessionRecord.content)
        return select(*columns)

    async def get_chat_session(
        self,
        session_key: str,
        *,
        include_content: bool = True,
    ) -> dict | None:
        """Read one session, optionally omitting message content."""
        query = self._chat_session_query(
            include_content=include_content,
        ).where(ChatSessionRecord.session_key == session_key)
        async with self.db.get_session() as session:
            result = await session.execute(query)
            row = result.mappings().one_or_none()
            return dict(row) if row is not None else None

    async def get_chat_session_by_id(
        self,
        internal_id: str,
        *,
        include_content: bool = True,
    ) -> dict | None:
        """Read a session by its stable identity rather than its routing key."""
        query = self._chat_session_query(
            include_content=include_content,
        ).where(ChatSessionRecord.id == internal_id)
        async with self.db.get_session() as session:
            result = await session.execute(query)
            row = result.mappings().one_or_none()
            return dict(row) if row is not None else None

    async def list_chat_sessions(
        self,
        *,
        include_content: bool = True,
        kind: str | None = None,
        search: str = "",
        recent_first: bool = False,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[dict]:
        """Read session snapshots with optional filtering and message content."""
        query = self._chat_session_query(include_content=include_content)
        if kind is not None:
            query = query.where(ChatSessionRecord.kind == kind)
        # Exclude malformed records before slicing so they cannot consume page slots.
        if limit is not None or offset:
            query = query.where(
                ChatSessionRecord.session_key.like("%:%:%"),
                func.json_type(ChatSessionRecord.data) == "object",
            )
        needle = search.strip().casefold()
        if needle:
            query = query.where(
                (func.instr(func.casefold(ChatSessionRecord.session_key), needle) > 0)
                | (func.instr(func.casefold(ChatSessionRecord.title), needle) > 0)
            )
        if recent_first:
            query = query.order_by(
                ChatSessionRecord.updated_at.desc(), ChatSessionRecord.session_key
            )
        if limit is not None:
            query = query.limit(limit)
        if offset:
            query = query.offset(offset)
        async with self.db.get_session() as session:
            result = await session.execute(query)
            return [dict(row) for row in result.mappings()]

    async def get_chat_session_message_counts(
        self, session_key: str | None = None
    ) -> dict[str, int]:
        """Count context chunks for the specified session, or all sessions when omitted."""
        count = case(
            (
                func.json_type(ChatSessionRecord.content) == "array",
                func.json_array_length(ChatSessionRecord.content),
            ),
            else_=0,
        )
        query = select(ChatSessionRecord.session_key, count)
        if session_key is not None:
            query = query.where(ChatSessionRecord.session_key == session_key)
        async with self.db.get_session() as session:
            result = await session.execute(query)
            return dict(result.all())

    async def save_chat_session(
        self,
        session_key: str,
        *,
        title=_FIELD_UNSET,
        description=_FIELD_UNSET,
        content=_FIELD_UNSET,
        data=_FIELD_UNSET,
        kind=_FIELD_UNSET,
        parent_id=_FIELD_UNSET,
        internal_id: str | None = None,
    ) -> dict:
        """Save supplied fields while retaining omitted fields, ID and creation time."""
        updated_at = int(time.time())
        async with self.db.transaction() as session:
            row = await session.scalar(
                select(ChatSessionRecord).where(
                    ChatSessionRecord.session_key == session_key,
                )
            )
            if row is None:
                row = ChatSessionRecord(
                    id=internal_id or f"sess_{uuid4().hex}",
                    session_key=session_key,
                    created_at=updated_at,
                    kind="im",
                    parent_id=None,
                    title="",
                    description="",
                    content=[],
                    data={},
                )
                session.add(row)
            for name, value in (
                ("title", title),
                ("description", description),
                ("content", content),
                ("data", data),
                ("kind", kind),
                ("parent_id", parent_id),
            ):
                if value is not _FIELD_UNSET:
                    setattr(row, name, deepcopy(value))
            row.updated_at = updated_at
            record = row.to_dict()
        return record

    async def delete_chat_session(self, session_key: str) -> None:
        async with self.db.transaction() as session:
            identity = await session.scalar(
                select(ChatSessionRecord.id).where(
                    ChatSessionRecord.session_key == session_key,
                )
            )
            if identity is not None:
                await session.execute(
                    update(ChatSessionRecord)
                    .where(
                        ChatSessionRecord.parent_id == identity,
                    )
                    .values(parent_id=None)
                )
            await session.execute(
                delete(ChatSessionRecord).where(
                    ChatSessionRecord.session_key == session_key,
                )
            )
