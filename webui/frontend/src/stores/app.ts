import { defineStore } from 'pinia'
import { ref } from 'vue'
import i18n from '@/i18n'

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

  const christmasDecorations = ref(localStorage.getItem('christmas_decorations') !== 'false')
  const newYearDecorations = ref(localStorage.getItem('new_year_decorations') !== 'false')
  const springFestivalDecorations = ref(localStorage.getItem('spring_festival_decorations') !== 'false')
  const winterSnow = ref(localStorage.getItem('winter_snow') !== 'false')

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

  function setSeasonalTouches(effects: {
    christmas_decorations: boolean
    winter_snow: boolean
    new_year_decorations: boolean
    spring_festival_decorations: boolean
  }) {
    const { christmas_decorations: christmas, winter_snow: snow } = effects
    localStorage.setItem('new_year_decorations', String(effects.new_year_decorations))
    localStorage.setItem('spring_festival_decorations', String(effects.spring_festival_decorations))
    newYearDecorations.value = effects.new_year_decorations
    springFestivalDecorations.value = effects.spring_festival_decorations
    localStorage.setItem('christmas_decorations', String(christmas))
    localStorage.setItem('winter_snow', String(snow))
    christmasDecorations.value = christmas
    winterSnow.value = snow
  }

  // Theme side effects are applied by App.vue on mount via
  // appStore.setTheme(appStore.theme); the store only holds validated state
  // so we don't double-write to the DOM and localStorage on creation.

  return {
    theme,
    language,
    sidebarGroupStyle,
    sidebarCollapsedIcons,
    christmasDecorations,
    newYearDecorations,
    springFestivalDecorations,
    winterSnow,
    setSeasonalTouches,
    isDark,
    setTheme,
    toggleTheme,
    setLanguage,
    setSidebarGroupStyle,
    setSidebarCollapsedIcons,
  }
})
