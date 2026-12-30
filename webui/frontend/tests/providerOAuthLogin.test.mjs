import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { runInNewContext } from 'node:vm'
import { computed, ref } from 'vue'
import ts from 'typescript'

const source = readFileSync(new URL('../src/components/ProviderOAuthLogin.vue', import.meta.url), 'utf8')
const script = source.split('<script setup lang="ts">')[1].split('</script>')[0]
const { outputText } = ts.transpileModule(script + '\nexport { start, poll, busy, config, message, welcome, copyLink };', {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
})

function setup(api = {}, loginUi, copyTextToClipboard, panel = null) {
  const notices = []
  const canceled = []
  const exports = {}
  let unmount
  runInNewContext(outputText, {
    exports, clearTimeout() {}, setTimeout() {},
    defineProps: () => ({ providerType: 'example', loginUi }),
    defineModel: name => ref(name === 'busy' ? false : { region: 'old' }),
    require(id) {
      if (id === '@/utils/clipboard') return { copyTextToClipboard }
      if (id === '@/composables/useNotification') return { notify: (...args) => notices.push(args) }
      if (id === 'vue') return { computed, ref, inject: () => ({ value: panel }), onBeforeUnmount(fn) { unmount = fn } }
      if (id === 'vue-i18n') return { useI18n: () => ({ t: key => key }) }
      if (id === '@/composables/useLocalized') return { useLocalized: () => ({ localize: (ui, key) => ui?.[key] }) }
      if (id === 'axios') return { isAxiosError: () => true }
      if (id === '@/api/provider') return {
        startProviderOAuthLogin: async () => ({ data: { session_id: 'id' } }),
        cancelProviderOAuthLogin: async id => canceled.push(id),
        ...api,
      }
      return {}
    },
  })
  return { ...exports, unmount, canceled, notices }
}

test('copy uses the complete authorization URL and reports clipboard failures', async () => {
  const url = 'https://example.org/authorize?state=' + 'a'.repeat(512) + '&redirect_uri=http%3A%2F%2Flocalhost'
  const copied = []
  const ctx = setup({
    startProviderOAuthLogin: async () => ({ data: { session_id: 'id', authorization_url: url } }),
  }, undefined, async text => copied.push(text) === 1)
  await ctx.start()
  await ctx.copyLink()
  await ctx.copyLink()
  assert.deepEqual(copied, [url, url])
  assert.deepEqual(ctx.notices, [['provider.oauth.copied', 'success'], ['provider.oauth.copy_failed', 'error']])
  assert.equal(ctx.busy.value, true)
})

test('fallback selects the complete URL inside the modal or page and removes the textarea', async () => {
  const clipboard = readFileSync(new URL('../src/utils/clipboard.ts', import.meta.url), 'utf8')
  const { outputText } = ts.transpileModule(clipboard, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 } })
  const url = 'https://example.org/authorize?state=example'
  for (const inModal of [true, false]) {
    let parent, selected
    const body = { appendChild() { parent = body } }
    const panel = inModal ? { appendChild() { parent = panel } } : null
    const document = {
      body,
      createElement: () => ({
        style: {}, setAttribute() {},
        select() { if (parent === (panel ?? body)) selected = this.value },
        remove() { parent = null },
      }),
      execCommand: command => command === 'copy' && selected === url,
    }
    const exports = {}
    runInNewContext(outputText, { exports, navigator: {}, document })
    const ctx = setup({
      startProviderOAuthLogin: async () => ({ data: { session_id: 'id', authorization_url: url } }),
    }, undefined, exports.copyTextToClipboard, panel)
    await ctx.start()
    await ctx.copyLink()
    assert.equal(selected, url)
    assert.equal(parent, null)
    assert.deepEqual(ctx.notices, [['provider.oauth.copied', 'success']])
  }
})

const confirmed = { data: { status: 'confirmed', config_patch: { access_token: 'new' } } }

test('invalid pasted callback can be corrected without losing edits', async () => {
  const ctx = setup({
    async pollProviderOAuthLogin(id, url) {
      if (url === 'bad') throw { response: { status: 400 } }
      return confirmed
    },
  })
  await ctx.start()
  await ctx.poll('bad')
  assert.equal(ctx.busy.value, true)
  assert.equal(ctx.message.value, 'provider.oauth.invalid')
  ctx.config.value.region = 'updated'
  await ctx.poll('corrected')
  assert.equal(ctx.config.value.region, 'updated')
  assert.equal(ctx.config.value.access_token, 'new')
  assert.equal(ctx.busy.value, false)
  assert.deepEqual(ctx.canceled, ['id'])
})

test('leaving the form discards late credentials and releases the session', async () => {
  const ctx = setup({ pollProviderOAuthLogin: async () => confirmed })
  await ctx.start()
  const pending = ctx.poll()
  ctx.unmount()
  await pending
  assert.equal(ctx.config.value.access_token, undefined)
  assert.deepEqual(ctx.canceled, ['id'])
})

test('leaving while starting also releases the late session', async () => {
  const ctx = setup()
  const pending = ctx.start()
  ctx.unmount()
  await pending
  assert.deepEqual(ctx.canceled, ['id'])
  assert.equal(ctx.busy.value, false)
})

test('OAuth keeps the selected account until an alternate login succeeds', async () => {
  const sent = []
  const ctx = setup({
    async startProviderOAuthLogin(type, config) {
      assert.equal(type, 'example')
      sent.push({ ...config })
      return { data: { session_id: 'id' } }
    },
    async pollProviderOAuthLogin() {
      const uid = sent.length === 1 ? 'first' : 'second'
      return { data: { status: 'confirmed', config_patch: { uid, name: uid } } }
    },
  }, { required_field: 'uid', account_field: 'name', welcome: 'Signed in' })
  await ctx.start()
  await ctx.poll()
  assert.equal(ctx.welcome.value, true)
  ctx.welcome.value = false
  await ctx.start()
  assert.equal(ctx.config.value.uid, 'first')
  assert.equal(ctx.config.value.name, 'first')
  await ctx.poll()
  assert.equal(ctx.welcome.value, false)
  assert.deepEqual(sent, [{ region: 'old' }, { region: 'old' }])
  assert.equal(ctx.config.value.uid, 'second')
  assert.equal(ctx.config.value.name, 'second')
  assert.equal(ctx.config.value.region, 'old')
})
