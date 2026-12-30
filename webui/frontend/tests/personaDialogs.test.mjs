import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { runInNewContext } from 'node:vm'
import { compileScript, parse } from '@vue/compiler-sfc'
import * as Vue from 'vue'
import ts from 'typescript'

const source = readFileSync(new URL('../src/components/PersonaDialogs.vue', import.meta.url), 'utf8')
const script = compileScript(parse(source).descriptor, { id: 'persona-dialogs' })
const code = ts.transpile(script.content, { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 })

function setup(api) {
  const events = []
  const exports = {}
  runInNewContext(code, {
    exports,
    require(id) {
      if (id === 'vue') return { ...Vue, onMounted() {}, onUnmounted() {} }
      if (id === 'vue-i18n') return { useI18n: () => ({ t: key => key }) }
      if (id === '@/api/persona') return api
      if (id === '@/composables/useNotification') return { notify() {} }
      return {}
    },
  })
  const state = exports.default.setup({}, { expose() {}, emit: event => events.push(event) })
  state.openCreateDialog()
  assert.equal(state.createModeVisible.value, true)
  return { state, events }
}

test('manual creation requests a list refresh only after a successful save', async () => {
  const names = []
  const { state, events } = setup({
    createPersona: async payload => {
      names.push(payload.name)
      return { data: { id: 'new' } }
    },
  })
  state.openManualCreateDialog()
  assert.equal(state.createModeVisible.value, false)
  await state.handleSave()
  assert.deepEqual(events, [])
  state.form.value.name = ' Example '
  await state.handleSave()
  assert.deepEqual(names, ['Example'])
  assert.deepEqual(events, ['saved'])
  assert.equal(state.dialogVisible.value, false)
})

test('AI proposals open for editing before any save', async () => {
  const { state, events } = setup({
    streamPersonaGenerator: async (_, receive) => receive({
      type: 'proposal', name: 'Example', format: 'text', content: 'Draft', chat_rules: '',
    }),
  })
  await state.openGeneratorDialog()
  assert.equal(state.generatorVisible.value, false)
  assert.equal(state.dialogVisible.value, true)
  assert.equal(state.form.value.content, 'Draft')
  assert.deepEqual(events, [])
})

test('switching the active persona requires confirmation and requests a refresh', async () => {
  const switched = []
  const { state, events } = setup({ setActivePersona: async id => switched.push(id) })
  await state.handleSetActive('example')
  assert.deepEqual(switched, [])
  await state.onConfirmSwitch()
  assert.deepEqual(switched, ['example'])
  assert.deepEqual(events, ['saved'])
})
