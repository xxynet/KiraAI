import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import { runInNewContext } from 'node:vm'
import { webcrypto } from 'node:crypto'
import ts from 'typescript'
import * as Vue from 'vue'
import * as Pinia from 'pinia'

function setup(saved = null, failSave = false) {
  Pinia.setActivePinia(Pinia.createPinia())
  const writes = []
  const exports = {}
  const source = readFileSync(new URL('../src/stores/agentChat.ts', import.meta.url), 'utf8')
  runInNewContext(ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS } }).outputText, {
    exports, crypto: webcrypto, Uint8Array,
    console: { error() {} },
    localStorage: {
      getItem: () => saved,
      setItem(key, value) { if (failSave) throw new Error('Storage full'); writes.push([key, value]) },
    },
    require(id) {
      if (id === 'vue') return Vue
      if (id === 'pinia') return Pinia
      throw new Error(`Unexpected dependency: ${id}`)
    },
  })
  return { ...exports, writes }
}

test('Agent drafts isolate messages, keep unsaved input and survive browser reload', async () => {
  const { useAgentChatStore, writes } = setup()
  const store = useAgentChatStore()
  store.create(' Research ', 'preset-a')
  const first = store.activeId
  store.active.draft = ' First task '
  store.sendMessage()
  store.active.draft = 'Unfinished input'
  store.create('Review', null)
  assert.equal(store.active.messages.length, 0)
  store.active.draft = 'Second task'
  store.sendMessage()
  store.activeId = first
  assert.equal(store.active.title, 'Research')
  assert.equal(store.active.draft, 'Unfinished input')
  assert.equal(store.active.messages[0].text, 'First task')
  await Vue.nextTick()
  const reloaded = setup(writes.at(-1)[1]).useAgentChatStore()
  assert.equal(reloaded.conversations.length, 2)
  assert.equal(reloaded.conversations[1].draft, 'Unfinished input')
  assert.equal(reloaded.conversations[1].presetId, 'preset-a')
})

test('blank messages are ignored and deleting one draft preserves other conversations', () => {
  const store = setup().useAgentChatStore()
  store.create('Keep', null)
  const keep = store.activeId
  store.create('Remove', null)
  store.active.draft = '  '
  store.sendMessage()
  assert.equal(store.active.messages.length, 0)
  store.remove(store.activeId)
  assert.equal(store.active, null)
  assert.equal(store.conversations.length, 1)
  assert.equal(store.conversations[0].id, keep)
})

test('malformed storage is reported and duplicate or invalid entries are rejected', () => {
  assert.equal(setup('{broken').useAgentChatStore().storageError, true)
  const valid = { id: 'one', title: 'Title', presetId: null, draft: '', messages: [] }
  const { parseAgentDrafts } = setup()
  const parsed = parseAgentDrafts(JSON.stringify([valid, valid, { ...valid, id: 'two', messages: [null] }]))
  assert.equal(parsed.length, 1)
})

test('failed persistence keeps messages in memory and reports that they are not saved', async () => {
  const store = setup(null, true).useAgentChatStore()
  store.create('Task', null)
  store.active.draft = 'Retain this text'
  store.sendMessage()
  await Vue.nextTick()
  assert.equal(store.storageError, true)
  assert.equal(store.active.messages[0].text, 'Retain this text')
})


test('assistant deltas update one message in the target conversation and stop accepting text after completion', () => {
  const store = setup().useAgentChatStore()
  store.create('First', null)
  const first = store.activeId
  store.create('Second', null)
  store.appendDelta(first, 'reply', '', 'Thinking')
  store.appendDelta(first, 'reply', 'Hello ')
  store.appendDelta(first, 'reply', 'world')
  assert.equal(store.active.messages.length, 0)
  const reply = store.conversations.find(item => item.id === first).messages[0]
  assert.equal(reply.text, 'Hello world')
  assert.equal(reply.reasoning, 'Thinking')
  assert.equal(reply.status, 'streaming')
  store.finishResponse(first, 'reply')
  store.appendDelta(first, 'reply', 'ignored')
  assert.equal(reply.text, 'Hello world')
  assert.equal(reply.status, 'complete')
})

test('previous task drafts load as user messages and reloaded streams retain partial output as stopped', () => {
  const { parseAgentDrafts } = setup()
  const base = { id: 'one', title: 'Title', presetId: null, draft: '' }
  const migrated = parseAgentDrafts(JSON.stringify([{ ...base, tasks: [{ id: 'task', text: 'Keep me', createdAt: 1 }] }]))
  assert.equal(migrated[0].messages[0].role, 'user')
  assert.equal(migrated[0].messages[0].text, 'Keep me')
  const restored = parseAgentDrafts(JSON.stringify([{ ...base, messages: [{ id: 'reply', role: 'assistant', text: 'Partial', status: 'streaming', createdAt: 1 }] }]))
  assert.equal(restored[0].messages[0].status, 'stopped')
  assert.equal(restored[0].messages[0].text, 'Partial')
})
