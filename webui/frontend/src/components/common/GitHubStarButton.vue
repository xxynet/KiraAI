<template>
  <button
    v-if="repository"
    type="button"
    class="inline-flex items-center gap-1 rounded-md border border-control px-2.5 py-1.5 text-xs font-medium transition-colors disabled:cursor-wait disabled:opacity-50"
    :class="github.connected && state?.starred ? 'text-yellow-600 dark:text-yellow-400' : 'text-theme-subtle text-theme-subtle-hover'"
    :disabled="state?.loading"
    :aria-pressed="github.connected && state?.known ? state.starred : undefined"
    :aria-label="label"
    :title="state?.error ? gitHubErrorMessage(state.error, t, te) : label"
    @click.stop="activate"
  >
    <IconSpinner v-if="state?.loading" class="h-3.5 w-3.5 animate-spin" />
    <svg v-else class="h-3.5 w-3.5" viewBox="0 0 24 24" :fill="github.connected && state?.starred ? 'currentColor' : 'none'" stroke="currentColor" stroke-width="1.8" aria-hidden="true">
      <path stroke-linecap="round" stroke-linejoin="round" d="m12 3 2.78 5.63L21 9.54l-4.5 4.39 1.06 6.2L12 17.2l-5.56 2.93 1.06-6.2L3 9.54l6.22-.91L12 3Z" />
    </svg>
    {{ state?.error ? t('github.retry') : github.connected && state?.starred ? t('github.starred') : t('github.star') }}
  </button>
</template>

<script setup lang="ts">
import { computed, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { IconSpinner } from '@/components/icons'
import { useGitHubStore } from '@/stores/github'
import { gitHubRepository, gitHubErrorMessage } from '@/api/github'
import { notify } from '@/composables/useNotification'

const props = defineProps<{ repo?: string | null }>()
const { t, te } = useI18n()
const github = useGitHubStore()
const repository = computed(() => gitHubRepository(props.repo))
const state = computed(() => repository.value ? github.stars[repository.value] : undefined)
const label = computed(() => t(!github.connected ? 'github.connect_to_star' : state.value?.error ? 'github.retry' : state.value?.starred ? 'github.unstar' : 'github.star'))

watch([repository, () => github.user], ([repo]) => { if (repo) void github.loadStar(repo) }, { immediate: true })

async function activate() {
  if (!repository.value) return
  const error = await github.toggleStar(repository.value)
  if (error) notify(gitHubErrorMessage(error, t, te), 'error')
}
</script>
