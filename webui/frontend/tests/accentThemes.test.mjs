import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import postcss from 'postcss'
import colors from 'tailwindcss/colors.js'

const rules = new Map()
for (const file of ['tokens', 'accent-themes']) {
  const css = readFileSync(new URL('../src/assets/' + file + '.css', import.meta.url), 'utf8')
  postcss.parse(css).walkRules(rule => {
    const values = rules.get(rule.selector) ?? {}
    rule.walkDecls(({ prop, value }) => { values[prop] = value })
    rules.set(rule.selector, values)
  })
}

function resolve(value, tokens) {
  return value.replace(/var\((--[\w-]+)\)/g, (_, name) => resolve(tokens[name], tokens))
}

test('accent presets leave sidebar dividers at their base color', () => {
  const css = readFileSync(new URL('../src/assets/accent-themes.css', import.meta.url), 'utf8')
  postcss.parse(css).walkDecls(/^--color-sidebar-(accent-)?border$/, decl => {
    assert.fail('Unexpected sidebar divider override: ' + decl.toString())
  })
})

test('default action colors preserve the original light and dark utility shades', () => {
  const light = rules.get(':root')
  const dark = { ...light, ...rules.get(':root.dark') }
  for (const tokens of [light, dark]) {
    for (const shade of [300, 400, 500, 600, 700, 800, 900]) {
      assert.equal(resolve(tokens['--accent-' + shade], tokens), colors.blue[shade])
    }
    assert.equal(resolve(rules.get('.text-action').color, tokens), colors.blue[tokens === dark ? 400 : 600])
  }
  for (const [name, lightShade, darkShade, opacity] of [
    ['subtle', 50, 900, 20],
    ['soft', 50, 900, 30],
    ['highlight', 100, 500, 20],
  ]) {
    const bg = rules.get('.bg-action-' + name)['background-color']
    assert.equal(resolve(bg, light), colors.blue[lightShade])
    assert.equal(resolve(bg, dark), 'color-mix(in srgb, ' + colors.blue[darkShade] + ' ' + opacity + '%, transparent)')
  }
})

test('every preset supplies the full set of accent shades', () => {
  for (const name of ['blue', 'green', 'violet', 'pink', 'orange', 'teal', 'red']) {
    const palette = rules.get(':root[data-accent-theme="' + name + '"]')
    const expected = colors[name === 'green' ? 'emerald' : name]
    for (const shade of [50, 100, 300, 400, 500, 600, 700, 800, 900]) {
      assert.equal(palette['--accent-' + shade], expected[shade], name + ' ' + shade)
    }
  }
})

function rgb(hex) {
  if (hex === 'white' || hex === '#fff') return [255, 255, 255]
  assert.match(hex, /^#[0-9a-f]{6}$/i)
  return hex.slice(1).match(/../g).map(channel => Number.parseInt(channel, 16))
}

function luminance(channels) {
  return channels.reduce((sum, channel, index) => {
    const value = channel / 255
    const linear = value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4
    return sum + linear * [0.2126, 0.7152, 0.0722][index]
  }, 0)
}

function assertContrast(foreground, background, label) {
  const a = luminance(foreground) + 0.05
  const b = luminance(background) + 0.05
  const ratio = Math.max(a / b, b / a)
  assert.ok(ratio >= 4.5, label + ' contrast ' + ratio.toFixed(3))
}

test('preset action text stays readable on tags, queue panels and page surfaces', () => {
  for (const [selector, palette] of rules) {
    if (!selector.startsWith(':root[data-accent-theme="')) continue
    for (const dark of [false, true]) {
      const tokens = {
        ...rules.get(':root'),
        ...(dark && rules.get(':root.dark')),
        ...palette,
        ...rules.get(':root[data-accent-theme]'),
        ...(dark && rules.get(':root.dark[data-accent-theme]')),
      }
      const label = selector + (dark ? ' dark' : ' light')
      const action = rgb(resolve(rules.get('.text-action').color, tokens))
      const surface = rgb(dark ? colors.gray[800] : colors.white)
      const soft = resolve(rules.get('.bg-action-soft')['background-color'], tokens)
      const mix = soft.match(/^color-mix\(in srgb, (#[\da-f]+) (\d+)%, transparent\)$/)
      const tag = mix
        ? rgb(mix[1]).map((channel, i) => surface[i] + (channel - surface[i]) * Number(mix[2]) / 100)
        : rgb(soft)
      const queue = dark
        ? rgb(colors.blue[900]).map((channel, i) => surface[i] * 0.8 + channel * 0.2)
        : rgb(colors.blue[50])
      assertContrast(action, tag, label + ' tag')
      assertContrast(action, queue, label + ' queue')
      assertContrast(action, rgb(tokens['--color-page']), label + ' page')
      assertContrast(rgb(tokens['--color-button-primary-text']), rgb(resolve(tokens['--color-button-primary-bg'], tokens)), label + ' primary')
      for (const status of ['info', 'danger']) {
        const key = '--color-' + status + '-text'
        assert.equal(tokens[key], rules.get(dark ? ':root.dark' : ':root')[key])
      }
    }
  }
})

test('plugin loading and permission states stay independent of accent presets', () => {
  const card = readFileSync(new URL('../src/components/common/PluginCard.vue', import.meta.url), 'utf8')
  const view = readFileSync(new URL('../src/views/PluginView.vue', import.meta.url), 'utf8')
  assert.match(card, /class="text-status-info">[^<]*plugin\.status_loading/)
  assert.match(view, /resource\.mode === option\.mode \? option\.selected/)
  assert.match(view, /mode: 'global', [^}]*selected: '[^']*bg-status-success-soft text-green-800/)
  assert.match(view, /mode: 'allow', [^}]*selected: '[^']*bg-status-info-soft text-blue-800/)
  assert.match(view, /mode: 'deny', [^}]*selected: '[^']*bg-red-100 text-red-800/)
})
