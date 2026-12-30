import apiClient from './client'
import type { ProviderBase, ProviderResponse, ProviderModels, RemoteModelInfo, ProviderType, ModelCreateRequest, ModelUpdateRequest, ModelMetadata } from '@/types'
import type { AxiosPromise } from 'axios'

export function getProviderTypes(details: true, modelType?: string): AxiosPromise<ProviderType[]>
export function getProviderTypes(details?: false): AxiosPromise<string[]>
export function getProviderTypes(details = false, modelType?: string) {
  return apiClient.get<string[] | ProviderType[]>('/provider-types', {
    params: details ? { details: true, model_type: modelType } : undefined,
  })
}

export function getProviderSchema(providerType: string) {
  return apiClient.get<any>(`/providers/schema/${encodeURIComponent(providerType)}`)
}

export function getProviders() {
  return apiClient.get<ProviderResponse[]>('/providers')
}

export function createProvider(data: ProviderBase) {
  return apiClient.post<ProviderResponse>('/providers', data)
}

export function getProvider(id: string) {
  return apiClient.get<ProviderResponse>(`/providers/${encodeURIComponent(id)}`)
}

export function updateProvider(id: string, data: Partial<ProviderBase>) {
  return apiClient.put<ProviderResponse>(`/providers/${encodeURIComponent(id)}`, data)
}

export function updateProviderStatus(id: string, status: ProviderBase['status']) {
  return apiClient.patch<ProviderResponse>(`/providers/${encodeURIComponent(id)}/status`, { status })
}

export function deleteProvider(id: string) {
  return apiClient.delete(`/providers/${encodeURIComponent(id)}`)
}

export function addModel(providerId: string, data: ModelCreateRequest) {
  return apiClient.post(`/providers/${encodeURIComponent(providerId)}/models`, data)
}

export function getModels(providerId: string) {
  return apiClient.get<ProviderModels>(`/providers/${encodeURIComponent(providerId)}/models`)
}

export function updateModel(providerId: string, modelType: string, modelId: string, data: ModelUpdateRequest) {
  return apiClient.put(`/providers/${encodeURIComponent(providerId)}/models/${encodeURIComponent(modelType)}/${encodeURIComponent(modelId)}`, data)
}

export function deleteModel(providerId: string, modelType: string, modelId: string) {
  return apiClient.delete(`/providers/${encodeURIComponent(providerId)}/models/${encodeURIComponent(modelType)}/${encodeURIComponent(modelId)}`)
}

export function lookupModelMetadata(providerId: string, modelType: string, modelName: string) {
  return apiClient.get<ModelMetadata>(`/providers/${encodeURIComponent(providerId)}/model-metadata`, {
    params: { model_type: modelType, model_name: modelName },
    timeout: 10000,
  })
}

export function fetchRemoteModels(providerId: string, modelType: string = 'llm') {
  return apiClient.get<{ models: RemoteModelInfo[] }>(
    `/providers/${encodeURIComponent(providerId)}/remote-models`,
    { params: { model_type: modelType } }
  )
}

export function syncModels(providerId: string, modelType: string, data: { add_models: RemoteModelInfo[]; delete_ids: string[] }) {
  return apiClient.post<{ added: number; removed: number; errors: string[] }>(
    `/providers/${encodeURIComponent(providerId)}/models/sync/${encodeURIComponent(modelType)}`,
    data
  )
}

export function healthCheck(providerId: string, modelType: string, modelId: string) {
  return apiClient.post<{ success: boolean; latency?: number; error?: string }>(
    `/providers/${encodeURIComponent(providerId)}/models/${encodeURIComponent(modelType)}/${encodeURIComponent(modelId)}/health-check`
  )
}

export interface OAuthLoginSession {
  session_id: string
  authorization_url: string
  listening: boolean
  poll_interval: number
  expires_in: number
}

export function startProviderOAuthLogin(type: string, config: Record<string, unknown>) {
  return apiClient.post<OAuthLoginSession>(`/providers/login/oauth/${encodeURIComponent(type)}`, { config })
}

export function pollProviderOAuthLogin(id: string, callback_url?: string) {
  return apiClient.post<{
    status: 'pending' | 'confirmed' | 'expired' | 'denied' | 'error'
    config_patch: Record<string, unknown>
    message: string
  }>(`/providers/login/oauth/session/${encodeURIComponent(id)}`, { callback_url })
}

export function cancelProviderOAuthLogin(id: string) {
  return apiClient.delete(`/providers/login/oauth/session/${encodeURIComponent(id)}`)
}
