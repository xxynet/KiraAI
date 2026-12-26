<template>
  <div class="page-background"></div>
  <router-view />
  <NotificationContainer />
</template>

<script setup lang="ts">
import { watchEffect } from 'vue'
import { useSeasonalTouches } from '@/composables/useSeasonalTouches'
import { useAppStore } from '@/stores/app'
import NotificationContainer from '@/components/common/NotificationContainer.vue'

// Initialize theme on app load
const appStore = useAppStore()
appStore.setTheme(appStore.theme)

const { holidayAccent } = useSeasonalTouches()
watchEffect(() => {
  const root = document.documentElement
  if (holidayAccent.value) root.dataset.accentTheme = holidayAccent.value
  else delete root.dataset.accentTheme
})
</script>
