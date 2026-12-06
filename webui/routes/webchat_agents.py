import asyncio
import json

from fastapi import Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from core.config.tool_execution import build_tool_execution_config
from core.provider import ProviderAPIError
from webui.routes.auth import require_auth
from webui.routes.base import RouteDefinition, Routes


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
        return {
            "presets": [
                item
                for item in self.manager.presets.list(enabled_only=True)
                if self.manager.presets.is_preset_allowed(item["id"], scope.sid)
            ]
        }

    async def create(self, payload: AgentConversationCreate):
        scope = await self.scope()
        try:
            preset = self.manager.presets.get(payload.preset_id)
            if not preset.enabled:
                raise PermissionError("Subagent preset is disabled")
            pool = self.tools(scope)
            return await self.manager.spawn(
                None,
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
        try:
            pool = self.tools(scope)
            return await self.manager.followup(
                agent_id,
                payload.text,
                caller_id=scope.internal_id,
                parent_tools=pool,
                tools=pool,
                source="user",
            )
        except ProviderAPIError as exc:
            raise HTTPException(503, detail=str(exc)) from exc
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(409, detail=str(exc)) from exc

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
                    conversation = await self.manager.conversation(
                        agent_id, caller_id=scope.internal_id
                    )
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
