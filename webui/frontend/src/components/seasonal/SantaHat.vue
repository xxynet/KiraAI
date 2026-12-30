<template>
  <svg aria-hidden="true" class="pointer-events-none" :style="{ scale: 0.7 + density * 0.3 }" viewBox="0 0 48 36" fill="none">
    <g stroke-linejoin="round" stroke-width="1.2">
      <path d="M10 27C12 15 18 3 27 3c8 0 12 7 15 16l-6 1-5-6 5 13Z" fill="#e63946" stroke="#a71d32" />
      <path d="M28 9q4 9 0 16h8l-5-11Z" fill="#b91c36" />
      <path d="M17 17q3-7 8-9" stroke="#ff8580" stroke-width="2.4" stroke-linecap="round" />
      <g fill="#fffafa" stroke="#b9cada">
        <path d="M7 24q15-5 30 0c5 2 3 11-2 10q-13-4-26 0c-6 1-7-8-2-10Z" />
        <circle cx="41" cy="19" r="5.5" />
      </g>
    </g>
  </svg>
</template>

<script setup lang="ts">
import { useSeasonalAppearance } from '@/composables/useSeasonalTouches'

const { density } = useSeasonalAppearance()
</script>
