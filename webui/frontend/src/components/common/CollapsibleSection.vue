<template>
  <section v-if="compact" class="flex flex-col gap-2">
    <h4 v-if="title">
      <button
        type="button"
        class="flex w-full items-center gap-1 rounded px-2 py-1 text-left text-xs font-semibold text-theme-subtle transition-colors hover:text-[var(--color-text-accent)]"
        :aria-expanded="!isCollapsed"
        @click="toggle"
      >
        <span class="break-all">{{ title }}</span>
        <IconChevronDown
          class="h-3.5 w-3.5 shrink-0 transition-transform duration-150"
          :class="{ '-rotate-90': isCollapsed }"
          aria-hidden="true"
        />
        <slot name="trailing" />
      </button>
    </h4>
    <slot v-if="!isCollapsed || !title" />
  </section>
  <div v-else class="collapsible-section">
    <div
      class="collapsible-section-header flex items-center justify-between px-4 py-3 cursor-pointer rounded-t-lg select-none transition-colors duration-150 bg-gray-50 dark:bg-gray-800 hover:bg-gray-100 dark:hover:bg-gray-700 active:bg-gray-200 dark:active:bg-gray-600 border border-divider"
      :class="{ 'rounded-b-lg': isCollapsed }"
      role="button"
      tabindex="0"
      :aria-expanded="!isCollapsed"
      @click="toggle"
      @keydown.enter.prevent="toggle"
      @keydown.space.prevent="toggle"
    >
      <div class="flex items-center space-x-3 min-w-0">
        <slot name="icon" />
        <div class="min-w-0">
          <h4 class="text-sm font-semibold text-theme-strong">
            {{ title }}
          </h4>
          <p v-if="description" class="text-xs text-theme-subtle truncate">
            {{ description }}
          </p>
        </div>
      </div>
      <div class="flex items-center gap-3 shrink-0 ml-2">
        <slot name="trailing" />
        <IconChevronDown
          class="w-5 h-5 text-theme-faint transform transition-transform duration-200"
          :class="{ 'rotate-180': !isCollapsed }"
        />
      </div>
    </div>
    <div
      class="collapsible-section-body border border-t-0 border-divider rounded-b-lg bg-white dark:bg-gray-900 overflow-x-hidden transition-all duration-200"
      :class="{ 'max-h-0 opacity-0 py-0 border-0 overflow-hidden': isCollapsed, 'max-h-[2000px] opacity-100 overflow-y-auto': !isCollapsed }"
    >
      <div class="p-4">
        <slot />
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { IconChevronDown } from '@/components/icons'

const props = withDefaults(defineProps<{
  title: string
  description?: string
  compact?: boolean
  collapsed?: boolean
}>(), {
  collapsed: false,
})

const emit = defineEmits<{
  'update:collapsed': [value: boolean]
}>()

const isCollapsed = computed({
  get: () => props.collapsed,
  set: (v) => emit('update:collapsed', v),
})

function toggle() {
  isCollapsed.value = !isCollapsed.value
}
</script>
