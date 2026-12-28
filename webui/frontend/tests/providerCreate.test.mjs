import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { runInNewContext } from 'node:vm'
import ts from 'typescript'

const view = readFileSync(new URL('../src/components/ProviderCreateModal.vue', import.meta.url), 'utf8')
const handlers = view.slice(view.indexOf('function openCreateDialog'), view.indexOf('async function handleCreate()'))
const names = readFileSync(new URL('../src/utils/availableName.ts', import.meta.url), 'utf8')
const { outputText } = ts.transpileModule(names + handlers, {
  compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS },
})

function openDialog() {
  const ctx = {
    exports: {}, pendingCreateType: {}, providerSearch: {}, createForm: {}, createSchema: {}, createDialogVisible: {}, createTypeChangeId: 0,
    providerTypes: { value: [{ id: 'a', display_name: 'Alpha' }, { id: 'b', display_name: 'Beta' }] },
    providers: { value: [{ name: 'Alpha' }] },
    localize: (item, key, fallback) => item?.[key] || fallback,
    getProviderSchema: async type => ({ data: type }),
  }
  runInNewContext(outputText, ctx)
  ctx.openCreateDialog()
  return ctx
}

test('manual provider name survives initial selection, switching and clearing the type', async () => {
  const ctx = openDialog()
  ctx.onCreateNameInput('Custom')
  await ctx.onCreateTypeChange('a')
  assert.equal(ctx.createForm.value.name, 'Custom')
  ctx.createForm.value.config.key = 'old'
  await ctx.onCreateTypeChange('b')
  assert.equal(ctx.createForm.value.name, 'Custom')
  assert.equal(ctx.createForm.value.config.key, undefined)
  assert.equal(ctx.createSchema.value, 'b')
  await ctx.onCreateTypeChange('')
  assert.equal(ctx.createForm.value.name, 'Custom')
})

test('automatic names follow type until edited and resume after clearing or reopening', async () => {
  const ctx = openDialog()
  await ctx.onCreateTypeChange('a')
  assert.equal(ctx.createForm.value.name, 'Alpha-2')
  await ctx.onCreateTypeChange('b')
  assert.equal(ctx.createForm.value.name, 'Beta')
  ctx.onCreateNameInput('Custom')
  await ctx.onCreateTypeChange('a')
  assert.equal(ctx.createForm.value.name, 'Custom')
  ctx.onCreateNameInput('')
  await ctx.onCreateTypeChange('b')
  assert.equal(ctx.createForm.value.name, 'Beta')
  ctx.onCreateNameInput('Custom')
  ctx.openCreateDialog()
  await ctx.onCreateTypeChange('a')
  assert.equal(ctx.createForm.value.name, 'Alpha-2')
})

test('card search matches names, descriptions and IDs across languages', () => {
  const picker = readFileSync(new URL('../src/components/common/TypeCardPicker.vue', import.meta.url), 'utf8')
  const source = picker.slice(picker.indexOf('function matchesType'), picker.indexOf('</script>'))
  const ctx = {}
  runInNewContext(ts.transpile(source, { target: ts.ScriptTarget.ES2020 }), ctx)
  const type = {
    id: 'cloud_cn', display_name: 'CloudAI', description: 'Text generation',
    locales: { zh: { display_name: '云服务', description: '生成文本' } },
  }
  for (const query of ['_cn', 'cloudai', 'generation', '云服务', '生成']) {
    assert.equal(ctx.matchesType(type, query), true)
  }
  assert.equal(ctx.matchesType(type, 'other'), false)
})

test('returning to cards keeps the search and ignores a late schema response', async () => {
  const ctx = openDialog()
  ctx.providerSearch.value = 'alpha'
  const pending = ctx.onCreateTypeChange('a')
  await ctx.onCreateTypeChange('')
  await pending
  assert.equal(ctx.createSchema.value, null)
  assert.equal(ctx.providerSearch.value, 'alpha')
  ctx.openCreateDialog()
  assert.equal(ctx.providerSearch.value, '')
})

test('cards stay visible until the schema arrives and repeated clicks are ignored', async () => {
  const ctx = openDialog()
  let requests = 0
  ctx.getProviderSchema = async type => {
    requests++
    return { data: type }
  }
  const pending = ctx.onCreateTypeChange('a')
  assert.equal(ctx.pendingCreateType.value, 'a')
  assert.equal(ctx.createForm.value.type, '')
  assert.equal(ctx.createSchema.value, null)
  await ctx.onCreateTypeChange('a')
  await pending
  assert.equal(requests, 1)
  assert.equal(ctx.pendingCreateType.value, '')
  assert.equal(ctx.createForm.value.type, 'a')
  assert.equal(ctx.createSchema.value, 'a')
})

test('failed schema keeps the search and allows retry', async () => {
  const ctx = openDialog()
  ctx.providerSearch.value = 'alpha'
  const errors = []
  ctx.t = key => key
  ctx.notify = message => errors.push(message)
  const load = ctx.getProviderSchema
  ctx.getProviderSchema = async () => { throw new Error('offline') }
  await ctx.onCreateTypeChange('a')
  assert.deepEqual(errors, ['provider.schema_error'])
  assert.equal(ctx.pendingCreateType.value, '')
  assert.equal(ctx.createForm.value.type, '')
  assert.equal(ctx.providerSearch.value, 'alpha')
  ctx.getProviderSchema = load
  await ctx.onCreateTypeChange('a')
  assert.equal(ctx.createForm.value.type, 'a')
})

test('only the latest selection can open the form', async () => {
  const ctx = openDialog()
  let resolveFirst
  const first = new Promise(resolve => { resolveFirst = resolve })
  ctx.getProviderSchema = type => type === 'a' ? first : Promise.resolve({ data: type })
  const pending = ctx.onCreateTypeChange('a')
  await ctx.onCreateTypeChange('b')
  resolveFirst({ data: 'a' })
  await pending
  assert.equal(ctx.createForm.value.type, 'b')
  assert.equal(ctx.createSchema.value, 'b')
})
