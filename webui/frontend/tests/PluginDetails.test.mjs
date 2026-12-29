import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import { runInNewContext } from 'node:vm'
import { ref } from 'vue'
import ts from 'typescript'

const source = readFileSync(new URL('../src/views/PluginView.vue', import.meta.url), 'utf8')
const loaders = source.slice(source.indexOf('function openPluginDetails('), source.indexOf('function onPluginDetailsTabKeydown('))

function setup() {
  const reads = []
  const state = {
    pluginDetailsRequest: 0,
    selectedPlugin: ref(null), selectedInstalledPlugin: ref({ id: 'one' }),
    pluginDetailsVisible: ref(false), pluginDetailsOpening: ref(false),
    requestedPluginTab: ref(''), pluginIconFailed: ref(false),
    pluginReadme: ref(null), pluginReadmeRef: ref('HEAD'),
    pluginComponents: ref(null), pluginComponentsLoading: ref(false), pluginComponentsError: ref(false),
    getPluginReadme: () => new Promise(resolve => reads.push(readme => resolve({ data: { readme } }))),
    getPluginComponents: async () => ({ data: [] }),
  }
  runInNewContext(ts.transpile(loaders, { target: ts.ScriptTarget.ES2022 }), state)
  return { state, reads }
}

test('only opening plugin details replaces the panels with a skeleton', async () => {
  const { state, reads } = setup()
  state.openPluginDetails({ id: 'one' }, 'comments')
  assert.equal(state.pluginDetailsOpening.value, true)
  reads.shift()('original')
  await new Promise(resolve => setImmediate(resolve))
  assert.equal(state.pluginDetailsOpening.value, false)

  const refresh = state.loadPluginDetailsContent()
  assert.equal(state.pluginDetailsOpening.value, false)
  assert.equal(state.requestedPluginTab.value, 'comments')
  assert.equal(state.pluginReadme.value, 'original')
  assert.equal(state.pluginComponentsLoading.value, false)
  reads.shift()('updated')
  await refresh
  assert.equal(state.pluginReadme.value, 'updated')

  const stale = state.loadPluginDetailsContent()
  state.selectedInstalledPlugin.value = { id: 'two' }
  state.openPluginDetails({ id: 'two' })
  reads.shift()('stale')
  await stale
  assert.equal(state.pluginDetailsOpening.value, true)
  assert.equal(state.pluginReadme.value, null)
  reads.shift()(null)
  await new Promise(resolve => setImmediate(resolve))
  assert.equal(state.pluginDetailsOpening.value, false)
})

test('only a failed current refresh clears the previous README', async () => {
  const { state, reads } = setup()
  state.openPluginDetails({ id: 'one' })
  reads.shift()('original')
  await new Promise(resolve => setImmediate(resolve))

  let rejectStale
  state.getPluginReadme = () => new Promise((_, reject) => { rejectStale = reject })
  const stale = state.loadPluginDetailsContent()
  state.selectedInstalledPlugin.value = { id: 'two' }
  state.getPluginReadme = async () => ({ data: { readme: 'new plugin' } })
  state.openPluginDetails({ id: 'two' })
  await new Promise(resolve => setImmediate(resolve))
  rejectStale(new Error('stale request'))
  await stale
  assert.equal(state.pluginReadme.value, 'new plugin')

  state.getPluginReadme = async () => { throw new Error('refresh failed') }
  const refresh = state.loadPluginDetailsContent()
  assert.equal(state.pluginReadme.value, 'new plugin')
  assert.equal(state.pluginDetailsOpening.value, false)
  await refresh
  assert.equal(state.pluginReadme.value, null)
})
