import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import { runInNewContext } from 'node:vm'
import { parse, compileScript } from '@vue/compiler-sfc'
import ts from 'typescript'
import * as Vue from 'vue'

const source = readFileSync(new URL('../src/views/LogsView.vue', import.meta.url), 'utf8')
const { descriptor } = parse(source)
const script = compileScript(descriptor, { id: 'logs-view-test' })
const { outputText } = ts.transpileModule(script.content, {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
})

function viewer(document) {
  const saved = new Map()
  const module = { exports: {} }
  let cleared = 0
  const scope = Vue.effectScope()
  runInNewContext(outputText, {
    module, exports: module.exports, document,
    localStorage: { getItem: key => saved.get(key) ?? null, setItem: (key, value) => saved.set(key, value) },
    require(id) {
      if (id === 'vue') return { ...Vue, onMounted() {}, onUnmounted() {} }
      if (id === '@/components/common/modalFocus') return { registerModal: () => () => {} }
      if (id === 'vue-i18n') return { useI18n: () => ({ t: key => key }) }
      if (id === '@/composables/useSSE') return {
        useSSE: () => ({ messages: Vue.ref([]), connect() {}, disconnect() {}, clear() { cleared++ } }),
      }
      if (id === '@/composables/useNotification') return { notify() {} }
      return {}
    },
  })
  const state = scope.run(() => module.exports.default.setup({}, { expose() {} }))
  return { state, saved, scope, cleared: () => cleared }
}

function rows(count) {
  return Array.from({ length: count }, (_, id) => ({
    id, timestamp: '2026-12-09 12:00:00', level: 'INFO', logger: 'KiraAI', message: `Line ${id}`,
  }))
}

test('display limits switch immediately and remember the selection', async () => {
  const { state, saved, scope } = viewer()
  try {
    state.ingest(rows(520))
    assert.equal(state.allLogs.value.length, 500)
    for (const limit of [100, 200, 500]) {
      state.displayLimit.value = limit
      await Vue.nextTick()
      assert.equal(state.visibleLogs.value.length, limit)
      assert.equal(state.visibleLogs.value[0].id, 520 - limit)
    }
    assert.equal(saved.get('log_display_limit'), '500')
  } finally { scope.stop() }
})

test('search matches each visible field and combines with level filters', () => {
  const { state, scope } = viewer()
  try {
    state.ingest([
      ...rows(1),
      { ...rows(1)[0], id: 1, level: 'CRITICAL', message: 'Connection FAILED' },
    ])
    for (const query of ['kiraai', '2026-12-09', 'INFO', 'line']) {
      state.searchQuery.value = query
      assert.ok(state.visibleLogs.value.some(row => row.id === 0))
    }
    state.searchQuery.value = '  failed  '
    assert.equal(state.visibleLogs.value.length, 1)
    state.filterLevels.value = ['info']
    assert.equal(state.visibleLogs.value.length, 0)
    state.searchQuery.value = ' '
    assert.equal(state.visibleLogs.value.length, 1)
  } finally { scope.stop() }
})

test('highlighting preserves original text, repeated matches, and literal special characters', () => {
  const { state, scope } = viewer()
  try {
    state.searchQuery.value = '[Error].*'
    const text = '<script>[ERROR].* and [error].*</script>'
    const segments = state.highlightText(text)
    assert.equal(segments.map(part => part.text).join(''), text)
    assert.deepEqual(Array.from(segments.filter(part => part.match), part => part.text), ['[ERROR].*', '[error].*'])
    state.searchQuery.value = ''
    assert.equal(state.highlightText(text).filter(part => part.match).length, 0)
  } finally { scope.stop() }
})

test('held logs stay buffered during searching and changing the display limit; clearing drops both buffers', async () => {
  const { state, scope, cleared } = viewer()
  try {
    state.ingest(rows(100))
    state.isPaused.value = true
    state.ingest(rows(520))
    state.searchQuery.value = 'line'
    state.displayLimit.value = 500
    await Vue.nextTick()
    assert.equal(state.allLogs.value.length, 100)
    assert.equal(state.pendingLogs.value.length, 500)
    assert.equal(state.droppedWhileHeld.value, 20)
    state.clearLogs()
    assert.equal(state.allLogs.value.length, 0)
    assert.equal(state.pendingCount.value, 0)
    assert.equal(state.droppedWhileHeld.value, 0)
    assert.equal(cleared(), 1)
  } finally { scope.stop() }
})

test('toolbar moves download then refresh into the menu as space shrinks', () => {
  const { state, scope } = viewer()
  try {
    const actions = state.quickActions.value
    assert.deepEqual(Array.from(actions, item => item.label), ['logs.refresh', 'logs.download'])
    for (const [width, count] of [[120, 2], [80, 2], [79, 1], [40, 1], [39, 0], [0, 0], [80, 2]]) {
      state.updateQuickActions(width, 40)
      assert.equal(state.visibleActionCount.value, count)
      const menu = state.menuActions.value
      assert.equal(menu[0].label, 'logs.auto_scroll')
      assert.deepEqual(menu.slice(1, -2), actions.slice(count))
      assert.deepEqual(Array.from(menu.slice(-2), item => item.label), ['logs.install_deps', 'logs.clear'])
    }
  } finally {
    scope.stop()
  }
})

test('auto-scroll menu reflects and saves the toggle state', () => {
  const { state, saved, scope } = viewer()
  try {
    const item = () => state.menuActions.value[0]
    assert.equal(item().pressed, true)
    item().action()
    assert.equal(item().pressed, false)
    assert.equal(saved.get('log_auto_scroll'), 'false')
    item().action()
    assert.equal(item().pressed, true)
    assert.equal(saved.get('log_auto_scroll'), 'true')
  } finally {
    scope.stop()
  }
})

test('fullscreen follows browser exits and releases a pending request after closing', async () => {
  const document = new EventTarget()
  document.fullscreenEnabled = true
  let enter
  document.documentElement = {
    requestFullscreen: () => new Promise(resolve => {
      enter = () => {
        document.fullscreenElement = document.documentElement
        resolve()
      }
    }),
  }
  document.exitFullscreen = async () => {
    document.fullscreenElement = null
    document.dispatchEvent(new Event('fullscreenchange'))
  }
  const { state, scope } = viewer(document)
  try {
    state.logPanel.value = { style: { removeProperty() {} } }
    state.toggleFullscreen()
    await Vue.nextTick()
    enter()
    assert.equal(state.fullscreenLabel.value, 'logs.exit_fullscreen')
    await document.exitFullscreen()
    await Vue.nextTick()
    assert.equal(state.fullscreen.value, false)

    state.toggleFullscreen()
    await Vue.nextTick()
    state.toggleFullscreen()
    await Vue.nextTick()
    enter()
    await new Promise(resolve => setImmediate(resolve))
    assert.equal(document.fullscreenElement, null)
  } finally {
    scope.stop()
  }
})
