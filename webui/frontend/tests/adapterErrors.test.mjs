import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import { runInNewContext } from 'node:vm'
import { parse, compileScript } from '@vue/compiler-sfc'
import * as Vue from 'vue'
import ts from 'typescript'

function compile(path) {
  const { descriptor } = parse(readFileSync(new URL(path, import.meta.url), 'utf8'))
  const script = compileScript(descriptor, { id: 'adapter-error-test' }).content
  return ts.transpileModule(script, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
  }).outputText
}
const view = compile('../src/views/AdapterView.vue')
const modal = compile('../src/components/AdapterFormModal.vue')
const onboarding = compile('../src/components/OnboardingAdapter.vue')
const adapterList = ts.transpile(readFileSync(new URL('../src/composables/useAdapterList.ts', import.meta.url), 'utf8'), {
  module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020,
})

const names = {}
runInNewContext(ts.transpile(readFileSync(new URL('../src/utils/availableName.ts', import.meta.url), 'utf8'), {
  module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020,
}), { exports: names })

function setup(compiled = view, api = {}, adapters = []) {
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
    require: function resolveModule(id) {
      if (id === '@/composables/useAdapterList') {
        const list = {}
        runInNewContext(adapterList, { exports: list, require: resolveModule, Error })
        return list
      }
      if (id === 'vue') return {
        ...Vue, onMounted(fn) { mounted = fn }, onBeforeUnmount(fn) { unmounted = fn }, watch() {},
      }
      if (id === 'vue-i18n') return { useI18n: () => ({ t: key => key, te: () => false }) }
      if (id === '@/composables/useLocalized') return { useLocalized: () => ({ localize: () => '' }) }
      if (id === '@/composables/useTheme') return { useTheme: () => ({ isDark: Vue.ref(false) }) }
      if (id === '@/composables/useNotification') return { notify: (...args) => notifications.push(args) }
      if (id === '@/api/adapter') return { ...api, getAdapters: () => new Promise((resolve, reject) => pending.push({ resolve, reject })) }
      if (id === '@/utils/availableName') return names
      if (id === '@/components/icons') return {}
      if (id.endsWith('.vue')) return { default: {} }
      throw new Error(`Unexpected dependency: ${id}`)
    },
  })
  const events = []
  const state = exports.default.setup({ adapters }, { expose() {}, emit: event => events.push(event) })
  return { state, pending, timers, notifications, events, mount: () => mounted(), unmount: () => unmounted() }
}

const flush = async () => { for (let i = 0; i < 5; i++) await Promise.resolve() }

test('onboarding switches preserve configuration, prevent duplicate writes and retain state on failure', async () => {
  const calls = []
  const { state, notifications } = setup(onboarding, {
    updateAdapter: async (id, payload) => {
      calls.push({ id, ...payload })
      if (calls.length === 3) throw new Error('offline')
      return { data: { id, ...payload } }
    },
  })
  const adapter = { id: 'one', name: 'Chat', platform: 'qq', config: { port: 42 }, description: 'Home', status: 'inactive' }
  state.adapters.value = [adapter]
  const first = state.toggleStatus(adapter, true)
  assert.ok(state.updating.has(adapter.id))
  await state.toggleStatus(adapter, true)
  await first
  assert.deepEqual(calls, [{ ...adapter, status: 'active' }])
  assert.equal(state.adapters.value[0].status, 'active')
  await state.toggleStatus(state.adapters.value[0], false)
  assert.equal(state.adapters.value[0].status, 'inactive')
  await state.toggleStatus(state.adapters.value[0], true)
  assert.equal(state.adapters.value[0].status, 'inactive')
  assert.equal(state.updating.size, 0)
  assert.deepEqual(notifications.at(-1), ['adapter.status_update_failed: offline', 'error'])
})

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

test('platform selection waits for schema, ignores duplicate and stale requests, and clears QR on return', async () => {
  const requests = []
  const cancelled = []
  const { state } = setup(modal, {
    getAdapterPlatforms: async details => ({ data: details ? [{ id: 'chat:qr', login_method: 'qrcode' }] : [] }),
    getAdapterSchema: id => new Promise(resolve => requests.push({ id, resolve })),
    cancelAdapterQRCodeLogin: async id => cancelled.push(id),
  }, [{ name: 'chat-qr' }])
  state.openCreateDialog()
  state.platformSearch.value = 'chat'
  const first = state.onPlatformChange('chat')
  await state.onPlatformChange('chat')
  assert.equal(requests.length, 1)
  assert.equal(state.choosingPlatform.value, true)
  const latest = state.onPlatformChange('chat:qr')
  requests[0].resolve({ data: { id: 'chat' } })
  await first
  assert.equal(state.pendingPlatform.value, 'chat:qr')
  assert.equal(state.choosingPlatform.value, true)
  requests[1].resolve({ data: { id: 'chat:qr' } })
  await latest
  assert.equal(state.choosingPlatform.value, false)
  assert.equal(state.form.value.name, 'chat-qr-2')
  assert.equal(state.supportsQRCodeLogin.value, true)
  state.qrLoginSessionId.value = 'session'
  state.form.value.config.key = 'old'
  await state.onPlatformChange('')
  assert.deepEqual(cancelled, ['session'])
  assert.equal(state.form.value.config.key, undefined)
  assert.equal(state.choosingPlatform.value, true)
  assert.equal(state.platformSearch.value, 'chat')
})

test('failed platform selection keeps search and allows retry, while editing preserves settings', async () => {
  let failed = true
  const { state, notifications } = setup(modal, {
    getAdapterPlatforms: async () => ({ data: [{ id: 'chat' }] }),
    getAdapterSchema: async () => {
      if (failed) throw new Error('offline')
      return { data: { fields: [] } }
    },
  })
  state.openCreateDialog()
  state.platformSearch.value = 'chat'
  await state.onPlatformChange('chat')
  assert.equal(state.choosingPlatform.value, true)
  assert.equal(state.pendingPlatform.value, '')
  assert.equal(state.platformSearch.value, 'chat')
  assert.equal(notifications[0][0], 'adapter.schema_load_failed')
  failed = false
  await state.onPlatformChange('chat')
  assert.equal(state.form.value.platform, 'chat')
  state.form.value.name = 'Personal'
  state.nameEdited.value = true
  await state.onPlatformChange('')
  await state.onPlatformChange('chat')
  assert.equal(state.form.value.name, 'Personal')
  await state.openEditDialog({ id: 'one', name: 'Existing', platform: 'chat', config: { key: 'saved' } })
  await flush()
  assert.equal(state.choosingPlatform.value, false)
  assert.equal(state.form.value.name, 'Existing')
  assert.equal(state.form.value.config.key, 'saved')
  assert.ok(state.adapterSchema.value)
})

test('onboarding loads adapters without polling and the shared form signals a successful save', async () => {
  const ctx = setup(onboarding)
  const initial = ctx.mount()
  ctx.pending.shift().resolve({ data: [] })
  await initial
  assert.equal(ctx.timers.size, 0)
  const created = []
  const { state, events } = setup(modal, {
    getAdapterPlatforms: async () => ({ data: [{ id: 'chat' }] }),
    getAdapterSchema: async () => ({ data: { fields: [] } }),
    createAdapter: async payload => created.push(payload),
  })
  state.openCreateDialog()
  await state.onPlatformChange('chat')
  state.configFormRef.value = { validate: () => ({ valid: true }) }
  await state.handleSave()
  assert.equal(created[0].platform, 'chat')
  assert.equal(state.dialogVisible.value, false)
  assert.deepEqual(events, ['saved'])
})

test('onboarding keeps startup error details and reports a failure even when enabled', async () => {
  const error = { message: 'Startup failed', traceback: 'stack' }
  const adapter = { id: 'one', status: 'inactive' }
  const { state, notifications } = setup(onboarding, {
    updateAdapter: async () => ({ data: { ...adapter, status: 'active', error } }),
  })
  state.adapters.value = [adapter]
  await state.toggleStatus(adapter, true)
  assert.deepEqual(state.adapters.value[0].error, error)
  assert.deepEqual(notifications, [[error.message, 'error']])
})
