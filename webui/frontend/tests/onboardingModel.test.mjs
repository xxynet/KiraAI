import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import { runInNewContext } from 'node:vm'
import { compileScript, parse } from '@vue/compiler-sfc'
import ts from 'typescript'
import * as Vue from 'vue'
import { renderToString } from 'vue/server-renderer'

const source = readFileSync(new URL('../src/components/OnboardingModel.vue', import.meta.url), 'utf8')
const script = compileScript(parse(source).descriptor, { id: 'onboarding-model' })
const { outputText } = ts.transpileModule(script.content, {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
})

async function setup(overrides = {}) {
  const events = []
  const calls = []
  const api = {
    getProviders: async () => ({ data: [] }),
    getConfiguration: async () => ({ data: { configuration: { models: { default_tts: 'voice:t' } } } }),
    fetchRemoteModels: async () => ({ data: { models: [{ id: 'chat-model' }] } }),
    addModel: async (id, model) => {
      calls.push(['add', id, model.model_name])
      return { data: { model_id: 'internal' } }
    },
    healthCheck: async (...args) => {
      calls.push(['test', ...args])
      return { data: { success: true, latency: 42 } }
    },
    saveConfiguration: async payload => calls.push(['save', { ...payload.models }]),
    ...overrides,
  }
  const exports = {}
  runInNewContext(outputText, {
    exports,
    Error,
    require(id) {
      if (id === 'vue') return { ...Vue, onMounted() {} }
      if (id === 'vue-i18n') return { useI18n: () => ({ t: key => key }) }
      if (id === 'axios') return { default: { isAxiosError: () => false } }
      if (id.startsWith('@/api/')) return api
      return {}
    },
  })
  const state = exports.default.setup({}, { expose() {}, emit: event => events.push(event) })
  await state.initialize()
  if (!overrides.getProviders) {
    state.onCreated({ id: 'p', status: 'active', supported_model_types: ['llm'], model_config: {} })
    assert.equal(state.providerId.value, 'p')
  }
  return { state, calls, events }
}

test('remote fetch and manual input are enabled when idle and locked during a request', async () => {
  let finish
  const { state } = await setup({ fetchRemoteModels: () => new Promise(resolve => { finish = resolve }) })
  const render = Vue.compile(parse(source).descriptor.template.content)
  async function checkControls(disabled) {
    const app = Vue.createSSRApp({ render, setup: () => ({ ...state }) })
    app.component('UiButton', (attrs, { slots }) => Vue.h('button', attrs, slots.default()))
    app.component('UiInput', attrs => Vue.h('input', attrs))
    for (const name of ['CustomSelect', 'ProviderCreateModal', 'IconSpinner', 'ProviderOAuthLogin', 'ConfigForm']) {
      app.component(name, () => null)
    }
    const html = await renderToString(app)
    const button = html.match(/<button[^>]*>provider\.fetch_remote_models<\/button>/)[0]
    const input = html.match(/<input[^>]*aria-labelledby="setup-model"[^>]*>/)[0]
    for (const control of [button, input]) assert.equal(control.includes(' disabled'), disabled)
  }
  await checkControls(false)
  const request = state.fetchModels()
  await checkControls(true)
  finish({ data: { models: [] } })
  await request
  await checkControls(false)
})

test('Next continues without writing defaults when the model or provider is missing', async () => {
  const { state, calls, events } = await setup()
  state.manual.value = '  '
  await state.saveDefault()
  state.selectProvider('')
  await state.saveDefault()
  assert.deepEqual(events, ['next', 'next'])
  assert.deepEqual(calls, [])
})

test('testing a remote model registers it once and only Next changes the chat default', async () => {
  const { state, calls, events } = await setup()
  await state.fetchModels()
  await state.testConnection()
  assert.equal(state.success.value, 'provider.health_check_success')
  assert.deepEqual(calls, [['add', 'p', 'chat-model'], ['test', 'p', 'llm', 'internal']])
  await state.saveDefault()
  assert.equal(calls.length, 3)
  assert.deepEqual(calls[2], ['save', { default_tts: 'voice:t', default_llm: 'p:internal' }])
  assert.deepEqual(events, ['next'])
})

test('manual selection invalidates the test result and failed saves stay on this step', async () => {
  const { state, events } = await setup({ saveConfiguration: async () => { throw new Error('write failed') } })
  state.manual.value = 'local'
  await state.testConnection()
  assert.ok(state.success.value)
  state.choice.value = ''
  state.manual.value = 'second'
  await Vue.nextTick()
  assert.equal(state.success.value, '')
  await state.saveDefault()
  assert.equal(state.error.value, 'write failed')
  assert.deepEqual(events, [])
})

test('unavailable defaults survive Next until a replacement model is chosen, even if requests fail', async () => {
  for (const default_llm of ['offline:old', 'p:missing']) {
    const { state, calls, events } = await setup({
      getProviders: async () => ({ data: [
        { id: 'offline', status: 'inactive', supported_model_types: ['llm'], model_config: {} },
        { id: 'p', status: 'active', supported_model_types: ['llm'], model_config: { llm: { new: { model_name: 'other' } } } },
      ] }),
      getConfiguration: async () => ({ data: { configuration: { models: { default_llm } } } }),
      fetchRemoteModels: async () => { throw new Error('offline') },
      healthCheck: async () => ({ data: { success: false, error: 'timeout' } }),
    })
    await state.saveDefault()
    assert.deepEqual(calls, [])
    state.selectProvider('p')
    await state.fetchModels()
    assert.equal(state.error.value, 'offline')
    assert.equal(state.modelName.value, '')
    state.choice.value = 'other'
    await state.testConnection()
    assert.equal(state.error.value, 'timeout')
    await state.saveDefault()
    assert.deepEqual(calls, [['save', { default_llm: 'p:new' }]])
    assert.deepEqual(events, ['next', 'next'])
  }
})

test('a missing remote choice stays editable and can be saved after an empty refresh', async () => {
  const results = [[{ id: 'first' }], []]
  const { state, calls } = await setup({ fetchRemoteModels: async () => ({ data: { models: results.shift() } }) })
  await state.fetchModels()
  await state.fetchModels()
  assert.equal(state.error.value, 'onboarding.no_remote')
  assert.equal(state.choice.value, '')
  assert.equal(state.manual.value, 'first')
  state.manual.value = 'custom'
  await state.saveDefault()
  assert.deepEqual(calls[0], ['add', 'p', 'custom'])
  assert.equal(calls[1][0], 'save')
})
