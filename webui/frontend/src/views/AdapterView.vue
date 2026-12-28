<template>
  <div>
    <!-- Header -->
    <div class="flex justify-between items-center mb-6">
      <h3 class="text-lg font-semibold text-theme-strong">
        {{ $t('pages.adapter.title') }}
      </h3>
      <button
        class="bg-[var(--color-button-primary-bg)] text-[var(--color-button-primary-text)] px-4 py-2 rounded-lg hover:bg-[var(--color-button-primary-hover-bg)] transition-colors flex items-center"
        @click="adapterForm?.openCreateDialog()"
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
              <span class="truncate">{{ platformName(adapter) }}</span>
            </div>
          </div>
          <ToggleSwitch
            :model-value="adapter.status === 'active'"
            show-state
            :aria-label="adapter.name"
            :disabled="updating.has(adapter.id)"
            @update:model-value="toggleStatus(adapter, $event)"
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
            @click="adapterForm?.openEditDialog(adapter)"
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

    <AdapterFormModal ref="adapterForm" :adapters="adapters" @saved="loadAdapters()" />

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
import { ref, onMounted, onBeforeUnmount } from 'vue'
import { useI18n } from 'vue-i18n'
import { useAdapterList } from '@/composables/useAdapterList'
import { notify } from '@/composables/useNotification'
import { getAdapters, deleteAdapter } from '@/api/adapter'
import AdapterFormModal from '@/components/AdapterFormModal.vue'
import ConfirmModal from '@/components/common/ConfirmModal.vue'
import Modal from '@/components/common/Modal.vue'
import ToggleSwitch from '@/components/common/ToggleSwitch.vue'
import { IconPlus, IconTerminal } from '@/components/icons'
import type { AdapterError, AdapterResponse } from '@/types'

const { t } = useI18n()

const adapterForm = ref<InstanceType<typeof AdapterFormModal>>()
const confirmModalRef = ref<InstanceType<typeof ConfirmModal>>()

const errorDialogVisible = ref(false)
const selectedError = ref<AdapterError | null>(null)
let adapterRefreshTimer: ReturnType<typeof setTimeout> | null = null
let disposed = false
let adapterLoadId = 0

const adapters = ref<AdapterResponse[]>([])

const confirmTitle = ref('')
const confirmMessage = ref('')
let deleteTargetId: string | null = null

const { adapterIcon, platformName, updating, toggleStatus } = useAdapterList(() => loadAdapters())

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

async function refreshAdapters() {
  await loadAdapters(true)
  if (!disposed) adapterRefreshTimer = setTimeout(refreshAdapters, 5000)
}

onBeforeUnmount(() => {
  disposed = true
  if (adapterRefreshTimer) clearTimeout(adapterRefreshTimer)
})
onMounted(() => {
  void loadAdapters().then(() => {
    if (!disposed) adapterRefreshTimer = setTimeout(refreshAdapters, 5000)
  })
})
</script>
