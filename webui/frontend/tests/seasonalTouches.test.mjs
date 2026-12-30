import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import { runInNewContext } from 'node:vm'
import { computed, ref } from 'vue'
import { createPinia, defineStore } from 'pinia'
import ts from 'typescript'

function compile(path) {
  const source = readFileSync(new URL(path, import.meta.url), 'utf8')
  return ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
  }).outputText
}

const outputText = compile('../src/composables/useSeasonalTouches.ts')
const storeCode = compile('../src/stores/app.ts')

function loadStore(storage) {
  const exports = {}
  runInNewContext(storeCode, {
    exports, window: {},
    localStorage: {
      getItem: key => storage.get(key) ?? null,
      setItem: (key, value) => storage.set(key, value),
    },
    require: id => ({ vue: { ref }, pinia: { defineStore }, '@/i18n': {} })[id],
  })
  return exports.useAppStore(createPinia())
}

function setup(date) {
  const app = loadStore(new Map())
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
  const { christmas, snow, newYear, springFestival, composerSnow, countdown, fireworks, holidayAccent } = exports.useSeasonalTouches({ trackMidnight: true })
  return {
    app, document, countdown, fireworks, holidayAccent, newYear, springFestival, composerSnow, ...exports.useSeasonalAppearance(),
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
  ui.app.seasonal.winter_snow = false
  assert.deepEqual(ui.state(), [true, false])
  ui.app.seasonal.christmas_decorations = false
  assert.deepEqual(ui.state(), [false, false])
  ui.app.seasonal.winter_snow = true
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
  ui.app.seasonal.new_year_decorations = false
  assert.equal(ui.newYear.value, false)
  assert.deepEqual(ui.state(), [false, true])
  ui.app.seasonal.new_year_decorations = true
  ui.tick(new Date(2027, 0, 4))
  assert.equal(ui.newYear.value, false)
  ui.dispose()
})

test('Spring Festival follows lunar dates from eve through day fifteen', () => {
  for (const [year, month, day] of [[2025, 0, 29], [2026, 1, 17], [2027, 1, 6], [2028, 0, 26]]) {
    const ui = setup(new Date(year, month, day - 2))
    assert.equal(ui.springFestival.value, false)
    ui.app.seasonal.winter_snow = false
    for (let offset = -1; offset <= 14; offset++) {
      ui.tick(new Date(year, month, day + offset))
      assert.equal(ui.springFestival.value, true, year + '/' + offset)
      assert.equal(ui.newYear.value, false)
    }
    ui.app.seasonal.spring_festival_decorations = false
    assert.equal(ui.springFestival.value, false)
    ui.app.seasonal.spring_festival_decorations = true
    ui.visibility(true, new Date(year, month, day))
    assert.equal(ui.springFestival.value, false)
    ui.visibility(false, new Date(year, month, day + 15))
    assert.equal(ui.springFestival.value, false)
    ui.dispose()
  }
})

test('master switch gates every season without clearing individual choices', () => {
  const ui = setup(new Date(2026, 11, 24))
  ui.app.seasonal.seasonal_touches = false
  assert.deepEqual(ui.state(), [false, false])
  assert.equal(ui.composerSnow.value, false)
  ui.tick(new Date(2027, 0, 1))
  assert.equal(ui.newYear.value, false)
  ui.tick(new Date(2027, 1, 6))
  assert.equal(ui.springFestival.value, false)
  ui.app.seasonal.seasonal_touches = true
  assert.equal(ui.springFestival.value, true)
  assert.equal(ui.composerSnow.value, true)
  ui.app.seasonal.seasonal_composer = false
  assert.equal(ui.composerSnow.value, false)
  assert.deepEqual(ui.state(), [false, true])
  ui.dispose()
})

test('saved preferences update the appearance without applying unsaved edits', () => {
  const ui = setup(new Date(2026, 11, 24))
  const draft = { ...ui.app.seasonal, seasonal_motion: false, seasonal_intensity: 'gentle' }
  assert.equal(ui.density.value, 1)
  assert.equal(ui.still.value, false)
  ui.app.setSeasonalTouches(draft)
  draft.seasonal_intensity = 'rich'
  assert.equal(ui.density.value, 0.5)
  assert.equal(ui.still.value, true)
  assert.deepEqual(ui.state(), [true, true])
  ui.app.setSeasonalTouches(draft)
  assert.equal(ui.density.value, 1.5)
  ui.dispose()
})

test('old choices survive reload and unknown intensity defaults to standard', () => {
  const storage = new Map([['winter_snow', 'false'], ['seasonal_intensity', 'invalid']])
  const app = loadStore(storage)
  assert.equal(app.seasonal.seasonal_intensity, 'standard')
  assert.equal(app.seasonal.winter_snow, false)
  const saved = { ...app.seasonal, seasonal_touches: false, seasonal_intensity: 'rich',
    seasonal_composer: false, seasonal_motion: false, seasonal_theme: false }
  app.setSeasonalTouches(saved)
  assert.deepEqual({ ...loadStore(storage).seasonal }, saved)
})

test('holiday accent follows each festival and saved switches independently of animations', () => {
  const ui = setup(new Date(2026, 11, 24))
  assert.equal(ui.holidayAccent.value, null)
  ui.app.seasonal.seasonal_motion = false
  ui.tick(new Date(2026, 11, 31))
  assert.equal(ui.holidayAccent.value, 'red')
  ui.app.seasonal.new_year_decorations = false
  assert.equal(ui.holidayAccent.value, null)
  ui.app.seasonal.new_year_decorations = true
  ui.visibility(true, new Date(2027, 0, 1))
  assert.equal(ui.holidayAccent.value, 'red')
  ui.visibility(false, new Date(2027, 0, 4))
  assert.equal(ui.holidayAccent.value, null)
  ui.tick(new Date(2027, 1, 5))
  for (const key of ['seasonal_theme', 'seasonal_touches', 'spring_festival_decorations']) {
    assert.equal(ui.holidayAccent.value, 'red')
    ui.app.seasonal[key] = false
    assert.equal(ui.holidayAccent.value, null)
    assert.equal(ui.springFestival.value, key === 'seasonal_theme')
    ui.app.seasonal[key] = true
  }
  ui.tick(new Date(2027, 1, 21))
  assert.equal(ui.holidayAccent.value, null)
  ui.dispose()
})

test('fireworks straddle lunar midnight only, including the corrected 2027 date', () => {
  for (const [year, month, day] of [[2025, 0, 29], [2026, 1, 17], [2027, 1, 6], [2028, 0, 26]]) {
    const midnight = new Date(year, month, day).getTime()
    const ui = setup(new Date(midnight - 2000))
    assert.equal(ui.fireworks.value, null)
    assert.equal(ui.timer().delay, 1000)
    ui.tick(new Date(midnight - 1000))
    assert.equal(ui.fireworks.value, midnight)
    assert.equal(ui.timer().delay, 1000)
    ui.tick(new Date(midnight))
    assert.equal(ui.fireworks.value, midnight)
    assert.equal(ui.timer().delay, 12000)
    ui.visibility(true, new Date(midnight + 3000))
    assert.equal(ui.fireworks.value, null)
    ui.visibility(false, new Date(midnight + 9500))
    assert.equal(ui.fireworks.value, midnight)
    assert.equal(ui.timer().delay, 2500)
    ui.tick(new Date(midnight + 12000))
    assert.equal(ui.fireworks.value, null)
    ui.tick(new Date(year, month, day + 1))
    assert.equal(ui.fireworks.value, null)
    ui.dispose()
  }
})

test('midnight fireworks respect motion and festival switches independently of accent and snow', () => {
  const ui = setup(new Date(2027, 0, 1))
  assert.equal(ui.fireworks.value, null)
  const start = new Date(2027, 1, 6)
  ui.tick(start)
  ui.app.seasonal.seasonal_theme = false
  ui.app.seasonal.winter_snow = false
  for (const key of ['seasonal_touches', 'spring_festival_decorations', 'seasonal_motion']) {
    ui.app.seasonal[key] = false
    assert.equal(ui.fireworks.value, null)
    ui.app.seasonal[key] = true
    assert.equal(ui.fireworks.value, start.getTime())
  }
  ui.dispose()
})

test('countdown stays aligned to lunar midnight across late ticks and visibility changes', () => {
  const midnight = new Date(2027, 1, 6).getTime()
  const ui = setup(new Date(midnight - 15000))
  assert.equal(ui.countdown.value, 0)
  assert.equal(ui.timer().delay, 5000)
  ui.tick(new Date(midnight - 10000))
  assert.equal(ui.countdown.value, 10)
  assert.equal(ui.timer().delay, 1000)
  ui.tick(new Date(midnight - 8750))
  assert.equal(ui.countdown.value, 9)
  assert.equal(ui.timer().delay, 750)
  ui.visibility(true, new Date(midnight - 8000))
  assert.equal(ui.countdown.value, 0)
  ui.visibility(false, new Date(midnight - 3400))
  assert.equal(ui.countdown.value, 4)
  assert.equal(ui.timer().delay, 400)
  for (const key of ['seasonal_touches', 'spring_festival_decorations', 'seasonal_motion']) {
    ui.app.seasonal[key] = false
    assert.equal(ui.countdown.value, 0)
    ui.app.seasonal[key] = true
  }
  for (const second of [3, 2, 1, 0]) {
    ui.tick(new Date(midnight - second * 1000))
    assert.equal(ui.countdown.value, second)
    assert.equal(ui.fireworks.value, second <= 1 ? midnight : null)
  }
  ui.dispose()
})
