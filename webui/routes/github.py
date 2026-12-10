"""Authenticated WebUI endpoints for GitHub account connections."""

from typing import Annotated

from fastapi import Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field

from core.logging_manager import get_logger
from core.utils.github import GitHubConnection, GitHubError
from webui.routes.auth import require_auth
from webui.routes.base import RouteDefinition, Routes

logger = get_logger("github", "blue")


class DeviceRequest(BaseModel):
    flow_id: str = Field(min_length=1, max_length=100)


class StarStatusesRequest(BaseModel):
    repos: list[Annotated[str, Field(min_length=1, max_length=2048)]] = Field(
        min_length=1, max_length=50
    )


class StarRequest(BaseModel):
    repo: str = Field(min_length=1, max_length=2048)
    starred: bool


class GitHubRoutes(Routes):
    def __init__(self, app, lifecycle=None):
        super().__init__(app, lifecycle)
        self.connection = GitHubConnection()

    def get_routes(self):
        return [
            RouteDefinition(
                path=f"/api/github/{path}",
                methods=[method],
                endpoint=endpoint,
                tags=["github"],
                dependencies=[Depends(require_auth)],
            )
            for path, method, endpoint in [
                ("status", "GET", self.status),
                ("device", "POST", self.start),
                ("device/poll", "POST", self.poll),
                ("device", "DELETE", self.cancel),
                ("connection", "DELETE", self.disconnect),
                ("stars", "POST", self.star_statuses),
                ("star", "PUT", self.set_star),
            ]
        ]

    @staticmethod
    def fail(exc: GitHubError, operation: str):
        logger.error(
            "GitHub %s failed [%s]: %s",
            operation,
            exc.code,
            exc.message or str(exc),
            exc_info=(type(exc), exc, exc.__traceback__),
        )
        raise HTTPException(
            exc.status, detail={"code": exc.code, "message": exc.message}
        ) from exc

    async def status(self, response: Response):
        response.headers["Cache-Control"] = "no-store"
        user = None
        try:
            user = (await self.connection.current()).user
        except GitHubError as exc:
            if exc.code not in {"disconnected", "expired"}:
                self.fail(exc, "status")
        return {"user": user}

    async def start(self, response: Response):
        response.headers["Cache-Control"] = "no-store"
        try:
            return await self.connection.start()
        except GitHubError as exc:
            self.fail(exc, "start device authorization")

    async def poll(self, payload: DeviceRequest, response: Response):
        response.headers["Cache-Control"] = "no-store"
        try:
            return await self.connection.poll(payload.flow_id)
        except GitHubError as exc:
            self.fail(exc, "poll device authorization")

    async def cancel(self, flow_id: str = Query(min_length=1, max_length=100)):
        try:
            await self.connection.cancel(flow_id)
        except GitHubError as exc:
            self.fail(exc, "cancel device authorization")
        return {"success": True}

    async def disconnect(self):
        try:
            await self.connection.disconnect()
        except GitHubError as exc:
            self.fail(exc, "disconnect")
        return {"success": True}

    async def star_statuses(self, payload: StarStatusesRequest, response: Response):
        response.headers["Cache-Control"] = "no-store"
        try:
            return await self.connection.star_statuses(payload.repos)
        except (GitHubError, ValueError) as exc:
            self.fail(
                exc if isinstance(exc, GitHubError) else GitHubError("invalid_repo"),
                f"query Star statuses for {payload.repos!r}",
            )

    async def set_star(self, payload: StarRequest):
        try:
            return await self.connection.star(payload.repo, payload.starred)
        except (GitHubError, ValueError) as exc:
            self.fail(
                exc if isinstance(exc, GitHubError) else GitHubError("invalid_repo"),
                f"{'Star' if payload.starred else 'unstar'} {payload.repo}",
            )
