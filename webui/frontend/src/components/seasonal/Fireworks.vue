<template>
  <canvas ref="canvas" aria-hidden="true" class="pointer-events-none fixed inset-0 z-50 h-full w-full" />
</template>

<script setup lang="ts">
import { onMounted, onUnmounted, ref } from 'vue'
import { useSeasonalAppearance } from '@/composables/useSeasonalTouches'

const props = defineProps<{ mode: 'midnight' | 'greeting'; start: number }>()
const emit = defineEmits<{ finished: [] }>()
const { density } = useSeasonalAppearance()
const canvas = ref<HTMLCanvasElement>()
const reduced = window.matchMedia('(prefers-reduced-motion: reduce)')
let frame = 0

// Burst time relative to start, horizontal and vertical position, radius scale.
const bursts = props.mode === 'greeting' ? [
  [.65, .16 + Math.random() * .16, .23 + Math.random() * .16, .85],
  [.98, .68 + Math.random() * .16, .2 + Math.random() * .18, .9],
  [1.42, .42 + Math.random() * .16, .19 + Math.random() * .1, 1.08],
] : [
  [0, .22, .29, 1], [.35, .79, .34, .88],
  [1.8, .87, .54, .65], [2.4, .13, .48, .72],
  [3.8, .68, .24, 1], [4.6, .29, .37, .92],
  [6, .15, .27, .78], [6.4, .84, .42, .86],
  [8.1, .26, .45, .78], [8.25, .74, .45, .78],
  [9.3, .14, .25, .82], [9.3, .86, .25, .82], [9.65, .5, .24, 1.1],
]
const maxLife = 2.3
const endTime = bursts[bursts.length - 1][0] + maxLife
const show = bursts.map(([time, x, y, size], index) => ({
  time, x, y, size,
  launchDuration: props.mode === 'greeting' ? .65 : 1,
  sparks: Array.from({ length: 120 }, (_, i) => {
    const angle = i * 2.39996 + index + Math.random() * .06
    const speed = (i % 3 ? .73 : .31) + Math.random() * .34
    return {
      dx: Math.cos(angle) * speed, dy: Math.sin(angle) * speed,
      life: 1.35 + Math.random() * .95,
      color: i % 5 === 0 ? '#fff1b0' : (i + index) % 3 ? '#ff9d18' : '#ff4545',
    }
  }),
}))

function render() {
  cancelAnimationFrame(frame)
  const el = canvas.value
  const ctx = el?.getContext('2d')
  if (!el || !ctx || reduced.matches) {
    if (el && ctx) ctx.clearRect(0, 0, el.width, el.height)
    if (props.mode === 'greeting') emit('finished')
    return
  }
  const width = el.clientWidth
  const height = el.clientHeight
  const ratio = Math.min(window.devicePixelRatio, 2)
  const w = Math.round(width * ratio)
  const h = Math.round(height * ratio)
  if (el.width !== w || el.height !== h) {
    el.width = w
    el.height = h
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0)
    ctx.lineCap = 'round'
  }
  ctx.clearRect(0, 0, width, height)
  const elapsed = (Date.now() - props.start) / 1000
  if (props.mode === 'greeting' && elapsed >= endTime) {
    emit('finished')
    return
  }
  for (const burst of show) {
    const age = elapsed - burst.time
    if (age < -burst.launchDuration || age >= maxLife) continue
    const x = width * burst.x
    const y = height * burst.y
    const radius = Math.min(width * .21, height * .2, 230) * burst.size
    if (age < 0) {
      const travel = height - y
      const phase = age / burst.launchDuration
      const head = y + travel * phase ** 2
      const tail = y + travel * (phase - .15) ** 2
      const trail = ctx.createLinearGradient(0, head, 0, tail)
      trail.addColorStop(0, '#ffdc70')
      trail.addColorStop(1, '#ff962000')
      ctx.globalAlpha = .92
      ctx.fillStyle = trail
      ctx.fillRect(x - 1, head, 2, tail - head)
      ctx.fillStyle = '#fff4bd'
      ctx.fillRect(x - 1.5, head, 3, 4)
      continue
    }

    // Evaluate drag and gravity from wall time so dropped frames never slow the show.
    const distance = radius * (1 - Math.exp(-2.7 * age))
    const fall = radius * .14 * age ** 2
    const glow = ctx.createRadialGradient(x, y, 0, x, y, radius)
    glow.addColorStop(0, '#ffbd42')
    glow.addColorStop(1, '#ff582000')
    ctx.globalAlpha = .34 * Math.exp(-3 * age)
    ctx.fillStyle = glow
    ctx.fillRect(x - radius, y - radius, radius * 2, radius * 2)
    for (let i = 0; i < 80 * density.value; i++) {
      const spark = burst.sparks[i]
      if (age >= spark.life) continue
      const px = x + distance * spark.dx
      const py = y + distance * spark.dy + fall
      const length = Math.min(distance, radius * .4 * Math.exp(-2.3 * age))
      ctx.globalAlpha = Math.min(.95, (spark.life - age) * 1.3) * (.83 + .17 * Math.cos(i + age * 24))
      const tx = px - length * spark.dx
      const ty = py - length * spark.dy - age * radius * .024
      const streak = ctx.createLinearGradient(tx, ty, px, py)
      streak.addColorStop(0, spark.color + '00')
      streak.addColorStop(1, spark.color)
      ctx.strokeStyle = streak
      ctx.lineWidth = i % 4 ? 1.5 : 2.3
      ctx.beginPath()
      ctx.moveTo(tx, ty)
      ctx.lineTo(px, py)
      ctx.stroke()
      ctx.fillStyle = spark.color
      ctx.fillRect(px - 1.4, py - 1.4, 2.8, 2.8)
      ctx.globalAlpha *= .32
      ctx.fillRect(px - 2.5, py - 2.5, 5, 5)
      if (i % 2 === 0) {
        const lag = .12 + (i % 7) * .03
        ctx.fillRect(px - distance * spark.dx * lag, py - distance * spark.dy * lag + fall * lag, 1.6, 1.6)
      }
      ctx.fillStyle = '#fff2be'
      ctx.fillRect(px - 1, py - 1, 2, 2)
    }
  }
  frame = requestAnimationFrame(render)
}

onMounted(() => {
  reduced.addEventListener('change', render)
  render()
})
onUnmounted(() => {
  reduced.removeEventListener('change', render)
  cancelAnimationFrame(frame)
})
</script>
