export interface PluginWebUITheme {
  light: Record<string, string>
  dark: Record<string, string>
}

/** Apply server-owned overrides without changing the built-in theme tokens. */
export function applyPluginTheme(style: HTMLStyleElement, theme: PluginWebUITheme) {
  const rules = (['light', 'dark'] as const).map(mode => {
    const declarations = Object.entries(theme[mode]).map(([name, value]) => {
      if (!/^--[a-z][a-z0-9-]*$/.test(name) || typeof value !== 'string' ||
          !value.trim() || /[;{}<>]|\/\*|!\s*important|url\s*\(/i.test(value)) {
        throw new Error(`Invalid plugin theme token: ${name}`)
      }
      return `${name}:${value};`
    }).join('')
    const selector = mode === 'dark' ? ':root:root.dark' : ':root:root:not(.dark)'
    return `${selector}{${declarations}}`
  }).join('\n')
  if (style.textContent !== rules) style.textContent = rules
}
