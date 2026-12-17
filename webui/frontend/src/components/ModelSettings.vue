<template>
  <CollapsibleSection v-model:collapsed="collapsed" :title="t('provider.settings.more')">
    <div v-if="!collapsed" class="space-y-5 text-sm text-theme-body">
      <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <label v-for="key in limits" :key="key" :class="{ 'sm:col-span-2': key === 'context' }">
          {{ t('provider.settings.' + key) }}
          <UiInput
            type="number" min="0" step="1" class="mt-1 w-full rounded-lg px-3 py-2 transition-colors"
            :model-value="metadata.limits?.[key]" :placeholder="t('provider.settings.default')"
            @update:model-value="metadata.limits = { ...metadata.limits, [key]: $event === '' ? undefined : Number($event) }"
          />
        </label>
      </div>
      <fieldset v-for="key in directions" :key="key">
        <legend class="mb-2 font-medium">{{ t('provider.settings.' + key) }}</legend>
        <div class="flex flex-wrap gap-1.5">
          <button
            v-for="mode in modalities" :key="mode" type="button" :disabled="restoring === key"
            class="model-option rounded-lg border px-2.5 py-1 text-xs text-theme-subtle transition-colors"
            :aria-pressed="!!caps[key]?.includes(mode)"
            @click="caps[key] = caps[key]?.includes(mode) ? caps[key]?.filter(item => item !== mode) : [...(caps[key] ?? []), mode]"
          >{{ t('provider.capabilities.' + mode) }}</button>
          <button
            type="button" class="text-xs px-1 text-status-info disabled:cursor-not-allowed disabled:text-theme-subtle"
            :disabled="restoreDisabled || !!restoring" :aria-busy="restoring === key"
            @click="emit('restore', key)"
          >
            <IconSpinner v-if="restoring === key" class="inline-block h-3 w-3 animate-spin" />
            {{ t('provider.settings.restore') }}
          </button>
        </div>
      </fieldset>
      <fieldset>
        <legend class="mb-2 font-medium">{{ t('provider.settings.capabilities') }}</legend>
        <div class="flex flex-wrap gap-2">
          <label v-for="key in features" :key="key" class="model-option inline-flex cursor-pointer items-center gap-2 rounded-lg border px-3 py-1.5 transition-colors">
            <input v-model="caps[key]" type="checkbox" class="ui-checkbox" />
            {{ t('provider.capabilities.' + key) }}
          </label>
          <label v-if="llm && caps.reasoning !== false" class="model-option inline-flex cursor-pointer items-center gap-2 rounded-lg border px-3 py-1.5 transition-colors">
            <input v-model="reasoning.toggle" type="checkbox" class="ui-checkbox" />
            {{ t('provider.settings.toggle') }}
          </label>
        </div>
      </fieldset>
      <template v-if="llm && caps.reasoning !== false">
        <div>
          <div class="mb-1 font-medium">{{ t('provider.settings.supported') }}</div>
          <CustomMultiSelect
            :model-value="reasoning.efforts ?? []"
            :options="levelOptions"
            :placeholder="t('provider.settings.default')"
            @update:model-value="updateLevels"
          />
        </div>
        <div class="grid grid-cols-2 items-center gap-2">
          <span id="model-effort">{{ t('provider.settings.effort') }}</span>
          <CustomSelect
            aria-labelledby="model-effort"
            :model-value="effort ?? 'default'"
            :options="effortOptions"
            @update:model-value="effort = $event === 'default' ? undefined : $event"
          />
        </div>
      </template>
      <fieldset>
        <legend class="mb-1 font-medium">{{ t('provider.settings.pricing.title') }}</legend>
        <p class="mb-3 text-xs text-theme-subtle">{{ t('provider.settings.pricing.hint') }}</p>
        <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <label v-for="key in priceKeys" :key="key">
            {{ t('provider.settings.pricing.' + key) }}
            <UiInput
              type="number" min="0" step="any" class="mt-1 w-full rounded-lg px-3 py-2 transition-colors"
              :model-value="metadata.pricing?.[key]" :placeholder="t('provider.settings.pricing.unknown')"
              @update:model-value="metadata.pricing = { ...metadata.pricing, [key]: $event === '' ? undefined : Number($event) }"
            />
          </label>
        </div>
      </fieldset>
    </div>
  </CollapsibleSection>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import type { ModelMetadata, ModelModality, ReasoningEffort } from '@/types'
import CollapsibleSection from '@/components/common/CollapsibleSection.vue'
import CustomSelect from '@/components/common/CustomSelect.vue'
import CustomMultiSelect from '@/components/common/CustomMultiSelect.vue'
import { IconSpinner } from '@/components/icons'
import UiInput from '@/components/ui/UiInput.vue'

type Direction = typeof directions[number]
const emit = defineEmits<{ restore: [key: Direction] }>()
const props = defineProps<{
  restoring?: Direction
  restoreDisabled: boolean
  llm: boolean
  providerLevels?: ReasoningEffort[]
}>()
const metadata = defineModel<ModelMetadata>({ required: true })
const effort = defineModel<ReasoningEffort>('effort')
const { t } = useI18n()
const collapsed = ref(true)
const limits = ['context', 'input', 'output'] as const
const allPriceKeys = ['input', 'output', 'cache_read', 'cache_write', 'input_audio', 'output_audio', 'reasoning'] as const
const directions = ['input_modalities', 'output_modalities'] as const
const modalities: ModelModality[] = ['text', 'image', 'audio', 'video', 'pdf']
const features = ['reasoning', 'tool_call', 'structured_output', 'attachment', 'temperature'] as const
const levels = computed<ReasoningEffort[]>(() => props.providerLevels?.filter(level => level !== 'default')
  ?? ['none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max'])
const caps = computed(() => metadata.value.capabilities!)
const priceKeys = computed(() => allPriceKeys.filter(key => {
  if (key === 'input_audio') return caps.value.input_modalities?.includes('audio')
  if (key === 'output_audio') return caps.value.output_modalities?.includes('audio')
  return true
}))
const reasoning = computed(() => metadata.value.reasoning_options!)
const levelOptions = computed(() => levels.value.map(value => ({ value, label: t('provider.settings.' + value) })))
const effortOptions = computed(() => {
  const supported = reasoning.value.efforts
  return [
    { value: 'default', label: t('provider.settings.default') },
    ...levelOptions.value.filter(({ value }) => !supported || supported.includes(value) || value === effort.value),
  ]
})

function updateLevels(values: string[]) {
  reasoning.value.efforts = values.length ? values as ReasoningEffort[] : undefined
  if (effort.value && !values.includes(effort.value)) effort.value = undefined
}

watch(() => caps.value.reasoning, value => {
  if (value === false) effort.value = undefined
})
</script>

<style scoped>
.model-option {
  border-color: var(--color-border-control);
}

.model-option:hover {
  border-color: var(--color-accent-strong);
}

.model-option[aria-pressed="true"],
.model-option:has(:checked) {
  border-color: var(--color-accent);
  background-color: var(--color-accent-subtle);
}

.model-option[aria-pressed="true"] {
  color: var(--color-text-accent);
}
</style>
