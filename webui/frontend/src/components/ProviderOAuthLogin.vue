<template>
  <div class="space-y-3 text-sm mb-4">
    <UiButton v-if="!busy" variant="secondary" @click="start">{{ t('provider.oauth.start') }}</UiButton>
    <template v-else>
      <template v-if="session">
        <a :href="session.authorization_url" target="_blank" rel="noopener noreferrer" class="text-status-info underline">
          {{ t('provider.oauth.open') }}
        </a>
        <p class="text-theme-subtle">{{ t(session.listening ? 'provider.oauth.wait' : 'provider.oauth.manual') }}</p>
        <label class="block">
          {{ t('provider.oauth.callback') }}
          <UiInput v-model="callback" class="w-full mt-1" autocomplete="off" spellcheck="false" @keydown.enter.prevent="submit" />
        </label>
        <UiButton :disabled="!callback.trim() || polling" @click="submit">{{ t('provider.oauth.submit') }}</UiButton>
      </template>
      <UiButton variant="secondary" @click="cancel">{{ t('provider.cancel') }}</UiButton>
    </template>
    <p v-if="message" role="status" :class="success ? 'text-status-success' : 'text-status-danger'">{{ message }}</p>
  </div>
</template>

<script setup lang="ts">
import { onBeforeUnmount, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { isAxiosError } from 'axios'
import UiButton from '@/components/ui/UiButton.vue'
import UiInput from '@/components/ui/UiInput.vue'
import {
  cancelProviderOAuthLogin, pollProviderOAuthLogin, startProviderOAuthLogin,
  type OAuthLoginSession,
} from '@/api/provider'

const props = defineProps<{ providerType: string }>()
const config = defineModel<Record<string, unknown>>({ required: true })
const busy = defineModel<boolean>('busy', { required: true })
const { t } = useI18n()
const session = ref<OAuthLoginSession>()
const callback = ref('')
const message = ref('')
const success = ref(false)
const polling = ref(false)
let generation = 0
let timer: ReturnType<typeof setTimeout> | undefined

function release(id: string) {
  cancelProviderOAuthLogin(id).catch(error => console.warn('Failed to cancel OAuth login', error))
}

function cancel() {
  generation++
  clearTimeout(timer)
  if (session.value) release(session.value.session_id)
  session.value = undefined
  busy.value = polling.value = success.value = false
  callback.value = message.value = ''
}

function schedule() {
  if (session.value) timer = setTimeout(() => poll(), session.value.poll_interval * 1000)
}

async function start() {
  cancel()
  const attempt = generation
  busy.value = true
  try {
    const { data } = await startProviderOAuthLogin(props.providerType, config.value)
    if (attempt !== generation) return release(data.session_id)
    session.value = data
    schedule()
  } catch (error) {
    if (attempt !== generation) return
    cancel()
    message.value = isAxiosError(error) && error.response?.data?.detail || t('provider.oauth.error')
  }
}

function submit() {
  if (!polling.value && callback.value.trim()) void poll(callback.value.trim())
}

async function poll(url?: string) {
  if (!session.value || polling.value) return
  clearTimeout(timer)
  const attempt = generation
  polling.value = true
  try {
    const { data } = await pollProviderOAuthLogin(session.value.session_id, url)
    if (attempt !== generation) return
    if (data.status === 'pending') return schedule()
    cancel()
    if (data.status === 'confirmed') {
      config.value = { ...config.value, ...data.config_patch }
      success.value = true
    }
    message.value = data.message || t(`provider.oauth.${data.status}`)
  } catch (error) {
    if (attempt !== generation) return
    if (url && isAxiosError(error) && error.response?.status === 400) {
      message.value = t('provider.oauth.invalid')
      return schedule()
    }
    cancel()
    message.value = t(isAxiosError(error) && error.response?.status === 404 ? 'provider.oauth.expired' : 'provider.oauth.error')
  } finally {
    if (attempt === generation) polling.value = false
  }
}

onBeforeUnmount(cancel)
</script>
