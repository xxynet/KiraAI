import asyncio
import json
import re
from typing import Literal

from fastapi import Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from core.agent.message import OpenAIMessage
from core.agent.workspace import get_workspace_root
from core.chat.message_utils import MessageChain
from core.config.tool_execution import build_tool_execution_config
from core.provider import ProviderAPIError
from core.provider.model_identity import resolve_model_entry
from core.utils.media_refs import MEDIA_REF_TYPE, MEDIA_ROOT_NAME
from core.utils.path_utils import get_data_path
from webui.routes.auth import require_auth
from webui.routes.base import RouteDefinition, Routes
from webui.routes.webchat_media import (
    archived_media_response,
    read_attachments,
    save_attachment_in_workspace,
)


class AgentConversationCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    title: str = Field(min_length=1, max_length=100)
    preset_id: str = Field(min_length=1, max_length=128)


class AgentConversationInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    text: str = Field(min_length=1, max_length=16000)


class WebChatAgentRoutes(Routes):
    def get_routes(self):
        return [
            RouteDefinition(
                path="/api/webchat/agents" + path,
                methods=[method],
                endpoint=endpoint,
                tags=["webchat"],
                dependencies=[Depends(require_auth)],
            )
            for path, method, endpoint in [
                ("", "GET", self.list_agents),
                ("", "POST", self.create),
                ("/presets", "GET", self.presets),
                ("/events", "GET", self.events),
                ("/{agent_id}", "GET", self.conversation),
                ("/{agent_id}", "DELETE", self.delete),
                ("/{agent_id}/messages", "POST", self.send),
                ("/{agent_id}/messages/upload", "POST", self.send_with_attachments),
                ("/{agent_id}/messages/{message_id}/media", "GET", self.media),
                ("/{agent_id}/interrupt", "POST", self.interrupt),
            ]
        ]

    @property
    def manager(self):
        manager = getattr(self.lifecycle, "subagent_manager", None)
        if manager is None or getattr(self.lifecycle, "webchat", None) is None:
            raise HTTPException(503, detail="Subagent manager unavailable")
        return manager

    async def scope(self):
        return await self.manager.session_manager.get_session(
            self.lifecycle.webchat.adapter.SID, ensure_session=True
        )

    async def target(self, agent_id):
        scope = await self.scope()
        try:
            session = await self.manager._session(agent_id, scope.internal_id)
        except (ValueError, PermissionError) as exc:
            raise HTTPException(404, detail="Agent conversation not found") from exc
        return scope, session

    def tools(self, scope):
        pool = self.lifecycle.tool_manager.build_tool_set()
        plugin = self.lifecycle.plugin_context.get_plugin_inst("agent")
        if plugin is not None:
            pool.remove(*plugin.get_disabled_tool_names())
        mcp = self.lifecycle.mcp_manager
        servers = mcp.get_tool_server_map() if mcp is not None else {}
        pool.tools = [
            tool
            for tool in pool.tools
            if not servers.get(tool.name)
            or mcp.is_server_allowed(servers[tool.name], scope.sid)
        ]
        return pool

    async def list_agents(self):
        scope = await self.scope()
        return {"agents": await self.manager.list_agents(caller_id=scope.internal_id)}

    async def presets(self):
        scope = await self.scope()
        providers = self.lifecycle.kira_config.get("providers", {})
        presets = []
        for item in self.manager.presets.list(enabled_only=True):
            if not self.manager.presets.is_preset_allowed(item["id"], scope.sid):
                continue
            model_name = None
            if item["model"]:
                provider_id, model_id = item["model"].split(":", 1)
                resolved = resolve_model_entry(
                    providers.get(provider_id, {}), model_id, "llm"
                )
                if resolved:
                    model_name = resolved[2].get("model_name")
            presets.append({**item, "model_name": model_name})
        return {"presets": presets}

    async def create(self, payload: AgentConversationCreate):
        scope = await self.scope()
        try:
            preset = self.manager.presets.get(payload.preset_id)
            if not preset.enabled:
                raise PermissionError("Subagent preset is disabled")
            pool = self.tools(scope)
            return await self.manager.spawn(
                None,
                parent_id=scope.internal_id,
                permission_session=scope,
                title=payload.title,
                preset_id=payload.preset_id,
                source="user",
                config=preset.execution_config(
                    build_tool_execution_config(self.lifecycle.kira_config)
                ),
                parent_tools=pool,
                tools=pool,
            )
        except KeyError as exc:
            raise HTTPException(404, detail="Subagent preset not found") from exc
        except PermissionError as exc:
            raise HTTPException(403, detail=str(exc)) from exc
        except ProviderAPIError as exc:
            raise HTTPException(503, detail=str(exc)) from exc
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(409, detail=str(exc)) from exc

    async def conversation(self, agent_id: str):
        scope, _ = await self.target(agent_id)
        return await self.manager.conversation(agent_id, caller_id=scope.internal_id)

    async def send(self, agent_id: str, payload: AgentConversationInput):
        scope, _ = await self.target(agent_id)
        return await self.submit(agent_id, scope, payload.text)

    async def submit(self, agent_id, scope, message):
        try:
            pool = self.tools(scope)
            return await self.manager.followup(
                agent_id,
                message,
                caller_id=scope.internal_id,
                parent_tools=pool,
                tools=pool,
                source="user",
            )
        except ProviderAPIError as exc:
            raise HTTPException(503, detail=str(exc)) from exc
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(409, detail=str(exc)) from exc

    async def send_with_attachments(
        self,
        agent_id: str,
        text: str = Form("", max_length=16000),
        kinds: list[Literal["image", "file"]] = Form(...),
        files: list[UploadFile] = File(...),
    ):
        try:
            scope, session = await self.target(agent_id)
            attachments = await read_attachments(files, kinds, validate_images=True)
            async with self.manager.message_history.attachment_upload(
                session.sid, MessageChain(attachments)
            ) as archived:
                if any(item.get("file_type") != "archive" for item in archived):
                    raise HTTPException(400, detail="attachment_failed")
                parts = [{"type": "text", "text": text.strip()}] if text.strip() else []
                for item, attachment in zip(archived, attachments, strict=True):
                    cached = await save_attachment_in_workspace(
                        attachment,
                        get_data_path() / item["file"],
                        get_workspace_root(scope.sid, data_root=get_data_path()),
                        session.internal_id,
                    )
                    path = (
                        "data/"
                        + cached.relative_to(get_data_path().resolve()).as_posix()
                    )
                    label = (
                        "Image"
                        if item["type"] == "image"
                        else f"File name: {item['name']}"
                    )
                    parts.append(
                        {
                            "type": "text",
                            "text": f"[{label}, file_path: {path}]",
                        }
                    )
                    if item["type"] == "image":
                        parts.append(
                            {
                                "type": MEDIA_REF_TYPE,
                                "path": item["file"],
                                "mime_type": item["mime"],
                                "detail": "high",
                            }
                        )
                message = OpenAIMessage(role="user", content=parts)
                message.extra.update(attachments=archived, display_text=text.strip())
                return await self.submit(agent_id, scope, message)
        except ValueError as exc:
            raise HTTPException(400, detail=str(exc)) from exc
        finally:
            for upload in files:
                await upload.close()

    async def media(self, agent_id: str, message_id: str, element_path: str):
        scope, _ = await self.target(agent_id)
        if not re.fullmatch(r"[0-9]{1,6}", element_path):
            raise HTTPException(400, detail="Invalid element path")
        snapshot = await self.manager.conversation(
            agent_id, caller_id=scope.internal_id
        )
        message = next(
            (
                item
                for item in snapshot["messages"]
                if item["_extra"]["llm_message_id"] == message_id
            ),
            None,
        )
        attachments = message["_extra"].get("attachments", []) if message else []
        index = int(element_path)
        if index >= len(attachments):
            raise HTTPException(404, detail="Media not found")
        element = attachments[index]
        if element.get("file_type") != "archive" or not re.fullmatch(
            rf"{MEDIA_ROOT_NAME}/archive/[0-9a-f]{{64}}", element.get("file", "")
        ):
            raise HTTPException(404, detail="Media not found")
        return await archived_media_response(
            element,
            get_data_path() / MEDIA_ROOT_NAME / "archive",
            get_data_path() / element["file"],
        )

    async def interrupt(self, agent_id: str):
        scope, _ = await self.target(agent_id)
        return await self.manager.interrupt(agent_id, caller_id=scope.internal_id)

    async def delete(self, agent_id: str):
        _, session = await self.target(agent_id)
        await self.manager.session_manager.delete_session(session.sid)
        self.manager._changed()
        return {"ok": True}

    async def events(self, request: Request, agent_id: str | None = None):
        scope = await self.scope()

        async def stream():
            previous = None
            while not await request.is_disconnected():
                changed = self.manager.updates
                agents = await self.manager.list_agents(caller_id=scope.internal_id)
                conversation = None
                if any(item["id"] == agent_id for item in agents):
                    try:
                        conversation = await self.manager.conversation(
                            agent_id, caller_id=scope.internal_id
                        )
                    except ValueError as exc:
                        if str(exc) != f"Session not found: {agent_id}":
                            raise
                        agents = await self.manager.list_agents(
                            caller_id=scope.internal_id
                        )
                        if any(item["id"] == agent_id for item in agents):
                            raise
                data = json.dumps(
                    {"agents": agents, "conversation": conversation}, ensure_ascii=False
                )
                if data != previous:
                    yield f"data: {data}\n\n"
                    previous = data
                try:
                    await asyncio.wait_for(changed.wait(), timeout=15)
                    await asyncio.sleep(0.03)
                except asyncio.TimeoutError:
                    yield ": heartbeat\n\n"

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )
