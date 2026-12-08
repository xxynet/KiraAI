import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import { runInNewContext } from 'node:vm'
import ts from 'typescript'

function setup(fetch, client = {}) {
  const exports = {}, location = { href: '/webchat' }
  const source = readFileSync(new URL('../src/api/agentChat.ts', import.meta.url), 'utf8')
  runInNewContext(ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS } }).outputText, {
    exports, fetch, TextDecoder, Error, FormData,
    localStorage: { getItem: () => 'test-jwt', removeItem() {} },
    window: { location }, require: () => ({ default: client }),
  })
  return { ...exports, location }
}

test('authenticated SSE decodes fragmented UTF-8 and split CRLF without duplicating snapshots', async () => {
  const frames = [
    ': heartbeat\r\n\r\n',
    `data: ${JSON.stringify({ agents: [{ id: 'child', title: '中文' }], conversation: null })}\r\n\r\n`,
    `data: ${JSON.stringify({ agents: [], conversation: null })}\n\n`,
  ].join('')
  const bytes = new TextEncoder().encode(frames)
  const stream = new ReadableStream({ start(controller) {
    for (let i = 0; i < bytes.length; i++) controller.enqueue(bytes.slice(i, i + 1))
    controller.close()
  } })
  let request
  const { subscribeAgents } = setup(async (url, options) => {
    request = { url, ...options }
    return new Response(stream)
  })
  const updates = [], controller = new AbortController()
  await assert.rejects(subscribeAgents('child', controller.signal, update => updates.push(update)), /stream closed/)
  assert.equal(request.headers.Authorization, 'Bearer test-jwt')
  assert.equal(request.url, '/api/webchat/agents/events?agent_id=child')
  assert.equal(updates.length, 2)
  assert.equal(updates[0].agents[0].title, '中文')
  assert.equal(updates[1].agents.length, 0)
})

test('expired authentication returns to login and HTTP failures keep server error details', async () => {
  const { subscribeAgents, location } = setup(async () => new Response('Token expired', { status: 401 }))
  await assert.rejects(subscribeAgents(null, new AbortController().signal, () => {}), /Token expired/)
  assert.equal(location.href, '/login')
})


test('attachment sending uses multipart and preserves file kinds; text uses the JSON endpoint', async () => {
  const requests = []
  const { sendAgentMessage } = setup(null, { post: async (...args) => requests.push(args) })
  await sendAgentMessage('child/id', 'Hello')
  assert.equal(requests[0][0], '/webchat/agents/child%2Fid/messages')
  assert.equal(requests[0][1].text, 'Hello')
  await sendAgentMessage('child', '', [
    { file: new File(['image'], 'sample.png'), kind: 'image' },
    { file: new File(['contents'], 'notes.txt'), kind: 'file' },
  ])
  assert.equal(requests[1][0], '/webchat/agents/child/messages/upload')
  const form = requests[1][1]
  assert.equal(form.get('text'), '')
  assert.deepEqual(form.getAll('kinds'), ['image', 'file'])
  assert.deepEqual(form.getAll('files').map(file => file.name), ['sample.png', 'notes.txt'])
  assert.equal(await form.getAll('files')[1].text(), 'contents')
})
