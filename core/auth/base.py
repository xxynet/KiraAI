from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Generic, Literal, TypeVar

LoginStatus = Literal["pending", "confirmed", "expired", "denied", "error"]


@dataclass(frozen=True, kw_only=True)
class LoginStartResult:
    poll_interval: int = 2
    expires_in: int = 300


@dataclass(frozen=True)
class LoginPollResult:
    status: LoginStatus
    config_patch: dict[str, Any] = field(default_factory=dict)
    message: str = ""


StartResultT = TypeVar("StartResultT", bound=LoginStartResult, covariant=True)


class LoginInputError(ValueError):
    """Invalid user input that can be corrected in the same login session."""


class BaseLoginHandler(ABC, Generic[StartResultT]):
    """Handle a single interactive login attempt."""

    @abstractmethod
    async def start(self) -> StartResultT:
        """Start login and return the interaction details."""

    @abstractmethod
    async def poll(self, **kwargs: Any) -> LoginPollResult:
        """Check the current login state once."""

    async def close(self) -> None:
        """Release resources held by the login flow."""
