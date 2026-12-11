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
