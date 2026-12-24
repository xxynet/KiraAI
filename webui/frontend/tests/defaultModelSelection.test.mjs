import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import { runInNewContext } from 'node:vm'
import ts from 'typescript'

const view = readFileSync(new URL('../src/views/ConfigView.vue', import.meta.url), 'utf8')
const helpers = view.slice(view.indexOf('function getModelOptions'), view.indexOf('// Undo/Redo', view.indexOf('function getModelOptions')))
const picker = readFileSync(new URL('../src/components/common/pickerOptions.ts', import.meta.url), 'utf8')
const script = ts.transpileModule(picker + '\n' + helpers, {
  compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS },
}).outputText
const field = { key: 'models.default_llm', modelType: 'llm' }

function selection(reference) {
  const context = {
    exports: {}, t: key => key, providers: { value: [] }, providerModels: { value: {} },
    getFieldValue: () => reference,
  }
  runInNewContext(script, context)
  return context
}

test('missing provider and model recover without rewriting the stored reference', () => {
  const state = selection('p:m')
  assert.equal(state.getModelOptions(field)[1].label, 'configuration.provider_missing')
  state.providers.value = [{ id: 'p', name: 'Provider' }]
  state.providerModels.value.p = { tts: { m: {} } }
  assert.equal(state.getModelOptions(field)[1].label, 'Provider · configuration.model_missing')
  state.providerModels.value.p.llm = { m: { model_name: 'Restored' } }
  const options = state.getModelOptions(field)
  assert.equal(options.length, 2)
  assert.equal(options[1].label, 'Restored')
  assert.equal(state.getFieldValue(), 'p:m')
})

test('model choices include an explicit clear option and complete references across providers', () => {
  const state = selection(null)
  state.providers.value = [{ id: 'a', name: 'Cloud' }, { id: 'b', name: 'Cloud' }]
  state.providerModels.value = {
    a: { llm: { 'm:1': { model_name: 'Fast' } }, tts: { other: {} } },
    b: { llm: ['m:1'] },
  }
  const options = state.getModelOptions(field)
  assert.deepEqual(Array.from(options, option => option.value), ['', 'a:m:1', 'b:m:1'])
  const groups = state.filterPickerOptions(options, ' cloud  M:1 ')
  assert.deepEqual([...groups.keys()], ['a', 'b'])
  assert.equal(state.filterPickerOptions(options, 'FAST').get('a')[0].value, 'a:m:1')
  assert.equal(state.filterPickerOptions(options, 'other').size, 0)
})

test('session search combines adapter, title and ID and groups disjoint rows', () => {
  const { filterPickerOptions } = selection(null)
  const options = [
    { group: 'QQ', value: '123', label: '测试群' },
    { group: 'Discord', value: '321', label: '测试群' },
    { group: 'QQ', value: '456', label: 'Friends' },
  ]
  assert.equal(filterPickerOptions(options, '').get('QQ').length, 2)
  assert.deepEqual(filterPickerOptions(options, 'qq 测试 23').get('QQ')[0], options[0])
  assert.equal(filterPickerOptions(options, 'discord 456').size, 0)
})
