import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { runInNewContext } from 'node:vm'
import { compileScript, parse } from '@vue/compiler-sfc'
import * as Vue from 'vue'
import ts from 'typescript'

function loadPicker(searchInput) {
  const source = readFileSync(new URL('../src/components/common/TypeCardPicker.vue', import.meta.url), 'utf8')
  const { descriptor } = parse(source)
  const script = compileScript(descriptor, { id: 'picker-test', inlineTemplate: true })
  const modules = {
    vue: Vue,
    '@/components/ui/UiSearchInput.vue': { default: searchInput },
    '@/components/icons': { IconSearch: 'svg', IconSpinner: 'svg' },
    '@/composables/useLocalized': { useLocalized: () => ({ localize: (item, key) => item[key] }) },
    '@/composables/useTheme': { useTheme: () => ({ isDark: Vue.ref(false) }) },
  }
  const exports = {}
  runInNewContext(ts.transpile(script.content, {
    module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020,
  }), { exports, require: id => modules[id] })
  return exports.default
}

// Mount the compiled template in memory without a browser DOM.
function node(tag) {
  return { tag, children: [] }
}

const renderer = Vue.createRenderer({
  createElement: node,
  createComment: () => node('#comment'),
  createText: text => ({ ...node('#text'), text }),
  setText(el, text) { el.text = text },
  setElementText(el, text) { el.text = text },
  patchProp() {},
  parentNode: el => el.parent,
  nextSibling: el => el.parent.children[el.parent.children.indexOf(el) + 1],
  insert(el, parent, anchor) {
    el.parent = parent
    parent.children.splice(anchor ? parent.children.indexOf(anchor) : parent.children.length, 0, el)
  },
  remove(el) {
    const siblings = el.parent.children
    siblings.splice(siblings.indexOf(el), 1)
  },
})

function textContent(el) {
  return el.text ?? el.children.map(textContent).join('')
}

test('search input filters rendered cards, shows the empty state and restores the list', async t => {
  let input
  const Picker = loadPicker({
    props: ['modelValue'],
    emits: ['update:modelValue'],
    setup(props, { emit }) {
      input = value => emit('update:modelValue', value)
      return () => Vue.h('input', { value: props.modelValue })
    },
  })
  const search = Vue.ref('')
  const root = node('root')
  const app = renderer.createApp(() => Vue.h(Picker, {
    types: [
      { id: 'cloud_cn', display_name: 'CloudAI', description: 'Text' },
      { id: 'other', display_name: 'Other', description: 'Audio' },
    ],
    pending: '', loading: false, placeholder: 'Search', emptyText: 'No matches',
    modelValue: search.value,
    'onUpdate:modelValue': value => { search.value = value },
  }))
  app.mount(root)
  t.after(() => app.unmount())
  assert.equal(textContent(root), 'CloudAITextOtherAudio')
  input('_cn')
  await Vue.nextTick()
  assert.equal(search.value, '_cn')
  assert.equal(textContent(root), 'CloudAIText')
  input('missing')
  await Vue.nextTick()
  assert.equal(textContent(root), 'No matches')
  input('')
  await Vue.nextTick()
  assert.equal(textContent(root), 'CloudAITextOtherAudio')
})
