<template>
  <button
    type="button"
    class="inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-md border border-control bg-white px-3 py-1.5 text-xs font-medium text-theme-body transition-colors hover:bg-gray-50 dark:bg-gray-800 dark:hover:bg-gray-700 sm:ml-auto"
    @click="github.open()"
  >
    <IconGithub class="h-4 w-4" />
    <span>{{ github.user?.login || t('github.connect') }}</span>
  </button>
  <Modal :model-value="github.dialog" :title="t('github.title')" content-class="max-w-lg" @update:model-value="github.close()">
    <div class="space-y-4 overflow-y-auto px-6 py-4 text-sm text-theme-body">
      <template v-if="github.user">
        <p>{{ t('github.connected_as', { login: github.user.login }) }}</p>
        <UiButton variant="secondary" :disabled="github.busy" @click="github.disconnect()">{{ t('github.disconnect') }}</UiButton>
      </template>
      <template v-else>
        <p class="text-theme-subtle">{{ t('github.intro') }}</p>
        <template v-if="!github.device">
          <UiButton :disabled="github.busy" @click="github.start()">{{ github.busy ? t('github.starting') : t('github.start') }}</UiButton>
        </template>
        <template v-else>
          <p>{{ t('github.device_hint') }}</p>
          <div class="select-all rounded-lg border border-control p-4 text-center font-mono text-2xl tracking-widest">{{ github.device.user_code }}</div>
          <a :href="github.device.verification_uri" target="_blank" rel="noopener noreferrer" class="inline-flex items-center gap-2 text-status-info hover:underline">
            <IconGithub class="h-4 w-4" />{{ t('github.authorize') }}
          </a>
          <p v-if="github.busy" role="status" class="text-theme-subtle">{{ t('github.waiting') }}</p>
          <p class="text-xs text-theme-subtle">{{ t('github.expires_hint', { minutes: Math.ceil(github.device.expires_in / 60) }) }}</p>
          <UiButton v-if="!github.busy" variant="secondary" @click="github.start()">{{ t('github.retry') }}</UiButton>
        </template>
      </template>
      <UiButton v-if="!github.user && github.error && gitHubErrorCode(github.error) === 'storage'" variant="secondary" :disabled="github.busy" @click="github.resetCredentials()">{{ t('github.reset_credentials') }}</UiButton>
      <p v-if="github.error" role="alert" class="break-words text-status-danger">{{ gitHubErrorMessage(github.error, t, te) }}</p>
    </div>
  </Modal>
</template>

<script setup lang="ts">
import { onMounted, onUnmounted } from 'vue'
import { useI18n } from 'vue-i18n'
import { IconGithub } from '@/components/icons'
import { useGitHubStore } from '@/stores/github'
import { gitHubErrorCode, gitHubErrorMessage } from '@/api/github'
import Modal from './Modal.vue'
import UiButton from '@/components/ui/UiButton.vue'

const { t, te } = useI18n()
const github = useGitHubStore()
onMounted(() => void github.initialize())
onUnmounted(() => void github.close())
</script>
