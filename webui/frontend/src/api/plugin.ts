import apiClient from './client'
import type {
  PluginItem,
  PluginComponent,
  PluginConfigUpdateRequest,
  PluginInstallGithubRequest,
  PluginUpdateCheckItem,
  PluginUpdateQueueItem,
  PluginTask,
} from '@/types'

export function getPlugins() {
  return apiClient.get<PluginItem[]>('/plugins')
}

export function getPluginConfig(pluginId: string) {
  return apiClient.get<{ config: Record<string, any>; schema: Record<string, any> }>(`/plugins/${encodeURIComponent(pluginId)}/config`)
}

export function getPluginComponents(pluginId: string) {
  return apiClient.get<PluginComponent[]>(`/plugins/${encodeURIComponent(pluginId)}/components`)
}

export function getPluginReadme(pluginId: string) {
  return apiClient.get<{ readme: string | null }>(`/plugins/${encodeURIComponent(pluginId)}/readme`)
}

export function updatePluginConfig(pluginId: string, data: PluginConfigUpdateRequest) {
  return apiClient.put(`/plugins/${encodeURIComponent(pluginId)}/config`, data)
}

export function togglePlugin(pluginId: string, enabled: boolean) {
  return apiClient.post(`/plugins/${encodeURIComponent(pluginId)}/enabled`, { enabled })
}

export function reloadPlugin(pluginId: string) {
  return apiClient.post<{ plugin_id: string; reloaded: boolean; error?: string }>(`/plugins/${encodeURIComponent(pluginId)}/reload`)
}

export function deletePlugin(pluginId: string, options?: { deleteConfig?: boolean; deleteData?: boolean }) {
  const params = new URLSearchParams()
  if (options?.deleteConfig) params.set('delete_config', 'true')
  if (options?.deleteData) params.set('delete_data', 'true')
  const qs = params.toString()
  return apiClient.delete(`/plugins/${encodeURIComponent(pluginId)}${qs ? '?' + qs : ''}`)
}

export function checkPluginUpdates() {
  return apiClient.post<PluginUpdateCheckItem[]>('/plugins/updates/check')
}

export function enqueueGithubInstall(data: PluginInstallGithubRequest) {
  return apiClient.post<PluginTask>('/plugins/tasks/install/github', data)
}

export function enqueueUploadInstall(file: File) {
  const formData = new FormData()
  formData.append('file', file)
  return apiClient.post<PluginTask>('/plugins/tasks/install/upload', formData)
}

export function enqueueTaskUpdates(items: PluginUpdateQueueItem[]) {
  return apiClient.post<PluginTask[]>('/plugins/tasks/updates', { items })
}

export function getPluginTasks() {
  return apiClient.get<PluginTask[]>('/plugins/tasks')
}

export function cancelPluginTask(taskId: string) {
  return apiClient.post<PluginTask>(`/plugins/tasks/${encodeURIComponent(taskId)}/cancel`)
}

export function confirmPluginTask(taskId: string, confirmationId: string) {
  return apiClient.post<PluginTask>(`/plugins/tasks/${encodeURIComponent(taskId)}/confirm/${encodeURIComponent(confirmationId)}`)
}

export function retryPluginTask(taskId: string) {
  return apiClient.post<PluginTask>(`/plugins/tasks/${encodeURIComponent(taskId)}/retry`)
}

export function clearFinishedPluginTasks() {
  return apiClient.delete<PluginTask[]>('/plugins/tasks')
}