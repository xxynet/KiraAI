<template>
  <div class="flex" :class="[
    route.name === 'WebChat' ? 'h-[100dvh]' : 'h-screen',
    { 'max-md:h-[100dvh]': isProvider },
  ]">
    <div class="page-background"></div>
    <div
      class="sidebar-overlay"
      :class="{ open: sidebarOpen }"
      @click="closeSidebar"
    ></div>
    <div
      class="route-loading-bar"
      :class="routePhase"
    ></div>
    <AppSidebar :open="sidebarOpen" :mobile="isMobile" />
    <div class="flex-1 min-w-0 flex flex-col overflow-hidden">
      <main class="flex-1 flex flex-col" :class="[
        route.meta.pluginPage || route.name === 'WebChat' ? 'min-h-0 overflow-hidden' : 'overflow-auto',
        { 'max-md:min-h-0 max-md:overflow-hidden': isProvider },
      ]">
        <AppHeader :class="{ 'shrink-0': route.name === 'WebChat', 'max-md:shrink-0': isProvider }"
          :title="pageTitle"
          :sidebar-open="sidebarOpen"
          @toggle-sidebar="toggleSidebar"
        />
        <PageContainer :class="{
          'flex-1 min-h-0 !p-0 !max-w-none': route.meta.pluginPage || route.name === 'WebChat',
          'max-md:min-h-0 max-md:flex-1': isProvider,
        }">
          <router-view v-slot="{ Component, route: r }">
            <transition name="page-fade">
              <component :is="Component" :key="r.fullPath" />
            </transition>
          </router-view>
        </PageContainer>
      </main>
    </div>
    <QuickNavPalette />
    <ChangeTokenModal />
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useQuickNavShortcut } from '@/composables/useQuickNav'
import { useRouteLoading } from '@/composables/useRouteLoading'
import { usePluginTheme } from '@/composables/usePluginTheme'
import { useI18n } from 'vue-i18n'
import { usePluginMenuStore } from '@/stores/pluginMenu'
import AppSidebar from '@/components/layout/AppSidebar.vue'
import AppHeader from '@/components/layout/AppHeader.vue'
import QuickNavPalette from '@/components/layout/QuickNavPalette.vue'
import PageContainer from '@/components/layout/PageContainer.vue'
import ChangeTokenModal from '@/components/common/ChangeTokenModal.vue'

const route = useRoute()
const isProvider = computed(() => route.name === 'Provider')
const router = useRouter()
const { t } = useI18n()
const pluginMenuStore = usePluginMenuStore()

const { phase: routePhase } = useRouteLoading()

useQuickNavShortcut()
usePluginTheme()

const isMobile = ref(window.innerWidth <= 1024)
const sidebarOpen = ref(!isMobile.value)

function toggleSidebar() {
  sidebarOpen.value = !sidebarOpen.value
}

function closeSidebar() {
  sidebarOpen.value = false
}

function handleResize() {
  isMobile.value = window.innerWidth <= 1024
  if (isMobile.value) closeSidebar()
}

onMounted(() => window.addEventListener('resize', handleResize))
onUnmounted(() => window.removeEventListener('resize', handleResize))

// Auto-close sidebar on navigation for mobile
watch(() => route.path, () => {
  if (isMobile.value) {
    sidebarOpen.value = false
  }
})

const pageTitle = computed(() => {
  // Plugin pages: look up label from store (reactively updates when menus load)
  if (route.meta.pluginPage) {
    const pluginId = route.params.pluginId as string
    const pageRoute = route.params.pageRoute as string
    const menu = pluginMenuStore.menus.find(m => m.pluginId === pluginId && m.pageRoute === pageRoute)
    if (menu) return menu.label
    return route.meta.title as string || t('pluginPage.title')
  }
  const name = route.name as string | undefined
  if (!name) return ''
  const key = `pages.${name.toLowerCase()}.title`
  return t(key)
})
</script>
