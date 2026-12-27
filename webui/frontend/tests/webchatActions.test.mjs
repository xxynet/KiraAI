import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import { runInNewContext } from 'node:vm'
import { parse, compileScript } from '@vue/compiler-sfc'
import * as Vue from 'vue'
import ts from 'typescript'

function compile(path) {
  const source = readFileSync(new URL(path, import.meta.url), 'utf8')
  const input = path.endsWith('.vue') ? compileScript(parse(source).descriptor, { id: 'actions-test' }).content : source
  return ts.transpileModule(input, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 } }).outputText
}
const textExports = {}
runInNewContext(compile('../src/components/webchat/messageText.ts'), { exports: textExports })
const compiled = compile('../src/components/webchat/MessageActions.vue')
const viewCompiled = compile('../src/views/WebChatView.vue')
const attachmentMenuCompiled = compile('../src/components/webchat/ComposerAttachmentMenu.vue')
const message = { id: 'original', chain: [{ type: 'text', text: '**Raw text**' }], sender_name: 'KiraAI' }

function setup(code = compiled, props = { message, disabled: false }, api = {}) {
  const exports = {}, events = [], notifications = [], errors = [], copied = []
  let timeout, cleared = false
  const activated = [], deactivated = []
  const mounted = [], documentListeners = new Map(), windowListeners = new Map()
  const context = {
    exports, AbortController, Event,
    crypto: { getRandomValues: bytes => bytes.fill(7) },
    localStorage: { getItem: () => null },
    document: { dispatchEvent() {}, activeElement: null,
      addEventListener: (name, fn) => documentListeners.set(name, fn),
      removeEventListener: name => documentListeners.delete(name),
    },
    window: { innerWidth: 300, innerHeight: 200,
      matchMedia: () => ({ matches: false }),
      addEventListener: (name, fn) => windowListeners.set(name, fn),
      removeEventListener: name => windowListeners.delete(name),
    },
    navigator: { clipboard: { writeText: async text => copied.push(text) } },
    console: { error: (...args) => errors.push(args) },
    setTimeout: fn => { timeout = fn; cleared = false; return 1 },
    clearTimeout: () => { cleared = true },
    require(id) {
      if (id === 'vue') return { ...Vue, onMounted: fn => mounted.push(fn), onBeforeUnmount() {}, onActivated: fn => activated.push(fn), onDeactivated: fn => deactivated.push(fn), useId: () => 'test-menu', watch() {} }
      if (id === 'vue-i18n') return { useI18n: () => ({ t: key => key, locale: Vue.ref('en') }) }
      if (id === '@/composables/useNotification') return { notify: (...args) => notifications.push(args) }
      if (id === './messageText' || id === '@/components/webchat/messageText') return textExports
      if (id === '@/api/webchat') return api
      if (id === '@/components/icons' || id === '@element-plus/icons-vue' || id.endsWith('.vue')) return {}
      throw new Error(`Unexpected dependency: ${id}`)
    },
  }
  runInNewContext(code, context)
  const state = exports.default.setup(props, { expose() {}, emit: (...args) => events.push(args) })
  return { state, context, events, notifications, copied, errors,
    activate: () => activated.forEach(fn => fn()), deactivate: () => deactivated.forEach(fn => fn()),
    mount: () => mounted.forEach(fn => fn()), documentListeners, windowListeners, fire: () => { if (!cleared) timeout?.() } }
}

test('main chat restores history or follows new messages after switching to an agent', () => {
  const { state, activate, deactivate } = setup(viewCompiled, {})
  const list = { scrollHeight: 1200, clientHeight: 400, scrollTop: 800 }
  state.messageList.value = list
  state.onMessageScroll()
  list.scrollTop = 320
  state.onMessageScroll()
  deactivate()
  list.scrollTop = 0
  state.onMessageScroll()
  list.scrollHeight += 200
  activate()
  assert.equal(list.scrollTop, 320)

  list.scrollTop = 1000
  state.onMessageScroll()
  deactivate()
  list.scrollTop = 0
  list.scrollHeight += 200
  activate()
  assert.equal(list.scrollTop, list.scrollHeight)
})

test('copy preserves raw Markdown and represents quotes and media without archive paths', () => {
  assert.equal(textExports.messageText([
    ...message.chain, { type: 'reply', chain: [{ type: 'text', text: 'quoted' }] },
    { type: 'file', name: 'note.txt', file: 'private/path' }, { type: 'image', file: 'private/hash' },
  ], key => key), '**Raw text**\nquoted\nnote.txt\n[sessions.history.image]')
})

test('menus fit viewport, keyboard selection works, and quoting emits original message', async () => {
  const { state, events, context } = setup()
  const focused = []
  const items = [0, 1].map(index => ({ focus: () => focused.push(index) }))
  state.menu.value = { offsetWidth: 160, offsetHeight: 90, querySelector: () => items[0], querySelectorAll: () => items }
  await state.open(290, 190)
  assert.deepEqual({ ...state.position }, { x: 132, y: 102 })
  context.document.activeElement = items[0]
  state.onMenuKey({ key: 'ArrowDown', preventDefault() {} })
  assert.equal(focused.at(-1), 1)
  state.quote()
  assert.equal(state.opened.value, false)
  assert.deepEqual(events, [['reply', message]])
})

test('the composer attachment menu supports keyboard navigation, selection, and outside dismissal', async () => {
  const { state, events, context, mount, documentListeners } = setup(attachmentMenuCompiled, { disabled: false })
  const focused = []
  const items = [0, 1].map(index => ({ focus: () => focused.push(index) }))
  state.menu.value = { contains: node => items.includes(node), querySelector: () => items[0], querySelectorAll: () => items }
  state.trigger.value = { focus: () => focused.push('trigger') }
  mount()

  await state.toggle()
  assert.equal(state.open.value, true)
  assert.equal(focused.at(-1), 0)
  context.document.activeElement = items[0]
  state.onMenuKey({ key: 'ArrowDown', preventDefault() {} })
  assert.equal(focused.at(-1), 1)
  state.select('file')
  assert.equal(state.open.value, false)
  assert.deepEqual(events, [['select', 'file']])

  await state.toggle()
  state.close(true)
  await Vue.nextTick()
  assert.equal(focused.at(-1), 'trigger')
  await state.toggle()
  documentListeners.get('pointerdown')({ target: items[0] })
  assert.equal(state.open.value, true)
  documentListeners.get('pointerdown')({ target: {} })
  assert.equal(state.open.value, false)
})

test('long presses open menus while touch movement cancels them', () => {
  for (const moved of [true, false]) {
    const { state, fire } = setup()
    state.onPointerDown({ pointerType: 'touch', isPrimary: true, clientX: 20, clientY: 20 })
    if (moved) state.onPointerMove({ clientX: 20, clientY: 40 })
    fire()
    assert.equal(state.opened.value, !moved)
  }
})

test('clipboard failures are reported and disabled quoting does not emit', async () => {
  const { state, context, copied, notifications, errors, events } = setup(compiled, { message, disabled: true })
  await state.copy()
  assert.deepEqual(copied, ['**Raw text**'])
  const cause = new Error('Permission denied')
  context.navigator.clipboard.writeText = async () => { throw cause }
  await state.copy()
  assert.equal(notifications.at(-1)[0], 'webchat.copy_failed')
  assert.equal(errors[0][1], cause)
  state.quote()
  assert.equal(events.length, 0)
})

test('failed sends retain quote and reuse request ID; success clears only the submitted quote', async () => {
  const calls = []
  let fail = true
  const api = {
    sendWebChatMessage: async (...args) => {
      calls.push(args)
      if (fail) throw new Error('Network error')
      return { data: { status: 'sent' } }
    },
    getWebChat: async () => ({ data: { profile: null, config: {} } }),
  }
  const { state } = setup(viewCompiled, {}, api)
  state.profile.value = { nickname: 'Alice' }
  state.draft.value = 'Reply body'
  state.replyTarget.value = message
  await state.send()
  assert.equal(state.replyTarget.value.id, message.id)
  assert.equal(state.draft.value, 'Reply body')
  fail = false
  await state.send()
  assert.equal(calls[0][0], calls[1][0])
  assert.equal(calls[1][3], message.id)
  assert.equal(state.replyTarget.value, null)
  assert.equal(state.draft.value, '')
})


test('main chat only celebrates confirmed greetings with a five second cooldown', async () => {
  const calls = []
  let now = 10000
  const props = { showCelebration: true }
  const { state, context, deactivate, activate, events } = setup(viewCompiled, props, {
    sendWebChatMessage: async (...args) => {
      calls.push(args)
      if (calls.length === 1) throw new Error('Offline')
      return { data: { status: 'sent' } }
    },
    getWebChat: async () => ({ data: { profile: { nickname: 'Alice' } } }),
    getWebChatMessages: async () => ({ data: { messages: [] } }),
  })
  context.Date = { now: () => now }
  state.profile.value = { nickname: 'Alice' }
  async function send(text = '新年快乐！') {
    state.draft.value = text
    await state.send()
    return calls.at(-1)[4]
  }
  assert.equal(await send(), 'spring_fireworks')
  assert.equal(events.length, 0)
  assert.equal(await send(), 'spring_fireworks')
  assert.equal(calls[0][0], calls[1][0])
  assert.equal(calls[1][1], '新年快乐！')
  assert.deepEqual(events, [['greeting', now]])
  now += 4999
  assert.equal(await send(), undefined)
  now++
  assert.equal(await send('恭喜发财'), undefined)
  assert.equal(await send('祝你春节快乐🎆'), 'spring_fireworks')
  now += 5000
  assert.equal(await send('大家过年好'), 'spring_fireworks')
  deactivate()
  assert.deepEqual(events, [['greeting', 10000], ['greeting', 15000], ['greeting', 20000]])
  now += 5000
  assert.equal(await send(), undefined)
  props.showCelebration = false
  activate()
  assert.equal(await send(), undefined)
  props.showCelebration = true
  context.window.matchMedia = () => ({ matches: true })
  assert.equal(await send(), undefined)
})

test('long press consumes the synthetic click without opening the media underneath', () => {
  const { state, fire } = setup()
  state.onPointerDown({ pointerType: 'touch', isPrimary: true, clientX: 20, clientY: 20 })
  fire()
  let prevented = 0
  state.onClick({ preventDefault: () => prevented++, stopPropagation() {} })
  assert.equal(prevented, 1)
  state.onClick({ preventDefault: () => prevented++, stopPropagation() {} })
  assert.equal(prevented, 1)
})

test('HTTP clipboard fallback copies text and removes its temporary input', async () => {
  const { state, context, notifications } = setup()
  context.navigator.clipboard = undefined
  let selected = false, removed = false
  const input = { style: {}, focus: options => assert.equal(options.preventScroll, true), select: () => { selected = true }, remove: () => { removed = true } }
  context.document.createElement = () => input
  context.document.body = { appendChild() {} }
  context.document.execCommand = command => command === 'copy' && selected
  await state.copy()
  assert.equal(input.value, '**Raw text**')
  assert.equal(removed, true)
  assert.equal(notifications[0][0], 'webchat.copied')
})


test('copy and Escape restore focus without scrolling the bottom message', async () => {
  const { state } = setup()
  let scrollTop = 920
  const focused = []
  const bubble = { focus(options) {
    focused.push(options)
    if (!options?.preventScroll) scrollTop = 900
  } }
  state.trigger.value = { querySelector: () => bubble }
  await state.copy()
  assert.equal(scrollTop, 920)
  state.onMenuKey({ key: 'Escape', preventDefault() {}, stopPropagation() {} })
  assert.equal(scrollTop, 920)
  assert.equal(focused.length, 2)
  assert.ok(focused.every(options => options.preventScroll === true))
})


test('delete menu emits the selected message and respects disabled state', () => {
  for (const disabled of [false, true]) {
    const { state, events } = setup(compiled, { message, disabled })
    state.opened.value = true
    state.remove()
    assert.equal(events.length, disabled ? 0 : 1)
    if (!disabled) {
      assert.deepEqual(events[0], ['delete', message])
      assert.equal(state.opened.value, false)
    }
  }
})

test('deleting a message updates the list and quote only on success', async () => {
  for (const fail of [true, false]) {
    const calls = []
    const cause = new Error('Delete failed')
    const { state, notifications, errors } = setup(viewCompiled, {}, {
      deleteWebChatMessage: async id => { calls.push(id); if (fail) throw cause },
      getWebChat: async () => ({ data: { profile: null, config: {} } }),
    })
    const other = { ...message, id: 'other' }
    state.messages.value = [message, other]
    state.replyTarget.value = message
    state.requestDeleteMessage(message)
    assert.equal(calls.length, 0)
    assert.equal(state.messages.value.length, 2)
    await state.deleteMessage()
    assert.deepEqual(calls, [message.id])
    assert.equal(state.messages.value.length, fail ? 2 : 1)
    assert.equal(state.replyTarget.value?.id ?? null, fail ? message.id : null)
    assert.equal(state.deleting.value, false)
    assert.equal(notifications[0][0], fail ? 'webchat.error_delete_message' : 'webchat.message_deleted')
    if (fail) assert.equal(errors[0][1], cause)
  }
})


test('canceling message deletion keeps messages and makes no delete request', async () => {
  const calls = []
  const { state } = setup(viewCompiled, {}, {
    deleteWebChatMessage: async id => calls.push(id),
  })
  let opened = 0
  state.deleteMessageModalRef.value = { open: () => opened++ }
  state.messages.value = [message]
  state.requestDeleteMessage(message)
  assert.equal(opened, 1)
  assert.equal(state.messageToDelete.value.id, message.id)
  assert.equal(calls.length, 0)
  state.cancelDeleteMessage()
  await state.deleteMessage()
  assert.equal(state.messageToDelete.value, null)
  assert.equal(calls.length, 0)
  assert.equal(state.messages.value.length, 1)
})


test('registered document pointer listener preserves trigger long press and dismisses outside touches', () => {
  const { state, mount, documentListeners, fire } = setup()
  const child = {}, outside = {}
  state.trigger.value = { contains: target => target === child }
  mount()
  const event = { pointerType: 'touch', isPrimary: true, clientX: 20, clientY: 20, target: child }
  state.onPointerDown(event)
  documentListeners.get('pointerdown')(event)
  fire()
  assert.equal(state.opened.value, true)
  state.menu.value = { contains: target => target === child }
  documentListeners.get('pointerdown')({ target: child })
  assert.equal(state.opened.value, true)
  documentListeners.get('pointerdown')({ target: outside })
  assert.equal(state.opened.value, false)
  state.onPointerDown(event)
  documentListeners.get('pointerdown')({ target: outside })
  fire()
  assert.equal(state.opened.value, false)
})

test('registered resize listener closes menu without testing Window containment', () => {
  const { state, context, mount, documentListeners, windowListeners } = setup()
  const menuChild = {}, outside = {}
  state.menu.value = { contains: target => {
    if (target === context.window) throw new TypeError('Window is not a Node')
    return target === menuChild
  } }
  mount()
  state.opened.value = true
  documentListeners.get('scroll')({ type: 'scroll', target: menuChild })
  assert.equal(state.opened.value, true)
  windowListeners.get('resize')({ type: 'resize', target: context.window })
  assert.equal(state.opened.value, false)
  state.opened.value = true
  documentListeners.get('scroll')({ type: 'scroll', target: outside })
  assert.equal(state.opened.value, false)
})

test('media menus download the selected attachment and omit copy for voice and files', async () => {
  const clicks = []
  const target = (type, href = type) => ({
    closest: selector => selector === '[data-chat-media]' ? {
      getAttribute: name => name === 'data-chat-media' ? type : null,
      querySelector: query => {
        if (query === 'a[download][href]') return { href, click: () => clicks.push(href) }
        if (query === 'img' && ['image', 'sticker'].includes(type)) return {}
        return null
      },
    } : null,
  })
  const chain = [{ type: 'record' }, { type: 'file' }, { type: 'image' }, { type: 'image' }, { type: 'sticker' }, ...message.chain]
  const { state, fire } = setup(compiled, { message: { ...message, chain }, disabled: false })
  await state.open(0, 0, target('record'))
  assert.equal(state.canCopy.value, false)
  state.downloadMedia()
  assert.deepEqual(clicks, ['record'])
  assert.equal(state.opened.value, false)
  state.onPointerDown({ pointerType: 'touch', isPrimary: true, clientX: 1, clientY: 1, target: target('file') })
  fire()
  assert.equal(state.canCopy.value, false)
  state.downloadMedia()
  assert.deepEqual(clicks, ['record', 'file'])
  const first = target('image', 'blob:first')
  const second = target('image', 'blob:second')
  for (const image of [second, first, target('sticker')]) {
    await state.open(0, 0, image)
    assert.equal(state.canCopy.value, true)
    state.downloadMedia()
  }
  assert.deepEqual(clicks, ['record', 'file', 'blob:second', 'blob:first', 'sticker'])
  await state.open(0, 0)
  assert.equal(state.downloadLink.value, null)
  assert.equal(state.canCopy.value, true)
  for (const type of ['file', 'record']) {
    const single = setup(compiled, { message: { ...message, chain: [{ type }] }, disabled: false })
    await single.state.open(0, 0)
    assert.equal(single.state.canCopy.value, false)
  }
})

test('copy writes image pixels for photos and stickers without falling back to text', async () => {
  for (const type of ['image', 'sticker']) {
    const { state, context, copied, notifications } = setup(compiled, { message: { chain: [{ type }] }, disabled: false })
    const image = { decode: async () => {}, naturalWidth: 600, naturalHeight: 400 }
    const png = new Blob(['pixels'], { type: 'image/png' })
    const canvas = {
      getContext: () => ({ drawImage: source => assert.equal(source, image) }),
      toBlob: (done, mime) => { assert.equal(mime, 'image/png'); done(png) },
    }
    context.document.createElement = () => canvas
    context.ClipboardItem = class { constructor(data) { this.data = data } }
    let result
    context.navigator.clipboard.write = async ([item]) => { result = await item.data['image/png'] }
    await state.open(0, 0, { closest: () => ({
      getAttribute: () => type, querySelector: selector => selector === 'img' ? image : null,
    }) })
    await state.copy()
    assert.equal(result, png)
    assert.deepEqual([canvas.width, canvas.height], [600, 400])
    context.navigator.clipboard = undefined
    await state.copy()
    assert.equal(notifications.at(-1)[0], 'webchat.copy_failed')
    assert.deepEqual(copied, [])
  }
})

test('file labels preserve long extensions independently of the icon abbreviation', () => {
  const file = compile('../src/components/webchat/ChatFile.vue')
  for (const [name, suffix] of [['very-long-project-configuration.properties', '.properties'], ['archive.tar.gz', '.gz'], ['.env', '']]) {
    assert.equal(setup(file, { name }).state.extension.value, suffix)
  }
})

test('late finite duration enables seeking and subsequent updates do not decode again', () => {
  const voice = compile('../src/components/webchat/ChatVoice.vue')
  let reads = 0
  const blob = { size: 8, arrayBuffer: async () => { reads++; return new ArrayBuffer(8) } }
  const { state, context } = setup(voice, { blob })
  context.window.OfflineAudioContext = context.OfflineAudioContext = class {
    async decodeAudioData() { return { getChannelData: () => new Float32Array(40) } }
  }
  state.audio.value = { duration: Infinity }
  state.syncDuration()
  assert.equal(state.duration.value, 0)
  assert.equal(reads, 0)
  for (const seconds of [9, 9, 12]) {
    state.audio.value.duration = seconds
    state.syncDuration()
    assert.equal(state.duration.value, seconds)
  }
  state.seek({ target: { valueAsNumber: 10 } })
  assert.equal(state.audio.value.currentTime, 10)
  assert.equal(reads, 1)
})
