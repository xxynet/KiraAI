import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import { runInNewContext } from 'node:vm'
import { computed, reactive, ref } from 'vue'
import ts from 'typescript'

const source = readFileSync(new URL('../src/composables/useSeasonalTouches.ts', import.meta.url), 'utf8')
const { outputText } = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
})

function setup(date) {
  const app = reactive({ christmasDecorations: true, winterSnow: true, newYearDecorations: true, springFestivalDecorations: true })
  let unmount, refresh, timeout
  const document = {
    hidden: false,
    addEventListener(_, fn) { refresh = fn },
    removeEventListener(_, fn) { assert.equal(fn, refresh); refresh = undefined },
  }
  const window = {
    setTimeout(fn, delay) { timeout = { fn, delay }; return 1 },
    clearTimeout() { timeout = undefined },
  }
  const exports = {}
  runInNewContext(outputText, {
    document, window, exports,
    Date: class extends Date {
      constructor(...args) { super(...(args.length ? args : [date.getTime()])) }
    },
    require: id => id === 'vue'
      ? { computed, ref, onMounted: fn => fn(), onUnmounted: fn => { unmount = fn } }
      : { useAppStore: () => app },
  })
  const { christmas, snow, newYear, springFestival } = exports.useSeasonalTouches()
  return {
    app, document, newYear, springFestival,
    state: () => [christmas.value, snow.value],
    tick(next) { date = next; timeout.fn() },
    visibility(hidden, next) { date = next; document.hidden = hidden; refresh() },
    timer: () => timeout,
    dispose() { unmount(); assert.equal(timeout, undefined); assert.equal(refresh, undefined) },
  }
}

test('local midnight updates Christmas and winter independently, including leap day', () => {
  const ui = setup(new Date(2023, 10, 30, 23, 59, 59))
  assert.deepEqual(ui.state(), [false, false])
  assert.equal(ui.timer().delay, 1000)
  for (const [month, day, christmas, snow] of [
    [11, 1, false, true], [11, 19, false, true], [11, 20, true, true],
    [11, 26, true, true], [11, 27, false, true], [12, 1, false, true],
    [13, 29, false, true], [14, 1, false, false],
  ]) {
    ui.tick(new Date(2023, month, day))
    assert.deepEqual(ui.state(), [christmas, snow])
  }
  ui.dispose()
})

test('each preference can be disabled without affecting the other', () => {
  const ui = setup(new Date(2026, 11, 24))
  ui.app.winterSnow = false
  assert.deepEqual(ui.state(), [true, false])
  ui.app.christmasDecorations = false
  assert.deepEqual(ui.state(), [false, false])
  ui.app.winterSnow = true
  assert.deepEqual(ui.state(), [false, true])
  ui.dispose()
})

test('hidden tabs stop snow and refresh the date when visible again', () => {
  const ui = setup(new Date(2026, 11, 25))
  ui.visibility(true, new Date(2026, 11, 25))
  assert.deepEqual(ui.state(), [true, false])
  assert.equal(ui.timer(), undefined)
  ui.visibility(false, new Date(2027, 0, 1))
  assert.deepEqual(ui.state(), [false, true])
  ui.dispose()
})

test('New Year decorations appear from Dec 31 through Jan 3', () => {
  const ui = setup(new Date(2026, 11, 30))
  assert.equal(ui.newYear.value, false)
  for (const day of [31, 32, 34]) {
    ui.tick(new Date(2026, 11, day))
    assert.equal(ui.newYear.value, true)
    assert.equal(ui.springFestival.value, false)
  }
  ui.app.newYearDecorations = false
  assert.equal(ui.newYear.value, false)
  assert.deepEqual(ui.state(), [false, true])
  ui.app.newYearDecorations = true
  ui.tick(new Date(2027, 0, 4))
  assert.equal(ui.newYear.value, false)
  ui.dispose()
})

test('Spring Festival follows lunar dates from eve through day fifteen', () => {
  for (const [year, month, day] of [[2025, 0, 29], [2026, 1, 17], [2027, 1, 6], [2028, 0, 26]]) {
    const ui = setup(new Date(year, month, day - 2))
    assert.equal(ui.springFestival.value, false)
    ui.app.winterSnow = false
    for (let offset = -1; offset <= 14; offset++) {
      ui.tick(new Date(year, month, day + offset))
      assert.equal(ui.springFestival.value, true, year + '/' + offset)
      assert.equal(ui.newYear.value, false)
    }
    ui.app.springFestivalDecorations = false
    assert.equal(ui.springFestival.value, false)
    ui.app.springFestivalDecorations = true
    ui.visibility(true, new Date(year, month, day))
    assert.equal(ui.springFestival.value, false)
    ui.visibility(false, new Date(year, month, day + 15))
    assert.equal(ui.springFestival.value, false)
    ui.dispose()
  }
})
