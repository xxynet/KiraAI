import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import { runInNewContext } from 'node:vm'
import ts from 'typescript'
import { computed, ref } from 'vue'

const view = readFileSync(new URL('../src/views/ConfigView.vue', import.meta.url), 'utf8')
const helpers = view.slice(view.indexOf('const pendingProviders'), view.indexOf('// Undo/Redo', view.indexOf('const pendingProviders')))
const script = ts.transpileModule(helpers, { compilerOptions: { target: ts.ScriptTarget.ES2020 } }).outputText
const field = { key: 'models.default_llm', modelType: 'llm' }

function selection(reference) {
  const context = {
    ref, computed, t: key => key, providers: ref([]), providerModels: ref({}),
    getFieldValue: () => reference,
    setFieldValue: (_, value) => { reference = value },
    validateField: () => {},
  }
  runInNewContext(script, context)
  return context
}

test('missing provider and model recover without rewriting the stored reference', () => {
  const state = selection('p:m')
  assert.equal(state.providerMissing(field.key), true)
  assert.equal(state.modelMissing(field), false)
  state.providers.value = [{ id: 'p', name: 'Provider' }]
  state.providerModels.value.p = { tts: { m: {} } }
  assert.equal(state.providerMissing(field.key), false)
  assert.equal(state.modelMissing(field), true)
  state.providerModels.value.p.llm = { m: { model_name: 'Restored' } }
  assert.equal(state.modelMissing(field), false)
  assert.equal(state.getModelOptions(field.key, field.modelType)[1].label, 'Restored')
  assert.equal(state.getFieldValue(), 'p:m')
})

test('clearing or replacing a missing selection remains explicit', () => {
  const state = selection('missing:m')
  state.setModelProvider(field.key, '')
  assert.equal(state.getFieldValue(), null)
  assert.equal(state.providerMissing(field.key), false)
  state.providers.value = [{ id: 'p', name: 'Provider' }]
  state.setModelProvider(field.key, 'p')
  assert.equal(state.modelMissing(field), false)
  state.setModelId(field.key, 'new')
  assert.equal(state.getFieldValue(), 'p:new')
  state.setModelId(field.key, '')
  assert.equal(state.getFieldValue(), null)
})
