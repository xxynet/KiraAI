<template>
  <div class="relative min-w-0">
    <IconSearch v-if="showIcon" class="pointer-events-none absolute z-10 left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-theme-subtle" aria-hidden="true" />
    <UiInput
      ref="input"
      v-model="query"
      type="search"
      class="ui-search-input w-full rounded-lg"
      :class="[showIcon ? 'pl-9' : 'pl-3', compact ? 'py-1.5 text-sm' : 'py-2', compact && !query ? 'pr-3' : 'pr-10']"
      :placeholder="placeholder"
      :aria-label="placeholder"
    />
    <button
      v-if="query"
      type="button"
      class="absolute right-2 top-1/2 -translate-y-1/2 p-1 rounded text-theme-faint text-theme-faint-hover focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--color-accent)]"
      :aria-label="$t('common.clear_search')"
      :title="$t('common.clear_search')"
      @click="clearSearch"
    >
      <IconClose class="w-5 h-5" aria-hidden="true" />
    </button>
  </div>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import { IconClose, IconSearch } from '@/components/icons'
import UiInput from './UiInput.vue'

withDefaults(defineProps<{
  placeholder: string
  showIcon?: boolean
  compact?: boolean
}>(), { showIcon: true })

const query = defineModel<string>({ required: true })
const input = ref<InstanceType<typeof UiInput> | null>(null)

function clearSearch() {
  query.value = ''
  input.value?.focus()
}
</script>

<style scoped>
.ui-search-input::-webkit-search-cancel-button {
  appearance: none;
  -webkit-appearance: none;
}
</style>
