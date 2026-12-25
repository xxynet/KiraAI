<template>
  <PluginDetailState v-if="!components.length" :icon="IconPuzzle">
    <p>{{ $t('plugin.components_empty') }}</p>
  </PluginDetailState>
  <div v-else class="space-y-5">
    <section v-for="group in groups" :key="group.type">
      <h4 class="flex items-center gap-1.5 text-sm font-medium text-theme-high">
        <component :is="componentIcons[group.type]" class="h-4 w-4 text-theme-supporting" aria-hidden="true" />
        {{ $t(`plugin.component_types.${group.type}`) }}
        <span class="text-theme-faint">({{ group.items.length }})</span>
      </h4>
      <InfoCallout
        v-if="group.type === 'tool'"
        level="info"
        :label="$t('plugin.components_tools_hint')"
        class="mt-2"
      />
      <ul class="mt-2 divide-y divide-gray-200 rounded-lg border border-divider dark:divide-gray-700">
        <li v-for="(component, index) in group.items" :key="index" class="px-4 py-3">
          <div v-if="component.type === 'page'" class="flex flex-wrap items-start justify-between gap-2 text-sm">
            <RouterLink
              :to="pagePath(component.name, true)"
              :title="$t('plugin.page_open_in_webui')"
              class="break-all font-mono text-status-info hover:underline"
            >{{ component.name }}</RouterLink>
            <a
              :href="pagePath(component.name)"
              :title="$t('plugin.page_open_new_tab_hint')"
              target="_blank"
              rel="noopener noreferrer"
              class="inline-flex shrink-0 items-center gap-1 text-status-info hover:underline"
            >
              {{ $t('plugin.page_open_new_tab') }}
              <IconExternalLink class="h-4 w-4" />
            </a>
          </div>
          <p v-else-if="component.type === 'webui_theme'" class="text-sm text-theme-high">{{ $t(`plugin.theme_modes.${component.name}`) }}</p>
          <p v-else class="break-all font-mono text-sm text-theme-high">{{ component.name }}</p>
          <p v-if="description(component)" class="mt-1 whitespace-pre-wrap break-words text-sm text-theme-subtle">{{ description(component) }}</p>
        </li>
      </ul>
    </section>
  </div>
</template>

<script setup lang="ts">
import { computed, type Component } from 'vue'
import { useI18n } from 'vue-i18n'
import { RouterLink } from 'vue-router'
import { useTheme } from '@/composables/useTheme'
import {
  IconBox, IconChat, IconCpu, IconExternalLink, IconGlobe, IconLightbulb,
  IconLightning, IconMonitor, IconPackage, IconPulse, IconPuzzle, IconRobot,
  IconSun, IconTerminal, IconWrench,
} from '@/components/icons'
import InfoCallout from '@/components/common/InfoCallout.vue'
import PluginDetailState from '@/components/common/PluginDetailState.vue'
import type { PluginComponent } from '@/types'

const componentIcons = {
  tool: IconWrench,
  tag: IconTerminal,
  hook: IconLightning,
  page: IconMonitor,
  api: IconGlobe,
  websocket: IconPulse,
  static: IconPackage,
  widget: IconBox,
  provider: IconCpu,
  adapter: IconChat,
  adapter_capability: IconPuzzle,
  skill: IconLightbulb,
  subagent: IconRobot,
  webui_theme: IconSun,
} satisfies Record<PluginComponent['type'], Component>

const props = defineProps<{ components: PluginComponent[]; pluginId: string }>()
const { locale } = useI18n()
const { isDark } = useTheme()
const groups = computed(() => {
  const byType = new Map<PluginComponent['type'], PluginComponent[]>()
  for (const component of props.components) {
    const items = byType.get(component.type) ?? []
    items.push(component)
    byType.set(component.type, items)
  }
  return [...byType].map(([type, items]) => ({ type, items }))
})

function pagePath(route: string, internal = false): string {
  const pageRoute = route.replace(/^\/+/, '').split('/').map(encodeURIComponent).join('/')
  const prefix = internal ? '/plugin-page' : '/page/plugin'
  const path = `${prefix}/${encodeURIComponent(props.pluginId)}/${pageRoute}`
  if (internal) return path
  const params = new URLSearchParams({ theme: isDark.value ? 'dark' : 'light', locale: locale.value })
  return `${path}?${params}`
}

function description(component: PluginComponent): string {
  const value = component.description
  return typeof value === 'string' ? value : value[locale.value] || value.en || Object.values(value)[0] || ''
}
</script>
