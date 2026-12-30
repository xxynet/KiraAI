<template>
  <div>
    <!-- Header -->
    <div class="flex justify-between items-center mb-6">
      <h3 class="text-lg font-semibold text-theme-strong">
        {{ $t('pages.persona.title') }}
      </h3>
      <button
        class="bg-[var(--color-button-primary-bg)] text-[var(--color-button-primary-text)] px-4 py-2 rounded-lg hover:bg-[var(--color-button-primary-hover-bg)] transition-colors flex items-center"
        @click="dialogs?.openCreateDialog()"
      >
        <IconPlus class="w-5 h-5 mr-2" />
        <span>{{ $t('persona.add') }}</span>
      </button>
    </div>

    <!-- Empty State -->
    <div v-if="personas.length === 0" class="flex justify-center items-center py-12">
      <div class="text-center">
        <IconUser class="w-16 h-16 text-theme-faint mx-auto mb-4" />
        <p class="text-theme-subtle">{{ $t('persona.no_personas') }}</p>
      </div>
    </div>

    <!-- Persona Cards -->
    <div v-else class="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-6">
      <div
        v-for="persona in personas"
        :key="persona.id"
        class="glass-card rounded-lg shadow p-5 flex flex-col justify-between"
      >
        <div>
          <div class="flex items-start justify-between mb-3 min-w-0">
            <div class="flex items-center min-w-0">
              <h4 class="text-base font-semibold text-theme-high mr-2 truncate">{{ persona.name }}</h4>
              <span
                class="px-2 py-0.5 text-xs rounded-full bg-status-info-soft text-blue-800 dark:text-blue-200 flex-shrink-0"
              >
                {{ formatLabel(persona.format) }}
              </span>
            </div>
          </div>
          <p class="text-sm text-theme-supporting mb-4 line-clamp-3">
            {{ persona.content || $t('persona.no_content') }}
          </p>
        </div>
        <div class="flex justify-end space-x-3 mt-2">
          <button
            class="px-3 py-1.5 text-xs font-medium rounded-md border border-control text-theme-body hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors"
            @click="dialogs?.openEditDialog(persona)"
          >
            {{ $t('persona.edit') }}
          </button>
          <button
            v-if="!persona.is_active"
            class="px-3 py-1.5 text-xs font-medium rounded-md border border-green-300 text-status-success hover:bg-green-50 dark:border-green-600 dark:hover:bg-green-900/30 transition-colors"
            @click="dialogs?.handleSetActive(persona.id)"
          >
            {{ $t('persona.set_active') }}
          </button>
          <span
            v-else
            class="px-3 py-1.5 text-xs font-medium rounded-md border border-green-300 bg-status-success-soft text-green-700 dark:border-green-600 dark:text-green-300"
          >
            {{ $t('persona.active') }}
          </span>
          <button
            v-if="!persona.is_active"
            class="px-3 py-1.5 text-xs font-medium rounded-md border border-red-300 text-status-danger hover:bg-red-50 dark:border-red-600 dark:hover:bg-red-900/30 transition-colors"
            @click="handleDelete(persona.id)"
          >
            {{ $t('common.delete') }}
          </button>
        </div>
      </div>
    </div>

    <PersonaDialogs ref="dialogs" @saved="loadPersonas" />

    <ConfirmModal
      ref="confirmModalRef"
      :title="confirmTitle"
      :message="confirmMessage"
      :cancel-text="t('persona.modal_cancel')"
      :confirm-text="t('common.delete')"
      @confirm="onConfirmDelete"
    />
  </div>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { notify } from '@/composables/useNotification'
import { usePersonaList } from '@/composables/usePersonaList'
import { deletePersona } from '@/api/persona'
import PersonaDialogs from '@/components/PersonaDialogs.vue'
import ConfirmModal from '@/components/common/ConfirmModal.vue'
import { IconPlus, IconUser } from '@/components/icons'

const { t } = useI18n()
const { personas, loadPersonas, formatLabel } = usePersonaList()
const dialogs = ref<InstanceType<typeof PersonaDialogs>>()
const confirmModalRef = ref<InstanceType<typeof ConfirmModal>>()
const confirmTitle = ref('')
const confirmMessage = ref('')
let deleteTargetId: string | null = null

function handleDelete(id: string) {
  deleteTargetId = id
  confirmTitle.value = t('persona.delete_confirm_title')
  confirmMessage.value = t('persona.delete_confirm_message')
  confirmModalRef.value?.open()
}

async function onConfirmDelete() {
  if (!deleteTargetId) return
  const id = deleteTargetId
  deleteTargetId = null
  try {
    await deletePersona(id)
    notify(t('persona.delete_success'), 'success')
    await loadPersonas()
  } catch (error: any) {
    notify(t('persona.delete_failed') + (error?.message ? ': ' + error.message : ''), 'error')
  }
}
</script>
