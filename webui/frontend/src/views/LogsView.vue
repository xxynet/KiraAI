<template>
  <div
    ref="logPanel"
    class="p-4 sm:p-6"
    :class="fullscreen
      ? 'fixed inset-0 flex flex-col overflow-auto bg-[var(--color-surface)]'
      : 'glass-card rounded-lg shadow dark:shadow-gray-900/50'"
    :role="fullscreen ? 'dialog' : undefined"
    :aria-modal="fullscreen || undefined"
    :aria-label="fullscreen ? $t('logs.title') : undefined"
  >
    <div class="mb-4 flex flex-wrap items-center gap-3">
      <h3 class="shrink-0 text-lg font-semibold text-theme-strong">{{ $t('logs.title') }}</h3>
      <div ref="toolbar" class="flex flex-1 items-center justify-end gap-1 text-sm">
        <div ref="pauseControl">
          <UiButton
            :variant="isPaused ? 'primary' : 'secondary'"
            class="flex h-9 items-center gap-1.5 whitespace-nowrap focus-visible:ring-2"
            :title="isPaused ? $t('logs.resume_hint') : $t('logs.pause_hint')"
            :aria-pressed="isPaused"
            @click="togglePause"
          >
            <svg v-if="isPaused" class="h-4 w-4" fill="currentColor" viewBox="0 0 20 20" aria-hidden="true">
              <path d="M6.3 3.8a1 1 0 0 1 1.02.05l8 5a1 1 0 0 1 0 1.7l-8 5A1 1 0 0 1 5.8 14.7V5.3a1 1 0 0 1 .5-.87Z" />
            </svg>
            <svg v-else class="h-4 w-4" fill="currentColor" viewBox="0 0 20 20" aria-hidden="true">
              <path d="M6 4a1 1 0 0 1 1 1v10a1 1 0 1 1-2 0V5a1 1 0 0 1 1-1Zm8 0a1 1 0 0 1 1 1v10a1 1 0 1 1-2 0V5a1 1 0 0 1 1-1Z" />
            </svg>
            <span>{{ isPaused ? $t('logs.resume') : $t('logs.pause') }}</span>
          </UiButton>
        </div>
        <UiButton
          v-for="item in quickActions.slice(0, visibleActionCount)"
          :key="item.label"
          variant="secondary"
          class="log-icon-button shrink-0"
          :title="item.label"
          :aria-label="item.label"
          @click="item.action"
        >
          <component :is="item.icon" class="h-5 w-5" aria-hidden="true" />
        </UiButton>
        <div ref="menuControl" class="relative z-20">
          <ActionMenu
            compact
            :label="$t('header.more_actions')"
            trigger-class="h-9 w-9 items-center justify-center hover:bg-gray-50 dark:hover:bg-gray-700"
            :items="menuActions"
          />
        </div>
      </div>
    </div>

    <div class="mb-4 flex flex-wrap items-center gap-3 text-sm">
      <div class="flex min-w-0 flex-1 basis-full items-center gap-2 sm:basis-64">
        <UiButton variant="secondary" class="flex shrink-0 items-center gap-2 focus-visible:ring-2" @click="showFilterPanel = true">
          <IconFilter class="h-4 w-4" aria-hidden="true" />
          <span>{{ $t('logs.filter') }}</span>
        </UiButton>
        <UiSearchInput v-model="searchQuery" class="flex-1" :placeholder="$t('logs.search_placeholder')" />
      </div>
      <div class="ml-auto flex items-center gap-2">
        <UiButton
          variant="secondary"
          class="auto-scroll-button flex shrink-0 items-center gap-2 whitespace-nowrap focus-visible:ring-2"
          :aria-pressed="autoScroll"
          @click="toggleAutoScroll"
        >
          <svg class="h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 14l-7 7m0 0l-7-7m7 7V3" />
          </svg>
          <span>{{ $t('logs.auto_scroll') }}</span>
        </UiButton>
        <UiButton
          variant="secondary"
          class="grid h-[2.375rem] w-[2.375rem] place-items-center !p-0 focus-visible:ring-2"
          :title="fullscreenLabel"
          :aria-label="fullscreenLabel"
          @click="toggleFullscreen"
        >
          <component :is="fullscreen ? IconCollapse : IconExpand" class="h-5 w-5" aria-hidden="true" />
        </UiButton>
      </div>
    </div>

    <Modal v-model="showFilterPanel" content-class="max-w-md" :title="$t('logs.filter')">
      <fieldset class="px-6 py-5">
        <legend class="sr-only">{{ $t('logs.filter_level') }}</legend>
        <p aria-hidden="true" class="mb-2 text-sm text-theme-supporting">{{ $t('logs.filter_level') }}</p>
        <div class="grid grid-cols-[repeat(auto-fit,minmax(min(100%,8.5rem),1fr))] gap-2">
          <label
            v-for="option in levelOptions"
            :key="option.value"
            class="log-level-option flex min-h-11 cursor-pointer items-center gap-2 rounded-lg border px-3 transition-colors"
            :class="logLevelColor(option.value)"
          >
            <input v-model="filterLevels" type="checkbox" :value="option.value" class="peer sr-only" @change="applyFilter">
            <span aria-hidden="true" class="h-2 w-2 shrink-0 rounded-full bg-current opacity-40 peer-checked:opacity-100" />
            <span class="font-mono text-sm font-semibold tracking-wide text-theme-body">
              {{ option.label }}
            </span>
            <IconCheck class="ml-auto h-4 w-4 shrink-0 opacity-0 peer-checked:opacity-100" aria-hidden="true" />
          </label>
        </div>
      </fieldset>
      <fieldset class="min-w-0 px-6 pb-5">
        <legend class="mb-2 text-sm text-theme-supporting">{{ $t('logs.display_limit') }}</legend>
        <div class="grid grid-cols-3 gap-1 rounded-xl bg-gray-100 p-1 dark:bg-gray-800">
          <label v-for="count in limitOptions" :key="count" class="relative cursor-pointer">
            <input v-model="displayLimit" type="radio" name="log-display-limit" :value="count" class="peer sr-only">
            <span
              class="block rounded-lg py-2 text-center text-sm tabular-nums transition-colors peer-focus-visible:outline peer-focus-visible:outline-2 peer-focus-visible:outline-[var(--accent-500)]"
              :class="displayLimit === count
                ? 'bg-white font-medium text-theme-strong shadow-sm ring-1 ring-inset ring-gray-300 dark:bg-gray-700 dark:ring-gray-500'
                : 'text-theme-supporting hover:bg-gray-200 dark:hover:bg-gray-700/60'"
            >
              {{ $t('logs.line_count', { count }) }}
            </span>
          </label>
        </div>
      </fieldset>
      <template #footer>
        <UiButton @click="showFilterPanel = false">{{ $t('common.close') }}</UiButton>
      </template>
    </Modal>

    <ConfirmModal
      ref="clearConfirmRef"
      :title="$t('logs.clear')"
      :message="$t('logs.clear_confirm')"
      :cancel-text="$t('common.cancel')"
      :confirm-text="$t('logs.clear')"
      @confirm="clearLogs"
    />

    <!-- Install dependencies modal -->
    <Modal v-model="showInstallPanel" content-class="max-w-md" :title="$t('logs.install_deps')">
      <div class="px-6 py-5 flex-1 overflow-y-auto">
        <div class="mb-4">
          <label class="block text-sm font-medium text-theme-body mb-2">{{ $t('logs.install_packages_label') }}</label>
          <UiTextarea
            v-model="installPackagesInput"
            :placeholder="$t('logs.install_packages_placeholder')"
            class="w-full rounded-lg px-3 py-2 font-mono text-sm resize-none transition-colors"
            rows="3"
            @keydown.ctrl.enter="handleInstall"
          />
        </div>
      </div>
      <template #footer>
        <UiButton variant="secondary" @click="showInstallPanel = false">{{ $t('logs.install_close') }}</UiButton>
        <UiButton :disabled="isInstalling" class="flex items-center" @click="handleInstall">
          <IconSpinner v-if="isInstalling" class="w-5 h-5 mr-2 animate-spin" />
          <IconPackage v-else class="w-5 h-5 mr-2" />
          <span>{{ isInstalling ? $t('logs.install_installing') : $t('logs.install_btn') }}</span>
        </UiButton>
      </template>
    </Modal>

    <!-- Log container -->
    <div class="relative" :class="{ 'min-h-24 flex-1': fullscreen }">
      <div
        ref="logContainerRef"
        id="log-container"
        class="rounded-lg p-4 overflow-y-auto"
        :class="fullscreen ? 'absolute inset-0' : 'min-h-64 h-[calc(100vh-18rem)]'"
        @scroll.passive="onScroll"
      >
        <div v-if="visibleLogs.length === 0" class="flex h-full flex-col items-center justify-center gap-2">
          <component :is="searchQuery.trim() ? IconSearch : IconTerminal" class="h-10 w-10 text-theme-faint" aria-hidden="true" />
          <p class="text-theme-subtle">{{ searchQuery.trim() ? $t('logs.no_matches') : $t('logs.no_logs') }}</p>
        </div>
        <div
          v-for="log in visibleLogs"
          :key="log.id"
          data-log-entry
          class="font-mono text-base whitespace-normal break-words"
        >
          <template v-for="(part, index) in logParts(log)" :key="index">
            <span :class="part.class" :style="part.style"><template
              v-for="(segment, segmentIndex) in highlightText(part.text)"
              :key="segmentIndex"
            ><mark v-if="segment.match" class="log-search-match">{{ segment.text }}</mark><template v-else>{{ segment.text }}</template></template></span>
          </template>
        </div>
      </div>

      <!-- Held-stream pill: new lines are buffered, not injected, so the view never jumps -->
      <transition
        enter-active-class="transition duration-150 ease-out"
        enter-from-class="opacity-0 translate-y-2"
        leave-active-class="transition duration-100 ease-in"
        leave-to-class="opacity-0 translate-y-2"
      >
        <button
          v-if="isHeld"
          class="absolute bottom-4 left-1/2 -translate-x-1/2 px-4 py-2 rounded-full shadow-lg bg-[var(--color-button-primary-bg)] text-[var(--color-button-primary-text)] text-sm font-medium hover:bg-[var(--color-button-primary-hover-bg)] transition-colors flex items-center"
          @click="jumpToLatest"
        >
          <svg class="w-4 h-4 mr-2" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 14l-7 7m0 0l-7-7m7 7V3" />
          </svg>
          <span v-if="pendingCount > 0">{{ $t('logs.new_logs', { count: pendingCount }) }}</span>
          <span v-else>{{ $t('logs.jump_to_latest') }}</span>
        </button>
      </transition>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, watch, nextTick, onMounted, onUnmounted } from 'vue'
import { useI18n } from 'vue-i18n'
import { useSSE } from '@/composables/useSSE'
import { getLogHistory, installPackages } from '@/api/logs'
import { registerModal } from '@/components/common/modalFocus'
import ActionMenu from '@/components/common/ActionMenu.vue'
import ConfirmModal from '@/components/common/ConfirmModal.vue'
import UiSearchInput from '@/components/ui/UiSearchInput.vue'
import { notify } from '@/composables/useNotification'
import { IconExpand, IconCollapse, IconCheck, IconTrash, IconRefresh, IconDownload, IconPackage, IconSpinner, IconFilter, IconSearch, IconTerminal } from '@/components/icons'
import Modal from '@/components/common/Modal.vue'
import UiTextarea from '@/components/ui/UiTextarea.vue'
import UiButton from '@/components/ui/UiButton.vue'
import type { LogEntry } from '@/types'

// A stable, monotonically increasing id per row. Using the array index as the
// v-for key made Vue patch every existing row whenever the queue was trimmed
// from the front, which caused visible flicker and lost text selection.
type LogRow = LogEntry & { id: number }

// How close to the bottom (in px) still counts as "following the stream".
// A pixel threshold behaves consistently at any content height, unlike the
// previous scrollHeight ratio which flipped behaviour as the buffer grew.
const STICK_THRESHOLD_PX = 48

const { t } = useI18n()
const logContainerRef = ref<HTMLElement | null>(null)
const filterLevels = ref<string[]>(['info', 'warning', 'error'])
const allLogs = ref<LogRow[]>([])
// Lines that arrived while the view was held. They are kept out of `allLogs`
// so the rendered list is completely static while the user is reading.
const pendingLogs = ref<LogRow[]>([])
const droppedWhileHeld = ref(0)
const MAX_BUFFER_SIZE = 500
const displayLimit = ref(100)
const limitOptions = [100, 200, 500]
const searchQuery = ref('')
const searchTerm = computed(() => searchQuery.value.trim().toLowerCase())
const showFilterPanel = ref(false)
const clearConfirmRef = ref<InstanceType<typeof ConfirmModal> | null>(null)

const isPaused = ref(false)
const autoScroll = ref(true)
const atBottom = ref(true)

const { messages, connect, disconnect, clear: clearSSE } = useSSE()

const logPanel = ref<HTMLElement | null>(null)
const fullscreen = ref(false)
const fullscreenLabel = computed(() => t(fullscreen.value ? 'logs.exit_fullscreen' : 'logs.fullscreen'))

function toggleFullscreen() {
  fullscreen.value = !fullscreen.value
}

watch(fullscreen, (open, _, onCleanup) => {
  if (autoScroll.value && !isHeld.value) scrollToBottom()
  const panel = logPanel.value
  if (!open || !panel) return

  const close = () => { fullscreen.value = false }
  const unregister = registerModal(panel, panel, close)
  // Keep dialogs teleported to body visible above the expanded log panel.
  const root = document.documentElement
  onCleanup(() => {
    unregister()
    panel.style.removeProperty('z-index')
  })
  if (!document.fullscreenEnabled || document.fullscreenElement) return

  const syncFullscreen = () => {
    if (document.fullscreenElement !== root) close()
  }
  document.addEventListener('fullscreenchange', syncFullscreen)
  const entered = root.requestFullscreen().then(() => true, error => {
    console.warn('Using in-page fullscreen for logs', error)
    return false
  })
  onCleanup(() => {
    document.removeEventListener('fullscreenchange', syncFullscreen)
    // A quick close can happen while the browser is still entering fullscreen.
    entered.then(success => {
      if (success && document.fullscreenElement === root) {
        document.exitFullscreen().catch(error => console.error('Failed to exit fullscreen', error))
      }
    })
  })
}, { flush: 'post' })

const toolbar = ref<HTMLElement | null>(null)
const pauseControl = ref<HTMLElement | null>(null)
const menuControl = ref<HTMLElement | null>(null)
const visibleActionCount = ref(0)
const quickActions = computed(() => [
  { label: t('logs.refresh'), icon: IconRefresh, action: refreshLogs },
  { label: t('logs.download'), icon: IconDownload, action: downloadLogs },
])
const menuActions = computed(() => [
  ...quickActions.value.slice(visibleActionCount.value),
  { label: t('logs.install_deps'), icon: IconPackage, action: () => { showInstallPanel.value = true } },
  { label: t('logs.clear'), icon: IconTrash, danger: true, dividerBefore: true, action: () => clearConfirmRef.value?.open() },
])

function updateQuickActions(remaining: number, slotWidth: number) {
  visibleActionCount.value = slotWidth > 0
    ? Math.max(0, Math.min(quickActions.value.length, Math.floor(remaining / slotWidth)))
    : 0
}

let toolbarObserver: ResizeObserver | undefined
onMounted(() => {
  const bar = toolbar.value!
  const pause = pauseControl.value!
  const menu = menuControl.value!
  // Measure only permanent controls so moving actions cannot change their own budget.
  function measureToolbar() {
    const gap = parseFloat(getComputedStyle(bar).columnGap)
    const iconWidth = menu.getBoundingClientRect().width
    const minimum = pause.getBoundingClientRect().width + iconWidth + gap
    bar.style.minWidth = minimum + 'px'
    updateQuickActions(bar.getBoundingClientRect().width - minimum, iconWidth + gap)
  }
  toolbarObserver = new ResizeObserver(measureToolbar)
  for (const element of [bar, pause, menu]) toolbarObserver.observe(element)
})
onUnmounted(() => toolbarObserver?.disconnect())

const showInstallPanel = ref(false)
const installPackagesInput = ref('')
const isInstalling = ref(false)

let rowId = 0
let scrollRaf = 0

const levelOptions = [
  { label: 'DEBUG', value: 'debug' },
  { label: 'INFO', value: 'info' },
  { label: 'WARNING', value: 'warning' },
  { label: 'ERROR', value: 'error' },
]

// The stream is "held" whenever appending would move content under the user's
// eyes: either they explicitly paused, or they scrolled away from the bottom.
const isHeld = computed(() => isPaused.value || !atBottom.value)
const pendingCount = computed(() => pendingLogs.value.length)

// The view can also stop being held without going through pause/jump-to-latest,
// e.g. the user drags the scrollbar back to the bottom or a resize recomputes
// `atBottom` as true. Flush on every release so buffered lines are never left
// orphaned (lost from the view, and appended out of order on the next hold).
watch(isHeld, (held) => {
  if (!held) flushPending()
})

function matchesFilters(log: LogRow): boolean {
  const level = log.level?.toLowerCase()
  // CRITICAL is treated the same as ERROR
  const normalized = level === 'critical' ? 'error' : level
  return filterLevels.value.includes(normalized)
    && (!searchTerm.value || logParts(log).some(part => part.text.toLowerCase().includes(searchTerm.value)))
}

const visibleLogs = computed(() => allLogs.value.slice(-displayLimit.value).filter(matchesFilters))

watch(displayLimit, (limit) => {
  localStorage.setItem('log_display_limit', String(limit))
  if (!isHeld.value) scrollToBottom()
})

watch(searchQuery, () => {
  if (!isHeld.value) scrollToBottom()
})

function logParts(log: LogRow) {
  return [
    { text: `[${log.timestamp}] `, class: 'text-theme-subtle' },
    { text: padLevel(log.level), class: `${logLevelColor(log.level)} font-semibold whitespace-pre-wrap` },
    { text: log.logger ? ` [${log.logger}]` : '', class: 'font-semibold', style: { color: log.color || '#3b82f6' } },
    { text: ` ${log.message}`, class: 'text-theme-body whitespace-pre-wrap' },
  ]
}

function highlightText(text: string): { text: string; match: boolean }[] {
  const term = searchTerm.value
  if (!term) return [{ text, match: false }]
  const parts: { text: string; match: boolean }[] = []
  const lowerText = text.toLowerCase()
  let offset = 0
  let index = lowerText.indexOf(term)
  while (index !== -1) {
    if (index > offset) parts.push({ text: text.slice(offset, index), match: false })
    parts.push({ text: text.slice(index, index + term.length), match: true })
    offset = index + term.length
    index = lowerText.indexOf(term, offset)
  }
  if (offset < text.length) parts.push({ text: text.slice(offset), match: false })
  return parts
}

function applyFilter() {
  localStorage.setItem('log_filter_levels', JSON.stringify(filterLevels.value))
  // Don't yank a held view (paused or scrolled up) to the bottom on a filter
  // change — scrollToBottom sets atBottom=true, which would also flush the hold.
  if (!isHeld.value) scrollToBottom()
}

function toggleAutoScroll() {
  autoScroll.value = !autoScroll.value
  localStorage.setItem('log_auto_scroll', JSON.stringify(autoScroll.value))
  if (autoScroll.value) jumpToLatest()
}

function togglePause() {
  if (isPaused.value) {
    isPaused.value = false
    flushPending()
  } else {
    isPaused.value = true
  }
}

function jumpToLatest() {
  isPaused.value = false
  flushPending()
}

function flushPending() {
  if (pendingLogs.value.length > 0) {
    allLogs.value.push(...pendingLogs.value)
    pendingLogs.value = []
    trimVisible()
  }
  // Surface dropped lines as a one-shot notice; a banner gated on `isHeld` would
  // vanish at the exact moment the user releases the hold, so they'd never see it.
  if (droppedWhileHeld.value > 0) {
    notify(t('logs.buffer_overflow', { count: droppedWhileHeld.value }), 'warning')
    droppedWhileHeld.value = 0
  }
  scrollToBottom()
}

function trimVisible() {
  // Keep enough history for every display limit without reloading the stream.
  const overflow = allLogs.value.length - MAX_BUFFER_SIZE
  if (overflow > 0) allLogs.value = allLogs.value.slice(overflow)
}

function ingest(rows: LogRow[]) {
  if (rows.length === 0) return

  if (isHeld.value) {
    pendingLogs.value.push(...rows)
    const overflow = pendingLogs.value.length - MAX_BUFFER_SIZE
    if (overflow > 0) {
      pendingLogs.value = pendingLogs.value.slice(overflow)
      droppedWhileHeld.value += overflow
    }
    return
  }

  allLogs.value.push(...rows)
  trimVisible()
  // With auto-scroll off we deliberately leave `atBottom` untouched: a plain
  // append must not unpin the view (that would make "auto-scroll off" silently
  // degenerate into "paused" once a couple of rows pile up below the fold).
  // Only a user-initiated scroll or resize recomputes it.
  if (autoScroll.value) scrollToBottom()
}

function parseLogMessage(raw: unknown): LogRow {
  try {
    const logData = typeof raw === 'string' ? JSON.parse(raw) : raw
    return {
      id: rowId++,
      timestamp: logData.time || logData.timestamp || new Date().toLocaleString(),
      level: logData.level || 'info',
      message: logData.message || logData.msg || '',
      logger: logData.logger || logData.name || '',
      color: logData.color || '',
    }
  } catch {
    // Preserve raw text messages when JSON parse fails
    return {
      id: rowId++,
      timestamp: new Date().toLocaleString(),
      level: 'info',
      message: String(raw),
      logger: '',
      color: '',
    }
  }
}

function toRows(entries: LogEntry[]): LogRow[] {
  return entries.map(entry => ({ ...entry, id: rowId++ }))
}

function clearLogs() {
  allLogs.value = []
  pendingLogs.value = []
  droppedWhileHeld.value = 0
  clearSSE()
  // The now-empty list is trivially "at the bottom"; recompute rather than
  // relying on the incidental scroll event that emptying happens to fire.
  nextTick(updateAtBottom)
  notify(t('logs.cleared'), 'success')
}

async function refreshLogs() {
  disconnect()
  clearSSE()
  pendingLogs.value = []
  droppedWhileHeld.value = 0
  isPaused.value = false
  try {
    const res = await getLogHistory(MAX_BUFFER_SIZE)
    allLogs.value = toRows(res.data.logs || [])
    // Defensive cap in case the backend returns more than requested.
    trimVisible()
    scrollToBottom()
    notify(t('logs.refreshed'), 'success')
  } catch (e) {
    console.error('Failed to load log history:', e)
    notify(t('logs.refresh_failed'), 'error')
  }
  loadLogs()
}

function loadLogs() {
  const token = localStorage.getItem('jwt_token')
  if (token) {
    connect(`/api/live-log`, token)
  }
}

function logLevelColor(level: string) {
  const l = level?.toLowerCase()
  if (l === 'error' || l === 'critical') return 'text-status-danger'
  if (l === 'warning') return 'text-status-warning'
  if (l === 'info') return 'text-status-success'
  if (l === 'debug') return 'text-cyan-600 dark:text-cyan-400'
  return 'text-theme-subtle'
}

function padLevel(level: string): string {
  // Pad to 7 characters for alignment (WARNING is 7 chars)
  return (level || 'INFO').toUpperCase().padEnd(7, ' ')
}

function updateAtBottom() {
  const el = logContainerRef.value
  if (!el) return
  atBottom.value = el.scrollHeight - el.scrollTop - el.clientHeight <= STICK_THRESHOLD_PX
}

function onScroll() {
  // Coalesce the burst of scroll events a single gesture produces.
  if (scrollRaf) return
  scrollRaf = requestAnimationFrame(() => {
    scrollRaf = 0
    updateAtBottom()
  })
}

function scrollToBottom() {
  nextTick(() => {
    const el = logContainerRef.value
    if (!el) return
    // Instant (not smooth) so the scroll handler sees a single settled
    // position instead of intermediate ones that would unpin the view.
    el.scrollTop = el.scrollHeight
    atBottom.value = true
  })
}

function formatLogLine(log: LogRow): string {
  const logger = log.logger ? ` [${log.logger}]` : ''
  return `[${log.timestamp}] ${padLevel(log.level)}${logger} ${log.message}`
}

function downloadLogs() {
  // Built from the data model rather than the DOM: the previous version
  // exported only what happened to be rendered, and would now also miss
  // anything buffered while the stream was held.
  const rows = [...visibleLogs.value, ...pendingLogs.value.filter(matchesFilters)]
  if (rows.length === 0) {
    notify(t('logs.no_logs'), 'warning')
    return
  }

  const blob = new Blob([rows.map(formatLogLine).join('\n')], { type: 'text/plain;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = `logs_${new Date().toISOString().replace(/[:.]/g, '-')}.txt`
  a.click()
  URL.revokeObjectURL(url)
}

async function handleInstall() {
  const packages = installPackagesInput.value.trim()
  if (!packages) {
    notify(t('logs.install_no_packages'), 'warning')
    return
  }
  isInstalling.value = true
  try {
    await installPackages(packages)
    notify(t('logs.install_started'), 'success')
    showInstallPanel.value = false
    installPackagesInput.value = ''
  } catch (e: any) {
    console.error('Failed to start package installation:', e)
    if (e?.response?.status === 409) {
      notify(t('logs.install_already_running'), 'warning')
    } else {
      notify(t('logs.install_failed'), 'error')
    }
  } finally {
    isInstalling.value = false
  }
}

// Watch for new SSE messages
watch(messages, (msgs) => {
  if (msgs.length === 0) return
  const rows = msgs.map(parseLogMessage)
  // Clear SSE buffer to prevent memory leak. This re-triggers the watcher with
  // an empty array, which the guard above short-circuits.
  clearSSE()
  ingest(rows)
}, { deep: true })

onMounted(async () => {
  // Load saved filter levels
  try {
    const raw = localStorage.getItem('log_filter_levels')
    if (raw !== null) {
      const saved = JSON.parse(raw)
      if (Array.isArray(saved)) filterLevels.value = saved
    }
  } catch { /* ignore */ }

  // Load saved auto-scroll preference
  try {
    const raw = localStorage.getItem('log_auto_scroll')
    if (raw !== null) autoScroll.value = JSON.parse(raw) !== false
  } catch { /* ignore */ }

  const savedLimit = Number(localStorage.getItem('log_display_limit'))
  if (limitOptions.includes(savedLimit)) displayLimit.value = savedLimit

  // Load history
  try {
    const res = await getLogHistory(MAX_BUFFER_SIZE)
    allLogs.value = toRows(res.data.logs || [])
    // Defensive cap in case the backend returns more than requested.
    trimVisible()
    scrollToBottom()
  } catch (e) {
    console.error('Failed to load log history:', e)
  }

  // Resizing changes clientHeight, which changes what counts as "at bottom"
  window.addEventListener('resize', updateAtBottom)

  // Connect SSE
  loadLogs()
})

onUnmounted(() => {
  window.removeEventListener('resize', updateAtBottom)
  if (scrollRaf) cancelAnimationFrame(scrollRaf)
  disconnect()
})
</script>

<style scoped>
.auto-scroll-button[aria-pressed="true"] {
  border-color: var(--accent-500);
  color: var(--color-action);
  background-color: var(--color-action-soft);
}

.auto-scroll-button[aria-pressed="true"]:hover {
  background-color: var(--color-action-highlight);
}
.log-level-option {
  border-color: var(--color-border-control);
}

.log-level-option:has(:checked) {
  border-color: color-mix(in srgb, currentColor 40%, var(--color-border-control));
  background-color: color-mix(in srgb, currentColor 8%, transparent);
}

.log-level-option:hover {
  border-color: currentColor;
  background-color: color-mix(in srgb, currentColor 13%, transparent);
}

.log-level-option:has(:focus-visible) {
  outline: 2px solid currentColor;
  outline-offset: 2px;
}

.log-icon-button {
  display: grid;
  place-items: center;
  width: 2.25rem;
  height: 2.25rem;
  padding: 0;
  border-color: transparent;
  color: var(--color-text-secondary);
}
</style>
