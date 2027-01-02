<template>
  <div ref="root" class="relative" @keydown.esc.prevent.stop="close">
    <button
      ref="trigger"
      type="button"
      class="flex rounded-lg p-1.5 text-theme-subtle transition-colors focus-visible:ring-2"
      :class="triggerClass"
      :aria-label="label"
      :title="label"
      :aria-expanded="open"
      :aria-controls="open ? panelId : undefined"
      @click="open = !open"
    >
      <MoreFilled class="rotate-90" aria-hidden="true" :class="compact ? 'h-5 w-5' : 'h-6 w-6'" />
    </button>
    <Transition name="action-menu">
      <div
        v-if="open"
        :id="panelId"
        class="absolute right-0 z-10 rounded-xl border border-divider bg-white/95 text-theme-supporting shadow-lg dark:bg-[#1b1b1f]/95"
        :class="[
          placement === 'top' ? 'bottom-full mb-1.5 origin-bottom-right' : 'top-full mt-2 origin-top-right',
          compact ? 'min-w-36 p-1 text-sm' : 'min-w-48 p-1.5',
        ]"
      >
        <template v-for="(item, index) in items" :key="item.label">
          <hr v-if="index > 0 && item.dividerBefore" class="mx-2 my-1 border-t border-divider" />
          <component
            :is="item.href ? 'a' : 'button'"
            :type="item.href ? undefined : 'button'"
            :aria-pressed="item.pressed"
            :href="item.href"
            :download="item.download"
            :target="item.external ? '_blank' : undefined"
            :rel="item.external ? 'noopener noreferrer' : undefined"
            class="flex w-full cursor-pointer items-center whitespace-nowrap rounded-[0.625rem] px-3 text-left transition active:scale-[0.98]"
            :class="[
              compact ? 'gap-2.5 py-2' : 'gap-3 py-2.5',
              item.danger
                ? 'text-status-danger hover:bg-red-50 focus-visible:bg-red-50 active:bg-red-100 dark:hover:bg-red-500/15 dark:focus-visible:bg-red-500/15 dark:active:bg-red-500/25'
                : 'hover:bg-gray-100 focus-visible:bg-gray-100 active:bg-gray-200 dark:hover:bg-[#2b2b2e] dark:focus-visible:bg-[#2b2b2e] dark:active:bg-[#3a3a3e]',
            ]"
            @click="select(item)"
          >
            <component :is="item.icon" :class="[compact ? 'h-4 w-4' : 'h-5 w-5', item.iconClass]" aria-hidden="true" />
            <span>{{ item.label }}</span>
            <IconCheck v-if="item.pressed" class="ml-auto h-4 w-4 shrink-0 text-action" aria-hidden="true" />
          </component>
        </template>
      </div>
    </Transition>
  </div>
</template>

<script setup lang="ts">
import { ref, useId, watch, type Component } from 'vue'
import { IconCheck } from '@/components/icons'
import { MoreFilled } from '@element-plus/icons-vue'

interface ActionItem {
  label: string
  icon: Component
  iconClass?: string
  pressed?: boolean
  danger?: boolean
  dividerBefore?: boolean
  href?: string
  external?: boolean
  download?: string
  action?: () => void
}

defineProps<{
  label: string
  items: ActionItem[]
  placement?: 'top' | 'bottom'
  compact?: boolean
  triggerClass: string
}>()

const root = ref<HTMLElement>()
const trigger = ref<HTMLButtonElement>()
const panelId = useId()
const open = ref(false)

function close() {
  open.value = false
  trigger.value?.focus({ preventScroll: true })
}

function select(item: ActionItem) {
  if (item.pressed === undefined) close()
  item.action?.()
}

watch(open, (visible, _, onCleanup) => {
  if (!visible) return
  function dismissOutside(event: Event) {
    if (!root.value?.contains(event.target as Node)) open.value = false
  }
  document.addEventListener('pointerdown', dismissOutside)
  document.addEventListener('focusin', dismissOutside)
  onCleanup(() => {
    document.removeEventListener('pointerdown', dismissOutside)
    document.removeEventListener('focusin', dismissOutside)
  })
})
</script>

<style scoped>
.action-menu-enter-active,
.action-menu-leave-active {
  transition: opacity 0.16s ease, transform 0.16s ease;
}

.action-menu-leave-active {
  pointer-events: none;
}

.action-menu-enter-from,
.action-menu-leave-to {
  opacity: 0;
  transform: scale(0.96);
}
</style>
