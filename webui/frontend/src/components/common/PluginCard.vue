<template>
  <div
    class="glass-card rounded-lg shadow p-4 flex flex-col"
    :class="[error ? 'ring-1 ring-red-300 dark:ring-red-700' : '', 'cursor-pointer focus:outline-none']"
    role="button"
    tabindex="0"
    @click="onCardClick"
    @keydown.enter="onCardKeydown"
    @keydown.space="onCardKeydown"
  >
    <div class="flex items-start justify-between mb-3">
      <div class="flex min-w-0 items-start gap-3">
        <div v-if="displayIcon" class="flex h-10 w-10 shrink-0 items-center justify-center overflow-hidden rounded-[10px]">
          <img :src="displayIcon" :alt="''" class="h-full w-full object-contain" />
        </div>
        <div class="min-w-0">
          <div class="text-base font-semibold text-theme-high truncate">{{ name || id }}</div>
          <div v-if="version || author" class="mt-1 text-xs text-theme-subtle">
            {{ version ? `v${version}` : '' }}{{ version && author ? ' · ' : '' }}{{ author || '' }}
            <span v-if="hasUpdate" class="ml-2 inline-flex items-center px-1.5 py-0.5 text-[10px] font-medium rounded-full bg-green-50 text-status-success dark:bg-green-900/30">
              {{ $t('plugin.update_available') }}
            </span>
          </div>
          <div v-if="coreVersion" class="mt-1 text-xs text-theme-faint">
            {{ $t('plugin.core_version') }}: {{ coreVersion }}
          </div>
          <div v-if="status === 'installing'" class="mt-2 flex items-center gap-1.5 text-xs">
            <IconSpinner class="animate-spin h-3.5 w-3.5 text-yellow-500" />
            <span class="text-status-warning">{{ $t('plugin.status_installing') }}</span>
          </div>
          <div v-else-if="status === 'loading'" class="mt-2 flex items-center gap-1.5 text-xs">
            <IconSpinner class="animate-spin h-3.5 w-3.5 text-blue-500" />
            <span class="text-status-info">{{ $t('plugin.status_loading') }}</span>
          </div>
          <div v-else-if="status === 'pending'" class="mt-2 flex items-center gap-1.5 text-xs">
            <span class="inline-block h-2 w-2 rounded-full bg-gray-400"></span>
            <span class="text-theme-subtle">{{ $t('plugin.status_pending') }}</span>
          </div>
          <div v-if="error" class="mt-2 min-w-0 flex items-start gap-1.5 rounded-md bg-red-50 dark:bg-red-900/20 px-2 py-1.5 text-xs text-status-danger overflow-hidden">
            <IconInfo class="w-3.5 h-3.5 flex-shrink-0 mt-0.5" />
            <span class="min-w-0 break-all line-clamp-6">{{ error }}</span>
          </div>
        </div>
      </div>
      <div class="flex items-start space-x-2">
        <!-- Repo link -->
        <a
          v-if="safeRepo"
          :href="safeRepo"
          target="_blank"
          rel="noopener noreferrer"
          class="inline-flex items-center text-theme-subtle text-theme-subtle-hover transition-colors mt-1"
          :title="$t('plugin.repo_link')"
          @click.stop
        >
          <IconGithub class="w-4 h-4" />
        </a>
        <!-- Enable/disable toggle (installed mode) -->
        <ToggleSwitch
          v-if="mode === 'installed' && !error"
          class="ml-2"
          :model-value="enabled"
          :disabled="operationsBusy"
          :aria-label="name"
          @click.stop="emit('toggle')"
        />
      </div>
    </div>
    <p v-if="description" class="text-sm text-theme-supporting line-clamp-3 mb-3">
      {{ description }}
    </p>
    <div v-if="tags && tags.length" class="flex flex-wrap gap-1.5 mb-3">
      <span
        v-for="tag in tags"
        :key="tag"
        class="inline-block text-[10px] font-medium px-2 py-0.5 rounded-full bg-blue-50 text-status-info dark:bg-blue-900/30"
      >
        {{ tag }}
      </span>
    </div>
    <div class="mt-auto">
      <div v-if="mode === 'installed'" class="text-xs font-mono text-theme-faint break-all mb-3">{{ id }}</div>
      <!-- Installed mode: Configure / Reload / Uninstall buttons -->
      <div v-if="mode === 'installed'" class="flex items-center justify-end space-x-3">
        <button
          v-if="hasUpdate && !builtin"
          type="button"
          class="px-3 py-1.5 text-xs font-medium rounded-md border transition-colors"
          :class="updating
            ? 'border-divider text-theme-faint cursor-wait'
            : 'border-green-300 text-status-success hover:bg-green-50 dark:border-green-600 dark:hover:bg-green-900/30'"
          :disabled="updating"
          @click.stop="!updating && emit('update')"
        >
          <span v-if="updating" class="flex items-center">
            <IconSpinner class="animate-spin h-3 w-3 mr-1" />
            {{ queued ? $t('plugin.update_stage_queued') : $t('plugin.updating') }}
          </span>
          <span v-else>{{ $t('plugin.update') }}</span>
        </button>
        <button
          v-if="!error"
          type="button"
          class="px-3 py-1.5 text-xs font-medium rounded-md border border-control text-theme-body hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors"
          @click.stop="emit('configure')"
        >
          {{ $t('plugin.configure') }}
        </button>
        <button
          v-if="!builtin"
          type="button"
          class="px-3 py-1.5 text-xs font-medium rounded-md border transition-colors"
          :class="reloading
            ? 'border-divider text-theme-faint cursor-wait'
            : 'border-control text-theme-body hover:bg-gray-50 dark:hover:bg-gray-800'"
          :disabled="reloading || operationsBusy"
          @click.stop="!reloading && !operationsBusy && emit('reload')"
        >
          <span v-if="reloading" class="flex items-center">
            <IconSpinner class="animate-spin h-3 w-3 mr-1" />
            {{ $t('plugin.reloading') }}
          </span>
          <span v-else>{{ $t('plugin.reload') }}</span>
        </button>
        <button
          type="button"
          class="px-3 py-1.5 text-xs font-medium rounded-md border transition-colors"
          :class="uninstallable
            ? 'border-red-300 text-status-danger hover:bg-red-50 dark:border-red-600 dark:hover:bg-red-900/30'
            : 'border-divider text-theme-faint cursor-not-allowed'"
          :disabled="!uninstallable || operationsBusy"
          @click.stop="uninstallable && !operationsBusy && emit('uninstall')"
        >
          {{ $t('plugin.uninstall') }}
        </button>
      </div>
      <!-- Store mode: Install / Update button -->
      <div v-if="mode === 'store'" class="flex items-center justify-end gap-3">
        <button
          type="button"
          class="mr-auto inline-flex items-center gap-1.5 rounded-md px-2 py-1.5 text-xs font-medium text-theme-subtle transition-colors hover:bg-gray-100 hover:text-theme-high dark:hover:bg-gray-800"
          @click.stop="emit('comments')"
        >
          <IconChat class="h-4 w-4" />
          {{ $t('pluginComments.title') }}
        </button>
        <button
          v-if="installed && hasUpdate"
          type="button"
          class="px-3 py-1.5 text-xs font-medium rounded-md border transition-colors"
          :class="updating
            ? 'border-divider text-theme-faint cursor-wait'
            : 'border-green-300 text-status-success hover:bg-green-50 dark:border-green-600 dark:hover:bg-green-900/30'"
          :disabled="updating"
          @click.stop="!updating && emit('update')"
        >
          <span v-if="updating" class="flex items-center">
            <IconSpinner class="animate-spin h-3 w-3 mr-1" />
            {{ queued ? $t('plugin.update_stage_queued') : $t('plugin.updating') }}
          </span>
          <span v-else>{{ $t('plugin.update') }}</span>
        </button>
        <button
          v-else
          type="button"
          class="px-3 py-1.5 text-xs font-medium rounded-md border transition-colors"
          :class="installed
            ? 'border-divider text-theme-faint cursor-default'
            : 'border-blue-300 text-status-info hover:bg-blue-50 dark:border-blue-600 dark:hover:bg-blue-900/30'"
          :disabled="installed || installing"
          @click.stop="!installed && !installing && emit('install')"
        >
          <span v-if="installing" class="flex items-center">
            <IconSpinner class="animate-spin h-3 w-3 mr-1" />
            {{ $t('pluginStore.installing') }}
          </span>
          <span v-else>{{ installed ? $t('pluginStore.installed') : $t('pluginStore.install') }}</span>
        </button>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { IconInfo, IconGithub, IconSpinner, IconChat } from '@/components/icons'
import { useTheme } from '@/composables/useTheme'
import ToggleSwitch from '@/components/common/ToggleSwitch.vue'

const props = withDefaults(defineProps<{
  id: string
  name: string
  version?: string
  author?: string
  description?: string
  repo?: string | null
  mode: 'installed' | 'store'
  // installed mode
  enabled?: boolean
  builtin?: boolean
  uninstallable?: boolean
  tags?: string[]
  coreVersion?: string | null
  error?: string | null
  status?: string
  icon?: string | null
  iconDark?: string | null
  reloading?: boolean
  // update
  hasUpdate?: boolean
  latestVersion?: string | null
  updating?: boolean
  queued?: boolean
  operationsBusy?: boolean
  // store mode
  installed?: boolean
  installing?: boolean
}>(), {
  version: '',
  author: '',
  description: '',
  repo: null,
  enabled: true,
  builtin: false,
  uninstallable: false,
  tags: () => [],
  coreVersion: null,
  error: null,
  status: 'ready',
  icon: null,
  iconDark: null,
  reloading: false,
  hasUpdate: false,
  latestVersion: null,
  updating: false,
  queued: false,
  operationsBusy: false,
  installed: false,
  installing: false,
})

const emit = defineEmits<{
  comments: []
  details: []
  toggle: []
  configure: []
  uninstall: []
  install: []
  reload: []
  update: []
}>()

const { isDark } = useTheme()
const displayIcon = computed(() => isDark.value ? props.iconDark || props.icon : props.icon)

function onCardClick(event: MouseEvent) {
  const target = event.target
  if (target instanceof Element && target.closest('a, button, input, select, textarea')) return
  emit('details')
}

function onCardKeydown(event: KeyboardEvent) {
  if (event.target !== event.currentTarget) return
  event.preventDefault()
  emit('details')
}

const safeRepo = computed(() => {
  if (typeof props.repo !== 'string' || !props.repo) return null
  try {
    const parsed = new URL(props.repo)
    if (parsed.protocol === 'http:' || parsed.protocol === 'https:') {
      return parsed.toString()
    }
  } catch { /* invalid URL */ }
  return null
})
</script>
