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
const repo = 'https://github.com/owner/plugin'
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
    getGitHubStars: async repos => ({ results: Object.fromEntries(repos.map(repo => [repo, { starred: false }])) }),
    setGitHubStar: async (_, starred) => ({ starred }),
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

test('GitHub repository normalization accepts clone URLs and rejects other destinations', () => {
  assert.equal(utils.gitHubRepository('https://github.com/Owner/Plugin.git/tree/main'), repo)
  for (const invalid of [null, '', 'file:///owner/repo', 'https://evil.test/github.com/owner/repo', 'https://user@github.com/owner/repo', 'https://github.com:123/owner/repo', 'https://github.com/owner/repo%2Fsecret', 'https://github.com/owner/.git']) {
    assert.equal(utils.gitHubRepository(invalid), null)
  }
})

test('unauthenticated Star opens the account dialog without changing GitHub', async () => {
  let writes = 0
  const { store } = setup({ setGitHubStar: async () => { writes++ } })
  await store.toggleStar(repo)
  assert.equal(store.dialog.value, true)
  assert.equal(writes, 0)
})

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

test('duplicate cards share Star loading and repeated clicks produce one mutation', async () => {
  const pendingRead = deferred()
  const pendingWrite = deferred()
  let reads = 0, writes = 0
  const { store } = setup({
    getGitHubStars: () => { reads++; return pendingRead.promise },
    setGitHubStar: () => { writes++; return pendingWrite.promise },
  })
  store.user.value = user
  const load = store.loadStar(repo)
  await store.loadStar(repo)
  assert.equal(reads, 1)
  pendingRead.resolve({ results: { [repo]: { starred: false } } })
  await load
  const toggle = store.toggleStar(repo)
  await store.toggleStar(repo)
  assert.equal(writes, 1)
  pendingWrite.resolve({ starred: true })
  await toggle
  assert.equal(store.starState(repo).starred, true)
})

test('failed Star leaves the state unchanged and retry checks GitHub before another write', async () => {
  const failure = { response: { data: { detail: { code: 'network', message: 'timed out' } } } }
  let writes = 0
  const { store } = setup({ setGitHubStar: async () => { writes++; throw failure } })
  store.user.value = user
  await store.loadStar(repo)
  assert.deepEqual(await store.toggleStar(repo), failure)
  assert.equal(store.starState(repo).starred, false)
  assert.equal(store.starState(repo).known, false)
  await store.toggleStar(repo)
  assert.equal(writes, 1)
  assert.equal(store.starState(repo).known, true)
})

test('revoked authorization clears account state and returns the error for notification', async () => {
  const failure = { response: { data: { detail: { code: 'disconnected' } } } }
  const { store } = setup({ setGitHubStar: async () => { throw failure } })
  store.user.value = user
  await store.loadStar(repo)
  assert.deepEqual(await store.toggleStar(repo), failure)
  assert.equal(store.user.value, null)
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


test('cards mounted together use one batch and known repositories are skipped', async () => {
  const calls = []
  const { store } = setup({ getGitHubStars: async repos => {
    calls.push([...repos])
    return { results: Object.fromEntries(repos.map(repo => [repo, { starred: true }])) }
  } })
  store.user.value = user
  const other = 'https://github.com/owner/other'
  await Promise.all([store.loadStar(repo), store.loadStar(other), store.loadStar(repo)])
  assert.deepEqual(calls, [[repo, other]])
  assert.equal(store.starState(repo).starred, true)
  assert.equal(store.starState(other).starred, true)
  await store.loadStar(repo)
  assert.equal(calls.length, 1)
})

test('more than fifty cards are split into bounded batches', async () => {
  const sizes = []
  const { store } = setup({ getGitHubStars: async repos => {
    sizes.push(repos.length)
    return { results: Object.fromEntries(repos.map(repo => [repo, { starred: false }])) }
  } })
  store.user.value = user
  await Promise.all(Array.from({ length: 105 }, (_, i) => store.loadStar(`${repo}${i}`)))
  assert.deepEqual(sizes, [50, 50, 5])
})

test('partial failures remain unknown and retry only requests the failed repository', async () => {
  const calls = []
  const other = 'https://github.com/owner/missing'
  const { store } = setup({ getGitHubStars: async repos => {
    calls.push([...repos])
    return { results: { [repo]: { starred: true }, [other]: { error: { code: 'api', message: 'Missing repository' } } } }
  } })
  store.user.value = user
  await Promise.all([store.loadStar(repo), store.loadStar(other)])
  assert.equal(store.starState(repo).known, true)
  assert.equal(store.starState(other).known, false)
  assert.equal(store.starState(other).loading, false)
  assert.equal(utils.gitHubErrorCode(store.starState(other).error), 'api')
  await store.loadStar(other)
  assert.deepEqual(calls, [[repo, other], [other]])
})

test('late batch response cannot restore disconnected account star states', async () => {
  const pending = deferred()
  const { store } = setup({ getGitHubStars: () => pending.promise })
  store.user.value = user
  const load = store.loadStar(repo)
  await Promise.resolve()
  await store.disconnect()
  pending.resolve({ results: { [repo]: { starred: true } } })
  await load
  assert.equal(store.user.value, null)
  assert.equal(Object.keys(store.stars.value).length, 0)
})

test('batch network failure releases every card for retry', async () => {
  const failure = { response: { data: { detail: { code: 'network' } } } }
  const { store } = setup({ getGitHubStars: async () => { throw failure } })
  store.user.value = user
  await Promise.all([store.loadStar(repo), store.loadStar(`${repo}2`)])
  for (const state of Object.values(store.stars.value)) {
    assert.equal(state.loading, false)
    assert.equal(state.known, false)
    assert.deepEqual(state.error, failure)
  }
})


test('remounted cards refresh expired frontend status', async () => {
  let reads = 0
  const { store } = setup({ getGitHubStars: async repos => {
    reads++
    return { results: Object.fromEntries(repos.map(repo => [repo, { starred: reads > 1 }])) }
  } })
  store.user.value = user
  await store.loadStar(repo)
  store.starState(repo).checkedAt = 0
  await store.loadStar(repo)
  assert.equal(reads, 2)
  assert.equal(store.starState(repo).starred, true)
})
