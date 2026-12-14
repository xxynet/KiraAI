<template>
  <div ref="menu" class="relative" @focusout="onFocusOut" @keydown.esc.prevent.stop="close(true)">
    <button
      ref="trigger"
      type="button"
      :disabled="disabled"
      :aria-label="t('webchat.add_attachment')"
      :title="t('webchat.add_attachment')"
      aria-haspopup="menu"
      :aria-expanded="open"
      :aria-controls="menuId"
      class="attachment-trigger flex h-8 w-8 items-center justify-center rounded-full text-theme-subtle transition-colors disabled:cursor-not-allowed disabled:opacity-40"
      @click="toggle"
    >
      <Plus aria-hidden="true" class="h-5 w-5" />
    </button>
    <Transition name="attachment-menu">
      <div v-if="open" :id="menuId" role="menu" :aria-label="t('webchat.add_attachment')" class="absolute bottom-full left-0 z-40 mb-2 min-w-48 rounded-xl border border-divider bg-white/95 p-1.5 text-theme-supporting shadow-lg dark:bg-[#1b1b1f]/95" @keydown="onMenuKey">
        <button type="button" role="menuitem" class="attachment-menu-item hover:bg-gray-100 focus-visible:bg-gray-100 dark:hover:bg-[#2b2b2e] dark:focus-visible:bg-[#2b2b2e]" @click="select('image')">
          <Picture aria-hidden="true" class="h-5 w-5" />
          <span>{{ t('webchat.add_image') }}</span>
        </button>
        <button type="button" role="menuitem" class="attachment-menu-item hover:bg-gray-100 focus-visible:bg-gray-100 dark:hover:bg-[#2b2b2e] dark:focus-visible:bg-[#2b2b2e]" @click="select('file')">
          <Document aria-hidden="true" class="h-5 w-5" />
          <span>{{ t('webchat.add_file') }}</span>
        </button>
      </div>
    </Transition>
  </div>
</template>

<script setup lang="ts">
import { nextTick, onBeforeUnmount, onDeactivated, onMounted, ref, useId, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { Document, Picture, Plus } from '@element-plus/icons-vue'
import type { WebChatAttachment } from '@/api/webchat'

const props = defineProps<{ disabled?: boolean }>()
const emit = defineEmits<{ select: [kind: WebChatAttachment['kind']] }>()
const { t } = useI18n()
const menuId = useId()
const open = ref(false)
const menu = ref<HTMLElement>()
const trigger = ref<HTMLButtonElement>()

function close(restoreFocus = false) {
  open.value = false
  if (restoreFocus) nextTick(() => trigger.value?.focus())
}
async function toggle() {
  if (props.disabled) return
  if (open.value) return close()
  open.value = true
  await nextTick()
  if (open.value) menu.value?.querySelector<HTMLButtonElement>('[role="menuitem"]')?.focus()
}
function onOutsidePointerDown(event: PointerEvent) {
  if (!menu.value?.contains(event.target as Node)) close()
}
function onFocusOut(event: FocusEvent) {
  if (!menu.value?.contains(event.relatedTarget as Node | null)) close()
}
function onMenuKey(event: KeyboardEvent) {
  if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) return
  const items = Array.from(menu.value?.querySelectorAll<HTMLButtonElement>('[role="menuitem"]') || [])
  if (!items.length) return
  event.preventDefault()
  const current = items.indexOf(document.activeElement as HTMLButtonElement)
  const index = event.key === 'Home' ? 0 : event.key === 'End' ? items.length - 1 : (current + (event.key === 'ArrowUp' ? -1 : 1) + items.length) % items.length
  items[index]?.focus()
}
function select(kind: WebChatAttachment['kind']) {
  close()
  if (!props.disabled) emit('select', kind)
}

watch(() => props.disabled, disabled => { if (disabled) close() })
onDeactivated(() => close())
onMounted(() => document.addEventListener('pointerdown', onOutsidePointerDown))
onBeforeUnmount(() => document.removeEventListener('pointerdown', onOutsidePointerDown))
</script>

<style scoped>
.attachment-trigger:hover:not(:disabled) { background-color: var(--color-hover); }
.attachment-trigger:focus-visible { outline: 2px solid var(--color-focus-ring); outline-offset: 2px; }
.attachment-menu-item { display: flex; align-items: center; gap: 0.75rem; width: 100%; padding: 0.625rem 0.75rem; border-radius: 0.625rem; color: inherit; text-align: left; transition: background-color 0.15s ease; }
.attachment-menu-enter-active,
.attachment-menu-leave-active { transform-origin: bottom left; transition: opacity 0.16s ease, transform 0.16s ease; }
.attachment-menu-enter-from,
.attachment-menu-leave-to { opacity: 0; transform: translateY(0.5rem) scale(0.96); }
</style>
