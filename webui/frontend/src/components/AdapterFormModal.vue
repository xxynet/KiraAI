<template>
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
</template>

<script setup lang="ts">
import { ref, computed, onBeforeUnmount, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useLocalized } from '@/composables/useLocalized'
import { notify } from '@/composables/useNotification'
import { getAvailableName } from '@/utils/availableName'
import {
  getAdapterPlatforms, getAdapterSchema,
  createAdapter, updateAdapter,
  startAdapterQRCodeLogin, pollAdapterQRCodeLogin, cancelAdapterQRCodeLogin,
} from '@/api/adapter'
import LoginPanel from '@/components/common/LoginPanel.vue'
import ConfigForm from '@/components/common/ConfigForm.vue'
import TypeCardPicker from '@/components/common/TypeCardPicker.vue'
import CustomSelect from '@/components/common/CustomSelect.vue'
import Modal from '@/components/common/Modal.vue'
import ToggleSwitch from '@/components/common/ToggleSwitch.vue'
import UiInput from '@/components/ui/UiInput.vue'
import UiTextarea from '@/components/ui/UiTextarea.vue'
import UiButton from '@/components/ui/UiButton.vue'
import { IconChevronDown, IconTerminal } from '@/components/icons'
import type { AdapterPlatform, AdapterResponse, QRCodeLoginStatus } from '@/types'

const { t, te } = useI18n()
const { localize } = useLocalized()

const configFormRef = ref<InstanceType<typeof ConfigForm>>()

const props = defineProps<{ adapters: AdapterResponse[] }>()
const emit = defineEmits<{ saved: [] }>()
let disposed = false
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
        form.value.name = getAvailableName(platform.replace(/:/g, '-'), props.adapters.map(adapter => adapter.name))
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
    emit('saved')
  } catch (error: any) {
    notify(t('adapter.save_failed') + (error?.message ? ': ' + error.message : ''), 'error')
  } finally {
    saving.value = false
  }
}

watch(dialogVisible, (visible) => {
  if (!visible) {
    ++platformChangeId
    pendingPlatform.value = ''
    void disposeQRCodeLogin()
  }
})

onBeforeUnmount(() => {
  disposed = true
  void disposeQRCodeLogin()
})

defineExpose({ openCreateDialog, openEditDialog })
</script>
