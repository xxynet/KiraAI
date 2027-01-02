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
        class="mt-3 px-4 py-2 border border-control rounded-lg text-theme-body hover:bg-gray-50 dark:hover:bg-gray-700 transition-colors text-sm"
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
        class="glass-card min-w-0 rounded-xl overflow-hidden flex flex-col"
      >
        <div class="relative aspect-square bg-gray-100 dark:bg-gray-800">
          <img
            v-if="sticker.path"
            :src="stickerUrl(sticker)"
            :class="{ 'opacity-50': !sticker.enabled }"
            :alt="sticker.desc || `Sticker ${sticker.id}`"
            class="absolute inset-0 w-full h-full object-contain transition-opacity"
            loading="lazy"
          />
          <CardTag
            v-if="!sticker.enabled"
            class="absolute left-3 top-3"
            :label="$t('sticker.disabled')"
          />
        </div>
        <div class="px-4 py-3">
          <div class="flex items-center gap-3">
            <span class="flex-1 truncate text-sm font-semibold text-theme-strong" :title="sticker.id">
              #{{ sticker.id }}
            </span>
            <ToggleSwitch
              :model-value="sticker.enabled"
              :disabled="toggling.has(sticker.id)"
              :aria-label="`${$t('sticker.status')} #${sticker.id}`"
              :title="sticker.enabled ? $t('sticker.disable') : $t('sticker.enable')"
              @update:model-value="toggleSticker(sticker)"
            />
            <ActionMenu
              class="-mr-1"
              compact
              placement="top"
              trigger-class="hover:bg-[var(--color-hover)] aria-expanded:bg-[var(--color-hover)]"
              :label="`${$t('header.more_actions')} #${sticker.id}`"
              :items="[
                { label: $t('sticker.download'), icon: Download, href: stickerUrl(sticker), download: sticker.path },
                { label: $t('sticker.edit'), icon: EditPen, action: () => openEditDialog(sticker) },
                { label: $t('common.delete'), icon: Delete, dividerBefore: true, danger: true, action: () => handleDelete(sticker.id) },
              ]"
            />
          </div>
          <p v-if="sticker.desc" class="mt-1 line-clamp-2 break-words text-sm text-theme-supporting" :title="sticker.desc">
            {{ sticker.desc }}
          </p>
        </div>
      </div>
    </div>

    <!-- Create/Edit Modal -->
    <Modal
      v-model="dialogVisible"
      content-class="max-w-md"
      :title="editMode ? $t('sticker.modal_title_edit') : $t('sticker.modal_title_add')"
    >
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
      <template #footer>
        <UiButton variant="secondary" @click="dialogVisible = false">
          {{ $t('sticker.modal_cancel') }}
        </UiButton>
        <UiButton :disabled="saving" @click="handleSave">
          {{ $t('sticker.modal_save') }}
        </UiButton>
      </template>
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
import { Delete, Download, EditPen } from '@element-plus/icons-vue'
import { useI18n } from 'vue-i18n'
import { notify } from '@/composables/useNotification'
import {
  getStickers,
  updateSticker,
  deleteSticker as apiDeleteSticker,
  uploadSticker,
} from '@/api/sticker'
import ActionMenu from '@/components/common/ActionMenu.vue'
import ToggleSwitch from '@/components/common/ToggleSwitch.vue'
import CardTag from '@/components/common/CardTag.vue'
import Modal from '@/components/common/Modal.vue'
import ConfirmModal from '@/components/common/ConfirmModal.vue'
import ImageDropzone from '@/components/common/ImageDropzone.vue'
import UiInput from '@/components/ui/UiInput.vue'
import UiTextarea from '@/components/ui/UiTextarea.vue'
import UiButton from '@/components/ui/UiButton.vue'
import { IconPlus, IconWarning, IconImage } from '@/components/icons'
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

const toggling = ref(new Set<string>())

function stickerUrl(sticker: StickerItem) {
  return `/sticker/${encodeURIComponent(sticker.path)}`
}

async function toggleSticker(sticker: StickerItem) {
  if (toggling.value.has(sticker.id)) return
  toggling.value.add(sticker.id)
  try {
    const { data } = await updateSticker(sticker.id, { enabled: !sticker.enabled })
    const current = stickers.value.find(item => item.id === sticker.id)
    if (current) current.enabled = data.enabled
  } catch (error: any) {
    notify(t('sticker.save_failed') + (error?.message ? ': ' + error.message : ''), 'error')
  } finally {
    toggling.value.delete(sticker.id)
  }
}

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

onMounted(loadStickers)
</script>
