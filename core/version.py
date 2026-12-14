"""Persist the version transition observed when KiraAI starts."""

import json
import os
import tempfile
import time
from datetime import datetime
from pathlib import Path

from packaging.version import Version
from pydantic import (
    BaseModel,
    ConfigDict,
    field_serializer,
    field_validator,
)

from core.config.default import VERSION
from core.utils.path_utils import get_data_path


class VersionStore(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    previous_version: Version | None = None
    current_version: Version
    updated_at: datetime
    update_notice_seen: bool = False

    @field_validator("previous_version", "current_version", mode="before")
    @classmethod
    def parse_version(cls, value):
        if isinstance(value, str):
            return Version(value)
        return value

    @field_serializer("previous_version", "current_version")
    def serialize_version(self, value: Version | None) -> str | None:
        return str(value) if value is not None else None

    @field_serializer("updated_at")
    def serialize_updated_at(self, value: datetime) -> str:
        return value.isoformat(timespec="seconds")

    @classmethod
    def load(cls) -> "VersionStore | None":
        try:
            with (get_data_path() / "version.json").open(encoding="utf-8") as stream:
                return cls.model_validate(json.load(stream))
        except FileNotFoundError:
            return None

    def save(self) -> None:
        """Atomically save this record to the configured data directory.

        Preserve the recorded startup time and propagate write failures.
        Async callers should run this synchronous method in a worker thread.
        """
        path = get_data_path() / "version.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=path.parent,
                prefix=".version-",
                suffix=".tmp",
                delete=False,
            ) as stream:
                temporary = stream.name
                stream.write(self.model_dump_json(indent=2))
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        finally:
            if temporary is not None:
                Path(temporary).unlink(missing_ok=True)


def record_startup_version() -> None:
    """Record the first startup of each version, preserving ordinary restarts.

    The timestamp is local ISO 8601 time with a UTC offset at bootstrap,
    not a readiness signal.
    The first recorded version has no known previous version.
    """
    current = Version(VERSION)
    stored = VersionStore.load()
    if stored and stored.current_version == current:
        return
    previous_version = stored.current_version if stored else None

    record = VersionStore(
        current_version=current,
        previous_version=previous_version,
        updated_at=datetime.fromtimestamp(time.time()).astimezone(),
    )
    record.save()
