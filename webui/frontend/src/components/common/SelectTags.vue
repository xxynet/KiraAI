<template>
  <div class="custom-select-content">
    <span v-for="option in options" :key="option.value" class="custom-select-tag">
      <span class="truncate" :title="option.label">{{ option.label }}</span>
      <button
        type="button"
        class="custom-select-tag-remove"
        :disabled="disabled"
        :aria-label="$t('picker.remove', { label: option.label })"
        @keydown.enter.stop
        @keydown.space.stop
        @click.stop="emit('remove', option.value)"
      >
        <IconX width="12" height="12" />
      </button>
    </span>
    <slot v-if="!options.length" />
  </div>
</template>

<script setup lang="ts">
import { IconX } from '@/components/icons'

defineProps<{
  options: { value: string; label: string }[]
  disabled?: boolean
}>()
const emit = defineEmits<{ remove: [value: string] }>()
</script>

<style scoped>
.custom-select-content {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  margin-right: 8px;
  overflow: hidden;
}

.custom-select-tag {
  display: inline-flex;
  align-items: center;
  max-width: 100%;
  padding: 2px 8px;
  background-color: var(--color-accent-tag);
  color: var(--color-text-accent);
  border-radius: 4px;
  font-size: 12px;
  font-weight: 500;
}

.custom-select-tag-remove {
  position: relative;
  z-index: 1;
  flex-shrink: 0;
  margin-left: 4px;
  cursor: pointer;
  opacity: 0.6;
  transition: opacity 0.15s ease-in-out;
  display: inline-flex;
  align-items: center;
}

.custom-select-tag-remove:hover {
  opacity: 1;
}
</style>
