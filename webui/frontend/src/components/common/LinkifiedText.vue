<template>
  <template v-for="(segment, index) in segments" :key="index">
    <a
      v-if="segment.url"
      :href="segment.url"
      target="_blank"
      rel="noopener noreferrer"
      class="underline underline-offset-2"
      :class="linkClass"
    >{{ segment.text }}</a>
    <template v-else>{{ segment.text }}</template>
  </template>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { linkifySegments } from '@/utils/linkify'

const props = defineProps<{ text: string; linkClass?: string }>()
const segments = computed(() => linkifySegments(props.text))
</script>
