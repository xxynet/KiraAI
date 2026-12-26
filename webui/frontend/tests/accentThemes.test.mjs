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
