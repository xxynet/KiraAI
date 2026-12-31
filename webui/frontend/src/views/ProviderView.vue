<template>
  <div class="flex min-h-0 flex-1 md:flex-none flex-col md:flex-row gap-6 md:h-[calc(100vh-8rem)]">
    <!-- Left: Provider List -->
    <div
      class="w-full md:w-1/3 glass-card rounded-lg shadow p-4 md:p-6 flex-col md:flex min-h-0 flex-1 md:flex-none overflow-hidden"
      :class="showConfig ? 'hidden' : 'flex'"
    >
      <div class="flex justify-between items-center mb-6 flex-shrink-0">
        <h3 class="text-lg font-semibold text-theme-strong">
          {{ $t('pages.provider.title') }}
        </h3>
        <button class="bg-[var(--color-button-primary-bg)] text-[var(--color-button-primary-text)] px-3 py-2 rounded-lg hover:bg-[var(--color-button-primary-hover-bg)] transition-colors flex items-center" @click="createModal?.open()">
          <IconPlus class="w-5 h-5" />
          <span class="ml-1">{{ $t('provider.add_short') }}</span>
        </button>
      </div>

      <UiSearchInput
        v-if="providers.length"
        v-model="providerQuery"
        compact
        class="mb-3 shrink-0"
        :placeholder="$t('provider.search_providers')"
      />
      <div v-if="providers.length === 0" class="flex justify-center items-center overflow-y-auto md:py-12 flex-1">
        <div class="text-center">
          <IconCpu class="w-16 h-16 text-theme-faint mx-auto mb-4" />
          <p class="text-theme-subtle text-sm">{{ $t('provider.no_providers') }}</p>
        </div>
      </div>

      <p v-else-if="!filteredProviders.length" role="status" class="py-4 text-center text-sm text-theme-subtle">
        {{ $t('provider.no_matching_types') }}
      </p>
      <div v-else class="space-y-2 overflow-y-auto overscroll-contain flex-1">
          <button
            v-for="provider in filteredProviders"
            type="button"
            :key="provider.id"
            class="provider-item border border-transparent w-full text-left focus-visible:outline-offset-[-2px] focus-visible:outline-2 focus-visible:outline-[var(--color-accent)] flex items-center p-3 rounded-lg cursor-pointer transition-colors hover:bg-gray-100"
            :class="{ 'provider-item-selected': selectedId === provider.id }"
            @click="openProvider(provider.id, $event)"
          >
            <span class="block mr-3">
              <img
                v-if="providerIcon(provider)"
                :src="providerIcon(provider)"
                :alt="''"
                class="w-5 h-5 object-contain"
              />
              <IconCpu v-else class="w-5 h-5 text-theme-subtle" />
            </span>
            <span class="block flex-1 min-w-0">
              <span class="block text-sm font-medium text-theme-high truncate">{{ provider.name }}</span>
              <span class="block text-xs text-theme-subtle">{{ localizeProviderType(provider) }}</span>
            </span>
            <span class="px-2 py-1 text-xs rounded-full" :class="provider.status === 'active' ? 'bg-status-success-soft text-green-800 dark:text-green-200' : 'bg-gray-100 text-theme-strong dark:bg-gray-700'">
              {{ $t(`provider.${provider.status}`) }}
            </span>
          </button>
      </div>
    </div>

    <!-- Right: Provider Config Panel -->
    <div
      class="w-full min-w-0 min-h-0 flex-1 md:flex-none md:w-2/3 glass-card rounded-lg shadow p-4 md:p-6 flex-col md:flex"
      :class="showConfig ? 'flex' : 'hidden'"
    >
      <div v-if="selectedProvider" class="mb-4 flex shrink-0 items-center justify-between gap-3 border-b border-divider pb-3 md:hidden">
        <h3 class="flex min-w-0 items-center gap-1 text-lg font-semibold text-theme-strong">
          <button
            ref="providerListLink"
            type="button"
            class="shrink-0 rounded py-1 hover:text-action focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--color-accent)]"
            :aria-label="$t('provider.back_to_list')"
            @click="backToProviders"
          >
            {{ $t('pages.provider.title') }}
          </button>
          <IconChevronDown class="h-4 w-4 shrink-0 -rotate-90 text-theme-subtle" aria-hidden="true" />
          <span class="truncate" aria-current="page" :title="selectedProvider.name">{{ selectedProvider.name }}</span>
        </h3>
        <span
          class="inline-flex max-w-[42%] shrink-0 items-center gap-1.5 rounded-full border border-divider bg-gray-50 px-2.5 py-1 text-xs font-medium text-theme-body dark:bg-gray-800"
          :title="localizeProviderType(selectedProvider)"
        >
          <img
            v-if="providerIcon(selectedProvider)"
            :src="providerIcon(selectedProvider)"
            alt=""
            class="h-4 w-4 shrink-0 object-contain"
          />
          <IconCpu v-else class="h-4 w-4 shrink-0 text-theme-subtle" aria-hidden="true" />
          <span class="truncate">{{ localizeProviderType(selectedProvider) }}</span>
        </span>
      </div>
      <div v-if="!selectedId" class="flex justify-center items-center flex-1">
        <div class="text-center">
          <IconCpu class="w-16 h-16 text-theme-faint mx-auto mb-4" />
          <p class="text-theme-subtle">{{ $t('provider.select_provider') }}</p>
          <button
            class="mt-4 text-sm text-action hover:underline"
            @click="goToModelConfig"
          >
            {{ $t('provider.go_to_model_config') }}
          </button>
        </div>
      </div>

      <div v-else ref="configPanel" class="flex flex-col flex-1 overflow-y-auto overscroll-contain md:pr-2">
        <div v-if="selectedProvider" class="hidden md:block border-b border-divider pb-4 mb-6">
          <h3 class="text-xl font-semibold text-theme-strong truncate">{{ selectedProvider.name }}</h3>
          <p class="mt-1 flex items-center gap-1.5 text-sm text-theme-subtle">
            <img
              v-if="providerIcon(selectedProvider)"
              :src="providerIcon(selectedProvider)"
              alt=""
              class="h-4 w-4 shrink-0 object-contain"
            />
            <IconCpu v-else class="h-4 w-4 shrink-0 text-theme-subtle" aria-hidden="true" />
            <span class="truncate">{{ localizeProviderType(selectedProvider) }}</span>
          </p>
        </div>

        <!-- Provider Config Fields -->
        <div class="space-y-4 mb-6">
          <div class="mb-4">
            <label class="block text-sm font-medium text-theme-body mb-2">{{ $t('provider.name') }}</label>
            <UiInput v-model="providerName" class="w-full rounded-lg px-3 py-2 transition-colors" />
          </div>
          <ProviderOAuthLogin
            v-if="selectedProvider && providerSchema?.login_method === 'oauth'"
            :key="selectedId"
            v-model="providerConfigValues"
            v-model:busy="editingLogin"
            :provider-type="selectedProvider.type"
            :login-ui="providerSchema.login_ui"
          />
          <div v-if="providerSchema && Object.keys(providerSchema.provider_config || providerSchema).length > 0">
            <ConfigForm
              :key="selectedId"
              ref="configFormRef"
              v-model="providerConfigValues"
              :schema="providerSchema"
            />
          </div>
          <div v-else-if="schemaError" class="text-red-500 dark:text-red-400 py-2">{{ $t('provider.schema_error') }}</div>
          <UiLoadingPlaceholder v-else-if="schemaLoading" :key="selectedId" :label="$t('provider.schema_loading')" class="block">
            <span class="block space-y-4 motion-safe:animate-pulse">
              <span v-for="row in 2" :key="row" class="block space-y-2">
                <span class="block h-5 w-24 rounded bg-gray-200 dark:bg-gray-700" />
                <span class="block h-10 rounded-lg bg-gray-200 dark:bg-gray-700" />
              </span>
            </span>
          </UiLoadingPlaceholder>
          <div v-else-if="providerSchema?.login_method !== 'oauth'" class="text-theme-subtle py-2">{{ $t('provider.schema_none') }}</div>
          <div class="flex flex-wrap justify-end gap-3 pt-2">
            <button class="bg-[var(--color-button-primary-bg)] text-[var(--color-button-primary-text)] px-3 py-2 rounded-lg hover:bg-[var(--color-button-primary-hover-bg)] transition-colors flex items-center disabled:opacity-50" :disabled="editingLogin || saving || schemaLoading || schemaError || (!!selectedId && togglingIds.has(selectedId))" @click="saveProviderConfig">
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
          <div class="flex flex-wrap items-center justify-between gap-2">
            <h4 class="text-sm font-semibold text-theme-body">{{ $t('provider.model_groups') }}</h4>
            <UiSearchInput v-model="modelQuery" compact class="w-full sm:w-56" :placeholder="$t('provider.search_model')" />
          </div>
          <p v-if="!modelGroups.length" role="status" class="py-4 text-center text-sm text-theme-subtle">
            {{ $t('provider.fetch_remote_no_match') }}
          </p>
          <div
            v-for="{ modelType, models, total } in modelGroups"
            :key="modelType"
            class="border border-divider rounded-lg overflow-hidden"
          >
            <div
              class="flex items-center justify-between px-4 py-3 bg-gray-50 dark:bg-gray-800 cursor-pointer hover:bg-gray-100 dark:hover:bg-gray-700 transition-colors"
              @click="toggleModelGroup(modelType)"
            >
              <div class="flex items-center">
                <IconChevronDown class="w-5 h-5 text-theme-subtle mr-2 transition-transform duration-200" :class="{ 'rotate-180': isGroupExpanded(modelType) }" />
                <span class="font-medium text-theme-body">{{ $t(`provider.model_group_${modelType}`) }}</span>
                <span class="ml-2 rounded-full bg-gray-200 px-2 py-0.5 text-xs tabular-nums text-theme-body dark:bg-gray-700">
                  {{ modelQuery.trim() ? `${models.length}/${total}` : total }}
                </span>
              </div>
              <div class="flex items-center gap-1">
                <button class="p-1 text-action hover:text-[var(--accent-800)] dark:hover:text-action transition-colors" @click.stop="openAddModelDialog(modelType)">
                  <IconPlus class="w-5 h-5" />
                </button>
                <button class="p-1 text-status-success hover:text-green-800 dark:hover:text-status-success transition-colors disabled:opacity-50" :disabled="selectedProvider.status !== 'active'" :title="$t('provider.fetch_remote_models')" @click.stop="openFetchRemoteModels(modelType)">
                  <IconRefresh class="w-5 h-5" />
                </button>
              </div>
            </div>
            <div v-show="isGroupExpanded(modelType)" class="px-4 py-3 bg-white dark:bg-gray-900">
              <div v-if="models.length" class="space-y-2">
                <div
                  v-for="[modelId, modelConfig] in models"
                  :key="modelId"
                  class="flex items-center justify-between py-1 border-b border-divider-soft last:border-b-0"
                >
                  <div class="flex flex-1 min-w-0 flex-wrap items-center gap-x-2 gap-y-1 mr-2">
                    <span class="break-all text-sm text-theme-strong">{{ modelConfig.model_name }}</span>
                    <ModelCapabilityIcons
                      v-if="modelConfig.metadata?.capabilities"
                      :capabilities="modelConfig.metadata.capabilities"
                    />
                  </div>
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
                    <button class="p-1 text-action hover:text-[var(--accent-800)] dark:hover:text-action transition-colors disabled:opacity-50" :disabled="!providerSchema" @click="editModel(modelType, String(modelId), modelConfig)">
                      <IconSliders class="w-5 h-5" />
                    </button>
                    <button class="p-1 text-status-danger hover:text-red-800 dark:hover:text-status-danger transition-colors disabled:opacity-50" :disabled="!providerSchema" @click="removeModel(modelType, String(modelId))">
                      <IconClose class="w-5 h-5" />
                    </button>
                  </div>
                </div>
              </div>
              <div v-else class="text-sm text-theme-subtle text-center py-4">
                {{ $t('provider.no_models') }}
              </div>
              <div class="mt-2 flex items-center gap-2">
                <button class="px-3 py-1.5 text-sm border border-control rounded-lg text-theme-body hover:bg-gray-50 dark:hover:bg-gray-700 transition-colors disabled:opacity-50" :disabled="!providerSchema" @click="openAddModelDialog(modelType)">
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

    <ProviderCreateModal ref="createModal" :providers="providers" @created="loadProviders" />

    <!-- Add/Edit Model Dialog -->
    <Modal
      v-model="modelDialogVisible"
      content-class="max-w-md"
      :title="modelEditMode ? $t('provider.edit_model') : $t('provider.add_model')"
    >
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
          <UiInput v-model="modelForm.model_name" :disabled="addingModel || !!restoringModality" type="text" @blur="loadModelMetadata" class="w-full rounded-lg px-3 py-2 transition-colors" :placeholder="$t('provider.model_name_placeholder')" />
          <p class="text-xs text-theme-subtle mt-1">{{ $t('provider.model_name_hint') }}</p>
        </div>
        <p v-if="lookupStatus" class="mb-3 text-xs text-theme-subtle" role="status">{{ $t('provider.settings.' + lookupStatus) }}</p>
        <ConfigForm v-if="modelSchema" ref="modelConfigFormRef" v-model="modelForm.config" :schema="modelSchema" />
        <ModelSettings
          v-if="modelDialogVisible" v-model="modelForm.metadata" v-model:effort="modelForm.config.reasoning_effort"
          :restoring="restoringModality" :restore-disabled="addingModel || !modelForm.model_name.trim() || lookupStatus === 'loading'"
          @restore="restoreModality"
          :llm="modelForm.model_type === 'llm'" :provider-levels="effortField?.options"
        />
      </div>
      <template #footer>
        <UiButton variant="secondary" @click="modelDialogVisible = false">{{ $t('provider.cancel') }}</UiButton>
        <UiButton :disabled="addingModel || !!restoringModality" :dim-when-disabled="false" @click="handleAddModel">{{ $t('provider.save') }}</UiButton>
      </template>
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
    <Modal
      v-model="remoteModelDialogVisible"
      content-class="max-w-2xl"
      max-height="80vh"
      :title="$t('provider.fetch_remote_models')"
    >
      <div class="px-6 py-4 flex-1 overflow-hidden flex flex-col">
        <!-- Loading -->
        <div v-if="remoteModelsLoading" class="flex justify-center items-center py-12">
          <IconSpinner class="animate-spin h-8 w-8 text-action" />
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
              class="px-3 py-2 text-sm border border-control rounded-lg text-theme-body hover:bg-gray-50 dark:hover:bg-gray-700 transition-colors whitespace-nowrap"
              @click="toggleAllRemoteModels"
            >
              {{ filteredRemoteModels.every(m => m.selected) ? $t('provider.deselect_all') : $t('provider.select_all') }}
            </button>
          </div>
          <!-- Model list (scrollable) -->
          <div class="flex-1 overflow-y-auto border border-divider rounded-lg divide-y divide-gray-100 dark:divide-gray-800">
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
                <div class="flex flex-wrap items-center gap-x-2 gap-y-1">
                  <div class="text-sm font-medium text-theme-high truncate">{{ model.name || model.id }}</div>
                  <ModelCapabilityIcons
                    v-if="remoteModelDialogVisible && model.metadata?.capabilities"
                    :capabilities="model.metadata.capabilities"
                  />
                </div>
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
      <template #footer>
        <UiButton variant="secondary" @click="remoteModelDialogVisible = false">{{ $t('provider.cancel') }}</UiButton>
        <UiButton :disabled="remoteModelsLoading || !hasRemoteModelChanges" @click="handleSyncRemoteModels">{{ $t('provider.sync_models') }}</UiButton>
      </template>
    </Modal>
  </div>
</template>

<script setup lang="ts">
import UiLoadingPlaceholder from '@/components/ui/UiLoadingPlaceholder.vue'
import { ref, computed, onMounted, watch, nextTick } from 'vue'
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { useLocalized } from '@/composables/useLocalized'
import { useTheme } from '@/composables/useTheme'
import { notify } from '@/composables/useNotification'
import ProviderCreateModal from '@/components/ProviderCreateModal.vue'
import {
  getProviders, getProviderSchema,
  updateProvider, updateProviderStatus, deleteProvider,
  addModel, updateModel, getModels, deleteModel,
  fetchRemoteModels, lookupModelMetadata, syncModels, healthCheck,
} from '@/api/provider'
import ProviderOAuthLogin from '@/components/ProviderOAuthLogin.vue'
import ConfigForm from '@/components/common/ConfigForm.vue'
import ConfirmModal from '@/components/common/ConfirmModal.vue'
import Modal from '@/components/common/Modal.vue'
import UiSearchInput from '@/components/ui/UiSearchInput.vue'
import UiInput from '@/components/ui/UiInput.vue'
import UiButton from '@/components/ui/UiButton.vue'
import { IconClose, IconPlus, IconCpu, IconChevronDown, IconRefresh, IconSpinner, IconPulse, IconSliders, IconInfo } from '@/components/icons'
import ModelSettings from '@/components/ModelSettings.vue'
import ModelCapabilityIcons from '@/components/ModelCapabilityIcons.vue'
import type { ModelMetadata, ConfiguredModel, ProviderModels, ProviderResponse, RemoteModelInfo } from '@/types'

const router = useRouter()
const { t } = useI18n()
const { localize } = useLocalized()
const { isDark } = useTheme()

function goToModelConfig() {
  router.push('/configuration?tab=models')
}

const configFormRef = ref<InstanceType<typeof ConfigForm>>()
const createModal = ref<InstanceType<typeof ProviderCreateModal>>()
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
const editingLogin = ref(false)
const providerSchema = ref<any>(null)
const providerConfigValues = ref<Record<string, any>>({})
const providerModels = ref<ProviderModels>({})
const configOpen = ref(false)
const showConfig = computed(() => configOpen.value && !!selectedId.value)
const configPanel = ref<HTMLElement | null>(null)
const providerListLink = ref<HTMLElement | null>(null)
let providerButton: HTMLElement | null = null

async function openProvider(id: string, event: MouseEvent) {
  providerButton = event.currentTarget as HTMLElement
  configOpen.value = true
  void selectProvider(id)
  await nextTick()
  if (providerListLink.value?.offsetWidth) {
    configPanel.value?.scrollTo({ top: 0, behavior: 'instant' })
    providerListLink.value.focus({ preventScroll: true })
  }
}

async function backToProviders() {
  configOpen.value = false
  await nextTick()
  providerButton?.focus()
}

const providerQuery = ref('')
const filteredProviders = computed(() => {
  const query = providerQuery.value.trim().toLowerCase()
  if (!query) return providers.value
  return providers.value.filter(provider =>
    [provider.name, provider.type, localizeProviderType(provider)].some(value => value.toLowerCase().includes(query)),
  )
})

const modelQuery = ref('')
const modelGroups = computed(() => {
  const query = modelQuery.value.trim().toLowerCase()
  return (selectedProvider.value?.supported_model_types ?? []).map(modelType => {
    const entries = Object.entries(providerModels.value[modelType] ?? {})
    const models = query
      ? entries.filter(([id, model]) => id.toLowerCase().includes(query) || model.model_name.toLowerCase().includes(query))
      : entries
    return { modelType, models, total: entries.length }
  }).filter(group => !query || group.models.length)
})

const activeModelGroups = ref<string[]>([])
const collapsedSearchGroups = ref<string[]>([])
watch(selectedId, () => { modelQuery.value = '' })
watch(modelQuery, () => { collapsedSearchGroups.value = [] })

function isGroupExpanded(modelType: string) {
  return modelQuery.value.trim()
    ? !collapsedSearchGroups.value.includes(modelType)
    : activeModelGroups.value.includes(modelType)
}
const providerName = ref('')
const saving = ref(false)
const togglingIds = ref(new Set<string>())
const schemaLoading = ref(false)
const schemaError = ref(false)
let selectProviderRequestId = 0
const schemaCache = new Map<string, Record<string, any>>()
const pendingSchemas = new Map<string, Promise<Record<string, any>>>()

// Add model
const modelDialogVisible = ref(false)
const modelForm = ref({ model_name: '', model_type: '', config: {} as Record<string, any>, metadata: {} as ModelMetadata })
const modelSchema = computed(() => {
  const fields = providerSchema.value?.model_config?.[modelForm.value.model_type]
  if (!fields || modelForm.value.model_type !== 'llm') return fields
  const { reasoning_effort, ...rest } = fields
  return rest
})
const effortField = computed(() => providerSchema.value?.model_config?.[modelForm.value.model_type]?.reasoning_effort)
const lookupStatus = ref('')
const restoringModality = ref<'input_modalities' | 'output_modalities'>()
let metadataName = ''
let pendingLookup: Promise<void> | undefined
const addingModel = ref(false)
const modelEditMode = ref(false)
const originalModelId = ref('')

// Health check
const healthCheckingKey = ref<string | null>(null)

// Fetch remote models
const remoteModelDialogVisible = ref(false)
const remoteModels = ref<Array<RemoteModelInfo & { selected: boolean }>>([])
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
  const groups = modelQuery.value.trim() ? collapsedSearchGroups.value : activeModelGroups.value
  const idx = groups.indexOf(modelType)
  if (idx >= 0) {
    groups.splice(idx, 1)
  } else {
    groups.push(modelType)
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

function loadProviderSchema(type: string) {
  const pending = pendingSchemas.get(type)
  if (pending) return pending

  const request = getProviderSchema(type).then(({ data }) => {
    schemaCache.set(type, data)
    return data
  }).finally(() => pendingSchemas.delete(type))
  pendingSchemas.set(type, request)
  return request
}

async function selectProvider(id: string) {
  const provider = providers.value.find(p => p.id === id)
  if (!provider || (selectedId.value === id && !schemaError.value)) return

  const currentRequestId = ++selectProviderRequestId
  const isCurrent = () => selectProviderRequestId === currentRequestId && selectedId.value === id
  if (selectedId.value !== id) {
    selectedId.value = id
    providerConfigValues.value = deepClone(provider.config || {})
    providerName.value = provider.name || ''
    providerModels.value = {}
    activeModelGroups.value = []
  }

  providerSchema.value = schemaCache.get(provider.type) ?? null
  schemaLoading.value = !providerSchema.value
  schemaError.value = false

  const modelsRequest = getModels(id).then(({ data }) => {
    if (isCurrent()) providerModels.value = deepClone(data || {})
  }).catch((error) => {
    console.error('Error loading provider models:', error)
    if (isCurrent()) providerModels.value = {}
  })

  if (schemaLoading.value) {
    try {
      const schema = await loadProviderSchema(provider.type)
      if (isCurrent()) providerSchema.value = schema
    } catch (error) {
      console.error('Error loading provider schema:', error)
      if (isCurrent()) schemaError.value = true
    } finally {
      if (isCurrent()) schemaLoading.value = false
    }
  }
  await modelsRequest
}

async function saveProviderConfig() {
  if (schemaLoading.value || !selectedId.value || togglingIds.value.has(selectedId.value)) return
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
  modelForm.value = { model_name: '', model_type: modelType, config: {}, metadata: { capabilities: {}, reasoning_options: {} } }
  restoringModality.value = undefined
  metadataName = lookupStatus.value = ''
  pendingLookup = undefined
  modelDialogVisible.value = true
}

async function restoreModality(key: 'input_modalities' | 'output_modalities') {
  const form = modelForm.value
  const providerId = selectedId.value
  const name = form.model_name.trim()
  if (!providerId || !name || restoringModality.value || addingModel.value || lookupStatus.value === 'loading') return
  restoringModality.value = key
  try {
    const { data } = await lookupModelMetadata(providerId, form.model_type, name)
    if (!modelDialogVisible.value || form !== modelForm.value || providerId !== selectedId.value || name !== form.model_name.trim()) return
    const modes = data.capabilities?.[key]
    if (!modes) {
      notify(t('provider.settings.unavailable'), 'warning')
      return
    }
    form.metadata.capabilities![key] = modes
  } catch (error) {
    console.warn('Model modality defaults lookup failed', error)
    if (modelDialogVisible.value && form === modelForm.value) notify(t('provider.settings.restore_failed'), 'error')
  } finally {
    if (form === modelForm.value) restoringModality.value = undefined
  }
}

function loadModelMetadata() {
  const form = modelForm.value
  const name = form.model_name.trim()
  const providerId = selectedId.value
  if (!providerId || !modelDialogVisible.value || name === metadataName) return pendingLookup
  if (metadataName) {
    form.metadata = { capabilities: {}, reasoning_options: {} }
    delete form.config.reasoning_effort
  }
  restoringModality.value = undefined
  metadataName = name
  if (!name) {
    lookupStatus.value = ''
    pendingLookup = undefined
    return
  }
  lookupStatus.value = 'loading'
  const request = lookupModelMetadata(providerId, form.model_type, name).then(({ data }) => {
    if (request !== pendingLookup) return
    const manual = form.metadata
    form.metadata = {
      ...data,
      limits: { ...data.limits, ...manual.limits },
      pricing: { ...data.pricing, ...manual.pricing },
      capabilities: { ...data.capabilities, ...manual.capabilities },
      reasoning_options: { ...data.reasoning_options, ...manual.reasoning_options },
    }
    lookupStatus.value = Object.keys(data).length ? 'loaded' : 'missing'
  }).catch((error: unknown) => {
    if (request !== pendingLookup) return
    console.warn('Model metadata lookup failed', error)
    lookupStatus.value = 'failed'
  })
  pendingLookup = request
  return request
}

async function handleAddModel() {
  if (addingModel.value || restoringModality.value || !selectedId.value || !modelForm.value.model_name.trim()) return
  const providerId = selectedId.value
  const isEdit = modelEditMode.value
  const modelName = modelForm.value.model_name.trim()
  const models = providerModels.value[modelForm.value.model_type] || {}
  const duplicate = Object.entries(models).some(([id, entry]) =>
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
    const form = modelForm.value
    await loadModelMetadata()
    if (!modelDialogVisible.value || form !== modelForm.value || selectedId.value !== providerId) return
    const pricing = { ...form.metadata.pricing }
    if (!form.metadata.capabilities?.input_modalities?.includes('audio')) delete pricing.input_audio
    if (!form.metadata.capabilities?.output_modalities?.includes('audio')) delete pricing.output_audio
    const prices = Object.values(pricing).filter(n => n !== undefined)
    if (prices.some(n => !Number.isFinite(n) || n < 0)) {
      notify(t('provider.settings.pricing.invalid'), 'error')
      return
    }
    const metadata = deepClone(form.metadata)
    if (prices.length) metadata.pricing = pricing
    else delete metadata.pricing
    if (Object.values(metadata.limits ?? {}).some(n => n !== undefined && (!Number.isSafeInteger(n) || n < 0))) {
      notify(t('provider.settings.invalid'), 'error')
      return
    }
    if (metadata.reasoning_options && !Object.values(metadata.reasoning_options).some(v => v !== undefined)) {
      delete metadata.reasoning_options
    }
    const payload = { model_name: modelName, config: form.config, metadata }
    if (isEdit) {
      await updateModel(providerId, form.model_type, originalModelId.value, payload)
    } else {
      await addModel(providerId, { model_type: form.model_type, ...payload })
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

function editModel(modelType: string, modelId: string, entry: ConfiguredModel) {
  if (!providerSchema.value) return
  modelEditMode.value = true
  originalModelId.value = modelId
  modelForm.value = {
    model_name: entry.model_name,
    model_type: modelType,
    config: deepClone(entry.config ?? {}),
    metadata: { capabilities: {}, reasoning_options: {}, ...deepClone(entry.metadata ?? {}) },
  }
  restoringModality.value = undefined
  metadataName = entry.model_name.trim()
  lookupStatus.value = ''
  pendingLookup = undefined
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
    const existingIds = new Set(Object.values(existingModels).map(entry => entry.model_name))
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

  const addModels = remoteModels.value
    .filter(m => m.selected && !existing.has(m.id))
    .map(({ id, name, description, metadata }) => ({ id, name, description, metadata }))
  const deleteIds = remoteModels.value
    .filter(m => !m.selected && existing.has(m.id))
    .map(m => m.id)

  if (addModels.length === 0 && deleteIds.length === 0) return

  try {
    const res = await syncModels(providerId, remoteModelType.value, {
      add_models: addModels,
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
      notify(t('provider.sync_failed', { count: addModels.length + deleteIds.length }) + (error?.message ? ': ' + error.message : ''), 'error')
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


