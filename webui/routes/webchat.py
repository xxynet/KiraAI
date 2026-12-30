import re
from typing import Literal
from uuid import UUID

from fastapi import Depends, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel, ConfigDict, Field

from webui.routes.auth import require_auth
from webui.routes.base import RouteDefinition, Routes
from webui.routes.webchat_agents import WebChatAgentRoutes
from webui.routes.webchat_media import (
    archived_media_response,
    read_attachments,
)


class WebChatProfile(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    nickname: str = Field(min_length=1, max_length=80)
    peer_nickname: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=4000)


class WebChatConfig(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    allow_file_tools: bool
    allow_exec: bool


class WebChatMessage(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    request_id: UUID
    text: str = Field(min_length=1, max_length=16000)
    reply_to: str | None = Field(default=None, min_length=1, max_length=128)
    effect: Literal["spring_fireworks"] | None = None


class WebChatRoutes(Routes):
    def get_routes(self):
        return [
            RouteDefinition(
                path="/api/webchat" + path,
                methods=[method],
                endpoint=endpoint,
                tags=["webchat"],
                dependencies=[Depends(require_auth)],
            )
            for path, method, endpoint in [
                ("", "GET", self.state),
                ("/profile", "PUT", self.save_profile),
                ("/config", "PUT", self.save_config),
                ("/messages", "GET", self.messages),
                ("/messages", "DELETE", self.clear_messages),
                ("/messages", "POST", self.send),
                ("/messages/{message_id}", "DELETE", self.delete_message),
                ("/messages/upload", "POST", self.send_with_attachments),
                ("/messages/{message_id}/media", "GET", self.media),
            ]
        ] + WebChatAgentRoutes(self.app, self.lifecycle).get_routes()

    @property
    def service(self):
        service = getattr(self.lifecycle, "webchat", None)
        if service is None:
            raise HTTPException(503, detail="unavailable")
        return service

    async def state(self):
        store = self.service.store
        return {
            "profile": await store.get_setting("profile"),
            "request": await store.latest_request(),
            "config": dict(self.service.adapter.config),
        }

    async def save_config(self, payload: WebChatConfig):
        try:
            return await self.service.save_config(payload.model_dump())
        except ValueError as exc:
            raise HTTPException(503, detail=str(exc)) from exc

    async def save_profile(self, payload: WebChatProfile):
        try:
            return await self.service.save_profile(payload.model_dump())
        except ValueError as exc:
            raise HTTPException(409, detail=str(exc)) from exc

    async def send(self, payload: WebChatMessage):
        try:
            return await self.service.submit(
                str(payload.request_id),
                payload.text,
                reply_to=payload.reply_to,
                effect=payload.effect,
            )
        except ValueError as exc:
            code = str(exc)
            raise HTTPException(
                503 if code == "unavailable" else 409, detail=code
            ) from exc

    async def send_with_attachments(
        self,
        request_id: UUID = Form(...),
        text: str = Form("", max_length=16000),
        reply_to: str | None = Form(None, min_length=1, max_length=128),
        kinds: list[Literal["image", "file"]] = Form(...),
        files: list[UploadFile] = File(...),
        effect: Literal["spring_fireworks"] | None = Form(None),
    ):
        try:
            service = self.service
            if await service.store.get_setting("profile") is None:
                raise HTTPException(409, detail="setup_required")
            attachments = await read_attachments(files, kinds)
            return await service.submit(
                str(request_id),
                text.strip(),
                attachments,
                reply_to=reply_to,
                effect=effect,
            )
        except ValueError as exc:
            code = str(exc)
            status_code = (
                503
                if code == "unavailable"
                else 409
                if code in {"request_conflict", "reply_not_found"}
                else 400
            )
            raise HTTPException(status_code, detail=code) from exc
        finally:
            for upload in files:
                await upload.close()

    async def messages(
        self, before: int | None = Query(None, ge=1), after: int = Query(0, ge=0)
    ):
        if before is not None and after:
            raise HTTPException(400, detail="Invalid cursor")
        return await self.service.store.list_messages(before=before, after=after)

    async def delete_message(self, message_id: str):
        try:
            await self.service.delete_message(message_id)
        except ValueError as exc:
            raise HTTPException(503, detail="unavailable") from exc
        except OSError as exc:
            raise HTTPException(500, detail="delete_failed") from exc
        return {"ok": True}

    async def clear_messages(self):
        try:
            await self.service.clear_messages()
        except ValueError as exc:
            raise HTTPException(503, detail="unavailable") from exc
        except OSError as exc:
            raise HTTPException(500, detail="delete_failed") from exc
        return {"ok": True}

    async def media(self, message_id: str, element_path: str):
        store = self.service.store
        if not re.fullmatch(r"[0-9]{1,6}(?:\.[0-9]{1,6}){0,3}", element_path):
            raise HTTPException(400, detail="Invalid element path")
        element = await store.get_message(message_id)
        for part in element_path.split("."):
            chain = element.get("chain") if isinstance(element, dict) else None
            index = int(part)
            if not isinstance(chain, list) or index >= len(chain):
                raise HTTPException(404, detail="Media not found")
            element = chain[index]
        if (
            not isinstance(element, dict)
            or element.get("file_type") != "archive"
            or not re.fullmatch(r"[0-9a-f]{64}", str(element.get("file", "")))
        ):
            raise HTTPException(404, detail="Media not found")

        return await archived_media_response(
            element, store.media_dir, store.media_dir / element["file"]
        )
