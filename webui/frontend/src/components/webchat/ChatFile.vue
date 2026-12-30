<template>
  <a :href="url || undefined" :download="downloadName" :title="name"
    class="flex min-h-10 w-60 max-w-full items-center gap-2.5 rounded focus-visible:outline-[var(--accent-500)]">
    <svg aria-hidden="true" viewBox="0 0 28 32" class="h-8 w-7 shrink-0" :class="color">
      <path fill="currentColor" d="M4 0h14l9 9v19q0 4-4 4H4q-3 0-3-4V4q0-4 3-4"/>
      <path fill="white" opacity=".45" d="M18 0v6q0 3 3 3h6Z"/>
      <text x="14" y="24" fill="white" text-anchor="middle" font-size="8" font-weight="700">{{ extension.slice(1, 5).toUpperCase() || '···' }}</text>
    </svg>
    <div class="min-w-0 flex-1">
      <div class="flex text-sm font-medium text-theme-strong">
        <span class="truncate">{{ name.slice(0, name.length - extension.length) }}</span><span class="max-w-full shrink-0 truncate">{{ extension }}</span>
      </div>
      <p v-if="size" class="text-xs text-theme-subtle">{{ size }}</p>
    </div>
    <IconDownload v-if="url" class="chat-media-link h-5 w-5 shrink-0" :aria-label="$t('sessions.history.download')" />
  </a>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { IconDownload } from '@/components/icons'

const props = defineProps<{ name: string; size: string; url: string; downloadName: string }>()
const extension = computed(() => props.name.match(/.([.][a-z0-9]+)$/i)?.[1] ?? '')
const color = computed(() => {
  const ext = extension.value.toLowerCase()
  if (ext === '.pdf') return 'text-red-500'
  if (['.wav', '.mp3', '.flac', '.ogg', '.m4a'].includes(ext)) return 'text-violet-500'
  if (['.xlsx', '.xls', '.csv'].includes(ext)) return 'text-emerald-600'
  if (['.zip', '.rar', '.7z'].includes(ext)) return 'text-amber-600'
  return 'text-blue-500'
})
</script>
