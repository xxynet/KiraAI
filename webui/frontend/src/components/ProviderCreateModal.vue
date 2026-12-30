<template>
  <Modal :close-disabled="creating" v-model="createDialogVisible" :content-class="createForm.type ? 'max-w-md' : 'max-w-3xl'" :title="$t('provider.add')">
    <TypeCardPicker
      v-if="!createForm.type"
      v-model="providerSearch"
      :types="providerTypes"
      :loading="loadingTypes"
      :pending="createDialogVisible ? pendingCreateType : ''"
      :placeholder="$t('provider.search_type')"
      :empty-text="$t('provider.no_matching_types')"
      @select="onCreateTypeChange"
    >
      <template #fallback><IconCpu class="w-6 h-6 text-theme-subtle" /></template>
    </TypeCardPicker>
    <div v-else class="px-6 py-4 flex-1 overflow-y-auto">
      <button type="button" class="flex items-center gap-2 mb-4 text-sm text-theme-body hover:text-[var(--color-action-bright)]" :disabled="creating || creatingLogin" @click="onCreateTypeChange('')">
        <IconChevronDown class="w-4 h-4 rotate-90" />
        {{ $t('provider.change_type') }}
        <span class="font-semibold">{{ localize(selectedCreateType, 'display_name', createForm.type) }}</span>
      </button>
      <div class="mb-4">
        <label class="block text-sm font-medium text-theme-body mb-2">{{ $t('provider.name') }}</label>
        <UiInput :model-value="createForm.name" @update:modelValue="onCreateNameInput" type="text" class="w-full rounded-lg px-3 py-2" :placeholder="$t('provider.name_placeholder') || 'Enter provider name...'" />
      </div>
      <div v-if="createSchema">
        <ProviderOAuthLogin
          v-if="createDialogVisible && createSchema.login_method === 'oauth'"
          :key="createForm.type"
          v-model="createForm.config"
          v-model:busy="creatingLogin"
          :provider-type="createForm.type"
          :login-ui="createSchema.login_ui"
        />
        <ConfigForm ref="createConfigFormRef" v-model="createForm.config" :schema="createSchema" />
      </div>
    </div>
    <template v-if="createForm.type" #footer>
      <UiButton variant="secondary" :disabled="creating" @click="createDialogVisible = false">{{ $t('provider.cancel') }}</UiButton>
      <UiButton :disabled="creatingLogin || creating || !createSchema || loginRequired" :dim-when-disabled="false" @click="handleCreate">{{ $t('provider.save') }}</UiButton>
    </template>
  </Modal>
</template>

<script setup lang="ts">
import { computed, ref, toRef } from 'vue'
import { useI18n } from 'vue-i18n'
import { useLocalized } from '@/composables/useLocalized'
import { notify } from '@/composables/useNotification'
import { getAvailableName } from '@/utils/availableName'
import { getProviderTypes, getProviderSchema, createProvider } from '@/api/provider'
import type { ProviderType, ProviderResponse } from '@/types'
import { IconCpu, IconChevronDown } from '@/components/icons'
import ProviderOAuthLogin from '@/components/ProviderOAuthLogin.vue'
import TypeCardPicker from '@/components/common/TypeCardPicker.vue'
import ConfigForm from '@/components/common/ConfigForm.vue'
import Modal from '@/components/common/Modal.vue'
import UiButton from '@/components/ui/UiButton.vue'
import UiInput from '@/components/ui/UiInput.vue'

const props = defineProps<{ providers: ProviderResponse[]; modelType?: string }>()
const emit = defineEmits<{ created: [provider: ProviderResponse] }>()
const providers = toRef(props, 'providers')
const { t } = useI18n()
const { localize } = useLocalized()
const createConfigFormRef = ref<InstanceType<typeof ConfigForm>>()
const creatingLogin = ref(false)
const providerTypes = ref<ProviderType[]>([])
let createTypeChangeId = 0

// Create provider
const createDialogVisible = ref(false)
const createForm = ref({ name: '', nameEdited: false, type: '', config: {} as Record<string, any> })
const createSchema = ref<any>(null)
const pendingCreateType = ref('')
const providerSearch = ref('')
const loadingTypes = ref(false)
const selectedCreateType = computed(() => providerTypes.value.find(type => type.id === createForm.value.type))
const loginRequired = computed(() => {
  const field = createSchema.value?.login_ui?.required_field
  return !!field && !createForm.value.config[field]
})
const creating = ref(false)

function openCreateDialog() {
  pendingCreateType.value = ''
  providerSearch.value = ''
  ++createTypeChangeId
  createForm.value = { name: '', nameEdited: false, type: '', config: {} }
  createSchema.value = null
  createDialogVisible.value = true
  if (!providerTypes.value.length && !loadingTypes.value) {
    loadingTypes.value = true
    getProviderTypes(true, props.modelType).then(res => { providerTypes.value = res.data }).catch(() => {
      notify(t('provider.load_types_failed'), 'error')
    }).finally(() => { loadingTypes.value = false })
  }
}

function onCreateNameInput(value: string | number) {
  createForm.value.name = String(value)
  createForm.value.nameEdited = !!createForm.value.name.trim()
}

async function onCreateTypeChange(type: string) {
  if (type && pendingCreateType.value === type) return
  const requestId = ++createTypeChangeId
  pendingCreateType.value = type
  if (type) {
    try {
      const { data } = await getProviderSchema(type)
      if (requestId !== createTypeChangeId || !createDialogVisible.value) return
      if (!data) {
        notify(t('provider.schema_error'), 'error')
        return
      }
      createSchema.value = data
    } catch {
      if (requestId === createTypeChangeId && createDialogVisible.value) {
        notify(t('provider.schema_error'), 'error')
      }
      return
    } finally {
      if (requestId === createTypeChangeId) pendingCreateType.value = ''
    }
  } else {
    createSchema.value = null
  }

  const form = createForm.value
  form.type = type
  form.config = {}
  if (!form.nameEdited) {
    const providerType = providerTypes.value.find(item => item.id === type)
    const baseName = localize(providerType, 'display_name', type).trim() || type
    form.name = type ? getAvailableName(baseName, providers.value.map(provider => provider.name)) : ''
  }
}

async function handleCreate() {
  const name = createForm.value.name.trim()
  const type = createForm.value.type.trim()
  if (!name || !type || !createSchema.value || loginRequired.value) {
    notify(t('provider.fill_required_fields'), 'warning')
    return
  }
  const validateRes = createConfigFormRef.value?.validate()
  if (validateRes && !validateRes.valid) {
    notify(validateRes.message || t('configform.invalid_json'), 'error')
    return
  }
  creating.value = true
  try {
    const { data } = await createProvider({
      name,
      type,
      status: 'active',
      config: createForm.value.config,
    })
    createDialogVisible.value = false
    if (data.status === 'active') notify(t('provider.create_success'), 'success')
    else notify(t('provider.enable_failed'), 'error')
    emit('created', data)
  } catch (error: any) {
    notify(t('provider.create_failed') + (error?.message ? ': ' + error.message : ''), 'error')
  } finally {
    creating.value = false
  }
}

defineExpose({ open: openCreateDialog })
</script>
