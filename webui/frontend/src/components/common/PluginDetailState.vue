<template>
  <div class="flex grow flex-col items-center justify-center gap-3 text-center text-sm text-theme-subtle">
    <component :is="icon" class="h-10 w-10 text-theme-faint" aria-hidden="true" />
    <slot />
  </div>
</template>

<script setup lang="ts">
import type { Component } from 'vue'

defineProps<{ icon: Component }>()
</script>
