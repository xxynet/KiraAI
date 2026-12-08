from __future__ import annotations

import asyncio
import copy
import json
from collections.abc import Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, overload
from uuid import uuid4

from core.config import KiraConfig
from core.db.service import DatabaseService
from core.logging_manager import get_logger
from core.utils.path_utils import get_data_path

from .memory_metadata import normalize_memory
from .session import Session

if TYPE_CHECKING:
    from core.event_bus import EventBus

logger = get_logger("session", "green")
CHAT_MEMORY_PATH: str = f"{get_data_path()}/memory/chat_memory.json"
CORE_MEMORY_PATH: str = f"{get_data_path()}/memory/core.txt"
_FIELD_UNSET = object()


class SessionManager:
    """Read and persist sessions through the database without a resident content cache."""

    def __init__(
        self,
        db: DatabaseService,
        kira_config: KiraConfig,
        event_bus: EventBus | None = None,
    ) -> None:
        self.db = db
        self.kira_config = kira_config
        self.event_bus = event_bus
        self.chat_memory_path = CHAT_MEMORY_PATH
        self._write_lock = asyncio.Lock()
        self._background_tasks: set[asyncio.Task] = set()

    async def initialize(self) -> None:
        """Import once, preserving the legacy file; later starts use only the database."""
        async with self._write_lock:
            if not await self.db.is_chat_memory_imported():
                records = await asyncio.to_thread(
                    self._load_legacy_memory, self.chat_memory_path
                )
                await self.db.import_chat_sessions(records)

    @staticmethod
    def _load_legacy_memory(path: str) -> dict:
        """Normalize valid messages without dropping malformed records or rewriting the file."""
        try:
            content = Path(path).read_text(encoding="utf-8")
        except FileNotFoundError:
            return {}
        try:
            records = json.loads(content) if content.strip() else {}
        except (ValueError, TypeError):
            raise ValueError(
                "Unable to import legacy chat memory: invalid JSON"
            ) from None
        if not isinstance(records, dict):
            raise ValueError(
                "Unable to import legacy chat memory: expected a session object"
            )
        for index, (key, data) in enumerate(records.items(), start=1):
            if isinstance(data, list):
                data = {
                    "title": "",
                    "description": "",
                    "timestamp": None,
                    "memory": data,
                }
                records[key] = data
            if not isinstance(data, dict):
                logger.warning(
                    "Skipping malformed session entry %d; preserving raw data", index
                )
                continue
            try:
                data["memory"] = normalize_memory(data.get("memory", []))
            except (ValueError, TypeError) as exc:
                logger.warning(
                    "Unable to normalize memory for session entry %d (%s); preserving raw memory",
                    index,
                    type(exc).__name__,
                )
        return records

    async def get_sessions(
        self,
        *,
        include_content: bool = True,
        kind: str | None = None,
    ) -> list[Session]:
        """Query session snapshots, optionally filtering by kind or omitting content."""
        rows = await self.db.list_chat_sessions(
            include_content=include_content,
            kind=kind,
        )
        return [
            Session.from_record(row)
            for row in rows
            if len(row["session_key"].split(":", 2)) == 3
        ]

    @overload
    async def get_session(
        self,
        session: str,
        *,
        ensure_session: Literal[True],
        include_content: bool = True,
    ) -> Session: ...

    @overload
    async def get_session(
        self,
        session: str,
        *,
        ensure_session: Literal[False] = False,
        include_content: bool = True,
    ) -> Session | None: ...

    @overload
    async def get_session(
        self,
        session: str,
        *,
        ensure_session: bool,
        include_content: bool = True,
    ) -> Session | None: ...

    async def get_session(
        self,
        session: str,
        *,
        ensure_session: bool = False,
        include_content: bool = True,
    ) -> Session | None:
        """Query a snapshot, optionally creating a missing session under the write lock."""
        if ensure_session:
            if len(session.split(":", 2)) != 3:
                raise ValueError("Invalid session routing key")
            async with self._write_lock:
                row = await self.db.get_chat_session(
                    session, include_content=include_content
                )
                if row is None:
                    row = await self._save_session(
                        session,
                        {
                            "title": "",
                            "description": "",
                            "content": [],
                            "data": {},
                        },
                    )
        else:
            row = await self.db.get_chat_session(
                session, include_content=include_content
            )
        record = Session.from_record(row) if row is not None else None
        if record is not None and not isinstance(record.data, dict):
            raise ValueError("Session data must be an object")
        return record

    async def resolve_session(
        self,
        target: Session | str,
        *,
        include_content: bool = True,
    ) -> Session:
        """Resolve delivery targets without creating or changing stored sessions.

        Session objects are returned unchanged. Stored SID and internal-ID
        targets load content by default; pass include_content=False to load
        only metadata. Unstored SIDs remain valid for proactive IM delivery,
        preserving the existing plugin sending contract.
        """
        if isinstance(target, Session):
            return target
        if not isinstance(target, str) or not target:
            raise ValueError("Session target must be a Session, SID, or internal ID")
        if ":" not in target:
            row = await self.db.get_chat_session_by_id(
                target, include_content=include_content
            )
            if row is None:
                raise ValueError(f"Session not found: {target}")
            record = Session.from_record(row)
            if not isinstance(record.data, dict):
                raise ValueError("Session data must be an object")
            return record
        parts = target.split(":", maxsplit=2)
        if len(parts) != 3 or any(not part for part in parts):
            raise ValueError("Invalid session routing key")
        record = await self.get_session(target, include_content=include_content)
        return record if record is not None else Session(*parts)

    async def create_subagent_session(
        self,
        *,
        title: str = "",
        parent_id: str | None = None,
        data: dict | None = None,
    ) -> Session:
        """Create an independent child or root session with one stable identity."""
        async with self._write_lock:
            if (
                parent_id is not None
                and await self.db.get_chat_session_by_id(parent_id) is None
            ):
                raise ValueError(f"Parent session not found: {parent_id}")
            identity = f"sess_{uuid4().hex}"
            record = await self.db.save_chat_session(
                f"subagent:dm:{identity}",
                internal_id=identity,
                kind="subagent",
                parent_id=parent_id,
                title=title,
                data=copy.deepcopy(data or {}),
            )
        return Session.from_record(record)

    async def get_session_message_counts(
        self, session: str | None = None
    ) -> dict[str, int]:
        """Return chunk counts for one routing SID, or all sessions when omitted."""
        if session is None:
            return await self.db.get_chat_session_message_counts()
        return await self.db.get_chat_session_message_counts(session)

    async def _session_data(self, session: str) -> dict:
        row = await self.db.get_chat_session(session)
        if row is None:
            return {"title": "", "description": "", "content": [], "data": {}}
        if not isinstance(row["data"], dict):
            raise ValueError("Session data must be an object")
        return row

    @asynccontextmanager
    async def maintenance(self):
        """Exclude session writes until reference inspection and media deletion finish."""
        async with self._write_lock:
            yield

    async def _save_session(
        self,
        session: str,
        data: dict,
        event_type: str | None = None,
        payload: dict | None = None,
    ) -> dict:
        """Finish the transaction before publishing events, even if the caller is cancelled."""

        async def persist() -> dict[Any, Any]:
            record = await self.db.save_chat_session(
                session,
                **{
                    key: data[key]
                    for key in ("title", "description", "content", "data")
                    if key in data
                },
            )
            if event_type:
                self._publish_session_event(event_type, payload)
            return record

        task = asyncio.create_task(persist())
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            await task
            raise

    async def update_session(
        self,
        session: str,
        *,
        title=_FIELD_UNSET,
        description=_FIELD_UNSET,
        content=_FIELD_UNSET,
        data=_FIELD_UNSET,
        capabilities=_FIELD_UNSET,
        llm_model=_FIELD_UNSET,
    ) -> None:
        """Update supplied fields and apply session overrides in one write."""
        changes = {
            name: value
            for name, value in (
                ("title", title),
                ("description", description),
                ("content", content),
                ("data", data),
            )
            if value is not _FIELD_UNSET
        }
        overrides = {
            name: value
            for name, value in (
                ("capabilities", capabilities),
                ("llm_model", llm_model),
            )
            if value is not _FIELD_UNSET
        }
        if not changes and not overrides:
            return
        for name in ("title", "description"):
            if (
                name in changes
                and changes[name] is not None
                and not isinstance(changes[name], str)
            ):
                raise ValueError(f"Session {name} must be a string or null")
        if data is not _FIELD_UNSET and not isinstance(data, dict):
            raise ValueError("Session data must be an object")
        if (
            "capabilities" in overrides
            and capabilities is not None
            and not isinstance(capabilities, dict)
        ):
            raise ValueError("Session capabilities must be an object or null")
        if (
            "llm_model" in overrides
            and llm_model is not None
            and not isinstance(llm_model, str)
        ):
            raise ValueError("Session LLM model must be a string or null")
        if content is not _FIELD_UNSET:
            normalize_memory(content)
        changes = copy.deepcopy(changes)
        overrides = copy.deepcopy(overrides)
        async with self._write_lock:
            event_type, payload = None, None
            if overrides or content is not _FIELD_UNSET:
                previous = await self._session_data(session)
            if overrides:
                if "llm_model" in overrides and previous.get("kind") == "subagent":
                    raise ValueError(
                        "Session LLM selection is only available for chat sessions"
                    )
                session_data = changes.setdefault("data", previous["data"])
                for name, value in overrides.items():
                    if value is None:
                        session_data.pop(name, None)
                    else:
                        session_data[name] = value
            if content is not _FIELD_UNSET:
                old_memory = previous["content"]
                changes["content"] = normalize_memory(
                    changes["content"], previous=old_memory
                )
                event_type = "session_memory_written"
                payload = {
                    "session": session,
                    "old_memory": copy.deepcopy(old_memory),
                    "new_memory": copy.deepcopy(changes["content"]),
                }
            await self._save_session(session, changes, event_type, payload)

    @staticmethod
    def _merge_capabilities(global_capabilities: dict, overrides: dict) -> dict:
        merged = copy.deepcopy(global_capabilities)
        for key, value in overrides.items():
            if isinstance(value, dict) and isinstance(merged.get(key), dict):
                merged[key] = SessionManager._merge_capabilities(merged[key], value)
            else:
                merged[key] = copy.deepcopy(value)
        return merged

    async def get_effective_capabilities(
        self, session: str, global_capabilities: dict
    ) -> dict:
        global_config = (
            copy.deepcopy(global_capabilities)
            if isinstance(global_capabilities, dict)
            else {}
        )
        row = await self.db.get_chat_session(session)
        data = row["data"] if row else {}
        overrides = data.get("capabilities") if isinstance(data, dict) else None
        if not isinstance(overrides, dict):
            return global_config
        return self._merge_capabilities(global_config, overrides)

    async def update_session_capabilities(
        self, session: str, capabilities: dict | None
    ):
        await self.update_session(session, capabilities=capabilities)

    async def clear_llm_model_references(
        self, is_available: Callable[[str], bool]
    ) -> int:
        """Drop per-session LLM selections that no longer resolve; return how many were cleared."""
        cleared = 0
        for session in await self.get_sessions(include_content=False, kind="im"):
            data = session.data if isinstance(session.data, dict) else {}
            reference = data.get("llm_model")
            if isinstance(reference, str) and not is_available(reference):
                async with self._write_lock:
                    current = await self.db.get_chat_session(
                        session.sid, include_content=False
                    )
                    if current is None or not isinstance(current["data"], dict):
                        continue
                    data = copy.deepcopy(current["data"])
                    if data.get("llm_model") != reference or is_available(reference):
                        continue
                    data.pop("llm_model")
                    await self._save_session(session.sid, {"data": data})
                    cleared += 1
        return cleared

    async def update_memory(
        self,
        session: str,
        new_chunk,
        *,
        metadata: dict | None = None,
        require_existing: bool = False,
        truncate: bool = True,
    ) -> bool:
        """Append a memory chunk, optionally applying the configured retention limit."""
        from core.agent.message import OpenAIMessage

        new_chunk = normalize_memory(
            [
                [
                    m.to_memory_dict() if isinstance(m, OpenAIMessage) else m
                    for m in new_chunk
                ]
            ]
        )[0]
        async with self._write_lock:
            if require_existing:
                data = await self.db.get_chat_session(session)
                if data is None:
                    return False
            else:
                data = await self._session_data(session)
            if new_chunk or not require_existing:
                data["content"].append(new_chunk)
            if metadata is not None:
                data["data"].update(copy.deepcopy(metadata))
            discarded_memory = []
            if truncate and len(data["content"]) > self.max_memory_length:
                overflow_count = len(data["content"]) - self.max_memory_length
                discard_count = overflow_count + self.memory_overflow_discard_count - 1
                discarded_memory = copy.deepcopy(data["content"][:discard_count])
                data["content"] = data["content"][discard_count:]
            await self._save_session(
                session,
                data,
                "session_memory_updated",
                {
                    "session": session,
                    "new_chunk": copy.deepcopy(new_chunk),
                    "discarded_memory": discarded_memory,
                },
            )
        logger.info(f"Memory updated for {session}")
        return True

    @property
    def max_memory_length(self) -> int:
        """Read the current maximum number of memory chunks."""
        return int(
            self.kira_config["bot_config"].get("bot", {}).get("max_memory_length")
        )

    @property
    def memory_overflow_discard_count(self) -> int:
        """Read the current discard count, bounded by the memory limit."""
        bot_config = self.kira_config["bot_config"].get("bot", {})
        configured_count = int(bot_config.get("memory_overflow_discard_count", 1))
        return max(1, min(configured_count, self.max_memory_length))

    def _publish_session_event(self, event_type: str, payload: dict) -> None:
        """Queue a session lifecycle event after its state has been persisted."""
        if not getattr(self, "event_bus", None):
            return
        from core.event_bus import SystemEvent

        publish_coro = self.event_bus.publish(
            SystemEvent(
                event_type=event_type, payload=payload, source="session_manager"
            )
        )
        try:
            task = asyncio.create_task(
                publish_coro,
                name=f"{event_type}_event",
            )
            self._background_tasks.add(task)
            task.add_done_callback(self._background_tasks.discard)
        except RuntimeError:
            publish_coro.close()
            logger.warning(
                "Unable to publish session lifecycle event outside a running event loop"
            )

    async def delete_session(self, session: str) -> None:
        """Delete context and notify archive/media subscribers after committing."""
        async with self._write_lock:
            row = await self.db.get_chat_session(session)
            old_memory = (
                (row["content"] or [])
                if row is not None and isinstance(row["data"], dict)
                else []
            )

            async def remove() -> None:
                await self.db.delete_chat_session(session)
                self._publish_session_event(
                    "session_deleted", {"session": session, "old_memory": old_memory}
                )

            task = asyncio.create_task(remove())
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                await task
                raise
        logger.info(f"Memory deleted for {session}")
