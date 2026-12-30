export interface PluginWebUITheme {
  light: Record<string, string>
  dark: Record<string, string>
}

function isValidThemeValue(value: string): boolean {
  if (!value.trim() || /[;{}<>\\\x00-\x1f\x7f]|\/\*|\*\/|!\s*important|url\s*\(/i.test(value)) {
    return false
  }
  const closing: string[] = []
  let quote: string | null = null
  for (const char of value) {
    if (quote) {
      if (char === quote) quote = null
    } else if (char === '"' || char === "'") {
      quote = char
    } else if (char === '(' || char === '[') {
      closing.push(char === '(' ? ')' : ']')
    } else if ((char === ')' || char === ']') && closing.pop() !== char) {
      return false
    }
  }
  return closing.length === 0 && quote === null
}

/** Apply server-owned overrides without changing the built-in theme tokens. */
export function applyPluginTheme(style: HTMLStyleElement, theme: PluginWebUITheme) {
  const variants = (['light', 'dark'] as const).map(mode => {
    const declarations = Object.entries(theme[mode]).map(([name, value]) => {
      if (!/^--[a-z][a-z0-9-]*$/.test(name) || typeof value !== 'string' ||
          !isValidThemeValue(value)) {
        throw new Error(`Invalid plugin theme token: ${name}`)
      }
      return `${name}:${value};`
    }).join('')
    const selector = mode === 'dark' ? ':root:root.dark' : ':root:root:not(.dark)'
    return `${selector}{${declarations}}`
  }).join('\n')
  const rules = '@layer pluginTheme{' + variants + '}'
  if (style.textContent !== rules) style.textContent = rules
}
