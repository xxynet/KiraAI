import { computed, ref, watch } from 'vue'
import { defineStore } from 'pinia'

export interface AgentChatMessage {
  id: string
  text: string
  createdAt: number
  role: 'user' | 'assistant'
  reasoning?: string
  status?: 'streaming' | 'complete' | 'stopped' | 'error'
}

export interface AgentConversation {
  id: string
  title: string
  presetId: string | null
  draft: string
  messages: AgentChatMessage[]
}

const STORAGE_KEY = 'agent_chat_drafts'

function draftId() {
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), byte => byte.toString(16).padStart(2, '0')).join('')
}

export function parseAgentDrafts(value: string | null): AgentConversation[] {
  if (!value) return []
  const parsed: unknown = JSON.parse(value)
  if (!Array.isArray(parsed)) throw new Error('Agent drafts must be an array')
  const ids = new Set<string>()
  return parsed.map(item => {
    if (item && typeof item === 'object' && !Array.isArray(item.messages) && Array.isArray(item.tasks)) {
      return { ...item, messages: item.tasks.map((task: Record<string, unknown> | null) => task && ({ ...task, role: 'user' })) }
    }
    return item
  }).filter((item): item is AgentConversation => {
    if (!item || typeof item !== 'object' || typeof item.id !== 'string' || !item.id
      || ids.has(item.id) || typeof item.title !== 'string'
      || !(item.presetId === null || typeof item.presetId === 'string')
      || typeof item.draft !== 'string' || !Array.isArray(item.messages)) return false
    const messageIds = new Set<string>()
    if (!item.messages.every((message: AgentChatMessage) => {
      if (!message || typeof message.id !== 'string' || !message.id || messageIds.has(message.id)
        || typeof message.text !== 'string' || !['user', 'assistant'].includes(message.role)
        || (message.reasoning !== undefined && typeof message.reasoning !== 'string')
        || (message.status !== undefined && !['streaming', 'complete', 'stopped', 'error'].includes(message.status))
        || typeof message.createdAt !== 'number' || !Number.isFinite(message.createdAt)) return false
      if (message.status === 'streaming') message.status = 'stopped'
      messageIds.add(message.id)
      return true
    })) return false
    ids.add(item.id)
    return true
  })
}

export const useAgentChatStore = defineStore('agentChat', () => {
  const conversations = ref<AgentConversation[]>([])
  const activeId = ref<string | null>(null)
  const storageError = ref(false)
  try {
    conversations.value = parseAgentDrafts(localStorage.getItem(STORAGE_KEY))
  } catch (error) {
    storageError.value = true
    console.error('Failed to load Agent chat drafts:', error)
  }
  const active = computed(() => conversations.value.find(item => item.id === activeId.value) ?? null)

  watch(conversations, () => {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(conversations.value))
      storageError.value = false
    } catch (error) {
      storageError.value = true
      console.error('Failed to save Agent chat drafts:', error)
    }
  }, { deep: true })

  function create(title: string, presetId: string | null) {
    const conversation: AgentConversation = {
      id: draftId(), title: title.trim(), presetId, draft: '', messages: [],
    }
    conversations.value.unshift(conversation)
    activeId.value = conversation.id
  }

  function remove(id: string) {
    conversations.value = conversations.value.filter(item => item.id !== id)
    if (activeId.value === id) activeId.value = null
  }

  function sendMessage() {
    if (!active.value?.draft.trim()) return
    active.value.messages.push({ id: draftId(), text: active.value.draft.trim(), createdAt: Date.now(), role: 'user' })
    active.value.draft = ''
  }

  function appendDelta(conversationId: string, messageId: string, text: string, reasoning = '') {
    const conversation = conversations.value.find(item => item.id === conversationId)
    if (!conversation) return
    let message = conversation.messages.find(item => item.id === messageId)
    if (!message) {
      message = { id: messageId, role: 'assistant', text: '', reasoning: '', createdAt: Date.now(), status: 'streaming' }
      conversation.messages.push(message)
      message = conversation.messages[conversation.messages.length - 1]!
    }
    if (message.role !== 'assistant' || (message.status && message.status !== 'streaming')) return
    message.text += text
    message.reasoning = (message.reasoning || '') + reasoning
    message.status = 'streaming'
  }

  function finishResponse(conversationId: string, messageId: string, status: 'complete' | 'stopped' | 'error' = 'complete') {
    const message = conversations.value.find(item => item.id === conversationId)?.messages.find(item => item.id === messageId)
    if (message?.role === 'assistant') message.status = status
  }

  return { conversations, activeId, active, storageError, create, remove, sendMessage, appendDelta, finishResponse }
})
