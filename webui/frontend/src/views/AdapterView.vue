<template>
  <div>
    <!-- Header -->
    <div class="flex justify-between items-center mb-6">
      <h3 class="text-lg font-semibold text-theme-strong">
        {{ $t('pages.adapter.title') }}
      </h3>
      <button
        class="bg-[var(--color-button-primary-bg)] text-[var(--color-button-primary-text)] px-4 py-2 rounded-lg hover:bg-[var(--color-button-primary-hover-bg)] transition-colors flex items-center"
        @click="openCreateDialog"
      >
        <IconPlus class="w-5 h-5 mr-2" />
        <span>{{ $t('adapter.add') }}</span>
      </button>
    </div>

    <!-- Empty State -->
    <div v-if="adapters.length === 0" class="flex justify-center items-center py-12">
      <div class="text-center">
        <IconTerminal class="w-16 h-16 text-theme-faint mx-auto mb-4" />
        <p class="text-theme-subtle">{{ $t('adapter.no_adapters') }}</p>
      </div>
    </div>

    <!-- Adapter Cards -->
    <div v-else class="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-6">
      <div
        v-for="adapter in adapters"
        :key="adapter.id"
        class="glass-card rounded-lg shadow p-5 flex flex-col justify-between"
      >
        <div class="flex items-start justify-between mb-4">
          <div class="min-w-0 flex-1">
            <div class="flex items-center min-w-0">
              <h4 class="text-base font-semibold text-theme-high mr-2 truncate">{{ adapter.name }}</h4>
              <span
                class="px-2 py-0.5 text-xs rounded-full flex-shrink-0"
                :class="adapter.status === 'active'
                  ? 'bg-status-success-soft text-green-800 dark:text-green-200'
                  : 'bg-gray-100 text-theme-strong dark:bg-gray-700'"
              >
                {{ $t(`adapter.${adapter.status}`) }}
              </span>
            </div>
            <div class="mt-1 flex items-center gap-2 min-w-0 text-sm text-theme-subtle">
              <img
                v-if="adapterIcon(adapter)"
                :src="adapterIcon(adapter)"
                :alt="''"
                class="w-4 h-4 flex-shrink-0 object-contain"
              />
              <span class="truncate">{{ localizePlatform(adapter.platform_display_name, adapter.platform_locales, adapter.platform) }}</span>
            </div>
          </div>
          <ToggleSwitch
            :model-value="adapter.status === 'active'"
            show-state
            :aria-label="adapter.name"
            @update:model-value="toggleStatus(adapter)"
          />
        </div>
        <p v-if="adapter.description" class="text-sm text-theme-supporting mb-4 break-words line-clamp-3">
          {{ adapter.description }}
        </p>
        <div class="flex items-center gap-3 mt-auto pt-4">
          <button
            v-if="adapter.error"
            type="button"
            class="shrink-0 px-2 py-0.5 text-xs rounded-full border border-red-300 bg-red-50 text-red-800 dark:border-red-400/40 dark:bg-red-500/15 dark:text-red-300 hover:bg-red-100 dark:hover:bg-red-500/25 transition-colors"
            :aria-label="$t('adapter.error_details')"
            @click="selectedError = adapter.error; errorDialogVisible = true"
          >
            {{ $t('adapter.error_label') }}
          </button>
          <button
            class="ml-auto px-3 py-1.5 text-xs font-medium rounded-md border border-control text-theme-body hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors"
            @click="openEditDialog(adapter)"
          >
            {{ $t('adapter.edit') }}
          </button>
          <button
            class="px-3 py-1.5 text-xs font-medium rounded-md border border-red-300 text-status-danger hover:bg-red-50 dark:border-red-600 dark:hover:bg-red-900/30 transition-colors"
            @click="handleDelete(adapter.id)"
          >
            {{ $t('adapter.delete') }}
          </button>
        </div>
      </div>
    </div>

    <Modal
      v-model="errorDialogVisible"
      content-class="max-w-3xl"
      :title="$t('adapter.error_details')"
    >
      <div class="px-6 py-4 overflow-y-auto">
        <p class="whitespace-pre-wrap break-words text-sm text-theme-body">{{ selectedError?.message }}</p>
        <div v-if="selectedError?.traceback" class="markdown-body text-sm">
          <div class="md-code-block">
            <div class="md-code-head">{{ $t('adapter.error_traceback') }}</div>
            <pre class="md-code-body"><code>{{ selectedError.traceback }}</code></pre>
          </div>
        </div>
      </div>
    </Modal>

    <!-- Create/Edit Modal -->
    <Modal
      v-model="dialogVisible"
      :content-class="choosingPlatform ? 'max-w-3xl' : 'max-w-md'"
      :title="editMode ? $t('adapter.edit_title') : $t('adapter.add')"
    >
      <TypeCardPicker
        v-if="choosingPlatform"
        v-model="platformSearch"
        :types="platformDetails"
        :loading="loadingPlatforms"
        :pending="pendingPlatform"
        :placeholder="$t('adapter.search_platform')"
        :empty-text="$t('adapter.no_matching_platforms')"
        @select="onPlatformChange"
      >
        <template #fallback><IconTerminal class="w-6 h-6 text-theme-subtle" /></template>
      </TypeCardPicker>
      <div v-else class="px-6 py-4 flex-1 overflow-y-auto">
        <button v-if="!editMode" type="button" class="flex items-center gap-2 mb-4 text-sm text-theme-body hover:text-[var(--color-action-bright)]" :disabled="saving" @click="onPlatformChange('')">
          <IconChevronDown class="w-4 h-4 rotate-90" />
          {{ $t('adapter.change_platform') }}
          <span class="font-semibold">{{ localize(selectedPlatformDetails, 'display_name', form.platform) }}</span>
        </button>
        <div class="mb-4">
          <label class="block text-sm font-medium text-theme-body mb-2">
            {{ $t('adapter.modal_name_label') }}
          </label>
          <UiInput
            v-model="form.name"
            @update:model-value="nameEdited = !!String($event).trim()"
            type="text"
            class="w-full rounded-lg px-3 py-2 transition-colors"
            :placeholder="$t('adapter.name')"
          />
        </div>
        <div v-if="editMode" class="mb-4">
          <label class="block text-sm font-medium text-theme-body mb-2">
            {{ $t('adapter.modal_platform_label') }}
          </label>
          <CustomSelect
            :model-value="form.platform"
            :options="platformOptions"
            :placeholder="$t('adapter.platform_placeholder') || 'Select adapter platform...'"
            disabled
          />
        </div>
        <div class="mb-4">
          <label class="block text-sm font-medium text-theme-body mb-2">
            {{ $t('adapter.modal_desc_label') }}
          </label>
          <UiTextarea
            v-model="form.description"
            rows="2"
            class="w-full rounded-lg px-3 py-2 transition-colors resize-none"
            :placeholder="$t('adapter.modal_desc_placeholder')"
          />
        </div>
        <div class="mb-4">
          <label class="block text-sm font-medium text-theme-body mb-2">
            {{ $t('adapter.modal_status_label') }}
          </label>
          <div class="flex items-center">
            <ToggleSwitch v-model="formActive" show-state :aria-label="$t('adapter.modal_status_label')" />
          </div>
        </div>
        <div v-if="adapterSchema">
          <LoginPanel
            v-if="supportsQRCodeLogin"
            :title="$t('adapter.qrcode_login')"
            :hint="$t('adapter.qrcode_login_hint')"
            :action="['idle', 'expired', 'denied', 'error'].includes(qrLoginStatus)
              ? $t(qrLoginStatus === 'idle' ? 'adapter.qrcode_start' : 'adapter.qrcode_retry') : ''"
            @start="startQRCodeLogin"
          >
            <div v-if="qrLoginStatus === 'starting'" class="mt-4 flex items-center justify-center gap-2 py-6 text-sm text-theme-subtle">
              <span class="h-4 w-4 animate-spin rounded-full border-2 border-[var(--accent-500)] border-t-transparent"></span>
              {{ $t('adapter.qrcode_starting') }}
            </div>

            <div v-else-if="qrLoginImage" class="mt-4 flex flex-col items-center">
              <img
                :src="qrLoginImage"
                :alt="$t('adapter.qrcode_login')"
                class="h-52 w-52 rounded-lg bg-white p-2"
              />
              <p
                class="mt-2 text-center text-sm"
                :class="qrLoginStatus === 'confirmed' ? 'text-status-success' : 'text-theme-subtle'"
              >
                {{ qrLoginStatusText }}
              </p>
            </div>

            <p v-if="qrLoginMessage && qrLoginStatus !== 'confirmed'" class="mt-2 text-xs text-status-danger">
              {{ te(qrLoginMessage) ? t(qrLoginMessage) : qrLoginMessage }}
            </p>
          </LoginPanel>
          <h4 class="text-sm font-semibold text-theme-body mb-2">{{ $t('adapter.config') }}</h4>
          <ConfigForm ref="configFormRef" v-model="form.config" :schema="adapterSchema" />
        </div>
      </div>
      <template v-if="!choosingPlatform" #footer>
        <UiButton variant="secondary" @click="dialogVisible = false">
          {{ $t('adapter.modal_cancel') }}
        </UiButton>
        <UiButton :disabled="saving" @click="handleSave">
          {{ $t('adapter.modal_save') }}
        </UiButton>
      </template>
    </Modal>

    <ConfirmModal
      ref="confirmModalRef"
      :title="confirmTitle"
      :message="confirmMessage"
      :cancel-text="t('adapter.modal_cancel')"
      :confirm-text="t('adapter.delete')"
      @confirm="onConfirmDelete"
    />
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted, onBeforeUnmount, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useLocalized } from '@/composables/useLocalized'
import { useTheme } from '@/composables/useTheme'
import { notify } from '@/composables/useNotification'
import { getAvailableName } from '@/utils/availableName'
import {
  getAdapters, getAdapterPlatforms, getAdapterSchema,
  createAdapter, updateAdapter, deleteAdapter,
  startAdapterQRCodeLogin, pollAdapterQRCodeLogin, cancelAdapterQRCodeLogin,
} from '@/api/adapter'
import LoginPanel from '@/components/common/LoginPanel.vue'
import ConfigForm from '@/components/common/ConfigForm.vue'
import TypeCardPicker from '@/components/common/TypeCardPicker.vue'
import CustomSelect from '@/components/common/CustomSelect.vue'
import ConfirmModal from '@/components/common/ConfirmModal.vue'
import Modal from '@/components/common/Modal.vue'
import ToggleSwitch from '@/components/common/ToggleSwitch.vue'
import UiInput from '@/components/ui/UiInput.vue'
import UiTextarea from '@/components/ui/UiTextarea.vue'
import UiButton from '@/components/ui/UiButton.vue'
import { IconChevronDown, IconPlus, IconTerminal } from '@/components/icons'
import type { AdapterError, AdapterPlatform, AdapterResponse, QRCodeLoginStatus } from '@/types'

const { t, te } = useI18n()
const { localize } = useLocalized()
const { isDark } = useTheme()

const configFormRef = ref<InstanceType<typeof ConfigForm>>()
const confirmModalRef = ref<InstanceType<typeof ConfirmModal>>()

const errorDialogVisible = ref(false)
const selectedError = ref<AdapterError | null>(null)
let adapterRefreshTimer: ReturnType<typeof setTimeout> | null = null
let disposed = false
let adapterLoadId = 0

const adapters = ref<AdapterResponse[]>([])
const nameEdited = ref(false)
const platformSearch = ref('')
const pendingPlatform = ref('')
const loadingPlatforms = ref(false)
const platformDetails = ref<AdapterPlatform[]>([])
const dialogVisible = ref(false)
const editMode = ref(false)
const editId = ref<string | null>(null)
const adapterSchema = ref<any>(null)
const schemaLoadError = ref(false)
const saving = ref(false)
const formActive = ref(false)
type QRLoginViewStatus = 'idle' | 'starting' | QRCodeLoginStatus
const qrLoginStatus = ref<QRLoginViewStatus>('idle')
const qrLoginSessionId = ref('')
const qrLoginImage = ref('')
const qrLoginMessage = ref('')
let qrLoginPollTimer: ReturnType<typeof setTimeout> | null = null
let qrLoginRequestId = 0
let platformChangeId = 0

const confirmTitle = ref('')
const confirmMessage = ref('')
let deleteTargetId: string | null = null

const form = ref({
  name: '',
  platform: '',
  description: '',
  config: {} as Record<string, any>,
})

const choosingPlatform = computed(() => !editMode.value && !form.value.platform)
const selectedPlatformDetails = computed(() =>
  platformDetails.value.find(item => item.id === form.value.platform)
)
const supportsQRCodeLogin = computed(() =>
  selectedPlatformDetails.value?.login_method === 'qrcode'
)
const qrLoginStatusText = computed(() => {
  switch (qrLoginStatus.value) {
    case 'starting': return t('adapter.qrcode_starting')
    case 'pending': return t('adapter.qrcode_pending')
    case 'confirmed': return t('adapter.qrcode_confirmed')
    case 'expired': return t('adapter.qrcode_expired')
    case 'denied': return t('adapter.qrcode_denied')
    case 'error': return t('adapter.qrcode_failed')
    default: return ''
  }
})
const platformOptions = computed(() =>
  platformDetails.value.map(platform => ({
    value: platform.id,
    label: localize(platform, 'display_name', platform.id),
    icon: platform.icon || null,
    iconDark: platform.icon_dark || null,
  }))
)

function adapterIcon(adapter: AdapterResponse): string | undefined {
  return isDark.value
    ? adapter.platform_icon_dark || adapter.platform_icon || undefined
    : adapter.platform_icon || undefined
}

function clearQRCodeLoginTimer() {
  if (qrLoginPollTimer) {
    clearTimeout(qrLoginPollTimer)
    qrLoginPollTimer = null
  }
}

function qrLoginErrorMessage(error: any): string {
  return error?.response?.data?.detail || error?.message || t('adapter.qrcode_failed')
}

async function disposeQRCodeLogin() {
  const sessionId = qrLoginSessionId.value
  ++qrLoginRequestId
  clearQRCodeLoginTimer()
  qrLoginSessionId.value = ''
  qrLoginImage.value = ''
  qrLoginMessage.value = ''
  qrLoginStatus.value = 'idle'
  if (sessionId) {
    try {
      await cancelAdapterQRCodeLogin(sessionId)
    } catch {
      // The server may already have expired the session.
    }
  }
}

function scheduleQRCodeLoginPoll(requestId: number, intervalSeconds: number) {
  clearQRCodeLoginTimer()
  qrLoginPollTimer = setTimeout(() => {
    void pollQRCodeLogin(requestId, intervalSeconds)
  }, Math.max(intervalSeconds, 1) * 1000)
}

async function pollQRCodeLogin(requestId: number, intervalSeconds: number) {
  const sessionId = qrLoginSessionId.value
  if (!sessionId || requestId !== qrLoginRequestId) return
  try {
    const res = await pollAdapterQRCodeLogin(sessionId)
    if (requestId !== qrLoginRequestId) return
    const result = res.data
    qrLoginStatus.value = result.status
    qrLoginMessage.value = result.message || ''
    if (result.status === 'confirmed') {
      form.value.config = {
        ...form.value.config,
        ...(result.config_patch || {}),
      }
      notify(t('adapter.qrcode_confirmed'), 'success')
      return
    }
    if (result.status === 'pending') {
      scheduleQRCodeLoginPoll(requestId, intervalSeconds)
    }
  } catch (error: any) {
    if (requestId !== qrLoginRequestId) return
    qrLoginStatus.value = 'error'
    qrLoginMessage.value = qrLoginErrorMessage(error)
  }
}

async function startQRCodeLogin() {
  const platform = form.value.platform
  if (!platform || !supportsQRCodeLogin.value) return
  await disposeQRCodeLogin()
  const requestId = ++qrLoginRequestId
  qrLoginStatus.value = 'starting'
  try {
    const res = await startAdapterQRCodeLogin(platform, form.value.config)
    if (requestId !== qrLoginRequestId) {
      await cancelAdapterQRCodeLogin(res.data.session_id)
      return
    }
    qrLoginSessionId.value = res.data.session_id
    qrLoginImage.value = res.data.qrcode_image
    qrLoginStatus.value = res.data.status
    scheduleQRCodeLoginPoll(requestId, res.data.poll_interval)
  } catch (error: any) {
    if (requestId !== qrLoginRequestId) return
    qrLoginStatus.value = 'error'
    qrLoginMessage.value = qrLoginErrorMessage(error)
  }
}

async function loadAdapters(silent = false) {
  const requestId = ++adapterLoadId
  try {
    const res = await getAdapters()
    if (disposed || requestId !== adapterLoadId) return
    adapters.value = Array.isArray(res.data) ? res.data : []
  } catch (e) {
    if (disposed || requestId !== adapterLoadId) return
    if (!silent) notify(t('adapter.load_failed'), 'error')
    console.error('Failed to load adapters:', e)
  }
}

async function loadPlatforms() {
  if (loadingPlatforms.value || platformDetails.value.length) return
  loadingPlatforms.value = true
  try {
    const { data } = await getAdapterPlatforms(true)
    platformDetails.value = Array.isArray(data) ? data : []
  } catch (e) {
    notify(t('adapter.platform_load_failed'), 'error')
    console.error('Failed to load platforms:', e)
  } finally {
    loadingPlatforms.value = false
  }
}

function localizePlatform(
  displayName: string,
  locales: Record<string, Record<string, string>>,
  fallback: string,
) {
  return localize({ display_name: displayName, locales }, 'display_name', fallback)
}

function openCreateDialog() {
  void disposeQRCodeLogin()
  editMode.value = false
  editId.value = null
  form.value = { name: '', platform: '', description: '', config: {} }
  formActive.value = false
  adapterSchema.value = null
  schemaLoadError.value = false
  ++platformChangeId
  dialogVisible.value = true
  nameEdited.value = false
  platformSearch.value = ''
  pendingPlatform.value = ''
  void loadPlatforms()
}

async function openEditDialog(adapter: AdapterResponse) {
  editMode.value = true
  editId.value = adapter.id
  form.value = {
    name: adapter.name,
    platform: adapter.platform,
    description: adapter.description || '',
    config: deepClone(adapter.config || {}),
  }
  formActive.value = adapter.status === 'active'
  adapterSchema.value = null
  schemaLoadError.value = false
  ++platformChangeId
  dialogVisible.value = true
  void loadPlatforms()
  void onPlatformChange(adapter.platform)
}

function deepClone<T>(obj: T): T {
  try {
    return structuredClone(obj)
  } catch {
    return JSON.parse(JSON.stringify(obj))
  }
}

async function onPlatformChange(platform: string) {
  if (platform && pendingPlatform.value === platform) return
  const requestId = ++platformChangeId
  pendingPlatform.value = platform
  void disposeQRCodeLogin()
  adapterSchema.value = null
  schemaLoadError.value = false
  if (!platform) {
    form.value.platform = ''
    form.value.config = {}
    return
  }

  try {
    const { data } = await getAdapterSchema(platform)
    if (requestId !== platformChangeId || !dialogVisible.value || disposed) return
    if (!data) {
      schemaLoadError.value = true
      return
    }
    if (!editMode.value) {
      form.value.platform = platform
      if (!nameEdited.value) {
        form.value.name = getAvailableName(platform.replace(/:/g, '-'), adapters.value.map(adapter => adapter.name))
      }
    }
    adapterSchema.value = data
  } catch {
    if (requestId === platformChangeId) schemaLoadError.value = true
  } finally {
    if (requestId === platformChangeId) {
      pendingPlatform.value = ''
      if (schemaLoadError.value && dialogVisible.value && !disposed) notify(t('adapter.schema_load_failed'), 'error')
    }
  }
}

async function handleSave() {
  const trimmedName = form.value.name?.trim()
  const trimmedPlatform = form.value.platform?.trim()
  if (!trimmedName || !trimmedPlatform) {
    notify(t('adapter.form_incomplete'), 'warning')
    return
  }
  if (adapterSchema.value === null || schemaLoadError.value) {
    notify(t('adapter.schema_load_failed'), 'error')
    return
  }
  if (!configFormRef.value) {
    notify(t('adapter.form_incomplete'), 'warning')
    return
  }
  const validateRes = configFormRef.value.validate()
  if (!validateRes.valid) {
    notify(validateRes.message || t('configform.invalid_json'), 'error')
    return
  }
  saving.value = true
  const payload = {
    name: trimmedName,
    platform: trimmedPlatform,
    status: formActive.value ? 'active' : 'inactive',
    description: form.value.description?.trim() || '',
    config: form.value.config,
  }
  try {
    if (editMode.value && editId.value) {
      await updateAdapter(editId.value, payload)
    } else {
      await createAdapter(payload)
    }
    dialogVisible.value = false
    notify(t('adapter.save_success'), 'success')
    await loadAdapters()
  } catch (error: any) {
    notify(t('adapter.save_failed') + (error?.message ? ': ' + error.message : ''), 'error')
  } finally {
    saving.value = false
  }
}

async function toggleStatus(adapter: AdapterResponse) {
  const newStatus = adapter.status === 'active' ? 'inactive' : 'active'
  try {
    await updateAdapter(adapter.id, {
      name: adapter.name,
      platform: adapter.platform,
      status: newStatus,
      description: adapter.description || '',
      config: adapter.config || {},
    })
    notify(t('adapter.status_updated'), 'success')
    await loadAdapters()
  } catch (error: any) {
    notify(t('adapter.status_update_failed') + (error?.message ? ': ' + error.message : ''), 'error')
  }
}

function handleDelete(id: string) {
  deleteTargetId = id
  confirmTitle.value = t('adapter.delete_confirm_title')
  confirmMessage.value = t('adapter.delete_confirm_message')
  confirmModalRef.value?.open()
}

async function onConfirmDelete() {
  if (!deleteTargetId) return
  const id = deleteTargetId
  deleteTargetId = null
  try {
    await deleteAdapter(id)
    notify(t('adapter.delete_success'), 'success')
    await loadAdapters()
  } catch (error: any) {
    notify(t('adapter.delete_failed') + (error?.message ? ': ' + error.message : ''), 'error')
  }
}

watch(dialogVisible, (visible) => {
  if (!visible) {
    ++platformChangeId
    pendingPlatform.value = ''
    void disposeQRCodeLogin()
  }
})

async function refreshAdapters() {
  await loadAdapters(true)
  if (!disposed) adapterRefreshTimer = setTimeout(refreshAdapters, 5000)
}

onBeforeUnmount(() => {
  disposed = true
  if (adapterRefreshTimer) clearTimeout(adapterRefreshTimer)
  void disposeQRCodeLogin()
})
onMounted(() => {
  void loadAdapters().then(() => {
    if (!disposed) adapterRefreshTimer = setTimeout(refreshAdapters, 5000)
  })
})
</script>
