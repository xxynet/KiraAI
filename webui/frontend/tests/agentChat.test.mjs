import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import { runInNewContext } from 'node:vm'
import ts from 'typescript'
import * as Vue from 'vue'
import * as Pinia from 'pinia'

function setup(saved = null) {
  Pinia.setActivePinia(Pinia.createPinia())
  const writes = [], calls = [], exports = {}
  let failure = false
  const revoked = []
  const api = {
    createAgent: async (title, preset_id) => ({ data: { id: `server-${calls.push(['create', title, preset_id])}`, title, status: 'idle', result: '', error: '' } }),
    sendAgentMessage: async (id, text, attachments) => { calls.push(['send', id, text, attachments]); if (failure) throw new Error('offline') },
    deleteAgent: async id => { calls.push(['delete', id]); if (failure) throw new Error('offline') },
    interruptAgent: async id => { calls.push(['interrupt', id]) },
    subscribeAgents: async (id, signal, receive) => new Promise((resolve, reject) => {
      calls.push(['subscribe', id, receive])
      signal.addEventListener('abort', () => reject(new Error('aborted')))
    }),
  }
  const source = readFileSync(new URL('../src/stores/agentChat.ts', import.meta.url), 'utf8')
  runInNewContext(ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS } }).outputText, {
    exports, Error, AbortController, setTimeout, clearTimeout,
    crypto: { randomUUID: () => `attachment-${Math.random()}` },
    URL: { createObjectURL: file => `blob:${file.name}`, revokeObjectURL: url => revoked.push(url) },
    console: { error() {} },
    localStorage: { getItem: () => saved, setItem: (key, value) => writes.push([key, value]) },
    require(id) {
      if (id === 'vue') return Vue
      if (id === 'pinia') return Pinia
      if (id === '@/api/agentChat') return api
      throw new Error(`Unexpected dependency: ${id}`)
    },
  })
  return { api, store: exports.useAgentChatStore(), writes, calls, revoked, fail: () => { failure = true } }
}
const info = { id: 'child', title: 'Delegated task', status: 'running', result: '', error: '' }
function update(text, status = 'streaming') {
  return { agents: [info], conversation: { ...info, preset_id: 'preset', messages: [
    { role: 'user', content: 'Task', _extra: { llm_message_id: 'input', subagent_input: { source: 'agent' } } },
    { role: 'assistant', content: text, reasoning_content: 'Thought', _extra: { llm_message_id: 'answer', status } },
  ] } }
}

test('server snapshots discover delegated agents and replace partial text without duplicates on reconnect', () => {
  const { store } = setup()
  store.receive(update('Hello'))
  store.activeId = 'child'
  store.active.draft = 'My followup'
  store.receive(update('Hello world'))
  assert.equal(store.active.messages.length, 2)
  assert.equal(store.active.messages[0].source, 'agent')
  assert.equal(store.active.messages[1].text, 'Hello world')
  assert.equal(store.active.messages[1].reasoning, 'Thought')
  assert.equal(store.active.draft, 'My followup')
  assert.equal(store.isRunning, true)
  store.receive({ agents: [{ ...info, status: 'done' }], conversation: { ...update('Hello world', 'complete').conversation, status: 'done' } })
  assert.equal(store.isRunning, false)
  assert.equal(store.active.messages[1].status, 'complete')
})

test('create and send use server endpoints; local storage contains input drafts only', async () => {
  const { store, calls, writes } = setup()
  assert.equal(await store.create(' Research ', 'preset'), true)
  const id = store.activeId
  assert.equal(id, 'server-1')
  store.active.draft = ' First question '
  await store.sendMessage()
  assert.equal(store.active.messages.length, 0)
  assert.equal(store.active.draft, '')
  assert.equal(calls[1][0], 'send')
  assert.equal(calls[1][2], 'First question')
  store.active.draft = 'Unsent draft'
  await Vue.nextTick()
  const saved = JSON.parse(writes.at(-1)[1])
  assert.deepEqual(saved, { [id]: 'Unsent draft' })
  const reloaded = setup(JSON.stringify(saved)).store
  assert.equal(reloaded.conversations.length, 0)
  reloaded.receive({ agents: [{ ...info, id }], conversation: null })
  reloaded.activeId = id
  assert.equal(reloaded.active.draft, 'Unsent draft')
})

test('failed sends preserve input; failed deletes preserve server conversations', async () => {
  const { store, fail } = setup()
  await store.create('Chat', 'preset')
  store.active.draft = 'Retry me'
  fail()
  await store.sendMessage()
  assert.equal(store.active.draft, 'Retry me')
  assert.equal(store.error, 'offline')
  await store.remove(store.activeId)
  assert.equal(store.conversations.length, 1)
})

test('stopping calls backend and deletion clears selection only after success', async () => {
  const { store, calls } = setup()
  store.receive(update('Partial'))
  store.activeId = 'child'
  await store.interrupt('child')
  assert.equal(calls[0][0], 'interrupt')
  assert.equal(store.active.messages[1].status, 'streaming')
  await store.remove('child')
  assert.equal(store.activeId, null)
  assert.equal(store.conversations.length, 0)
})

test('disconnect prevents late snapshots from replacing current state', async () => {
  const { store, calls } = setup()
  store.connect()
  const receive = calls[0][2]
  store.disconnect()
  receive(update('Late'))
  await Vue.nextTick()
  assert.equal(store.conversations.length, 0)
  assert.equal(store.connected, false)
})

test('malformed input storage is reported without inventing server conversations', () => {
  const { store } = setup('{broken')
  assert.equal(store.storageError, true)
  assert.equal(store.conversations.length, 0)
})


test('attachment-only sends survive failure, session switches and snapshots; success releases submitted previews', async () => {
  const { store, calls, revoked } = setup()
  await store.create('Files', 'preset')
  const id = store.activeId
  store.addAttachments([{ name: 'picture.png', size: 10 }], 'image')
  const attachmentId = store.active.attachments[0].id
  store.receive({ agents: [{ ...info, id }, { ...info, id: 'other' }], conversation: null })
  store.activeId = 'other'
  assert.equal(store.active.attachments.length, 0)
  store.activeId = id
  assert.equal(store.active.attachments[0].id, attachmentId)
  await store.sendMessage()
  assert.equal(calls.at(-1)[2], '')
  assert.equal(calls.at(-1)[3][0].file.name, 'picture.png')
  assert.equal(store.active.attachments.length, 0)
  assert.deepEqual(revoked, ['blob:picture.png'])
  const failed = setup()
  await failed.store.create('Retry', 'preset')
  failed.store.addAttachments([{ name: 'note.txt', size: 2 }], 'file')
  failed.fail()
  await failed.store.sendMessage()
  assert.equal(failed.store.active.attachments[0].file.name, 'note.txt')
  assert.equal(failed.store.error, 'offline')
})

test('tool-only messages retain stable cards, complete errors and attachment display text across snapshots', () => {
  const { store } = setup()
  const snapshot = { ...info, preset_id: null, messages: [
    { role: 'user', content: [{ type: 'text', text: 'internal path' }], _extra: { llm_message_id: 'input', display_text: '', attachments: [{ type: 'file', name: 'note.txt' }] } },
    { role: 'assistant', content: '', tool_calls: [{ id: 'call', function: { name: 'read_file', arguments: '{}' } }], _extra: { llm_message_id: 'tools', tool_status: { call: 'running' } } },
  ] }
  store.receive({ agents: [info], conversation: snapshot })
  store.activeId = info.id
  assert.equal(store.active.messages[0].text, '')
  assert.equal(store.active.messages[0].attachments[0].name, 'note.txt')
  assert.equal(store.active.messages[1].tools[0].status, 'running')
  snapshot.messages[1]._extra.tool_status.call = 'error'
  snapshot.messages.push({ role: 'tool', tool_call_id: 'call', content: 'Full error details', _extra: { llm_message_id: 'result' } })
  store.receive({ agents: [info], conversation: snapshot })
  assert.equal(store.active.messages.length, 2)
  assert.equal(store.active.messages[1].tools[0].id, 'call')
  assert.equal(store.active.messages[1].tools[0].name, 'read_file')
  assert.equal(store.active.messages[1].tools[0].arguments, '{}')
  assert.equal(store.active.messages[1].tools[0].status, 'error')
  assert.equal(store.active.messages[1].tools[0].result, 'Full error details')
})

test('tool cards pair original calls and results by call ID when status is absent', () => {
  const { store } = setup()
  store.receive({ agents: [info], conversation: { ...info, preset_id: null, messages: [
    { role: 'assistant', content: '', tool_calls: [{ id: 'old-call', function: { name: 'record', arguments: '{}' } }], _extra: { llm_message_id: 'assistant' } },
    { role: 'tool', tool_call_id: 'old-call', content: 'recorded', _extra: { llm_message_id: 'result' } },
    { role: 'user', content: 'Again', _extra: { llm_message_id: 'followup' } },
    { role: 'assistant', content: '', tool_calls: [{ id: 'old-call', function: { name: 'record', arguments: '{}' } }], _extra: { llm_message_id: 'next-assistant', tool_status: { 'old-call': 'complete' } } },
    { role: 'tool', tool_call_id: 'old-call', content: 'new result', _extra: { llm_message_id: 'next-result' } },
  ] } })
  store.activeId = info.id
  assert.equal(store.active.messages.length, 3)
  assert.equal(store.active.messages[0].tools[0].status, 'complete')
  assert.equal(store.active.messages[0].tools[0].result, 'recorded')
  assert.equal(store.active.messages[2].tools[0].result, 'new result')
})


test('snapshots recover subscription without clearing a failed send', async () => {
  const { store, fail } = setup()
  store.receive(update('Answer'))
  store.activeId = 'child'
  store.active.draft = 'Retry me'
  fail()
  await store.sendMessage()
  store.receive(update('More output'))
  assert.equal(store.connected, true)
  assert.equal(store.error, 'offline')
  assert.equal(store.active.draft, 'Retry me')
})

test('create response merges an SSE-discovered conversation and preserves its draft and attachments', async () => {
  const { store, api } = setup()
  let resolveCreate
  api.createAgent = () => new Promise(resolve => { resolveCreate = resolve })
  const creating = store.create('Chat', 'preset')
  store.receive({ agents: [info], conversation: null })
  store.activeId = info.id
  store.active.draft = 'Typed during creation'
  const attachment = { id: 'attachment', preview: '' }
  store.active.attachments.push(attachment)
  resolveCreate({ data: info })
  await creating
  assert.equal(store.conversations.length, 1)
  assert.equal(store.active.draft, 'Typed during creation')
  assert.equal(store.active.attachments[0].id, 'attachment')
  store.receive({ agents: [info], conversation: null })
  assert.equal(store.active.draft, 'Typed during creation')
  assert.equal(store.active.attachments.length, 1)
})
