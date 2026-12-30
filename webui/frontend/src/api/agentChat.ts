import apiClient from './client'
import type { SubagentPreset } from './subagents'
import type { WebChatAttachment } from './webchat'
import type { MessageElement } from '@/types'

export interface AgentToolCall {
  id: string
  name: string
  arguments: string
  status: 'pending' | 'running' | 'complete' | 'error' | 'stopped' | 'skipped'
  result?: unknown
}

export interface AgentInfo {
  id: string
  title: string
  status: string
  error: string
  result: string
}
export interface AgentSnapshot extends AgentInfo {
  preset_id: string | null
  context_usage: { used: number | null; limit: number | null } | null
  messages: {
    role: 'user' | 'assistant' | 'tool'
    content: string | Record<string, unknown>[] | null
    tool_call_id?: string
    tool_calls?: { id: string; function: { name: string; arguments: string } }[]
    reasoning_content?: string
    _extra: { llm_message_id: string; status?: string; attachments?: MessageElement[]; display_text?: string; tool_status?: Record<string, AgentToolCall['status']>; subagent_input?: { source: 'agent' | 'user' } }
  }[]
}
export interface AgentUpdate { agents: AgentInfo[]; conversation: AgentSnapshot | null }

export interface AgentChatPreset extends SubagentPreset {
  model_name: string | null
}

export const getAgentPresets = () => apiClient.get<{ presets: AgentChatPreset[] }>('/webchat/agents/presets')
export const createAgent = (title: string, preset_id: string) => apiClient.post<AgentInfo>('/webchat/agents', { title, preset_id })
export const deleteAgent = (id: string) => apiClient.delete(`/webchat/agents/${encodeURIComponent(id)}`)
export function sendAgentMessage(id: string, text: string, attachments: WebChatAttachment[] = []) {
  const path = `/webchat/agents/${encodeURIComponent(id)}/messages`
  if (!attachments.length) return apiClient.post(path, { text })
  const form = new FormData()
  form.append('text', text)
  attachments.forEach(({ file, kind }) => { form.append('files', file); form.append('kinds', kind) })
  return apiClient.post(`${path}/upload`, form)
}
export const interruptAgent = (id: string) => apiClient.post(`/webchat/agents/${encodeURIComponent(id)}/interrupt`)

export async function subscribeAgents(id: string | null, signal: AbortSignal, receive: (update: AgentUpdate) => void) {
  const token = localStorage.getItem('jwt_token')
  const query = id ? `?agent_id=${encodeURIComponent(id)}` : ''
  const response = await fetch(`/api/webchat/agents/events${query}`, {
    signal, headers: token ? { Authorization: `Bearer ${token}` } : {},
  })
  if (response.status === 401) {
    localStorage.removeItem('jwt_token')
    window.location.href = '/login'
  }
  if (!response.ok || !response.body) throw new Error(await response.text() || `HTTP ${response.status}`)
  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  try {
    while (true) {
      const { value, done } = await reader.read()
      if (done) throw new Error('Agent event stream closed')
      buffer = (buffer + decoder.decode(value, { stream: true })).replace(/\r\n/g, '\n')
      let end: number
      while ((end = buffer.indexOf('\n\n')) >= 0) {
        const event = buffer.slice(0, end)
        buffer = buffer.slice(end + 2)
        const data = event.split('\n').filter(line => line.startsWith('data:')).map(line => line.slice(5).trimStart()).join('\n')
        if (data) receive(JSON.parse(data))
      }
    }
  } finally {
    await reader.cancel().catch(() => {})
    reader.releaseLock()
  }
}
