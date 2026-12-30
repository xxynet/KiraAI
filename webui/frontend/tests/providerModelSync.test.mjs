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

test('manual add waits for exact lookup, ignores stale responses and preserves edits', async () => {
  const source = view.slice(view.indexOf('function openAddModelDialog'), view.indexOf('async function removeModel'))
  const requests = []
  const saved = []
  const ctx = {
    providerSchema: { value: {} }, selectedId: { value: 'abc' }, modelEditMode: {}, originalModelId: {},
    modelDialogVisible: {}, modelForm: {}, lookupStatus: {}, addingModel: {}, modelConfigFormRef: {},
    restoringModality: {}, metadataName: '', pendingLookup: undefined, providerModels: { value: {} }, deepClone: structuredClone,
    lookupModelMetadata: (...args) => new Promise((resolve, reject) => requests.push({ args, resolve, reject })),
    addModel: async (_, data) => saved.push(JSON.parse(JSON.stringify(data))),
    getModels: async () => ({ data: {} }), notify: (_, type) => assert.equal(type, 'success'), t: key => key,
  }
  runInNewContext(ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2020 } }).outputText, ctx)
  ctx.openAddModelDialog('llm')
  const form = ctx.modelForm.value
  form.model_name = 'old'
  const old = ctx.loadModelMetadata()
  form.model_name = ' new '
  ctx.loadModelMetadata()
  form.metadata.capabilities = { tool_call: false }
  form.metadata.pricing = { input: 0, cache_read: 0.025, cache_write: undefined }
  const save = ctx.handleAddModel()
  assert.equal(requests.length, 2)
  assert.deepEqual(requests[1].args, ['abc', 'llm', 'new'])
  assert.equal(saved.length, 0)
  requests[1].resolve({ data: {
    capabilities: { tool_call: true, reasoning: true, input_modalities: ['text'] }, limits: { context: 2048 },
    pricing: { input: 1, output: 2.5, cache_write: 3 },
  } })
  await save
  requests[0].resolve({ data: { limits: { context: 1 } } })
  await old
  assert.equal(form.metadata.limits.context, 2048)
  assert.deepEqual(saved, [{ model_type: 'llm', model_name: 'new', config: {},
    metadata: { capabilities: { tool_call: false, reasoning: true, input_modalities: ['text'] }, limits: { context: 2048 },
      pricing: { input: 0, output: 2.5, cache_read: 0.025 } } }])
  ctx.editModel('llm', 'id', saved[0])
  await ctx.loadModelMetadata()
  assert.equal(requests.length, 2)
  const caps = ctx.modelForm.value.metadata.capabilities
  caps.output_modalities = ['audio']
  const restore = ctx.restoreModality('input_modalities')
  assert.equal(ctx.restoringModality.value, 'input_modalities')
  await ctx.restoreModality('input_modalities')
  assert.equal(requests.length, 3)
  requests[2].resolve({ data: { capabilities: {
    input_modalities: ['text', 'image'], output_modalities: ['text'], tool_call: true,
  } } })
  await restore
  assert.equal(ctx.restoringModality.value, undefined)
  assert.deepEqual(caps.input_modalities, ['text', 'image'])
  assert.deepEqual(caps.output_modalities, ['audio'])
  assert.equal(caps.tool_call, false)
  assert.deepEqual(ctx.modelForm.value.metadata.pricing, saved[0].metadata.pricing)

  const notifications = []
  ctx.notify = (message, type) => notifications.push([message, type])
  const missing = ctx.restoreModality('output_modalities')
  requests[3].resolve({ data: {} })
  await missing
  const failed = ctx.restoreModality('output_modalities')
  requests[4].reject(new Error('offline'))
  await failed
  assert.deepEqual(notifications, [
    ['provider.settings.unavailable', 'warning'], ['provider.settings.restore_failed', 'error'],
  ])
  assert.deepEqual(caps.output_modalities, ['audio'])
  assert.equal(ctx.restoringModality.value, undefined)

  ctx.updateModel = async (_, type, id, payload) => saved.push(JSON.parse(JSON.stringify(payload)))
  for (const input of [-1, Infinity]) {
    ctx.modelForm.value.metadata.pricing = { input }
    await ctx.handleAddModel()
    assert.deepEqual(notifications.at(-1), ['provider.settings.pricing.invalid', 'error'])
    assert.equal(saved.length, 1)
  }
  ctx.modelForm.value.metadata.pricing = { input: undefined, input_audio: -1 }
  await ctx.handleAddModel()
  assert.equal(saved.length, 2)
  assert.equal(saved[1].metadata.pricing, undefined)

  ctx.editModel('llm', 'id', saved[1])
  ctx.modelForm.value.metadata.pricing = { input_audio: 1, output_audio: 0 }
  await ctx.handleAddModel()
  assert.deepEqual(saved[2].metadata.pricing, { output_audio: 0 })
})
