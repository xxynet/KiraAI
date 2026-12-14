<template>
  <header class="app-header px-6 py-4 flex items-center justify-between shadow-sm">
    <div class="flex items-center">
      <button
        class="sidebar-menu-btn p-1.5 mr-3 rounded-lg bg-[#f5f5f5] hover:bg-[#e7e7e8] dark:bg-[#121215] dark:hover:bg-[#2b2b2e] text-theme-subtle transition-colors"
        :aria-label="t(sidebarOpen ? 'header.collapse_menu' : 'header.expand_menu')"
        :title="t(sidebarOpen ? 'header.collapse_menu' : 'header.expand_menu')"
        :aria-expanded="sidebarOpen"
        @click="$emit('toggle-sidebar')"
      >
        <IconHamburger class="w-6 h-6" />
      </button>
      <h2 class="text-2xl font-semibold text-theme-strong">
        {{ title }}
      </h2>
    </div>
    <div class="header-actions flex items-center gap-2">
      <!-- Quick navigation: Ctrl+K works from anywhere, the trigger keeps it usable without the shortcut -->
      <button
        type="button"
        class="quick-search-trigger flex items-center gap-2 px-2.5 py-1.5 rounded-lg bg-[#f5f5f5] hover:bg-[#e7e7e8] dark:bg-[#121215] dark:hover:bg-[#2b2b2e] text-theme-subtle transition-colors"
        :aria-label="t('header.quick_search')"
        :title="t('header.quick_search')"
        @click="openQuickNav"
      >
        <IconSearch class="quick-search-trigger-icon w-4 h-4 shrink-0" aria-hidden="true" />
        <span class="quick-search-trigger-label">{{ t('header.quick_search_placeholder') }}</span>
        <kbd class="quick-search-trigger-kbd">{{ quickSearchShortcut }}</kbd>
      </button>
      <!-- Update -->
      <button
        type="button"
        class="p-1.5 rounded-lg bg-[#f5f5f5] hover:bg-[#e7e7e8] dark:bg-[#121215] dark:hover:bg-[#2b2b2e] transition-colors"
        :class="hasNewVersion ? 'text-blue-500 dark:text-blue-400' : 'text-theme-subtle'"
        :aria-label="t('header.releases')"
        :title="t('header.releases')"
        @click="openReleases"
      >
        <IconDownload class="w-6 h-6" />
      </button>
      <!-- Docs -->
      <a
        :href="t('header.docs_url')"
        target="_blank"
        rel="noopener noreferrer"
        class="p-1.5 rounded-lg bg-[#f5f5f5] hover:bg-[#e7e7e8] dark:bg-[#121215] dark:hover:bg-[#2b2b2e] text-theme-subtle transition-colors"
        :aria-label="t('header.docs')"
        :title="t('header.docs')"
      >
        <IconBook class="w-6 h-6" />
      </a>
      <!-- GitHub -->
      <a
        href="https://github.com/KiraAI-Dev/KiraAI"
        target="_blank"
        rel="noopener noreferrer"
        class="p-1.5 rounded-lg bg-[#f5f5f5] hover:bg-[#e7e7e8] dark:bg-[#121215] dark:hover:bg-[#2b2b2e] text-theme-subtle transition-colors"
        aria-label="GitHub"
      >
        <IconGithub class="w-6 h-6" />
      </a>
      <!-- Theme Toggle -->
      <button
        type="button"
        class="p-1.5 rounded-lg bg-[#f5f5f5] hover:bg-[#e7e7e8] dark:bg-[#121215] dark:hover:bg-[#2b2b2e] text-theme-subtle transition-colors"
        :aria-label="appStore.isDark ? t('header.switch_to_light') : t('header.switch_to_dark')"
        :title="appStore.isDark ? t('header.switch_to_light') : t('header.switch_to_dark')"
        @click="handleThemeToggle"
      >
        <IconMoon v-if="!appStore.isDark" class="w-6 h-6" />
        <IconSun v-else class="w-6 h-6" />
      </button>
      <!-- Logout -->
      <button
        class="p-1.5 rounded-lg bg-[#f5f5f5] hover:bg-[#e7e7e8] dark:bg-[#121215] dark:hover:bg-[#2b2b2e] text-theme-subtle transition-colors"
        :aria-label="t('header.logout')"
        :title="t('header.logout')"
        @click="handleLogout"
      >
        <IconLogout class="w-6 h-6" />
      </button>
    </div>

    <div ref="mobileMenu" class="mobile-header-menu relative" @focusout="handleMobileMenuFocusOut" @keydown.esc.prevent.stop="closeMobileMenu(true)">
      <button
        ref="mobileMenuTrigger"
        type="button"
        class="p-1.5 rounded-lg bg-[#f5f5f5] hover:bg-[#e7e7e8] dark:bg-[#121215] dark:hover:bg-[#2b2b2e] text-theme-subtle transition-colors"
        :aria-label="t('header.more_actions')"
        :title="t('header.more_actions')"
        :aria-expanded="mobileMenuOpen"
        aria-controls="mobile-header-menu-panel"
        @click="toggleMobileMenu"
      >
        <IconMoreVertical class="w-6 h-6" />
      </button>
      <Transition name="mobile-header-menu">
        <div
          v-if="mobileMenuOpen"
          id="mobile-header-menu-panel"
          class="mobile-header-menu-panel absolute right-0 top-full mt-2 min-w-48 rounded-xl border border-divider bg-white/95 p-1.5 text-theme-supporting shadow-lg dark:bg-[#1b1b1f]/95"
        >
          <button type="button" class="mobile-header-menu-item hover:bg-gray-100 active:bg-gray-200 focus-visible:bg-gray-100 dark:hover:bg-[#2b2b2e] dark:active:bg-[#3a3a3e] dark:focus-visible:bg-[#2b2b2e]" @click="openQuickNavFromMobileMenu">
            <IconSearch class="w-5 h-5" />
            <span>{{ t('header.quick_search') }}</span>
          </button>
          <button type="button" class="mobile-header-menu-item hover:bg-gray-100 active:bg-gray-200 focus-visible:bg-gray-100 dark:hover:bg-[#2b2b2e] dark:active:bg-[#3a3a3e] dark:focus-visible:bg-[#2b2b2e]" @click="openReleases">
            <IconDownload class="w-5 h-5" :class="hasNewVersion ? 'text-blue-500 dark:text-blue-400' : ''" />
            <span>{{ t('header.releases') }}</span>
          </button>
          <a
            :href="t('header.docs_url')"
            target="_blank"
            rel="noopener noreferrer"
            class="mobile-header-menu-item hover:bg-gray-100 active:bg-gray-200 focus-visible:bg-gray-100 dark:hover:bg-[#2b2b2e] dark:active:bg-[#3a3a3e] dark:focus-visible:bg-[#2b2b2e]"
            @click="() => closeMobileMenu()"
          >
            <IconBook class="w-5 h-5" />
            <span>{{ t('header.docs') }}</span>
          </a>
          <a
            href="https://github.com/KiraAI-Dev/KiraAI"
            target="_blank"
            rel="noopener noreferrer"
            class="mobile-header-menu-item hover:bg-gray-100 active:bg-gray-200 focus-visible:bg-gray-100 dark:hover:bg-[#2b2b2e] dark:active:bg-[#3a3a3e] dark:focus-visible:bg-[#2b2b2e]"
            @click="() => closeMobileMenu()"
          >
            <IconGithub class="w-5 h-5" />
            <span>GitHub</span>
          </a>
          <button type="button" class="mobile-header-menu-item hover:bg-gray-100 active:bg-gray-200 focus-visible:bg-gray-100 dark:hover:bg-[#2b2b2e] dark:active:bg-[#3a3a3e] dark:focus-visible:bg-[#2b2b2e]" @click="handleThemeToggle">
            <IconMoon v-if="!appStore.isDark" class="w-5 h-5" />
            <IconSun v-else class="w-5 h-5" />
            <span>{{ appStore.isDark ? t('header.switch_to_light') : t('header.switch_to_dark') }}</span>
          </button>
          <button type="button" class="mobile-header-menu-item hover:bg-gray-100 active:bg-gray-200 focus-visible:bg-gray-100 dark:hover:bg-[#2b2b2e] dark:active:bg-[#3a3a3e] dark:focus-visible:bg-[#2b2b2e]" @click="handleLogout">
            <IconLogout class="w-5 h-5" />
            <span>{{ t('header.logout') }}</span>
          </button>
        </div>
      </Transition>
    </div>

    <!-- Releases Modal -->
    <ReleasesModal
      :model-value="showReleases"
      :notice="notice"
      @update:model-value="closeReleases"
      :current-version="currentVersion"
      :releases="notice ? updateReleases : releases"
      :loading="releasesLoading"
      :error="releasesError"
      @retry="loadReleases"
    />
  </header>
</template>

<script setup lang="ts">
import { ref, computed, nextTick, onMounted, onBeforeUnmount } from 'vue'
import { useAppStore } from '@/stores/app'
import { useAuthStore } from '@/stores/auth'
import { useRouter } from 'vue-router'
import { useTheme } from '@/composables/useTheme'
import { useI18n } from 'vue-i18n'
import { useQuickNav } from '@/composables/useQuickNav'
import { detectMacPlatform, quickNavShortcutLabel } from '@/utils/quickNavSearch'
import { notify } from '@/composables/useNotification'
import { getReleases, getUpdateNotice, markUpdateNoticeSeen } from '@/api/auth'
import ReleasesModal from './ReleasesModal.vue'
import type { ReleaseItem, UpdateNotice } from '@/types'
import {
  IconHamburger, IconMoreVertical, IconDownload, IconBook, IconGithub, IconMoon, IconSun, IconLogout, IconSearch,
} from '@/components/icons'

defineProps<{ title: string; sidebarOpen: boolean }>()
defineEmits<{ 'toggle-sidebar': [] }>()

const { t } = useI18n()
const { openQuickNav } = useQuickNav()
const quickSearchShortcut = quickNavShortcutLabel(detectMacPlatform(navigator.platform))
const appStore = useAppStore()
const authStore = useAuthStore()
const router = useRouter()
const { toggleTheme } = useTheme()

const mobileMenu = ref<HTMLElement | null>(null)
const mobileMenuTrigger = ref<HTMLButtonElement | null>(null)
const mobileMenuOpen = ref(false)
const showReleases = ref(false)
const notice = ref<UpdateNotice | null>(null)
const updateReleases = ref<ReleaseItem[]>([])
let releaseRequest = 0
const releases = ref<ReleaseItem[]>([])
const currentVersion = ref('')
const releasesLoading = ref(false)
const releasesError = ref(false)

const hasNewVersion = computed(() => {
  const currentRelease = releases.value.find(r => r.tag_name === currentVersion.value)
  if (!currentRelease?.published_at) return false
  return releases.value.some(r =>
    !r.prerelease && r.published_at && new Date(r.published_at).getTime() > new Date(currentRelease.published_at!).getTime()
  )
})

onMounted(async () => {
  document.addEventListener('pointerdown', closeMobileMenuOnOutsideClick)
  try {
    const { data } = await getUpdateNotice()
    if (releaseRequest) return
    if (data) {
      notice.value = data
      showReleases.value = true
    }
  } catch (error) {
    console.error('Failed to load update notice', error)
  }
  if (!releaseRequest) await loadReleases()
})

onBeforeUnmount(() => {
  document.removeEventListener('pointerdown', closeMobileMenuOnOutsideClick)
})

function closeMobileMenuOnOutsideClick(event: PointerEvent) {
  if (!mobileMenu.value?.contains(event.target as Node)) {
    closeMobileMenu()
  }
}

function openQuickNavFromMobileMenu() {
  closeMobileMenu()
  openQuickNav()
}

function toggleMobileMenu() {
  if (mobileMenuOpen.value) {
    closeMobileMenu()
  } else {
    mobileMenuOpen.value = true
  }
}

function closeMobileMenu(restoreFocus = false) {
  mobileMenuOpen.value = false
  if (restoreFocus) {
    nextTick(() => mobileMenuTrigger.value?.focus())
  }
}

function handleMobileMenuFocusOut(event: FocusEvent) {
  if (!event.relatedTarget || !mobileMenu.value?.contains(event.relatedTarget as Node)) {
    closeMobileMenu()
  }
}

function openReleases() {
  closeMobileMenu()
  notice.value = null
  showReleases.value = true
  void loadReleases()
}

async function closeReleases() {
  showReleases.value = false
  if (!notice.value || releasesError.value || releasesLoading.value) return
  try {
    await markUpdateNoticeSeen(notice.value)
  } catch (error) {
    console.error('Failed to acknowledge update notice', error)
    notify(t('header.update_notice_save_failed'), 'warning')
  }
}

async function loadReleases() {
  const request = ++releaseRequest
  releasesLoading.value = true
  releasesError.value = false
  try {
    const { data } = await getReleases(notice.value?.previous_version)
    if (request !== releaseRequest) return
    currentVersion.value = data.current_version
    releases.value = data.releases
    if (notice.value) {
      const byTag = new Map(data.releases.map(item => [item.tag_name, item]))
      updateReleases.value = data.update_tags.map(tag => byTag.get(tag)!)
    }
  } catch {
    if (request === releaseRequest) releasesError.value = true
  } finally {
    if (request === releaseRequest) releasesLoading.value = false
  }
}

async function handleThemeToggle() {
  closeMobileMenu()
  await toggleTheme()
}

async function handleLogout() {
  closeMobileMenu()
  try {
    await authStore.logout()
  } finally {
    router.push('/login')
  }
}
</script>

<style scoped>
.mobile-header-menu {
  display: none;
}

.mobile-header-menu-item {
  display: flex;
  align-items: center;
  gap: 0.75rem;
  width: 100%;
  padding: 0.625rem 0.75rem;
  border-radius: 0.625rem;
  color: inherit;
  text-align: left;
  cursor: pointer;
  transition: background-color 0.15s ease, transform 0.15s ease;
}

.mobile-header-menu-item:active {
  transform: scale(0.98);
}

.mobile-header-menu-enter-active,
.mobile-header-menu-leave-active {
  transform-origin: top right;
  transition: opacity 0.16s ease, transform 0.16s ease;
}

.mobile-header-menu-enter-from,
.mobile-header-menu-leave-to {
  opacity: 0;
  transform: translateY(-0.5rem) scale(0.96);
}

.quick-search-trigger {
  height: 2.25rem;
  flex-shrink: 0;
}

.quick-search-trigger-label {
  max-width: 6rem;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  text-align: left;
  font-size: 0.875rem;
}

.quick-search-trigger-kbd {
  padding: 0 0.3rem;
  border: 1px solid rgb(209 213 219);
  border-radius: 0.375rem;
  font-size: 0.6875rem;
  line-height: 1.5;
}

.dark .quick-search-trigger-kbd {
  border-color: rgb(63 63 70);
}

/* Narrow desktops keep only the icon so the header still fits the page title. */
@media (max-width: 1279px) {
  .quick-search-trigger {
    width: 2.25rem;
    padding: 0;
    gap: 0;
    justify-content: center;
  }

  .quick-search-trigger-icon {
    width: 1.5rem;
    height: 1.5rem;
  }

  .quick-search-trigger-label,
  .quick-search-trigger-kbd {
    display: none;
  }
}

@media (max-width: 1024px) {
  .header-actions {
    display: none;
  }

  .mobile-header-menu {
    display: block;
  }
}
</style>
