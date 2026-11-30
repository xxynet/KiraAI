import { onMounted, onUnmounted } from 'vue'
import apiClient from '@/api/client'
import { applyPluginTheme, type PluginWebUITheme } from '@/pluginTheme'

export function usePluginTheme() {
  let active = false
  let timer: ReturnType<typeof setTimeout> | undefined
  let controller: AbortController | undefined
  const style = document.createElement('style')
  style.id = 'kira-plugin-theme'

  async function refresh() {
    controller = new AbortController()
    try {
      const { data } = await apiClient.get<PluginWebUITheme>('/plugins/webui/theme', {
        signal: controller.signal,
        timeout: 10000,
      })
      if (active) applyPluginTheme(style, data)
    } catch (error) {
      if (active) console.error('Failed to synchronize plugin WebUI theme:', error)
    } finally {
      if (active) timer = setTimeout(refresh, 2000)
    }
  }

  onMounted(() => {
    active = true
    document.head.appendChild(style)
    void refresh()
  })
  onUnmounted(() => {
    active = false
    clearTimeout(timer)
    controller?.abort()
    style.remove()
  })
}
