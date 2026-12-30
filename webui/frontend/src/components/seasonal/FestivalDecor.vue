<template>
  <div aria-hidden="true" class="festival" :class="{ compact, still }">
    <template v-if="newYear">
      <svg v-for="(position, i) in bursts" :key="i" class="burst" :style="position" viewBox="-50 -50 100 100">
        <g v-for="n in 12" :key="n" :transform="`rotate(${n * 30})`" stroke-linecap="round">
          <path d="M0 -14V-33 M0 -40v1" stroke="#eca124" stroke-width="2.6" />
          <path d="M6 -22l2 -8" stroke="currentColor" stroke-width="2" />
        </g>
      </svg>
      <svg class="charm" viewBox="0 0 112 104">
        <path d="M14 0v41M97 0v27M56 0v14" fill="none" stroke="#cc8423" stroke-width="1.5" />
        <g fill="#ffcf49" stroke="#d88921" stroke-linejoin="round">
          <path v-for="x in [14, 97]" :key="x" :transform="`translate(${x} ${x === 14 ? 47 : 31})`"
            d="M0 -12 3 -4 12 -3 5 3 7 11 0 7 -7 11 -5 3 -12 -3 -3 -4Z" />
        </g>
        <g fill="none" stroke="#de2532" stroke-width="3.6" stroke-linejoin="round">
          <path v-for="angle in [0, 90, 180, 270]" :key="angle" :transform="`rotate(${angle} 56 42)`"
            d="M46 32L60 18C68 10 44 10 52 18L66 32" />
          <path d="M56 22L76 42 56 62 36 42Z M41 37L61 57M46 32L66 52M51 27L71 47
                   M41 47L61 27M46 52L66 32M51 57L71 37" />
        </g>
        <path d="M56 72L50 98Q56 100 62 98Z" fill="#e52a30" />
        <path d="M56 77v21M54 78l-2 20M58 78l2 20" stroke="#ff7954" />
        <g fill="#ffcf49" stroke="#c77a1f">
          <circle cx="56" cy="12" r="3" />
          <circle cx="56" cy="42" r="4" />
          <circle cx="56" cy="73" r="4" />
        </g>
      </svg>
    </template>
    <template v-else>
      <div v-for="(style, i) in drops" :key="i" class="drop" :style="style">
        <svg v-if="i % 5 === 0" viewBox="0 0 16 22">
          <rect width="16" height="22" rx="2" fill="#d72c29" />
          <path d="M0 2Q8 14 16 2" stroke="#ffd579" fill="#fc5341" />
          <circle cx="8" cy="8" r="2.5" fill="#ffdc78" />
        </svg>
      </div>
      <svg class="charm" viewBox="0 0 112 104">
        <path d="M36 0v23M88 0v29M36 68v24M88 64v33" stroke="#c52426" stroke-width="2" />
        <path d="M36 76l-4 21h8ZM88 73l-4 27h8Z" fill="#eb3730" />
        <g fill="#ffcd59" stroke="#bc721c">
          <rect x="22" y="14" width="28" height="56" rx="3" />
          <circle cx="36" cy="76" r="3" />
          <circle cx="88" cy="72" r="3" />
        </g>
        <ellipse cx="36" cy="42" rx="33" ry="24" fill="#bc1826" />
        <ellipse cx="36" cy="42" rx="24" ry="24" fill="#ed3529" stroke="#ff9854" />
        <path d="M36 20Q15 42 36 64Q57 42 36 20" fill="none" stroke="#ff9860" />
        <path d="M36 25l17 17-17 17-17-17Z" fill="#ffdd76" />
        <text x="36" y="49" text-anchor="middle" fill="#a81c22" font-family="KaiTi, serif" font-size="18" font-weight="bold">福</text>
        <g fill="none" stroke="#df292b" stroke-width="3.5" stroke-linejoin="round">
          <path d="M88 42C65 20 111 20 88 42L78 52Q64 66 78 66Q92 66 78 52L88 42 98 52Q112 66 98 66Q84 66 98 52Z" />
          <path d="M88 33l16 16-16 16-16-16ZM82 39l16 16M78 43l16 16M94 39 78 55M98 43 82 59" />
        </g>
      </svg>
    </template>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useSeasonalAppearance } from '@/composables/useSeasonalTouches'

const { density, still } = useSeasonalAppearance()
const props = defineProps<{ newYear: boolean; compact?: boolean }>()
const positions = props.compact
  ? [[49, 45], [85, 66], [52, 2]]
  : [[18, 33], [78, 12], [84, 66], [8, 74], [28, 6], [71, 80]]
const bursts = computed(() => positions
  .slice(0, (props.compact ? 2 : 4) * density.value)
  .map(([x, y], i) => ({ left: x + '%', top: y + '%', animationDelay: `-${i * 5.2 / ((props.compact ? 2 : 4) * density.value) + 0.6}s` })))
const drops = computed(() => {
  const count = Math.round((props.compact ? 7 : 35) * density.value)
  return Array.from({ length: count }, (_, i) => {
    const duration = (props.compact ? 6 : 13) + i % 6
    return {
      left: (props.compact ? 46 + i * 19 % 51 : (i * 37 + 4) % 98) + '%',
      animationDuration: duration + 's',
      animationDelay: -duration * ((i * 0.618 + 0.32) % 1) + 's',
    }
  })
})
</script>

<style scoped>
.festival {
  position: fixed;
  inset: 0;
  pointer-events: none;
  overflow: hidden;
  container-type: size;
}

.compact { position: absolute; }

.charm {
  position: absolute;
  top: 0;
  left: 7%;
  width: clamp(82px, 12vw, 148px);
}

.compact .charm {
  left: auto;
  right: 5%;
  width: min(37%, 98px);
}

.burst {
  position: absolute;
  width: min(16%, 124px);
  color: #e45b50;
  animation: burst 5.2s ease-out infinite;
}

.dark .burst { color: #fff3b6; }
.compact .burst { width: 40px; }

@keyframes burst {
  0%, 45%, 100% { transform: scale(0.08); opacity: 0; }
  9% { opacity: 0.95; }
  40% { transform: scale(1); opacity: 0; }
}

.drop {
  position: absolute;
  top: -24px;
  width: 4px;
  height: 4px;
  background: #ffc447;
  box-shadow: 0 0 7px #ffb424;
  border-radius: 50%;
  animation: drift linear infinite;
}

.drop:nth-child(5n + 1) {
  width: 14px;
  height: auto;
  background: none;
  box-shadow: none;
}

.compact .drop:nth-child(5n + 1) { width: 10px; }

@keyframes drift {
  from { transform: translate(-5px, 0) rotate(-18deg); }
  50% { transform: translate(6px, calc(50cqh + 12px)) rotate(18deg); }
  to { transform: translate(-5px, calc(100cqh + 26px)) rotate(-18deg); }
}

.still .drop { animation-play-state: paused; }
.still .burst { animation: none; opacity: 0.6; }

@media (prefers-reduced-motion: reduce) {
  .drop { animation-play-state: paused; }
  .burst { animation: none; opacity: 0.6; }
}
</style>
