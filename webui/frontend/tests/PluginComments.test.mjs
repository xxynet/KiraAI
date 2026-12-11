import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import { runInNewContext } from 'node:vm'
import { ref, computed } from 'vue'
import ts from 'typescript'

const source = readFileSync(new URL('../src/components/common/PluginComments.vue', import.meta.url), 'utf8')
const script = source.match(/<script setup lang="ts">([\s\S]*?)<\/script>/)[1]
const { outputText } = ts.transpileModule(script + '\nexport { load, send, body, error, comments, loading, sending, pageInfo, replyTo, loadReplies };', {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
})
const page = () => ({ discussion: null, nodes: [], pageInfo: { hasNextPage: false, endCursor: null } })
function setup(api) {
  let reset
  const module = { exports: {} }
  const props = { pluginId: 'first' }
  runInNewContext(outputText, {
    document: { querySelectorAll: () => [] }, window: { matchMedia: () => ({ matches: false }) },
    module, exports: module.exports, defineProps: () => props,
    require(id) {
      if (id === 'vue') return { ref, computed, nextTick: async () => {}, onBeforeUnmount() {}, watch: (_, callback) => { reset = callback } }
      if (id === 'vue-i18n') return { useI18n: () => ({ t: x => x, te: () => true }) }
      if (id === '@/stores/github') return { useGitHubStore: () => ({ connected: true, user: { login: 'user' } }) }
      if (id === '@/api/github') return { gitHubErrorMessage: e => e.message, gitHubErrorCode: e => e.code, ...api }
      return {}
    },
  })
  return { ...module.exports, props, reset: () => reset() }
}

test('failed publishing retains the draft and full error', async () => {
  const state = setup({ postPluginComment: async () => { throw new Error('GitHub permission failure') } })
  state.body.value = 'draft'
  await state.send()
  assert.equal(state.body.value, 'draft')
  assert.equal(state.error.value, 'GitHub permission failure')
  assert.equal(state.sending.value, false)
})

test('switching plugins discards an older in-flight response', async () => {
  let resolve
  const pending = new Promise(done => { resolve = done })
  const state = setup({ getPluginComments: id => id === 'first' ? pending : Promise.resolve(page()) })
  const first = state.load()
  state.props.pluginId = 'second'
  state.reset()
  resolve({ ...page(), nodes: [{ id: 'old-comment' }] })
  await first
  await Promise.resolve()
  assert.equal(state.comments.value.length, 0)
})

test('a successful first comment becomes visible immediately', async () => {
  const state = setup({ postPluginComment: async () => ({ discussion: { id: 'discussion' }, comment: { id: 'new', createdAt: '2026-12-11T12:00:00Z', url: 'https://github.com/comment' } }) })
  state.body.value = 'hello'
  await state.send()
  assert.equal(state.comments.value[0].id, 'new')
  assert.equal(state.comments.value[0].replies.nodes.length, 0)
  assert.equal(state.body.value, '')
})


const comment = (id, day) => ({ id, createdAt: `2026-12-${day}T12:00:00Z`, replies: { nodes: [], pageInfo: { hasNextPage: false, endCursor: null } } })

test('new posts stay visible while older pages are merged and deduplicated', async () => {
  const state = setup({
    postPluginComment: async () => ({ discussion: { id: 'd' }, comment: comment('new', '13') }),
    getPluginComments: async () => ({ ...page(), discussion: { id: 'd' }, nodes: [comment('middle', '12'), comment('new', '13')] }),
  })
  state.comments.value = [comment('old', '11')]
  state.pageInfo.value = { hasNextPage: true, endCursor: 'cursor' }
  state.body.value = 'hello'
  await state.send()
  assert.deepEqual(Array.from(state.comments.value, item => item.id), ['old', 'new'])
  await state.load(true)
  assert.deepEqual(Array.from(state.comments.value, item => item.id), ['old', 'middle', 'new'])
})

test('new replies appear immediately and merge with subsequent pages', async () => {
  const state = setup({
    postPluginComment: async () => ({ discussion: { id: 'd' }, comment: comment('new-reply', '13') }),
    getPluginComments: async () => ({ ...page(), nodes: [comment('middle', '12'), comment('new-reply', '13')] }),
  })
  const parent = comment('parent', '10')
  parent.replies.nodes = [comment('old', '11')]
  parent.replies.pageInfo.hasNextPage = true
  state.comments.value = [parent]
  state.replyTo.value = state.comments.value[0]
  state.body.value = 'reply'
  await state.send()
  assert.deepEqual(Array.from(state.comments.value[0].replies.nodes, item => item.id), ['old', 'new-reply'])
  await state.loadReplies(state.comments.value[0])
  assert.deepEqual(Array.from(state.comments.value[0].replies.nodes, item => item.id), ['old', 'middle', 'new-reply'])
})

test('account-state recovery preserves the comment draft', async () => {
  const state = setup({ getPluginComments: async () => page() })
  state.body.value = 'unsent draft'
  state.reset()
  await Promise.resolve()
  assert.equal(state.body.value, 'unsent draft')
})


test('refresh retains server-updated replies and pagination for a locally posted parent beyond page one', async () => {
  const serverParent = comment('new-parent', '13')
  serverParent.replies = {
    nodes: [comment('server-reply', '14')],
    pageInfo: { hasNextPage: true, endCursor: 'reply-cursor' },
  }
  let request = 0
  const state = setup({
    postPluginComment: async () => ({ discussion: { id: 'd' }, comment: comment('new-parent', '13') }),
    getPluginComments: async (_, after, replyTo) => {
      if (replyTo) {
        assert.equal(replyTo, 'new-parent')
        assert.equal(after, 'reply-cursor')
        return { ...page(), nodes: [comment('later-reply', '15')] }
      }
      request++
      return { ...page(), discussion: { id: 'd' }, nodes: request === 1 ? [serverParent] : [comment('first-page', '11')] }
    },
  })
  state.body.value = 'new parent'
  await state.send()
  await state.load(true)
  await state.load()
  let parent = state.comments.value.find(item => item.id === 'new-parent')
  assert.deepEqual(Array.from(parent.replies.nodes, item => item.id), ['server-reply'])
  assert.equal(parent.replies.pageInfo.hasNextPage, true)
  assert.equal(parent.replies.pageInfo.endCursor, 'reply-cursor')
  await state.loadReplies(parent)
  await state.load()
  parent = state.comments.value.find(item => item.id === 'new-parent')
  assert.deepEqual(Array.from(parent.replies.nodes, item => item.id), ['server-reply', 'later-reply'])
  assert.equal(parent.replies.pageInfo.hasNextPage, false)
  assert.equal(state.comments.value.filter(item => item.id === 'new-parent').length, 1)
})

test('same-plugin account recovery keeps the reply destination when resubmitting', async () => {
  const submitted = []
  const state = setup({
    getPluginComments: async () => page(),
    postPluginComment: async (plugin, body, replyTo) => {
      submitted.push({ plugin, body, replyTo })
      return { discussion: { id: 'd' }, comment: comment('reply', '14') }
    },
  })
  state.body.value = 'reply draft'
  state.replyTo.value = comment('original-parent', '13')
  state.reset()
  await new Promise(setImmediate)
  assert.equal(state.replyTo.value.id, 'original-parent')
  assert.equal(state.body.value, 'reply draft')
  await state.send()
  assert.deepEqual(submitted, [{ plugin: 'first', body: 'reply draft', replyTo: 'original-parent' }])
})

test('an unavailable recovered reply target retains the draft without falling back to a top-level post', async () => {
  const submitted = []
  const state = setup({
    getPluginComments: async () => page(),
    postPluginComment: async (_, body, replyTo) => {
      submitted.push(replyTo)
      throw new Error('Reply target must be a top-level comment in this plugin discussion')
    },
  })
  state.body.value = 'reply draft'
  state.replyTo.value = comment('deleted-parent', '13')
  state.reset()
  await new Promise(setImmediate)
  await state.send()
  assert.deepEqual(submitted, ['deleted-parent'])
  assert.equal(state.replyTo.value.id, 'deleted-parent')
  assert.equal(state.body.value, 'reply draft')
  assert.match(state.error.value, /Reply target/)
})

test('switching plugins clears both the reply draft and its destination', async () => {
  const state = setup({ getPluginComments: async () => page() })
  state.body.value = 'reply draft'
  state.replyTo.value = comment('parent', '13')
  state.props.pluginId = 'another-plugin'
  state.reset()
  await new Promise(setImmediate)
  assert.equal(state.body.value, '')
  assert.equal(state.replyTo.value, null)
})
