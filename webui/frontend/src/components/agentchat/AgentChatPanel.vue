<template>
  <section v-if="conversation" class="flex min-h-0 flex-1 flex-col">
    <header class="flex shrink-0 items-center justify-between gap-3 border-b border-divider px-5 py-4">
      <div class="min-w-0"><h2 class="truncate text-lg font-semibold text-theme-strong">{{ conversation.title }}</h2><p class="mt-1 text-xs text-theme-subtle">{{ t(`agent_chat.status_${conversation.status}`) }}</p></div>
      <div class="flex shrink-0 gap-2">
        <button type="button" class="rounded-lg border border-control p-2 text-theme-subtle" :aria-label="t('agent_chat.details')" :aria-expanded="detailsOpen" aria-controls="agent-details" @click="detailsOpen = !detailsOpen"><InfoFilled class="h-4 w-4" aria-hidden="true" /></button>
        <button type="button" class="rounded-lg border border-control p-2 text-theme-subtle" :aria-label="t('agent_chat.delete_title')" @click="$emit('delete')"><Delete class="h-4 w-4" aria-hidden="true" /></button>
      </div>
    </header>
    <div ref="messageList" @scroll="onScroll" class="min-h-0 flex-1 overflow-y-auto px-4 py-5 sm:px-6">
      <div class="mx-auto max-w-[1280px] space-y-6">
        <p v-if="store.storageError" role="alert" class="text-sm text-status-danger">{{ t('agent_chat.storage_error') }}</p>
        <p v-if="conversation.error" role="alert" class="whitespace-pre-wrap text-sm text-status-danger">{{ conversation.error }}</p>
        <div v-if="!conversation.messages.length" class="py-8 sm:py-12">
          <IconRobot class="h-9 w-9 text-theme-faint" />
          <h3 class="mt-5 text-xl font-semibold text-theme-strong">{{ t('agent_chat.empty_title') }}</h3>
          <p class="mt-3 max-w-xl text-sm leading-7 text-theme-subtle">{{ t('agent_chat.empty_hint') }}</p>
          <div class="mt-6 flex flex-wrap gap-2">
            <button v-for="suggestion in suggestions" :key="suggestion" type="button" class="rounded-lg border border-control px-3 py-2 text-left text-sm text-theme-body hover:bg-gray-50 dark:hover:bg-gray-800" @click="conversation.draft = t(`agent_chat.prompt_${suggestion}`)">{{ t(`agent_chat.suggestion_${suggestion}`) }}</button>
          </div>
        </div>
        <article v-for="message in conversation.messages" :key="message.id" class="flex" :class="message.role === 'user' ? 'justify-end' : 'justify-start'">
          <div v-if="message.role === 'user'" class="chat-bubble chat-bubble--accent max-w-[85%] whitespace-pre-wrap break-words rounded-lg px-4 py-3 text-sm leading-6"><span v-if="message.source === 'agent'" class="mb-1 block text-xs opacity-70">{{ t('agent_chat.from_agent') }}</span><span>{{ message.text }}</span><div v-if="message.attachments?.length" class="mt-2 flex flex-wrap gap-2"><MessageMedia v-for="(attachment, index) in message.attachments" :key="index" :element="attachment" :message-id="message.id" :element-path="String(index)" :media-scope="`webchat/agents/${encodeURIComponent(conversation.id)}`" /></div></div>
          <div v-else class="min-w-0 w-full py-2 text-theme-body" :aria-busy="message.status === 'streaming'">
            <details v-if="message.reasoning?.trim()" :open="isThinkingBeforeOutput(message)" class="group mb-4 text-sm text-theme-subtle">
              <summary class="agent-details-summary inline-flex cursor-pointer list-none items-center gap-1 leading-7 text-theme-body">
                <span v-if="isThinkingBeforeOutput(message)" class="agent-thinking-label inline-block">{{ t('agent_chat.thinking') }}</span>
                <span v-else>{{ t('agent_chat.reasoning') }}</span>
                <ArrowRight class="h-3.5 w-3.5 shrink-0 text-theme-subtle group-open:rotate-90" aria-hidden="true" />
              </summary>
              <div
                v-follow-reasoning="isThinkingBeforeOutput(message)"
                class="mt-3 max-h-48 overflow-y-auto whitespace-pre-wrap break-words leading-6 [overflow-anchor:none] sm:max-h-64"
                role="region"
                :aria-label="t('agent_chat.reasoning')"
                tabindex="0"
                @scroll.passive="onReasoningScroll"
              >{{ message.reasoning }}</div>
            </details>
            <div class="markdown-body break-words text-sm leading-7" v-html="renderMessageMarkdown(message.text)"></div>
            <div v-if="message.tools?.length" class="mt-3 space-y-2">
              <details v-for="call in message.tools" :key="call.id" class="group rounded-xl border border-divider px-4 py-3 text-sm">
                <summary class="agent-details-summary flex cursor-pointer list-none items-center gap-1">
                  <span class="min-w-0 break-words">
                    <span class="font-medium">{{ call.name }}</span>
                    <span class="ml-3 text-xs text-theme-subtle" :role="call.status === 'running' ? 'status' : undefined">{{ t(`agent_chat.tool_${call.status}`) }}</span>
                  </span>
                  <ArrowRight class="h-3.5 w-3.5 shrink-0 text-theme-subtle group-open:rotate-90" aria-hidden="true" />
                </summary>
                <p class="mt-3 text-xs font-medium text-theme-subtle">{{ t('agent_chat.tool_arguments') }}</p>
                <pre class="mt-2 max-h-64 overflow-auto whitespace-pre-wrap break-words text-xs">{{ formatToolValue(call.arguments) }}</pre>
                <template v-if="call.result !== undefined">
                  <p class="mt-3 text-xs font-medium text-theme-subtle">{{ t('agent_chat.tool_result') }}</p>
                  <pre class="mt-2 max-h-96 overflow-auto whitespace-pre-wrap break-words text-xs">{{ formatToolValue(call.result) }}</pre>
                </template>
              </details>
            </div>
            <span v-if="message.status === 'streaming' && !isThinkingBeforeOutput(message)" class="mt-2 inline-block h-4 w-1.5 animate-pulse rounded-sm bg-current" role="status" :aria-label="t('agent_chat.responding')"></span>
            <p v-if="message.status === 'error'" role="alert" class="mt-3 text-sm text-status-danger">{{ t('agent_chat.response_error') }}</p>
            <p v-else-if="message.status === 'stopped'" class="mt-3 text-xs text-theme-subtle">{{ t('agent_chat.stopped') }}</p>
          </div>
        </article>
        <p v-if="showThinking" class="text-sm font-normal leading-7 text-theme-body" role="status">
          <span class="agent-thinking-label inline-block">{{ t('agent_chat.thinking') }}</span>
        </p>
      </div>
    </div>
    <form class="relative mx-auto mt-auto w-full max-w-[1280px] shrink-0 px-7 pb-5 pt-3" @submit.prevent="send">
      <div v-if="conversation.attachments.length" class="mb-3 flex max-h-32 flex-wrap gap-2 overflow-y-auto" :aria-label="t('webchat.attachments')">
        <div v-for="attachment in conversation.attachments" :key="attachment.id" class="chat-media flex max-w-full items-center gap-2 rounded-xl border p-2">
          <img v-if="attachment.preview" :src="attachment.preview" :alt="attachment.file.name" class="h-12 w-12 rounded object-cover" />
          <span class="max-w-48 truncate text-sm" :title="attachment.file.name">{{ attachment.file.name }}</span>
          <button type="button" :disabled="store.busy" :aria-label="t('webchat.remove_attachment', { name: attachment.file.name })" class="rounded-full p-1" @click="store.removeAttachment(attachment.id)"><Close class="h-4 w-4" /></button>
        </div>
      </div>
      <p v-if="attachmentError" role="alert" class="mb-2 text-sm text-status-danger">{{ attachmentError }}</p>
      <input ref="imageInput" type="file" multiple accept="image/*" class="hidden" @change="selectAttachments($event, 'image')" />
      <input ref="fileInput" type="file" multiple class="hidden" @change="selectAttachments($event, 'file')" />
      <section
        v-if="detailsOpen"
        id="agent-details"
        class="mx-2 -mb-4 max-h-[38dvh] overflow-y-auto rounded-t-2xl border border-divider bg-[var(--color-chat-surface)] px-4 pb-7 pt-3 text-sm sm:mx-3"
        aria-labelledby="agent-details-title"
      >
        <div class="flex items-center justify-between gap-3">
          <h3 id="agent-details-title" class="font-semibold text-theme-strong">{{ t('agent_chat.details') }}</h3>
          <button type="button" class="text-theme-subtle hover:underline" @click="detailsOpen = false">{{ t('common.close') }}</button>
        </div>
        <dl class="mt-2 grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-2 text-theme-body">
          <dt class="text-theme-subtle">{{ t('agent_chat.conversation_id') }}</dt>
          <dd class="break-all font-mono">{{ conversation.id }}</dd>
          <dt class="text-theme-subtle">{{ t('agent_chat.context_usage') }}</dt>
          <dd class="tabular-nums" :title="t('agent_chat.context_hint')">
            <div class="flex flex-wrap justify-between gap-x-2">
              <span>{{ contextUsage?.used?.toLocaleString() ?? '—' }} / {{ contextUsage?.limit?.toLocaleString() ?? '—' }} Tokens</span>
              <span>{{ contextPercent == null ? t('agent_chat.context_unknown') : t('agent_chat.context_percent', { percent: contextPercent }) }}</span>
            </div>
            <div v-if="contextPercent != null" class="mt-2 h-1.5 overflow-hidden rounded-full bg-[var(--color-hover)]" aria-hidden="true">
              <div class="h-full rounded-full bg-current" :style="{ width: Math.min(contextPercent, 100) + '%' }"></div>
            </div>
          </dd>
        </dl>
        <details class="mt-3 text-theme-subtle" @toggle="scrollToLatest">
          <summary class="cursor-pointer break-words">
            {{ t('agent_chat.model') }} ·
            <UiLoadingPlaceholder v-if="loadingPresets && conversation.presetId && !preset" :label="t('agent_chat.loading_presets')" class="inline-block h-4 w-24 align-middle" />
            <template v-else>{{ presetModelLabel }}</template>
          </summary>
          <dl class="mt-3 grid gap-2 text-sm sm:grid-cols-3">
            <div>
              <dt class="text-theme-subtle">{{ t('agent_chat.preset') }}</dt>
              <dd class="mt-1 text-theme-body">
                <UiLoadingPlaceholder v-if="loadingPresets && !preset" :label="t('agent_chat.loading_presets')" class="block h-5 w-24" />
                <template v-else>{{ preset?.name || t('agent_chat.unavailable_preset') }}</template>
              </dd>
            </div>
            <div><dt class="text-theme-subtle">{{ t('agent_chat.tools') }}</dt><dd class="mt-1 text-theme-body">{{ preset ? t(`agent_chat.tools_${preset.tool_mode}`) : t('agent_chat.tools_pending') }}</dd></div>
            <div><dt class="text-theme-subtle">{{ t('agent_chat.max_steps') }}</dt><dd class="mt-1 text-theme-body">{{ preset ? (preset.max_steps === -1 ? t('agent_chat.unlimited') : preset.max_steps) : t('agent_chat.default_value') }}</dd></div>
          </dl>
          <p v-if="preset?.description" class="mt-2 whitespace-pre-wrap text-sm text-theme-subtle">{{ preset.description }}</p>
          <p class="mt-2 text-xs leading-5 text-theme-faint">{{ t('agent_chat.preset_hint') }}</p>
          <p v-if="!loadingPresets && presetError" role="alert" class="mt-2 text-sm text-status-danger">{{ t('agent_chat.preset_error') }} <button type="button" class="underline" @click="$emit('retry-presets')">{{ t('common.refresh') }}</button></p>
        </details>
      </section>
      <div class="ui-textarea composer-input relative rounded-3xl px-3 pb-3 pt-4">
        <ComposerSnow :covered="detailsOpen || !!attachmentError || conversation.attachments.length > 0" />
        <UiTextarea ref="composerTextarea" v-model="conversation.draft" :aria-label="t('webchat.input')" :placeholder="t('webchat.input')" rows="2" maxlength="16000" class="composer-textarea block w-full resize-none overflow-y-hidden px-2 py-0 leading-6" @keydown="onComposerKey" @paste="pasteAttachments" />
        <div class="mt-3 flex items-center justify-between gap-3">
          <div class="flex items-center gap-2">
            <ComposerAttachmentMenu :disabled="store.busy" @select="chooseAttachment" />
            <button type="button" :aria-label="t('webchat.settings')" :title="t('webchat.settings')" :aria-expanded="detailsOpen" aria-controls="agent-details" class="composer-settings flex h-8 w-8 items-center justify-center rounded-full text-theme-subtle transition-colors" @click="detailsOpen = !detailsOpen"><Setting class="h-5 w-5" aria-hidden="true" /></button>
          </div>
          <button
            :type="store.isRunning ? 'button' : 'submit'"
            :aria-busy="store.isRunning ? conversation.status === 'stopping' : store.busy"
            :disabled="store.isRunning ? conversation.status === 'stopping' : store.busy || !store.connected || (!conversation.draft.trim() && !conversation.attachments.length)"
            :aria-label="composerActionLabel"
            :title="composerActionLabel"
            class="composer-send flex h-8 w-8 shrink-0 items-center justify-center rounded-full transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-40"
            @click="store.isRunning && store.interrupt(conversation.id)"
          >
            <svg v-if="store.isRunning" class="h-5 w-5" viewBox="0 0 20 20" fill="currentColor" aria-hidden="true">
              <rect x="4" y="4" width="12" height="12" rx="2" />
            </svg>
            <Top v-else class="h-5 w-5" aria-hidden="true" />
          </button>
        </div>
      </div>
    </form>
  </section>
</template>

<script setup lang="ts">
import UiLoadingPlaceholder from '@/components/ui/UiLoadingPlaceholder.vue'
import { computed, nextTick, onMounted, ref, watch, type DirectiveBinding } from 'vue'
import { useI18n } from 'vue-i18n'
import { ArrowRight, Close, Delete, InfoFilled, Setting, Top } from '@element-plus/icons-vue'
import type { AgentChatPreset } from '@/api/agentChat'
import { useAgentChatStore, type AgentChatMessage } from '@/stores/agentChat'
import MessageMedia from '@/components/sessions/MessageMedia.vue'
import ComposerSnow from '@/components/seasonal/ComposerSnow.vue'
import UiTextarea from '@/components/ui/UiTextarea.vue'
import ComposerAttachmentMenu from '@/components/webchat/ComposerAttachmentMenu.vue'
import { IconRobot } from '@/components/icons'
import { renderMessageMarkdown } from '@/utils/markdownMath'

const props = defineProps<{ presets: AgentChatPreset[]; loadingPresets: boolean; presetError: boolean }>()
defineEmits<{ delete: []; 'retry-presets': [] }>()
const { t } = useI18n()
const store = useAgentChatStore()
const conversation = computed(() => store.active)
const isWaitingForOutput = computed(() => conversation.value?.status === 'queued' || conversation.value?.status === 'running')

function hasReplyOutput(message: AgentChatMessage) {
  return Boolean(message.text.trim() || message.tools?.length)
}

function isThinkingBeforeOutput(message: AgentChatMessage) {
  return isWaitingForOutput.value && message.status === 'streaming' && !hasReplyOutput(message)
}

const showThinking = computed(() => {
  const current = conversation.value
  if (!current || !isWaitingForOutput.value) return false

  for (let index = current.messages.length - 1; index >= 0; index--) {
    const message = current.messages[index]!
    if (message.role === 'user') return true
    if (hasReplyOutput(message) || message.reasoning?.trim()) return false
  }
  return false
})
const composerActionLabel = computed(() => {
  if (store.isRunning) return t('agent_chat.stop')
  return t(store.busy ? 'webchat.sending' : 'webchat.send')
})
const preset = computed(() => props.presets.find(item => item.id === conversation.value?.presetId))
const presetModelLabel = computed(() => {
  if (preset.value) {
    return preset.value.model_name || t(preset.value.model ? 'agent_chat.unavailable_model' : 'agent_chat.default_model')
  }
  if (!conversation.value?.presetId) return t('agent_chat.default_model')
  return t('agent_chat.unavailable_model')
})
const contextUsage = computed(() => conversation.value?.contextUsage)
const contextPercent = computed(() => {
  const usage = contextUsage.value
  if (usage?.used == null || usage.limit == null || usage.limit <= 0) return null
  return Math.round(usage.used / usage.limit * 1000) / 10
})
const detailsOpen = ref(false)
watch(detailsOpen, scrollToLatest, { flush: 'post' })
const messageList = ref<HTMLElement>()
const composerTextarea = ref<InstanceType<typeof UiTextarea>>()
const imageInput = ref<HTMLInputElement>()
const fileInput = ref<HTMLInputElement>()
const attachmentError = ref('')
function chooseAttachment(kind: 'image' | 'file') {
  if (store.busy) return
  const picker = kind === 'image' ? imageInput.value : fileInput.value
  picker?.click()
}
function appendAttachments(files: File[], kind: 'image' | 'file') {
  const current = conversation.value?.attachments || []
  if (current.length + files.length > 10) { attachmentError.value = t('webchat.error_attachment_count', { count: 10 }); return }
  if ([...current.map(item => item.file), ...files].reduce((sum, file) => sum + file.size, 0) > 20 * 1024 * 1024) { attachmentError.value = t('webchat.error_attachments_too_large', { size: 20 }); return }
  if (kind === 'image' && files.some(file => !file.type.startsWith('image/'))) { attachmentError.value = t('webchat.error_invalid_image'); return }
  attachmentError.value = ''
  store.addAttachments(files, kind)
}
function selectAttachments(event: Event, kind: 'image' | 'file') {
  const input = event.target as HTMLInputElement
  appendAttachments(Array.from(input.files || []), kind)
  input.value = ''
}
function pasteAttachments(event: ClipboardEvent) {
  const files = Array.from(event.clipboardData?.items || []).filter(item => item.kind === 'file' && item.type.startsWith('image/')).map(item => item.getAsFile()).filter((file): file is File => file !== null)
  if (files.length) { event.preventDefault(); appendAttachments(files, 'image') }
}
function formatToolValue(value: unknown): string {
  if (typeof value !== 'string') return JSON.stringify(value, null, 2)
  try { return JSON.stringify(JSON.parse(value), null, 2) } catch { return value }
}
const suggestions = ['research', 'plan', 'code'] as const
const pausedReasoningScroll = new WeakSet<HTMLElement>()
function onReasoningScroll(event: Event) {
  const panel = event.currentTarget as HTMLElement
  if (panel.scrollHeight - panel.scrollTop - panel.clientHeight > 8) pausedReasoningScroll.add(panel)
  else pausedReasoningScroll.delete(panel)
}
function followReasoning(el: HTMLElement, { value: thinking }: DirectiveBinding<boolean>) {
  if (thinking && !pausedReasoningScroll.has(el)) el.scrollTop = el.scrollHeight
}
const vFollowReasoning = { mounted: followReasoning, updated: followReasoning }

let followLatest = true
function onScroll() {
  const list = messageList.value
  if (list) followLatest = list.scrollHeight - list.scrollTop - list.clientHeight < 80
}
async function scrollToLatest() {
  await nextTick()
  if (followLatest && messageList.value) messageList.value.scrollTop = messageList.value.scrollHeight
}
function send() {
  if (!store.connected) return
  void store.sendMessage()
  followLatest = true
  void scrollToLatest()
}
function onComposerKey(event: KeyboardEvent) {
  if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
    event.preventDefault()
    send()
  }
}
function resizeComposer() {
  const textarea = composerTextarea.value?.$el as HTMLTextAreaElement | undefined
  if (!textarea) return
  const lineHeight = Number.parseFloat(getComputedStyle(textarea).lineHeight)
  textarea.style.height = '0px'
  const height = textarea.scrollHeight
  textarea.style.height = `${Math.min(lineHeight * 5, Math.max(lineHeight * 2, height))}px`
  textarea.style.overflowY = height > lineHeight * 5 ? 'auto' : 'hidden'
}
watch(() => conversation.value?.draft, resizeComposer, { flush: 'post' })
watch(() => conversation.value?.messages.map(message => [message.text, message.reasoning, message.status, message.tools, message.attachments]), scrollToLatest, { deep: true, flush: 'post' })
watch(showThinking, scrollToLatest, { flush: 'post' })
watch(() => conversation.value?.id, () => { detailsOpen.value = false; attachmentError.value = ''; followLatest = true; void scrollToLatest(); void nextTick(resizeComposer) })
onMounted(() => { resizeComposer(); void scrollToLatest() })
</script>

<style scoped>
.composer-input:focus-within { border-color: var(--color-accent); box-shadow: 0 0 0 2px var(--color-focus-ring); }
.composer-textarea.ui-textarea { border: 0; border-radius: 0; background: transparent; backdrop-filter: none; -webkit-backdrop-filter: none; box-shadow: none; outline: none; }
.composer-send { background-color: var(--color-accent); color: var(--color-text-on-accent); }
.composer-settings:hover { background-color: var(--color-hover); }
.composer-settings:focus-visible,
.composer-send:focus-visible { outline: 2px solid var(--color-focus-ring); outline-offset: 2px; }
.agent-details-summary::-webkit-details-marker { display: none; }
.markdown-body :deep(.md-code-head) { border-bottom: 0; }
@media (prefers-reduced-motion: no-preference) {
  .agent-thinking-label {
    background-image: linear-gradient(90deg, var(--color-text-body) 38%, var(--color-text-strong) 50%, var(--color-text-body) 62%);
    background-size: 250% 100%;
    background-clip: text;
    color: transparent;
    animation: agent-thinking-sweep 2s linear infinite;
  }
}
@keyframes agent-thinking-sweep {
  from { background-position: 100% 50%; }
  to { background-position: 0% 50%; }
}
@media (prefers-reduced-motion: reduce) { .animate-pulse { animation: none; } }
</style>
