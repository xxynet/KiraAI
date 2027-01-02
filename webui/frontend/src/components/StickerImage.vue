<template>
  <div class="absolute inset-0 grid place-items-center text-theme-subtle" :aria-busy="state === 'loading'">
    <IconSpinner v-if="state === 'loading'" class="h-7 w-7 animate-spin" aria-hidden="true" />
    <div v-if="state === 'error'" class="flex flex-col items-center gap-2 text-sm">
      <IconWarning class="h-7 w-7" aria-hidden="true" />
      {{ $t('sticker.load_failed') }}
    </div>
    <img
      v-else
      :src="src"
      :alt="alt"
      loading="lazy"
      class="absolute inset-0 h-full w-full object-contain"
      :class="{ invisible: state === 'loading', 'opacity-50': !enabled, 'transition-opacity': state === 'ready' }"
      @load="state = 'ready'"
      @error="state = 'error'"
    />
  </div>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import { IconSpinner, IconWarning } from '@/components/icons'

defineProps<{ src: string; alt: string; enabled: boolean }>()
const state = ref<'loading' | 'ready' | 'error'>('loading')
</script>
