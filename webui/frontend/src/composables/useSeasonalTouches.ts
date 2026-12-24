import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useAppStore } from '@/stores/app'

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
  return { christmas, snow }
}
