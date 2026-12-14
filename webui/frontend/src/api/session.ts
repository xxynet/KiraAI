import apiClient from './client'
import type { SessionItem, SessionDetail, SessionCapabilities, MessagePage } from '@/types'

export function getSessions() {
  return apiClient.get<{ sessions: SessionItem[] }>('/sessions')
}

export function getSession(id: string) {
  return apiClient.get<SessionDetail>(`/sessions/${encodeURIComponent(id)}`)
}

export function updateSession(id: string, data: { title?: string; description?: string; capabilities?: SessionCapabilities | null; llm_model?: string | null; messages?: any[]; metadata?: Record<string, any> }) {
  return apiClient.put(`/sessions/${encodeURIComponent(id)}`, data)
}

export function deleteSession(id: string) {
  return apiClient.delete(`/sessions/${encodeURIComponent(id)}`)
}

export function getSessionMessages(sessionId: string, cursor?: string) {
  return apiClient.get<MessagePage>('/messages', {
    params: { session_id: sessionId, cursor, limit: 50 },
  })
}

export function getMessageMedia(id: string, elementPath: string, signal: AbortSignal, scope: 'sessions' | 'webchat' | `webchat/agents/${string}` = 'sessions') {
  return apiClient.get<Blob>(`${scope === 'sessions' ? '' : `/${scope}`}/messages/${encodeURIComponent(id)}/media`, {
    params: { element_path: elementPath }, responseType: 'blob', signal,
  })
}
