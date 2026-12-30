<template>
  <div class="mb-4 rounded-lg border border-blue-200 bg-blue-50 p-4 dark:border-blue-800 dark:bg-blue-950/30">
    <div class="flex flex-wrap items-center justify-between gap-3">
      <div class="min-w-0 flex-1 basis-44">
        <h4 class="text-sm font-semibold text-theme-strong">{{ title }}</h4>
        <p v-if="hint || $slots.hint" class="mt-1 text-xs text-theme-subtle">
          {{ hint }}
          <slot name="hint" />
        </p>
      </div>
      <button
        v-if="action"
        type="button"
        class="rounded-md bg-[var(--color-button-primary-bg)] px-3 py-1.5 text-sm text-[var(--color-button-primary-text)] transition-colors hover:bg-[var(--color-button-primary-hover-bg)]"
        @click="$emit('start')"
      >
        {{ action }}
      </button>
    </div>
    <slot />
  </div>
</template>

<script setup lang="ts">
defineProps<{ title: string; hint?: string; action?: string }>()
defineEmits<{ start: [] }>()
</script>
