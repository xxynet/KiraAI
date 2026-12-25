<template>
  <span class="inline-block max-w-full truncate text-[10px] font-medium px-2 py-0.5 rounded-full bg-blue-50 text-status-info dark:bg-blue-900/30" :title="label">
    {{ label }}
  </span>
</template>

<script setup lang="ts">
defineProps<{ label: string }>()
</script>
