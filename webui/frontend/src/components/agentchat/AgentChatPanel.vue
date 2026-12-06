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
        <section v-if="detailsOpen" id="agent-details" class="rounded-xl border border-divider p-4">
          <h3 class="text-sm font-semibold text-theme-strong">{{ t('agent_chat.details') }}</h3>
          <dl class="mt-4 grid gap-4 text-sm sm:grid-cols-2">
            <div><dt class="text-theme-subtle">{{ t('agent_chat.preset') }}</dt><dd class="mt-1 text-theme-body">{{ loadingPresets ? t('agent_chat.loading_presets') : preset?.name || t('agent_chat.unavailable_preset') }}</dd></div>
            <div><dt class="text-theme-subtle">{{ t('agent_chat.model') }}</dt><dd class="mt-1 break-all text-theme-body">{{ preset?.model || t('agent_chat.default_model') }}</dd></div>
            <div><dt class="text-theme-subtle">{{ t('agent_chat.tools') }}</dt><dd class="mt-1 text-theme-body">{{ preset ? t(`agent_chat.tools_${preset.tool_mode}`) : t('agent_chat.tools_pending') }}</dd></div>
            <div><dt class="text-theme-subtle">{{ t('agent_chat.max_steps') }}</dt><dd class="mt-1 text-theme-body">{{ preset ? (preset.max_steps === -1 ? t('agent_chat.unlimited') : preset.max_steps) : t('agent_chat.default_value') }}</dd></div>
          </dl>
          <p v-if="preset?.description" class="mt-4 whitespace-pre-wrap text-sm text-theme-subtle">{{ preset.description }}</p>
          <p class="mt-4 text-xs leading-5 text-theme-faint">{{ t('agent_chat.preset_hint') }}</p>
          <p v-if="loadingPresets" class="mt-2 text-sm text-theme-subtle">{{ t('agent_chat.loading_presets') }}</p>
          <p v-else-if="presetError" role="alert" class="mt-2 text-sm text-status-danger">{{ t('agent_chat.preset_error') }} <button type="button" class="underline" @click="$emit('retry-presets')">{{ t('common.refresh') }}</button></p>
        </section>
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
          <div v-if="message.role === 'user'" class="chat-bubble chat-bubble--accent max-w-[85%] whitespace-pre-wrap break-words rounded-lg px-4 py-3 text-sm leading-6"><span v-if="message.source === 'agent'" class="mb-1 block text-xs opacity-70">{{ t('agent_chat.from_agent') }}</span>{{ message.text }}</div>
          <div v-else class="min-w-0 w-full py-2 text-theme-body" :aria-busy="message.status === 'streaming'">
            <details v-if="message.reasoning" class="mb-4 text-sm text-theme-subtle">
              <summary class="cursor-pointer">{{ t('agent_chat.reasoning') }}</summary>
              <p class="mt-3 whitespace-pre-wrap break-words leading-6">{{ message.reasoning }}</p>
            </details>
            <div class="markdown-body break-words text-sm leading-7" v-html="renderMessageMarkdown(message.text)"></div>
            <span v-if="message.status === 'streaming'" class="mt-2 inline-block h-4 w-1.5 animate-pulse rounded-sm bg-current" role="status" :aria-label="t('agent_chat.responding')"></span>
            <p v-if="message.status === 'error'" role="alert" class="mt-3 text-sm text-status-danger">{{ t('agent_chat.response_error') }}</p>
            <p v-else-if="message.status === 'stopped'" class="mt-3 text-xs text-theme-subtle">{{ t('agent_chat.stopped') }}</p>
          </div>
        </article>
      </div>
    </div>
    <form class="relative mx-auto mt-auto w-full max-w-[1280px] shrink-0 px-7 pb-5 pt-3" @submit.prevent="send">
      <div class="ui-textarea composer-input rounded-3xl px-3 pb-3 pt-4">
        <UiTextarea ref="composerTextarea" v-model="conversation.draft" :aria-label="t('webchat.input')" :placeholder="t('webchat.input')" rows="2" maxlength="16000" class="composer-textarea block w-full resize-none overflow-y-hidden px-2 py-0 leading-6" @keydown="onComposerKey" />
        <div class="mt-3 flex items-center justify-between gap-3">
          <button type="button" :aria-label="t('webchat.settings')" :title="t('webchat.settings')" :aria-expanded="detailsOpen" aria-controls="agent-details" class="composer-settings flex h-8 w-8 items-center justify-center rounded-full text-theme-subtle transition-colors" @click="detailsOpen = !detailsOpen"><Setting class="h-5 w-5" aria-hidden="true" /></button>
          <button v-if="store.isRunning" type="button" :aria-label="t('agent_chat.stop')" :title="t('agent_chat.stop')" class="composer-send flex h-8 w-8 items-center justify-center rounded-full" :disabled="conversation.status === 'stopping'" @click="store.interrupt(conversation.id)"><VideoPause class="h-5 w-5" aria-hidden="true" /></button>
          <button type="submit" :disabled="store.busy || !store.connected || !conversation.draft.trim()" :aria-label="t('webchat.send')" :title="t('webchat.send')" class="composer-send flex h-8 w-8 items-center justify-center rounded-full transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-40"><Top class="h-5 w-5" aria-hidden="true" /></button>
        </div>
      </div>
    </form>
  </section>
</template>

<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { Delete, InfoFilled, Setting, Top, VideoPause } from '@element-plus/icons-vue'
import type { SubagentPreset } from '@/api/subagents'
import { useAgentChatStore } from '@/stores/agentChat'
import UiTextarea from '@/components/ui/UiTextarea.vue'
import { IconRobot } from '@/components/icons'
import { renderMessageMarkdown } from '@/utils/markdownMath'

const props = defineProps<{ presets: SubagentPreset[]; loadingPresets: boolean; presetError: boolean }>()
defineEmits<{ delete: []; 'retry-presets': [] }>()
const { t } = useI18n()
const store = useAgentChatStore()
const conversation = computed(() => store.active)
const preset = computed(() => props.presets.find(item => item.id === conversation.value?.presetId))
const detailsOpen = ref(false)
const messageList = ref<HTMLElement>()
const composerTextarea = ref<InstanceType<typeof UiTextarea>>()
const suggestions = ['research', 'plan', 'code'] as const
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
watch(() => conversation.value?.messages.map(message => [message.text, message.reasoning, message.status]), scrollToLatest, { deep: true, flush: 'post' })
onMounted(() => { resizeComposer(); void scrollToLatest() })
</script>

<style scoped>
.composer-input:focus-within { border-color: var(--color-accent); box-shadow: 0 0 0 2px var(--color-focus-ring); }
.composer-textarea.ui-textarea { border: 0; border-radius: 0; background: transparent; backdrop-filter: none; -webkit-backdrop-filter: none; box-shadow: none; outline: none; }
.composer-send { background-color: var(--color-accent); color: var(--color-text-on-accent); }
.composer-settings:hover { background-color: var(--color-hover); }
.composer-settings:focus-visible,
.composer-send:focus-visible { outline: 2px solid var(--color-focus-ring); outline-offset: 2px; }
@media (prefers-reduced-motion: reduce) { .animate-pulse { animation: none; } }
</style>
