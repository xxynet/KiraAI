import { computed, ref, shallowRef } from 'vue'
import { defineStore } from 'pinia'
import {
  getGitHubStatus, startGitHubDevice, pollGitHubDevice, cancelGitHubDevice, disconnectGitHub,
  getGitHubStars, setGitHubStar, gitHubErrorCode,
  type GitHubUser, type GitHubDevice,
} from '@/api/github'

interface StarState { starred: boolean; known: boolean; loading: boolean; error: unknown; checkedAt: number }

export const useGitHubStore = defineStore('github', () => {
  const user = ref<GitHubUser | null>(null)
  const dialog = ref(false)
  const busy = ref(false)
  const device = ref<GitHubDevice | null>(null)
  const error = shallowRef<unknown>(null)
  const stars = ref<Record<string, StarState>>({})
  const connected = computed(() => user.value !== null)
  let revision = 0
  let timer: ReturnType<typeof setTimeout> | undefined

  function stopPolling() {
    revision++
    clearTimeout(timer)
    timer = undefined
  }

  function forget() {
    user.value = null
    device.value = null
    stars.value = {}
  }

  function handleError(caught: unknown) {
    if (['disconnected', 'expired'].includes(gitHubErrorCode(caught))) {
      stopPolling()
      forget()
    }
    error.value = caught
  }

  async function initialize() {
    const version = revision
    try {
      const result = await getGitHubStatus()
      if (version !== revision) return
      if (result.user) user.value = result.user
      else forget()
    } catch (caught) {
      if (version === revision) handleError(caught)
    }
  }

  function open() {
    error.value = null
    dialog.value = true
    if (!connected.value && !busy.value && !device.value) void start()
  }

  async function cancel() {
    stopPolling()
    const version = revision
    busy.value = false
    if (!device.value) return
    const id = device.value.flow_id
    forget()
    try { await cancelGitHubDevice(id) } catch (caught) {
      if (version === revision) error.value = caught
    }
  }

  async function close() {
    dialog.value = false
    await cancel()
  }

  async function poll(version: number) {
    if (version !== revision || !device.value) return
    try {
      const result = await pollGitHubDevice(device.value.flow_id)
      if (version !== revision) return
      if (result.status === 'connected' && result.user) {
        user.value = result.user
        device.value = null
        busy.value = false
        dialog.value = false
        stars.value = {}
      } else {
        timer = setTimeout(() => void poll(version), (result.interval || 5) * 1000)
      }
    } catch (caught) {
      if (version !== revision) return
      busy.value = false
      handleError(caught)
    }
  }

  async function start() {
    if (busy.value) return
    stopPolling()
    const version = revision
    busy.value = true
    error.value = null
    device.value = null
    try {
      const result = await startGitHubDevice()
      if (version !== revision) {
        if ('flow_id' in result) await cancelGitHubDevice(result.flow_id)
        return
      }
      if ('user' in result) {
        user.value = result.user
        busy.value = false
        dialog.value = false
        stars.value = {}
        return
      }
      device.value = result
      user.value = null
      stars.value = {}
      timer = setTimeout(() => void poll(version), result.interval * 1000)
    } catch (caught) {
      if (version === revision) {
        busy.value = false
        handleError(caught)
      }
    }
  }

  async function disconnect() {
    stopPolling()
    const version = revision
    busy.value = true
    error.value = null
    try {
      await disconnectGitHub()
      if (version !== revision) return
      forget()
      dialog.value = false
    } catch (caught) {
      if (version === revision) handleError(caught)
    } finally {
      if (version === revision) busy.value = false
    }
  }

  function starState(repo: string): StarState {
    return stars.value[repo] ||= { starred: false, known: false, loading: false, error: null, checkedAt: 0 }
  }

  interface PendingStar {
    repo: string
    state: StarState
    version: number
    resolve: () => void
  }
  let pendingStars: PendingStar[] = []
  let batchTimer: ReturnType<typeof setTimeout> | undefined

  async function flushStars() {
    batchTimer = undefined
    const queued = pendingStars
    pendingStars = []
    for (let offset = 0; offset < queued.length; offset += 50) {
      const batch = queued.slice(offset, offset + 50)
      const active = batch.filter(item => item.version === revision && connected.value)
      try {
        if (!active.length) continue
        const { results } = await getGitHubStars(active.map(item => item.repo))
        for (const item of active) {
          if (item.version !== revision) continue
          const result = results[item.repo]
          if (result && typeof result.starred === 'boolean' && !result.error) {
            item.state.starred = result.starred
            item.state.known = true
            item.state.checkedAt = Date.now()
          } else {
            const caught = { response: { data: { detail: result?.error || { code: 'api' } } } }
            item.state.known = false
            item.state.error = caught
            handleError(caught)
          }
        }
      } catch (caught) {
        for (const item of active) {
          if (item.version !== revision) continue
          item.state.known = false
          item.state.error = caught
          handleError(caught)
        }
      } finally {
        for (const item of batch) {
          item.state.loading = false
          item.resolve()
        }
      }
    }
  }

  function loadStar(repo: string): Promise<void> {
    if (!connected.value) return Promise.resolve()
    const state = starState(repo)
    if (state.loading || (state.known && Date.now() - state.checkedAt < 60_000)) return Promise.resolve()
    state.loading = true
    state.error = null
    return new Promise(resolve => {
      pendingStars.push({ repo, state, version: revision, resolve })
      batchTimer ??= setTimeout(() => void flushStars(), 0)
    })
  }

  async function toggleStar(repo: string) {
    if (!connected.value) { open(); return }
    const state = starState(repo)
    if (state.loading) return
    if (!state.known) {
      await loadStar(repo)
      return state.error
    }
    const version = revision
    state.loading = true
    state.error = null
    try {
      const result = await setGitHubStar(repo, !state.starred)
      if (version === revision) {
        state.starred = result.starred
        state.checkedAt = Date.now()
      }
    } catch (caught) {
      if (version === revision) {
        state.known = false
        state.error = caught
        handleError(caught)
      }
    } finally {
      state.loading = false
    }
    return state.error
  }

  return { user, connected, dialog, busy, device, error, stars, initialize, open, close, cancel, start, disconnect, starState, loadStar, toggleStar }
})
