import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import { runInNewContext } from 'node:vm'
import { parse, compileScript } from '@vue/compiler-sfc'
import * as Vue from 'vue'
import ts from 'typescript'

const source = readFileSync(new URL('../src/components/agentchat/AgentChatPanel.vue', import.meta.url), 'utf8')
const compiled = ts.transpileModule(compileScript(parse(source).descriptor, { id: 'agent-panel' }).content, {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
}).outputText

function setup(presets = []) {
  const exports = {}, added = [], sent = []
  const store = Vue.reactive({ active: { id: 'child', draft: '', attachments: [], messages: [] }, connected: true,
    addAttachments: (files, kind) => added.push([files, kind]), sendMessage: () => sent.push(true),
  })
  runInNewContext(compiled, {
    exports,
    require(id) {
      if (id === 'vue') return { ...Vue, onMounted() {}, watch() {} }
      if (id === 'vue-i18n') return { useI18n: () => ({ t: key => key }) }
      if (id === '@/stores/agentChat') return { useAgentChatStore: () => store }
      if (id.endsWith('.vue') || id === '@element-plus/icons-vue' || id === '@/components/icons' || id === '@/utils/markdownMath') return {}
      throw new Error(`Unexpected dependency: ${id}`)
    },
  })
  const state = exports.default.setup({ presets, loadingPresets: false, presetError: false }, { expose() {}, emit() {} })
  return { state, store, added, sent }
}

test('context usage is attached to the composer and distinguishes missing data from zero', () => {
  const { state, store } = setup()
  assert.equal(state.contextPercent.value, null)
  store.active.contextUsage = { used: 0, limit: 4000 }
  assert.equal(state.contextPercent.value, 0)
  store.active.contextUsage = { used: 1000, limit: 4000 }
  assert.equal(state.contextPercent.value, 25)
  store.active.contextUsage = { used: 1000, limit: null }
  assert.equal(state.contextPercent.value, null)
  const form = source.slice(source.indexOf('<form'), source.indexOf('</form>'))
  assert.match(form, /id="agent-details"[^]*<\/section>\s*<div class="ui-textarea composer-input/)
})

test('agent settings show a model name or a localized fallback without exposing the model ID', () => {
  const { state, store } = setup([
    { id: 'resolved', model: 'provider:stable-id', model_name: 'gpt-test' },
    { id: 'missing', model: 'provider:removed-id', model_name: null },
    { id: 'default', model: null, model_name: null },
  ])
  store.active.presetId = 'resolved'
  assert.equal(state.presetModelLabel.value, 'gpt-test')
  store.active.presetId = 'missing'
  assert.equal(state.presetModelLabel.value, 'agent_chat.unavailable_model')
  store.active.presetId = 'default'
  assert.equal(state.presetModelLabel.value, 'agent_chat.default_model')
  store.active.presetId = 'removed-preset'
  assert.equal(state.presetModelLabel.value, 'agent_chat.unavailable_model')
})

test('thinking indicator follows the current turn until the agent produces visible output', () => {
  const { state, store } = setup()
  const user = { role: 'user', text: 'New question' }
  const reply = { role: 'assistant', text: 'Earlier reply' }
  store.active.status = 'queued'
  assert.equal(state.showThinking.value, false)
  store.active.messages = [reply, user]
  assert.equal(state.showThinking.value, true)
  store.active.status = 'running'
  for (const output of [reply, { reasoning: 'Reasoning' }, { tools: [{}] }]) {
    store.active.messages = [reply, user, { role: 'assistant', text: ' ' }]
    assert.equal(state.showThinking.value, true)
    Object.assign(store.active.messages.at(-1), output)
    assert.equal(state.showThinking.value, false)
  }
  store.active.messages.push(user)
  assert.equal(state.showThinking.value, true)
  for (const status of ['stopping', 'stopped', 'done', 'error']) {
    store.active.status = status
    assert.equal(state.showThinking.value, false)
  }
})

test('streaming reasoning uses the thinking label until the agent replies or calls a tool', () => {
  const { state, store } = setup()
  const reasoning = { role: 'assistant', status: 'streaming', text: '', reasoning: 'Looking at the request' }
  store.active.status = 'running'
  store.active.messages = [{ role: 'user', text: 'Question' }, reasoning]
  assert.equal(state.showThinking.value, false)
  assert.equal(state.isThinkingBeforeOutput(reasoning), true)
  assert.equal(state.isThinkingBeforeOutput({ ...reasoning, text: 'Answer' }), false)
  assert.equal(state.isThinkingBeforeOutput({ ...reasoning, tools: [{}] }), false)
  assert.equal(state.isThinkingBeforeOutput({ ...reasoning, status: 'complete' }), false)
  store.active.status = 'stopping'
  assert.equal(state.isThinkingBeforeOutput(reasoning), false)
})

test('the reasoning pane follows new text until the reader scrolls up', () => {
  const { state } = setup()
  const panel = {
    scrollHeight: 800,
    clientHeight: 200,
    position: 0,
    get scrollTop() { return this.position },
    set scrollTop(value) { this.position = Math.min(value, this.scrollHeight - this.clientHeight) },
  }
  state.vFollowReasoning.mounted(panel, { value: true })
  assert.equal(panel.scrollTop, 600)

  panel.scrollTop = 300
  state.onReasoningScroll({ currentTarget: panel })
  panel.scrollHeight = 900
  state.vFollowReasoning.updated(panel, { value: true })
  assert.equal(panel.scrollTop, 300)

  panel.scrollTop = 700
  state.onReasoningScroll({ currentTarget: panel })
  panel.scrollHeight = 1000
  state.vFollowReasoning.updated(panel, { value: true })
  assert.equal(panel.scrollTop, 800)

  panel.scrollHeight = 1100
  state.vFollowReasoning.updated(panel, { value: false })
  assert.equal(panel.scrollTop, 800)
})

test('attachment selection validates total count, size and image kind before adding files', () => {
  const { state, store, added } = setup()
  state.appendAttachments([{ name: 'notes.txt', size: 1, type: 'text/plain' }], 'image')
  assert.equal(state.attachmentError.value, 'webchat.error_invalid_image')
  state.appendAttachments([{ name: 'large.bin', size: 21 * 1024 * 1024 }], 'file')
  assert.equal(state.attachmentError.value, 'webchat.error_attachments_too_large')
  store.active.attachments = Array.from({ length: 10 }, () => ({ file: { size: 1 } }))
  state.appendAttachments([{ name: 'extra.txt', size: 1 }], 'file')
  assert.equal(state.attachmentError.value, 'webchat.error_attachment_count')
  assert.equal(added.length, 0)
  store.active.attachments = []
  const input = { files: [{ name: 'notes.txt', size: 1 }], value: 'selected' }
  state.selectAttachments({ target: input }, 'file')
  assert.equal(added[0][1], 'file')
  assert.equal(input.value, '')
  assert.equal(state.attachmentError.value, '')
})

test('choosing an attachment opens the matching Agent file picker', () => {
  const { state, store } = setup()
  const opened = []
  state.imageInput.value = { click: () => opened.push('image') }
  state.fileInput.value = { click: () => opened.push('file') }
  state.chooseAttachment('image')
  state.chooseAttachment('file')
  store.busy = true
  state.chooseAttachment('file')
  assert.deepEqual(opened, ['image', 'file'])
})

test('pasting images selects attachments and keyboard submission respects composition and connection', async () => {
  const { state, store, added, sent } = setup()
  let prevented = 0
  state.pasteAttachments({ preventDefault: () => prevented++, clipboardData: { items: [
    { kind: 'file', type: 'image/png', getAsFile: () => ({ name: 'paste.png', type: 'image/png', size: 5 }) },
    { kind: 'string', type: 'text/plain' },
  ] } })
  assert.equal(prevented, 1)
  assert.equal(added[0][1], 'image')
  for (const event of [{ shiftKey: true }, { isComposing: true }]) {
    state.onComposerKey({ key: 'Enter', preventDefault: () => prevented++, ...event })
  }
  assert.equal(sent.length, 0)
  state.onComposerKey({ key: 'Enter', preventDefault: () => prevented++ })
  assert.equal(sent.length, 1)
  store.connected = false
  state.send()
  assert.equal(sent.length, 1)
  assert.equal(state.formatToolValue('{"a":1}'), '{\n  "a": 1\n}')
  assert.equal(state.formatToolValue('Full error details'), 'Full error details')
  await Vue.nextTick()
})
