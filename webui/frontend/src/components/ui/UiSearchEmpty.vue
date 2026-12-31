<template>
  <div role="status" class="flex flex-col items-center gap-2 px-4 py-5 text-center text-sm text-theme-subtle">
    <IconSearch aria-hidden="true" class="h-10 w-10 shrink-0 text-theme-faint" />
    <p><slot /></p>
  </div>
</template>

<script setup lang="ts">
import { IconSearch } from '@/components/icons'
</script>
