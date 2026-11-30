<template>
  <div class="flex flex-col md:flex-row gap-6 md:h-[calc(100vh-8rem)]">
    <!-- Left: Provider List -->
    <div class="w-full md:w-1/3 max-h-64 md:max-h-none bg-white rounded-lg shadow p-6 flex flex-col overflow-hidden">
      <div class="flex justify-between items-center mb-6 flex-shrink-0">
        <h3 class="text-lg font-semibold text-theme-strong">
          {{ $t('pages.provider.title') }}
        </h3>
        <button class="bg-[var(--color-button-primary-bg)] text-[var(--color-button-primary-text)] px-3 py-2 rounded-lg hover:bg-[var(--color-button-primary-hover-bg)] transition-colors flex items-center" @click="openCreateDialog">
          <IconPlus class="w-5 h-5" />
          <span class="ml-1">{{ $t('provider.add_short') }}</span>
        </button>
      </div>

      <div v-if="providers.length === 0" class="flex justify-center items-center py-12 flex-1">
        <div class="text-center">
          <IconCpu class="w-16 h-16 text-theme-faint mx-auto mb-4" />
          <p class="text-theme-subtle text-sm">{{ $t('provider.no_providers') }}</p>
        </div>
      </div>

      <div v-else class="space-y-2 overflow-y-auto flex-1">
          <div
            v-for="provider in providers"
            :key="provider.id"
            class="provider-item flex items-center p-3 rounded-lg cursor-pointer transition-colors hover:bg-gray-100"
            :class="{ 'bg-blue-50 border border-blue-200': selectedId === provider.id, 'border border-transparent': selectedId !== provider.id }"
            @click="selectProvider(provider.id)"
          >
            <div class="mr-3">
              <img
                v-if="providerIcon(provider)"
                :src="providerIcon(provider)"
                :alt="''"
                class="w-5 h-5 object-contain"
              />
              <IconCpu v-else class="w-5 h-5 text-theme-subtle" />
            </div>
            <div class="flex-1 min-w-0">
              <div class="text-sm font-medium text-theme-high truncate">{{ provider.name }}</div>
              <div class="text-xs text-theme-subtle">{{ localizeProviderType(provider) }}</div>
            </div>
            <span class="px-2 py-1 text-xs rounded-full" :class="provider.status === 'active' ? 'bg-green-100 text-green-800 dark:bg-green-900 dark:text-green-200' : 'bg-gray-100 text-theme-strong dark:bg-gray-700'">
              {{ $t(`provider.${provider.status}`) }}
            </span>
          </div>
        </div>
    </div>

    <!-- Right: Provider Config Panel -->
    <div class="w-full md:w-2/3 bg-white rounded-lg shadow p-6 flex flex-col">
      <div v-if="!selectedId" class="flex justify-center items-center flex-1">
        <div class="text-center">
          <IconCpu class="w-16 h-16 text-theme-faint mx-auto mb-4" />
          <p class="text-theme-subtle">{{ $t('provider.select_provider') }}</p>
          <button
            class="mt-4 text-sm text-blue-600 dark:text-blue-400 hover:underline"
            @click="goToModelConfig"
          >
            {{ $t('provider.go_to_model_config') }}
          </button>
        </div>
      </div>

      <div v-else class="flex flex-col flex-1 overflow-y-auto pr-2">
        <div class="border-b border-gray-200 dark:border-gray-700 pb-4 mb-6">
          <h3 class="text-xl font-semibold text-theme-strong truncate">{{ selectedProvider?.name }}</h3>
          <p class="text-sm text-theme-subtle mt-1 truncate">{{ selectedProvider && localizeProviderType(selectedProvider) }}</p>
        </div>

        <!-- Provider Config Fields -->
        <div class="space-y-4 mb-6">
          <div class="mb-4">
            <label class="block text-sm font-medium text-theme-body mb-2">{{ $t('provider.name') }}</label>
            <UiInput v-model="providerName" class="w-full rounded-lg px-3 py-2 transition-colors" />
          </div>
          <div v-if="providerSchema && Object.keys(providerSchema.provider_config || providerSchema).length > 0">
            <ConfigForm
              ref="configFormRef"
              v-model="providerConfigValues"
              :schema="providerSchema"
            />
          </div>
          <div v-else-if="schemaError" class="text-red-500 dark:text-red-400 py-2">{{ $t('provider.schema_error') }}</div>
          <div v-else-if="schemaLoading" class="text-center text-theme-subtle py-4">{{ $t('provider.schema_loading') }}</div>
          <div v-else class="text-theme-subtle py-2">{{ $t('provider.schema_none') }}</div>
          <div class="flex justify-end space-x-3 pt-2">
            <button class="bg-[var(--color-button-primary-bg)] text-[var(--color-button-primary-text)] px-3 py-2 rounded-lg hover:bg-[var(--color-button-primary-hover-bg)] transition-colors flex items-center disabled:opacity-50" :disabled="saving || schemaError || (!!selectedId && togglingIds.has(selectedId))" @click="saveProviderConfig">
              {{ $t('provider.save') }}
            </button>
            <button
              v-if="selectedProvider"
              type="button"
              class="text-white px-3 py-2 rounded-lg transition-colors flex items-center disabled:opacity-50"
              :class="selectedProvider.status === 'active' ? 'bg-amber-600 hover:bg-amber-700' : 'bg-green-600 hover:bg-green-700'"
              :disabled="saving || togglingIds.has(selectedProvider.id)"
              @click="toggleProviderStatus(selectedProvider, selectedProvider.status !== 'active')"
            >
              {{ $t(selectedProvider.status === 'active' ? 'provider.disable' : 'provider.enable') }}
            </button>
            <button class="bg-red-600 text-white px-3 py-2 rounded-lg hover:bg-red-700 transition-colors flex items-center" @click="handleDelete">
              {{ $t('provider.delete') }}
            </button>
          </div>
        </div>

        <!-- Model Groups -->
        <div v-if="selectedProvider?.supported_model_types?.length" class="space-y-3">
          <h4 class="text-sm font-semibold text-theme-body mb-3">{{ $t('provider.model_groups') }}</h4>
          <div
            v-for="modelType in selectedProvider.supported_model_types"
            :key="modelType"
            class="border border-gray-200 dark:border-gray-700 rounded-lg overflow-hidden"
          >
            <div
              class="flex items-center justify-between px-4 py-3 bg-gray-50 dark:bg-gray-800 cursor-pointer hover:bg-gray-100 dark:hover:bg-gray-700 transition-colors"
              @click="toggleModelGroup(modelType)"
            >
              <div class="flex items-center">
                <IconChevronDown class="w-5 h-5 text-theme-subtle mr-2 transition-transform duration-200" :class="{ 'rotate-180': activeModelGroups.includes(modelType) }" />
                <span class="font-medium text-theme-body">{{ $t(`provider.model_group_${modelType}`) }}</span>
              </div>
              <div class="flex items-center gap-1">
                <button class="p-1 text-blue-600 dark:text-blue-400 hover:text-blue-800 dark:hover:text-blue-300 transition-colors" @click.stop="openAddModelDialog(modelType)">
                  <IconPlus class="w-5 h-5" />
                </button>
                <button class="p-1 text-green-600 dark:text-green-400 hover:text-green-800 dark:hover:text-green-300 transition-colors disabled:opacity-50" :disabled="selectedProvider.status !== 'active'" :title="$t('provider.fetch_remote_models')" @click.stop="openFetchRemoteModels(modelType)">
                  <IconRefresh class="w-5 h-5" />
                </button>
              </div>
            </div>
            <div v-show="activeModelGroups.includes(modelType)" class="px-4 py-3 bg-white dark:bg-gray-900">
              <div v-if="providerModels[modelType] && Object.keys(providerModels[modelType]).length" class="space-y-2">
                <div
                  v-for="(modelConfig, modelId) in providerModels[modelType]"
                  :key="modelId"
                  class="flex items-center justify-between py-1 border-b border-gray-100 dark:border-gray-800 last:border-b-0"
                >
                  <span class="flex-1 text-sm text-theme-strong">{{ modelConfig.model_name }}</span>
                  <div class="flex items-center space-x-2">
                    <button
                      class="p-1 text-emerald-600 dark:text-emerald-400 hover:text-emerald-800 dark:hover:text-emerald-300 transition-colors disabled:opacity-50"
                      :disabled="selectedProvider.status !== 'active' || healthCheckingKey === `${modelType}:${String(modelId)}`"
                      :title="$t('provider.health_check')"
                      @click="handleHealthCheck(modelType, String(modelId))"
                    >
                      <IconSpinner v-if="healthCheckingKey === `${modelType}:${String(modelId)}`" class="w-5 h-5 animate-spin" />
                      <IconPulse v-else class="w-5 h-5" />
                    </button>
                    <button class="p-1 text-blue-600 dark:text-blue-400 hover:text-blue-800 dark:hover:text-blue-300 transition-colors disabled:opacity-50" :disabled="!providerSchema" @click="editModel(modelType, String(modelId), modelConfig)">
                      <IconSliders class="w-5 h-5" />
                    </button>
                    <button class="p-1 text-red-600 dark:text-red-400 hover:text-red-800 dark:hover:text-red-300 transition-colors disabled:opacity-50" :disabled="!providerSchema" @click="removeModel(modelType, String(modelId))">
                      <IconClose class="w-5 h-5" />
                    </button>
                  </div>
                </div>
              </div>
              <div v-else class="text-sm text-theme-subtle text-center py-4">
                {{ $t('provider.no_models') }}
              </div>
              <div class="mt-2 flex items-center gap-2">
                <button class="px-3 py-1.5 text-sm border border-gray-300 dark:border-gray-600 rounded-lg text-theme-body hover:bg-gray-50 dark:hover:bg-gray-700 transition-colors disabled:opacity-50" :disabled="!providerSchema" @click="openAddModelDialog(modelType)">
                  + {{ $t('provider.add_model') }}
                </button>
                <button class="px-3 py-1.5 text-sm border border-green-300 dark:border-green-600 rounded-lg text-green-700 dark:text-green-300 hover:bg-green-50 dark:hover:bg-green-900/30 transition-colors flex items-center disabled:opacity-50" :disabled="selectedProvider.status !== 'active'" @click="openFetchRemoteModels(modelType)">
                  <IconRefresh class="w-4 h-4 mr-1" />
                  {{ $t('provider.fetch_remote_models') }}
                </button>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- Create Provider Dialog -->
    <Modal v-model="createDialogVisible" content-class="max-w-md">
      <div class="bg-white dark:bg-gray-900 rounded-lg shadow-xl w-full flex flex-col modal-card" style="max-height: 90vh;">
        <div class="flex justify-between items-center px-6 py-4 border-b border-gray-200 dark:border-gray-700">
          <h3 class="text-lg font-semibold text-theme-strong">{{ $t('provider.add') }}</h3>
          <button class="text-theme-faint text-theme-faint-hover" @click="createDialogVisible = false">
            <IconClose class="w-6 h-6" />
          </button>
        </div>
        <div class="px-6 py-4 flex-1 overflow-y-auto">
          <div class="mb-4">
            <label class="block text-sm font-medium text-theme-body mb-2">{{ $t('provider.name') }}</label>
            <UiInput v-model="createForm.name" type="text" class="w-full rounded-lg px-3 py-2" :placeholder="$t('provider.name_placeholder') || 'Enter provider name...'" />
          </div>
          <div class="mb-4">
            <label class="block text-sm font-medium text-theme-body mb-2">{{ $t('provider.type') }}</label>
            <CustomSelect
              v-model="createForm.type"
              :options="providerTypes.map(type => ({
                value: type.id,
                label: localize(type, 'display_name', type.id),
                icon: type.icon || null,
                iconDark: type.icon_dark || null,
              }))"
              :placeholder="$t('provider.select_type') || 'Select provider type...'"
              @update:modelValue="onCreateTypeChange"
            />
          </div>
          <div v-if="createSchema">
            <ConfigForm ref="createConfigFormRef" v-model="createForm.config" :schema="createSchema" />
          </div>
        </div>
        <div class="px-6 py-4 border-t border-gray-200 dark:border-gray-700 flex justify-end space-x-3">
          <button class="px-4 py-2 border border-gray-300 dark:border-gray-600 rounded-lg text-theme-body hover:bg-gray-50 dark:hover:bg-gray-700 transition-colors" @click="createDialogVisible = false">{{ $t('provider.cancel') }}</button>
          <button class="px-4 py-2 bg-[var(--color-button-primary-bg)] dark:bg-[var(--color-button-primary-hover-bg)] text-[var(--color-button-primary-text)] rounded-lg hover:bg-[var(--color-button-primary-hover-bg)] dark:hover:bg-[var(--color-button-primary-bg)] transition-colors" :disabled="creating" @click="handleCreate">{{ $t('provider.save') }}</button>
        </div>
      </div>
    </Modal>

    <!-- Add/Edit Model Dialog -->
    <Modal v-model="modelDialogVisible" content-class="max-w-md">
      <div class="bg-white dark:bg-gray-900 rounded-lg shadow-xl w-full modal-card flex flex-col" style="max-height: 90vh;">
        <div class="flex justify-between items-center px-6 py-4 border-b border-gray-200 dark:border-gray-700">
          <h3 class="text-lg font-semibold text-theme-strong">{{ modelEditMode ? $t('provider.edit_model') : $t('provider.add_model') }}</h3>
          <button class="text-theme-faint text-theme-faint-hover" @click="modelDialogVisible = false">
            <IconClose class="w-6 h-6" />
          </button>
        </div>
        <div class="px-6 py-4 flex-1 overflow-y-auto">
          <!-- Model type label -->
          <div class="mb-2">
            <p class="text-sm text-theme-subtle">{{ $t(`provider.model_group_${modelForm.model_type}`) }}</p>
          </div>
          <div class="mb-4">
            <div class="flex items-center mb-2">
              <label class="block text-sm font-medium text-theme-body">{{ $t('provider.model_name') }}</label>
              <div class="relative ml-1 group">
                <button type="button" class="p-0.5" :aria-label="$t('provider.model_name_tooltip')">
                  <IconInfo class="w-4 h-4 text-theme-faint cursor-help" />
                </button>
                <div role="tooltip" class="absolute left-1/2 -translate-x-1/2 bottom-full mb-2 px-3 py-2 bg-gray-800 dark:bg-gray-700 text-white text-xs rounded-lg shadow-lg opacity-0 invisible group-hover:opacity-100 group-hover:visible transition-all duration-200 whitespace-nowrap z-50">
                  {{ $t('provider.model_name_tooltip') }}
                </div>
              </div>
            </div>
            <UiInput v-model="modelForm.model_name" type="text" class="w-full rounded-lg px-3 py-2 transition-colors" :placeholder="$t('provider.model_name_placeholder')" />
            <p class="text-xs text-theme-subtle mt-1">{{ $t('provider.model_name_hint') }}</p>
          </div>
          <div v-if="modelSchema">
            <ConfigForm ref="modelConfigFormRef" v-model="modelForm.config" :schema="modelSchema" />
          </div>
        </div>
        <div class="px-6 py-4 border-t border-gray-200 dark:border-gray-700 flex justify-end space-x-3">
          <button class="px-4 py-2 border border-gray-300 dark:border-gray-600 rounded-lg text-theme-body hover:bg-gray-50 dark:hover:bg-gray-700 transition-colors" @click="modelDialogVisible = false">{{ $t('provider.cancel') }}</button>
          <button class="px-4 py-2 bg-[var(--color-button-primary-bg)] dark:bg-[var(--color-button-primary-hover-bg)] text-[var(--color-button-primary-text)] rounded-lg hover:bg-[var(--color-button-primary-hover-bg)] dark:hover:bg-[var(--color-button-primary-bg)] transition-colors" :disabled="addingModel" @click="handleAddModel">{{ $t('provider.save') }}</button>
        </div>
      </div>
    </Modal>

    <ConfirmModal
      ref="confirmModalRef"
      :title="confirmTitle"
      :message="confirmMessage"
      :cancel-text="t('provider.cancel')"
      :confirm-text="t('provider.delete')"
      @confirm="onConfirmAction"
    />

    <ConfirmModal
      ref="healthCheckModalRef"
      variant="info"
      :title="t('provider.health_check')"
      :message="t('provider.health_check_confirm')"
      :cancel-text="t('provider.cancel')"
      :confirm-text="t('provider.health_check_start')"
      @confirm="onHealthCheckConfirm"
    />

    <!-- Remote Model Selection Modal -->
    <Modal v-model="remoteModelDialogVisible" content-class="max-w-2xl">
      <div class="bg-white dark:bg-gray-900 rounded-lg shadow-xl w-full flex flex-col modal-card" style="max-height: 80vh;">
        <div class="flex justify-between items-center px-6 py-4 border-b border-gray-200 dark:border-gray-700 flex-shrink-0">
          <h3 class="text-lg font-semibold text-theme-strong">{{ $t('provider.fetch_remote_models') }}</h3>
          <button class="text-theme-faint text-theme-faint-hover" @click="remoteModelDialogVisible = false">
            <IconClose class="w-6 h-6" />
          </button>
        </div>
        <div class="px-6 py-4 flex-1 overflow-hidden flex flex-col">
          <!-- Loading -->
          <div v-if="remoteModelsLoading" class="flex justify-center items-center py-12">
            <IconSpinner class="animate-spin h-8 w-8 text-blue-600" />
            <span class="ml-3 text-theme-supporting">{{ $t('provider.fetch_remote_loading') }}</span>
          </div>
          <!-- Empty -->
          <div v-else-if="remoteModels.length === 0" class="flex justify-center items-center py-12">
            <p class="text-theme-subtle">{{ $t('provider.fetch_remote_empty') }}</p>
          </div>
          <!-- Model list -->
          <template v-else>
            <!-- Search + Select all -->
            <div class="flex items-center gap-3 mb-3 flex-shrink-0">
              <UiInput
                v-model="remoteModelSearch"
                type="text"
                :placeholder="$t('provider.search_model')"
                class="flex-1 rounded-lg px-3 py-2 text-sm transition-colors"
              />
              <button
                class="px-3 py-2 text-sm border border-gray-300 dark:border-gray-600 rounded-lg text-theme-body hover:bg-gray-50 dark:hover:bg-gray-700 transition-colors whitespace-nowrap"
                @click="toggleAllRemoteModels"
              >
                {{ filteredRemoteModels.every(m => m.selected) ? $t('provider.deselect_all') : $t('provider.select_all') }}
              </button>
            </div>
            <!-- Model list (scrollable) -->
            <div class="flex-1 overflow-y-auto border border-gray-200 dark:border-gray-700 rounded-lg divide-y divide-gray-100 dark:divide-gray-800">
              <div
                v-for="model in filteredRemoteModels"
                :key="model.id"
                class="flex items-start gap-3 px-4 py-3 hover:bg-gray-50 dark:hover:bg-gray-800 cursor-pointer transition-colors"
                @click="model.selected = !model.selected"
              >
                <input
                  type="checkbox"
                  :checked="model.selected"
                  :aria-label="$t('provider.select_remote_model', { name: model.name || model.id })"
                  class="ui-checkbox mt-0.5"
                  @click.stop
                  @change="model.selected = !model.selected"
                />
                <div class="flex-1 min-w-0">
                  <div class="text-sm font-medium text-theme-high truncate">{{ model.name || model.id }}</div>
                  <div v-if="model.name && model.name !== model.id" class="text-xs text-theme-subtle mt-0.5 truncate">{{ model.id }}</div>
                  <div v-if="model.description" class="text-xs text-theme-subtle mt-1 line-clamp-2">{{ model.description }}</div>
                </div>
              </div>
              <div v-if="filteredRemoteModels.length === 0" class="px-4 py-6 text-center text-sm text-theme-subtle">
                {{ $t('provider.fetch_remote_no_match') }}
              </div>
            </div>
            <!-- Selected count -->
            <div class="mt-3 text-sm text-theme-supporting flex-shrink-0">
              {{ $t('provider.selected_count', { count: selectedRemoteModelCount }) }}
              <span v-if="remoteModelExistingIds.size > 0" class="ml-2">
                · {{ $t('provider.existing_count', { count: remoteModelExistingIds.size }) }}
              </span>
            </div>
          </template>
        </div>
        <div class="px-6 py-4 border-t border-gray-200 dark:border-gray-700 flex justify-end space-x-3 flex-shrink-0">
          <button
            class="px-4 py-2 border border-gray-300 dark:border-gray-600 rounded-lg text-theme-body hover:bg-gray-50 dark:hover:bg-gray-700 transition-colors"
            @click="remoteModelDialogVisible = false"
          >{{ $t('provider.cancel') }}</button>
          <button
            class="px-4 py-2 bg-[var(--color-button-primary-bg)] dark:bg-[var(--color-button-primary-hover-bg)] text-[var(--color-button-primary-text)] rounded-lg hover:bg-[var(--color-button-primary-hover-bg)] dark:hover:bg-[var(--color-button-primary-bg)] transition-colors disabled:opacity-50"
            :disabled="remoteModelsLoading || !hasRemoteModelChanges"
            @click="handleSyncRemoteModels"
          >{{ $t('provider.sync_models') }}</button>
        </div>
      </div>
    </Modal>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { useLocalized } from '@/composables/useLocalized'
import { useTheme } from '@/composables/useTheme'
import { notify } from '@/composables/useNotification'
import {
  getProviders, getProviderTypes, getProviderSchema,
  createProvider, updateProvider, updateProviderStatus, deleteProvider,
  addModel, updateModel, getModels, deleteModel,
  fetchRemoteModels, syncModels, healthCheck,
} from '@/api/provider'
import ConfigForm from '@/components/common/ConfigForm.vue'
import CustomSelect from '@/components/common/CustomSelect.vue'
import ConfirmModal from '@/components/common/ConfirmModal.vue'
import Modal from '@/components/common/Modal.vue'
import UiInput from '@/components/ui/UiInput.vue'
import { IconClose, IconPlus, IconCpu, IconChevronDown, IconRefresh, IconSpinner, IconPulse, IconSliders, IconInfo } from '@/components/icons'
import type { ProviderResponse, ProviderType } from '@/types'

const router = useRouter()
const { t } = useI18n()
const { localize } = useLocalized()
const { isDark } = useTheme()

function goToModelConfig() {
  router.push('/configuration?tab=models')
}

const configFormRef = ref<InstanceType<typeof ConfigForm>>()
const createConfigFormRef = ref<InstanceType<typeof ConfigForm>>()
const modelConfigFormRef = ref<InstanceType<typeof ConfigForm>>()
const confirmModalRef = ref<InstanceType<typeof ConfirmModal>>()
const healthCheckModalRef = ref<InstanceType<typeof ConfirmModal>>()
let pendingHealthCheck: { modelType: string; modelId: string } | null = null

const confirmTitle = ref('')
const confirmMessage = ref('')
let confirmCallback: (() => void) | null = null

function openConfirm(title: string, message: string, onConfirm: () => void) {
  confirmTitle.value = title
  confirmMessage.value = message
  confirmCallback = onConfirm
  confirmModalRef.value?.open()
}

function onConfirmAction() {
  if (confirmCallback) {
    confirmCallback()
    confirmCallback = null
  }
}

const providers = ref<ProviderResponse[]>([])
const selectedId = ref<string | null>(null)
const providerTypes = ref<ProviderType[]>([])
const providerSchema = ref<any>(null)
const providerConfigValues = ref<Record<string, any>>({})
const providerModels = ref<Record<string, any>>({})
const activeModelGroups = ref<string[]>([])
const providerName = ref('')
const saving = ref(false)
const togglingIds = ref(new Set<string>())
const schemaLoading = ref(false)
const schemaError = ref(false)
let selectProviderRequestId = 0
let createTypeChangeId = 0

// Create provider
const createDialogVisible = ref(false)
const createForm = ref({ name: '', type: '', config: {} as Record<string, any> })
const createSchema = ref<any>(null)
const creating = ref(false)

// Add model
const modelDialogVisible = ref(false)
const modelForm = ref({ model_name: '', model_type: '', config: {} as Record<string, any> })
const modelSchema = ref<any>(null)
const addingModel = ref(false)
const modelEditMode = ref(false)
const originalModelId = ref('')

// Health check
const healthCheckingKey = ref<string | null>(null)

// Fetch remote models
const remoteModelDialogVisible = ref(false)
const remoteModels = ref<Array<{ id: string; name?: string; description?: string; selected: boolean }>>([])
const remoteModelsLoading = ref(false)
const remoteModelSearch = ref('')
const remoteModelType = ref('llm')
const remoteModelExistingIds = ref<Set<string>>(new Set())

const filteredRemoteModels = computed(() => {
  const q = remoteModelSearch.value.trim().toLowerCase()
  if (!q) return remoteModels.value
  return remoteModels.value.filter(m =>
    m.id.toLowerCase().includes(q) || (m.name || '').toLowerCase().includes(q) || (m.description || '').toLowerCase().includes(q)
  )
})

const selectedRemoteModelCount = computed(() => remoteModels.value.filter(m => m.selected).length)

const hasRemoteModelChanges = computed(() => {
  const existing = remoteModelExistingIds.value
  return remoteModels.value.some(m => {
    const wasExisting = existing.has(m.id)
    return (wasExisting && !m.selected) || (!wasExisting && m.selected)
  })
})

const selectedProvider = computed(() => providers.value.find(p => p.id === selectedId.value))

function deepClone<T>(obj: T): T {
  try {
    return structuredClone(obj)
  } catch {
    return JSON.parse(JSON.stringify(obj))
  }
}

function localizeProviderType(provider: ProviderResponse) {
  return localize(
    { display_name: provider.type_display_name, locales: provider.type_locales },
    'display_name',
    provider.type,
  )
}

function providerIcon(provider: ProviderResponse): string | undefined {
  return isDark.value
    ? provider.type_icon_dark || provider.type_icon || undefined
    : provider.type_icon || undefined
}

function toggleModelGroup(modelType: string) {
  const idx = activeModelGroups.value.indexOf(modelType)
  if (idx >= 0) {
    activeModelGroups.value.splice(idx, 1)
  } else {
    activeModelGroups.value.push(modelType)
  }
}

async function loadProviders() {
  try {
    const res = await getProviders()
    providers.value = Array.isArray(res.data) ? res.data : []
    // Validate selectedId still exists (only after successful fetch)
    if (selectedId.value && !providers.value.some(p => p.id === selectedId.value)) {
      selectedId.value = null
      providerSchema.value = null
      providerConfigValues.value = {}
      providerModels.value = {}
      activeModelGroups.value = []
    }
  } catch (e) {
    providers.value = []
    console.error('Failed to load providers:', e)
    notify(t('provider.load_failed'), 'error')
  }
}

async function toggleProviderStatus(provider: ProviderResponse, enabled: boolean) {
  if (togglingIds.value.has(provider.id) || saving.value) return
  togglingIds.value.add(provider.id)
  try {
    const res = await updateProviderStatus(provider.id, enabled ? 'active' : 'inactive')
    const index = providers.value.findIndex(p => p.id === provider.id)
    if (index >= 0) providers.value[index] = res.data
    if (enabled && res.data.status !== 'active') {
      notify(t('provider.enable_failed'), 'error')
    } else {
      notify(t(enabled ? 'provider.enabled' : 'provider.disabled'), 'success')
    }
  } catch {
    notify(t('provider.toggle_failed'), 'error')
  } finally {
    togglingIds.value.delete(provider.id)
  }
}

async function selectProvider(id: string) {
  selectedId.value = id
  providerSchema.value = null
  providerConfigValues.value = {}
  providerModels.value = {}
  activeModelGroups.value = []
  providerName.value = ''
  schemaLoading.value = true
  schemaError.value = false
  const currentRequestId = ++selectProviderRequestId
  const provider = providers.value.find(p => p.id === id)
  if (!provider) {
    schemaLoading.value = false
    return
  }

  // Seed from existing provider data immediately so saveProviderConfig()
  // has valid values even if the schema request fails.
  providerConfigValues.value = deepClone(provider.config || {})
  providerName.value = provider.name || ''

  try {
    const schemaRes = await getProviderSchema(provider.type)
    if (selectProviderRequestId === currentRequestId) {
      providerSchema.value = schemaRes.data
    }
  } catch (e: any) {
    console.error('Error loading provider schema:', e)
    if (selectProviderRequestId === currentRequestId) {
      providerSchema.value = null
      schemaError.value = true
    }
  } finally {
    if (selectProviderRequestId === currentRequestId) {
      schemaLoading.value = false
    }
  }

  try {
    const modelsRes = await getModels(id)
    if (selectProviderRequestId === currentRequestId) {
      providerModels.value = deepClone(modelsRes.data || {})
    }
  } catch {
    if (selectProviderRequestId === currentRequestId) {
      providerModels.value = {}
    }
  }
}

function openCreateDialog() {
  ++createTypeChangeId
  createForm.value = { name: '', type: '', config: {} }
  createSchema.value = null
  createDialogVisible.value = true
  if (providerTypes.value.length === 0) {
    getProviderTypes(true).then(res => { providerTypes.value = res.data }).catch(() => {
      notify(t('provider.load_types_failed'), 'error')
    })
  }
}

async function onCreateTypeChange(type: string) {
  if (!type) { ++createTypeChangeId; createSchema.value = null; createForm.value.config = {}; return }
  createSchema.value = null
  createForm.value.config = {}
  const requestId = ++createTypeChangeId
  try {
    const res = await getProviderSchema(type)
    if (requestId === createTypeChangeId) {
      createSchema.value = res.data
    }
  } catch {
    if (requestId === createTypeChangeId) {
      createSchema.value = null
    }
  }
}

async function handleCreate() {
  const name = createForm.value.name.trim()
  const type = createForm.value.type.trim()
  if (!name || !type) {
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
    await createProvider({
      name,
      type,
      status: 'active',
      config: createForm.value.config,
    })
    createDialogVisible.value = false
    notify(t('provider.create_success'), 'success')
    await loadProviders()
  } catch (error: any) {
    notify(t('provider.create_failed') + (error?.message ? ': ' + error.message : ''), 'error')
  } finally {
    creating.value = false
  }
}

async function saveProviderConfig() {
  if (!selectedId.value || togglingIds.value.has(selectedId.value)) return
  const provider = selectedProvider.value
  if (!provider) return
  if (schemaError.value) {
    notify(t('provider.schema_error'), 'error')
    return
  }
  const validateRes = configFormRef.value?.validate()
  if (validateRes && !validateRes.valid) {
    notify(validateRes.message || t('configform.invalid_json'), 'error')
    return
  }
  saving.value = true
  try {
    await updateProvider(selectedId.value, {
      name: providerName.value,
      type: provider.type,
      config: providerConfigValues.value,
    })
    notify(t('provider.save_success'), 'success')
    await loadProviders()
  } catch (error: any) {
    notify(t('provider.save_failed') + (error?.message ? ': ' + error.message : ''), 'error')
  } finally {
    saving.value = false
  }
}

async function handleDelete() {
  if (!selectedId.value) return
  const deletingId = selectedId.value
  openConfirm(t('provider.delete_confirm_title'), t('provider.delete_confirm_message'), async () => {
    try {
      await deleteProvider(deletingId)
      if (selectedId.value === deletingId) {
        selectedId.value = null
        providerSchema.value = null
        providerConfigValues.value = {}
        providerModels.value = {}
        activeModelGroups.value = []
      }
      notify(t('provider.delete_success'), 'success')
      await loadProviders()
    } catch (error: any) {
      notify(t('provider.delete_failed') + (error?.message ? ': ' + error.message : ''), 'error')
    }
  })
}

function openAddModelDialog(modelType: string) {
  if (!providerSchema.value) return
  modelEditMode.value = false
  originalModelId.value = ''
  modelForm.value = { model_name: '', model_type: modelType, config: {} }
  // Get model config schema from provider schema
  const modelConfigs = providerSchema.value?.model_config || {}
  modelSchema.value = modelConfigs[modelType] || null
  modelDialogVisible.value = true
}

async function handleAddModel() {
  if (!selectedId.value || !modelForm.value.model_name) return
  const providerId = selectedId.value
  const isEdit = modelEditMode.value
  const modelName = modelForm.value.model_name.trim()
  const models = providerModels.value[modelForm.value.model_type] || {}
  const duplicate = Object.entries(models).some(([id, entry]: [string, any]) =>
    (!isEdit || id !== originalModelId.value) && entry.model_name.trim() === modelName
  )
  if (duplicate) {
    notify(t('provider.model_name_exists'), 'error')
    return
  }
  const validateRes = modelConfigFormRef.value?.validate()
  if (validateRes && !validateRes.valid) {
    notify(validateRes.message || t('configform.invalid_json'), 'error')
    return
  }
  addingModel.value = true
  try {
    if (isEdit) {
      await updateModel(providerId, modelForm.value.model_type, originalModelId.value, {
        model_name: modelForm.value.model_name,
        config: modelForm.value.config,
      })
    } else {
      await addModel(providerId, {
        model_type: modelForm.value.model_type,
        model_name: modelForm.value.model_name,
        config: modelForm.value.config,
      })
    }
    modelDialogVisible.value = false
    notify(isEdit ? t('provider.model_update_success') : t('provider.model_add_success'), 'success')
    modelEditMode.value = false
    originalModelId.value = ''
    try {
      const modelsRes = await getModels(providerId)
      if (selectedId.value === providerId) {
        providerModels.value = modelsRes.data || {}
      }
    } catch { /* refresh failure is non-critical */ }
  } catch (error: any) {
    if (error?.response?.data?.detail === 'Model name already exists') {
      notify(t('provider.model_name_exists'), 'error')
    } else {
      notify((isEdit ? t('provider.model_update_failed') : t('provider.model_add_failed')) + (error?.message ? ': ' + error.message : ''), 'error')
    }
  } finally {
    addingModel.value = false
  }
}

function editModel(modelType: string, modelId: string, entry: any) {
  if (!providerSchema.value) return
  modelEditMode.value = true
  originalModelId.value = modelId
  modelForm.value = { model_name: entry.model_name, model_type: modelType, config: deepClone(entry.config ?? {}) }
  const modelConfigs = providerSchema.value?.model_config || {}
  modelSchema.value = modelConfigs[modelType] || null
  modelDialogVisible.value = true
}

async function removeModel(modelType: string, modelId: string) {
  if (!selectedId.value) return
  const providerId = selectedId.value
  openConfirm(t('provider.delete_confirm_title'), t('provider.model_delete_confirm'), async () => {
    try {
      await deleteModel(providerId, modelType, modelId)
      notify(t('provider.model_delete_success'), 'success')
      try {
        const modelsRes = await getModels(providerId)
        if (selectedId.value === providerId) {
          providerModels.value = modelsRes.data || {}
        }
      } catch { /* refresh failure is non-critical */ }
    } catch (error: any) {
      notify(t('provider.model_delete_failed') + (error?.message ? ': ' + error.message : ''), 'error')
    }
  })
}

function handleHealthCheck(modelType: string, modelId: string) {
  if (!selectedId.value || healthCheckingKey.value) return
  pendingHealthCheck = { modelType, modelId }
  healthCheckModalRef.value?.open()
}

async function onHealthCheckConfirm() {
  if (!pendingHealthCheck || !selectedId.value) return
  const { modelType, modelId } = pendingHealthCheck
  pendingHealthCheck = null
  const key = `${modelType}:${modelId}`
  healthCheckingKey.value = key
  try {
    const res = await healthCheck(selectedId.value, modelType, modelId)
    const data = res.data
    if (data.success) {
      notify(t('provider.health_check_success', { latency: data.latency }), 'success')
    } else {
      notify(t('provider.health_check_failed') + (data.error ? ': ' + data.error : ''), 'error')
    }
  } catch (error: any) {
    notify(t('provider.health_check_failed') + (error?.message ? ': ' + error.message : ''), 'error')
  } finally {
    healthCheckingKey.value = null
  }
}

async function openFetchRemoteModels(modelType: string) {
  if (!selectedId.value) return
  remoteModelType.value = modelType
  remoteModelSearch.value = ''
  remoteModels.value = []
  remoteModelDialogVisible.value = true
  remoteModelsLoading.value = true
  try {
    const res = await fetchRemoteModels(selectedId.value, modelType)
    const data = res.data?.models || []
    // Snapshot which remote models already exist locally
    const existingModels = providerModels.value[modelType] || {}
    const existingIds = new Set(Object.values(existingModels).map((entry: any) => entry.model_name))
    remoteModelExistingIds.value = new Set(
      data.map(m => m.id).filter(id => existingIds.has(id))
    )
    // Pre-select models that are already added
    remoteModels.value = data.map(m => ({
      ...m,
      selected: existingIds.has(m.id),
    }))
  } catch (error: any) {
    notify(t('provider.fetch_remote_failed') + (error?.message ? ': ' + error.message : ''), 'error')
    remoteModels.value = []
  } finally {
    remoteModelsLoading.value = false
  }
}

function toggleAllRemoteModels() {
  const allSelected = filteredRemoteModels.value.every(m => m.selected)
  filteredRemoteModels.value.forEach(m => { m.selected = !allSelected })
}

async function handleSyncRemoteModels() {
  if (!selectedId.value) return
  const providerId = selectedId.value
  const existing = remoteModelExistingIds.value

  const addIds = remoteModels.value
    .filter(m => m.selected && !existing.has(m.id))
    .map(m => m.id)
  const deleteIds = remoteModels.value
    .filter(m => !m.selected && existing.has(m.id))
    .map(m => m.id)

  if (addIds.length === 0 && deleteIds.length === 0) return

  try {
    const res = await syncModels(providerId, remoteModelType.value, {
      add_ids: addIds,
      delete_ids: deleteIds,
    })
    const { added, removed, errors } = res.data
    if (added > 0 || removed > 0) {
      const parts: string[] = []
      if (added > 0) parts.push(t('provider.sync_added', { count: added }))
      if (removed > 0) parts.push(t('provider.sync_removed', { count: removed }))
      notify(parts.join(', '), 'success')
    }
    if (errors?.length) {
      notify(t('provider.sync_failed', { count: errors.length }), 'error')
    }
  } catch (error: any) {
    if (error?.response?.data?.detail === 'Model name already exists') {
      notify(t('provider.model_name_exists'), 'error')
    } else {
      notify(t('provider.sync_failed', { count: addIds.length + deleteIds.length }) + (error?.message ? ': ' + error.message : ''), 'error')
    }
  }
  remoteModelDialogVisible.value = false
  try {
    const modelsRes = await getModels(providerId)
    if (selectedId.value === providerId) {
      providerModels.value = modelsRes.data || {}
    }
  } catch { /* refresh failure is non-critical */ }
}

onMounted(() => {
  loadProviders()
})
</script>


