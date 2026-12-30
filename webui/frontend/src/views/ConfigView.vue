<template>
  <div class="glass-card rounded-lg shadow p-6">
    <!-- Toolbar -->
    <div class="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4 mb-6">
      <div class="flex items-center space-x-3">
        <h3 class="text-lg font-semibold text-theme-strong">{{ $t('configuration.title') }}</h3>
        <Transition name="modified-badge">
          <span
            v-if="modifiedFields.size > 0"
            class="text-xs font-medium text-amber-600 dark:text-amber-400 bg-amber-50 dark:bg-amber-900/30 px-2 py-0.5 rounded-full"
          >
            {{ modifiedFields.size }} {{ $t('configuration.changes') }}
          </span>
        </Transition>
      </div>

      <div class="flex flex-col sm:flex-row items-stretch sm:items-center gap-2">
        <!-- Search -->
        <div class="relative">
          <UiInput
            ref="searchInputRef"
            v-model="searchTerm"
            :placeholder="$t('configuration.search_placeholder')"
            :aria-label="$t('configuration.search_aria_label')"
            class="w-full sm:w-56 rounded-lg pl-9 pr-3 py-2 text-sm transition-colors"
          />
          <IconSearch class="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-theme-faint" />
        </div>

        <!-- Actions -->
        <div class="flex items-center space-x-1">
          <button
            type="button"
            :disabled="undoStack.length === 0"
            :aria-label="$t('configuration.undo_aria')"
            :title="$t('configuration.undo_aria')"
            class="p-2 rounded-lg text-theme-subtle hover:bg-gray-100 dark:hover:bg-gray-800 transition-colors disabled:opacity-40 disabled:cursor-not-allowed"
            @click="undo"
          >
            <IconUndo class="w-4 h-4" />
          </button>
          <button
            type="button"
            :disabled="redoStack.length === 0"
            :aria-label="$t('configuration.redo_aria')"
            :title="$t('configuration.redo_aria')"
            class="p-2 rounded-lg text-theme-subtle hover:bg-gray-100 dark:hover:bg-gray-800 transition-colors disabled:opacity-40 disabled:cursor-not-allowed"
            @click="redo"
          >
            <IconRedo class="w-4 h-4" />
          </button>
          <button
            type="button"
            :aria-label="$t('configuration.reset_aria')"
            :title="$t('configuration.reset_aria')"
            class="p-2 rounded-lg text-theme-subtle hover:bg-gray-100 dark:hover:bg-gray-800 transition-colors"
            @click="loadConfig"
          >
            <IconRefresh class="w-4 h-4" />
          </button>
          <div class="w-px h-6 bg-gray-200 dark:bg-gray-700 mx-1" />
          <button
            type="button"
            :aria-label="$t('configuration.expand_all_aria')"
            :title="$t('configuration.expand_all_aria')"
            class="p-2 rounded-lg text-theme-subtle hover:bg-gray-100 dark:hover:bg-gray-800 transition-colors"
            @click="expandAll"
          >
            <IconExpand class="w-4 h-4" />
          </button>
          <button
            type="button"
            :aria-label="$t('configuration.collapse_all_aria')"
            :title="$t('configuration.collapse_all_aria')"
            class="p-2 rounded-lg text-theme-subtle hover:bg-gray-100 dark:hover:bg-gray-800 transition-colors"
            @click="collapseAll"
          >
            <IconCollapse class="w-4 h-4" />
          </button>
          <div class="w-px h-6 bg-gray-200 dark:bg-gray-700 mx-1" />
          <button
            type="button"
            :disabled="modifiedFields.size === 0 || saving"
            class="bg-[var(--color-button-primary-bg)] text-[var(--color-button-primary-text)] px-4 py-2 rounded-lg hover:bg-[var(--color-button-primary-hover-bg)] transition-colors flex items-center text-sm font-medium disabled:opacity-60 disabled:cursor-not-allowed"
            @click="handleSave"
          >
            <IconCheck class="w-4 h-4 mr-1.5" />
            {{ $t('configuration.save') }}
          </button>
        </div>
      </div>
    </div>

    <!-- Category Tabs -->
    <div class="mb-4 border-b border-divider">
      <nav class="flex space-x-0 -mb-px" role="tablist" :aria-label="$t('configuration.categories_aria', 'Configuration categories')">
        <button
          v-for="(tab, index) in visibleCategoryTabs"
          :key="tab.id"
          type="button"
          role="tab"
          :aria-selected="activeTab === tab.id"
          class="relative flex items-center space-x-2 px-4 py-2.5 text-sm font-medium transition-colors duration-150 whitespace-nowrap border-b-2 focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-500)]"
          :class="activeTab === tab.id
            ? 'text-action border-[var(--accent-600)] dark:border-[var(--accent-400)]'
            : 'text-theme-subtle text-theme-subtle-hover border-transparent hover:border-gray-300 dark:hover:border-gray-600'"
          @click="switchTab(tab.id)"
        >
          <component :is="tab.icon" class="w-4 h-4" />
          <span>{{ $t(tab.labelKey, tab.labelFallback) }}</span>
          <span
            v-if="tabHasModified(tab)"
            class="inline-block w-1.5 h-1.5 bg-amber-500 rounded-full ml-1"
            aria-hidden="true"
          ></span>
        </button>
      </nav>
    </div>

    <!-- Groups -->
    <div
      v-for="group in currentTabGroups"
      :key="group.id"
      class="mb-4"
    >
      <!-- Group Header -->
      <div
        class="config-group-header flex items-center justify-between px-4 py-3 cursor-pointer rounded-t-lg select-none transition-colors duration-150 bg-gray-50 dark:bg-gray-800 hover:bg-gray-100 dark:hover:bg-gray-700 active:bg-gray-200 dark:active:bg-gray-600 border border-divider"
        :class="{ 'rounded-b-lg': collapsedGroups.has(group.id) }"
        role="button"
        tabindex="0"
        :aria-expanded="!collapsedGroups.has(group.id)"
        @click="toggleGroup(group.id)"
        @keydown.enter.prevent="toggleGroup(group.id)"
        @keydown.space.prevent="toggleGroup(group.id)"
      >
        <div class="flex items-center space-x-3 min-w-0">
          <component :is="group.icon" class="w-5 h-5 text-theme-subtle shrink-0" />
          <div class="min-w-0">
            <h4 class="text-sm font-semibold text-theme-strong flex items-center">
              <span v-html="highlightSearch($t(group.labelKey, group.labelFallback))" />
              <Transition name="modified-badge">
                <span
                  v-if="groupHasModified(group)"
                  class="inline-block w-2 h-2 bg-amber-500 rounded-full ml-2"
                  aria-hidden="true"
                ></span>
              </Transition>
            </h4>
            <p class="text-xs text-theme-subtle truncate" v-html="highlightSearch($t(group.descKey, group.descFallback))" />
          </div>
        </div>
        <IconChevronDown
          class="w-5 h-5 text-theme-faint transform transition-transform duration-200 shrink-0 ml-2"
          :class="{ 'rotate-180': !collapsedGroups.has(group.id) }"
        />
      </div>

      <!-- Horizontal layout (model selects) -->
      <div
        v-if="group.layout === 'horizontal'"
        class="config-group-body border border-t-0 border-divider rounded-b-lg bg-white dark:bg-gray-900 overflow-hidden transition-all duration-200"
        :class="{ 'max-h-0 opacity-0 py-0 border-0': collapsedGroups.has(group.id), 'max-h-[2000px] opacity-100': !collapsedGroups.has(group.id) }"
      >
        <UiLoadingPlaceholder v-if="loading" :label="t('configuration.loading')" class="block p-4">
          <span class="flex flex-col gap-3 py-3 motion-safe:animate-pulse md:flex-row md:items-center md:justify-between">
            <span class="h-4 w-28 rounded bg-gray-200 dark:bg-gray-700" />
            <span class="h-10 w-full rounded-lg bg-gray-200 dark:bg-gray-700 md:w-64" />
          </span>
        </UiLoadingPlaceholder>
        <p v-else-if="!modelOptionsLoaded" class="p-4 text-sm text-theme-subtle" role="alert">
          {{ t('configuration.models_load_failed') }}
        </p>
        <div v-else class="p-4 space-y-4">
          <div
            v-for="field in getVisibleFields(group)"
            :key="field.key"
            class="flex flex-col md:flex-row md:items-center md:justify-between gap-3 py-3 border-b border-divider-soft last:border-0"
            :class="{ 'config-field-modified': modifiedFields.has(field.key) }"
          >
            <div class="flex-shrink-0">
              <div class="text-sm font-medium text-theme-strong flex items-center">
                <span v-html="highlightSearch($t(field.labelKey, field.labelFallback))" />
                <Transition name="modified-badge">
                  <span v-if="modifiedFields.has(field.key)" class="ml-2 text-xs text-amber-500 font-normal">{{ $t('configuration.modified') }}</span>
                </Transition>
              </div>
              <div class="text-xs text-theme-subtle" v-html="highlightSearch($t(field.hintKey, field.hintFallback))" />
            </div>
            <OptionPicker
              class="min-w-0 max-w-full sm:max-w-sm"
              :title="t('configuration.select_model')"
              :model-value="getFieldValue(field.key) || ''"
              :options="getModelOptions(field)"
              @update:model-value="setFieldValue(field.key, $event || null)"
            />
            <p
              v-if="validationErrors[field.key]"
              class="w-full text-xs text-red-500 dark:text-red-400"
            >
              {{ validationErrors[field.key] }}
            </p>
          </div>
        </div>
      </div>

      <!-- Grid layout (regular fields) -->
      <div
        v-else
        class="config-group-body border border-t-0 border-divider rounded-b-lg bg-white dark:bg-gray-900 overflow-hidden transition-all duration-200"
        :class="{ 'max-h-0 opacity-0 py-0 border-0': collapsedGroups.has(group.id), 'max-h-[2000px] opacity-100': !collapsedGroups.has(group.id) }"
      >
        <div class="p-4 grid grid-cols-1 md:grid-cols-2 gap-4">
          <div
            v-for="field in getVisibleFields(group)"
            :key="field.key"
            class="config-field-wrapper"
            :class="{ 'config-field-modified': modifiedFields.has(field.key) }"
          >
            <label
              v-if="field.type !== 'info'"
              class="block text-sm font-medium mb-1"
              :class="validationErrors[field.key] ? 'text-status-danger' : 'text-theme-body'"
              :title="field.key"
            >
              <span v-html="highlightSearch($t(field.labelKey, field.labelFallback))" />
              <Transition name="modified-badge">
                <span v-if="modifiedFields.has(field.key)" class="ml-2 text-xs text-amber-500 font-normal">{{ $t('configuration.modified') }}</span>
              </Transition>
            </label>

            <!-- Integer -->
            <UiInput
              v-if="field.type === 'integer'"
              :model-value="getFieldValue(field.key)"
              type="number"
              step="1"
              :min="field.validation?.min"
              :max="field.validation?.max"
              :placeholder="$t(field.hintKey, field.hintFallback)"
              :invalid="Boolean(validationErrors[field.key])"
              class="w-full rounded-lg px-3 py-2 transition-colors duration-150"
              @update:model-value="value => setFieldValue(field.key, value === '' ? null : Number(value))"
              @blur="validateField(field.key)"
            />

            <TagInput
              v-else-if="field.type === 'list'"
              :model-value="getFieldValue(field.key)"
              :placeholder="$t(field.labelKey, field.labelFallback)"
              @update:model-value="setFieldValue(field.key, $event)"
            />

            <!-- Float -->
            <UiInput
              v-else-if="field.type === 'float'"
              :model-value="getFieldValue(field.key)"
              type="number"
              step="0.1"
              :min="field.validation?.min"
              :max="field.validation?.max"
              :placeholder="$t(field.hintKey, field.hintFallback)"
              :invalid="Boolean(validationErrors[field.key])"
              class="w-full rounded-lg px-3 py-2 transition-colors duration-150"
              @update:model-value="value => setFieldValue(field.key, value === '' ? null : Number(value))"
              @blur="validateField(field.key)"
            />

            <!-- Boolean / Switch -->
            <ToggleSwitch
              v-else-if="field.type === 'boolean'"
              size="md"
              :model-value="!!getFieldValue(field.key)"
              :aria-label="$t(field.labelKey, field.labelFallback)"
              @update:model-value="setFieldValue(field.key, $event)"
            />

            <!-- Select -->
            <CustomSelect
              v-else-if="field.type === 'select'"
              :modelValue="getFieldValue(field.key) || ''"
              :options="resolveSelectOptions(field)"
              :placeholder="$t(field.hintKey, field.hintFallback)"
              @update:modelValue="(v: string) => setFieldValue(field.key, v)"
            />

            <!-- Info -->
            <InfoCallout
              v-else-if="field.type === 'info'"
              :level="field.level"
              :label="field.labelKey || field.labelFallback ? $t(field.labelKey, field.labelFallback) : undefined"
              :hint="field.hintKey || field.hintFallback ? $t(field.hintKey, field.hintFallback) : undefined"
            />

            <!-- String -->
            <UiInput
              v-else
              :model-value="getFieldValue(field.key)"
              type="text"
              :placeholder="$t(field.hintKey, field.hintFallback)"
              :invalid="Boolean(validationErrors[field.key])"
              class="w-full rounded-lg px-3 py-2 transition-colors duration-150"
              @update:model-value="value => setFieldValue(field.key, value)"
              @blur="validateField(field.key)"
            />

            <p
              v-if="field.hintKey && !validationErrors[field.key] && field.type !== 'info'"
              class="text-xs mt-1 text-theme-subtle"
              v-html="highlightSearch($t(field.hintKey, field.hintFallback))"
            />
            <p
              v-if="validationErrors[field.key]"
              class="text-xs mt-1 text-red-500 dark:text-red-400"
            >
              {{ validationErrors[field.key] }}
            </p>
          </div>
        </div>
      </div>
    </div>

    <!-- No results for search -->
    <div
      v-if="searchTerm && currentTabGroups.length === 0"
      class="text-center py-12 text-theme-faint"
    >
      <IconSearch class="w-8 h-8 mx-auto mb-2 opacity-50" />
      <p class="text-sm">{{ $t('configuration.no_results', 'No matching settings found') }}</p>
    </div>

    <!-- Bottom keyboard hints -->
    <div class="mt-4 pt-3 border-t border-divider-soft">
      <p class="text-xs text-theme-faint text-center">
        <kbd class="kbd-hint">Ctrl+Z</kbd> {{ $t('configuration.shortcut_undo') }}
        <kbd class="kbd-hint">Ctrl+Shift+Z</kbd> {{ $t('configuration.shortcut_redo') }}
        <kbd class="kbd-hint">Ctrl+S</kbd> {{ $t('configuration.shortcut_save') }}
        <kbd class="kbd-hint">/</kbd> {{ $t('configuration.shortcut_search') }}
      </p>
    </div>

    <!-- Unsaved changes dialog (opened by onBeforeRouteLeave above) -->
    <UnsavedChangesModal
      v-model="unsavedDialogVisible"
      :title="$t('configuration.unsaved_title')"
      :message="$t('configuration.unsaved_message', { count: modifiedFields.size })"
      :save-text="$t('configuration.unsaved_save_and_leave')"
      :discard-text="$t('configuration.unsaved_discard')"
      :stay-text="$t('configuration.unsaved_stay')"
      :busy="saving"
      @save="saveThenLeave"
      @discard="discardAndLeave"
      @stay="stayOnConfigPage"
    />
  </div>
</template>

<script setup lang="ts">
import { isAxiosError } from 'axios'
import TagInput from '@/components/common/TagInput.vue'
import UiLoadingPlaceholder from '@/components/ui/UiLoadingPlaceholder.vue'
import { ref, computed, watch, onMounted, onUnmounted, nextTick, reactive, type Component } from 'vue'
import { useI18n } from 'vue-i18n'
import { onBeforeRouteLeave, onBeforeRouteUpdate, useRoute, type RouteLocationNormalized } from 'vue-router'
import { createLeaveGate, needsLeaveDecision } from '@/utils/leaveDecision'
import { notify } from '@/composables/useNotification'
import { getConfiguration, saveConfiguration } from '@/api/config'
import OptionPicker from '@/components/common/OptionPicker.vue'
import { modelPickerOptions, type PickerOption } from '@/components/common/pickerOptions'
import CustomSelect from '@/components/common/CustomSelect.vue'
import InfoCallout from '@/components/common/InfoCallout.vue'
import UnsavedChangesModal from '@/components/common/UnsavedChangesModal.vue'
import ToggleSwitch from '@/components/common/ToggleSwitch.vue'
import UiInput from '@/components/ui/UiInput.vue'
import {
  IconMonitor, IconKey, IconCog, IconRobot, IconImage, IconDatabase, IconFileText, IconFlask, IconGlobe, IconChat,
  IconSearch, IconUndo, IconRedo, IconRefresh, IconExpand, IconCollapse, IconCheck, IconChevronDown, IconClock,
} from '@/components/icons'

const { t, locale } = useI18n()
const route = useRoute()
const props = defineProps<{ initialTab?: string }>()

const searchTerm = ref('')
const saving = ref(false)
const loading = ref(true)
const modelOptionsLoaded = ref(false)
const searchInputRef = ref<InstanceType<typeof UiInput> | null>(null)
const activeTab = ref('life')

// Data
const originalData = ref<Record<string, any>>({})
const currentData = ref<Record<string, any>>({})
const providers = ref<Array<{ id: string; name: string }>>([])
const providerModels = ref<Record<string, Record<string, any>>>({})

// Undo/Redo
interface UndoEntry { key: string; oldValue: any; newValue: any }
const undoStack = ref<UndoEntry[]>([])
const redoStack = ref<UndoEntry[]>([])

// State
const collapsedGroups = reactive(new Set<string>())
const modifiedFields = reactive(new Set<string>())
const validationErrors = ref<Record<string, string>>({})

// Leaving this page with pending edits would silently drop them, so the route
// guards below ask first through the dialog.
const unsavedDialogVisible = ref(false)
const leaveGate = createLeaveGate()
/** Screens that must stay reachable, e.g. after the session expires. */
const AUTH_ROUTE_NAMES = ['Login', 'SetupToken'] as const

// Schema
interface ConfigField {
  key: string
  labelKey: string
  labelFallback: string
  hintKey: string
  hintFallback: string
  type: string
  visibleWhen?: string[]
  level?: string
  default?: any
  modelType?: string
  selectOptions?: { value: string; label: string; labelKey?: string }[]
  validation?: { min?: number; max?: number; required?: boolean; pattern?: RegExp; patternMessageKey?: string }
}

// Resolve select option labels, translating the ones that provide a labelKey
// and falling back to the literal label.
function resolveSelectOptions(field: ConfigField) {
  return (field.selectOptions || []).map(o => ({
    value: o.value,
    label: o.labelKey ? t(o.labelKey, o.label) : o.label,
  }))
}

interface ConfigGroup {
  id: string
  labelKey: string
  labelFallback: string
  descKey: string
  descFallback: string
  icon: Component
  layout?: 'grid' | 'horizontal'
  fields: ConfigField[]
}

const allGroups: ConfigGroup[] = [
  {
    id: 'chat',
    labelKey: 'configuration.groups.chat',
    labelFallback: 'Chat Settings',
    descKey: 'configuration.groups.chat_desc',
    descFallback: 'Core chat behavior parameters',
    icon: IconChat,
    fields: [
      { key: 'bot_config.bot.max_memory_length', labelKey: 'configuration.message.max_memory_length', labelFallback: 'Max Context Length', hintKey: 'configuration.hints.max_memory_length', hintFallback: 'Maximum number of messages retained in context window', type: 'integer', default: 50, validation: { min: 1, max: 9999, required: true } },
      { key: 'bot_config.bot.memory_overflow_discard_count', labelKey: 'configuration.message.memory_overflow_discard_count', labelFallback: 'Overflow Discard Count', hintKey: 'configuration.hints.memory_overflow_discard_count', hintFallback: 'How many oldest messages to discard each time the context limit is exceeded', type: 'integer', default: 1, validation: { min: 1, max: 9999, required: true } },
      { key: 'bot_config.bot.max_message_interval', labelKey: 'configuration.message.message_merge_interval', labelFallback: 'Message Merge Interval', hintKey: 'configuration.hints.message_merge_interval', hintFallback: 'Seconds to wait after receiving a message; new messages during this window are merged and processed together', type: 'float', default: 5, validation: { min: 0.1, max: 300, required: true } },
      { key: 'bot_config.bot.max_buffer_messages', labelKey: 'configuration.message.max_buffer_messages', labelFallback: 'Max Buffer Messages', hintKey: 'configuration.hints.max_buffer_messages', hintFallback: 'Maximum number of messages to buffer before processing', type: 'integer', default: 5, validation: { min: 1, max: 100, required: true } },
      { key: 'bot_config.bot.min_message_delay', labelKey: 'configuration.message.min_message_interval', labelFallback: 'Min Message Interval', hintKey: 'configuration.hints.min_message_interval', hintFallback: 'Minimum interval in seconds between messages', type: 'float', default: 1, validation: { min: 0, max: 60, required: true } },
      { key: 'bot_config.bot.max_message_delay', labelKey: 'configuration.message.max_message_interval', labelFallback: 'Max Message Interval', hintKey: 'configuration.hints.max_message_interval', hintFallback: 'Maximum interval in seconds between messages', type: 'float', default: 5, validation: { min: 0, max: 60, required: true } },
      { key: 'bot_config.bot.dynamic_prompt_position', labelKey: 'configuration.message.dynamic_prompt_position', labelFallback: 'Dynamic Content Position', hintKey: 'configuration.hints.dynamic_prompt_position', hintFallback: 'Where session list, chat environment and time info are placed. Moving them to the latest user message keeps the system prompt stable and improves prompt cache hit rate', type: 'select', default: 'latest_user', selectOptions: [
        { value: 'system', labelKey: 'configuration.message.dynamic_prompt_position_system', label: 'System Prompt' },
        { value: 'latest_user', labelKey: 'configuration.message.dynamic_prompt_position_latest_user', label: 'Latest User Message' },
      ]},
      { key: 'bot_config.bot.memory_prompt_position', labelKey: 'configuration.message.memory_prompt_position', labelFallback: 'Memory Injection Position', hintKey: 'configuration.hints.memory_prompt_position', hintFallback: 'Where core memory is placed. Moving it to the latest user message keeps the system prompt stable and improves prompt cache hit rate when memory changes', type: 'select', default: 'latest_user', selectOptions: [
        { value: 'system', labelKey: 'configuration.message.dynamic_prompt_position_system', label: 'System Prompt' },
        { value: 'latest_user', labelKey: 'configuration.message.dynamic_prompt_position_latest_user', label: 'Latest User Message' },
      ]},
      { key: 'chat_info', labelKey: 'configuration.message.chat_info', labelFallback: 'More Chat Settings', hintKey: 'configuration.hints.chat_info', hintFallback: 'More chat settings are available in the active message plugin config under Add-ons → Plugins', type: 'info' },
    ],
  },
  {
    id: 'capabilities',
    labelKey: 'configuration.groups.capabilities',
    labelFallback: 'Capabilities Settings',
    descKey: 'configuration.groups.capabilities_desc',
    descFallback: 'Enable or disable AI capabilities and customize their behavior',
    icon: IconFlask,
    fields: [
      { key: 'bot_config.capabilities.image_recognition.enabled', labelKey: 'configuration.message.image_recognition_enabled', labelFallback: 'Image Recognition', hintKey: 'configuration.hints.image_recognition_enabled', hintFallback: 'Automatically describe images and stickers in messages using VLM', type: 'boolean', default: true },
      { key: 'bot_config.capabilities.image_recognition.mode', labelKey: 'configuration.message.image_recognition_mode', labelFallback: 'Image Processing Mode', hintKey: 'configuration.hints.image_recognition_mode', hintFallback: 'Native sends images directly to the main LLM. VLM description converts them to text first.', type: 'select', default: 'vlm_description', selectOptions: [
        { value: 'vlm_description', labelKey: 'configuration.message.image_recognition_mode_vlm', label: 'VLM Description' },
        { value: 'native', labelKey: 'configuration.message.image_recognition_mode_native', label: 'Native Multimodal' },
      ]},
      { key: 'bot_config.capabilities.image_recognition.desc_prompt', labelKey: 'configuration.message.desc_prompt', labelFallback: 'Custom Description Prompt', hintKey: 'configuration.hints.desc_prompt', hintFallback: 'Custom prompt for image description. Leave empty to use the default prompt. Setting this will override the default', type: 'string', default: '' },
      { key: 'bot_config.capabilities.stt.enabled', labelKey: 'configuration.message.stt_enabled', labelFallback: 'Speech Recognition', hintKey: 'configuration.hints.stt_enabled', hintFallback: 'Transcribe incoming voice messages to text', type: 'boolean', default: true },
      { key: 'bot_config.capabilities.tts.enabled', labelKey: 'configuration.message.tts_enabled', labelFallback: 'Voice Synthesis', hintKey: 'configuration.hints.tts_enabled', hintFallback: 'Allow sending voice messages in reply', type: 'boolean', default: true },
      { key: 'bot_config.capabilities.image_generation.enabled', labelKey: 'configuration.message.image_generation_enabled', labelFallback: 'Image Generation', hintKey: 'configuration.hints.image_generation_enabled', hintFallback: 'Allow generating images via text-to-image and image-to-image', type: 'boolean', default: true },
      { key: 'bot_config.image_generation.mode', labelKey: 'configuration.message.image_generation_mode', labelFallback: 'Image Generation Method', hintKey: 'configuration.hints.image_generation_mode', hintFallback: 'Choose native tools or XML tags for image and selfie generation. Tools support background generation.', type: 'select', default: 'tool', selectOptions: [
        { value: 'tool', labelKey: 'configuration.message.image_generation_mode_tool', label: 'Tool' },
        { value: 'tag', labelKey: 'configuration.message.image_generation_mode_tag', label: 'XML Tag' },
      ]},
      { key: 'bot_config.capabilities.video_generation.enabled', labelKey: 'configuration.message.video_generation_enabled', labelFallback: 'Video Generation', hintKey: 'configuration.hints.video_generation_enabled', hintFallback: 'Allow generating videos via text-to-video', type: 'boolean', default: false },
      { key: 'bot_config.capabilities.forward_parsing.enabled', labelKey: 'configuration.message.forward_parsing_enabled', labelFallback: 'Forward Message Parsing', hintKey: 'configuration.hints.forward_parsing_enabled', hintFallback: 'Parse the content of forwarded messages. When disabled, only a placeholder is kept', type: 'boolean', default: true },
    ],
  },
  {
    id: 'agent',
    labelKey: 'configuration.groups.agent',
    labelFallback: 'Agent Settings',
    descKey: 'configuration.groups.agent_desc',
    descFallback: 'Agent and tool execution parameters',
    icon: IconCog,
    fields: [
      { key: 'bot_config.agent.max_tool_loop', labelKey: 'configuration.message.max_tool_loop', labelFallback: 'Max Agent Loop', hintKey: 'configuration.hints.max_tool_loop', hintFallback: 'Maximum number of agent loop iterations per response', type: 'integer', default: 5, validation: { min: 1, max: 100, required: true } },
      { key: 'bot_config.agent.max_tool_calls_per_turn', labelKey: 'configuration.message.max_tool_calls_per_turn', labelFallback: 'Max Tool Calls Per Turn', hintKey: 'configuration.hints.max_tool_calls_per_turn', hintFallback: 'Maximum number of tool calls allowed in a single turn', type: 'integer', default: 5, validation: { min: 1, max: 100, required: true } },
      { key: 'bot_config.agent.tool_call_timeout', labelKey: 'configuration.message.tool_call_timeout', labelFallback: 'Tool Call Timeout (s)', hintKey: 'configuration.hints.tool_call_timeout', hintFallback: 'Maximum seconds to wait for a single tool call to complete, 0 means no timeout', type: 'float', default: 60, validation: { min: 0, max: 600, required: true } },
      { key: 'bot_config.agent.max_tool_output_tokens', labelKey: 'configuration.message.max_tool_output_tokens', labelFallback: 'Max Tool Output (estimated tokens)', hintKey: 'configuration.hints.max_tool_output_tokens', hintFallback: 'Text output budget per tool call, estimated as UTF-8 bytes / 4. Keeps the beginning and end when truncated. Excludes images. 0 means unlimited. Changes take effect on the next tool execution.', type: 'integer', default: 10000, validation: { min: 0, required: true } },
    ],
  },
  {
    id: 'subagent',
    labelKey: 'configuration.groups.subagent',
    labelFallback: 'Subagent Settings',
    descKey: 'configuration.groups.subagent_desc',
    descFallback: 'Concurrent execution and session cleanup',
    icon: IconRobot,
    fields: [
      {
        key: 'bot_config.subagent.max_concurrent_per_session',
        labelKey: 'configuration.message.subagent_max_concurrent_per_session',
        labelFallback: 'Max Concurrent Subagents per Parent Session',
        hintKey: 'configuration.hints.subagent_max_concurrent_per_session',
        hintFallback: 'Additional subagents wait in a queue. Standalone subagents share a separate pool of the same size. Changes apply after saving.',
        type: 'integer',
        default: 4,
        validation: { min: 1, required: true },
      },
      {
        key: 'bot_config.subagent.session_retention_hours',
        labelKey: 'configuration.message.subagent_session_retention_hours',
        labelFallback: 'Default Session Retention (hours)',
        hintKey: 'configuration.hints.subagent_session_retention_hours',
        hintFallback: 'Used for subagent sessions without their own retention setting. Counts from the last update. 0 keeps them indefinitely.',
        type: 'integer',
        default: 0,
        validation: { min: 0, required: true },
      },
    ],
  },
  {
    id: 'image-compression',
    labelKey: 'configuration.groups.image_compression',
    labelFallback: 'Image Compression',
    descKey: 'configuration.groups.image_compression_desc',
    descFallback: 'Control image compression before VLM and native multimodal requests',
    icon: IconImage,
    fields: [
      { key: 'bot_config.image_compression.enabled', labelKey: 'configuration.message.image_compression_enabled', labelFallback: 'Image Compression', hintKey: 'configuration.hints.image_compression_enabled', hintFallback: 'Compress large or high-resolution incoming images before VLM and native multimodal requests.', type: 'boolean', default: false },
      { key: 'bot_config.image_compression.max_size', labelKey: 'configuration.message.image_compression_max_size', labelFallback: 'Max Image Edge', hintKey: 'configuration.hints.image_compression_max_size', hintFallback: 'Longest edge after compression, in pixels.', type: 'integer', default: 1280, validation: { min: 1, max: 8192 } },
      { key: 'bot_config.image_compression.quality', labelKey: 'configuration.message.image_compression_quality', labelFallback: 'JPEG Quality', hintKey: 'configuration.hints.image_compression_quality', hintFallback: 'JPEG output quality from 1 to 100.', type: 'integer', default: 95, validation: { min: 1, max: 100 } },
      { key: 'bot_config.image_compression.min_file_size_mb', labelKey: 'configuration.message.image_compression_min_size', labelFallback: 'Compression Threshold', hintKey: 'configuration.hints.image_compression_min_size', hintFallback: 'Compress only when this size in MB is exceeded or the image edge is too large.', type: 'integer', default: 1, validation: { min: 0, max: 100 } },
    ],
  },
  {
    id: 'locale',
    labelKey: 'configuration.groups.locale',
    labelFallback: 'Locale Settings',
    descKey: 'configuration.groups.locale_desc',
    descFallback: 'Language and timezone configuration',
    icon: IconClock,
    fields: [
      { key: 'locale.lang', labelKey: 'configuration.message.locale_lang', labelFallback: 'Language', hintKey: 'configuration.hints.locale_lang', hintFallback: 'Backend language, used for default prompts and similar scenarios', type: 'select', default: 'en', selectOptions: [
        { value: 'zh', label: '中文' },
        { value: 'en', label: 'English' },
      ]},
      { key: 'locale.TZ', labelKey: 'configuration.message.locale_tz', labelFallback: 'Timezone', hintKey: 'configuration.hints.locale_tz', hintFallback: 'Timezone for the application, e.g. Asia/Shanghai or UTC. Leave empty to use system timezone', type: 'string', default: '', validation: { pattern: /^[A-Za-z][A-Za-z0-9_\-+.]*(\/[A-Za-z0-9_\-+.]+)*$/, patternMessageKey: 'configuration.validation.timezone_invalid' } },
    ],
  },
  {
    id: 'security',
    labelKey: 'configuration.groups.security',
    labelFallback: 'Security',
    descKey: 'configuration.groups.security_desc',
    descFallback: 'WebUI login limits and trusted proxies',
    icon: IconKey,
    fields: [
      {
        key: 'security.login_rate_limit.enabled', type: 'boolean', default: true,
        labelKey: 'configuration.message.login_limit', labelFallback: 'Enable WebUI login rate limiting',
        hintKey: 'configuration.hints.login_limit', hintFallback: 'Only failed logins count. Once the limit is reached, even a valid token must wait.',
      },
      {
        key: 'security.login_rate_limit.window_seconds', type: 'integer', default: 60,
        labelKey: 'configuration.message.login_window', labelFallback: 'Sliding window (seconds)',
        hintKey: 'configuration.hints.login_window', hintFallback: 'Count login failures within this many seconds.',
        visibleWhen: ['security.login_rate_limit.enabled'],
        validation: { required: true, min: 1, max: 86400 },
      },
      {
        key: 'security.login_rate_limit.max_failures', type: 'integer', default: 5,
        labelKey: 'configuration.message.login_failures', labelFallback: 'Maximum failures per IP',
        hintKey: 'configuration.hints.login_failures', hintFallback: 'Block logins from this IP when the limit is reached.',
        visibleWhen: ['security.login_rate_limit.enabled'],
        validation: { required: true, min: 1, max: 10000 },
      },
      {
        key: 'security.login_rate_limit.global_enabled', type: 'boolean', default: true,
        labelKey: 'configuration.message.login_global', labelFallback: 'Enable global rate limiting',
        hintKey: 'configuration.hints.login_global', hintFallback: 'Apply an additional limit across all IPs. Reaching it temporarily blocks all logins.',
        visibleWhen: ['security.login_rate_limit.enabled'],
      },
      {
        key: 'security.login_rate_limit.global_max_failures', type: 'integer', default: 30,
        labelKey: 'configuration.message.login_global_failures', labelFallback: 'Maximum failures across all IPs',
        hintKey: 'configuration.hints.login_global_failures', hintFallback: 'Maximum failed logins across all IPs within the same window.',
        visibleWhen: ['security.login_rate_limit.enabled', 'security.login_rate_limit.global_enabled'],
        validation: { required: true, min: 1, max: 10000 },
      },
      {
        key: 'security.trust_proxy_headers', type: 'boolean', default: false,
        labelKey: 'configuration.message.trust_proxy_headers', labelFallback: 'Trust proxy headers',
        hintKey: 'configuration.hints.trust_proxy_headers', hintFallback: 'For login limits, read X-Forwarded-For from trusted proxies and fall back to X-Real-IP when absent. Enable only if the proxy sets these headers correctly. Leave off for TCP tunnels.',
      },
      {
        key: 'security.trusted_proxies', type: 'list', default: [],
        labelKey: 'configuration.message.trusted_proxies', labelFallback: 'Trusted proxy IPs or CIDR networks',
        hintKey: 'configuration.hints.trusted_proxies', hintFallback: 'Press Enter to add an address such as 127.0.0.1 or 192.168.1.0/24. An empty list trusts no proxies.',
        visibleWhen: ['security.trust_proxy_headers'],
      },
    ],
  },
  {
    id: 'network',
    labelKey: 'configuration.groups.network',
    labelFallback: 'Network Settings',
    descKey: 'configuration.groups.network_desc',
    descFallback: 'Network and package source configuration',
    icon: IconGlobe,
    fields: [
      { key: 'network.pypi_mirror', labelKey: 'configuration.message.pypi_mirror', labelFallback: 'PyPI Mirror', hintKey: 'configuration.hints.pypi_mirror', hintFallback: 'Custom PyPI package index URL for plugin dependency installation. Leave empty to use the default', type: 'string', default: '', validation: { pattern: /^https?:\/\/.+/, patternMessageKey: 'configuration.validation.url_invalid' } },
      {
        key: 'network.github_mirror',
        labelKey: 'configuration.message.github_mirror',
        labelFallback: 'GitHub Mirror',
        hintKey: 'configuration.hints.github_mirror',
        hintFallback: 'Used for plugin downloads from GitHub.',
        type: 'select',
        default: 'auto',
        selectOptions: [
          { value: 'auto', labelKey: 'configuration.message.github_mirror_auto', label: 'Auto Select' },
          { value: 'none', labelKey: 'configuration.message.github_mirror_none', label: 'No Mirror' },
          ...['gh-proxy.com', 'gh-proxy.org', 'hk.gh-proxy.org', 'cdn.gh-proxy.org', 'edgeone.gh-proxy.org']
            .map(host => ({ value: `https://${host}/`, label: host })),
        ],
      },
      { key: 'network.http_proxy', labelKey: 'configuration.message.http_proxy', labelFallback: 'HTTP Proxy', hintKey: 'configuration.hints.http_proxy', hintFallback: 'HTTP proxy address, sets HTTP_PROXY and HTTPS_PROXY environment variables. Restart required to take effect. Leave empty to use system default', type: 'string', default: '', validation: { pattern: /^https?:\/\/.+/, patternMessageKey: 'configuration.validation.url_invalid' } },
    ],
  },
  {
    id: 'cache',
    labelKey: 'configuration.groups.cache',
    labelFallback: 'Cache Settings',
    descKey: 'configuration.groups.cache_desc',
    descFallback: 'Temporary file cache management parameters',
    icon: IconDatabase,
    fields: [
      { key: 'bot_config.cache.max_size_mb', labelKey: 'configuration.message.max_size_mb', labelFallback: 'Max Storage (MB)', hintKey: 'configuration.hints.max_size_mb', hintFallback: 'Maximum disk space allowed for the cache folder', type: 'integer', default: 50, validation: { min: 1, max: 10240, required: true } },
      { key: 'bot_config.cache.max_files', labelKey: 'configuration.message.max_files', labelFallback: 'Max Files', hintKey: 'configuration.hints.max_files', hintFallback: 'Maximum number of files allowed in the cache folder', type: 'integer', default: 50, validation: { min: 1, max: 100000, required: true } },
      { key: 'bot_config.cache.max_age_hours', labelKey: 'configuration.message.max_age_hours', labelFallback: 'Max Cache Age (hours)', hintKey: 'configuration.hints.max_age_hours', hintFallback: 'Cache files older than this will be automatically cleaned up', type: 'integer', default: 24, validation: { min: 1, max: 8760, required: true } },
      { key: 'bot_config.cache.check_interval_minutes', labelKey: 'configuration.message.check_interval_minutes', labelFallback: 'Cleanup Check Interval (minutes)', hintKey: 'configuration.hints.check_interval_minutes', hintFallback: 'How often the temporary cache is checked for files to clean up', type: 'integer', default: 5, validation: { min: 1, max: 1440, required: true } },
    ],
  },
  {
    id: 'message-history-cleanup',
    labelKey: 'configuration.groups.message_history_cleanup',
    labelFallback: 'Message History Cleanup',
    descKey: 'configuration.groups.message_history_cleanup_desc',
    descFallback: 'Retain structured messages and reclaim unreferenced media without changing LLM context',
    icon: IconDatabase,
    fields: [
      { key: 'bot_config.message_history_cleanup.enabled', labelKey: 'configuration.message.history_cleanup_enabled', labelFallback: 'Automatic Cleanup', hintKey: 'configuration.hints.history_cleanup_enabled', hintFallback: 'Automatically clean up structured message history and unreferenced archive media. Changes apply after saving.', type: 'boolean', default: true },
      { key: 'bot_config.message_history_cleanup.max_age_days', labelKey: 'configuration.message.history_max_age_days', labelFallback: 'Retention Period (days)', hintKey: 'configuration.hints.history_max_age_days', hintFallback: 'Delete messages older than this many days since storage. 0 disables the age limit.', type: 'integer', default: 0, validation: { min: 0, max: 36500, required: true } },
      { key: 'bot_config.message_history_cleanup.max_messages_per_session', labelKey: 'configuration.message.history_max_messages_per_session', labelFallback: 'Max Messages per Session', hintKey: 'configuration.hints.history_max_messages_per_session', hintFallback: 'Retain the newest messages per session, counting incoming and outgoing together. 0 disables the count limit.', type: 'integer', default: 500, validation: { min: 0, max: 1000000, required: true } },
      { key: 'bot_config.message_history_cleanup.cleanup_interval_seconds', labelKey: 'configuration.message.history_cleanup_interval_seconds', labelFallback: 'Check Interval (seconds)', hintKey: 'configuration.hints.history_cleanup_interval_seconds', hintFallback: 'Interval between cleanup checks. Messages exceeding either enabled limit are removed; messages being processed are temporarily protected.', type: 'integer', default: 3600, validation: { min: 60, max: 604800, required: true } },
    ],
  },
  {
    id: 'logging',
    labelKey: 'configuration.groups.logging',
    labelFallback: 'Logging Settings',
    descKey: 'configuration.groups.logging_desc',
    descFallback: 'Terminal and file logging configuration',
    icon: IconFileText,
    fields: [
      { key: 'logging.log_level', labelKey: 'configuration.message.log_level', labelFallback: 'Log Level', hintKey: 'configuration.hints.log_level', hintFallback: 'Minimum log level displayed in the terminal', type: 'select', default: 'INFO', selectOptions: [
        { value: 'DEBUG', label: 'DEBUG' },
        { value: 'INFO', label: 'INFO' },
        { value: 'WARNING', label: 'WARNING' },
        { value: 'ERROR', label: 'ERROR' },
        { value: 'CRITICAL', label: 'CRITICAL' },
      ]},
      { key: 'logging.log_file_path', labelKey: 'configuration.message.log_file_path', labelFallback: 'Log File Path', hintKey: 'configuration.hints.log_file_path', hintFallback: 'Path to the log file, leave empty for default', type: 'string', default: '' },
      { key: 'logging.log_file_max_size', labelKey: 'configuration.message.log_file_max_size', labelFallback: 'Max Log File Size (MB)', hintKey: 'configuration.hints.log_file_max_size', hintFallback: 'Maximum size of a single log file in megabytes', type: 'integer', default: 10, validation: { min: 1, max: 1024, required: true } },
    ],
  },
  {
    id: 'models',
    labelKey: 'configuration.groups.models',
    labelFallback: 'Default Models',
    descKey: 'configuration.groups.models_desc',
    descFallback: 'Select default provider and model for each capability',
    icon: IconFlask,
    layout: 'horizontal',
    fields: [
      { key: 'models.default_llm', labelKey: 'configuration.model.default_llm', labelFallback: 'Default LLM', hintKey: 'configuration.model.default_llm_desc', hintFallback: 'Main chat model.', type: 'model_select', modelType: 'llm' },
      { key: 'models.default_fast_llm', labelKey: 'configuration.model.default_fast_llm', labelFallback: 'Default Fast LLM', hintKey: 'configuration.model.default_fast_llm_desc', hintFallback: 'Fast reply model.', type: 'model_select', modelType: 'llm' },
      { key: 'models.default_vlm', labelKey: 'configuration.model.default_vlm', labelFallback: 'Default VLM', hintKey: 'configuration.model.default_vlm_desc', hintFallback: 'Vision-language model.', type: 'model_select', modelType: 'llm' },
      { key: 'models.default_tts', labelKey: 'configuration.model.default_tts', labelFallback: 'Default TTS', hintKey: 'configuration.model.default_tts_desc', hintFallback: 'Text to speech.', type: 'model_select', modelType: 'tts' },
      { key: 'models.default_stt', labelKey: 'configuration.model.default_stt', labelFallback: 'Default STT', hintKey: 'configuration.model.default_stt_desc', hintFallback: 'Speech to text.', type: 'model_select', modelType: 'stt' },
      { key: 'models.default_image', labelKey: 'configuration.model.default_image', labelFallback: 'Default Image', hintKey: 'configuration.model.default_image_desc', hintFallback: 'Image generation.', type: 'model_select', modelType: 'image' },
      { key: 'models.default_embedding', labelKey: 'configuration.model.default_embedding', labelFallback: 'Default Embedding', hintKey: 'configuration.model.default_embedding_desc', hintFallback: 'Embedding model.', type: 'model_select', modelType: 'embedding' },
      { key: 'models.default_rerank', labelKey: 'configuration.model.default_rerank', labelFallback: 'Default Rerank', hintKey: 'configuration.model.default_rerank_desc', hintFallback: 'Rerank model.', type: 'model_select', modelType: 'rerank' },
      { key: 'models.default_video', labelKey: 'configuration.model.default_video', labelFallback: 'Default Video', hintKey: 'configuration.model.default_video_desc', hintFallback: 'Video generation.', type: 'model_select', modelType: 'video' },
      { key: 'models.default_decision', labelKey: 'configuration.model.default_decision', labelFallback: 'Default Decision Model', hintKey: 'configuration.model.default_decision_desc', hintFallback: 'Used for decision tasks.', type: 'model_select', modelType: 'decision' },
    ],
  },
]

interface CategoryTab {
  id: string
  labelKey: string
  labelFallback: string
  icon: Component
  groupIds: string[]
}

const categoryTabs: CategoryTab[] = [
  { id: 'life', labelKey: 'config_tab.life', labelFallback: '数字生命', icon: IconMonitor, groupIds: ['chat', 'capabilities', 'agent', 'subagent', 'image-compression'] },
  { id: 'system', labelKey: 'config_tab.system', labelFallback: '系统', icon: IconCog, groupIds: ['locale', 'security', 'network', 'cache', 'message-history-cleanup', 'logging'] },
  { id: 'models', labelKey: 'config_tab.models', labelFallback: '模型', icon: IconFlask, groupIds: ['models'] },
]

function escapeHtml(str: string): string {
  if (!str) return ''
  return str
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
}

function highlightSearch(text: string): string {
  if (!searchTerm.value || !text) return escapeHtml(text)
  const term = escapeHtml(searchTerm.value)
  const escaped = escapeHtml(text)
  const searchEscaped = term.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
  const regex = new RegExp(`(${searchEscaped})`, 'gi')
  return escaped.replace(regex, '<mark class="bg-yellow-200 dark:bg-yellow-700 px-0.5 rounded">$1</mark>')
}

// Nested value helpers
function getNestedValue(obj: any, path: string): any {
  return path.split('.').reduce((o, k) => (o && o[k] !== undefined) ? o[k] : undefined, obj)
}

function setNestedValue(obj: any, path: string, value: any) {
  const keys = path.split('.')
  const lastKey = keys.pop()!
  const target = keys.reduce((o, k) => {
    if (!(k in o) || typeof o[k] !== 'object' || o[k] === null) o[k] = {}
    return o[k]
  }, obj)
  target[lastKey] = value
}

function deepClone<T>(obj: T): T {
  return JSON.parse(JSON.stringify(obj))
}

// Field access
function getFieldValue(key: string): any {
  return getNestedValue(currentData.value, key)
}

function normalizeValue(v: any): any {
  // Treat undefined / empty string as null so comparisons match
  // the old implementation's convention.
  if (v === undefined || v === '') return null
  return v
}

function setFieldValue(key: string, value: any) {
  const oldValue = getNestedValue(currentData.value, key)
  const normOld = normalizeValue(oldValue)
  const normNew = normalizeValue(value)
  const changed = JSON.stringify(normOld) !== JSON.stringify(normNew)

  if (changed) {
    undoStack.value.push({ key, oldValue, newValue: value })
    redoStack.value = []
    setNestedValue(currentData.value, key, value)
  }

  const originalValue = getNestedValue(originalData.value, key)
  if (JSON.stringify(normNew) === JSON.stringify(normalizeValue(originalValue))) {
    modifiedFields.delete(key)
  } else {
    modifiedFields.add(key)
  }

  if (changed) {
    validateField(key)
  }
}

function getModelOptions(field: ConfigField): PickerOption[] {
  const options = providers.value.flatMap(provider =>
    modelPickerOptions(provider, providerModels.value[provider.id]?.[field.modelType || ''] || {}),
  )
  const reference = getFieldValue(field.key)
  if (typeof reference === 'string' && reference && !options.some(option => option.value === reference)) {
    const provider = providers.value.find(item => item.id === reference.split(':')[0])
    const label = provider
      ? `${provider.name || provider.id} · ${t('configuration.model_missing')}`
      : t('configuration.provider_missing')
    options.unshift({ value: reference, label })
  }
  return [{ value: '', label: t('configuration.none') }, ...options]
}

// Undo/Redo
function undo() {
  const entry = undoStack.value.pop()
  if (!entry) return
  redoStack.value.push(entry)
  setNestedValue(currentData.value, entry.key, entry.oldValue)
  const originalValue = getNestedValue(originalData.value, entry.key)
  if (JSON.stringify(normalizeValue(entry.oldValue)) === JSON.stringify(normalizeValue(originalValue))) {
    modifiedFields.delete(entry.key)
  } else {
    modifiedFields.add(entry.key)
  }
  validateField(entry.key)
}

function redo() {
  const entry = redoStack.value.pop()
  if (!entry) return
  undoStack.value.push(entry)
  setNestedValue(currentData.value, entry.key, entry.newValue)
  const originalValue = getNestedValue(originalData.value, entry.key)
  if (JSON.stringify(normalizeValue(entry.newValue)) === JSON.stringify(normalizeValue(originalValue))) {
    modifiedFields.delete(entry.key)
  } else {
    modifiedFields.add(entry.key)
  }
  validateField(entry.key)
}

// Validation
function validateField(key: string) {
  const allFields = allGroups.flatMap(g => g.fields)
  const field = allFields.find(f => f.key === key)
  if (!field?.validation || field.type === 'info') {
    delete validationErrors.value[key]
    return
  }
  const value = getFieldValue(key)
  const v = field.validation
  if (v.required && (value === null || value === undefined || value === '')) {
    validationErrors.value[key] = t('configuration.validation.required')
    return
  }
  if (field.type === 'integer' && !Number.isInteger(value)) {
    validationErrors.value[key] = t('configuration.validation.integer')
    return
  }
  if (v.min !== undefined && typeof value === 'number' && value < v.min) {
    validationErrors.value[key] = t('configuration.validation.min', { min: v.min })
    return
  }
  if (v.max !== undefined && typeof value === 'number' && value > v.max) {
    validationErrors.value[key] = t('configuration.validation.max', { max: v.max })
    return
  }
  if (v.pattern && value && !v.pattern.test(String(value))) {
    validationErrors.value[key] = v.patternMessageKey ? t(v.patternMessageKey) : t('configuration.validation.url_invalid')
    return
  }
  delete validationErrors.value[key]
}

// Search & filtering
function fieldMatchesSearch(field: ConfigField): boolean {
  if (!searchTerm.value) return true
  const term = searchTerm.value.toLowerCase()
  return (
    field.labelFallback.toLowerCase().includes(term) ||
    field.hintFallback.toLowerCase().includes(term) ||
    field.key.toLowerCase().includes(term) ||
    t(field.labelKey, '').toLowerCase().includes(term) ||
    t(field.hintKey, '').toLowerCase().includes(term)
  )
}

const filteredAllGroups = computed(() => {
  if (!searchTerm.value) return allGroups
  return allGroups.filter(group =>
    group.fields.some(f => fieldMatchesSearch(f))
  )
})

// Category tabs
const visibleCategoryTabs = computed(() => {
  const tabs = [...categoryTabs]
  if (searchTerm.value) {
    const allFiltered = filteredAllGroups.value
    const hasResultsOutsideCurrentTab = allFiltered.some(
      g => !categoryTabs.find(t => t.id === activeTab.value)?.groupIds.includes(g.id)
    )
    if (hasResultsOutsideCurrentTab || currentTabGroups.value.length === 0) {
      tabs.push({ id: 'all', labelKey: 'config_tab.all', labelFallback: '全部', icon: IconSearch, groupIds: allGroups.map(g => g.id) })
    }
  }
  return tabs
})

const currentTabGroups = computed(() => {
  if (activeTab.value === 'all') return filteredAllGroups.value
  const tab = categoryTabs.find(t => t.id === activeTab.value)
  if (!tab) return []
  const groups = allGroups.filter(g => tab.groupIds.includes(g.id))
  if (!searchTerm.value) return groups
  return groups.filter(g => g.fields.some(f => fieldMatchesSearch(f)))
})

function switchTab(tabId: string) {
  activeTab.value = tabId
}

function tabHasModified(tab: CategoryTab): boolean {
  return allGroups
    .filter(g => tab.groupIds.includes(g.id))
    .some(g => g.fields.some(f => modifiedFields.has(f.key)))
}

// Auto-switch tab when searching if current tab has no results
watch(searchTerm, (term) => {
  if (!term) {
    if (activeTab.value === 'all') activeTab.value = categoryTabs[0]?.id ?? 'life'
    return
  }
  if (activeTab.value === 'all') return
  const hasResults = currentTabGroups.value.length > 0
  if (!hasResults) {
    const firstMatch = categoryTabs.find(tab =>
      allGroups
        .filter(g => tab.groupIds.includes(g.id))
        .some(g => g.fields.some(f => fieldMatchesSearch(f)))
    )
    if (firstMatch) activeTab.value = firstMatch.id
  }
})

// Re-validate fields with errors when locale changes
watch(locale, () => {
  for (const key of Object.keys(validationErrors.value)) {
    validateField(key)
  }
})

function getVisibleFields(group: ConfigGroup): ConfigField[] {
  return group.fields.filter(field =>
    fieldMatchesSearch(field) && (
      !field.visibleWhen || field.visibleWhen.every(key => getFieldValue(key)) ||
      validationErrors.value[field.key] || searchTerm.value
    ),
  )
}

function groupHasModified(group: ConfigGroup): boolean {
  return group.fields.some(f => modifiedFields.has(f.key))
}

function toggleGroup(id: string) {
  if (collapsedGroups.has(id)) {
    collapsedGroups.delete(id)
  } else {
    collapsedGroups.add(id)
  }
}

function expandAll() {
  currentTabGroups.value.forEach(g => collapsedGroups.delete(g.id))
}

function collapseAll() {
  currentTabGroups.value.forEach(g => collapsedGroups.add(g.id))
}

// Save
/** Returns true when nothing is left unsaved (including "no changes"). */
async function handleSave(): Promise<boolean> {
  if (saving.value) return false
  if (modifiedFields.size === 0) {
    notify(t('configuration.no_changes'), 'info')
    return true
  }
  const allFields = allGroups.flatMap(g => g.fields)
  allFields.forEach(f => validateField(f.key))
  const cleanup = currentData.value.bot_config?.message_history_cleanup
  if (cleanup?.enabled && cleanup.max_age_days === 0 && cleanup.max_messages_per_session === 0) {
    notify(t('configuration.validation.history_cleanup_limit_required'), 'error')
    return false
  }
  if (Object.keys(validationErrors.value).length > 0) {
    notify(t('configuration.validation_failed'), 'error')
    return false
  }
  saving.value = true
  const snapshot = deepClone(currentData.value)
  try {
    const changedSections = new Set(
      allFields.filter(field => modifiedFields.has(field.key)).map(field => field.key.split('.')[0]),
    )
    await saveConfiguration(Object.fromEntries(
      Array.from(changedSections, section => [section, snapshot[section]]),
    ))
    originalData.value = snapshot
    const allFieldKeys = allFields.map(f => f.key)
    modifiedFields.clear()
    for (const key of allFieldKeys) {
      const current = getNestedValue(currentData.value, key)
      const saved = getNestedValue(snapshot, key)
      if (JSON.stringify(current) !== JSON.stringify(saved)) modifiedFields.add(key)
    }
    if (modifiedFields.size === 0) {
      undoStack.value = []
      redoStack.value = []
    }
    notify(t('configuration.save_success'), 'success')
    // Editing during the request leaves newer changes behind: report success only
    // when the saved snapshot matches the configuration on screen.
    return modifiedFields.size === 0
  } catch (err) {
    console.error('Save failed:', err)
    const detail = isAxiosError(err) ? err.response?.data?.detail : undefined
    if (typeof detail === 'string' && detail.includes('trusted_proxies')) {
      notify(t('configuration.validation.invalid_proxies'), 'error')
    } else {
      notify(t('configuration.save_failed'), 'error')
    }
    return false
  } finally {
    saving.value = false
  }
}

/**
 * Ask before dropping edits. Both guard kinds share this decision because the
 * layout keys its view by full path: a query-only change ("/configuration?tab=models"
 * to "/configuration") remounts the page and drops the edits even though the route
 * record is unchanged, so only the update guard can catch it.
 *
 * Auth redirects (expired token, first-run setup) must never be blocked.
 */
async function requestLeaveDecision(to: RouteLocationNormalized): Promise<boolean> {
  if (!needsLeaveDecision({
    targetFullPath: to.fullPath,
    currentFullPath: route.fullPath,
    unsavedChanges: modifiedFields.size,
    targetName: to.name,
    allowedNames: AUTH_ROUTE_NAMES,
  })) return true
  // Let the router cancel the superseded navigation without rolling back its
  // history traversal, then bind the existing dialog to the latest navigation.
  leaveGate.settle(true)
  unsavedDialogVisible.value = true
  return leaveGate.wait()
}

onBeforeRouteLeave(requestLeaveDecision)
onBeforeRouteUpdate(requestLeaveDecision)

/** The user chose to stay: abort the pending navigation. */
function stayOnConfigPage() {
  unsavedDialogVisible.value = false
  leaveGate.settle(false)
}

/** The user chose to leave without saving: let the original navigation continue. */
function discardAndLeave() {
  unsavedDialogVisible.value = false
  leaveGate.settle(true)
}

async function saveThenLeave() {
  const saved = await handleSave()
  unsavedDialogVisible.value = false
  // Default-disabled until the answer is settled: if the user already chose to
  // stay while the request was in flight, settle() ignores the stale answer.
  leaveGate.settle(saved)
}

async function loadConfig() {
  loading.value = true
  modelOptionsLoaded.value = false
  try {
    const res = await getConfiguration()
    const data = res.data
    originalData.value = deepClone(data.configuration || {})
    currentData.value = deepClone(originalData.value)
    modelOptionsLoaded.value = Array.isArray(data.providers)
      && !!data.provider_models
      && data.providers.every(provider => data.provider_models[provider.id] != null)
    providers.value = data.providers || []
    providerModels.value = data.provider_models || {}

    // Ensure defaults
    const allFields = allGroups.flatMap(g => g.fields)
    allFields.forEach(field => {
      if (field.default !== undefined) {
        const current = getNestedValue(currentData.value, field.key)
        if (current === undefined || current === null) {
          setNestedValue(currentData.value, field.key, field.default)
          setNestedValue(originalData.value, field.key, field.default)
        }
      }
    })

    // Normalize numeric types: backend may return integers/floats as strings,
    // but the <input type="number"> converts user input to Number. Without
    // this step a value like "50" (string) in originalData will never match
    // 50 (number) after the user edits and reverts the field.
    allFields.forEach(field => {
      if (field.type === 'integer' || field.type === 'float') {
        const orig = getNestedValue(originalData.value, field.key)
        if (orig !== undefined && orig !== null && typeof orig !== 'number') {
          const num = field.type === 'integer'
            ? Number.parseInt(orig, 10)
            : Number.parseFloat(orig)
          if (!Number.isNaN(num)) {
            setNestedValue(originalData.value, field.key, num)
            setNestedValue(currentData.value, field.key, num)
          }
        }
      }
    })

    // Reset dirty state since we just re-synced
    modifiedFields.clear()
    undoStack.value = []
    redoStack.value = []
    validationErrors.value = {}
  } catch (e) {
    console.error('Failed to load configuration:', e)
    notify(t('configuration.load_failed'), 'error')
  } finally {
    loading.value = false
  }
}

function isEditableTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false
  const tag = target.tagName
  return tag === 'INPUT' || tag === 'TEXTAREA' || target.isContentEditable
}

function focusSearch() {
  nextTick(() => {
    searchInputRef.value?.focus()
  })
}

// Keyboard shortcuts
function handleKeydown(e: KeyboardEvent) {
  const key = e.key.toLowerCase()
  // Ctrl/Cmd+S saves even from inputs
  if ((e.ctrlKey || e.metaKey) && key === 's') {
    e.preventDefault()
    if (document.activeElement instanceof HTMLElement) document.activeElement.blur()
    handleSave()
    return
  }
  // "/" focuses search — skip when already in an input
  if (key === '/' && !e.ctrlKey && !e.metaKey && !e.altKey && !isEditableTarget(e.target)) {
    e.preventDefault()
    focusSearch()
    return
  }
  if (isEditableTarget(e.target)) return
  if ((e.ctrlKey || e.metaKey) && key === 'z' && !e.shiftKey) {
    e.preventDefault()
    undo()
  } else if ((e.ctrlKey || e.metaKey) && (key === 'y' || (key === 'z' && e.shiftKey))) {
    e.preventDefault()
    redo()
  }
}

onMounted(async () => {
  document.addEventListener('keydown', handleKeydown)
  // Support ?tab= query parameter to switch to a specific category tab
  const initialTab = props.initialTab || (route.query.tab as string | undefined)
  if (initialTab && categoryTabs.some(t => t.id === initialTab)) {
    activeTab.value = initialTab
  }
  await loadConfig()
})

onUnmounted(() => {
  document.removeEventListener('keydown', handleKeydown)
  // Never leave a navigation guard waiting on a component that no longer exists.
  leaveGate.settle(false)
})
</script>

<style scoped>


/* Keyboard hint badges */
.kbd-hint {
  display: inline-block;
  padding: 1px 6px;
  margin: 0 4px;
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 11px;
  line-height: 1.4;
  color: #475569;
  background: rgba(148, 163, 184, 0.18);
  border: 1px solid rgba(148, 163, 184, 0.3);
  border-radius: 4px;
  vertical-align: middle;
}

:global(.dark) .kbd-hint {
  color: #cbd5e1;
  background: rgba(148, 163, 184, 0.15);
  border-color: rgba(148, 163, 184, 0.25);
}

.modified-badge-enter-active,
.modified-badge-leave-active {
  transition: opacity 0.2s ease, transform 0.2s ease;
}

.modified-badge-enter-from,
.modified-badge-leave-to {
  opacity: 0;
  transform: scale(0.9);
}

</style>
