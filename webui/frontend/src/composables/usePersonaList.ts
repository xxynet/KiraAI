import { onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { getPersonas } from '@/api/persona'
import type { PersonaResponse } from '@/types'
import { notify } from '@/composables/useNotification'

export function usePersonaList() {
  const { t } = useI18n()
  const personas = ref<PersonaResponse[]>([])
  const loading = ref(false)
  const failed = ref(false)

  function formatLabel(fmt: string) {
    const map: Record<string, string> = {
      text: t('persona.format_text'),
      markdown: t('persona.format_markdown'),
      json: t('persona.format_json'),
      yaml: t('persona.format_yaml'),
    }
    return map[fmt] || fmt
  }

  async function loadPersonas() {
    loading.value = true
    failed.value = false
    try {
      const res = await getPersonas()
      const list = Array.isArray(res.data) ? res.data : []
      personas.value = list.sort((a, b) => (a.created_at || 0) - (b.created_at || 0))
    } catch (e) {
      failed.value = true
      notify(t('persona.load_failed'), 'error')
      console.error('Failed to load personas:', e)
    } finally {
      loading.value = false
    }
  }

  onMounted(loadPersonas)
  return { personas, loading, failed, loadPersonas, formatLabel }
}
