import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { runInNewContext } from 'node:vm'
import ts from 'typescript'

const view = readFileSync(new URL('../src/views/ProviderView.vue', import.meta.url), 'utf8')
const handlers = view.slice(view.indexOf('function openCreateDialog'), view.indexOf('async function handleCreate()'))
const names = readFileSync(new URL('../src/utils/availableName.ts', import.meta.url), 'utf8')
const { outputText } = ts.transpileModule(names + handlers, {
  compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS },
})

function openDialog() {
  const ctx = {
    exports: {}, createForm: {}, createSchema: {}, createDialogVisible: {}, createTypeChangeId: 0,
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
