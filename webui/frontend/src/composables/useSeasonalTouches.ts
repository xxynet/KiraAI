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

  const christmas = computed(() => {
    const date = today.value
    return app.christmasDecorations && date.getMonth() === 11 && date.getDate() >= 20 && date.getDate() <= 26
  })
  const snow = computed(() => visible.value && app.winterSnow && [11, 0, 1].includes(today.value.getMonth()))
  const newYear = computed(() => {
    if (!visible.value || !app.newYearDecorations) return false
    const date = today.value
    return (date.getMonth() === 11 && date.getDate() === 31)
      || (date.getMonth() === 0 && date.getDate() <= 3)
  })
  const springFestival = computed(() => visible.value && app.springFestivalDecorations && isSpringFestival(today.value))
  return { christmas, snow, newYear, springFestival }
}
