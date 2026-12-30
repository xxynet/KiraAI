<template>
  <div class="tag-input" ref="containerRef">
    <form class="tag-input-wrapper" @click="focusInput" @submit.prevent="addItem" @keydown.enter.prevent>
      <template v-for="(item, idx) in modelValue" :key="idx">
        <span
          v-if="editingIndex !== idx"
          class="tag-input-tag"
          @click.stop="startEdit(idx)"
        >
          {{ masked ? '••••••••' : item }}
          <span class="tag-input-tag-remove" @click.stop="removeItem(idx)">
            <IconX width="12" height="12" />
          </span>
        </span>
        <input
          v-else
          ref="editInputRef"
          :type="masked ? 'password' : 'text'"
          :value="editDraft"
          inputmode="text"
          enterkeyhint="enter"
          class="tag-input-edit"
          @input="editDraft = ($event.target as HTMLInputElement).value"
          @keydown.enter.prevent="commitEdit"
          @keydown.escape.prevent="cancelEdit"
          @blur="commitEdit"
        />
      </template>
      <input
        ref="inputRef"
        v-model="draft"
        :type="masked ? 'password' : 'text'"
        inputmode="text"
        enterkeyhint="enter"
        class="tag-input-field"
        :placeholder="modelValue.length === 0 ? (placeholder || '') : ''"
        @keydown.enter.prevent="addItem"
        @keydown.backspace="onBackspace"
        @blur="addItem"
      />
    </form>
  </div>
</template>

<script setup lang="ts">
import { ref, nextTick } from 'vue'
import { IconX } from '@/components/icons'

const props = defineProps<{
  modelValue: string[]
  placeholder?: string
  masked?: boolean
}>()

const emit = defineEmits<{
  'update:modelValue': [value: string[]]
}>()

const draft = ref('')
const inputRef = ref<HTMLInputElement>()
const editInputRef = ref<HTMLInputElement[]>()
const containerRef = ref<HTMLElement>()
const editingIndex = ref<number>(-1)
const editDraft = ref('')

function focusInput() {
  if (editingIndex.value >= 0) return
  inputRef.value?.focus()
}

function addItem() {
  const val = draft.value.trim()
  if (!val) return
  emit('update:modelValue', [...props.modelValue, val])
  draft.value = ''
}

function removeItem(idx: number) {
  const copy = [...props.modelValue]
  copy.splice(idx, 1)
  emit('update:modelValue', copy)
  if (editingIndex.value === idx) editingIndex.value = -1
}

function onBackspace() {
  if (draft.value === '' && props.modelValue.length > 0) {
    removeItem(props.modelValue.length - 1)
  }
}

function startEdit(idx: number) {
  editingIndex.value = idx
  editDraft.value = props.modelValue[idx]
  nextTick(() => {
    const el = editInputRef.value?.[0]
    el?.focus()
    el?.select()
  })
}

function commitEdit() {
  if (editingIndex.value < 0) return
  const idx = editingIndex.value
  const val = editDraft.value.trim()
  editingIndex.value = -1
  if (!val) { removeItem(idx); return }
  if (val !== props.modelValue[idx]) {
    const copy = [...props.modelValue]
    copy[idx] = val
    emit('update:modelValue', copy)
  }
}

function cancelEdit() {
  editingIndex.value = -1
}
</script>

<style scoped>
.tag-input-wrapper {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  padding: 6px 10px;
  padding-right: var(--tag-input-end-padding, 10px);
  min-height: 38px;
  border: 1px solid var(--color-border);
  border-radius: 0.5rem;
  background-color: var(--color-surface-raised);
  backdrop-filter: blur(8px);
  -webkit-backdrop-filter: blur(8px);
  cursor: text;
  transition: border-color 0.15s, box-shadow 0.15s;
  width: 100%;
}

.tag-input-wrapper:focus-within {
  border-color: var(--color-accent);
  box-shadow: 0 0 0 2px var(--color-focus-ring);
}

.tag-input-tag {
  max-width: 100%;
  overflow-wrap: anywhere;
  display: inline-flex;
  align-items: center;
  padding: 2px 8px;
  background-color: var(--color-accent-tag);
  color: var(--color-text-accent);
  border-radius: 4px;
  font-size: 12px;
  font-weight: 500;
  line-height: 1.4;
  cursor: pointer;
}

.tag-input-tag:hover {
  background-color: var(--color-accent-tag-hover);
}

.tag-input-tag-remove {
  margin-left: 4px;
  cursor: pointer;
  opacity: 0.6;
  transition: opacity 0.15s;
  display: inline-flex;
  align-items: center;
}

.tag-input-tag-remove:hover {
  opacity: 1;
}

.tag-input-edit {
  display: inline-flex;
  padding: 2px 6px;
  font-size: 12px;
  color: var(--color-text-primary);
  background-color: var(--color-surface-raised);
  backdrop-filter: blur(8px);
  -webkit-backdrop-filter: blur(8px);
  border: 1px solid var(--color-control-border);
  border-radius: 4px;
  outline: none;
  min-width: 40px;
}

.tag-input-edit:hover,
.tag-input-edit:focus,
.tag-input-edit:focus-visible {
  border-color: var(--color-accent);
}

.tag-input-edit:focus,
.tag-input-edit:focus-visible {
  box-shadow: 0 0 0 2px var(--color-focus-ring);
}

.tag-input-field {
  flex: 1 1 80px;
  min-width: 80px;
  color: var(--color-text-primary);
  caret-color: var(--color-text-primary);
  background-color: var(--color-surface-raised);
  backdrop-filter: blur(8px);
  -webkit-backdrop-filter: blur(8px);
  border: 1px solid transparent;
  outline: none;
  box-shadow: none;
  font-size: 14px;
  line-height: 1.4;
  padding: 0;
  transition: border-color 0.15s ease-in-out;
}

.tag-input-field:focus,
.tag-input-field:focus-visible {
  border-color: var(--color-border-strong);
}

.tag-input-field::placeholder {
  color: var(--color-text-muted);
}
</style>
