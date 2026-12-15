from dataclasses import dataclass, fields
from typing import Literal

from core.db.models import Persona


@dataclass
class PersonaInfo:
    id: str
    name: str | None = None
    format: Literal["text", "yaml", "markdown", "xml"] | None = None
    content: str | None = None
    created_at: int | None = None
    is_active: bool | None = None
    reference_image_path: str | None = None
    chat_rules: str | None = None
    private_chat_rules: str | None = None
    group_chat_rules: str | None = None

    @classmethod
    def from_record(cls, record: Persona) -> "PersonaInfo":
        return cls(**{field.name: getattr(record, field.name) for field in fields(cls)})
