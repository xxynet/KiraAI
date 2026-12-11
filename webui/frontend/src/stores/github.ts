import { computed, ref, shallowRef } from 'vue'
import { defineStore } from 'pinia'
import {
  getGitHubStatus, startGitHubDevice, pollGitHubDevice, cancelGitHubDevice, disconnectGitHub,
  gitHubErrorCode, resetGitHubCredentials,
  type GitHubUser, type GitHubDevice,
} from '@/api/github'

export const useGitHubStore = defineStore('github', () => {
  const user = ref<GitHubUser | null>(null)
  const dialog = ref(false)
  const busy = ref(false)
  const device = ref<GitHubDevice | null>(null)
  const error = shallowRef<unknown>(null)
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
        return
      }
      device.value = result
      user.value = null
      timer = setTimeout(() => void poll(version), result.interval * 1000)
    } catch (caught) {
      if (version === revision) {
        busy.value = false
        handleError(caught)
      }
    }
  }

  async function resetCredentials() {
    if (busy.value) return
    busy.value = true
    error.value = null
    try {
      await resetGitHubCredentials()
      forget()
    } catch (caught) {
      handleError(caught)
      return
    } finally {
      busy.value = false
    }
    await start()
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

  return { user, connected, dialog, busy, device, error, initialize, open, close, cancel, start, disconnect, resetCredentials }
})
