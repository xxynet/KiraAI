<template>
  <section class="rounded-xl border border-divider bg-gradient-to-br from-blue-50/80 to-transparent p-4 dark:from-blue-950/30">
    <div class="flex items-center justify-between gap-3">
      <div class="min-w-0">
        <h4 class="break-words font-semibold text-theme-strong">
          {{ t(failed ? 'header.update_failed' : 'header.update_progress_title') }}
          {{ progress.target_version }}
        </h4>
        <p class="mt-1 break-words text-xs text-theme-subtle">{{ progress.message }}</p>
      </div>
      <span class="text-xl font-semibold tabular-nums" :class="failed ? 'text-status-danger' : 'text-status-info'">
        {{ progress.overall_percent }}%
      </span>
    </div>
    <div
      role="progressbar"
      :aria-label="t('header.update_progress_title')"
      :aria-valuenow="progress.overall_percent"
      class="mt-3 h-2 overflow-hidden rounded-full bg-status-info-soft"
    >
      <div
        class="h-full rounded-full motion-safe:transition-[width] duration-300"
        :class="failed ? 'bg-red-500' : 'bg-blue-500'"
        :style="{ width: progress.overall_percent + '%' }"
      />
    </div>

    <ol class="mt-4 space-y-2 text-sm">
      <li v-for="stage in stages" :key="stage.name" :class="colors[stage.status]">
        <div class="flex items-center gap-2">
          <IconCheck v-if="stage.status === 'done'" class="h-4 w-4" aria-hidden="true" />
          <IconSpinner v-else-if="stage.status === 'running'" class="h-4 w-4 motion-safe:animate-spin" aria-hidden="true" />
          <IconClose v-else-if="stage.status === 'failed'" class="h-4 w-4" aria-hidden="true" />
          <span v-else class="mx-1 h-2 w-2 rounded-full border border-current opacity-60" />
          <span>{{ t('header.update_stage_' + stage.name) }}</span>
          <span class="ml-auto text-xs tabular-nums">
            {{ stage.percent == null ? t('header.update_stage_' + stage.status) : stage.percent + '%' }}
          </span>
        </div>
        <div v-if="stage.downloading" class="ml-6 mt-1.5 pb-1">
          <div
            role="progressbar"
            :aria-label="t('header.update_stage_' + stage.name)"
            :aria-valuenow="stage.percent"
            class="h-1.5 overflow-hidden rounded-full bg-status-info-soft"
          >
            <div
              class="h-full rounded-full bg-blue-500"
              :class="stage.percent == null ? 'download-pending w-1/3' : 'motion-safe:transition-[width] duration-300'"
              :style="stage.percent == null ? undefined : { width: stage.percent + '%' }"
            />
          </div>
          <p v-if="stage.received != null" class="mt-1 text-xs tabular-nums text-theme-subtle">
            {{ formatBytes(stage.received) }}<template v-if="stage.total"> / {{ formatBytes(stage.total) }}</template>
          </p>
        </div>
      </li>
    </ol>
    <p v-if="failed" class="mt-3 text-sm text-status-danger">{{ t('header.update_rollback_notice') }}</p>
  </section>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { IconCheck, IconClose, IconSpinner } from '@/components/icons'
import type { ReleaseUpdateProgress } from '@/types'

const props = defineProps<{ progress: ReleaseUpdateProgress }>()
const { t } = useI18n()
const failed = computed(() => props.progress.status === 'failed')
const colors = {
  pending: 'text-theme-subtle',
  running: 'text-status-info font-medium',
  done: 'text-status-success',
  failed: 'text-status-danger',
}
const stages = computed(() => ['webui', 'download', 'verify', 'apply', 'dependencies', 'restart'].map(name => {
  const item = props.progress.stages[name]
  const status: keyof typeof colors = item?.status === 'running' ? (failed.value ? 'failed' : 'running')
    : item?.status === 'done' ? 'done' : 'pending'
  const downloading = status === 'running' && (name === 'webui' || name === 'download')
  const received = item?.downloaded_bytes
  const total = item?.total_bytes
  const percent = downloading && total && received != null ? Math.min(100, Math.floor(received / total * 100)) : undefined
  return { name, status, downloading, received, total, percent }
}))

function formatBytes(bytes: number) {
  if (bytes < 1024) return bytes + ' B'
  if (bytes < 1024 ** 2) return (bytes / 1024).toFixed(1) + ' KiB'
  return (bytes / 1024 ** 2).toFixed(1) + ' MiB'
}
</script>

<style scoped>
@media (prefers-reduced-motion: no-preference) {
  .download-pending { animation: download-slide 1.3s ease-in-out infinite alternate; }
}

@keyframes download-slide {
  to { transform: translateX(200%); }
}
</style>
