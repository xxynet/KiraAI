<template>
  <div aria-hidden="true" class="snow" :class="{ compact, contained, still }">
    <svg
      v-for="flake in flakes"
      :key="flake.left"
      :style="flake"
      viewBox="0 0 24 24"
      stroke="currentColor"
      stroke-width="1.8"
      stroke-linecap="round"
      fill="none"
    >
      <path v-for="angle in [0, 60, 120]" :key="angle" :transform="`rotate(${angle} 12 12)`"
        d="M12 1v22M9 4l3 3 3-3M9 20l3-3 3 3" />
    </svg>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useSeasonalAppearance } from '@/composables/useSeasonalTouches'

const { density, still } = useSeasonalAppearance()
const props = defineProps<{ compact?: boolean; contained?: boolean }>()

// Stagger the initial positions so the first frame also works as a still image.
const flakes = computed(() => {
  const count = Math.round((props.compact ? 8 : props.contained ? 18 : 36) * density.value)
  return Array.from({ length: count }, (_, i) => {
    const duration = (props.contained ? 4 : props.compact ? 7 : 16) + (i * 7) % (props.contained ? 5 : 11)
    const left = props.contained ? 2 + i * 96 / count + i % 3 : (i * 37 + 3) % 99
    return {
      left: `${left}%`,
      width: `${(props.compact ? 6 : 9) + (i * 3) % 7}px`,
      opacity: 0.24 + (i % 4) * 0.1,
      animationDuration: `${duration}s`,
      animationDelay: `${-duration * ((i * 0.618 + 0.15) % 1)}s`,
    }
  })
})
</script>

<style scoped>
.snow {
  position: fixed;
  inset: 0;
  overflow: hidden;
  pointer-events: none;
  container-type: size;
  color: #5799cd;
}

.dark .snow {
  color: #def4ff;
}

.contained,
.compact {
  position: absolute;
}

.contained {
  mask-image: linear-gradient(transparent, black 55%);
}

@media (max-width: 640px) {
  .contained svg:nth-child(even) { display: none; }
}

.compact {
  mask-image: linear-gradient(to right, transparent 38%, black 62%);
}

.snow svg {
  position: absolute;
  top: -18px;
  animation: snowfall linear infinite;
}

@keyframes snowfall {
  from { transform: translate(-6px, 0); }
  50% { transform: translate(9px, calc(50cqh + 10px)) rotate(70deg); }
  to { transform: translate(-6px, calc(100cqh + 20px)) rotate(145deg); }
}

.still svg { animation-play-state: paused; }

@media (prefers-reduced-motion: reduce) {
  .snow svg { animation-play-state: paused; }
}
</style>
