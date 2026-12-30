<template>
  <section class="space-y-3 rounded-xl border border-divider p-4 text-sm text-theme-body">
    <div class="flex items-center justify-between gap-2">
      <h3 class="font-medium">{{ t('onboarding.adapter') }}</h3>
      <UiButton variant="secondary" class="inline-flex items-center gap-1.5" :disabled="loading" @click="adapterForm?.openCreateDialog()">
        <IconPlus class="h-4 w-4" aria-hidden="true" />
        {{ t('adapter.add') }}
      </UiButton>
    </div>
    <div v-if="failed" role="alert" class="flex items-center justify-between gap-2 text-status-danger">
      {{ t('adapter.load_failed') }}
      <UiButton variant="secondary" @click="loadAdapters">{{ t('common.refresh') }}</UiButton>
    </div>
    <p v-else-if="!loading && !adapters.length" class="text-theme-subtle">{{ t('adapter.no_adapters') }}</p>
    <div v-for="adapter in adapters" :key="adapter.id" class="flex items-center gap-2 border-t border-divider pt-3 sm:gap-4">
      <div class="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border border-divider bg-[var(--color-surface)]">
        <img v-if="adapterIcon(adapter)" :src="adapterIcon(adapter)" alt="" class="h-6 w-6 object-contain" />
        <IconTerminal v-else class="h-5 w-5 text-theme-subtle" aria-hidden="true" />
      </div>
      <div class="min-w-0 flex-1">
        <p class="truncate font-medium text-theme-high" :title="adapter.name">{{ adapter.name }}</p>
        <p class="mt-0.5 truncate text-xs text-theme-subtle" :title="platformName(adapter)">{{ platformName(adapter) }}</p>
      </div>
      <AdapterErrorDetails v-if="adapter.error" :error="adapter.error" />
      <ToggleSwitch
        :model-value="adapter.status === 'active'" :aria-label="adapter.name"
        :disabled="loading || updating.has(adapter.id)"
        @update:model-value="toggleStatus(adapter, $event)"
      />
      <UiButton variant="secondary" class="shrink-0" :disabled="loading || updating.has(adapter.id)" @click="adapterForm?.openEditDialog(adapter)">
        {{ t('adapter.edit') }}
      </UiButton>
    </div>
    <AdapterFormModal ref="adapterForm" :adapters="adapters" @saved="loadAdapters" />
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { getAdapters } from '@/api/adapter'
import { useAdapterList } from '@/composables/useAdapterList'
import { IconPlus, IconTerminal } from '@/components/icons'
import ToggleSwitch from '@/components/common/ToggleSwitch.vue'
import type { AdapterResponse } from '@/types'
import UiButton from '@/components/ui/UiButton.vue'
import AdapterErrorDetails from './AdapterErrorDetails.vue'
import AdapterFormModal from './AdapterFormModal.vue'

const { t } = useI18n()
const adapterForm = ref<InstanceType<typeof AdapterFormModal>>()
const adapters = ref<AdapterResponse[]>([])
const { adapterIcon, platformName, updating, toggleStatus } = useAdapterList(updated => {
  adapters.value = adapters.value.map(item => item.id === updated.id ? updated : item)
})
const loading = ref(false)
const failed = ref(false)

async function loadAdapters() {
  loading.value = true
  failed.value = false
  try {
    adapters.value = (await getAdapters()).data
  } catch (error) {
    failed.value = true
    console.error('Failed to load adapters:', error)
  } finally {
    loading.value = false
  }
}

onMounted(loadAdapters)
</script>
