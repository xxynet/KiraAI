<template>
  <div class="space-y-4 text-sm">
    <section class="space-y-3 rounded-xl border border-divider p-4 text-theme-body">
      <div class="flex items-center justify-between gap-2">
        <div>
          <h3 class="font-medium">{{ t('onboarding.persona') }}</h3>
          <p class="mt-1 text-xs text-theme-subtle">{{ t('onboarding.persona_hint') }}</p>
        </div>
        <UiButton variant="secondary" class="inline-flex shrink-0 items-center gap-1.5" :disabled="loading"
          @click="dialogs?.openCreateDialog()">
          <IconPlus class="h-4 w-4" aria-hidden="true" />
          {{ t('persona.add') }}
        </UiButton>
      </div>
      <div v-if="failed" role="alert" class="flex items-center justify-between gap-2 text-status-danger">
        {{ t('persona.load_failed') }}
        <UiButton variant="secondary" @click="loadPersonas">{{ t('common.refresh') }}</UiButton>
      </div>
      <p v-else-if="!loading && !personas.length" class="text-theme-subtle">{{ t('persona.no_personas') }}</p>
      <div v-for="persona in personas" :key="persona.id" class="flex flex-wrap items-center gap-3 border-t border-divider pt-3">
        <div class="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border border-divider bg-[var(--color-surface)]">
          <IconUser class="h-5 w-5 text-theme-subtle" aria-hidden="true" />
        </div>
        <div class="min-w-0 flex-1 basis-32">
          <p class="truncate font-medium text-theme-high" :title="persona.name">{{ persona.name }}</p>
          <p class="mt-0.5 truncate text-xs text-theme-subtle">{{ persona.content || t('persona.no_content') }}</p>
        </div>
        <div class="ml-auto flex items-center gap-3">
          <span v-if="persona.is_active" class="text-xs text-status-success">{{ t('persona.active') }}</span>
          <UiButton v-else variant="secondary" :disabled="loading" @click="dialogs?.handleSetActive(persona.id)">
            {{ t('persona.set_active') }}
          </UiButton>
          <UiButton variant="secondary" :disabled="loading" @click="dialogs?.openEditDialog(persona)">
            {{ t('persona.edit') }}
          </UiButton>
        </div>
      </div>
    </section>
    <p class="text-center text-theme-subtle">{{ t('onboarding.configuration_hint') }}</p>
    <PersonaDialogs ref="dialogs" @saved="loadPersonas" />
  </div>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { usePersonaList } from '@/composables/usePersonaList'
import { IconPlus, IconUser } from '@/components/icons'
import UiButton from '@/components/ui/UiButton.vue'
import PersonaDialogs from './PersonaDialogs.vue'

const { t } = useI18n()
const { personas, loading, failed, loadPersonas } = usePersonaList()
const dialogs = ref<InstanceType<typeof PersonaDialogs>>()
</script>
