import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { runInNewContext } from 'node:vm'
import ts from 'typescript'

const view = readFileSync(new URL('../src/views/ProviderView.vue', import.meta.url), 'utf8')
const source = view.slice(view.indexOf('let selectProviderRequestId'), view.indexOf('// Add model'))
  + view.slice(view.indexOf('async function loadProviders()'), view.indexOf('async function toggleProviderStatus'))
  + view.slice(view.indexOf('function loadProviderSchema'), view.indexOf('async function saveProviderConfig'))
const { outputText } = ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2020 } })

function setup(getProviderSchema) {
  const providers = ['a', 'b', 'c'].map(id => ({
    id, type: id === 'c' ? 'other' : 'shared', name: id, config: { endpoint: id },
  }))
  const ctx = {
    providers: { value: providers }, selectedId: {}, providerSchema: {}, providerModels: {},
    providerName: {}, providerConfigValues: {}, activeModelGroups: {}, schemaLoading: {}, schemaError: {},
    deepClone: structuredClone, getProviderSchema, getModels: async id => ({ data: { id } }),
  }
  runInNewContext(outputText, ctx)
  return ctx
}

test('provider selection shares pending schemas, ignores stale results and isolates edits', async () => {
  const pending = Promise.withResolvers()
  const calls = []
  const ctx = setup(async type => {
    calls.push(type)
    if (type === 'shared') await pending.promise
    return { data: { type } }
  })
  const first = ctx.selectProvider('a')
  const second = ctx.selectProvider('b')
  await ctx.selectProvider('c')
  pending.resolve()
  await Promise.all([first, second])
  assert.equal(ctx.providerSchema.value.type, 'other')
  assert.equal(ctx.providerModels.value.id, 'c')

  const cached = ctx.selectProvider('a')
  assert.equal(ctx.schemaLoading.value, false)
  assert.equal(ctx.providerSchema.value.type, 'shared')
  await cached
  ctx.providerConfigValues.value.endpoint = 'edited'
  await ctx.selectProvider('a')
  assert.equal(ctx.providerConfigValues.value.endpoint, 'edited')
  await ctx.selectProvider('b')
  assert.equal(ctx.providerConfigValues.value.endpoint, 'b')
  assert.equal(ctx.providers.value[0].config.endpoint, 'a')
  assert.deepEqual(calls, ['shared', 'other'])
})

test('a failed schema request can be retried without resetting the edited name', async () => {
  let attempts = 0
  const ctx = setup(async () => {
    if (++attempts === 1) throw new Error('offline')
    return { data: { type: 'shared' } }
  })
  await ctx.selectProvider('a')
  assert.equal(ctx.schemaError.value, true)
  assert.equal(ctx.schemaLoading.value, false)
  ctx.providerName.value = 'new name'
  await ctx.selectProvider('a')
  assert.equal(ctx.schemaError.value, false)
  assert.equal(ctx.providerSchema.value.type, 'shared')
  assert.equal(ctx.providerName.value, 'new name')
})

test('failed refresh keeps the provider needed for mobile back navigation', async () => {
  const ctx = setup(async type => ({ data: { type } }))
  await ctx.selectProvider('a')
  const previous = ctx.providers.value
  const notices = []
  ctx.t = key => key
  ctx.notify = (...args) => notices.push(args)
  ctx.getProviders = async () => { throw new Error('offline') }

  await ctx.loadProviders()
  assert.equal(ctx.providers.value, previous)
  assert.equal(ctx.selectedId.value, 'a')
  assert.deepEqual(notices, [['provider.load_failed', 'error']])

  ctx.getProviders = async () => ({ data: [] })
  await ctx.loadProviders()
  assert.equal(ctx.selectedId.value, null)
  assert.equal(ctx.providers.value.length, 0)
})
