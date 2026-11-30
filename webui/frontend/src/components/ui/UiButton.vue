<template>
  <button :type="type" :class="classes">
    <slot />
  </button>
</template>

<script setup lang="ts">
import { computed } from 'vue'

type Variant = 'primary' | 'secondary' | 'danger' | 'success'

const props = withDefaults(defineProps<{
  variant?: Variant
  type?: 'button' | 'submit' | 'reset'
  dimWhenDisabled?: boolean
}>(), {
  variant: 'primary',
  type: 'button',
  dimWhenDisabled: true,
})

const variantClasses: Record<Variant, string> = {
  primary: 'bg-[var(--color-button-primary-bg)] dark:bg-[var(--color-button-primary-hover-bg)] text-[var(--color-button-primary-text)] hover:bg-[var(--color-button-primary-hover-bg)] dark:hover:bg-[var(--color-button-primary-bg)]',
  secondary: 'border border-control text-theme-body hover:bg-gray-50 dark:hover:bg-gray-700',
  danger: 'bg-red-600 dark:bg-red-700 text-white hover:bg-red-700 dark:hover:bg-red-600',
  success: 'bg-green-600 dark:bg-green-700 text-white hover:bg-green-700 dark:hover:bg-green-600',
}

const classes = computed(() => [
  'px-4 py-2 rounded-lg transition-colors',
  props.dimWhenDisabled ? 'disabled:opacity-50 disabled:cursor-not-allowed' : '',
  variantClasses[props.variant],
])
</script>