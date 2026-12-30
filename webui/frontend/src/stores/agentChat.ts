import { computed, ref, watch } from 'vue'
import { defineStore } from 'pinia'
import { createAgent, deleteAgent, interruptAgent, sendAgentMessage, subscribeAgents, type AgentUpdate, type AgentSnapshot, type AgentToolCall } from '@/api/agentChat'

import type { MessageElement } from '@/types'
import type { WebChatAttachment } from '@/api/webchat'

export interface DraftAttachment extends WebChatAttachment { id: string; preview: string }

export interface AgentChatMessage {
  id: string
  text: string
  role: 'user' | 'assistant'
  attachments?: MessageElement[]
  tools?: AgentToolCall[]
  reasoning?: string
  source?: 'agent' | 'user'
  status?: 'streaming' | 'complete' | 'stopped' | 'error'
}
export interface AgentConversation {
  id: string
  title: string
  presetId: string | null
  contextUsage?: AgentSnapshot['context_usage']
  draft: string
  attachments: DraftAttachment[]
  messages: AgentChatMessage[]
  status: string
  error: string
  result: string
}

const STORAGE_KEY = 'agent_chat_inputs'
const running = new Set(['queued', 'running', 'stopping'])

export function isAgentConversationRunning(status: string) {
  return running.has(status)
}

export const useAgentChatStore = defineStore('agentChat', () => {
  const conversations = ref<AgentConversation[]>([])
  const activeId = ref<string | null>(null)
  const storageError = ref(false)
  const requestError = ref('')
  const subscriptionError = ref('')
  const error = computed(() => requestError.value || subscriptionError.value)
  const connected = ref(false)
  const busy = ref(false)
  let drafts: Record<string, string> = {}
  try {
    const saved: unknown = JSON.parse(localStorage.getItem(STORAGE_KEY) || '{}')
    if (saved && typeof saved === 'object' && !Array.isArray(saved)) {
      drafts = Object.fromEntries(Object.entries(saved).filter(([, value]) => typeof value === 'string'))
    }
  } catch (cause) { storageError.value = true; console.error('Failed to load Agent input drafts:', cause) }
  const active = computed(() => conversations.value.find(item => item.id === activeId.value) ?? null)
  const isRunning = computed(() => !!active.value && isAgentConversationRunning(active.value.status))
  watch(() => JSON.stringify(Object.fromEntries(conversations.value.map(item => [item.id, item.draft]))), value => {
    Object.assign(drafts, JSON.parse(value))
    try { localStorage.setItem(STORAGE_KEY, JSON.stringify(drafts)); storageError.value = false }
    catch (cause) { storageError.value = true; console.error('Failed to save Agent input drafts:', cause) }
  })

  function report(cause: unknown, subscription = false) {
    const detail = (cause as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
    const target = subscription ? subscriptionError : requestError
    target.value = typeof detail === 'string' ? detail : cause instanceof Error ? cause.message : String(cause)
    console.error('Agent conversation request failed:', cause)
  }
  function receive(update: AgentUpdate) {
    const existing = new Map(conversations.value.map(item => [item.id, item]))
    conversations.value = update.agents.map(item => ({
      presetId: null, attachments: [], draft: drafts[item.id] || '', messages: [], ...existing.get(item.id), ...item,
    }))
    const snapshot = update.conversation
    if (snapshot) {
      const conversation = conversations.value.find(item => item.id === snapshot.id)
      if (conversation) {
        conversation.presetId = snapshot.preset_id
        conversation.contextUsage = snapshot.context_usage
        conversation.messages = snapshot.messages.flatMap((message, index) => {
          if (message.role === 'tool') return []
          const results = new Map<string, unknown>()
          for (let next = index + 1; next < snapshot.messages.length; next++) {
            const result = snapshot.messages[next]!
            if (result.role !== 'tool') break
            if (result.tool_call_id) results.set(result.tool_call_id, result.content)
          }
          return [{
            id: message._extra.llm_message_id,
            role: message.role as 'user' | 'assistant',
            attachments: message._extra.attachments || [],
            tools: (message.tool_calls || []).map(call => ({
              id: call.id, name: call.function.name, arguments: call.function.arguments,
              status: message._extra.tool_status?.[call.id] ?? (results.has(call.id) ? 'complete' : isAgentConversationRunning(snapshot.status) ? 'pending' : 'stopped'),
              result: results.get(call.id),
            })),
            text: message._extra.display_text ?? (typeof message.content === 'string' ? message.content : Array.isArray(message.content)
              ? message.content.filter(part => part.type === 'text').map(part => String(part.text || '')).join('\n') : ''),
            reasoning: message.reasoning_content || '',
            source: message._extra.subagent_input?.source,
            status: (message._extra.status || 'complete') as AgentChatMessage['status'],
          }]
        })
      }
    }
    if (activeId.value && !conversations.value.some(item => item.id === activeId.value)) activeId.value = null
    existing.forEach((item, id) => { if (!conversations.value.some(current => current.id === id)) item.attachments.forEach(disposeAttachment) })
    connected.value = true
    subscriptionError.value = ''
  }
  async function create(title: string, presetId: string) {
    if (busy.value) return false
    busy.value = true
    try {
      const { data } = await createAgent(title.trim(), presetId)
      const existing = conversations.value.find(item => item.id === data.id)
      if (existing) Object.assign(existing, data, { presetId })
      else conversations.value.unshift({ ...data, presetId, draft: '', attachments: [], messages: [] })
      activeId.value = data.id
      requestError.value = ''
      return true
    } catch (cause) { report(cause); return false }
    finally { busy.value = false }
  }
  async function remove(id: string) {
    try {
      await deleteAgent(id)
      conversations.value.find(item => item.id === id)?.attachments.forEach(disposeAttachment)
      conversations.value = conversations.value.filter(item => item.id !== id)
      delete drafts[id]
      if (activeId.value === id) activeId.value = null
      requestError.value = ''
    } catch (cause) { report(cause) }
  }
  function disposeAttachment(item: DraftAttachment) {
    if (item.preview) URL.revokeObjectURL(item.preview)
  }
  function addAttachments(files: File[], kind: WebChatAttachment['kind']) {
    if (!active.value || busy.value) return
    active.value.attachments.push(...files.map(file => ({ file, kind, id: crypto.randomUUID(), preview: kind === 'image' ? URL.createObjectURL(file) : '' })))
  }
  function removeAttachment(id: string) {
    const items = active.value?.attachments
    const index = items?.findIndex(item => item.id === id) ?? -1
    if (items && index >= 0) disposeAttachment(items.splice(index, 1)[0]!)
  }
  async function sendMessage() {
    const conversation = active.value
    if (!conversation || (!conversation.draft.trim() && !conversation.attachments.length) || busy.value) return
    const draft = conversation.draft
    const attachments = [...conversation.attachments]
    busy.value = true
    try {
      await sendAgentMessage(conversation.id, draft.trim(), attachments)
      if (conversation.draft === draft) conversation.draft = ''
      // The stream may have replaced the conversation while the request was pending.
      const current = conversations.value.find(item => item.id === conversation.id)
      if (current?.draft === draft) current.draft = ''
      if (current) current.attachments = current.attachments.filter(item => !attachments.some(sent => sent.id === item.id))
      attachments.forEach(disposeAttachment)
      requestError.value = ''
    } catch (cause) { report(cause) }
    finally { busy.value = false }
  }
  async function interrupt(id: string) {
    try { await interruptAgent(id); requestError.value = '' }
    catch (cause) { report(cause) }
  }
  let controller: AbortController | null = null
  let retry: ReturnType<typeof setTimeout> | undefined
  let generation = 0
  function disconnect() {
    generation++
    controller?.abort()
    controller = null
    clearTimeout(retry)
    connected.value = false
  }
  function connect() {
    disconnect()
    const current = generation
    const attempt = async () => {
      controller = new AbortController()
      try {
        await subscribeAgents(activeId.value, controller.signal, update => {
          if (generation === current) receive(update)
        })
      } catch (cause) {
        if (generation !== current) return
        connected.value = false
        report(cause, true)
        retry = setTimeout(attempt, 2000)
      }
    }
    void attempt()
  }
  return { conversations, activeId, active, isRunning, storageError, error, connected, busy, create, remove, addAttachments, removeAttachment, sendMessage, interrupt, connect, disconnect, receive }
})
