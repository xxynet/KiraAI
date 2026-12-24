// API Response & Request Types - mirrors webui/models.py

export interface LoginRequest {
  username: string
  password: string
}

export interface TokenLoginRequest {
  access_token: string
}

export interface LoginResponse {
  access_token: string
  token_type: string
}

export interface AuthConfigResponse {
  auth_enabled: boolean
}

export interface OnboardingStatusResponse {
  completed: boolean
  version: number
  token_setup_required: boolean
}

export interface OnboardingCompleteRequest {
  lang: 'en' | 'zh'
  timezone?: string | null
}

export interface OnboardingTokenSetupRequest {
  token?: string | null
}

export interface OnboardingTokenSetupResponse {
  skipped: boolean
  access_token?: string | null
}

export interface OverviewWidget {
  widget_id: string
  label: string | Record<string, string>
  content: string
  icon: string
  color: string
  order: number
  size: 'small' | 'wide'
}

export interface OverviewResponse {
  total_adapters: number
  active_adapters: number
  total_providers: number
  active_providers: number
  total_messages: number
  runtime_duration: number
  memory_usage: number
  total_memory: number
  widgets: OverviewWidget[]
  message_hourly: HourlyMessageCount[]
  message_by_platform: PlatformMessageCount[]
  llm_summary: LLMSummary
  cache_hit_hourly: CacheHitHourlyPoint[]
  cache_hit_since_ts: number
  cache_hit_avg: number | null
}

export interface HourlyMessageCount {
  hour_ts: number
  count: number
}

export interface PlatformMessageCount {
  platform: string
  count: number
}

export interface LLMModelStat {
  model: string
  calls: number
  success: number
  input_tokens: number
  output_tokens: number
  cached_tokens: number
  total_response_ms: number
  avg_response_ms: number
}

export interface LLMSummary {
  total_calls: number
  total_input_tokens: number
  total_output_tokens: number
  total_cached_tokens: number
  success_count: number
  total_response_ms: number
  by_model: LLMModelStat[]
}

export interface CacheHitHourlyPoint {
  hour_ts: number
  model: string
  hit_rate: number
  cached_tokens: number
  input_tokens: number
  calls: number
}

export interface VersionResponse {
  version: string
}

export interface ProviderBase {
  name: string
  type: string
  status: 'active' | 'inactive'
  config: Record<string, any>
  locales?: Record<string, Record<string, string>>
}

export interface ProviderType {
  id: string
  display_name: string
  description: string
  locales: Record<string, Record<string, string>>
  icon?: string | null
  icon_dark?: string | null
}

export interface ProviderResponse extends ProviderBase {
  id: string
  model_config: Record<string, any>
  supported_model_types: string[]
  type_display_name: string
  type_locales: Record<string, Record<string, string>>
  type_icon?: string | null
  type_icon_dark?: string | null
}

export type ModelModality = 'text' | 'image' | 'audio' | 'video' | 'pdf'

export interface ModelCapabilities {
  reasoning?: boolean
  tool_call?: boolean
  structured_output?: boolean
  temperature?: boolean
  attachment?: boolean
  input_modalities?: ModelModality[]
  output_modalities?: ModelModality[]
}

export type ReasoningEffort = 'none' | 'minimal' | 'low' | 'medium' | 'high' | 'xhigh' | 'max' | 'default'

export interface ModelMetadata {
  family?: string
  canonical_model_id?: string
  capabilities?: ModelCapabilities
  limits?: { context?: number; input?: number; output?: number }
  reasoning_options?: {
    toggle?: boolean
    efforts?: ReasoningEffort[]
  }
  pricing?: Partial<Record<'input' | 'output' | 'cache_read' | 'cache_write' | 'reasoning' | 'input_audio' | 'output_audio', number>>
  release_date?: string
  last_updated?: string
  knowledge?: string
  open_weights?: boolean
  status?: 'alpha' | 'beta' | 'deprecated'
}

export interface RemoteModelInfo {
  id: string
  name?: string
  description?: string
  metadata?: ModelMetadata
}

export interface ConfiguredModel {
  model_name: string
  metadata?: ModelMetadata
  config: Record<string, any>
}

export type ProviderModels = Record<string, Record<string, ConfiguredModel>>

export interface ModelCreateRequest extends ConfiguredModel {
  model_type: string
}

export interface ModelUpdateRequest {
  metadata?: ModelMetadata
  model_name?: string
  config: Record<string, any>
}

export interface AdapterBase {
  name: string
  platform: string
  status: string
  description: string
  config: Record<string, any>
}

export interface AdapterPlatform {
  id: string
  display_name: string
  description: string
  locales: Record<string, Record<string, string>>
  icon?: string | null
  icon_dark?: string | null
  login_method?: string | null
}
export type QRCodeLoginStatus = 'pending' | 'confirmed' | 'expired' | 'denied' | 'error'

export interface QRCodeLoginStartResponse {
  session_id: string
  status: QRCodeLoginStatus
  qrcode_image: string
  poll_interval: number
  expires_in: number
}

export interface QRCodeLoginPollResponse {
  status: QRCodeLoginStatus
  config_patch: Record<string, any>
  message: string
}

export interface AdapterError {
  message: string
  traceback: string
}

export interface AdapterResponse extends AdapterBase {
  error: AdapterError | null
  id: string
  platform_display_name: string
  platform_locales: Record<string, Record<string, string>>
  platform_icon?: string | null
  platform_icon_dark?: string | null
}

export interface PersonaBase {
  name: string
  format: string
  content: string
  chat_rules?: string
  private_chat_rules?: string
  group_chat_rules?: string
}

export interface PersonaResponse extends PersonaBase {
  id: string
  created_at?: number
  is_active?: boolean
  reference_image_path?: string | null
}

export interface PersonaContentResponse {
  content: string
  format: string
}

export interface PersonaContentUpdateRequest {
  content: string
  format?: string
}

export interface StickerItem {
  id: string
  desc: string
  path: string
}

export interface StickerUpdateRequest {
  desc: string
}

export interface PageMenu {
  route: string
  label: string | Record<string, string>
  icon: string | null
  order: number
}

export interface PluginItem {
  id: string
  name: string
  version: string
  author: string
  description: string
  repo: string | null
  enabled: boolean
  builtin?: boolean
  uninstallable?: boolean
  tags: string[]
  core_version?: string | null
  error?: string | null
  status?: string
  menus?: PageMenu[]
  icon?: string | null
  icon_dark?: string | null
}

export interface PluginComponent {
  type: 'tool' | 'tag' | 'hook' | 'page' | 'api' | 'websocket' | 'static' | 'widget' | 'provider' | 'adapter' | 'adapter_capability'
  name: string
  description: string | Record<string, string>
}

export interface PluginConfigUpdateRequest {
  config: Record<string, any>
}

export interface PluginInstallGithubRequest {
  repo_url: string
  display_name?: string | null
  proxy?: string | null
  gh_proxy?: string | null
  commit_sha?: string | null
}

export interface PluginInstallResult extends PluginItem {
  warnings: string[]
}

export interface PluginInstallTask {
  task_id: string
  repo_url: string
  commit_sha?: string | null
  status: 'installing' | 'completed' | 'failed' | 'cancelled'
  stage: 'downloading' | 'installing_dependencies' | 'loading' | 'completed' | 'failed' | 'cancelled'
  plugin_id?: string | null
  error?: string | null
  warnings: string[]
}

export interface PluginUpdateQueueItem {
  plugin_id: string
  gh_proxy?: string | null
  commit_sha?: string | null
}

export interface PluginUpdateTask {
  task_id: string
  plugin_id: string
  name: string
  commit_sha?: string | null
  status: 'queued' | 'running' | 'completed' | 'failed' | 'cancelled'
  stage: 'queued' | 'downloading' | 'installing_dependencies' | 'loading' | 'completed' | 'failed' | 'cancelled'
  error?: string | null
  warnings: string[]
}

export interface PluginTask {
  task_id: string
  operation: 'install' | 'update'
  source: 'github' | 'upload'
  plugin_id: string | null
  name: string
  repo_url: string | null
  commit_sha?: string | null
  status: 'queued' | 'running' | 'completed' | 'failed' | 'cancelled'
  required_core_version?: string | null
  current_core_version?: string | null
  confirmation_id?: string | null
  stage: 'awaiting_confirmation' | 'queued' | 'downloading' | 'extracting' | 'installing_dependencies' | 'loading' | 'completed' | 'failed' | 'cancelled'
  error?: string | null
  warnings: string[]
}
export interface McpServerItem {
  id: string
  type: string
  name: string
  description: string
  enabled: boolean
  url: string
  tools_count: number
}

export interface McpToolItem {
  name: string
  description: string
  parameters: Record<string, unknown>
  enabled: boolean
}

export interface McpServerCreateRequest {
  name: string
  description?: string | null
  config: any
}

export interface McpServerConfigUpdateRequest {
  name?: string | null
  description?: string | null
  config: any
}

// Plugin Store types
export interface PluginStoreSource {
  id: string
  name: string
  url: string
  cache_file?: string | null
  updated_at: number
  is_current: boolean
  created_at: number
}

export interface PluginStoreItem {
  id: string
  name: string
  version: string
  author: string
  description: string
  category?: string
  category_name?: string | null
  category_locales?: Record<string, Record<string, string>>
  repo?: string | null
  commit_sha?: string | null
  release_tag?: string | null
  icon?: string | null
  icon_dark?: string | null
  downloads?: number
  tags?: string[]
  core_version?: string | null
  installed?: boolean
  stars?: number
  updated_at?: string | number | null
}

export interface PluginUpdateCheckItem {
  plugin_id: string
  current_version: string
  latest_version: string | null
  commit_sha?: string | null
  has_update: boolean
  error: string | null
}

// Configuration types — mirrors the shape returned by webui/routes/config.py
export interface ConfigurationProvider {
  id: string
  name: string
}

export interface ConfigurationData {
  configuration: Record<string, any>
  providers: ConfigurationProvider[]
  provider_models: Record<string, Record<string, any>>
}

// Session types — mirrors webui/routes/sessions.py
export interface SessionCapabilities {
  image_recognition: { enabled: boolean; mode: 'vlm_description' | 'native'; desc_prompt: string }
  stt: { enabled: boolean }
  tts: { enabled: boolean }
  image_generation: { enabled: boolean }
  video_generation: { enabled: boolean }
  forward_parsing: { enabled: boolean }
}

export interface SessionItem {
  kind: 'im' | 'subagent'
  parent_id: string | null
  internal_id?: string | null
  created_at?: number | null
  updated_at?: number | null
  history_count?: number
  id: string
  adapter_name: string
  session_type: string
  peer_id: string
  title?: string
  description?: string
  capabilities?: SessionCapabilities | null
  llm_model?: string | null
  message_count: number
}

export interface SessionDetail extends SessionItem {
  messages: any[]
}

// Log types
export interface LogEntry {
  timestamp: string
  level: string
  message: string
  logger?: string
  color?: string
}

export interface LogConfig {
  maxQueueSize: number
}

// Schema field types for dynamic form rendering
export interface SchemaField {
  type: string
  title?: string
  description?: string
  default?: any
  minimum?: number
  maximum?: number
  enum?: any[]
  items?: SchemaField
  properties?: Record<string, SchemaField>
  required?: string[]
}

// Release types
export interface ReleaseItem {
  tag_name: string
  name: string | null
  body: string | null
  html_url: string | null
  published_at: string | null
  prerelease: boolean
  draft: boolean
}

export interface UpdateNotice {
  previous_version: string
  current_version: string
  updated_at: string
}

export interface ReleasesResponse {
  update_tags: string[]
  current_version: string
  releases: ReleaseItem[]
}

export interface UpdateStageProgress {
  status: string
  percent: number
}

export interface ReleaseUpdateProgress {
  id: string
  target_version: string
  status: 'running' | 'restarting' | 'failed'
  stage: string
  message: string
  overall_percent: number
  stages: Record<string, UpdateStageProgress>
}

// Scope types — mirrors webui/routes/scope.py
export type ScopeEntry = { allow: string[] } | { deny: string[] }

export interface ScopeResponse {
  mcp_scopes: Record<string, ScopeEntry>
  skill_scopes: Record<string, ScopeEntry>
  subagent_scopes: Record<string, ScopeEntry>
  sessions: { id: string; adapter: string; type: string; peer_id: string; title: string }[]
  mcp_servers: { id: string; name: string; enabled: boolean }[]
  skills: { name: string; enabled: boolean }[]
  subagent_presets: { id: string; name: string; enabled: boolean }[]
}

// Persisted platform messages are independent of editable LLM memory.
export interface MessageElement {
  type: string
  text?: string
  pid?: string
  nickname?: string | null
  emoji_id?: string
  emoji_desc?: string | null
  message_id?: string
  message_content?: string | null
  chain?: MessageElement[]
  data?: unknown
  file?: string
  file_type?: string
  name?: string
  mime?: string
  size?: number
  caption?: string
  transcript?: string
  description?: string
  [key: string]: unknown
}

export interface MessageRecord {
  id: string
  session_id: string
  platform: string
  self_id: string | null
  platform_message_id: string | null
  direction: string
  sender_id: string | null
  sender_name: string | null
  timestamp: number
  created_at: number
  chain: MessageElement[]
  status: string
  is_notice: boolean
  is_mentioned: boolean | null
  error_type: string | null
  llm_message_id: string | null
  schema_version: number
}

export interface MessagePage {
  messages: MessageRecord[]
  next_cursor: string | null
}
