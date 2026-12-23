<template>
  <LoginPanel
    :title="localize(loginUi, 'title', t('provider.oauth.start'))"
    :action="busy ? '' : localize(loginUi, 'start', t('provider.oauth.start'))"
    @start="start()"
  >
    <template v-if="hint" #hint>
      <LinkifiedText :text="hint" link-class="text-status-info" />
    </template>
    <p v-if="account && !busy" class="mt-3 break-all text-sm text-theme-body">
      {{ localize(loginUi, 'account', '{account}').replace('{account}', () => account) }}
    </p>
    <Modal v-if="welcome" v-model="welcome" content-class="max-w-md" :title="localize(loginUi, 'welcome')">
      <p class="px-6 py-4 text-sm leading-6 text-theme-body">
        <LinkifiedText :text="hint" link-class="text-status-info" />
      </p>
      <template #footer>
        <UiButton @click="welcome = false">{{ localize(loginUi, 'dismiss', t('provider.cancel')) }}</UiButton>
      </template>
    </Modal>
    <div v-if="busy" class="mt-4 space-y-3 text-sm">
      <template v-if="session">
        <div class="space-y-2">
          <p class="truncate select-all font-mono text-xs text-theme-body" dir="ltr" :title="session.authorization_url">
            {{ session.authorization_url }}
          </p>
          <div class="flex flex-wrap gap-3">
            <UiButton variant="secondary" class="inline-flex items-center gap-1.5" @click="copyLink">
              <IconCopy class="h-4 w-4" aria-hidden="true" />
              {{ t('provider.oauth.copy') }}
            </UiButton>
            <UiButton variant="secondary" class="inline-flex items-center gap-1.5" @click="openLink">
              <IconExternalLink class="h-4 w-4" aria-hidden="true" />
              {{ t('provider.oauth.open') }}
            </UiButton>
          </div>
        </div>
        <p class="text-theme-subtle">{{ t(session.listening ? 'provider.oauth.wait' : 'provider.oauth.manual') }}</p>
        <label class="block">
          <span class="block text-sm font-medium text-theme-body mb-2">{{ t('provider.oauth.callback') }}</span>
          <UiInput
            v-model="callback"
            :placeholder="localize(loginUi, 'callback_placeholder')"
            class="w-full rounded-lg px-3 py-2"
            autocomplete="off"
            spellcheck="false"
            @keydown.enter.prevent="submit"
          />
        </label>
      </template>
      <div class="flex flex-wrap gap-3">
        <UiButton v-if="session" :disabled="!callback.trim() || polling" @click="submit">{{ t('provider.oauth.submit') }}</UiButton>
        <UiButton variant="secondary" @click="cancel">{{ t('provider.cancel') }}</UiButton>
      </div>
    </div>
    <p v-if="message" class="mt-2 text-xs" role="status" :class="success ? 'text-status-success' : 'text-status-danger'">{{ message }}</p>
  </LoginPanel>
</template>

<script setup lang="ts">
import { computed, inject, onBeforeUnmount, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { isAxiosError } from 'axios'
import { useLocalized } from '@/composables/useLocalized'
import { notify } from '@/composables/useNotification'
import { copyTextToClipboard } from '@/utils/clipboard'
import { IconCopy, IconExternalLink } from '@/components/icons'
import LoginPanel from '@/components/common/LoginPanel.vue'
import LinkifiedText from '@/components/common/LinkifiedText.vue'
import Modal from '@/components/common/Modal.vue'
import { modalPanelKey } from '@/components/common/modalFocus'
import UiButton from '@/components/ui/UiButton.vue'
import UiInput from '@/components/ui/UiInput.vue'
import {
  cancelProviderOAuthLogin, pollProviderOAuthLogin, startProviderOAuthLogin,
  type OAuthLoginSession,
} from '@/api/provider'

const props = defineProps<{
  providerType: string
  loginUi?: {
    account_field?: string
    required_field?: string
    hint?: string
    callback_placeholder?: string
    locales?: Record<string, Record<string, string>>
  } | null
}>()
const { localize } = useLocalized()
const modalPanel = inject(modalPanelKey, ref(null))
const hint = computed(() => localize(props.loginUi, 'hint'))
const config = defineModel<Record<string, unknown>>({ required: true })
const busy = defineModel<boolean>('busy', { required: true })
const { t } = useI18n()
const account = computed(() => {
  const field = props.loginUi?.account_field
  const id = props.loginUi?.required_field
  return String((field && config.value[field]) || (id && config.value[id]) || '')
})
const session = ref<OAuthLoginSession>()
const callback = ref('')
const message = ref('')
const welcome = ref(false)
const success = ref(false)
const polling = ref(false)
let generation = 0
let timer: ReturnType<typeof setTimeout> | undefined

function openLink() {
  if (session.value) window.open(session.value.authorization_url, '_blank', 'noopener,noreferrer')
}

async function copyLink() {
  if (!session.value) return
  try {
    if (await copyTextToClipboard(session.value.authorization_url, modalPanel.value)) {
      notify(t('provider.oauth.copied'), 'success')
      return
    }
  } catch (error) {
    console.error('Failed to copy authorization link', error)
  }
  notify(t('provider.oauth.copy_failed'), 'error')
}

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
    const loginConfig = { ...config.value }
    if (props.loginUi?.required_field) delete loginConfig[props.loginUi.required_field]
    if (props.loginUi?.account_field) delete loginConfig[props.loginUi.account_field]
    const { data } = await startProviderOAuthLogin(props.providerType, loginConfig)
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
      welcome.value = !account.value && !!localize(props.loginUi, 'welcome')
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
