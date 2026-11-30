<template>
  <div>
    <!-- Header -->
    <div class="flex justify-between items-center mb-6">
      <h3 class="text-lg font-semibold text-theme-strong">
        {{ $t('pages.sticker.title') }}
      </h3>
      <button
        class="bg-[var(--color-button-primary-bg)] text-[var(--color-button-primary-text)] px-4 py-2 rounded-lg hover:bg-[var(--color-button-primary-hover-bg)] transition-colors flex items-center"
        @click="openCreateDialog"
      >
        <IconPlus class="w-5 h-5 mr-2" />
        <span>{{ $t('sticker.add') }}</span>
      </button>
    </div>

    <!-- Error State -->
    <div v-if="loadError" class="flex flex-col justify-center items-center py-12">
      <IconWarning class="w-16 h-16 text-theme-faint mx-auto mb-4" />
      <p class="text-theme-subtle">{{ $t('sticker.load_failed') }}</p>
      <button
        class="mt-3 px-4 py-2 border border-gray-300 dark:border-gray-600 rounded-lg text-theme-body hover:bg-gray-50 dark:hover:bg-gray-700 transition-colors text-sm"
        @click="loadStickers"
      >
        {{ $t('sticker.retry') }}
      </button>
    </div>

    <!-- Empty State -->
    <div v-else-if="stickers.length === 0" class="flex justify-center items-center py-12">
      <div class="text-center">
        <IconImage class="w-16 h-16 text-theme-faint mx-auto mb-4" />
        <p class="text-theme-subtle">{{ $t('sticker.no_stickers') }}</p>
      </div>
    </div>

    <!-- Sticker Cards -->
    <div v-else class="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 lg:grid-cols-4 gap-6">
      <div
        v-for="sticker in stickers"
        :key="sticker.id"
        class="bg-white dark:bg-gray-900 rounded-lg shadow overflow-hidden flex flex-col"
      >
        <div class="relative bg-gray-100 dark:bg-gray-800 flex items-center justify-center" style="padding-top: 100%;">
          <img
            v-if="sticker.path"
            :src="`/sticker/${encodeURIComponent(sticker.path)}`"
            :alt="sticker.desc || `Sticker ${sticker.id}`"
            class="absolute inset-0 w-full h-full object-contain"
            loading="lazy"
          />
        </div>
        <div class="p-4 flex-1 flex flex-col">
          <div class="flex items-center justify-between mb-2 min-w-0">
            <span class="text-sm font-semibold text-theme-strong truncate">#{{ sticker.id }}</span>
          </div>
          <p class="text-sm text-theme-supporting truncate" :title="sticker.desc">{{ sticker.desc }}</p>
          <div class="mt-auto pt-3 flex justify-end space-x-3">
            <button
              class="px-3 py-1.5 text-xs font-medium rounded-md border border-gray-300 text-theme-body hover:bg-gray-50 dark:border-gray-600 dark:hover:bg-gray-800 transition-colors"
              @click="openEditDialog(sticker)"
            >
              {{ $t('sticker.edit') }}
            </button>
            <button
              class="px-3 py-1.5 text-xs font-medium rounded-md border border-red-300 text-red-600 hover:bg-red-50 dark:border-red-600 dark:text-red-400 dark:hover:bg-red-900/30 transition-colors"
              @click="handleDelete(sticker.id)"
            >
              {{ $t('common.delete') }}
            </button>
          </div>
        </div>
      </div>
    </div>

    <!-- Create/Edit Modal -->
    <Modal v-model="dialogVisible" content-class="max-w-md">
      <div class="bg-white dark:bg-gray-900 rounded-lg shadow-xl w-full flex flex-col modal-card" style="max-height: 90vh;">
        <div class="flex justify-between items-center px-6 py-4 border-b border-gray-200 dark:border-gray-700">
          <h3 class="text-lg font-semibold text-theme-strong">
            {{ editMode ? $t('sticker.modal_title_edit') : $t('sticker.modal_title_add') }}
          </h3>
          <button class="text-theme-faint text-theme-faint-hover" @click="dialogVisible = false">
            <IconClose class="w-6 h-6" />
          </button>
        </div>
        <div class="px-6 py-4 flex-1 overflow-y-auto">
          <!-- File (add only) -->
          <div v-if="!editMode" class="mb-4">
            <label class="block text-sm font-medium text-theme-body mb-2">
              {{ $t('sticker.file') }}
            </label>
            <ImageDropzone
              v-model="form.file"
              :title-text="$t('dropzone.title')"
              :subtitle-text="$t('dropzone.subtitle')"
              :selected-prefix="$t('dropzone.selected_prefix')"
              :selected-hint="$t('dropzone.selected_hint')"
            />
          </div>
          <!-- ID (add editable / edit read-only) -->
          <div class="mb-4">
            <label class="block text-sm font-medium text-theme-body mb-2">
              ID
              <span v-if="!editMode" class="text-xs font-normal text-theme-faint ml-1">{{ $t('sticker.optional') }}</span>
            </label>
            <UiInput
              v-if="!editMode"
              v-model="form.id"
              type="text"
              class="w-full rounded-lg px-3 py-2 transition-colors"
              :placeholder="$t('sticker.id_placeholder')"
            />
            <UiInput
              v-else
              :model-value="form.id"
              type="text"
              disabled
              class="w-full rounded-lg px-3 py-2"
            />
          </div>
          <!-- Description -->
          <div class="mb-4">
            <label class="block text-sm font-medium text-theme-body mb-2">
              {{ $t('sticker.description') }}
              <span v-if="!editMode" class="text-xs font-normal text-theme-faint ml-1">{{ $t('sticker.optional') }}</span>
            </label>
            <UiTextarea
              v-model="form.desc"
              rows="4"
              class="w-full rounded-lg px-3 py-2 transition-colors"
              :placeholder="editMode ? $t('sticker.description') : $t('sticker.desc_placeholder')"
            />
          </div>
        </div>
        <div class="px-6 py-4 border-t border-gray-200 dark:border-gray-700 flex justify-end space-x-3">
          <button
            class="px-4 py-2 border border-gray-300 dark:border-gray-600 rounded-lg text-theme-body hover:bg-gray-50 dark:hover:bg-gray-700 transition-colors"
            @click="dialogVisible = false"
          >
            {{ $t('sticker.modal_cancel') }}
          </button>
          <button
            class="px-4 py-2 bg-[var(--color-button-primary-bg)] dark:bg-[var(--color-button-primary-hover-bg)] text-[var(--color-button-primary-text)] rounded-lg hover:bg-[var(--color-button-primary-hover-bg)] dark:hover:bg-[var(--color-button-primary-bg)] transition-colors disabled:opacity-50"
            :disabled="saving"
            @click="handleSave"
          >
            {{ $t('sticker.modal_save') }}
          </button>
        </div>
      </div>
    </Modal>

    <ConfirmModal
      ref="confirmModalRef"
      :title="confirmTitle"
      :message="confirmMessage"
      :cancel-text="t('sticker.modal_cancel')"
      :confirm-text="t('common.delete')"
      @confirm="onConfirmDelete"
    />
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { useI18n } from 'vue-i18n'
import { notify } from '@/composables/useNotification'
import {
  getStickers,
  updateSticker,
  deleteSticker as apiDeleteSticker,
  uploadSticker,
} from '@/api/sticker'
import Modal from '@/components/common/Modal.vue'
import ConfirmModal from '@/components/common/ConfirmModal.vue'
import ImageDropzone from '@/components/common/ImageDropzone.vue'
import UiInput from '@/components/ui/UiInput.vue'
import UiTextarea from '@/components/ui/UiTextarea.vue'
import { IconPlus, IconWarning, IconImage, IconClose } from '@/components/icons'
import type { StickerItem } from '@/types'

const { t } = useI18n()

const confirmModalRef = ref<InstanceType<typeof ConfirmModal>>()

const stickers = ref<StickerItem[]>([])
const loadError = ref(false)
const dialogVisible = ref(false)
const editMode = ref(false)
const saving = ref(false)

const confirmTitle = ref('')
const confirmMessage = ref('')
let deleteTargetId: string | null = null

const form = ref({
  id: '',
  path: '',
  desc: '',
  file: null as File | null,
})

async function loadStickers() {
  try {
    const res = await getStickers()
    stickers.value = Array.isArray(res.data) ? res.data : []
    loadError.value = false
  } catch (e) {
    console.error('Failed to load stickers:', e)
    stickers.value = []
    loadError.value = true
  }
}

function openCreateDialog() {
  editMode.value = false
  form.value = { id: '', path: '', desc: '', file: null }
  dialogVisible.value = true
}

function openEditDialog(sticker: StickerItem) {
  editMode.value = true
  form.value = { id: sticker.id, path: sticker.path, desc: sticker.desc, file: null }
  dialogVisible.value = true
}

async function handleSave() {
  if (!editMode.value) {
    if (!form.value.file) {
      notify(t('sticker.file_required'), 'warning')
      return
    }
    saving.value = true
    try {
      const id = form.value.id?.trim() || undefined
      await uploadSticker(form.value.file, id, form.value.desc || undefined)
      dialogVisible.value = false
      notify(t('sticker.upload_success'), 'success')
      await loadStickers()
    } catch (error: any) {
      notify(t('sticker.upload_failed') + (error?.message ? ': ' + error.message : ''), 'error')
    } finally {
      saving.value = false
    }
  } else {
    saving.value = true
    try {
      await updateSticker(form.value.id, { desc: form.value.desc })
      dialogVisible.value = false
      notify(t('sticker.save_success'), 'success')
      await loadStickers()
    } catch (error: any) {
      notify(t('sticker.save_failed') + (error?.message ? ': ' + error.message : ''), 'error')
    } finally {
      saving.value = false
    }
  }
}

function handleDelete(id: string) {
  deleteTargetId = id
  confirmTitle.value = t('sticker.delete_confirm_title')
  confirmMessage.value = t('sticker.delete_confirm_message')
  confirmModalRef.value?.open()
}

async function onConfirmDelete() {
  if (!deleteTargetId) return
  const id = deleteTargetId
  deleteTargetId = null
  try {
    await apiDeleteSticker(id)
    notify(t('sticker.delete_success'), 'success')
    await loadStickers()
  } catch (error: any) {
    notify(t('sticker.delete_failed') + (error?.message ? ': ' + error.message : ''), 'error')
  }
}

onMounted(() => {
  loadStickers()
})
</script>
