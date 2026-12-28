<template>
  <button
    type="button"
    class="shrink-0 px-2 py-0.5 text-xs rounded-full border border-red-300 bg-red-50 text-red-800 dark:border-red-400/40 dark:bg-red-500/15 dark:text-red-300 hover:bg-red-100 dark:hover:bg-red-500/25 transition-colors"
    :aria-label="$t('adapter.error_details')"
    @click="visible = true"
  >
    {{ $t('adapter.error_label') }}
  </button>
  <Modal
    v-model="visible"
    content-class="max-w-3xl"
    :title="$t('adapter.error_details')"
  >
    <div class="px-6 py-4 overflow-y-auto">
      <p class="whitespace-pre-wrap break-words text-sm text-theme-body">{{ error.message }}</p>
      <div v-if="error.traceback" class="markdown-body text-sm">
        <div class="md-code-block">
          <div class="md-code-head">{{ $t('adapter.error_traceback') }}</div>
          <pre class="md-code-body"><code>{{ error.traceback }}</code></pre>
        </div>
      </div>
    </div>
  </Modal>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import Modal from '@/components/common/Modal.vue'
import type { AdapterError } from '@/types'

defineProps<{ error: AdapterError }>()
const visible = ref(false)
</script>
