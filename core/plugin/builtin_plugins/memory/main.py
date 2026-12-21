"""Scoped memory with lexical search, optional remote embeddings and reranking."""

import asyncio
import json
import time
from functools import partial, wraps
from typing import Any

from core.plugin import BasePlugin, PageMenu, PluginPage, logger, on, register
from core.provider import LLMRequest
from core.utils.path_utils import get_data_path
from core.utils.time_utils import format_timestamp

from . import webui
from .prompts import MESSAGES
from .rerank import MemoryReranker
from .scope import MemoryInputError, MemoryScope
from .search import MAX_CANDIDATES, fuse
from .store import MemoryStore
from .vector import VectorMemory


def guarded(func):
    @wraps(func)
    async def call(self, *args, **kwargs) -> Any:
        try:
            return await func(self, *args, **kwargs)
        except MemoryInputError as exc:
            return self.result(False, str(exc))
        except (TypeError, ValueError):
            return self.result(False, "invalid_arguments")
        except Exception as exc:
            logger.warning("Memory operation failed (%s)", type(exc).__name__)
            return self.result(False, "unavailable")

    return call


TEXT = {"type": "string", "minLength": 1, "maxLength": 4000}
ID = {
    "type": "string",
    "description": "Stable memory ID returned by memory_search; never a line number.",
}
REVISION = {"type": "integer", "minimum": 1}
SOURCE = {
    "type": "string",
    "description": "Source message ID from this batch; required when multiple users speak.",
}
KIND = {"type": "string", "enum": ["semantic", "episodic", "procedural"]}
OWNER = {"type": "string", "enum": ["user", "group", "self"]}
STATUS = {"type": "string", "enum": ["active", "completed", "cancelled", "superseded"]}
PRIORITY = {"type": "integer", "minimum": 1, "maximum": 5}


def schema(properties, required=()) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": list(required),
        "additionalProperties": False,
    }


def escape_prompt_text(value) -> str:
    return (
        str(value).replace("<", "\\u003c").replace(">", "\\u003e").replace("\r", "\\r")
    )


class MemoryPlugin(BasePlugin):
    def __init__(self, ctx, cfg: dict) -> None:
        super().__init__(ctx, cfg)
        self.store = MemoryStore(get_data_path() / "memory" / "memories.db")
        self._ready = False
        self.vectors = VectorMemory(self.store, ctx, cfg.get("embedding", {}))
        self.reranker = MemoryReranker(ctx, cfg.get("rerank", {}))

    @property
    def messages(self) -> dict[str, str]:
        return MESSAGES[
            "zh" if (self.ctx.get_lang() or "en").startswith("zh") else "en"
        ]

    def result(self, success, code="ok", *, memory_id=None, revision=None):
        message = self.messages[code]
        lines = [message if success else f"{self.messages['error']} {message}"]
        if memory_id is not None:
            lines.append(f"memory_id: {memory_id}")
        if revision is not None:
            lines.append(f"revision: {revision}")
        return "\n".join(lines)

    def setting(self, key, default, minimum, maximum) -> Any | int:
        value = self.plugin_cfg.get(key, default)
        if type(value) is not int:
            return default
        return max(minimum, min(maximum, value))

    @property
    def recall_query_char_limit(self) -> int:
        value = self.plugin_cfg.get("recall_query_char_limit", 0)
        return max(0, value) if type(value) is int else 0

    async def initialize(self) -> None:
        count = await self.store.initialize(get_data_path() / "memory" / "core.txt")
        self._ready = True
        self.vectors.start()
        if count:
            logger.info(
                "Imported %d legacy memories with shared visibility; original and backup retained",
                count,
            )

    async def terminate(self) -> None:
        self._ready = False
        await self.vectors.close()

    async def scope(self, event, persona_id=None) -> MemoryScope:
        if not self._ready:
            raise MemoryInputError("unavailable")
        extra = getattr(event, "extra", None)
        if extra is None:
            event.extra = extra = {}
        cached = extra.get("_builtin_memory_scope")
        if isinstance(cached, MemoryScope):
            return cached
        if persona_id is None:
            persona = await self.ctx.persona_mgr.get_persona()
            persona_id = getattr(persona, "id", None)
        scope = MemoryScope.from_event(event, persona_id)
        extra["_builtin_memory_scope"] = scope
        return scope

    @register.tool(
        name="memory_add",
        description="Remember a fact, experience or explicit interaction agreement in the source language.",
        params=schema(
            {
                "text": TEXT,
                "owner_type": OWNER,
                "user_id": {
                    "type": "string",
                    "description": "Current speaker's exact ID; required for multi-user batches.",
                },
                "source_message_id": SOURCE,
                "kind": KIND,
                "importance": PRIORITY,
                "core": {
                    "type": "boolean",
                },
                "expires_at": {
                    "type": "number",
                },
            },
            [
                "text",
            ],
        ),
    )
    @guarded
    async def memory_add(
        self,
        event,
        text,
        owner_type="user",
        user_id=None,
        source_message_id=None,
        kind="semantic",
        importance=3,
        core=False,
        expires_at=None,
    ) -> str:
        row, added = await self.store.add(
            await self.scope(event),
            text=text,
            owner_type=owner_type,
            user_id=user_id,
            source_message_id=source_message_id,
            kind=kind,
            importance=importance,
            core=core,
            expires_at=expires_at,
        )
        if added:
            self.vectors.changed()
        return self.result(
            True,
            "ok" if added else "duplicate",
            memory_id=row["id"],
            revision=row["revision"],
        )

    @register.tool(
        name="memory_search",
        description=(
            "Search visible memories using source-language keywords; empty query lists records. "
            "Use memory_id for a single record."
        ),
        params=schema(
            {
                "query": {
                    "type": "string",
                },
                "memory_id": ID,
                "kind": KIND,
                "owner_type": {
                    "type": "string",
                    "enum": [
                        "user",
                        "group",
                        "self",
                        "legacy",
                    ],
                },
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 50,
                },
                "offset": {
                    "type": "integer",
                    "minimum": 0,
                    "maximum": 10000,
                },
                "include_inactive": {
                    "type": "boolean",
                },
            },
        ),
    )
    @guarded
    async def memory_search(
        self,
        event,
        query="",
        memory_id=None,
        kind=None,
        owner_type=None,
        limit=8,
        offset=0,
        include_inactive=False,
    ) -> str:
        scope = await self.scope(event)
        if type(include_inactive) is not bool:
            raise MemoryInputError("invalid_arguments")
        if memory_id is not None:
            row = await self.store.get(scope, memory_id)
            if row is None:
                raise MemoryInputError("not_found")
            rows = [row]
        else:
            rows = await self.search(
                scope,
                query,
                limit=limit,
                kind=kind,
                owner_type=owner_type,
                include_inactive=include_inactive,
                offset=offset,
            )
        timezone = self.ctx.get_timezone()
        records = self.pack(
            rows, self.setting("search_char_budget", 12000, 5000, 30000), timezone
        )
        if not records:
            return self.messages["no_results"]
        header = self.messages["found"].format(count=len(records))
        if memory_id is None:
            header += f"\nnext_offset: {offset + len(records)}"
        return f"{header}\n\n{self.render_records(records, timezone)}"

    @register.tool(
        name="memory_update",
        description="Update a visible memory using its stable ID and current revision. Re-read on conflict.",
        params=schema(
            {
                "memory_id": ID,
                "revision": REVISION,
                "text": TEXT,
                "kind": KIND,
                "importance": PRIORITY,
                "core": {
                    "type": "boolean",
                },
                "status": STATUS,
                "expires_at": {
                    "type": "number",
                },
                "clear_expiry": {
                    "type": "boolean",
                },
                "source_message_id": SOURCE,
            },
            [
                "memory_id",
                "revision",
                "text",
            ],
        ),
    )
    @guarded
    async def memory_update(
        self,
        event,
        memory_id,
        revision,
        text,
        kind=None,
        importance=None,
        core=None,
        status=None,
        expires_at=None,
        clear_expiry=False,
        source_message_id=None,
    ) -> str:
        if type(clear_expiry) is not bool:
            raise MemoryInputError("invalid_arguments")
        version = await self.store.update(
            await self.scope(event),
            memory_id,
            revision,
            text=text,
            kind=kind,
            importance=importance,
            core=core,
            status=status,
            expires_at=expires_at,
            clear_expiry=clear_expiry,
            source_message_id=source_message_id,
        )
        await self.vectors.updated(memory_id)
        return self.result(True, memory_id=memory_id, revision=version)

    @register.tool(
        name="memory_remove",
        description="Delete a visible memory and its search index using stable ID and current revision.",
        params=schema(
            {
                "memory_id": ID,
                "revision": REVISION,
                "source_message_id": SOURCE,
            },
            [
                "memory_id",
                "revision",
            ],
        ),
    )
    @guarded
    async def memory_remove(
        self, event, memory_id, revision, source_message_id=None
    ) -> str:
        await self.store.remove(
            await self.scope(event), memory_id, revision, source_message_id
        )
        self.vectors.changed()
        return self.result(True, memory_id=memory_id)

    @staticmethod
    def render_record(record, timezone) -> str:
        owner = record["owner_id"]
        if record["owner_type"] in {"user", "group"}:
            adapter, owner = json.loads(owner)
        else:
            adapter = None
        lines = [
            f"memory_id: {record['id']}",
            f"revision: {record['revision']}",
            f"kind: {record['kind']}",
            f"owner_type: {record['owner_type']}",
            f"owner_id: {owner}",
        ]
        if adapter is not None:
            lines.append(f"adapter: {adapter}")
        lines.extend(
            (
                f"status: {record['status']}",
                f"core: {'yes' if record['core'] else 'no'}",
            )
        )
        if record["source_message_id"] is not None:
            lines.append(f"source_message_id: {record['source_message_id']}")
        lines.extend(
            (
                f"created_at: {format_timestamp(record['created_at'], timezone)}",
                f"updated_at: {format_timestamp(record['updated_at'], timezone)}",
            )
        )
        if record["expires_at"] is not None:
            lines.append(
                f"expires_at: {format_timestamp(record['expires_at'], timezone)}"
            )
        if record.get("truncated"):
            lines.append("truncated: yes")
        lines = [escape_prompt_text(line).replace("\n", "\\n") for line in lines]
        lines.extend(
            f"> {line}" for line in escape_prompt_text(record["text"]).split("\n")
        )
        return "\n".join(lines)

    @classmethod
    def render_records(cls, records, timezone) -> str:
        return "\n\n".join(cls.render_record(record, timezone) for record in records)

    @classmethod
    def pack(cls, rows, budget, timezone) -> list[Any]:
        records = []
        used = 0
        for row in rows:
            record = {
                key: row[key]
                for key in (
                    "id",
                    "revision",
                    "text",
                    "kind",
                    "owner_type",
                    "owner_id",
                    "status",
                    "core",
                    "source_message_id",
                    "created_at",
                    "updated_at",
                    "expires_at",
                )
            }
            length = len(cls.render_record(record, timezone))
            separator = 2 if records else 0
            if used + separator + length > budget:
                # Only truncate a single oversized record, never a normal page boundary.
                if records:
                    break
                record["truncated"] = True
                original = record["text"]
                record["text"] = ""
                length = len(cls.render_record(record, timezone))
                if length > budget:
                    break
                low, high = 0, min(len(original), budget - length)
                while low < high:
                    mid = (low + high + 1) // 2
                    record["text"] = original[:mid]
                    if len(cls.render_record(record, timezone)) <= budget:
                        low = mid
                    else:
                        high = mid - 1
                record["text"] = original[:low]
                length = len(cls.render_record(record, timezone))
            records.append(record)
            used += separator + length
        return records

    @classmethod
    def pack_recall(
        cls, core, recalled, budget, timezone
    ) -> tuple[list[Any], list[Any]]:
        """Reserve space for both groups and share unused space within one prompt budget."""

        def remaining(records) -> Any:
            return budget - (
                len(cls.render_records(records, timezone)) + 2 if records else 0
            )

        core_records = cls.pack(core, budget // 2, timezone)
        recalled_records = cls.pack(recalled, remaining(core_records), timezone)
        core_records = cls.pack(core, remaining(recalled_records), timezone)
        recalled_records = cls.pack(recalled, remaining(core_records), timezone)
        return core_records, recalled_records

    async def search(
        self, scope, query="", **options
    ) -> list[Any] | list[dict[str, Any]] | Any:
        return await self._hybrid_search(
            *self.store._visible(scope), query=query, **options
        )

    async def search_preview(
        self, query="", *, persona_id=None, session_id=None, **options
    ) -> list[Any] | list[dict[str, Any]] | Any:
        return await self._hybrid_search(
            *self.store.preview_predicate(persona_id, session_id),
            query=query,
            **options,
        )

    async def _hybrid_search(
        self,
        predicate,
        params,
        query="",
        *,
        limit=8,
        offset=0,
        rerank_report=None,
        automatic=False,
        recall_state=None,
        exclude_ids=(),
        **options,
    ) -> list[Any] | list[dict[str, Any]] | Any:
        if exclude_ids:
            placeholders = ",".join("?" for _ in exclude_ids)
            predicate = f"({predicate}) AND m.id NOT IN ({placeholders})"
            params = [*params, *exclude_ids]
        use_pool = (
            automatic
            and isinstance(query, str)
            and bool(query.strip())
            and not options.get("core_only")
        )
        lexical = await self.store._search(
            predicate,
            params,
            query,
            limit=self.setting("bm25_candidates", 50, 1, 1000) if use_pool else limit,
            offset=0 if use_pool else offset,
            candidate_pool=bool(use_pool),
            **options,
        )
        if recall_state is not None:
            recall_state.update(rows=lexical[:limit], stage="keyword")
        if rerank_report is not None:
            rerank_report.update(
                self.reranker.report(
                    "disabled" if not self.reranker.enabled else "skipped"
                )
            )
        if not query.strip() or options.get("core_only"):
            return lexical
        combined = lexical if use_pool else None
        if self.vectors.enabled:
            filtered, values = self.store.search_filter(predicate, params, **options)
            if recall_state is not None:
                recall_state["stage"] = "vector"
            semantic = await self.vectors.search(
                query,
                filtered,
                values,
                limit=self.vectors.candidate_limit if use_pool else MAX_CANDIDATES,
            )
            if semantic:
                # Tool pagination uses a fixed full pool; automatic recall has independent bounds.
                candidates = (
                    lexical
                    if use_pool
                    else await self.store._search(
                        predicate,
                        params,
                        query,
                        limit=MAX_CANDIDATES,
                        candidate_pool=True,
                        **options,
                    )
                )
                combined = await asyncio.to_thread(fuse, candidates, semantic)
                if recall_state is not None:
                    recall_state["rows"] = combined[:limit]
        # Rerank a fixed prefix before slicing either recall results or tool pages.
        if self.reranker.enabled and offset < self.reranker.candidate_limit:
            if combined is None:
                combined = await self.store._search(
                    predicate,
                    params,
                    query,
                    limit=max(self.reranker.candidate_limit, offset + limit),
                    candidate_pool=True,
                    **options,
                )
            if recall_state is not None:
                recall_state.update(
                    stage="rerank",
                    rerank_started=time.monotonic(),
                    rerank_candidates=min(len(combined), self.reranker.candidate_limit),
                )
            combined, report = await self.reranker.rank(query, combined)
            if rerank_report is not None:
                rerank_report.update(report)
        return combined[offset : offset + limit] if combined is not None else lexical

    async def recall(self, scope, messages) -> dict[str, Any]:
        """Build the scoped memory payload used by actual conversations."""
        return await self._recall(partial(self.search, scope), messages)

    async def _recall(self, search, messages) -> dict[str, Any]:
        """Share ranking, deduplication and budgets across recall entry points."""
        started = asyncio.get_running_loop().time()
        timeout = self.setting("recall_timeout", 5, 1, 30)
        core_limit = self.setting("core_limit", 10, 1, 20)
        recall_limit = self.setting("recall_limit", 6, 1, 20)
        budget = self.setting("prompt_char_budget", 6000, 1500, 20000)
        query = " ".join(str(message or "") for message in messages[-3:])
        if self.recall_query_char_limit:
            query = query[: self.recall_query_char_limit]
        rerank_report = self.reranker.report(
            "disabled" if not self.reranker.enabled else "skipped"
        )
        core, recalled = [], []
        checkpoint = {}
        timed_out = False

        async def retrieve() -> None:
            nonlocal core, recalled
            core = await search(core_only=True, limit=core_limit)
            if query.strip():
                recalled = await search(
                    query,
                    limit=recall_limit,
                    rerank_report=rerank_report,
                    automatic=True,
                    recall_state=checkpoint,
                    exclude_ids=tuple(row["id"] for row in core),
                )

        try:
            remaining = max(0, started + timeout - asyncio.get_running_loop().time())
            await asyncio.wait_for(retrieve(), timeout=remaining)
        except asyncio.TimeoutError:
            timed_out = True
            recalled = checkpoint.get("rows", [])
            if checkpoint.get("stage") == "rerank":
                rerank_report.update(
                    self.reranker.report(
                        "fallback",
                        "recall_timeout",
                        started=checkpoint["rerank_started"],
                        candidates=checkpoint["rerank_candidates"],
                    )
                )
        timezone = self.ctx.get_timezone()
        core_records, recalled_records = self.pack_recall(
            core, recalled, budget, timezone
        )
        return {
            "query": query,
            "retrieval": {
                "mode": "hybrid"
                if self.vectors.enabled and self.vectors.ready
                else "keyword",
                "phase": self.vectors.phase,
                "reason": self.vectors.reason,
                "rerank": rerank_report,
                "timed_out": timed_out,
                "timeout_seconds": timeout,
            },
            "core": core_records,
            "recalled": recalled_records,
            "prompt_chars": len(
                self.render_records(core_records + recalled_records, timezone)
            ),
            "limits": {
                "core": core_limit,
                "recall": recall_limit,
                "prompt_chars": budget,
            },
        }

    @on.llm_request()
    async def inject_memory(self, event, req: LLMRequest, *_) -> None:
        try:
            persona_id = next(
                (
                    p.kwargs.get("persona_id")
                    for p in req.system_prompt
                    if p.name == "memory"
                ),
                None,
            )
            scope = await self.scope(event, persona_id)
            recalled = await self.recall(
                scope,
                [
                    getattr(message, "message_str", "")
                    for message in event.messages[-3:]
                    if not getattr(message, "is_notice", False)
                ],
            )
            records = recalled["core"] + recalled["recalled"]
            context = [
                f"persona_id: {scope.persona_id}",
                f"session_id: {scope.session_id}",
                "Current message sources:",
            ]
            context.extend(
                f"- source_message_id: {mid}, user_id: {uid}"
                for mid, uid in scope.sources[-30:]
            )
            for prompt in req.system_prompt:
                if prompt.name == "memory":
                    payload = self.render_records(records, self.ctx.get_timezone())
                    prompt.content += self.messages["rules"] + "\n" + payload
                elif prompt.name == "tools":
                    prompt.content += (
                        self.messages["tools"]
                        + "\n"
                        + escape_prompt_text("\n".join(context))
                    )
        except MemoryInputError:
            return
        except Exception as exc:
            logger.warning("Memory recall unavailable (%s)", type(exc).__name__)

    # ------------------------------------------------------------------
    # Maintenance page (WebUI) and its authenticated operator API.
    #
    # The page is mounted on a non-empty sub-path: a root mount is stored by
    # Starlette without a trailing slash, which the host's page cleanup cannot
    # match after a hot reload, leaving a stale mount that shadows the
    # re-registered route.
    # ------------------------------------------------------------------

    @register.page(
        "/dashboard",
        menu=PageMenu(
            label={"zh": "记忆管理", "en": "Memory"},
            icon="Coin",
            order=85,
        ),
    )
    def memory_page(self) -> PluginPage:
        return PluginPage.from_folder("./web")

    async def _admin(self, call) -> Any:
        """Run a store call, mapping typed input failures onto HTTP 400.

        The error code is a stable identifier the page translates; no memory
        content ever appears in the detail.
        """
        from fastapi import HTTPException

        if not self._ready:
            raise HTTPException(status_code=503, detail="memory_unavailable")
        try:
            return await call()
        except MemoryInputError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @register.api(method="GET", path="/memory/overview")
    async def api_overview(self) -> Any:
        async def load() -> dict[Any, Any]:
            data = await self.store.overview()
            return webui.overview_payload(
                data,
                max_core=self.setting("core_limit", 10, 1, 20),
                max_recall=self.setting("recall_limit", 6, 1, 20),
            )

        return await self._admin(load)

    @register.api(method="GET", path="/memory/records")
    async def api_records(
        self,
        q: str = "",
        kind: str = "",
        status: str = "",
        owner_type: str = "",
        origin: str = "",
        core: str = "",
        page: str = "",
        size: str = "",
    ) -> Any:
        async def load() -> dict[str, Any]:
            filters = webui.parse_filters(
                {
                    "q": q,
                    "kind": kind,
                    "status": status,
                    "owner_type": owner_type,
                    "origin": origin,
                    "core": core,
                }
            )
            page_number = webui.parse_page(page, 1, 1, 100000)
            page_size = webui.parse_page(size, 20, 1, 100)
            result = await self.store.admin_list(
                page=page_number, size=page_size, **filters
            )
            return {
                "items": [webui.serialize(row) for row in result["items"]],
                "total": result["total"],
                "page": result["page"],
                "size": result["size"],
            }

        return await self._admin(load)

    @register.api(method="GET", path="/memory/records/{memory_id}")
    async def api_record_detail(self, memory_id: str) -> Any:
        async def load() -> dict[Any | str, Any]:
            row = await self.store.admin_get(memory_id)
            if row is None:
                raise MemoryInputError("not_found")
            return webui.serialize(row) | {"terms": row.get("terms", 0)}

        return await self._admin(load)

    @register.api(method="POST", path="/memory/records/{memory_id}")
    async def api_record_update(self, memory_id: str, payload: dict) -> Any:
        async def save() -> dict[Any | str, Any | bytes]:
            row = await self.store.admin_update(
                memory_id, **webui.parse_update(payload)
            )
            await self.vectors.updated(memory_id)
            return webui.serialize(row) | {"terms": row["terms"]}

        return await self._admin(save)

    @register.api(method="DELETE", path="/memory/records/{memory_id}")
    async def api_record_remove(self, memory_id: str, revision: int) -> Any:
        async def remove() -> dict[str, Any]:
            await self.store.admin_remove(memory_id, revision)
            self.vectors.changed()
            return {"ok": True, "memory_id": memory_id}

        return await self._admin(remove)

    @register.api(method="GET", path="/memory/facets")
    async def api_facets(self) -> Any:
        return await self._admin(self.store.facets)

    @register.api(method="GET", path="/memory/recall-options")
    async def api_recall_options(self) -> Any:
        async def load() -> dict[str, Any]:
            stored = await self.store.facets()
            personas = {
                item.id: {"id": item.id, "name": item.name or item.id}
                for item in await self.ctx.persona_mgr.list_personas()
            }
            for persona_id in stored["personas"]:
                personas.setdefault(persona_id, {"id": persona_id, "name": persona_id})
            active = await self.ctx.persona_mgr.get_persona()
            if active:
                personas.setdefault(
                    active.id, {"id": active.id, "name": active.name or active.id}
                )
            sessions = {
                item.sid: {"id": item.sid, "name": item.session_title or item.sid}
                for item in await self.ctx.session_mgr.get_sessions(
                    include_content=False
                )
            }
            for item in await self.ctx.message_history.list_sessions():
                sessions.setdefault(
                    item.session_id, {"id": item.session_id, "name": item.session_id}
                )
            for item in stored["contexts"]:
                sid = item["session_id"]
                sessions.setdefault(sid, {"id": sid, "name": sid})
            im_sessions = []
            for sid, item in sessions.items():
                try:
                    webui.recall_session(sid)
                except MemoryInputError:
                    continue
                im_sessions.append(item)
            return {
                "personas": list(personas.values()),
                "active_persona": active.id if active else None,
                "sessions": im_sessions,
            }

        return await self._admin(load)

    @register.api(method="GET", path="/memory/recall-context")
    async def api_recall_context(self, session_id: str) -> Any:
        async def load() -> dict[str, Any]:
            if len(session_id) > 512:
                raise MemoryInputError("invalid_recall")
            session = webui.recall_session(session_id)
            page = await self.ctx.message_history.get_messages(
                session_id=session_id, direction="incoming", limit=50
            )
            messages = [message for message in page.messages if not message.is_notice]
            speakers = {}
            for message in messages:
                if message.sender_id and message.sender_id != "unknown":
                    uid = str(message.sender_id)
                    speakers.setdefault(
                        uid, {"id": uid, "name": message.sender_name or uid}
                    )
            for uid in await self.store.recall_users(session_id):
                speakers.setdefault(uid, {"id": uid, "name": uid})
            return {
                "session_id": session_id,
                "adapter": session.adapter_name,
                "group": session.session_type == "gm",
                "speakers": list(speakers.values())
                if session.session_type == "gm"
                else [],
                "default_user_ids": (
                    [session.peer_id]
                    if session.session_type == "dm"
                    else list(speakers)[:1]
                ),
            }

        return await self._admin(load)

    @register.api(method="POST", path="/memory/recall")
    async def api_recall(self, payload: dict) -> Any:
        async def load() -> dict[str, Any]:
            if "adapter" in payload:
                scope, messages = webui.parse_recall(payload)
                return await self.recall(scope, messages)
            filters, messages = webui.parse_recall_preview(payload)
            return await self._recall(partial(self.search_preview, **filters), messages)

        return await self._admin(load)

    @register.api(method="GET", path="/memory/vector/status")
    async def api_vector_status(self) -> Any:
        return await self._admin(self.vectors.status)

    @register.api(method="POST", path="/memory/vector/install")
    async def api_vector_install(self) -> Any:
        return await self._admin(self.vectors.install)

    @register.api(method="POST", path="/memory/vector/rebuild")
    async def api_vector_rebuild(self) -> Any:
        return await self._admin(self.vectors.rebuild)

    @register.api(method="GET", path="/memory/config")
    async def api_config(self) -> dict[str, Any]:
        """Effective settings for the page.

        The editable fields themselves are rendered by the host plugin
        configuration form from ``schema.json``; this endpoint only exposes the
        clamped runtime values actually in force.
        """
        return {
            "values": {
                "core_limit": self.setting("core_limit", 10, 1, 20),
                "recall_limit": self.setting("recall_limit", 6, 1, 20),
                "prompt_char_budget": self.setting(
                    "prompt_char_budget", 6000, 1500, 20000
                ),
                "search_char_budget": self.setting(
                    "search_char_budget", 12000, 5000, 30000
                ),
                "recall_query_char_limit": self.recall_query_char_limit,
                "recall_timeout": self.setting("recall_timeout", 5, 1, 30),
                "bm25_candidates": self.setting("bm25_candidates", 50, 1, 1000),
                "embedding_candidates": self.vectors.candidate_limit,
            },
            "defaults": {
                "core_limit": 10,
                "recall_limit": 6,
                "prompt_char_budget": 6000,
                "search_char_budget": 12000,
                "recall_query_char_limit": 0,
                "recall_timeout": 5,
                "bm25_candidates": 50,
                "embedding_candidates": 50,
            },
            "ready": self._ready,
            "database": str(self.store.path),
        }
