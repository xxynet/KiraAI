import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import { runInNewContext } from 'node:vm'
import { ref, shallowRef, computed } from 'vue'
import ts from 'typescript'

function compile(path, imports, globals = {}) {
  const source = readFileSync(new URL(path, import.meta.url), 'utf8')
  const { outputText } = ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
  })
  const module = { exports: {} }
  runInNewContext(outputText, {
    module, exports: module.exports, URL, ...globals,
    require(id) {
      if (!(id in imports)) throw new Error(`Unexpected import: ${id}`)
      return imports[id]
    },
  })
  return module.exports
}

const utils = compile('../src/api/github.ts', { './client': {} })
const user = { login: 'octocat', avatar_url: 'avatar' }
const device = { flow_id: 'pending-flow', user_code: 'ABCD-EFGH', interval: 5, expires_in: 900, verification_uri: 'https://github.com/login/device' }
const deferred = () => {
  let resolve, reject
  const promise = new Promise((yes, no) => { resolve = yes; reject = no })
  return { promise, resolve, reject }
}

function setup(overrides = {}) {
  const timers = new Map()
  let nextTimer = 0
  const api = {
    getGitHubStatus: async () => ({ user: null }),
    startGitHubDevice: async () => device,
    pollGitHubDevice: async () => ({ status: 'connected', user }),
    cancelGitHubDevice: async () => {},
    disconnectGitHub: async () => {},
    gitHubErrorCode: utils.gitHubErrorCode,
    ...overrides,
  }
  const { useGitHubStore } = compile('../src/stores/github.ts', {
    vue: { ref, shallowRef, computed },
    pinia: { defineStore: (_, factory) => factory },
    '@/api/github': api,
  }, {
    setTimeout: (fn, delay) => { if (delay === 0) { queueMicrotask(fn); return 0 }; timers.set(++nextTimer, { fn, delay }); return nextTimer },
    clearTimeout: id => timers.delete(id),
  })
  return { store: useGitHubStore(), timers, api }
}

test('device authorization honors polling delay without browser persistence', async () => {
  const { store, timers } = setup()
  await store.initialize()
  await store.start()
  assert.equal(store.user.value, null)
  const timer = [...timers.values()][0]
  assert.equal(timer.delay, 5000)
  await timer.fn()
  await new Promise(setImmediate)
  assert.equal(store.user.value.login, 'octocat')
  assert.equal(store.device.value, null)
  assert.equal(store.busy.value, false)
})

test('closing a pending device-code request cleans up its late response', async () => {
  const pending = deferred()
  const removed = []
  const { store, timers } = setup({
    startGitHubDevice: () => pending.promise,
    cancelGitHubDevice: async id => { removed.push(id) },
  })
  const request = store.start()
  await store.close()
  pending.resolve(device)
  await request
  assert.deepEqual(removed, ['pending-flow'])
  assert.equal(store.device.value, null)
  assert.equal(timers.size, 0)
})

test('closing during token polling ignores a late connected response', async () => {
  const pending = deferred()
  const { store, timers } = setup({ pollGitHubDevice: () => pending.promise })
  await store.start()
  const timer = [...timers.values()][0]
  timer.fn()
  await store.close()
  pending.resolve({ status: 'connected', user })
  await Promise.resolve()
  await Promise.resolve()
  assert.equal(store.user.value, null)
  assert.equal(store.dialog.value, false)
  assert.equal(store.busy.value, false)
})

test('a stale initialization response cannot discard a new device flow', async () => {
  const pending = deferred()
  const { store } = setup({ getGitHubStatus: () => pending.promise })
  const request = store.initialize()
  await store.start()
  pending.resolve({ user: null })
  await request
  assert.equal(store.device.value.flow_id, 'pending-flow')
})

test('independent browser stores restore the same shared account without local storage', async () => {
  let connected = true
  const api = {
    getGitHubStatus: async (...args) => { assert.equal(args.length, 0); return { user: connected ? user : null } },
    disconnectGitHub: async (...args) => { assert.equal(args.length, 0); connected = false },
  }
  const first = setup(api).store
  const second = setup(api).store
  await first.initialize()
  await second.initialize()
  assert.equal(first.user.value.login, 'octocat')
  assert.equal(second.user.value.login, 'octocat')
  await first.disconnect()
  await second.initialize()
  assert.equal(second.user.value, null)
})

test('a stale connect action adopts the existing shared account without replacing it', async () => {
  const { store, timers } = setup({ startGitHubDevice: async () => ({ status: 'connected', user }) })
  await store.start()
  assert.equal(store.user.value.login, 'octocat')
  assert.equal(store.device.value, null)
  assert.equal(store.busy.value, false)
  assert.equal(timers.size, 0)
})

test('storage errors remain visible and saved credentials can be retried without a browser handle', async () => {
  const failure = { response: { data: { detail: { code: 'storage', message: 'disk unavailable' } } } }
  let available = false
  const { store } = setup({ getGitHubStatus: async () => { if (!available) throw failure; return { user } } })
  await store.initialize()
  assert.equal(store.user.value, null)
  assert.equal(store.error.value, failure)
  available = true
  await store.initialize()
  assert.equal(store.user.value.login, 'octocat')
})



test('revoked authorization clears the shared account and reports the error', async () => {
  const failure = { response: { data: { detail: { code: 'disconnected' } } } }
  const { store } = setup({ getGitHubStatus: async () => { throw failure } })
  store.user.value = user
  await store.initialize()
  assert.equal(store.user.value, null)
  assert.equal(store.error.value, failure)
})


test('credential reset clears damaged storage before starting device login', async () => {
  const calls = []
  const { store } = setup({
    resetGitHubCredentials: async () => { calls.push('reset') },
    startGitHubDevice: async () => { calls.push('start'); return device },
  })
  await store.resetCredentials()
  assert.deepEqual(calls, ['reset', 'start'])
  assert.equal(store.device.value.flow_id, device.flow_id)
  assert.equal(store.busy.value, true)
})

test('failed credential reset retains the error without starting login', async () => {
  let started = false
  const failure = new Error('storage unavailable')
  const { store } = setup({
    resetGitHubCredentials: async () => { throw failure },
    startGitHubDevice: async () => { started = true; return device },
  })
  await store.resetCredentials()
  assert.equal(store.error.value, failure)
  assert.equal(store.busy.value, false)
  assert.equal(started, false)
})
