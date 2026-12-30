<template>
  <span role="status" class="loading-placeholder">
    <span class="sr-only">{{ label }}</span>
    <span aria-hidden="true" class="loading-visual">
      <slot>
        <span class="block h-full w-full rounded-md bg-gray-200 motion-safe:animate-pulse dark:bg-gray-700" />
      </slot>
    </span>
  </span>
</template>

<script setup lang="ts">
defineProps<{ label: string }>()
</script>

<style scoped>
.loading-visual {
  display: block;
  width: 100%;
  height: 100%;
  animation: reveal 0s 200ms backwards;
}

@keyframes reveal {
  from { opacity: 0; }
  to { opacity: 1; }
}
</style>
