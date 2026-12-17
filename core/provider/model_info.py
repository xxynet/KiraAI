from dataclasses import asdict, dataclass, field
from enum import Enum

from pydantic import TypeAdapter


class ModelModality(str, Enum):
    TEXT = "text"
    IMAGE = "image"
    AUDIO = "audio"
    VIDEO = "video"
    PDF = "pdf"


class ReasoningEffort(str, Enum):
    NONE = "none"
    MINIMAL = "minimal"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    XHIGH = "xhigh"
    MAX = "max"
    DEFAULT = "default"


@dataclass(frozen=True, slots=True)
class ReasoningOptions:
    toggle: bool | None = None
    efforts: tuple[ReasoningEffort, ...] | None = None


class ModelStatus(str, Enum):
    ALPHA = "alpha"
    BETA = "beta"
    DEPRECATED = "deprecated"


class ModelType(Enum):
    LLM = "llm"
    TTS = "tts"
    STT = "stt"
    EMBEDDING = "embedding"
    RERANK = "rerank"
    IMAGE = "image"
    VIDEO = "video"
    DECISION = "decision"


@dataclass(frozen=True, slots=True)
class ModelCapabilities:
    reasoning: bool | None = None
    tool_call: bool | None = None
    structured_output: bool | None = None
    temperature: bool | None = None
    attachment: bool | None = None
    input_modalities: tuple[ModelModality, ...] | None = None
    output_modalities: tuple[ModelModality, ...] | None = None

    def to_dict(self) -> dict[str, object]:
        return {key: value for key, value in asdict(self).items() if value is not None}

    @property
    def vision(self) -> bool | None:
        if self.input_modalities is None:
            return None
        return ModelModality.IMAGE in self.input_modalities


@dataclass(frozen=True, slots=True)
class ModelLimits:
    context: int | None = None
    input: int | None = None
    output: int | None = None


@dataclass(frozen=True, slots=True)
class ModelPricing:
    """Base rates in USD per million tokens. None means unknown."""

    input: float | None = None
    output: float | None = None
    cache_read: float | None = None
    cache_write: float | None = None
    reasoning: float | None = None
    input_audio: float | None = None
    output_audio: float | None = None


@dataclass(frozen=True, slots=True)
class ModelMetadata:
    """Model properties shared by catalog entries and configured instances."""

    family: str | None = None
    canonical_model_id: str | None = None
    capabilities: ModelCapabilities = field(default_factory=ModelCapabilities)
    limits: ModelLimits = field(default_factory=ModelLimits)
    pricing: ModelPricing | None = None
    release_date: str | None = None
    last_updated: str | None = None
    knowledge: str | None = None
    open_weights: bool | None = None
    status: ModelStatus | None = None
    reasoning_options: ReasoningOptions | None = None

    def to_dict(self) -> dict:
        data = _METADATA.dump_python(self, mode="json", exclude_none=True)
        if pricing := data.get("pricing"):
            if ModelModality.AUDIO not in (self.capabilities.input_modalities or ()):
                pricing.pop("input_audio", None)
            if ModelModality.AUDIO not in (self.capabilities.output_modalities or ()):
                pricing.pop("output_audio", None)
        for key in ("capabilities", "limits", "pricing"):
            if not data.get(key):
                data.pop(key, None)
        return data

    @classmethod
    def from_dict(cls, data: dict) -> "ModelMetadata":
        return _METADATA.validate_python(data)


_METADATA = TypeAdapter(ModelMetadata)


@dataclass(frozen=True, slots=True)
class RemoteModelInfo:
    """A catalog entry. The id is the upstream API identifier."""

    id: str
    name: str | None = None
    description: str | None = None
    model_type: ModelType | None = None
    metadata: ModelMetadata = field(default_factory=ModelMetadata)
    owned_by: str | None = None

    def to_public_dict(self) -> dict[str, object]:
        """Return the public catalog fields, omitting unknown values."""
        fields = {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "metadata": self.metadata.to_dict() or None,
        }
        return {key: value for key, value in fields.items() if value is not None}


@dataclass
class ModelInfo:
    """Dataclass describing info of a model"""

    """Model type, e.g. llm, tts, image"""
    model_type: ModelType

    """Stable internal model identity"""
    model_id: str

    """Provider instance ID"""
    provider_id: str

    """Provider name defined by user"""
    provider_name: str

    """Provider config"""
    provider_config: dict = field(default_factory=dict)

    """Model instance config"""
    model_config: dict = field(default_factory=dict)

    """Upstream model identifier sent to the provider API."""
    model_name: str = ""

    metadata: ModelMetadata = field(default_factory=ModelMetadata)

    def __post_init__(self):
        # Preserve direct ModelInfo construction used by older integrations.
        if not self.model_name:
            self.model_name = self.model_id
