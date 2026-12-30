<template>
  <div v-if="icons.length" class="flex flex-wrap items-center gap-0.5">
    <button
      v-for="{ key, icon, label } in icons"
      :key="key"
      type="button"
      :aria-label="label"
      class="flex h-6 w-6 items-center justify-center rounded-md text-theme-subtle hover:bg-gray-100 hover:text-theme-high dark:hover:bg-gray-700 focus-visible:ring-2 focus-visible:ring-[var(--accent-500)]"
      @mouseenter="show($event, label)"
      @mouseleave="hide"
      @focus="show($event, label)"
      @blur="hide"
      @click.stop="show($event, label)"
      @keydown.esc="dismiss"
    >
      <component :is="icon" class="h-4 w-4" aria-hidden="true" />
    </button>
    <Teleport v-if="tip" to="body">
      <div
        role="tooltip"
        class="pointer-events-none fixed z-[150] w-max max-w-[min(176px,calc(100vw-1rem))] break-words -translate-x-1/2 -translate-y-full rounded-md bg-gray-900 px-2 py-1 text-xs text-white shadow-md dark:bg-gray-100 dark:text-gray-900"
        :style="{ left: tip.x + 'px', top: tip.y + 'px' }"
      >
        {{ tip.label }}
      </div>
    </Teleport>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watchEffect, type Component } from 'vue'
import { useI18n } from 'vue-i18n'
import { DocumentChecked, Headset, Paperclip, VideoCamera } from '@element-plus/icons-vue'
import { IconFileText, IconImage, IconLightbulb, IconWrench } from '@/components/icons'
import type { ModelCapabilities, ModelModality } from '@/types'

const props = defineProps<{ capabilities: ModelCapabilities }>()
const { t } = useI18n()
const features = [
  ['reasoning', IconLightbulb],
  ['tool_call', IconWrench],
  ['structured_output', DocumentChecked],
  ['attachment', Paperclip],
] as const
const modalities: [ModelModality, Component][] = [
  ['image', IconImage], ['audio', Headset], ['video', VideoCamera], ['pdf', IconFileText],
]

const icons = computed(() => {
  const caps = props.capabilities
  const items: { key: string; icon: Component; label: string }[] = []
  for (const [key, icon] of features) {
    if (caps[key] === true) items.push({ key, icon, label: t('provider.capabilities.' + key) })
  }
  for (const [key, icon] of modalities) {
    const input = caps.input_modalities?.includes(key)
    const output = caps.output_modalities?.includes(key)
    if (!input && !output) continue
    const direction = input && output ? 'both' : input ? 'input' : 'output'
    const type = t('provider.capabilities.' + key)
    items.push({ key, icon, label: t('provider.capabilities.' + direction, { type }) })
  }
  return items
})

const tip = ref<{ label: string; x: number; y: number } | null>(null)
function show(event: Event, label: string) {
  const rect = (event.currentTarget as HTMLElement).getBoundingClientRect()
  const x = Math.max(96, Math.min(window.innerWidth - 96, rect.left + rect.width / 2))
  tip.value = { label, x, y: rect.top - 5 }
}
function dismiss(event: KeyboardEvent) {
  if (!tip.value) return
  event.stopPropagation()
  hide()
}
function hide() {
  tip.value = null
}

watchEffect(onCleanup => {
  if (!tip.value) return
  window.addEventListener('scroll', hide, true)
  window.addEventListener('resize', hide)
  onCleanup(() => {
    window.removeEventListener('scroll', hide, true)
    window.removeEventListener('resize', hide)
  })
})
</script>
