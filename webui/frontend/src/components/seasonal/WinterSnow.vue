<template>
  <div aria-hidden="true" class="snow" :class="{ compact }">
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
const props = defineProps<{ compact?: boolean }>()

// Stagger the initial positions so the first frame also works as a still image.
const flakes = Array.from({ length: props.compact ? 8 : 36 }, (_, i) => {
  const duration = (props.compact ? 7 : 16) + (i * 7) % 11
  return {
    left: `${(i * 37 + 3) % 99}%`,
    width: `${(props.compact ? 6 : 9) + (i * 3) % 7}px`,
    opacity: 0.24 + (i % 4) * 0.1,
    animationDuration: `${duration}s`,
    animationDelay: `${-duration * ((i * 0.618 + 0.15) % 1)}s`,
  }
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

.compact {
  position: absolute;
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

@media (prefers-reduced-motion: reduce) {
  .snow svg { animation-play-state: paused; }
}
</style>
