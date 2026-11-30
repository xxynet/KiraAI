<template>
  <div>
    <!-- Header -->
    <div class="flex justify-between items-center mb-6">
      <h3 class="text-lg font-semibold text-theme-strong">
        {{ $t('pages.persona.title') }}
      </h3>
      <button
        class="bg-[var(--color-button-primary-bg)] text-[var(--color-button-primary-text)] px-4 py-2 rounded-lg hover:bg-[var(--color-button-primary-hover-bg)] transition-colors flex items-center"
        @click="openCreateDialog"
      >
        <IconPlus class="w-5 h-5 mr-2" />
        <span>{{ $t('persona.add') }}</span>
      </button>
    </div>

    <!-- Empty State -->
    <div v-if="personas.length === 0" class="flex justify-center items-center py-12">
      <div class="text-center">
        <IconUser class="w-16 h-16 text-theme-faint mx-auto mb-4" />
        <p class="text-theme-subtle">{{ $t('persona.no_personas') }}</p>
      </div>
    </div>

    <!-- Persona Cards -->
    <div v-else class="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-6">
      <div
        v-for="persona in personas"
        :key="persona.id"
        class="bg-white dark:bg-gray-900 rounded-lg shadow p-5 flex flex-col justify-between"
      >
        <div>
          <div class="flex items-start justify-between mb-3 min-w-0">
            <div class="flex items-center min-w-0">
              <h4 class="text-base font-semibold text-theme-high mr-2 truncate">{{ persona.name }}</h4>
              <span
                class="px-2 py-0.5 text-xs rounded-full bg-blue-100 text-blue-800 dark:bg-blue-900 dark:text-blue-200 flex-shrink-0"
              >
                {{ formatLabel(persona.format) }}
              </span>
            </div>
          </div>
          <p class="text-sm text-theme-supporting mb-4 line-clamp-3">
            {{ persona.content || $t('persona.no_content') }}
          </p>
        </div>
        <div class="flex justify-end space-x-3 mt-2">
          <button
            class="px-3 py-1.5 text-xs font-medium rounded-md border border-gray-300 text-theme-body hover:bg-gray-50 dark:border-gray-600 dark:hover:bg-gray-800 transition-colors"
            @click="openEditDialog(persona)"
          >
            {{ $t('persona.edit') }}
          </button>
          <button
            v-if="!persona.is_active"
            class="px-3 py-1.5 text-xs font-medium rounded-md border border-green-300 text-green-600 hover:bg-green-50 dark:border-green-600 dark:text-green-400 dark:hover:bg-green-900/30 transition-colors"
            @click="handleSetActive(persona.id)"
          >
            {{ $t('persona.set_active') }}
          </button>
          <span
            v-else
            class="px-3 py-1.5 text-xs font-medium rounded-md border border-green-300 bg-green-100 text-green-700 dark:border-green-600 dark:bg-green-900/30 dark:text-green-300"
          >
            {{ $t('persona.active') }}
          </span>
          <button
            v-if="!persona.is_active"
            class="px-3 py-1.5 text-xs font-medium rounded-md border border-red-300 text-red-600 hover:bg-red-50 dark:border-red-600 dark:text-red-400 dark:hover:bg-red-900/30 transition-colors"
            @click="handleDelete(persona.id)"
          >
            {{ $t('common.delete') }}
          </button>
        </div>
      </div>
    </div>

    <!-- Creation Mode Modal -->
    <Modal v-model="createModeVisible" content-class="max-w-2xl" content-style="width: 90%;">
      <div class="bg-white dark:bg-gray-900 rounded-lg shadow-xl w-full">
        <div class="flex justify-between items-center px-6 py-4 border-b border-gray-200 dark:border-gray-700">
          <h3 class="text-lg font-semibold text-theme-strong">{{ $t('persona.create_mode_title') }}</h3>
          <button class="text-theme-faint text-theme-faint-hover" @click="createModeVisible = false">
            <IconClose class="w-6 h-6" />
          </button>
        </div>
        <div class="grid grid-cols-1 sm:grid-cols-2 gap-4 p-6">
          <button
            class="text-left rounded-lg border border-blue-200 dark:border-blue-800 p-5 hover:border-blue-500 hover:bg-blue-50 dark:hover:bg-blue-950/30 transition-colors"
            @click="openGeneratorDialog"
          >
            <h4 class="font-semibold text-theme-high">{{ $t('persona.create_with_ai') }}</h4>
            <p class="mt-2 text-sm text-theme-supporting">{{ $t('persona.create_with_ai_hint') }}</p>
          </button>
          <button
            class="text-left rounded-lg border border-gray-200 dark:border-gray-700 p-5 hover:border-blue-500 hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors"
            @click="openManualCreateDialog"
          >
            <h4 class="font-semibold text-theme-high">{{ $t('persona.create_manually') }}</h4>
            <p class="mt-2 text-sm text-theme-supporting">{{ $t('persona.create_manually_hint') }}</p>
          </button>
        </div>
      </div>
    </Modal>

    <!-- AI Persona Interview Modal -->
    <Modal v-model="generatorVisible" content-class="max-w-2xl" content-style="width: 90%;">
      <div class="bg-white dark:bg-gray-900 rounded-lg shadow-xl w-full flex flex-col" style="max-height: 80vh;">
        <div class="flex justify-between items-center px-6 py-4 border-b border-gray-200 dark:border-gray-700">
          <h3 class="text-lg font-semibold text-theme-strong">{{ $t('persona.create_with_ai') }}</h3>
          <button class="text-theme-faint text-theme-faint-hover" :disabled="generating" @click="generatorVisible = false">
            <IconClose class="w-6 h-6" />
          </button>
        </div>
        <div ref="generatorConversationRef" class="p-6 flex-1 overflow-y-auto space-y-4">
          <div v-if="generatorMessages.length === 0 && generating" class="text-sm text-theme-subtle">
            {{ $t('persona.generating') }}
          </div>
          <div
            v-for="(message, index) in generatorMessages"
            :key="`${message.role}-${index}`"
            class="flex"
            :class="message.role === 'user' ? 'justify-end' : 'justify-start'"
          >
            <div
              class="chat-bubble max-w-[85%] rounded-lg px-4 py-3"
              :class="{ 'chat-bubble--accent': message.role === 'user' }"
            >
              <div class="whitespace-pre-wrap">{{ message.content.trim() }}</div>
              <div v-if="message.role === 'assistant' && message.options.length" class="mt-3 flex flex-wrap gap-2">
                <button
                  v-for="option in message.options"
                  :key="option"
                  class="chat-bubble-option rounded-md border px-3 py-1.5 text-sm disabled:opacity-50"
                  :disabled="generating || index !== generatorMessages.length - 1"
                  @click="handleGeneratorAnswer(option)"
                >
                  {{ option }}
                </button>
              </div>
            </div>
          </div>
          <div v-if="generatorMessages.length > 0 && generating" class="text-sm text-theme-subtle">
            {{ $t('persona.generating') }}
          </div>
        </div>
        <form class="px-6 py-4 border-t border-gray-200 dark:border-gray-700" @submit.prevent="handleGeneratorAnswer()">
          <label class="sr-only" for="persona-generator-answer">{{ $t('persona.generator_answer_label') }}</label>
          <UiTextarea
            id="persona-generator-answer"
            v-model="generatorAnswer"
            rows="3"
            class="w-full resize-y rounded-lg px-3 py-2 transition-colors"
            :placeholder="$t('persona.generator_answer_placeholder')"
            :disabled="generating"
          />
          <div class="mt-3 flex justify-between gap-3">
            <button
              type="button"
              class="px-4 py-2 text-sm text-blue-600 hover:text-blue-700 dark:text-blue-400 disabled:opacity-50"
              :disabled="generating || generatorMessages.length === 0"
              @click="handleGeneratorAnswer(t('persona.generator_generate_request'))"
            >
              {{ $t('persona.generator_generate_now') }}
            </button>
            <div class="flex gap-3">
              <button
                type="button"
                class="px-4 py-2 border border-gray-300 dark:border-gray-600 rounded-lg text-theme-body hover:bg-gray-50 dark:hover:bg-gray-700 transition-colors disabled:opacity-50"
                :disabled="generating"
                @click="generatorVisible = false"
              >
                {{ $t('persona.modal_cancel') }}
              </button>
              <button
                type="submit"
                class="px-4 py-2 bg-[var(--color-button-primary-bg)] dark:bg-[var(--color-button-primary-hover-bg)] text-[var(--color-button-primary-text)] rounded-lg hover:bg-[var(--color-button-primary-hover-bg)] dark:hover:bg-[var(--color-button-primary-bg)] transition-colors disabled:opacity-50"
                :disabled="generating || !generatorAnswer.trim()"
              >
                {{ $t('persona.generator_send') }}
              </button>
            </div>
          </div>
        </form>
      </div>
    </Modal>

    <!-- Create/Edit Modal -->
    <Modal :model-value="dialogVisible" @update:model-value="setDialogVisible" :persistent="saving" content-class="max-w-4xl" content-style="width: 90%;">
      <div class="bg-white dark:bg-gray-900 rounded-lg shadow-xl w-full flex flex-col modal-card" style="max-height: 90vh;">
        <div class="flex justify-between items-center px-6 py-4 border-b border-gray-200 dark:border-gray-700">
          <h3 class="text-lg font-semibold text-theme-strong">
            {{ editMode ? $t('persona.edit_title') : $t('persona.modal_title') }}
          </h3>
          <button class="text-theme-faint text-theme-faint-hover" :disabled="saving" @click="setDialogVisible(false)">
            <IconClose class="w-6 h-6" />
          </button>
        </div>
        <div class="px-6 py-4 flex-1 overflow-y-auto">
          <div
            class="mb-4 grid grid-cols-1 gap-x-5 gap-y-2 sm:grid-cols-[var(--reference-image-width)_minmax(10rem,1fr)]"
            :style="{ '--reference-image-width': `${referenceImageHeight * referenceImageAspectRatio}px` }"
          >
            <label class="text-sm font-medium text-theme-body sm:col-start-1 sm:row-start-1" for="persona-reference-image">
              {{ $t('persona.reference_image') }}
            </label>
            <div
              ref="referenceImageControl"
              class="group/reference-image relative h-40 w-[var(--reference-image-width)] sm:col-start-1 sm:row-start-2 sm:row-span-3 sm:h-auto sm:min-h-0 sm:w-full"
            >
              <button
                id="persona-reference-image"
                type="button"
                class="absolute inset-0 flex h-full w-full items-center justify-center overflow-hidden rounded-lg border border-dashed border-gray-300 bg-gray-50 transition-colors duration-300 hover:border-gray-400 hover:bg-gray-100 dark:border-gray-600 dark:bg-gray-800 dark:hover:!border-gray-500 dark:hover:bg-gray-700 disabled:opacity-50"
                :aria-label="t('persona.select_reference_image')"
                :disabled="saving || referenceImageLoading"
                @click="referenceImageInput?.click()"
              >
                <img v-if="referenceImagePreview" :src="referenceImagePreview" :alt="t('persona.reference_image')" class="absolute inset-0 h-full w-full object-contain" @load="handleReferenceImageLoad" />
                <span v-else class="px-3 text-sm text-theme-subtle">
                  {{ referenceImageLoading ? t('persona.reference_image_loading') : t('persona.select_reference_image') }}
                </span>
              </button>
              <button
                v-if="!referenceImageRemoved && (referenceImagePreview || referenceImageStored)"
                type="button"
                class="pointer-events-none absolute right-2 top-2 z-10 rounded-full bg-black/60 p-1 text-white opacity-0 transition-[opacity,background-color] duration-200 hover:bg-black/80 group-hover/reference-image:pointer-events-auto group-hover/reference-image:opacity-100 focus-visible:pointer-events-auto focus-visible:opacity-100 disabled:cursor-not-allowed"
                :aria-label="t('persona.remove_reference_image')"
                :title="t('persona.remove_reference_image')"
                :disabled="saving || referenceImageLoading"
                @click="handleRemoveReferenceImage"
              >
                <IconClose class="h-4 w-4" />
              </button>
            </div>
            <input
              ref="referenceImageInput"
              type="file"
              accept=".png,.jpg,.jpeg,.webp"
              class="hidden"
              :disabled="saving || referenceImageLoading"
              @change="handleReferenceImageChange"
            />
            <p class="text-xs text-theme-subtle sm:col-span-2 sm:col-start-1 sm:row-start-5">{{ $t('persona.reference_image_hint') }}</p>
            <label class="mt-3 text-sm font-medium text-theme-body sm:col-start-2 sm:row-start-1 sm:mt-0" for="persona-name">
              {{ $t('persona.modal_name_label') }}
            </label>
            <UiInput
              id="persona-name"
              v-model="form.name"
              type="text"
              class="w-full min-w-0 rounded-lg px-3 py-2 transition-colors sm:col-start-2 sm:row-start-2"
              :placeholder="$t('persona.name')"
              :disabled="saving"
            />
            <label class="pt-2 text-sm font-medium text-theme-body sm:col-start-2 sm:row-start-3">
              {{ $t('persona.format') }}
            </label>
            <CustomSelect
              v-model="form.format"
              :options="formatOptions"
              :placeholder="$t('persona.format')"
              :disabled="saving"
              class="min-w-0 sm:col-start-2 sm:row-start-4"
            />
          </div>
          <div class="mb-4">
            <div class="flex justify-between items-center mb-2">
              <label class="block text-sm font-medium text-theme-body">
                {{ $t('persona.modal_content_label') }}
              </label>
              <span class="text-xs text-theme-subtle tabular-nums">
                {{ t('persona.char_count', { count: charCount }) }}
              </span>
            </div>
            <MonacoEditor
              v-model="form.content"
              :language="monacoLanguage"
              height="50vh"
            />
          </div>
          <CollapsibleSection
            class="mb-4"
            :title="$t('persona.modal_chat_rules_label')"
            :description="$t('persona.chat_rules_description')"
            v-model:collapsed="chatRulesCollapsed"
          >
            <div class="flex flex-col gap-4">
              <div v-for="field in chatRuleFields" :key="field.key">
                <div class="flex justify-between items-center mb-2">
                  <label class="block text-sm font-medium text-theme-body">
                    {{ $t(field.label) }}
                  </label>
                  <span class="text-xs text-theme-subtle tabular-nums">
                    {{ t('persona.char_count', { count: [...form[field.key]].length }) }}
                  </span>
                </div>
                <MonacoEditor
                  v-model="form[field.key]"
                  :language="monacoLanguage"
                  height="25vh"
                />
              </div>
            </div>
          </CollapsibleSection>
        </div>
        <div class="px-6 py-4 border-t border-gray-200 dark:border-gray-700 flex justify-end space-x-3">
          <button
            class="px-4 py-2 border border-gray-300 dark:border-gray-600 rounded-lg text-theme-body hover:bg-gray-50 dark:hover:bg-gray-700 transition-colors"
            :disabled="saving" @click="setDialogVisible(false)"
          >
            {{ $t('persona.modal_cancel') }}
          </button>
          <button
            class="px-4 py-2 bg-[var(--color-button-primary-bg)] dark:bg-[var(--color-button-primary-hover-bg)] text-[var(--color-button-primary-text)] rounded-lg hover:bg-[var(--color-button-primary-hover-bg)] dark:hover:bg-[var(--color-button-primary-bg)] transition-colors disabled:opacity-50"
            :disabled="saving"
            @click="handleSave"
          >
            {{ $t('persona.modal_save') }}
          </button>
        </div>
      </div>
    </Modal>

    <ConfirmModal
      ref="confirmModalRef"
      :title="confirmTitle"
      :message="confirmMessage"
      :cancel-text="t('persona.modal_cancel')"
      :confirm-text="t('common.delete')"
      @confirm="onConfirmDelete"
    />

    <ConfirmModal
      ref="switchConfirmModalRef"
      variant="info"
      :title="t('persona.set_active_confirm_title')"
      :message="t('persona.set_active_confirm_message')"
      :cancel-text="t('persona.modal_cancel')"
      :confirm-text="t('persona.set_active')"
      @confirm="onConfirmSwitch"
    />
  </div>
</template>

<script setup lang="ts">
import { ref, computed, nextTick, onMounted, onUnmounted, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { notify } from '@/composables/useNotification'
import {
  getPersonas, createPersona, streamPersonaGenerator, updatePersona, deletePersona, setActivePersona,
  getPersonaReferenceImage, uploadPersonaReferenceImage, removePersonaReferenceImage,
} from '@/api/persona'
import type { PersonaGeneratorMessage, PersonaGeneratorStreamEvent } from '@/api/persona'
import MonacoEditor from '@/components/common/MonacoEditor.vue'
import CollapsibleSection from '@/components/common/CollapsibleSection.vue'
import CustomSelect from '@/components/common/CustomSelect.vue'
import ConfirmModal from '@/components/common/ConfirmModal.vue'
import Modal from '@/components/common/Modal.vue'
import UiInput from '@/components/ui/UiInput.vue'
import UiTextarea from '@/components/ui/UiTextarea.vue'
import { IconPlus, IconUser, IconClose } from '@/components/icons'
import type { PersonaResponse } from '@/types'

const { t } = useI18n()

const confirmModalRef = ref<InstanceType<typeof ConfirmModal>>()
const switchConfirmModalRef = ref<InstanceType<typeof ConfirmModal>>()

const personas = ref<PersonaResponse[]>([])
const createModeVisible = ref(false)
const generatorVisible = ref(false)
const dialogVisible = ref(false)
const editMode = ref(false)
const editId = ref<string | null>(null)
const saving = ref(false)
const referenceImageInput = ref<HTMLInputElement>()
const referenceImageControl = ref<HTMLDivElement>()
const referenceImageAspectRatio = ref(1)
const referenceImageHeight = ref(126)
let referenceImageResizeObserver: ResizeObserver | undefined
const referenceImageStored = ref(false)
const referenceImageRemoved = ref(false)
const referenceImageFile = ref<File | null>(null)
const referenceImagePreview = ref('')
const referenceImageLoading = ref(false)
let referenceImageRevision = 0

function setDialogVisible(visible: boolean) {
  if (!saving.value) dialogVisible.value = visible
}

function resetReferenceImage() {
  referenceImageRevision++
  referenceImageStored.value = false
  referenceImageRemoved.value = false
  referenceImageFile.value = null
  referenceImageAspectRatio.value = 1
  referenceImageLoading.value = false
  if (referenceImageInput.value) referenceImageInput.value.value = ''
  if (referenceImagePreview.value) URL.revokeObjectURL(referenceImagePreview.value)
  referenceImagePreview.value = ''
}

function handleReferenceImageLoad(event: Event) {
  const image = event.target as HTMLImageElement
  if (image.currentSrc === referenceImagePreview.value && image.naturalWidth && image.naturalHeight) {
    referenceImageAspectRatio.value = image.naturalWidth / image.naturalHeight
  }
}

function handleReferenceImageChange(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file) return
  if (!/\.(png|jpe?g|webp)$/i.test(file.name) || !file.type.startsWith('image/')) {
    notify(t('persona.reference_image_invalid'), 'warning')
    return
  }
  if (file.size === 0 || file.size > 10 * 1024 * 1024) {
    notify(t('persona.reference_image_size_limit'), 'warning')
    return
  }
  const stored = referenceImageStored.value
  resetReferenceImage()
  referenceImageStored.value = stored
  referenceImageFile.value = file
  referenceImagePreview.value = URL.createObjectURL(file)
}

function handleRemoveReferenceImage() {
  const stored = referenceImageStored.value
  resetReferenceImage()
  referenceImageStored.value = stored
  referenceImageRemoved.value = stored
}

async function loadReferenceImage(id: string) {
  const revision = referenceImageRevision
  referenceImageLoading.value = true
  try {
    const response = await getPersonaReferenceImage(id)
    if (revision !== referenceImageRevision || !dialogVisible.value) return
    referenceImageStored.value = true
    referenceImagePreview.value = URL.createObjectURL(response.data)
  } catch (error: any) {
    if (revision === referenceImageRevision && error?.response?.status !== 404) {
      notify(t('persona.reference_image_load_failed'), 'error')
    }
  } finally {
    if (revision === referenceImageRevision) referenceImageLoading.value = false
  }
}

watch(dialogVisible, (visible) => {
  if (!visible) resetReferenceImage()
})
onUnmounted(() => {
  referenceImageResizeObserver?.disconnect()
  resetReferenceImage()
})
const generating = ref(false)
const generatorAnswer = ref('')
const generatorConversationRef = ref<HTMLElement>()
const generatorHistoryWasTrimmed = ref(false)
const generatorHistoryLimit = 50
type GeneratorMessage = PersonaGeneratorMessage & {
  options: string[]
  allowCustom: boolean
  isStreaming?: boolean
}
const generatorMessages = ref<GeneratorMessage[]>([])

const confirmTitle = ref('')
const confirmMessage = ref('')
let deleteTargetId: string | null = null
let switchTargetId: string | null = null

const formatOptions = computed(() => [
  { value: 'text', label: t('persona.format_text') },
  { value: 'markdown', label: t('persona.format_markdown') },
  { value: 'json', label: t('persona.format_json') },
  { value: 'yaml', label: t('persona.format_yaml') },
])

const form = ref({
  name: '',
  format: 'text',
  content: '',
  chat_rules: '',
  private_chat_rules: '',
  group_chat_rules: '',
})

const monacoLanguage = computed(() => {
  const map: Record<string, string> = {
    text: 'plaintext',
    markdown: 'markdown',
    json: 'json',
    yaml: 'yaml',
  }
  return map[form.value.format] || 'plaintext'
})

// Count Unicode code points so that emoji and other non-BMP characters
// count as one instead of two (UTF-16 surrogate pairs).
const charCount = computed(() => (form.value.content ? [...form.value.content].length : 0))
const chatRulesCollapsed = ref(false)
const chatRuleFields = [
  { key: 'chat_rules', label: 'persona.global_chat_rules' },
  { key: 'private_chat_rules', label: 'persona.private_chat_rules' },
  { key: 'group_chat_rules', label: 'persona.group_chat_rules' },
] as const

function formatLabel(fmt: string) {
  const map: Record<string, string> = {
    text: t('persona.format_text'),
    markdown: t('persona.format_markdown'),
    json: t('persona.format_json'),
    yaml: t('persona.format_yaml'),
  }
  return map[fmt] || fmt
}

async function loadPersonas() {
  try {
    const res = await getPersonas()
    const list = Array.isArray(res.data) ? res.data : []
    personas.value = list.sort((a, b) => (a.created_at || 0) - (b.created_at || 0))
  } catch (e) {
    notify(t('persona.load_failed'), 'error')
    console.error('Failed to load personas:', e)
  }
}

function openCreateDialog() {
  createModeVisible.value = true
}

function openManualCreateDialog() {
  resetReferenceImage()
  createModeVisible.value = false
  editMode.value = false
  editId.value = null
  form.value = { name: '', format: 'text', content: '', chat_rules: '', private_chat_rules: '', group_chat_rules: '' }
  dialogVisible.value = true
}

async function openGeneratorDialog() {
  createModeVisible.value = false
  generatorMessages.value = []
  generatorAnswer.value = ''
  generatorHistoryWasTrimmed.value = false
  generatorVisible.value = true
  await advanceGenerator()
}

async function handleGeneratorAnswer(answer = generatorAnswer.value) {
  const content = answer.trim()
  if (!content || generating.value) return
  generatorMessages.value.push({ role: 'user', content, options: [], allowCustom: false })
  scrollGeneratorConversationToBottom()
  generatorAnswer.value = ''
  await advanceGenerator()
}

async function advanceGenerator() {
  generating.value = true
  try {
    const messages = generatorMessages.value.map(({ role, content }) => ({ role, content }))
    const history = messages.slice(-generatorHistoryLimit)
    if (history.length < messages.length && !generatorHistoryWasTrimmed.value) {
      generatorHistoryWasTrimmed.value = true
      notify(t('persona.generator_history_trimmed', { count: generatorHistoryLimit }), 'warning')
    }
    await streamPersonaGenerator(
      history,
      handleGeneratorStreamEvent,
    )
  } catch (error: any) {
    notify(t('persona.generator_failed') + (error?.message ? ': ' + error.message : ''), 'error')
  } finally {
    generating.value = false
  }
}

function handleGeneratorStreamEvent(event: PersonaGeneratorStreamEvent) {
  if (event.type === 'text') {
    const lastMessage = generatorMessages.value[generatorMessages.value.length - 1]
    if (lastMessage?.role === 'assistant' && lastMessage.isStreaming) {
      lastMessage.content += event.content
    } else {
      generatorMessages.value.push({
        role: 'assistant', content: event.content, options: [], allowCustom: false, isStreaming: true,
      })
    }
    scrollGeneratorConversationToBottom()
    return
  }
  const lastMessage = generatorMessages.value[generatorMessages.value.length - 1]
  if (lastMessage?.isStreaming) lastMessage.isStreaming = false
  if (event.type === 'question') {
    generatorMessages.value.push({
      role: 'assistant',
      content: event.question,
      options: event.options,
      allowCustom: event.allow_custom,
    })
    scrollGeneratorConversationToBottom()
    return
  }
  if (event.type === 'proposal') {
    resetReferenceImage()
    editMode.value = false
    editId.value = null
    form.value = { name: event.name, format: event.format, content: event.content, chat_rules: event.chat_rules, private_chat_rules: '', group_chat_rules: '' }
    chatRulesCollapsed.value = false
    generatorVisible.value = false
    dialogVisible.value = true
    return
  }
  throw new Error(event.message || t('persona.generator_invalid_response'))
}

async function scrollGeneratorConversationToBottom() {
  await nextTick()
  const container = generatorConversationRef.value
  if (container) container.scrollTop = container.scrollHeight
}

function openEditDialog(persona: PersonaResponse) {
  resetReferenceImage()
  editMode.value = true
  editId.value = persona.id
  form.value = {
    name: persona.name,
    format: persona.format || 'text',
    content: persona.content || '',
    chat_rules: persona.chat_rules || '',
    private_chat_rules: persona.private_chat_rules || '',
    group_chat_rules: persona.group_chat_rules || '',
  }
  dialogVisible.value = true
  referenceImageStored.value = Boolean(persona.reference_image_path)
  loadReferenceImage(persona.id)
}

async function handleSave() {
  const trimmedName = form.value.name?.trim()
  if (!trimmedName) {
    notify(t('persona.form_incomplete'), 'warning')
    return
  }
  saving.value = true
  const payload = {
    name: trimmedName,
    format: form.value.format || 'text',
    content: form.value.content || '',
    chat_rules: form.value.chat_rules || '',
    private_chat_rules: form.value.private_chat_rules || '',
    group_chat_rules: form.value.group_chat_rules || '',
  }
  try {
    let id = editId.value
    if (editMode.value && id) {
      await updatePersona(id, payload)
    } else {
      const created = await createPersona(payload)
      id = created.data.id
      // Keep the created ID so retrying a failed upload cannot create a duplicate persona.
      editId.value = id
      editMode.value = true
    }
    if (referenceImageFile.value) {
      try {
        await uploadPersonaReferenceImage(id, referenceImageFile.value)
      } catch {
        notify(t('persona.reference_image_upload_failed'), 'error')
        await loadPersonas()
        return
      }
    } else if (referenceImageRemoved.value) {
      try {
        await removePersonaReferenceImage(id)
      } catch {
        notify(t('persona.reference_image_remove_failed'), 'error')
        await loadPersonas()
        return
      }
    }
    dialogVisible.value = false
    notify(t('persona.save_success'), 'success')
    await loadPersonas()
  } catch (error: any) {
    notify(t('persona.save_failed') + (error?.message ? ': ' + error.message : ''), 'error')
  } finally {
    saving.value = false
  }
}

function handleDelete(id: string) {
  deleteTargetId = id
  confirmTitle.value = t('persona.delete_confirm_title')
  confirmMessage.value = t('persona.delete_confirm_message')
  confirmModalRef.value?.open()
}

async function onConfirmDelete() {
  if (!deleteTargetId) return
  const id = deleteTargetId
  deleteTargetId = null
  try {
    await deletePersona(id)
    notify(t('persona.delete_success'), 'success')
    await loadPersonas()
  } catch (error: any) {
    notify(t('persona.delete_failed') + (error?.message ? ': ' + error.message : ''), 'error')
  }
}

async function handleSetActive(personaId: string) {
  switchTargetId = personaId
  switchConfirmModalRef.value?.open()
}

async function onConfirmSwitch() {
  if (!switchTargetId) return
  const id = switchTargetId
  switchTargetId = null
  try {
    await setActivePersona(id)
    notify(t('persona.set_active_success'), 'success')
    await loadPersonas()
  } catch (error: any) {
    notify(t('persona.set_active_failed') + (error?.message ? ': ' + error.message : ''), 'error')
  }
}

onMounted(() => {
  referenceImageResizeObserver = new ResizeObserver(([entry]) => {
    const height = entry?.borderBoxSize[0]?.blockSize
    if (height && height > 0) referenceImageHeight.value = height
  })
  if (referenceImageControl.value) referenceImageResizeObserver.observe(referenceImageControl.value)
  loadPersonas()
})
</script>
