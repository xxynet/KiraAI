from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field

from core.chat._compat import deprecated_field


@dataclass
class User:
    """User dataclass"""

    """user unique identifier"""
    user_id: str

    """nickname"""
    nickname: str = None

    extra: dict = field(default_factory=dict)

    """group or server member nickname"""
    group_nickname: str | None = field(default=None, kw_only=True)


@dataclass
class Group:
    """Group dataclass, describing all the info of the group"""

    """group unique identifier"""
    group_id: str

    """group name"""
    group_name: str = None

    extra: dict = field(default_factory=dict)


@deprecated_field("session_id", "peer_id")
@dataclass
class Session:
    adapter_name: str

    """gm for group message, dm for direct message"""
    session_type: str

    """Identifier of the conversation peer."""
    peer_id: str

    """session title, could be group name or user nickname"""
    session_title: str = None

    """session description"""
    session_description: str = None

    """last message timestamp"""
    timestamp: int = None

    internal_id: str = None
    created_at: int = None
    updated_at: int = None

    content: list[list[dict]] = field(default_factory=list, repr=False)
    data: dict = field(default_factory=dict, repr=False)

    kind: str = "im"
    parent_id: str | None = None

    def flatten_content(self) -> list[dict]:
        """Return a deep copy of the flattened content in message order."""
        return deepcopy([message for chunk in self.content for message in chunk])

    @classmethod
    def from_record(cls, record: dict) -> Session:
        """Build an independent session snapshot from a database record."""
        parts = record["session_key"].split(":", maxsplit=2)
        if len(parts) != 3:
            raise ValueError("Invalid session routing key")
        return cls(
            adapter_name=parts[0],
            session_type=parts[1],
            peer_id=parts[2],
            session_title=record["title"],
            session_description=record["description"],
            timestamp=record["updated_at"],
            internal_id=record["id"],
            created_at=record["created_at"],
            updated_at=record["updated_at"],
            content=deepcopy(record.get("content", [])),
            data=deepcopy(record["data"]),
            kind=record.get("kind", "im"),
            parent_id=record.get("parent_id"),
        )

    @property
    def sid(self) -> str:
        """unique session identifier"""
        return f"{self.adapter_name}:{self.session_type}:{self.peer_id}"

    def __str__(self) -> str:
        return self.sid
