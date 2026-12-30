<template>
  <section class="flex min-h-0 flex-1 flex-col overflow-hidden">
    <Teleport to="body">
      <Fireworks v-if="greetingStart" mode="greeting" :start="greetingStart" @finished="greetingStart = null" />
    </Teleport>
    <div class="flex shrink-0 items-center gap-3 border-b border-divider px-4 py-2 lg:hidden">
      <button type="button" class="flex items-center gap-2 rounded-lg border border-control px-3 py-2 text-sm text-theme-body" :aria-expanded="listOpen" aria-controls="chat-conversations" @click="listOpen = !listOpen">
        <Menu class="h-4 w-4" aria-hidden="true" />{{ t('agent_chat.conversations') }}
      </button>
      <span class="truncate text-sm text-theme-subtle">{{ store.active?.title || mainName || t('agent_chat.im_title') }}</span>
    </div>
    <p v-if="store.error" role="alert" class="px-4 py-2 text-sm text-status-danger">{{ t('agent_chat.connection_error') }} {{ store.error }}</p>
    <div class="flex min-h-0 flex-1">
      <aside id="chat-conversations" class="w-72 shrink-0 flex-col border-r border-divider bg-white/40 dark:bg-gray-900/30" :class="listOpen ? 'flex max-lg:w-full' : 'hidden lg:flex'" :aria-label="t('agent_chat.conversations')">
        <div class="flex items-center justify-between gap-2 px-4 py-4">
          <UiSearchInput v-model="search" class="flex-1 text-sm" :placeholder="t('agent_chat.search')" />
          <button type="button" class="flex self-stretch items-center justify-center rounded-lg px-2 text-theme-subtle hover:bg-gray-100 dark:hover:bg-gray-800" :aria-label="t('agent_chat.new')" @click="openCreate"><Plus class="h-4 w-4" aria-hidden="true" /></button>
        </div>
        <nav class="min-h-0 flex-1 space-y-1 overflow-y-auto px-2 pb-4">
          <button v-if="showMain" type="button" class="flex w-full items-center gap-3 rounded-2xl px-3 py-4 text-left transition-colors" :class="!store.active ? 'bg-status-info-soft' : 'hover:bg-gray-100 dark:hover:bg-gray-800'" :aria-current="!store.active ? 'true' : undefined" @click="select(null)">
            <ConversationAvatar :image="mainImage" />
            <span class="min-w-0 flex-1"><span class="block truncate text-base font-semibold text-theme-strong">{{ mainName || t('agent_chat.im_title') }}</span><span class="mt-1 block truncate text-sm text-theme-subtle">{{ t('agent_chat.im_hint') }}</span></span>
          </button>
          <p v-if="!query || filteredConversations.length" class="px-3 pb-1 pt-5 text-xs font-medium text-theme-subtle">{{ t('agent_chat.agents') }}</p>
          <p v-if="!showMain && !filteredConversations.length" role="status" class="px-3 py-2 text-xs leading-5 text-theme-faint">{{ t('agent_chat.no_matches') }}</p>
          <p v-if="!query && !store.conversations.length" class="px-3 py-2 text-xs leading-5 text-theme-faint">{{ t('agent_chat.no_conversations') }}</p>
          <button v-for="conversation in filteredConversations" :key="conversation.id" type="button" class="flex w-full items-center gap-3 rounded-2xl px-3 py-4 text-left transition-colors" :class="store.activeId === conversation.id ? 'bg-status-info-soft' : 'hover:bg-gray-100 dark:hover:bg-gray-800'" :aria-current="store.activeId === conversation.id ? 'true' : undefined" @click="select(conversation.id)">
            <ConversationAvatar />
            <span class="min-w-0 flex-1">
              <span class="relative flex items-center justify-between gap-2">
                <span class="truncate text-base font-semibold text-theme-strong">{{ conversation.title }}</span>
                <template v-if="isAgentConversationRunning(conversation.status)">
                  <span class="size-4 shrink-0 rounded-full border-2 border-current border-b-[color:var(--color-border-divider)] text-theme-subtle motion-safe:animate-spin" aria-hidden="true"></span>
                  <span class="sr-only">{{ t(`agent_chat.status_${conversation.status}`) }}</span>
                </template>
              </span>
              <span class="mt-1 block truncate text-sm text-theme-subtle">{{ conversation.draft || conversation.messages.at(-1)?.text || conversation.result || t('agent_chat.start_chat') }}</span>
            </span>
          </button>
        </nav>
        <button type="button" class="mx-3 mb-4 flex items-center justify-center gap-2 rounded-lg border border-control px-3 py-2.5 text-sm text-theme-body hover:bg-gray-50 dark:hover:bg-gray-800" @click="openCreate"><Plus class="h-4 w-4" aria-hidden="true" />{{ t('agent_chat.new') }}</button>
      </aside>
      <div class="min-w-0 flex-1 flex-col" :class="listOpen ? 'hidden lg:flex' : 'flex'">
        <AgentChatPanel v-if="store.active" :key="store.active.id" :presets="presets" :loading-presets="loadingPresets" :preset-error="presetError" @retry-presets="loadPresets" @delete="deleteModal?.open()" />
        <KeepAlive>
          <WebChatView v-if="!store.active" :show-celebration="showCelebration" @greeting="greetingStart = $event" />
        </KeepAlive>
      </div>
    </div>
    <Modal v-model="creating" :title="t('agent_chat.new')" content-class="max-w-lg">
      <form class="space-y-5 px-6 py-5" @submit.prevent="create">
        <p class="text-sm leading-6 text-theme-subtle">{{ t('agent_chat.create_hint') }}</p>
        <label class="block text-sm text-theme-body" for="agent-title">{{ t('agent_chat.title') }}</label>
        <UiInput id="agent-title" v-model="title" required maxlength="100" class="w-full rounded-lg px-3 py-2" :placeholder="t('agent_chat.title_placeholder')" />
        <span id="agent-preset-label" class="block text-sm text-theme-body">{{ t('agent_chat.preset') }}</span>
        <CustomSelect v-model="presetId" :options="presetOptions" :placeholder="t('agent_chat.select_preset')" :disabled="loadingPresets" aria-labelledby="agent-preset-label" />
        <p v-if="presetError" role="alert" class="text-sm text-status-danger">{{ t('agent_chat.preset_error') }} <button type="button" class="underline" @click="loadPresets">{{ t('common.refresh') }}</button></p>
        <div class="flex justify-end gap-3"><UiButton variant="secondary" @click="creating = false">{{ t('common.cancel') }}</UiButton><UiButton type="submit" :disabled="store.busy || !title.trim() || loadingPresets || !presetOptions.some(item => item.value === presetId)">{{ t('agent_chat.create') }}</UiButton></div>
      </form>
    </Modal>
    <ConfirmModal ref="deleteModal" :title="t('agent_chat.delete_title')" :message="t('agent_chat.delete_hint')" :cancel-text="t('common.cancel')" :confirm-text="t('common.delete')" @confirm="remove" />
  </section>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { Menu, Plus } from '@element-plus/icons-vue'
import { getActivePersona, getPersonaReferenceImage } from '@/api/persona'
import { getAgentPresets, type AgentChatPreset } from '@/api/agentChat'
import { isAgentConversationRunning, useAgentChatStore } from '@/stores/agentChat'
import AgentChatPanel from '@/components/agentchat/AgentChatPanel.vue'
import WebChatView from './WebChatView.vue'
import Fireworks from '@/components/seasonal/Fireworks.vue'
import { useSeasonalTouches } from '@/composables/useSeasonalTouches'
import Modal from '@/components/common/Modal.vue'
import ConfirmModal from '@/components/common/ConfirmModal.vue'
import UiSearchInput from '@/components/ui/UiSearchInput.vue'
import UiInput from '@/components/ui/UiInput.vue'
import UiButton from '@/components/ui/UiButton.vue'
import CustomSelect from '@/components/common/CustomSelect.vue'
import ConversationAvatar from '@/components/webchat/ConversationAvatar.vue'

const { t } = useI18n()
const store = useAgentChatStore()
const { showCelebration } = useSeasonalTouches()
const greetingStart = ref<number | null>(null)
watch(showCelebration, enabled => {
  if (!enabled) greetingStart.value = null
})
const listOpen = ref(false)
const creating = ref(false)
const title = ref('')
const presetId = ref('')
const presets = ref<AgentChatPreset[]>([])
const loadingPresets = ref(false)
const presetError = ref(false)
const deleteModal = ref<InstanceType<typeof ConfirmModal>>()
const mainName = ref('')
const search = ref('')
const query = computed(() => search.value.trim().toLowerCase())
const showMain = computed(() => (mainName.value || t('agent_chat.im_title')).toLowerCase().includes(query.value))
const filteredConversations = computed(() => query.value
  ? store.conversations.filter(conversation => conversation.title.toLowerCase().includes(query.value))
  : store.conversations)
const mainImage = ref('')
let disposed = false
const presetOptions = computed(() => presets.value.filter(item => item.enabled).map(item => ({ value: item.id, label: item.name })))

function select(id: string | null) { store.activeId = id; listOpen.value = false }
function openCreate() { title.value = ''; presetId.value = ''; creating.value = true }
async function create() {
  if (!title.value.trim() || loadingPresets.value || !presetOptions.value.some(item => item.value === presetId.value)) return
  if (!await store.create(title.value, presetId.value)) return
  search.value = ''
  creating.value = false
  listOpen.value = false
}
function remove() { if (store.activeId) void store.remove(store.activeId) }
async function loadPresets() {
  if (loadingPresets.value) return
  loadingPresets.value = true
  presetError.value = false
  try { presets.value = (await getAgentPresets()).data.presets }
  catch { presetError.value = true }
  finally { loadingPresets.value = false }
}
onMounted(loadPresets)
onMounted(store.connect)
watch(() => store.activeId, store.connect)
onMounted(async () => {
  try {
    const { data: persona } = await getActivePersona()
    if (disposed || !persona) return
    mainName.value = persona.name
    if (!persona.reference_image_path) return
    const { data } = await getPersonaReferenceImage(persona.id)
    if (!disposed) mainImage.value = URL.createObjectURL(data)
  } catch (error) {
    console.error('Failed to load WebChat persona avatar:', error)
  }
})
onBeforeUnmount(() => {
  store.disconnect()
  disposed = true
  if (mainImage.value) URL.revokeObjectURL(mainImage.value)
})
</script>
