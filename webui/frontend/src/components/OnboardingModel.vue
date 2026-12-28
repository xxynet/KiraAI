<template>
  <section class="min-h-0 space-y-5 overflow-y-auto px-1 py-1 text-sm text-theme-body">
    <div class="space-y-4 rounded-xl border border-divider p-4">
      <div class="flex items-center justify-between gap-2">
        <label id="setup-provider" class="font-medium">{{ t('provider.title') }}</label>
        <div v-if="!editingId && !loadFailed" class="flex flex-wrap gap-2">
          <UiButton v-if="selected" variant="secondary" :disabled="locked" @click="editProvider(selected)">
            {{ t('onboarding.edit_provider') }}
          </UiButton>
          <UiButton variant="secondary" :disabled="locked" @click="createModal?.open()">{{ t('provider.add') }}</UiButton>
        </div>
      </div>
      <UiButton v-if="loadFailed && !busy" variant="secondary" @click="initialize">{{ t('common.refresh') }}</UiButton>
      <template v-else-if="editingId">
          <label class="space-y-2">
            <span class="block">{{ t('provider.modal_name_label') }}</span>
            <UiInput v-model="name" class="w-full rounded-lg px-3 py-2" :disabled="locked || !type" />
          </label>
        <fieldset v-if="schema" :key="type" :disabled="!!busy">
          <ProviderOAuthLogin v-if="schema.login_method === 'oauth'" v-model="config" v-model:busy="loginBusy"
            :provider-type="type" :login-ui="schema.login_ui" />
          <ConfigForm ref="form" v-model="config" :schema="schema" />
        </fieldset>
        <div class="flex justify-end gap-2">
          <UiButton variant="secondary" :disabled="locked" @click="cancelForm">
            {{ t('provider.cancel') }}
          </UiButton>
          <UiButton :disabled="locked || !schema || !name.trim() || loginRequired" @click="saveProvider">
            {{ t('provider.save') }}
          </UiButton>
        </div>
      </template>
      <CustomSelect v-else-if="providers.length" :model-value="providerId" :options="providerOptions" aria-labelledby="setup-provider"
        :disabled="locked" :placeholder="t('provider.select_provider')" @update:model-value="selectProvider" />
      <p v-else-if="!busy" class="text-theme-subtle">{{ t('provider.no_providers') }}</p>
      <ProviderCreateModal ref="createModal" :providers="allProviders" model-type="llm" @created="onCreated" />
    </div>

    <div v-if="!editingId && selected" class="space-y-3 rounded-xl border border-divider p-4">
      <div class="flex flex-wrap items-center justify-between gap-2">
        <label id="setup-model" class="font-medium">{{ t('onboarding.chat_model') }}</label>
        <UiButton variant="secondary" :disabled="locked" @click="fetchModels">{{ t('provider.fetch_remote_models') }}</UiButton>
      </div>
      <CustomSelect v-if="options.length" v-model="choice" :disabled="locked" aria-labelledby="setup-model"
        :options="[...options, { value: '', label: t('onboarding.manual_model') }]" :placeholder="t('onboarding.manual_model')" />
      <UiInput v-if="!choice" v-model="manual" class="w-full rounded-lg px-3 py-2" :disabled="locked"
        aria-labelledby="setup-model" :placeholder="t('provider.model_name')" />
      <div class="flex flex-wrap items-center gap-3">
        <UiButton variant="secondary" :disabled="locked || !modelName" @click="testConnection">{{ t('onboarding.test_connection') }}</UiButton>
        <span v-if="success" role="status" class="text-status-success">{{ success }}</span>
      </div>
      <p class="text-xs text-theme-subtle">{{ t('onboarding.test_hint') }}</p>
    </div>
    <p v-if="busy" role="status" class="flex items-center gap-2"><IconSpinner class="h-4 w-4 animate-spin" />{{ busy }}</p>
    <p v-if="error" role="alert" class="break-words text-status-danger">{{ error }}</p>
    <div class="flex items-center justify-between gap-2">
      <UiButton variant="secondary" class="w-28 sm:w-32" :disabled="locked" @click="emit('back')">{{ t('onboarding.back') }}</UiButton>
      <UiButton class="w-28 sm:w-32" :disabled="locked || !!editingId" @click="saveDefault">
        {{ t('onboarding.next') }}
      </UiButton>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import axios from 'axios'
import { getConfiguration, saveConfiguration } from '@/api/config'
import { addModel, fetchRemoteModels, getProviders, getProviderSchema, healthCheck, updateProvider } from '@/api/provider'
import type { ProviderResponse, RemoteModelInfo, ConfiguredModel } from '@/types'
import ProviderCreateModal from '@/components/ProviderCreateModal.vue'
import UiButton from '@/components/ui/UiButton.vue'
import UiInput from '@/components/ui/UiInput.vue'
import CustomSelect from '@/components/common/CustomSelect.vue'
import ConfigForm from '@/components/common/ConfigForm.vue'
import ProviderOAuthLogin from '@/components/ProviderOAuthLogin.vue'
import { IconSpinner } from '@/components/icons'

const emit = defineEmits<{ back: []; next: [] }>()
const { t } = useI18n()
const createModal = ref<InstanceType<typeof ProviderCreateModal>>()
const busy = ref('')
const loginBusy = ref(false)
const locked = computed(() => !!busy.value || loginBusy.value)
const error = ref('')
const success = ref('')
const loadFailed = ref(false)
const allProviders = ref<ProviderResponse[]>([])
const providers = computed(() => allProviders.value.filter(p => p.status === 'active' && p.supported_model_types.includes('llm')))
const providerOptions = computed(() => providers.value.map(p => ({ label: p.name, value: p.id, icon: p.type_icon, iconDark: p.type_icon_dark })))
const editingId = ref('')
const type = ref('')
const name = ref('')
const config = ref<Record<string, unknown>>({})
const schema = ref<Record<string, any>>()
const form = ref<InstanceType<typeof ConfigForm>>()
const loginRequired = computed(() => {
  const key = schema.value?.login_ui?.required_field
  return !!key && !config.value[key]
})
const savedDefault = ref('')
const providerId = ref('')
const selected = computed(() => providers.value.find(p => p.id === providerId.value))
const models = computed<Record<string, ConfiguredModel>>(() => selected.value?.model_config.llm ?? {})
const remote = ref<RemoteModelInfo[]>([])
const choice = ref('')
const manual = ref('')
const modelName = computed(() => choice.value || manual.value.trim())
const options = computed(() => {
  const names = new Set(Object.values(models.value).map(m => m.model_name))
  for (const model of remote.value) names.add(model.id)
  return [...names].map(value => ({ value, label: value }))
})

function resetFeedback() {
  success.value = ''
  error.value = ''
}
watch([choice, manual], resetFeedback, { flush: 'sync' })

async function run(label: string, task: () => Promise<void>) {
  if (locked.value) return
  resetFeedback()
  busy.value = label
  try {
    await task()
  } catch (e) {
    const detail = axios.isAxiosError(e) && e.response?.data?.detail
    error.value = typeof detail === 'string' ? detail : e instanceof Error ? e.message : t('onboarding.save_error')
  } finally {
    busy.value = ''
  }
}

function initialize() {
  return run(t('provider.schema_loading'), async () => {
    loadFailed.value = true
    const [list, current] = await Promise.all([getProviders(), getConfiguration()])
    allProviders.value = list.data
    savedDefault.value = current.data.configuration.models?.default_llm || ''
    const [id] = savedDefault.value.split(':')
    const initial = id ? providers.value.find(p => p.id === id) : providers.value[0]
    if (initial) selectProvider(initial.id)
    loadFailed.value = false
  })
}
onMounted(initialize)

function selectProvider(id: string) {
  providerId.value = id
  remote.value = []
  manual.value = ''
  const [savedProvider, savedModel] = savedDefault.value.split(':')
  const current = id === savedProvider ? models.value[savedModel]?.model_name : undefined
  choice.value = current ?? (savedDefault.value ? '' : Object.values(models.value)[0]?.model_name ?? '')
  resetFeedback()
}

function onCreated(provider: ProviderResponse) {
  allProviders.value.push(provider)
  if (provider.status === 'active') selectProvider(provider.id)
  else editProvider(provider)
}

function cancelForm() {
  resetFeedback()
  editingId.value = type.value = name.value = ''
  config.value = {}
  schema.value = undefined
}

function editProvider(provider: ProviderResponse) {
  return run(t('provider.schema_loading'), async () => {
    const { data } = await getProviderSchema(provider.type)
    type.value = provider.type
    editingId.value = provider.id
    config.value = JSON.parse(JSON.stringify(provider.config))
    schema.value = data
    name.value = provider.name
  })
}

function saveProvider() {
  return run(t('onboarding.saving'), async () => {
    const result = form.value?.validate()
    if (result && !result.valid) throw new Error(result.message || t('configform.invalid_json'))
    const payload = { name: name.value.trim(), type: type.value, status: 'active' as const, config: config.value }
    const { data } = await updateProvider(editingId.value, payload)
    allProviders.value = allProviders.value.map(p => p.id === data.id ? data : p)
    if (data.status !== 'active') throw new Error(t('provider.enable_failed'))
    const previous = providerId.value === data.id ? modelName.value : ''
    selectProvider(data.id)
    if (previous) {
      choice.value = options.value.some(o => o.value === previous) ? previous : ''
      manual.value = previous
    }
    cancelForm()
  })
}

function fetchModels() {
  return run(t('provider.fetch_remote_loading'), async () => {
    const { data } = await fetchRemoteModels(providerId.value)
    remote.value = data.models
    if (choice.value && !options.value.some(option => option.value === choice.value)) {
      manual.value = choice.value
      choice.value = ''
    }
    if (!remote.value.length) throw new Error(t('onboarding.no_remote'))
    if (!savedDefault.value && !modelName.value) choice.value = remote.value[0].id
  })
}

async function ensureModel() {
  const [savedProvider, savedModel] = savedDefault.value.split(':')
  if (providerId.value === savedProvider && models.value[savedModel]?.model_name === modelName.value) return savedModel
  const existing = Object.entries(models.value).find(([, m]) => m.model_name === modelName.value)
  if (existing) return existing[0]
  const provider = selected.value!
  const metadata = remote.value.find(m => m.id === modelName.value)?.metadata
  const entry = { model_name: modelName.value, config: {}, metadata }
  const { data } = await addModel(provider.id, { ...entry, model_type: 'llm' })
  provider.model_config.llm ??= {}
  provider.model_config.llm[data.model_id] = entry
  choice.value = entry.model_name
  return data.model_id as string
}

function testConnection() {
  return run(t('onboarding.testing'), async () => {
    const id = await ensureModel()
    const { data } = await healthCheck(providerId.value, 'llm', id)
    if (!data.success) throw new Error(data.error || t('provider.health_check_failed'))
    success.value = t('provider.health_check_success', { latency: data.latency })
  })
}

function saveDefault() {
  if (!selected.value || !modelName.value) return emit('next')
  return run(t('onboarding.saving'), async () => {
    const id = await ensureModel()
    const reference = providerId.value + ':' + id
    if (savedDefault.value === reference) return emit('next')
    const { data } = await getConfiguration()
    const defaults = data.configuration.models
    if (defaults.default_llm !== reference) {
      await saveConfiguration({ models: { ...defaults, default_llm: reference } })
    }
    savedDefault.value = reference
    emit('next')
  })
}
</script>
