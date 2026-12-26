import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useAppStore } from '@/stores/app'

const lunar = new Intl.DateTimeFormat('en-u-ca-chinese', { month: 'numeric', day: 'numeric' })

function isSpringFestival(date: Date) {
  const year = date.getFullYear()
  const month = date.getMonth()
  const day = date.getDate()
  if (month > 2) return false
  // Some ICU versions put the 2027 new moon a day late.
  if (year === 2027) return month === 1 && day >= 5 && day <= 20
  if (lunar.resolvedOptions().calendar !== 'chinese') return false
  // Tomorrow is in the first 16 lunar days from New Year's Eve through Lantern Festival.
  const parts = lunar.formatToParts(new Date(year, month, day + 1, 12))
  return parts.some(p => p.type === 'month' && p.value === '1')
    && parts.some(p => p.type === 'day' && Number(p.value) <= 16)
}

export function useSeasonalAppearance() {
  const app = useAppStore()
  const density = computed(() => ({ gentle: 0.5, standard: 1, rich: 1.5 })[app.seasonal.seasonal_intensity])
  const still = computed(() => !app.seasonal.seasonal_motion)
  return { density, still }
}

export function useSeasonalTouches() {
  const app = useAppStore()
  const today = ref(new Date())
  const visible = ref(!document.hidden)
  let timer: number | undefined

  function refresh() {
    window.clearTimeout(timer)
    visible.value = !document.hidden
    if (!visible.value) return

    const now = new Date()
    today.value = now
    const midnight = new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1)
    timer = window.setTimeout(refresh, midnight.getTime() - now.getTime())
  }

  onMounted(() => {
    refresh()
    document.addEventListener('visibilitychange', refresh)
  })
  onUnmounted(() => {
    window.clearTimeout(timer)
    document.removeEventListener('visibilitychange', refresh)
  })

  const enabled = computed(() => app.seasonal.seasonal_touches)
  const christmas = computed(() => {
    const date = today.value
    return enabled.value && app.seasonal.christmas_decorations && date.getMonth() === 11 && date.getDate() >= 20 && date.getDate() <= 26
  })
  const snow = computed(() => enabled.value && visible.value && app.seasonal.winter_snow && [11, 0, 1].includes(today.value.getMonth()))
  const composerSnow = computed(() => snow.value && app.seasonal.seasonal_composer)
  const inNewYear = computed(() => {
    if (!enabled.value || !app.seasonal.new_year_decorations) return false
    const date = today.value
    return (date.getMonth() === 11 && date.getDate() === 31)
      || (date.getMonth() === 0 && date.getDate() <= 3)
  })
  const inSpringFestival = computed(() => enabled.value && app.seasonal.spring_festival_decorations && isSpringFestival(today.value))
  const newYear = computed(() => visible.value && inNewYear.value)
  const springFestival = computed(() => visible.value && inSpringFestival.value)
  const holidayAccent = computed(() =>
    app.seasonal.seasonal_theme && (inNewYear.value || inSpringFestival.value) ? 'red' : null
  )
  return { christmas, snow, composerSnow, newYear, springFestival, holidayAccent }
}
