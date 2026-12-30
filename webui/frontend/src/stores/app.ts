import { defineStore } from 'pinia'
import { ref } from 'vue'
import i18n from '@/i18n'

export const seasonalIntensities = ['gentle', 'standard', 'rich'] as const

function loadSeasonalTouches() {
  const enabled = (key: string) => localStorage.getItem(key) !== 'false'
  const intensity = localStorage.getItem('seasonal_intensity')
  return {
    seasonal_touches: enabled('seasonal_touches'),
    seasonal_intensity: seasonalIntensities.find(level => level === intensity) ?? 'standard',
    seasonal_theme: enabled('seasonal_theme'),
    seasonal_motion: enabled('seasonal_motion'),
    seasonal_composer: enabled('seasonal_composer'),
    winter_snow: enabled('winter_snow'),
    christmas_decorations: enabled('christmas_decorations'),
    new_year_decorations: enabled('new_year_decorations'),
    spring_festival_decorations: enabled('spring_festival_decorations'),
  }
}

const ALLOWED_THEMES = ['light', 'dark'] as const
const ALLOWED_LANGUAGES = ['en', 'zh'] as const
const ALLOWED_SIDEBAR_GROUP_STYLES = ['section', 'nested'] as const
type Theme = (typeof ALLOWED_THEMES)[number]
type Language = (typeof ALLOWED_LANGUAGES)[number]
type SidebarGroupStyle = (typeof ALLOWED_SIDEBAR_GROUP_STYLES)[number]

const THEME_TRANSITION_DURATION = 250
let themeTransitionTimer: number | undefined

function sanitizeTheme(value: string | null): Theme {
  return (ALLOWED_THEMES as readonly string[]).includes(value ?? '') ? (value as Theme) : 'light'
}

function getInitialTheme(): Theme {
  const storedTheme = localStorage.getItem('theme')
  if ((ALLOWED_THEMES as readonly string[]).includes(storedTheme ?? '')) {
    return storedTheme as Theme
  }

  return window.matchMedia?.('(prefers-color-scheme: dark)')?.matches ? 'dark' : 'light'
}

function sanitizeLanguage(value: string | null): Language {
  return (ALLOWED_LANGUAGES as readonly string[]).includes(value ?? '')
    ? (value as Language)
    : 'en'
}

function sanitizeSidebarGroupStyle(value: string | null): SidebarGroupStyle {
  return (ALLOWED_SIDEBAR_GROUP_STYLES as readonly string[]).includes(value ?? '')
    ? (value as SidebarGroupStyle)
    : 'section'
}

export const useAppStore = defineStore('app', () => {
  const theme = ref<Theme>(getInitialTheme())
  const language = ref<Language>(sanitizeLanguage(localStorage.getItem('language')))
  const sidebarGroupStyle = ref<SidebarGroupStyle>(sanitizeSidebarGroupStyle(localStorage.getItem('sidebar_group_style')))
  const sidebarCollapsedIcons = ref(localStorage.getItem('sidebar_collapsed_icons') !== 'false')

  const seasonal = ref(loadSeasonalTouches())

  const isDark = ref(theme.value === 'dark')
  const isThemeTransitioning = ref(false)

  function clearThemeTransition(root: HTMLElement) {
    if (themeTransitionTimer !== undefined) {
      window.clearTimeout(themeTransitionTimer)
      themeTransitionTimer = undefined
    }
    root.classList.remove('theme-transition')
    isThemeTransitioning.value = false
  }

  function setTheme(newTheme: string, animate = false) {
    const root = document.documentElement
    const prefersReducedMotion = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ?? true
    const shouldAnimate = animate && !prefersReducedMotion
    if (shouldAnimate && isThemeTransitioning.value) {
      return false
    }
    if (!shouldAnimate) {
      clearThemeTransition(root)
    }

    const validated = sanitizeTheme(newTheme)
    theme.value = validated
    isDark.value = validated === 'dark'
    localStorage.setItem('theme', validated)

    if (shouldAnimate) {
      isThemeTransitioning.value = true
      root.classList.add('theme-transition')
      // Ensure the browser applies the transition before changing theme colors.
      void root.offsetWidth
    }

    if (validated === 'dark') {
      root.classList.add('dark')
    } else {
      root.classList.remove('dark')
    }

    if (shouldAnimate) {
      themeTransitionTimer = window.setTimeout(() => {
        clearThemeTransition(root)
      }, THEME_TRANSITION_DURATION)
    }

    return true
  }

  function toggleTheme() {
    return setTheme(isDark.value ? 'light' : 'dark', true)
  }

  function setLanguage(lang: string) {
    const validated = sanitizeLanguage(lang)
    language.value = validated
    localStorage.setItem('language', validated)
    i18n.global.locale.value = validated
  }

  function setSidebarGroupStyle(style: string) {
    const validated = sanitizeSidebarGroupStyle(style)
    localStorage.setItem('sidebar_group_style', validated)
    sidebarGroupStyle.value = validated
  }

  function setSidebarCollapsedIcons(show: boolean) {
    localStorage.setItem('sidebar_collapsed_icons', String(show))
    sidebarCollapsedIcons.value = show
  }

  function setSeasonalTouches(effects: ReturnType<typeof loadSeasonalTouches>) {
    for (const [key, value] of Object.entries(effects)) {
      localStorage.setItem(key, String(value))
    }
    seasonal.value = { ...effects }
  }

  // Theme side effects are applied by App.vue on mount via
  // appStore.setTheme(appStore.theme); the store only holds validated state
  // so we don't double-write to the DOM and localStorage on creation.

  return {
    theme,
    language,
    sidebarGroupStyle,
    sidebarCollapsedIcons,
    seasonal,
    setSeasonalTouches,
    isDark,
    setTheme,
    toggleTheme,
    setLanguage,
    setSidebarGroupStyle,
    setSidebarCollapsedIcons,
  }
})
