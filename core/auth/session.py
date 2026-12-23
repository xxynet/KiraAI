import asyncio
import secrets
from collections import deque
from dataclasses import dataclass, field, replace

from core.logging_manager import get_logger

from .base import BaseLoginHandler, LoginInputError, LoginPollResult, StartResultT

logger = get_logger("auth", "blue")


class LoginSessionLimitExceeded(Exception):
    pass


class LoginSessionExpired(Exception):
    pass


class LoginSessionNotFound(Exception):
    pass


@dataclass(slots=True)
class _LoginSession:
    handler: BaseLoginHandler | None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    terminal_result: LoginPollResult | None = None
    expires_at: float = 0
    expiry_task: asyncio.Task | None = None
    poll_task: asyncio.Task | None = None
    cancelling: bool = False

    async def release(self) -> None:
        handler, self.handler = self.handler, None
        if handler is not None:
            try:
                await handler.close()
            except Exception as exc:
                logger.error(f"Failed to close login handler: {exc}")


class LoginSessionManager:
    """Own interactive login attempts on the application event loop."""

    def __init__(self, max_sessions: int = 20):
        self._max_sessions = max_sessions
        self._sessions: dict[str, _LoginSession] = {}
        # Allow a late poll to distinguish expiry from an unknown session.
        self._expired: deque[str] = deque(maxlen=max_sessions)
        self._closed = False

    async def start(
        self, handler: BaseLoginHandler[StartResultT]
    ) -> tuple[str, StartResultT]:
        session = _LoginSession(handler)
        if self._closed or len(self._sessions) >= self._max_sessions:
            await session.release()
            if self._closed:
                raise RuntimeError("Login session manager is closed")
            raise LoginSessionLimitExceeded

        # Reserve capacity before the first network request.
        session_id = secrets.token_urlsafe(24)
        self._sessions[session_id] = session
        async with session.lock:
            try:
                result = await handler.start()
                if self._closed:
                    raise RuntimeError("Login session manager is closed")
                result = replace(
                    result,
                    poll_interval=max(1, int(result.poll_interval)),
                    expires_in=max(30, min(int(result.expires_in), 600)),
                )
                session.expires_at = (
                    asyncio.get_running_loop().time() + result.expires_in
                )
                session.expiry_task = asyncio.create_task(
                    self._expire(session_id, session)
                )
                return session_id, result
            except BaseException:
                self._sessions.pop(session_id, None)
                await session.release()
                raise

    async def _expire(self, session_id: str, session: _LoginSession) -> None:
        await asyncio.sleep(session.expires_at - asyncio.get_running_loop().time())
        async with session.lock:
            self._expired.append(session_id)
            await self._remove(session_id, session)

    async def _remove(self, session_id: str, session: _LoginSession) -> None:
        if session.expiry_task and session.expiry_task is not asyncio.current_task():
            session.expiry_task.cancel()
        try:
            await session.release()
        finally:
            self._sessions.pop(session_id, None)

    async def poll(self, session_id: str, **kwargs) -> LoginPollResult:
        session = self._sessions.get(session_id)
        if session is None:
            if session_id in self._expired:
                self._expired.remove(session_id)
                raise LoginSessionExpired
            raise LoginSessionNotFound

        async with session.lock:
            if asyncio.get_running_loop().time() >= session.expires_at:
                await self._remove(session_id, session)
                raise LoginSessionExpired
            if session.cancelling or session_id not in self._sessions:
                raise LoginSessionNotFound
            if session.terminal_result is not None:
                return session.terminal_result
            assert session.handler is not None
            try:
                session.poll_task = asyncio.create_task(session.handler.poll(**kwargs))
                result = await session.poll_task
            except asyncio.CancelledError:
                if session.cancelling:
                    raise LoginSessionNotFound from None
                raise
            except LoginInputError:
                raise
            except Exception as exc:
                logger.error(f"Failed to poll login: {exc}")
                result = LoginPollResult(status="error", message=str(exc))
            finally:
                session.poll_task = None
            if result.status != "pending":
                session.terminal_result = result
                await session.release()
            return result

    async def cancel(self, session_id: str) -> None:
        session = self._sessions.get(session_id)
        if session is not None:
            if not session.cancelling:
                session.cancelling = True
                if session.poll_task is not None:
                    session.poll_task.cancel()
            async with session.lock:
                await self._remove(session_id, session)
        if session_id in self._expired:
            self._expired.remove(session_id)

    async def close(self) -> None:
        self._closed = True
        await asyncio.gather(*(self.cancel(sid) for sid in self._sessions))
        self._expired.clear()
