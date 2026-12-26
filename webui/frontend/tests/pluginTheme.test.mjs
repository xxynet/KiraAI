import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import { runInNewContext } from 'node:vm'
import ts from 'typescript'

const source = readFileSync(new URL('../src/pluginTheme.ts', import.meta.url), 'utf8')
const { outputText } = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
})
const module = { exports: {} }
runInNewContext(outputText, { module, exports: module.exports })
const { applyPluginTheme } = module.exports

test('server theme variants override built-in selectors and empty snapshots restore defaults', () => {
  const style = { textContent: '' }
  applyPluginTheme(style, { light: { '--color-accent': '#111111' }, dark: { '--color-page': '#222222' } })
  assert.match(style.textContent, /:root:root:not\(\.dark\)\{--color-accent:#111111;/)
  assert.match(style.textContent, /:root:root.dark\{--color-page:#222222;/)
  applyPluginTheme(style, { light: {}, dark: {} })
  assert.doesNotMatch(style.textContent, /--color-/)
})

test('invalid server tokens cannot inject CSS or partially replace a valid theme', () => {
  const style = { textContent: 'previous' }
  for (const light of [
    { 'color': 'red' }, { '--color-accent': 'red;display:none' },
    { '--color-page': 'url(https://example.test)' }, { '--color-accent': 'red!important' },
  ]) {
    assert.throws(() => applyPluginTheme(style, { light, dark: {} }), /Invalid plugin theme token/)
    assert.equal(style.textContent, 'previous')
  }
})

test('malformed values cannot consume adjacent declarations or replace either theme variant', () => {
  const style = { textContent: 'previous' }
  for (const value of [
    'red\\', 'red\\\\', 'red\\\n', 'red\x00', 'red\x7f', 'var(--color-accent',
    'red)', '([)]', '[red', '"red', "'red", 'red */', String.raw`\75rl(example)`,
  ]) {
    for (const mode of ['light', 'dark']) {
      const theme = { light: { '--color-page': 'white' }, dark: {} }
      theme[mode] = { '--color-accent': value, '--color-page': 'black' }
      assert.throws(() => applyPluginTheme(style, theme), /Invalid plugin theme token/)
      assert.equal(style.textContent, 'previous')
    }
  }
})

test('complete function and quoted values preserve adjacent theme declarations', () => {
  const style = { textContent: '' }
  const tokens = {
    '--color-accent': 'var(--color-text-accent, rgb(1, 2, 3))',
    '--color-page': 'black',
    '--theme-size': 'calc(100% - (2 * 1px))',
    '--theme-label': '"([label])"',
  }
  applyPluginTheme(style, { light: tokens, dark: tokens })
  const declarations = '--color-accent:var(--color-text-accent, rgb(1, 2, 3));--color-page:black;' +
    '--theme-size:calc(100% - (2 * 1px));--theme-label:"([label])";'
  assert.equal(style.textContent,
    `@layer pluginTheme{:root:root:not(.dark){${declarations}}\n:root:root.dark{${declarations}}}`)
})

test('theme synchronization polls without overlap and aborts and removes styles on unmount', async () => {
  const source = readFileSync(new URL('../src/composables/usePluginTheme.ts', import.meta.url), 'utf8')
  const compiled = ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
  }).outputText
  let mount, unmount, timer, finish, options
  const style = { textContent: '', remove() { this.removed = true } }
  const module = { exports: {} }
  runInNewContext(compiled, {
    module, exports: module.exports, AbortController, console,
    document: { createElement: () => style, head: { appendChild() {} } },
    setTimeout(callback, delay) { assert.equal(delay, 2000); timer = callback; return 1 },
    clearTimeout() { timer = null },
    require(id) {
      if (id === 'vue') return { onMounted: fn => { mount = fn }, onUnmounted: fn => { unmount = fn } }
      if (id === '@/pluginTheme') return { applyPluginTheme }
      if (id === '@/api/client') return { default: { get(url, config) {
        assert.equal(url, '/plugins/webui/theme')
        options = config
        return new Promise(resolve => { finish = resolve })
      } } }
      throw new Error(id)
    },
  })
  module.exports.usePluginTheme()
  mount()
  assert.equal(timer, undefined)
  assert.equal(options.timeout, 10000)
  finish({ data: { light: { '--color-page': 'white' }, dark: {} } })
  await new Promise(setImmediate)
  assert.match(style.textContent, /--color-page:white/)
  const refresh = timer
  timer = null
  const pending = refresh()
  assert.equal(timer, null)
  unmount()
  assert.equal(options.signal.aborted, true)
  assert.equal(style.removed, true)
  finish({ data: { light: { '--color-page': 'black' }, dark: {} } })
  await pending
  assert.equal(timer, null)
  assert.doesNotMatch(style.textContent, /black/)
})
