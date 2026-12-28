import { reactive } from 'vue'
import { useI18n } from 'vue-i18n'
import { updateAdapter } from '@/api/adapter'
import type { AdapterResponse } from '@/types'
import { useLocalized } from '@/composables/useLocalized'
import { notify } from '@/composables/useNotification'
import { useTheme } from '@/composables/useTheme'

export function useAdapterList(onUpdated: (adapter: AdapterResponse) => void | Promise<void>) {
  const { t } = useI18n()
  const { localize } = useLocalized()
  const { isDark } = useTheme()
  const updating = reactive(new Set<string>())

  function adapterIcon(adapter: AdapterResponse) {
    return (isDark.value && adapter.platform_icon_dark) || adapter.platform_icon || undefined
  }

  function platformName(adapter: AdapterResponse) {
    return localize({
      display_name: adapter.platform_display_name,
      locales: adapter.platform_locales,
    }, 'display_name', adapter.platform)
  }

  async function toggleStatus(adapter: AdapterResponse, enabled: boolean) {
    if (updating.has(adapter.id)) return
    updating.add(adapter.id)
    try {
      const { data } = await updateAdapter(adapter.id, {
        name: adapter.name,
        platform: adapter.platform,
        status: enabled ? 'active' : 'inactive',
        description: adapter.description || '',
        config: adapter.config || {},
      })
      await onUpdated(data)
      if (enabled && data.error) notify(data.error.message, 'error')
      else notify(t('adapter.status_updated'), 'success')
    } catch (error) {
      const detail = error instanceof Error ? error.message : String(error)
      notify(t('adapter.status_update_failed') + ': ' + detail, 'error')
    } finally {
      updating.delete(adapter.id)
    }
  }

  return { adapterIcon, platformName, updating, toggleStatus }
}
