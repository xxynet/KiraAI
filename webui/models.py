"""
Pydantic models shared across WebUI routes.
"""

from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import AliasChoices, BaseModel, Field, field_validator

from core.adapter.adapter_info import AdapterError

# Re-export for webui.routes.plugin_store; kept as an aliased import so linters treat it as intentional.
from core.plugin.store import PluginStoreItemResponse as PluginStoreItemResponse  # noqa: PLC0414
from core.provider.model_info import ModelMetadata, RemoteModelInfo


class LoginRequest(BaseModel):
    username: str
    password: str


class LoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class OverviewWidget(BaseModel):
    widget_id: str
    label: str | dict[str, str]
    content: str = ""
    icon: str = "Box"
    color: Literal["blue", "green", "purple", "yellow", "red", "gray"] = "blue"
    order: int = 100
    size: Literal["small", "wide"] = "small"


class HourlyMessageCount(BaseModel):
    """One data point for the hourly message line chart."""

    hour_ts: int = 0  # Unix timestamp of the hour bucket
    count: int = 0


class PlatformMessageCount(BaseModel):
    """One data point for the platform distribution pie chart."""

    platform: str = ""
    count: int = 0


class LLMModelStat(BaseModel):
    """Per-model LLM usage summary."""

    model: str = ""
    calls: int = 0
    success: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    total_response_ms: int = 0
    avg_response_ms: float = 0


class LLMSummary(BaseModel):
    """Aggregated LLM usage statistics."""

    total_calls: int = 0
    total_input_tokens: int = 0
    total_output_tokens: int = 0
    total_cached_tokens: int = 0
    success_count: int = 0
    total_response_ms: int = 0
    by_model: list[LLMModelStat] = Field(default_factory=list)


class CacheHitHourlyPoint(BaseModel):
    """One (hour, model) bucket for the main-model cache hit rate line chart."""

    hour_ts: int = 0  # Unix timestamp of the hour bucket
    model: str = ""  # Display name of the model that served the calls
    hit_rate: float = 0  # Percentage 0..100, token-weighted
    cached_tokens: int = 0
    input_tokens: int = 0
    calls: int = 0


class OverviewResponse(BaseModel):
    total_adapters: int = 0
    active_adapters: int = 0
    total_providers: int = 0
    active_providers: int = 0
    total_messages: int = 0
    runtime_duration: int = 0  # System uptime in seconds
    memory_usage: int = 0  # Process memory usage in MB
    total_memory: int = 0  # Total system memory in MB
    widgets: list[OverviewWidget] = Field(default_factory=list)
    message_hourly: list[HourlyMessageCount] = Field(default_factory=list)
    message_by_platform: list[PlatformMessageCount] = Field(default_factory=list)
    llm_summary: LLMSummary = Field(default_factory=LLMSummary)
    cache_hit_hourly: list[CacheHitHourlyPoint] = Field(default_factory=list)
    # Hour-aligned start of the 24-hour window shared by the chart and average.
    cache_hit_since_ts: int = 0
    # Overall token-weighted cache hit rate (0..100); None when no call reported cache usage.
    cache_hit_avg: float | None = None


class VersionResponse(BaseModel):
    version: str


class OAuthLoginStartRequest(BaseModel):
    config: dict = Field(default_factory=dict)


class OAuthLoginPollRequest(BaseModel):
    callback_url: str | None = Field(default=None, max_length=16384)


class ProviderBase(BaseModel):
    name: str
    type: str
    status: Literal["active", "inactive"] = "active"
    config: dict = Field(default_factory=dict)
    locales: dict[str, dict[str, str]] = Field(default_factory=dict)


class ProviderStatusUpdateRequest(BaseModel):
    status: Literal["active", "inactive"]


class ProviderResponse(ProviderBase):
    id: str
    model_config_data: dict = Field(default_factory=dict, alias="model_config")
    supported_model_types: list[str] = Field(default_factory=list)
    type_display_name: str = ""
    type_locales: dict[str, dict[str, str]] = Field(default_factory=dict)
    type_icon: str | None = None
    type_icon_dark: str | None = None


class ModelCreateRequest(BaseModel):
    metadata: ModelMetadata | None = None
    model_type: str
    model_name: str = Field(
        min_length=1, validation_alias=AliasChoices("model_name", "model_id")
    )
    config: dict = Field(default_factory=dict)


class ModelUpdateRequest(BaseModel):
    metadata: ModelMetadata | None = None
    model_name: str | None = Field(default=None, min_length=1)
    config: dict = Field(default_factory=dict)


class ModelSyncRequest(BaseModel):
    """Batch sync: add and remove upstream model names."""

    add_models: list[RemoteModelInfo] = Field(default_factory=list)
    add_ids: list[str] = Field(default_factory=list)
    delete_ids: list[str] = Field(default_factory=list)
    config: dict = Field(default_factory=dict)


class HealthCheckRequest(BaseModel):
    """Health check request for a specific model."""

    model_type: str
    model_id: str


class HealthCheckResponse(BaseModel):
    """Health check result."""

    success: bool
    latency: int | None = None
    error: str | None = None


class AdapterBase(BaseModel):
    name: str
    platform: str
    status: str = "inactive"
    description: str = ""
    config: dict = Field(default_factory=dict)
    locales: dict[str, dict[str, str]] = Field(default_factory=dict)


class AdapterResponse(AdapterBase):
    error: AdapterError | None = None
    id: str
    platform_display_name: str = ""
    platform_locales: dict[str, dict[str, str]] = Field(default_factory=dict)
    platform_icon: str | None = None
    platform_icon_dark: str | None = None


class QRCodeLoginStartRequest(BaseModel):
    config: dict = Field(default_factory=dict)


class PersonaBase(BaseModel):
    name: str
    format: str = "text"
    content: str = ""
    chat_rules: str = ""
    private_chat_rules: str = ""
    group_chat_rules: str = ""


class PersonaGeneratorMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=4000)


class PersonaGeneratorTurnRequest(BaseModel):
    messages: list[PersonaGeneratorMessage] = Field(default_factory=list, max_length=50)


class PersonaGeneratorTurnResponse(BaseModel):
    type: Literal["question", "proposal"]
    question: str | None = None
    options: list[str] = Field(default_factory=list)
    allow_custom: bool = True
    name: str | None = None
    format: str | None = None
    content: str | None = None
    chat_rules: str | None = None


class PersonaResponse(PersonaBase):
    id: str
    created_at: int = 0
    is_active: bool = False
    reference_image_path: str | None = None


class TokenLoginRequest(BaseModel):
    access_token: str


class OnboardingStatusResponse(BaseModel):
    completed: bool
    version: int
    # True only while onboarding is still pending and the first-run
    # access-token setup page (set or skip) has not been visited yet.
    token_setup_required: bool = False


class OnboardingCompleteRequest(BaseModel):
    lang: Literal["en", "zh"]
    timezone: str | None = None

    @field_validator("timezone")
    @classmethod
    def validate_timezone(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            return None
        try:
            ZoneInfo(value)
        except (OSError, ZoneInfoNotFoundError) as exc:
            raise ValueError("Invalid IANA timezone") from exc
        return value


class OnboardingTokenSetupRequest(BaseModel):
    # None/empty means "skip for now"; a value replaces the auto-generated
    # access token during first-run setup.
    token: str | None = None


class OnboardingTokenSetupResponse(BaseModel):
    skipped: bool
    # Fresh session JWT re-minted against the new access token; only present
    # when a token was actually set (skipping keeps the current session).
    access_token: str | None = None


class ChangeTokenRequest(BaseModel):
    old_token: str
    new_token: str


class StickerItem(BaseModel):
    id: str
    desc: str = ""
    path: str


class StickerUpdateRequest(BaseModel):
    desc: str = ""


class PageMenu(BaseModel):
    """Menu entry for a plugin page, shown in sidebar."""

    route: str
    label: str | dict[str, str]
    icon: str | None = None
    order: int = 100

    @field_validator("label")
    @classmethod
    def validate_label(cls, v):
        if isinstance(v, str):
            if not v.strip():
                raise ValueError("label string must not be empty or whitespace")
            return v
        if isinstance(v, dict):
            for key, val in v.items():
                if not isinstance(key, str) or not isinstance(val, str):
                    raise ValueError(
                        f"label dict keys and values must be strings, "
                        f"got {type(key).__name__}: {type(val).__name__}"
                    )
                if not val.strip():
                    raise ValueError(
                        f"label dict value for '{key}' must not be empty or whitespace"
                    )
            return v
        raise ValueError(f"label must be a str or dict, got {type(v).__name__}")


class PluginItem(BaseModel):
    id: str
    name: str
    version: str = ""
    author: str = ""
    description: str = ""
    repo: str | None = None
    enabled: bool = True
    builtin: bool = False
    uninstallable: bool = False
    locales: dict[str, dict[str, str]] = Field(default_factory=dict)
    tags: list[str] = Field(default_factory=list)
    core_version: str | None = None
    error: str | None = None
    status: str = "pending"
    menus: list[PageMenu] = Field(default_factory=list)
    icon: str | None = None
    icon_dark: str | None = None


class PluginComponent(BaseModel):
    type: Literal[
        "tool",
        "tag",
        "hook",
        "page",
        "api",
        "websocket",
        "static",
        "widget",
        "provider",
        "adapter",
        "adapter_capability",
    ]
    name: str
    description: str | dict[str, str] = ""


class PluginConfigUpdateRequest(BaseModel):
    config: dict[str, Any] = Field(default_factory=dict)


class PluginInstallGithubRequest(BaseModel):
    repo_url: str
    display_name: str | None = Field(default=None, max_length=200)
    proxy: str | None = None
    gh_proxy: str | None = None
    commit_sha: str | None = None

    @field_validator("commit_sha")
    @classmethod
    def validate_commit_sha(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip().lower()
        if len(normalized) != 40 or any(
            char not in "0123456789abcdef" for char in normalized
        ):
            raise ValueError("commit_sha must be a full 40-character Git commit SHA")
        return normalized


class PluginInstallResult(PluginItem):
    warnings: list[str] = Field(default_factory=list)


class PluginInstallTask(BaseModel):
    """A background GitHub plugin installation task."""

    task_id: str
    repo_url: str
    commit_sha: str | None = None
    status: Literal["installing", "completed", "failed", "cancelled"]
    stage: Literal[
        "downloading",
        "installing_dependencies",
        "loading",
        "completed",
        "failed",
        "cancelled",
    ]
    plugin_id: str | None = None
    error: str | None = None
    warnings: list[str] = Field(default_factory=list)


class PluginUpdateCheckItem(BaseModel):
    plugin_id: str
    current_version: str = ""
    latest_version: str | None = None
    commit_sha: str | None = None
    has_update: bool = False
    error: str | None = None


class PluginUpdateRequest(BaseModel):
    gh_proxy: str | None = None
    commit_sha: str | None = None

    @field_validator("commit_sha")
    @classmethod
    def validate_commit_sha(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip().lower()
        if len(normalized) != 40 or any(
            char not in "0123456789abcdef" for char in normalized
        ):
            raise ValueError("commit_sha must be a full 40-character Git commit SHA")
        return normalized


class PluginUpdateQueueItem(PluginUpdateRequest):
    plugin_id: str = Field(min_length=1, max_length=200)


class PluginUpdateQueueRequest(BaseModel):
    items: list[PluginUpdateQueueItem] = Field(min_length=1, max_length=100)


class PluginUpdateTask(BaseModel):
    """An in-memory queued plugin update."""

    task_id: str
    plugin_id: str
    name: str
    commit_sha: str | None = None
    status: Literal["queued", "running", "completed", "failed", "cancelled"]
    stage: Literal[
        "queued",
        "downloading",
        "installing_dependencies",
        "loading",
        "completed",
        "failed",
        "cancelled",
    ]
    error: str | None = None
    warnings: list[str] = Field(default_factory=list)


class PluginTask(BaseModel):
    """An installation or update in the shared in-memory FIFO queue."""

    task_id: str
    operation: Literal["install", "update"]
    source: Literal["github", "upload"] = "github"
    plugin_id: str | None = None
    name: str
    repo_url: str | None = None
    commit_sha: str | None = None
    status: Literal["queued", "running", "completed", "failed", "cancelled"]
    required_core_version: str | None = None
    current_core_version: str | None = None
    confirmation_id: str | None = None
    stage: Literal[
        "awaiting_confirmation",
        "queued",
        "downloading",
        "extracting",
        "installing_dependencies",
        "loading",
        "completed",
        "failed",
        "cancelled",
    ]
    error: str | None = None
    warnings: list[str] = Field(default_factory=list)


class PluginStoreFetchRequest(BaseModel):
    url: str | None = None
    source_id: str | None = None
    force_refresh: bool = False


class PluginStoreSourceItem(BaseModel):
    id: str
    name: str
    url: str
    cache_file: str | None = None
    updated_at: int = 0
    is_current: bool = False
    created_at: int = 0


class PluginStoreSourceCreateRequest(BaseModel):
    name: str
    url: str


class PluginStoreSourceUpdateRequest(BaseModel):
    name: str | None = None
    url: str | None = None


class McpServerItem(BaseModel):
    id: str
    type: str = ""
    name: str = ""
    description: str = ""
    enabled: bool = False
    url: str = ""
    tools_count: int = 0


class McpToolItem(BaseModel):
    name: str
    description: str = ""
    parameters: Any = Field(default_factory=dict)
    enabled: bool = True


class McpServerConfigUpdateRequest(BaseModel):
    name: str | None = None
    description: str | None = None
    # Accept either a raw JSON string or an object so the frontend can
    # send the Monaco editor content directly as a string.
    config: Any = Field(default_factory=dict)


class McpServerCreateRequest(BaseModel):
    name: str
    description: str | None = None
    config: Any


class SkillItem(BaseModel):
    id: str
    name: str
    description: str = ""
    enabled: bool = True
    path: str = ""
    size_bytes: int = 0


class SkillFileItem(BaseModel):
    path: str
    size_bytes: int


class SkillFileUpdateRequest(BaseModel):
    content: str = Field(strict=True)
    original_content: str = Field(strict=True)


class DirectoryEntry(BaseModel):
    name: str
    path: str
    size_bytes: int = 0
    file_count: int = 0


StorageCategoryId = Literal[
    "image_descriptions", "message_archives", "temp", "logs", "update_packages"
]


class StorageCategory(BaseModel):
    id: StorageCategoryId
    retention_days: int | None = None
    size_bytes: int = 0
    item_count: int = 0
    cleanable_bytes: int = 0
    cleanable_count: int = 0
    available: bool = True


class StorageCleanupResponse(BaseModel):
    deleted_count: int = 0
    deleted_bytes: int = 0
    failed_count: int = 0


class StorageUsageEntry(BaseModel):
    id: Literal[
        "sessions",
        "media",
        "database",
        "plugins",
        "runtime",
        "backups",
        "temp",
        "logs",
        "other",
    ]
    size_bytes: int = 0


class StorageInfoResponse(BaseModel):
    data_path: str
    total_size_bytes: int = 0
    disk_total_bytes: int = 0
    disk_used_bytes: int = 0
    disk_free_bytes: int = 0
    directories: list[DirectoryEntry] = Field(default_factory=list)
    categories: list[StorageCategory] = Field(default_factory=list)
    usage_breakdown: list[StorageUsageEntry] = Field(default_factory=list)


class ReleaseItem(BaseModel):
    tag_name: str
    name: str | None = None
    body: str | None = None
    html_url: str | None = None
    published_at: str | None = None
    prerelease: bool = False
    draft: bool = False


class UpdateNotice(BaseModel):
    previous_version: str
    current_version: str
    updated_at: str


class ReleasesResponse(BaseModel):
    current_version: str
    releases: list[ReleaseItem]
    update_tags: list[str] = []


class BackupCreateResponse(BaseModel):
    filename: str
    size_bytes: int = 0
    created_at: str = ""


class BackupProgressResponse(BaseModel):
    id: str
    status: Literal["queued", "running", "completed", "failed"] = "queued"
    stage: Literal[
        "queued", "scanning", "compressing", "finalizing", "completed", "failed"
    ] = "queued"
    percent: int = Field(default=0, ge=0, le=100)
    result: BackupCreateResponse | None = None
    error: Literal["backup_exists"] | None = None


class RestoreResponse(BaseModel):
    success: bool
    message: str = ""


class DownloadReleaseRequest(BaseModel):
    tag_name: str


class UpdateStageProgress(BaseModel):
    status: str = "pending"
    percent: int = 0


class ReleaseUpdateProgress(BaseModel):
    id: str
    target_version: str
    status: str
    stage: str
    message: str
    overall_percent: int = 0
    stages: dict[str, UpdateStageProgress] = Field(default_factory=dict)
