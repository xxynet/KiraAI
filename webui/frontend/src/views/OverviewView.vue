<template>
  <div>
    <div class="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-6 mb-6">
      <!-- Uptime -->
      <div class="glass-card rounded-lg p-6">
        <div class="flex items-center justify-between">
          <div>
            <p class="text-sm text-theme-supporting">{{ $t('overview.runtime_duration') }}</p>
            <p class="text-2xl font-bold text-theme-high mt-2">{{ formattedUptime }}</p>
          </div>
          <div class="bg-status-info-soft rounded-full p-3">
            <IconClock class="w-6 h-6 text-status-info" />
          </div>
        </div>
      </div>

      <!-- Total Messages -->
      <div class="glass-card rounded-lg p-6">
        <div class="flex items-center justify-between">
          <div>
            <p class="text-sm text-theme-supporting">{{ $t('overview.total_messages') }}</p>
            <p class="text-2xl font-bold text-theme-high mt-2">{{ overview?.total_messages ?? 0 }}</p>
          </div>
          <div class="bg-status-success-soft rounded-full p-3">
            <IconChat class="w-6 h-6 text-status-success" />
          </div>
        </div>
      </div>

      <!-- Adapter Count -->
      <div class="glass-card rounded-lg p-6">
        <div class="flex items-center justify-between">
          <div>
            <p class="text-sm text-theme-supporting">{{ $t('overview.adapter_count') }}</p>
            <p class="text-2xl font-bold text-theme-high mt-2">
              {{ overview?.active_adapters ?? 0 }} / {{ overview?.total_adapters ?? 0 }}
            </p>
          </div>
          <div class="bg-status-violet-soft rounded-full p-3">
            <IconTerminal class="w-6 h-6 text-status-violet" />
          </div>
        </div>
      </div>

      <!-- Memory Usage -->
      <div class="glass-card rounded-lg p-6">
        <div class="flex items-center justify-between">
          <div>
            <p class="text-sm text-theme-supporting">{{ $t('overview.memory_usage') }}</p>
            <p class="text-2xl font-bold text-theme-high mt-2">
              {{ overview?.memory_usage ?? 0 }} MB
            </p>
          </div>
          <div class="bg-status-warning-soft rounded-full p-3">
            <IconCpu class="w-6 h-6 text-status-warning" />
          </div>
        </div>
      </div>
    </div>

    <!-- Message Distribution Charts -->
    <div class="grid grid-cols-1 lg:grid-cols-5 gap-6 mb-6">
      <!-- Line chart: hourly messages (wider) -->
      <div class="glass-card rounded-lg p-6 lg:col-span-3">
        <h3 class="text-lg font-semibold text-theme-strong mb-4">{{ $t('overview.hourly_messages') }}</h3>
        <div ref="lineChartRef" class="w-full" style="height: 300px"></div>
      </div>
      <!-- Pie chart: platform distribution -->
      <div class="glass-card rounded-lg p-6 lg:col-span-2">
        <h3 class="text-lg font-semibold text-theme-strong mb-4">{{ $t('overview.platform_distribution') }}</h3>
        <div ref="pieChartRef" class="w-full" style="height: 300px"></div>
      </div>
    </div>

    <!-- LLM Stats -->
    <div class="glass-card rounded-lg p-6 mb-6">
      <h3 class="text-lg font-semibold text-theme-strong mb-4">{{ $t('overview.llm_title') }}</h3>
      <div class="grid grid-cols-2 md:grid-cols-4 gap-4">
        <div>
          <p class="text-xs text-theme-subtle">{{ $t('overview.llm_calls') }}</p>
          <p class="text-xl font-bold text-theme-high">{{ llmCalls }}</p>
        </div>
        <div>
          <p class="text-xs text-theme-subtle">{{ $t('overview.llm_tokens') }}</p>
          <p class="text-xl font-bold text-theme-high">{{ llmTokens }}</p>
        </div>
        <div>
          <p class="text-xs text-theme-subtle">{{ $t('overview.llm_success_rate') }}</p>
          <p class="text-xl font-bold text-theme-high">{{ llmSuccessRate }}</p>
        </div>
        <div>
          <p class="text-xs text-theme-subtle">{{ $t('overview.llm_avg_response') }}</p>
          <p class="text-xl font-bold text-theme-high">{{ llmAvgResponse }}</p>
        </div>
      </div>
      <!-- Model Usage Charts -->
      <div class="grid grid-cols-1 lg:grid-cols-2 gap-4 mt-4" v-if="llmShowModelChart">
        <div>
          <p class="text-xs text-theme-subtle mb-1">{{ $t('overview.pie_tooltip_model_usage') }}</p>
          <div ref="modelChartRef" class="w-full" style="height: 200px"></div>
        </div>
        <div>
          <p class="text-xs text-theme-subtle mb-1">{{ $t('overview.llm_tokens') }}</p>
          <div ref="tokenChartRef" class="w-full" style="height: 200px"></div>
        </div>
      </div>
    </div>

    <!-- Cache Hit Rate Chart -->
    <div class="glass-card rounded-lg p-6 mb-6">
      <div class="flex items-center justify-between mb-4">
        <h3 class="text-lg font-semibold text-theme-strong">{{ $t('overview.cache_hit_title') }}</h3>
        <div class="text-sm text-theme-supporting">
          {{ $t('overview.cache_hit_avg') }}:
          <span class="text-theme-high font-semibold">{{ cacheHitAvgLabel }}</span>
        </div>
      </div>
      <div v-if="hasCacheHitData" ref="cacheChartRef" class="w-full" style="height: 300px"></div>
      <div v-else class="flex items-center justify-center text-theme-supporting text-sm" style="height: 300px">
        {{ $t('overview.cache_hit_empty') }}
      </div>
    </div>

    <!-- Plugin Widgets: Small Cards -->
    <div v-if="smallWidgets.length"
         class="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-6 mb-6">
      <div v-for="w in smallWidgets" :key="w.widget_id" class="glass-card rounded-lg p-6">
        <div class="flex items-center justify-between">
          <div>
            <p class="text-sm text-theme-supporting">{{ resolveWidgetLabel(w.label) }}</p>
            <p class="text-2xl font-bold text-theme-high mt-2">{{ w.content }}</p>
          </div>
          <div class="rounded-full p-3" :class="widgetBgClass(w.color)">
            <component :is="resolveWidgetIcon(w.icon)"
                       class="w-6 h-6" :class="widgetFgClass(w.color)" />
          </div>
        </div>
      </div>
    </div>

    <!-- Plugin Widgets: Wide Cards -->
    <template v-for="w in wideWidgets" :key="w.widget_id">
      <div class="glass-card rounded-lg p-6 mb-6">
        <h3 class="text-lg font-semibold text-theme-strong mb-4">
          {{ resolveWidgetLabel(w.label) }}
        </h3>
        <div class="widget-html-content" v-html="DOMPurify.sanitize(w.content)"></div>
      </div>
    </template>

  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted, watch, nextTick } from 'vue'
import { useI18n } from 'vue-i18n'
import DOMPurify from 'dompurify'
import * as echarts from 'echarts'
import { IconClock, IconChat, IconTerminal, IconCpu } from '@/components/icons'
import { getOverview } from '@/api/overview'
import type { OverviewResponse, OverviewWidget, LLMModelStat, CacheHitHourlyPoint } from '@/types'
import { Box } from '@element-plus/icons-vue'
import { iconMap } from '@/utils/iconMap'
import { useTheme } from '@/composables/useTheme'

const { t, locale } = useI18n()
const { isDark } = useTheme()
const overview = ref<OverviewResponse | null>(null)
const runtimeSeconds = ref(0)
const lineChartRef = ref<HTMLElement | null>(null)
const pieChartRef = ref<HTMLElement | null>(null)
const modelChartRef = ref<HTMLElement | null>(null)
const tokenChartRef = ref<HTMLElement | null>(null)
const cacheChartRef = ref<HTMLElement | null>(null)
let lineChart: echarts.ECharts | null = null
let pieChart: echarts.ECharts | null = null
let modelChart: echarts.ECharts | null = null
let tokenChart: echarts.ECharts | null = null
let cacheChart: echarts.ECharts | null = null
let refreshTimer: ReturnType<typeof setInterval> | null = null
let runtimeTimer: ReturnType<typeof setInterval> | null = null
let resizeObserver: ResizeObserver | null = null
let inFlight = false
let disposed = false

const formattedUptime = computed(() => {
  const raw = Number(runtimeSeconds.value)
  const s = Number.isFinite(raw) ? Math.max(0, Math.floor(raw)) : 0
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  const sec = s % 60
  return `${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}:${String(sec).padStart(2, '0')}`
})

/* ---- LLM computed properties ---- */

function formatNumber(n: number): string {
  if (n >= 1_000_000) return (n / 1_000_000).toFixed(1) + 'M'
  if (n >= 1_000) return (n / 1_000).toFixed(1) + 'K'
  return String(n)
}

const llmSummary = computed(() => overview.value?.llm_summary)
const llmCalls = computed(() => formatNumber(llmSummary.value?.total_calls ?? 0))

const llmTokens = computed(() => {
  const s = llmSummary.value
  if (!s) return '0'
  return formatNumber(s.total_input_tokens + s.total_output_tokens)
})

const llmSuccessRate = computed(() => {
  const s = llmSummary.value
  if (!s || s.total_calls === 0) return '-'
  return (s.success_count / s.total_calls * 100).toFixed(1) + '%'
})

const llmAvgResponse = computed(() => {
  const s = llmSummary.value
  if (!s || s.total_calls === 0) return '-'
  const avg = s.total_response_ms / s.total_calls
  return avg < 1000 ? Math.round(avg) + ' ms' : (avg / 1000).toFixed(1) + ' s'
})

const llmShowModelChart = computed(() =>
  (llmSummary.value?.by_model?.length ?? 0) > 0,
)

/* ---- Plugin widget helpers ---- */

function resolveWidgetLabel(label: string | Record<string, string>): string {
  if (typeof label === 'string') return label
  const loc = locale.value
  return label[loc] || label['en'] || Object.values(label)[0] || ''
}

function resolveWidgetIcon(iconName: string) {
  return iconMap[iconName] || Box
}

const widgetBgClasses: Record<string, string> = {
  blue:   'bg-status-info-soft',
  green:  'bg-status-success-soft',
  purple: 'bg-status-violet-soft',
  yellow: 'bg-status-warning-soft',
  red:    'bg-red-100',
  gray:   'bg-gray-100',
}
const widgetFgClasses: Record<string, string> = {
  blue:   'text-status-info',
  green:  'text-status-success',
  purple: 'text-status-violet',
  yellow: 'text-status-warning',
  red:    'text-status-danger',
  gray:   'text-theme-supporting',
}

function widgetBgClass(color: string) {
  return widgetBgClasses[color] || widgetBgClasses.blue
}
function widgetFgClass(color: string) {
  return widgetFgClasses[color] || widgetFgClasses.blue
}

const smallWidgets = computed(() =>
  (overview.value?.widgets || [])
    .filter(w => w.size === 'small')
    .sort((a, b) => a.order - b.order),
)

const wideWidgets = computed(() =>
  (overview.value?.widgets || [])
    .filter(w => w.size === 'wide')
    .sort((a, b) => a.order - b.order),
)

/* ---- Charts ---- */

/** Return color tokens for the current theme. */
function themeTokens(dark: boolean) {
  return {
    tooltipBg: dark ? 'rgba(30,41,59,0.94)' : 'rgba(255,255,255,0.9)',
    tooltipBorder: dark ? '#4b5563' : '#e5e7eb',
    tooltipText: dark ? '#e5e7eb' : '#1f2937',
    axisLabel: dark ? '#9ca3af' : '#6b7280',
    axisLine: dark ? '#374151' : '#e5e7eb',
    splitLine: dark ? '#1f2937' : '#f3f4f6',
    legendText: dark ? '#9ca3af' : '#6b7280',
    seriesBlue: '#3b82f6',
    areaGradientTop: dark ? 'rgba(59,130,246,0.25)' : 'rgba(59,130,246,0.3)',
    areaGradientBottom: dark ? 'rgba(59,130,246,0.01)' : 'rgba(59,130,246,0.02)',
  }
}

function hourlyWindow(start: number) {
  return Array.from({ length: 24 }, (_, i) => start + i * 3600)
}

const messageHours = computed(() => {
  const counts = new Map(overview.value?.message_hourly.map(p => [p.hour_ts, p.count]))
  const hours = hourlyWindow(Math.floor(Date.now() / 3600000) * 3600 - 23 * 3600)
  return { hours, counts: hours.map(hour => counts.get(hour) ?? 0) }
})

// Use the same window as the server's token-weighted average.
const cacheHours = computed(() => overview.value ? hourlyWindow(overview.value.cache_hit_since_ts) : [])

// Round directly from token counts, since the API percentages already have two decimals.
function cacheHitRate(cached: number, input: number) {
  if (input <= 0) return null
  const value = Math.round(cached * 1000 / input) / 10
  return { value, label: `${value.toFixed(1)}%` }
}

const cacheHitSeries = computed(() => {
  const hours = cacheHours.value
  const byModel = new Map<string, Map<number, CacheHitHourlyPoint>>()
  for (const point of overview.value?.cache_hit_hourly ?? []) {
    if (!hours.includes(point.hour_ts)) continue
    let points = byModel.get(point.model)
    if (!points) {
      points = new Map()
      byModel.set(point.model, points)
    }
    points.set(point.hour_ts, point)
  }

  return Array.from(byModel, ([model, points]) => {
    let cached = 0, input = 0, calls = 0
    for (const point of points.values()) {
      cached += point.cached_tokens
      input += point.input_tokens
      calls += point.calls
    }
    return {
      model, label: model.trim() ? model : '—', calls,
      cached, input, avg: cacheHitRate(cached, input),
      points: hours.map(hour => {
        const p = points.get(hour)
        return p && { ...p, rate: cacheHitRate(p.cached_tokens, p.input_tokens) }
      }),
    }
  }).sort((a, b) => b.calls - a.calls || a.model.localeCompare(b.model))
})

const cacheHitAvgLabel = computed(() => {
  let cached = 0, input = 0
  for (const model of cacheHitSeries.value) {
    cached += model.cached
    input += model.input
  }
  return cacheHitRate(cached, input)?.label ?? '-'
})

const hasCacheHitData = computed(() => cacheHitSeries.value.length > 0)

function formatHourLabel(hourTs: number): string {
  const d = new Date(hourTs * 1000)
  const hh = String(d.getHours()).padStart(2, '0')
  const mm = String(d.getMinutes()).padStart(2, '0')
  return `${hh}:${mm}`
}

const platformColorMap: Record<string, string> = {
  qq: '#e74c3c',
  'qq official': '#1ebafc',
  telegram: '#3498db',
  discord: '#5865f2',
  wechat: '#27ae60',
  bilibili: '#fb7299',
  slack: '#4a154b',
  whatsapp: '#25d366',
}

function getPlatformColor(platform: string): string {
  return platformColorMap[platform.toLowerCase()] || '#7f8c8d'
}

interface HourlyTooltipItem {
  dataIndex: number
  seriesName: string
  marker: string
  value: number
}

function hourlyChartOptions(
  hours: number[],
  tok: ReturnType<typeof themeTokens>,
  formatRows: (items: HourlyTooltipItem[]) => string,
) {
  return {
    backgroundColor: 'transparent',
    tooltip: {
      trigger: 'axis',
      backgroundColor: tok.tooltipBg,
      borderColor: tok.tooltipBorder,
      borderWidth: 1,
      textStyle: { color: tok.tooltipText, fontSize: 13 },
      formatter: (params: HourlyTooltipItem | HourlyTooltipItem[]) => {
        const items = Array.isArray(params) ? params : [params]
        if (!items.length) return ''
        const hour = hours[items[0].dataIndex]
        const date = new Date(hour * 1000)
        const title = `${date.getMonth() + 1}/${date.getDate()} ${formatHourLabel(hour)}`
        return `<strong>${title}</strong><br/>${formatRows(items)}`
      },
    },
    xAxis: {
      type: 'category',
      data: hours.map(formatHourLabel),
      axisLabel: { color: tok.axisLabel, fontSize: 11 },
      axisLine: { lineStyle: { color: tok.axisLine } },
      axisTick: { alignWithLabel: true },
    },
  }
}

function buildLineOption(dark: boolean) {
  const tok = themeTokens(dark)
  const { hours, counts } = messageHours.value
  return {
    ...hourlyChartOptions(hours, tok, ([p]) => `${t('overview.hourly_tooltip')}: ${p.value}`),
    grid: { left: 50, right: 20, top: 20, bottom: 30 },
    yAxis: {
      type: 'value',
      minInterval: 1,
      axisLabel: { color: tok.axisLabel, fontSize: 11 },
      splitLine: { lineStyle: { color: tok.splitLine } },
    },
    series: [
      {
        type: 'line',
        data: counts,
        smooth: true,
        lineStyle: { color: tok.seriesBlue, width: 2 },
        itemStyle: { color: tok.seriesBlue },
        areaStyle: {
          color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
            { offset: 0, color: tok.areaGradientTop },
            { offset: 1, color: tok.areaGradientBottom },
          ]),
        },
        symbol: 'circle',
        symbolSize: 6,
      },
    ],
  }
}

function buildPieOption(data: OverviewResponse['message_by_platform'], dark: boolean) {
  const tok = themeTokens(dark)
  return {
    backgroundColor: 'transparent',
    tooltip: {
      trigger: 'item',
      backgroundColor: tok.tooltipBg,
      borderColor: tok.tooltipBorder,
      borderWidth: 1,
      textStyle: { color: tok.tooltipText, fontSize: 13 },
      formatter: (params: any) => {
        return `<strong>${params.name}</strong><br/>${t('overview.pie_tooltip_count')}: ${params.value}<br/>${t('overview.pie_tooltip_pct')}: ${params.percent}%`
      },
    },
    legend: {
      orient: 'horizontal',
      bottom: 0,
      left: 'center',
      textStyle: { color: tok.legendText, fontSize: 12 },
    },
    grid: { left: 0, right: 0, top: 0, bottom: 40 },
    series: [
      {
        type: 'pie',
        radius: ['40%', '65%'],
        center: ['50%', '45%'],
        avoidLabelOverlap: true,
        label: { show: false },
        emphasis: {
          label: { show: true, fontSize: 14, fontWeight: 'bold' },
          itemStyle: { shadowBlur: 10, shadowOffsetX: 0, shadowColor: 'rgba(0,0,0,0.15)' },
        },
        data: data.map(d => ({
          value: d.count,
          name: d.platform,
          itemStyle: { color: getPlatformColor(d.platform) },
        })),
      },
    ],
  }
}

/** Generate a distinct colour per model so the bar chart looks organised. */
const modelColors = ['#3b82f6', '#8b5cf6', '#f59e0b', '#10b981', '#ef4444', '#ec4899', '#14b8a6', '#f97316']

function buildModelOption(models: LLMModelStat[], dark: boolean) {
  const tok = themeTokens(dark)
  return {
    backgroundColor: 'transparent',
    tooltip: {
      trigger: 'axis',
      backgroundColor: tok.tooltipBg,
      borderColor: tok.tooltipBorder,
      borderWidth: 1,
      textStyle: { color: tok.tooltipText, fontSize: 13 },
      formatter: (params: any) => {
        const p = params[0]
        if (!p) return ''
        const m = models[p.dataIndex]
        const rate = m.calls > 0 ? (m.success / m.calls * 100).toFixed(1) : '-'
        return `<strong>${m.model}</strong><br/>${t('overview.pie_tooltip_count')}: ${m.calls}<br/>${t('overview.llm_success_rate')}: ${rate}%<br/>${t('overview.llm_avg_response')}: ${m.avg_response_ms}${t('overview.llm_ms')}`
      },
    },
    grid: { left: 30, right: 30, top: 10, bottom: 20 },
    xAxis: {
      type: 'category',
      data: models.map(m => {
        const parts = m.model.split('/')
        return parts[parts.length - 1]  // short name after the last /
      }),
      axisLabel: { color: tok.axisLabel, fontSize: 10, rotate: models.length > 4 ? 25 : 0 },
      axisLine: { lineStyle: { color: tok.axisLine } },
      axisTick: { alignWithLabel: true },
    },
    yAxis: {
      type: 'value',
      minInterval: 1,
      axisLabel: { color: tok.axisLabel, fontSize: 10 },
      splitLine: { lineStyle: { color: tok.splitLine } },
    },
    series: [
      {
        type: 'bar',
        data: models.map((m, i) => ({
          value: m.calls,
          itemStyle: { color: modelColors[i % modelColors.length] },
        })),
        barMaxWidth: 48,
      },
    ],
  }
}

function buildTokenOption(models: LLMModelStat[], dark: boolean) {
  const tok = themeTokens(dark)
  return {
    backgroundColor: 'transparent',
    tooltip: {
      trigger: 'axis',
      backgroundColor: tok.tooltipBg,
      borderColor: tok.tooltipBorder,
      borderWidth: 1,
      textStyle: { color: tok.tooltipText, fontSize: 13 },
      formatter: (params: any) => {
        const p = params[0]
        if (!p) return ''
        const m = models[p.dataIndex]
        return `<strong>${m.model}</strong><br/>${t('overview.llm_tokens')}: ${(m.input_tokens + m.output_tokens).toLocaleString()}<br/>${t('overview.llm_tooltip_input')}: ${m.input_tokens.toLocaleString()}<br/>${t('overview.llm_tooltip_output')}: ${m.output_tokens.toLocaleString()}<br/>${t('overview.llm_tooltip_cached')}: ${m.cached_tokens.toLocaleString()}`
      },
    },
    grid: { left: 30, right: 30, top: 10, bottom: 20 },
    xAxis: {
      type: 'category',
      data: models.map(m => {
        const parts = m.model.split('/')
        return parts[parts.length - 1]
      }),
      axisLabel: { color: tok.axisLabel, fontSize: 10, rotate: models.length > 4 ? 25 : 0 },
      axisLine: { lineStyle: { color: tok.axisLine } },
      axisTick: { alignWithLabel: true },
    },
    yAxis: {
      type: 'value',
      minInterval: 1,
      axisLabel: { color: tok.axisLabel, fontSize: 10, formatter: (v: number) => v >= 1000 ? (v / 1000).toFixed(0) + 'K' : String(v) },
      splitLine: { lineStyle: { color: tok.splitLine } },
    },
    series: [
      {
        type: 'bar',
        data: models.map((m) => ({
          value: m.input_tokens + m.output_tokens,
          itemStyle: { color: '#10b981' },
        })),
        barMaxWidth: 48,
      },
    ],
  }
}

const cacheSeriesColors = [
  '#10b981', '#3b82f6', '#f59e0b', '#ef4444', '#8b5cf6',
  '#06b6d4', '#ec4899', '#84cc16', '#f97316', '#14b8a6',
]

// Keep a model's color for the lifetime of the page: a model entering or
// leaving the 24-hour window must not repaint the remaining series.
const cacheSeriesColorByModel = new Map<string, string>()

function buildCacheHitOption(dark: boolean, width: number) {
  const tok = themeTokens(dark)
  const grid = { left: 55, right: 30, top: 40, bottom: 30 }
  // Category ticks sit at the center of each band. Canvas expands relative
  // gradients by the stroke bounds, so anchor the mask in chart pixels.
  const band = (width - grid.left - grid.right) / cacheHours.value.length
  const sampleX = (index: number) => grid.left + (index + 0.5) * band
  const series = cacheHitSeries.value
  const single = series.length === 1
  for (const model of series.map(s => s.model).sort()) {
    if (!cacheSeriesColorByModel.has(model)) {
      const color = cacheSeriesColors[cacheSeriesColorByModel.size % cacheSeriesColors.length]
      cacheSeriesColorByModel.set(model, color)
    }
  }
  const byLabel = new Map(series.map(s => [s.label, s]))

  const legend = {
    type: 'scroll',
    data: series.map(s => ({
      name: s.label,
      lineStyle: { color: cacheSeriesColorByModel.get(s.model) },
    })),
    top: 0,
    left: 'center',
    textStyle: { color: tok.legendText, fontSize: 11 },
    formatter: (name: string) => {
      const s = byLabel.get(name)
      return s?.avg ? `${name} ${s.avg.label}` : name
    },
  }

  const tooltipRows = (items: HourlyTooltipItem[]) => {
    const rows = items.map(p => {
      const bucket = byLabel.get(p.seriesName)?.points[p.dataIndex]
      if (!bucket?.rate) return ''
      return `${p.marker}${echarts.format.encodeHTML(p.seriesName)}: ${bucket.rate.label}<br/>`
        + `&nbsp;&nbsp;${t('overview.cache_hit_tooltip_cached')}: ${bucket.cached_tokens.toLocaleString()}`
        + ` · ${t('overview.cache_hit_tooltip_input')}: ${bucket.input_tokens.toLocaleString()}`
        + ` · ${t('overview.cache_hit_tooltip_calls')}: ${bucket.calls}`
    })
    return rows.filter(Boolean).join('<br/>') || t('overview.cache_hit_no_data')
  }

  const chartSeries = series.flatMap(s => {
    const color = cacheSeriesColorByModel.get(s.model)!
    const data = s.points.map(p => p?.rate?.value ?? null)
    const indices = data.flatMap((value, i) => value === null ? [] : [i])
    const first = indices[0] ?? 0
    const span = (indices[indices.length - 1] ?? first) - first
    // Both strokes follow the same spline. Hide the solid stroke across gaps
    // using hard stops relative to the first and last plotted hours.
    const stops = indices.flatMap((end, i) => {
      const start = indices[i - 1]
      if (start === undefined || end === start + 1) return []
      const from = (start - first) / span
      const to = (end - first) / span
      return [
        { offset: from, color },
        { offset: from, color: 'transparent' },
        { offset: to, color: 'transparent' },
        { offset: to, color },
      ]
    })
    const markLine = single && s.avg !== null
      ? {
          silent: true,
          symbol: 'none',
          label: {
            formatter: `${t('overview.cache_hit_avg')} ${s.avg.label}`,
            color: tok.legendText,
            fontSize: 11,
            position: 'insideEndTop',
          },
          lineStyle: { color, type: 'dashed', width: 1, opacity: 0.8 },
          data: [{ yAxis: s.avg.value }],
        }
      : undefined
    const line = {
      name: s.label,
      type: 'line',
      data,
      smooth: true,
      connectNulls: true,
      triggerEvent: 'line',
      itemStyle: { color },
    }
    const measured = {
      ...line,
      lineStyle: {
        color: stops.length
          ? new echarts.graphic.LinearGradient(sampleX(first), 0, sampleX(first + span), 0, stops, true)
          : color,
        width: 2,
      },
      symbol: 'circle',
      symbolSize: 5,
      emphasis: { focus: 'series' },
      markLine,
    }
    const areaStyle = {
      opacity: single ? (dark ? 0.25 : 0.3) : (dark ? 0.16 : 0.2),
      color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
        { offset: 0, color },
        { offset: 1, color: echarts.color.modifyAlpha(color, 0.05) },
      ]),
    }
    if (!stops.length) return [{ ...measured, areaStyle }]

    // Share the legend entry, but only expose measured points to the tooltip.
    return [measured, {
      ...line,
      z: 1,
      lineStyle: { color, type: 'dashed', width: 1.5 },
      areaStyle,
      showSymbol: false,
      silent: true,
      tooltip: { show: false },
      emphasis: { lineStyle: { width: 1.5 } },
    }]
  })

  return {
    ...hourlyChartOptions(cacheHours.value, tok, tooltipRows),
    legend,
    grid,
    yAxis: {
      type: 'value',
      min: 0,
      max: 100,
      axisLabel: { color: tok.axisLabel, fontSize: 11, formatter: '{value}%' },
      splitLine: { lineStyle: { color: tok.splitLine } },
    },
    series: chartSeries,
  }
}

function initCacheChart(el: HTMLElement) {
  const chart = echarts.init(el)
  // ECharts focuses by series index. Highlight both layers by their shared name.
  chart.on('mouseover', 'series.line', ({ seriesName }) => {
    chart.dispatchAction({ type: 'highlight', seriesName })
  })
  chart.on('mouseout', 'series.line', ({ seriesName }) => {
    chart.dispatchAction({ type: 'downplay', seriesName })
  })
  return chart
}

function renderCharts() {
  if (!overview.value || disposed) return

  if (lineChartRef.value) {
    if (!lineChart) {
      lineChart = echarts.init(lineChartRef.value)
    }
    lineChart.setOption(buildLineOption(isDark.value), true)
  }

  if (pieChartRef.value) {
    if (!pieChart) {
      pieChart = echarts.init(pieChartRef.value)
    }
    pieChart.setOption(buildPieOption(overview.value.message_by_platform, isDark.value), true)
  }

  const models = llmSummary.value?.by_model
  if (models && models.length > 0 && modelChartRef.value) {
    if (!modelChart) {
      modelChart = echarts.init(modelChartRef.value)
    }
    modelChart.setOption(buildModelOption(models, isDark.value), true)
  }

  if (models && models.length > 0 && tokenChartRef.value) {
    if (!tokenChart) {
      tokenChart = echarts.init(tokenChartRef.value)
    }
    tokenChart.setOption(buildTokenOption(models, isDark.value), true)
  }

  if (hasCacheHitData.value && cacheChartRef.value) {
    cacheChart ??= initCacheChart(cacheChartRef.value)
    cacheChart.setOption(buildCacheHitOption(isDark.value, cacheChart.getWidth()), true)
  }

  // Start observing after charts are initialised so resize() fires
  // on a live instance.
  nextTick(observeResize)
}

// Re-render charts when dark mode or locale changes
watch([isDark, locale], () => { nextTick(renderCharts) })

/* ---- Chart resize handling ---- */

function observeResize() {
  if (resizeObserver) resizeObserver.disconnect()
  resizeObserver = new ResizeObserver(() => {
    if (lineChart) lineChart.resize()
    if (pieChart) pieChart.resize()
    if (modelChart) modelChart.resize()
    if (tokenChart) tokenChart.resize()
    if (cacheChart) {
      const width = cacheChart.getWidth()
      cacheChart.resize()
      if (width !== cacheChart.getWidth()) {
        const { series } = buildCacheHitOption(isDark.value, cacheChart.getWidth())
        cacheChart.setOption({ series })
      }
    }
  })
  if (lineChartRef.value) resizeObserver.observe(lineChartRef.value)
  if (pieChartRef.value) resizeObserver.observe(pieChartRef.value)
  if (modelChartRef.value) resizeObserver.observe(modelChartRef.value)
  if (tokenChartRef.value) resizeObserver.observe(tokenChartRef.value)
  if (cacheChartRef.value) resizeObserver.observe(cacheChartRef.value)
}

watch(
  [lineChartRef, pieChartRef, modelChartRef, tokenChartRef, cacheChartRef],
  () => {
    if (!modelChartRef.value && modelChart) { modelChart.dispose(); modelChart = null }
    if (!tokenChartRef.value && tokenChart) { tokenChart.dispose(); tokenChart = null }
    if (!cacheChartRef.value && cacheChart) { cacheChart.dispose(); cacheChart = null }
    if (lineChartRef.value || pieChartRef.value || modelChartRef.value || tokenChartRef.value || cacheChartRef.value) {
      nextTick(renderCharts)
    }
  },
)

async function fetchOverview() {
  if (inFlight || disposed) return
  inFlight = true
  try {
    const res = await getOverview()
    if (disposed) return
    overview.value = res.data
    const rawRuntime = Number(res.data.runtime_duration)
    runtimeSeconds.value = Number.isFinite(rawRuntime) ? Math.max(0, Math.floor(rawRuntime)) : 0
    if (runtimeTimer) clearInterval(runtimeTimer)
    runtimeTimer = setInterval(() => {
      runtimeSeconds.value++
    }, 1000)
    await nextTick()
    renderCharts()
  } catch {
    // silent
  } finally {
    inFlight = false
  }
}

onMounted(() => {
  fetchOverview()
  refreshTimer = setInterval(fetchOverview, 30000)
})

onUnmounted(() => {
  disposed = true
  if (resizeObserver) { resizeObserver.disconnect(); resizeObserver = null }
  if (lineChart) { lineChart.dispose(); lineChart = null }
  if (pieChart) { pieChart.dispose(); pieChart = null }
  if (modelChart) { modelChart.dispose(); modelChart = null }
  if (tokenChart) { tokenChart.dispose(); tokenChart = null }
  if (cacheChart) { cacheChart.dispose(); cacheChart = null }
  if (refreshTimer) clearInterval(refreshTimer)
  if (runtimeTimer) clearInterval(runtimeTimer)
  refreshTimer = null
  runtimeTimer = null
})
</script>

<style scoped>
.dark .widget-html-content :deep(td),
.dark .widget-html-content :deep(th),
.dark .widget-html-content :deep(p),
.dark .widget-html-content :deep(span),
.dark .widget-html-content :deep(li),
.dark .widget-html-content :deep(label) {
  color: #e5e7eb;
}
.dark .widget-html-content :deep(a:not([class])) {
  color: var(--color-action);
}
</style>
