import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { runInNewContext } from 'node:vm'
import ts from 'typescript'
import { computed, nextTick, reactive, ref, watch } from 'vue'

const view = readFileSync(new URL('../src/components/layout/ReleasesModal.vue', import.meta.url), 'utf8')
const source = view.slice(view.indexOf('const page = ref('), view.indexOf('const confirmRef ='))
const { outputText } = ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2020 } })

function setup(releases, notice = null) {
  const props = reactive({ releases, notice, modelValue: true })
  return runInNewContext(outputText + '\n;({ page, pageCount, showPrereleases, latestStable, visibleReleases, toggleNotes, openNotes })',
    { props, computed, reactive, ref, watch, contentRef: ref(null) })
}

const releases = Array.from({ length: 12 }, (_, i) => ({
  tag_name: String(i + 1),
  published_at: new Date(Date.UTC(2026, 0, i + 1)).toISOString(),
  prerelease: i >= 10,
}))

test('pin latest stable once and reset pagination when filtering pre-releases', async () => {
  const state = setup(releases)
  const tags = () => Array.from(state.visibleReleases.value, item => item.tag_name)
  assert.equal(state.pageCount.value, 2)
  assert.deepEqual(tags(), ['10', '9', '8', '7', '6'])
  state.page.value = 2
  assert.deepEqual(tags(), ['5', '4', '3', '2', '1'])
  state.showPrereleases.value = true
  await nextTick()
  assert.equal(state.page.value, 1)
  assert.equal(state.pageCount.value, 3)
  assert.equal(state.latestStable.value.tag_name, '10')
  assert.deepEqual(tags(), ['10', '12', '11', '9', '8'])
  state.page.value = 2
  assert.deepEqual(tags(), ['7', '6', '5', '4', '3'])
  state.page.value = 3
  assert.deepEqual(tags(), ['2', '1'])
  state.showPrereleases.value = false
  await nextTick()
  assert.equal(state.page.value, 1)
})

test('pre-releases alone never receive the stable badge', () => {
  const state = setup(releases.slice(-2))
  assert.equal(state.visibleReleases.value.length, 0)
  state.showPrereleases.value = true
  assert.equal(state.visibleReleases.value.length, 2)
  assert.equal(state.latestStable.value, undefined)
})

test('update notices preserve supplied order and include pre-releases', () => {
  const state = setup(releases.slice(-3), {})
  assert.deepEqual(Array.from(state.visibleReleases.value, item => item.tag_name), ['10', '11', '12'])
  assert.equal(state.latestStable.value, undefined)
})

test('release notes expand and collapse independently', () => {
  const state = setup(releases)
  const [first, second] = state.visibleReleases.value
  state.toggleNotes(first)
  state.toggleNotes(second)
  state.toggleNotes(first)
  assert.equal(state.openNotes.has(first), false)
  assert.equal(state.openNotes.has(second), true)
})
