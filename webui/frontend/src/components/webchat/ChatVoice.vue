<template>
  <div class="chat-media-link flex h-10 max-w-full items-center gap-2" :style="{ width: Math.min(254, 140 + duration * 3) + 'px' }">
    <audio ref="audio" :src="url" preload="metadata" @loadedmetadata="syncDuration" @durationchange="syncDuration"
      @timeupdate="updateTime" @play="start" @pause="playing = false" @ended="position = 0" @error="emit('error')" />
    <button type="button" class="grid h-8 w-8 shrink-0 place-items-center rounded-full bg-current hover:opacity-85"
      :aria-label="$t(playing ? 'sessions.history.pause_voice' : 'sessions.history.play_voice')" @click="toggle">
      <svg aria-hidden="true" class="h-4 w-4 fill-[var(--color-surface)]" viewBox="0 0 16 16">
        <path :d="playing ? 'M3 2h4v12H3zm6 0h4v12H9z' : 'M4 1v14l11-7z'" />
      </svg>
    </button>
    <div class="min-w-0 flex-1">
      <div class="relative flex h-6 items-center justify-between">
        <span v-for="(height, index) in bars" :key="index" class="w-[3px] rounded-full bg-current"
          :style="{ height: height + 'px', opacity: !position || index < bars.length * position / duration ? 1 : 0.32 }" />
        <input type="range" min="0" :max="duration" step="0.01" :value="position" :disabled="!duration"
          :aria-label="$t('sessions.history.playback_position')" :aria-valuetext="clock(position)"
          class="absolute inset-0 h-full w-full cursor-pointer opacity-0" @input="seek" />
      </div>
      <div class="whitespace-nowrap text-xs tabular-nums text-theme-subtle">
        {{ playing || position ? clock(position) + ' / ' : '' }}{{ clock(duration) }}
      </div>
    </div>
  </div>
</template>

<script lang="ts">
let active: HTMLAudioElement | undefined
</script>

<script setup lang="ts">
import { onBeforeUnmount, ref } from 'vue'

const props = defineProps<{ url: string; blob: Blob }>()
const emit = defineEmits<{ error: [] }>()
const audio = ref<HTMLAudioElement>()
const playing = ref(false)
const position = ref(0)
const duration = ref(0)
const bars = ref([4, 8, 14, 7, 19, 12, 6, 10, 16, 20, 9, 5, 12, 8, 16, 10, 6, 4])
let disposed = false

function clock(seconds: number) {
  return Math.floor(seconds / 60) + ':' + String(Math.floor(seconds % 60)).padStart(2, '0')
}

function start() {
  if (active && active !== audio.value) {
    active.pause()
    active.currentTime = 0
  }
  active = audio.value
  playing.value = true
}

async function toggle() {
  const player = audio.value
  if (!player) return
  if (!player.paused) return player.pause()
  try {
    await player.play()
  } catch (error) {
    if (!disposed && !(error instanceof DOMException && error.name === 'AbortError')) emit('error')
  }
}

function updateTime() {
  const player = audio.value
  position.value = player && !player.ended ? player.currentTime : 0
}

function seek(event: Event) {
  if (!audio.value) return
  position.value = audio.value.currentTime = (event.target as HTMLInputElement).valueAsNumber
}

function syncDuration() {
  const seconds = audio.value?.duration
  if (!seconds || !Number.isFinite(seconds) || seconds <= 0) return
  const firstDuration = duration.value === 0
  duration.value = seconds
  if (firstDuration) void loadWaveform(seconds)
}

async function loadWaveform(seconds: number) {
  // Bound decoding costs when opening long conversations.
  if (seconds > 120 || props.blob.size > 8 * 1024 * 1024 || !window.OfflineAudioContext) return
  try {
    const context = new OfflineAudioContext(1, 1, 8000)
    const buffer = await context.decodeAudioData(await props.blob.arrayBuffer())
    if (disposed) return
    const samples = buffer.getChannelData(0)
    const count = Math.min(38, 18 + Math.floor(seconds / 2))
    const peaks = Array.from({ length: count }, (_, i) => {
      let peak = 0
      const end = Math.floor((i + 1) * samples.length / count)
      for (let j = Math.floor(i * samples.length / count); j < end; j++) {
        peak = Math.max(peak, Math.abs(samples[j]!))
      }
      return peak
    })
    const max = Math.max(0.001, ...peaks)
    bars.value = peaks.map(peak => 4 + 16 * peak / max)
  } catch {
    // Native playback can still work when Web Audio cannot decode the format.
  }
}

onBeforeUnmount(() => {
  disposed = true
  if (active === audio.value) active = undefined
  audio.value?.pause()
})
</script>

<style scoped>
.relative:focus-within { outline: 2px solid currentColor; }
</style>
