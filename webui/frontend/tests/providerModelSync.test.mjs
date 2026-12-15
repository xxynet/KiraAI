import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { runInNewContext } from 'node:vm'
import ts from 'typescript'

const view = readFileSync(new URL('../src/views/ProviderView.vue', import.meta.url), 'utf8')
const handlers = view.slice(view.indexOf('async function openFetchRemoteModels'), view.indexOf('onMounted(() =>'))
const { outputText } = ts.transpileModule(handlers, { compilerOptions: { target: ts.ScriptTarget.ES2020 } })

test('model picker submits metadata only for new selections and reloads saved models', async () => {
  const metadata = {
    capabilities: { tool_call: false, input_modalities: ['image'] },
    limits: { context: 8192, output: 512 },
    reasoning_options: { efforts: ['high'] },
  }
  const model = { id: 'new', name: 'New', description: 'Demo', metadata }
  const saved = { llm: { abc: { model_name: 'new', metadata } } }
  let request
  const ctx = {
    selectedId: { value: 'provider' },
    providerModels: { value: { llm: { a: { model_name: 'keep' }, b: { model_name: 'remove' } } } },
    remoteModels: {}, remoteModelExistingIds: {}, remoteModelType: {}, remoteModelSearch: {},
    remoteModelDialogVisible: {}, remoteModelsLoading: {},
    fetchRemoteModels: async () => ({ data: { models: [model, { id: 'keep' }, { id: 'remove' }, { id: 'skip' }] } }),
    syncModels: async (...args) => {
      request = JSON.parse(JSON.stringify(args))
      return { data: { added: 1, removed: 1, errors: [] } }
    },
    getModels: async () => ({ data: saved }),
    t: key => key,
    notify: (_, type) => assert.equal(type, 'success'),
  }
  runInNewContext(outputText, ctx)
  await ctx.openFetchRemoteModels('llm')
  ctx.remoteModels.value[0].selected = true
  ctx.remoteModels.value[2].selected = false
  await ctx.handleSyncRemoteModels()
  assert.deepEqual(request, ['provider', 'llm', { add_models: [model], delete_ids: ['remove'] }])
  assert.equal(ctx.providerModels.value, saved)
})
