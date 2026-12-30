<template>
  <span class="inline-block max-w-full truncate text-[10px] font-medium px-2 py-0.5 rounded-full bg-action-soft text-action" :title="label">
    {{ label }}
  </span>
</template>

<script setup lang="ts">
defineProps<{ label: string }>()
</script>
