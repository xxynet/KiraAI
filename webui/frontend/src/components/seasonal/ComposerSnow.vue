<template>
  <div v-if="snow" class="frost" aria-hidden="true"></div>
  <div v-if="snow" class="composer-snow" aria-hidden="true">
    <WinterSnow v-if="!covered" contained />
    <svg class="drift" viewBox="0 0 600 6" preserveAspectRatio="none">
      <path
        d="M0 6 Q5 1 15 1.5 L25 1 33 2 46 1.5 66 2 75 1 79 1.7 112 1.5
           L122 0.8 127 1.5 135 1 144 2 171 1.8 177 1 182 2 214 1.2 221 1.8
           L245 1 250 2 266 1.3 273 2 292 1.4 308 1.8 323 1 348 1.5 358 1
           L372 2 389 1.3 394 2 414 1 431 1.8 456 1.2 462 2 488 1 495 1.6
           L516 1.3 522 2 540 1.5 553 2 566 0.8 574 1.6 585 1.3 Q595 1 600 6
           Q596 5 589 5 H11 Q4 5 0 6Z"
      />
    </svg>
  </div>
</template>

<script setup lang="ts">
import { useSeasonalTouches } from '@/composables/useSeasonalTouches'
import WinterSnow from './WinterSnow.vue'

defineProps<{ covered: boolean }>()
const { composerSnow: snow } = useSeasonalTouches()
</script>

<style scoped>
.frost {
  position: absolute;
  inset: 0;
  border-radius: inherit;
  overflow: hidden;
  pointer-events: none;
  z-index: -1;
}

.frost::before,
.frost::after {
  content: '';
  position: absolute;
  width: min(42%, 220px);
  aspect-ratio: 2;
  background: url('./frost.svg') no-repeat center / contain;
  opacity: 0.78;
}

.frost::before {
  top: 0;
  right: 0;
}

.frost::after {
  bottom: 0;
  left: 0;
  width: min(31%, 126px);
  opacity: 0.92;
  transform: rotate(180deg);
}

.composer-snow {
  position: absolute;
  inset: auto 0 calc(100% + 3px);
  height: clamp(54px, 9dvh, 88px);
  pointer-events: none;
}

.drift {
  position: absolute;
  inset: auto 16px -1px;
  width: calc(100% - 32px);
  height: 6px;
  fill: #d3e3f3;
}
</style>
