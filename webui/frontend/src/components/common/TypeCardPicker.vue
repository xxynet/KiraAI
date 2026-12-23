<template>
  <UiSearchInput
    v-model="search"
    class="mx-5 my-4 shrink-0 text-sm"
    :placeholder="placeholder"
  />
  <div class="overflow-y-auto px-5 pb-5">
    <div v-if="loading" class="flex justify-center py-12 text-theme-subtle">
      <IconSpinner class="w-6 h-6 animate-spin" />
    </div>
    <div v-else-if="filteredTypes.length" class="grid grid-cols-1 sm:grid-cols-2 gap-3">
      <button
        v-for="type in filteredTypes"
        :key="type.id"
        type="button"
        class="flex items-center gap-3 rounded-xl border border-control bg-[var(--color-surface-raised)] p-3 text-left transition-colors hover:border-[var(--color-accent)] hover:bg-[var(--color-hover)] focus-visible:outline-[var(--color-accent)]"
        :disabled="pending === type.id"
        :aria-busy="pending === type.id"
        @click="emit('select', type.id)"
      >
        <span class="grid place-items-center shrink-0 w-10 h-10 rounded-lg border border-divider bg-[var(--color-surface)]">
          <img v-if="type.icon || (isDark && type.icon_dark)" :src="(isDark && type.icon_dark) || type.icon || undefined" alt="" class="w-6 h-6 object-contain" />
          <slot v-else name="fallback" />
        </span>
        <span class="min-w-0">
          <span class="block truncate text-sm font-semibold text-theme-strong">{{ localize(type, 'display_name', type.id) }}</span>
          <span class="block truncate text-xs mt-1 text-theme-subtle" :title="localize(type, 'description', type.id)">{{ localize(type, 'description', type.id) }}</span>
        </span>
        <IconSpinner v-if="showSpinner && pending === type.id" class="ml-auto w-5 h-5 shrink-0 animate-spin text-theme-subtle" aria-hidden="true" />
      </button>
    </div>
    <div v-else role="status" class="text-center py-12 text-sm text-theme-subtle">
      <IconSearch class="w-10 h-10 mx-auto mb-3 text-theme-faint" aria-hidden="true" />
      <p>{{ emptyText }}</p>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useLocalized } from '@/composables/useLocalized'
import { useTheme } from '@/composables/useTheme'
import UiSearchInput from '@/components/ui/UiSearchInput.vue'
import { IconSearch, IconSpinner } from '@/components/icons'
import type { AdapterPlatform, ProviderType } from '@/types'

type CardType = AdapterPlatform | ProviderType
const props = defineProps<{
  types: CardType[]
  pending: string
  loading: boolean
  placeholder: string
  emptyText: string
}>()
const emit = defineEmits<{ select: [id: string] }>()
const search = defineModel<string>({ required: true })
const { localize } = useLocalized()
const { isDark } = useTheme()
const showSpinner = ref(false)

watch(() => props.pending, (pending, _, onCleanup) => {
  showSpinner.value = false
  if (!pending) return
  const timer = window.setTimeout(() => { showSpinner.value = true }, 150)
  onCleanup(() => window.clearTimeout(timer))
})

const filteredTypes = computed(() => {
  const query = search.value.trim().toLowerCase()
  if (!query) return props.types
  return props.types.filter(type => matchesType(type, query))
})

function matchesType(type: CardType, query: string) {
  return type.id.toLowerCase().includes(query) || [type, ...Object.values(type.locales ?? {})].some(
    item => item.display_name?.toLowerCase().includes(query) || item.description?.toLowerCase().includes(query),
  )
}
</script>
