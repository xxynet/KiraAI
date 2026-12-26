<template>
  <div class="page-background"></div>
  <router-view />
  <div
    v-if="countdown"
    role="timer"
    class="pointer-events-none fixed left-1/2 top-3 z-[190] flex -translate-x-1/2 items-center gap-2 whitespace-nowrap rounded-full border border-amber-300/70 bg-gradient-to-r from-red-950 via-red-800 to-red-950 px-4 py-1 text-sm font-medium text-amber-100 shadow-lg"
  >
    <span aria-hidden="true" class="text-amber-300">&#10022;</span>
    {{ $t('seasonal.countdown') }}
    <strong class="min-w-[2ch] text-center text-xl tabular-nums text-amber-200">{{ countdown }}</strong>
  </div>
  <MidnightFireworks v-if="fireworks" :midnight="fireworks" />
  <NotificationContainer />
</template>

<script setup lang="ts">
import { watchEffect } from 'vue'
import { useSeasonalTouches } from '@/composables/useSeasonalTouches'
import { useAppStore } from '@/stores/app'
import MidnightFireworks from '@/components/seasonal/MidnightFireworks.vue'
import NotificationContainer from '@/components/common/NotificationContainer.vue'

// Initialize theme on app load
const appStore = useAppStore()
appStore.setTheme(appStore.theme)

const { holidayAccent, countdown, fireworks } = useSeasonalTouches({ trackMidnight: true })
watchEffect(() => {
  const root = document.documentElement
  if (holidayAccent.value) root.dataset.accentTheme = holidayAccent.value
  else delete root.dataset.accentTheme
})
</script>
