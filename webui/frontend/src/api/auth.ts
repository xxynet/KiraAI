import apiClient from './client'
import type { TokenLoginRequest, LoginResponse, AuthConfigResponse, ReleasesResponse, ReleaseUpdateProgress, UpdateNotice } from '@/types'

export function getAuthConfig() {
  return apiClient.get<AuthConfigResponse>('/auth/config')
}

export function login(data: TokenLoginRequest) {
  return apiClient.post<LoginResponse>('/auth/login', data)
}

export function logout() {
  return apiClient.post('/auth/logout')
}

export function healthCheck() {
  return apiClient.get<{ status: string; lifecycle_available: boolean }>('/health')
}

export function getUpdateNotice() {
  return apiClient.get<UpdateNotice | null>('/releases/notice')
}

export function markUpdateNoticeSeen(notice: UpdateNotice) {
  return apiClient.post('/releases/notice/seen', notice)
}

export function getReleases(since?: string) {
  return apiClient.get<ReleasesResponse>('/releases', { params: { since } })
}

export function summarizeRelease(tagName: string) {
  return apiClient.post<{ summary: string }>('/releases/summary', { tag_name: tagName }, { timeout: 75000 })
}

export function downloadRelease(tagName: string) {
  return apiClient.post<ReleaseUpdateProgress>('/releases/download', { tag_name: tagName })
}

export function getReleaseUpdateProgress(taskId: string) {
  return apiClient.get<ReleaseUpdateProgress>(`/releases/progress/${encodeURIComponent(taskId)}`)
}
