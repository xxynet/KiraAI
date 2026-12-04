import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


class TelemetryEventType:
    SYSTEM_STARTUP = "system_startup"
    SYSTEM_SHUTDOWN = "system_shutdown"
    MESSAGE_STATS = "message_stats"
    LLM_USAGE = "llm_usage"
    HEARTBEAT = "heartbeat"
    UUID_REQUEST = "uuid_request"
    TELEMETRY_DISABLED = "telemetry_disabled"
    TELEMETRY_ENABLED = "telemetry_enabled"


@dataclass(slots=True)
class TelemetryEvent:
    event_type: str
    data: dict[str, Any]
    event_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    timestamp: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    client_uuid: str | None = None
    signature: str | None = None
    _on_success: Callable[[], Any] | None = field(default=None, repr=False)
    _on_complete: Callable[[], None] | None = field(default=None, repr=False)

    def to_payload(self) -> dict[str, Any]:
        payload = {
            "event_id": self.event_id,
            "event_type": self.event_type,
            "timestamp": self.timestamp,
            "client_uuid": self.client_uuid,
            "data": self.data,
        }
        if self.signature:
            payload["signature"] = self.signature
        return payload
