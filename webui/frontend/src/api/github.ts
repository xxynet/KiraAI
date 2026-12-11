import apiClient from './client'

export interface GitHubUser { login: string; avatar_url: string }
export interface GitHubDevice {
  flow_id: string
  user_code: string
  verification_uri: string
  expires_in: number
  interval: number
}

export async function getGitHubStatus() {
  return (await apiClient.get<{ user: GitHubUser | null }>('/github/status')).data
}

export async function startGitHubDevice() {
  return (await apiClient.post<GitHubDevice | { status: 'connected'; user: GitHubUser }>('/github/device')).data
}

export async function pollGitHubDevice(flowId: string) {
  return (await apiClient.post<{ status: 'pending' | 'connected'; interval?: number; user?: GitHubUser }>('/github/device/poll', { flow_id: flowId })).data
}

export async function cancelGitHubDevice(flowId: string) {
  await apiClient.delete('/github/device', { params: { flow_id: flowId } })
}

export async function disconnectGitHub() {
  await apiClient.delete('/github/connection')
}

export type GitHubStarResult = { starred: boolean; error?: never } | { starred?: never; error: { code: string; message: string } }

export async function getGitHubStars(repos: string[]) {
  return (await apiClient.post<{ results: Record<string, GitHubStarResult> }>('/github/stars', { repos })).data
}

export async function setGitHubStar(repo: string, starred: boolean) {
  return (await apiClient.put<{ starred: boolean }>('/github/star', { repo, starred })).data
}

export function gitHubErrorCode(error: any): string {
  return error?.response?.data?.detail?.code || 'network'
}

export function gitHubErrorMessage(error: any, t: (key: string) => string, te: (key: string) => boolean): string {
  const key = `github.error_${gitHubErrorCode(error)}`
  const label = t(te(key) ? key : 'github.error_api')
  const detail = error?.response?.data?.detail
  const message = typeof detail === 'string' ? detail : detail?.message
  return message ? `${label}: ${message}` : label
}

export function gitHubRepository(repo?: string | null): string | null {
  if (!repo) return null
  try {
    const url = new URL(repo)
    if (!['https:', 'http:'].includes(url.protocol) || !['github.com', 'www.github.com'].includes(url.host.toLowerCase()) || url.username || url.password) return null
    const [owner, rawName] = url.pathname.split('/').filter(Boolean)
    const name = rawName?.replace(/\.git$/, '')
    if (!owner || !name || !/^[a-z\d-]+$/i.test(owner) || !/^[\w.-]+$/.test(name) || ['.', '..'].includes(name)) return null
    return `https://github.com/${owner}/${name}`.toLowerCase()
  } catch {
    return null
  }
}

export interface DiscussionComment {
  id: string
  body: string
  createdAt: string
  url: string
  author: { login: string; avatarUrl: string } | null
  replies?: { nodes: DiscussionComment[]; pageInfo: DiscussionPageInfo }
}
export interface DiscussionPageInfo { endCursor: string | null; hasNextPage: boolean }
export interface PluginCommentsPage {
  discussion: { id: string; url: string } | null
  nodes: DiscussionComment[]
  pageInfo: DiscussionPageInfo
}
export async function getPluginComments(pluginId: string, after?: string | null, replyTo?: string) {
  return (await apiClient.get<PluginCommentsPage>('/github/comments', {
    params: { plugin_id: pluginId, after: after || undefined, reply_to: replyTo },
  })).data
}
export async function postPluginComment(pluginId: string, body: string, replyTo?: string) {
  return (await apiClient.post<{ discussion: { id: string; url: string }; comment: DiscussionComment }>(
    '/github/comments', { plugin_id: pluginId, body, reply_to: replyTo },
  )).data
}
