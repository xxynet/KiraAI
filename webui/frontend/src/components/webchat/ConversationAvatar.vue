<template>
  <span class="flex h-12 w-12 shrink-0 items-center justify-center overflow-hidden rounded-full border border-divider bg-white/50 text-theme-body dark:bg-gray-900/40">
    <img v-if="image && !failed" :src="image" alt="" class="h-full w-full object-cover" @error="failed = true" />
    <IconRobot v-else class="h-6 w-6" />
  </span>
</template>

<script setup lang="ts">
import { ref, watch } from 'vue'
import { IconRobot } from '@/components/icons'
const props = defineProps<{ image?: string }>()
const failed = ref(false)
watch(() => props.image, () => { failed.value = false })
</script>
