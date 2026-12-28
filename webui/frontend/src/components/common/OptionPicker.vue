<template>
  <div class="custom-select">
    <div
      class="custom-select-trigger relative w-full gap-2"
      :class="{ active: open, disabled, 'has-value': modelValue.length }"
    >
      <SelectTags v-if="multiple && selectedOptions.length" :options="selectedOptions" :disabled="disabled" @remove="removeTag" />
      <span v-else class="truncate">{{ summary }}</span>
      <button
        type="button" class="shrink-0 focus:outline-none after:absolute after:inset-0"
        :disabled="disabled" aria-haspopup="dialog" :aria-expanded="open"
        :aria-label="multiple ? title : title + ' · ' + summary" :title="summary" @click="show"
      >
        <IconChevronDown class="custom-select-arrow" width="20" height="20" aria-hidden="true" />
      </button>
    </div>
    <Modal v-model="open" :title="title" content-class="max-w-xl">
      <div v-if="open" class="flex min-h-0 flex-col" role="dialog" aria-modal="true" :aria-label="title">
        <div class="flex items-center gap-2 px-6 py-4">
          <UiInput ref="search" v-model="query" class="min-w-0 flex-1 rounded-lg px-3 py-2 text-sm"
            :placeholder="t('picker.search')" :aria-label="t('picker.search')"
            @keydown.down.prevent="focusFirstResult()"
            @keydown.enter.prevent="onEnter" />
          <button v-if="multiple && allowCustom" type="button" class="text-sm text-action disabled:opacity-50"
            :disabled="!query.trim() || selected.has(query.trim())" @click="addCustom">{{ t('picker.add') }}</button>
        </div>
        <label v-if="multiple" class="mb-2 flex cursor-pointer items-center gap-2 self-start px-6 text-sm text-theme-body">
          <input v-model="onlySelected" type="checkbox" class="ui-checkbox" />
          {{ t('picker.only_selected', { count: selected.size }) }}
        </label>
        <div ref="results" class="min-h-0 overflow-y-auto overscroll-contain space-y-5 px-4 pb-4">
          <p v-if="!groups.size" role="status" class="py-8 text-center text-sm text-theme-subtle">{{ t('picker.empty') }}</p>
          <CollapsibleSection
            v-for="[key, items] in groups" :key="key" compact
            :title="items[0].group ?? ''"
            :collapsed="collapsed.has(key)"
            @update:collapsed="setCollapsed(key, $event)"
          >
            <template #trailing>
              <span class="font-normal">{{ items.length }}</span>
            </template>
            <button v-for="item in items" :key="item.value" type="button"
              class="picker-row flex w-full items-center gap-2.5 rounded-md px-2 py-2 text-left text-[13px] leading-[18px] text-theme-body"
              :aria-pressed="selected.has(item.value)" @click="choose(item.value)">
              <span class="picker-mark" :class="multiple ? 'rounded' : 'rounded-full'" aria-hidden="true">
                <IconCheck v-if="selected.has(item.value)" class="h-3 w-3" />
              </span>
              <span class="min-w-0 flex-1 break-all">
                {{ item.label }}
                <span v-if="item.value && item.label !== item.value" class="mt-1 block text-xs text-theme-subtle">{{ item.value }}</span>
              </span>
              <span v-if="selected.has(item.value)" class="picker-selected shrink-0 text-xs font-semibold">
                {{ t('picker.selected') }}
              </span>
            </button>
          </CollapsibleSection>
        </div>
      </div>
      <template v-if="multiple" #footer>
        <button type="button" class="mr-auto text-sm text-theme-subtle transition-colors hover:text-[var(--color-text-accent)] focus-visible:text-[var(--color-text-accent)]" @click="draft = []">{{ t('picker.clear') }}</button>
        <UiButton variant="secondary" @click="open = false">{{ t('common.cancel') }}</UiButton>
        <UiButton :disabled="disabled" @click="commit(draft)">{{ t('picker.confirm', { count: draft.length }) }}</UiButton>
      </template>
    </Modal>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { IconCheck, IconChevronDown } from '@/components/icons'
import UiButton from '@/components/ui/UiButton.vue'
import UiInput from '@/components/ui/UiInput.vue'
import CollapsibleSection from './CollapsibleSection.vue'
import Modal from './Modal.vue'
import SelectTags from './SelectTags.vue'
import { filterPickerOptions, type PickerOption } from './pickerOptions'

const props = defineProps<{
  modelValue: string | string[]
  options: PickerOption[]
  title: string
  multiple?: boolean
  allowCustom?: boolean
  disabled?: boolean
}>()
const emit = defineEmits<{ 'update:modelValue': [value: string | string[]] }>()
const { t } = useI18n()
const open = ref(false)
const query = ref('')
const onlySelected = ref(false)
const draft = ref<string[]>([])
const search = ref<InstanceType<typeof UiInput>>()
const results = ref<HTMLElement>()
const selected = computed(() => new Set(draft.value))
const byValue = computed(() => new Map(props.options.map(item => [item.value, item])))
const selectedOptions = computed(() => {
  const values = Array.isArray(props.modelValue) ? props.modelValue : [props.modelValue]
  return values.map(value => {
    const item = byValue.value.get(value)
    const label = item?.group ? `${item.label} (${item.group})` : item?.label || value
    return { value, label }
  })
})
const summary = computed(() => props.multiple ? props.title : selectedOptions.value[0]?.label || props.title)

function removeTag(value: string) {
  if (!props.disabled && Array.isArray(props.modelValue)) {
    emit('update:modelValue', props.modelValue.filter(id => id !== value))
  }
}

const groups = computed(() => {
  const extra = draft.value.filter(value => value && !byValue.value.has(value))
  const options = onlySelected.value ? props.options.filter(item => selected.value.has(item.value)) : props.options
  return filterPickerOptions([...extra.map(value => ({ value, label: value })), ...options], query.value)
})

const collapsedGroups = ref(new Set<string>())
const collapsedResults = ref(new Set<string>())
const collapsed = computed(() => query.value.trim() || onlySelected.value ? collapsedResults.value : collapsedGroups.value)

function setCollapsed(key: string, value: boolean) {
  if (value) collapsed.value.add(key)
  else collapsed.value.delete(key)
}

function focusFirstResult() {
  const list = results.value
  const first = list?.querySelector<HTMLButtonElement>('button[aria-pressed]') ?? list?.querySelector('button')
  first?.focus()
}

watch([query, onlySelected], () => {
  collapsedResults.value.clear()
  if (results.value) results.value.scrollTop = 0
})
watch(() => props.disabled, disabled => { if (disabled) open.value = false })

async function show() {
  draft.value = Array.isArray(props.modelValue) ? [...props.modelValue] : [props.modelValue]
  query.value = ''
  onlySelected.value = false
  collapsedGroups.value.clear()
  collapsedResults.value.clear()
  open.value = true
  await nextTick()
  search.value?.focus()
  results.value?.querySelector('[aria-pressed="true"]')?.scrollIntoView({ block: 'nearest' })
}

function commit(value: string | string[]) {
  if (props.disabled) return
  emit('update:modelValue', value)
  open.value = false
}

function choose(value: string) {
  if (!props.multiple) return commit(value)
  draft.value = selected.value.has(value) ? draft.value.filter(id => id !== value) : [...draft.value, value]
}

function addCustom() {
  const value = query.value.trim()
  if (value && !selected.value.has(value)) choose(value)
  query.value = ''
  search.value?.focus()
}

function onEnter(event: KeyboardEvent) {
  if (event.isComposing || !query.value.trim()) return
  const matches = [...groups.value].flatMap(([key, items]) => collapsed.value.has(key) ? [] : items)
  if (matches.length === 1) choose(matches[0].value)
  else if (!groups.value.size && props.multiple && props.allowCustom) addCustom()
}
</script>

<style scoped>
.picker-row {
  border: 1px solid var(--color-control-border);
  background-color: var(--color-surface-raised);
  transition: background-color 150ms, border-color 150ms;
}

.picker-row:hover,
.picker-row[aria-pressed="true"] {
  border-color: var(--color-accent);
  background-color: var(--color-hover);
}

.picker-row:focus-visible {
  outline-color: var(--color-accent);
}

.picker-mark {
  display: grid;
  place-items: center;
  flex: none;
  width: 1rem;
  height: 1rem;
  border: 1.5px solid var(--color-text-muted);
}

.picker-row[aria-pressed="true"] .picker-mark {
  background-color: var(--color-text-accent);
  border-color: transparent;
  color: var(--color-surface);
}

.picker-selected {
  color: var(--color-text-accent);
}
</style>
