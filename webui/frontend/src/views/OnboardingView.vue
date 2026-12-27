<template>
  <div class="min-h-screen flex items-center justify-center relative p-4">
    <div class="onboarding-light-spot onboarding-light-spot-1"></div>
    <div class="onboarding-light-spot onboarding-light-spot-2"></div>
    <div class="onboarding-light-spot onboarding-light-spot-3"></div>

    <button type="button" class="fixed top-4 right-4 z-50 p-2 rounded-lg bg-white/70 backdrop-blur-md border border-white/30 shadow-lg hover:bg-white/90 transition-all duration-200 dark:bg-gray-800/70 dark:border-gray-700/30 dark:hover:bg-gray-800/90" :aria-label="appStore.isDark ? t('header.switch_to_light') : t('header.switch_to_dark')" @click="appStore.toggleTheme">
      <IconSun v-if="appStore.isDark" class="w-6 h-6 text-yellow-500" />
      <IconMoon v-else class="w-6 h-6 text-theme-body" />
    </button>

    <div class="relative z-10 w-full max-w-3xl">
      <div class="max-h-[calc(100vh-2rem)] flex flex-col bg-white/70 backdrop-blur-xl rounded-2xl shadow-xl border border-white/30 p-5 sm:p-8 dark:bg-gray-800/70 dark:border-gray-700/30">
        <div class="text-center mb-6">
          <div class="inline-flex items-center justify-center w-16 h-16 bg-transparent border border-control rounded-2xl mb-4">
            <IconLightning class="w-8 h-8 text-theme-high" />
          </div>
          <h1 class="text-3xl font-bold text-theme-high mb-2">{{ t('onboarding.title') }}</h1>
        </div>

        <ol class="mb-6 flex" :aria-label="t('onboarding.progress')">
          <li
            v-for="(label, index) in stepLabels"
            :key="label"
            class="relative flex min-w-0 flex-1 flex-col items-center gap-2 text-center text-xs sm:text-sm"
            :class="step === index ? 'font-semibold text-theme-high' : 'text-theme-supporting'"
            :aria-current="step === index ? 'step' : undefined"
          >
            <span v-if="index" aria-hidden="true" class="absolute top-4 right-[calc(50%+1.25rem)] w-[calc(100%-2.5rem)] border-t border-control" />
            <span
              class="flex h-8 w-8 items-center justify-center rounded-full text-sm font-semibold"
              :class="step === index
                ? 'bg-[var(--color-button-primary-bg)] text-[var(--color-button-primary-text)]'
                : 'border border-control'"
            >{{ index + 1 }}</span>
            <span class="max-w-full break-words">{{ t(label) }}</span>
          </li>
        </ol>

        <form v-if="step === 0" class="-mx-1 min-h-0 flex-1 space-y-6 overflow-y-auto px-1 py-1" @submit.prevent="step++">
          <p class="text-sm text-theme-supporting">{{ t('onboarding.description') }}</p>
          <div class="grid gap-5 sm:grid-cols-2">
            <div>
              <label class="block text-sm font-medium text-theme-body mb-2" for="backend-language">{{ t('onboarding.system_language') }}</label>
              <CustomSelect id="backend-language" v-model="language" :options="languageOptions" />
              <p class="mt-2 text-xs text-theme-subtle">{{ t('onboarding.system_language_hint') }}</p>
            </div>
            <div>
              <label class="block text-sm font-medium text-theme-body mb-2" for="timezone">{{ t('onboarding.timezone') }}</label>
              <UiInput id="timezone" v-model="timezone" class="w-full h-10 rounded-lg px-3 py-2 transition-colors" :placeholder="t('onboarding.timezone_placeholder')" />
              <p class="mt-2 text-xs text-theme-subtle">{{ t('onboarding.timezone_hint') }}</p>
            </div>
          </div>
          <UiButton type="submit" class="mx-auto block w-28 sm:w-32">{{ t('onboarding.next') }}</UiButton>
        </form>

        <div v-else-if="configuration" class="min-h-0 space-y-6 overflow-y-auto">
          <div class="rounded-xl border border-divider p-5 text-center">
            <p class="mb-4 text-theme-body">{{ t(configuration.descriptionKey) }}</p>
            <UiButton variant="secondary" @click="configurationModalVisible = true">
              {{ t('onboarding.configure', { name: t(configuration.titleKey) }) }}
            </UiButton>
          </div>
          <p class="text-center text-sm text-theme-subtle">{{ t('onboarding.configuration_hint') }}</p>
          <div class="flex justify-between gap-3">
            <UiButton variant="secondary" class="w-28 sm:w-32" :disabled="loading" @click="errorMessage = ''; step--">
              {{ t('onboarding.back') }}
            </UiButton>
            <UiButton v-if="step < stepLabels.length - 1" class="w-28 sm:w-32" @click="step++">
              {{ t('onboarding.next') }}
            </UiButton>
            <UiButton v-else class="flex w-28 items-center justify-center sm:w-32" :disabled="loading" @click="handleSubmit">
              {{ loading ? t('onboarding.saving') : t('onboarding.finish') }}
              <IconSpinner v-if="loading" class="ml-2 h-5 w-5 animate-spin" />
            </UiButton>
          </div>
        </div>

        <div v-if="errorMessage" class="mt-4 p-4 bg-red-50 border border-red-200 rounded-xl dark:bg-red-900/20 dark:border-red-800/30">
          <div class="flex items-center"><IconInfo class="w-5 h-5 text-status-danger mr-2" /><span class="text-sm text-red-700 dark:text-red-300">{{ errorMessage }}</span></div>
        </div>
        <div class="mt-8 text-center"><p class="text-xs text-theme-subtle">KiraAI WebUI</p></div>
      </div>
    </div>

    <Modal
      v-if="configuration"
      v-model="configurationModalVisible"
      content-class="max-w-6xl"
      :title="t(configuration.titleKey)"
      :close-label="t('onboarding.close_configuration')"
    >
      <div class="flex-1 overflow-y-auto p-6">
        <component :is="configuration.component" :initial-tab="configuration.initialTab" />
      </div>
    </Modal>
  </div>
</template>

<script setup lang="ts">
import axios from 'axios'
import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'
import { markOnboardingCompleted } from '@/router'
import { useI18n } from 'vue-i18n'
import { completeOnboarding } from '@/api/onboarding'
import CustomSelect from '@/components/common/CustomSelect.vue'
import Modal from '@/components/common/Modal.vue'
import UiButton from '@/components/ui/UiButton.vue'
import UiInput from '@/components/ui/UiInput.vue'
import ProviderView from '@/views/ProviderView.vue'
import AdapterView from '@/views/AdapterView.vue'
import ConfigView from '@/views/ConfigView.vue'
import PersonaView from '@/views/PersonaView.vue'
import { IconInfo, IconLightning, IconMoon, IconSpinner, IconSun } from '@/components/icons'
import { useAppStore } from '@/stores/app'

const { t } = useI18n()
const router = useRouter()
const appStore = useAppStore()
const language = ref<'en' | 'zh'>(appStore.language)
const languageOptions = [{ value: 'zh', label: t('onboarding.chinese') }, { value: 'en', label: t('onboarding.english') }]
const timezone = ref(Intl.DateTimeFormat().resolvedOptions().timeZone || '')
const loading = ref(false)
const errorMessage = ref('')
const step = ref(0)
const configurationModalVisible = ref(false)
const configurationSteps = [
  { component: ProviderView, titleKey: 'onboarding.provider', descriptionKey: 'onboarding.provider_hint' },
  { component: ConfigView, titleKey: 'onboarding.default_models', descriptionKey: 'onboarding.default_models_hint', initialTab: 'models' },
  { component: AdapterView, titleKey: 'onboarding.adapter', descriptionKey: 'onboarding.adapter_hint' },
  { component: PersonaView, titleKey: 'onboarding.persona', descriptionKey: 'onboarding.persona_hint' },
]
const stepLabels = ['onboarding.basic_settings', ...configurationSteps.map(item => item.titleKey)]
const configuration = computed(() => configurationSteps[step.value - 1])

async function handleSubmit() {
  if (loading.value) return
  loading.value = true
  errorMessage.value = ''
  try {
    await completeOnboarding({ lang: language.value, timezone: timezone.value || null })
    markOnboardingCompleted()
    await router.push('/overview')
  } catch (error: unknown) {
    const detail = axios.isAxiosError(error) ? error.response?.data?.detail : null
    errorMessage.value = typeof detail === 'string' && detail.trim() ? detail : t('onboarding.save_error')
  } finally { loading.value = false }
}
</script>

<style>
.onboarding-light-spot { position: fixed; border-radius: 50%; filter: blur(80px); opacity: 0.6; animation: onboarding-float 8s ease-in-out infinite; pointer-events: none; }
.onboarding-light-spot-1 { width: 300px; height: 300px; background: radial-gradient(circle, rgb(59 130 246 / .4) 0%, transparent 70%); top: 10%; left: 10%; }
.onboarding-light-spot-2 { width: 250px; height: 250px; background: radial-gradient(circle, rgb(147 197 253 / .4) 0%, transparent 70%); top: 60%; right: 15%; animation-delay: 2s; }
.onboarding-light-spot-3 { width: 200px; height: 200px; background: radial-gradient(circle, rgb(167 139 250 / .4) 0%, transparent 70%); bottom: 15%; left: 25%; animation-delay: 4s; }
@keyframes onboarding-float { 0%, 100% { transform: translateY(0) scale(1); } 50% { transform: translateY(-20px) scale(1.05); } }
.dark .onboarding-light-spot { opacity: 0.3; }
.dark .onboarding-light-spot-1 { background: radial-gradient(circle, rgb(59 130 246 / .3) 0%, transparent 70%); }
.dark .onboarding-light-spot-2 { background: radial-gradient(circle, rgb(99 102 241 / .3) 0%, transparent 70%); }
.dark .onboarding-light-spot-3 { background: radial-gradient(circle, rgb(139 92 246 / .3) 0%, transparent 70%); }
</style>
