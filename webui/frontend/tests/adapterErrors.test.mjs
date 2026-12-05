import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import { runInNewContext } from 'node:vm'
import { parse, compileScript } from '@vue/compiler-sfc'
import * as Vue from 'vue'
import ts from 'typescript'

const { descriptor } = parse(readFileSync(new URL('../src/views/AdapterView.vue', import.meta.url), 'utf8'))
const script = compileScript(descriptor, { id: 'adapter-error-test' }).content
const compiled = ts.transpileModule(script, {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
}).outputText

function setup() {
  const pending = []
  const timers = new Map()
  const notifications = []
  let mounted, unmounted
  const exports = {}
  runInNewContext(compiled, {
    exports,
    console: { error() {} },
    setTimeout(callback) { const id = timers.size + 1; timers.set(id, callback); return id },
    clearTimeout(id) { timers.delete(id) },
    require(id) {
      if (id === 'vue') return {
        ...Vue, onMounted(fn) { mounted = fn }, onBeforeUnmount(fn) { unmounted = fn }, watch() {},
      }
      if (id === 'vue-i18n') return { useI18n: () => ({ t: key => key, te: () => false }) }
      if (id === '@/composables/useLocalized') return { useLocalized: () => ({ localize: () => '' }) }
      if (id === '@/composables/useTheme') return { useTheme: () => ({ isDark: Vue.ref(false) }) }
      if (id === '@/composables/useNotification') return { notify: (...args) => notifications.push(args) }
      if (id === '@/api/adapter') return { getAdapters: () => new Promise((resolve, reject) => pending.push({ resolve, reject })) }
      if (id === '@/utils/availableName' || id === '@/components/icons') return {}
      if (id.endsWith('.vue')) return { default: {} }
      throw new Error(`Unexpected dependency: ${id}`)
    },
  })
  const state = exports.default.setup({}, { expose() {} })
  return { state, pending, timers, notifications, mount: () => mounted(), unmount: () => unmounted() }
}

const flush = async () => { for (let i = 0; i < 5; i++) await Promise.resolve() }

test('refresh discovers runtime failures, waits for requests and stops on unmount', async () => {
  const ctx = setup()
  ctx.mount()
  assert.equal(ctx.timers.size, 0)
  ctx.pending.shift().resolve({ data: [{ id: 'one', status: 'active', error: null }] })
  await flush()
  assert.equal(ctx.timers.size, 1)
  const [id, callback] = ctx.timers.entries().next().value
  ctx.timers.delete(id)
  const polling = callback()
  assert.equal(ctx.timers.size, 0)
  ctx.pending.shift().resolve({ data: [{ id: 'one', status: 'active', error: { message: 'RuntimeError: actual failure', traceback: 'Traceback (most recent call last):\nRuntimeError: actual failure' } }] })
  await polling
  assert.equal(ctx.state.adapters.value[0].error.message, 'RuntimeError: actual failure')
  assert.equal(ctx.state.adapters.value[0].status, 'active')
  ctx.unmount()
  assert.equal(ctx.timers.size, 0)
})

test('older responses and requests completed after unmount cannot overwrite the cards', async () => {
  const ctx = setup()
  const old = ctx.state.loadAdapters()
  const current = ctx.state.loadAdapters()
  ctx.pending[1].resolve({ data: [{ id: 'new', error: { message: 'failure', traceback: 'stack' } }] })
  await current
  ctx.pending[0].resolve({ data: [{ id: 'old', error: null }] })
  await old
  assert.equal(ctx.state.adapters.value[0].id, 'new')
  const last = ctx.state.refreshAdapters()
  ctx.unmount()
  ctx.pending[2].resolve({ data: [] })
  await last
  assert.equal(ctx.state.adapters.value[0].id, 'new')
  assert.equal(ctx.timers.size, 0)
})

test('polling failures preserve visible errors without repeated notifications', async () => {
  const ctx = setup()
  ctx.state.adapters.value = [{ id: 'one', error: { message: 'failure', traceback: 'stack' } }]
  const polling = ctx.state.refreshAdapters()
  ctx.pending[0].reject(new Error('network unavailable'))
  await polling
  assert.equal(ctx.state.adapters.value[0].error.message, 'failure')
  assert.equal(ctx.notifications.length, 0)
  assert.equal(ctx.timers.size, 1)
  ctx.unmount()
})
