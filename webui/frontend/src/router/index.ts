import { createRouter, createWebHistory } from 'vue-router'
import { getAuthConfig, login } from '@/api/auth'
import { getOnboardingStatus } from '@/api/onboarding'

let authEnabled: boolean | null = null
let onboardingCompleted: boolean | null = null
let tokenSetupRequired: boolean | null = null

export function markOnboardingCompleted() {
  onboardingCompleted = true
}

// Called after the first-run token setup page sets or skips the token, so the
// cached guard state doesn't bounce the user back to the same page.
export function markTokenSetupDone() {
  tokenSetupRequired = false
}

export function resetOnboardingStatus() {
  onboardingCompleted = null
  tokenSetupRequired = null
}

const router = createRouter({
  history: createWebHistory(),
  routes: [
    {
      path: '/login',
      name: 'Login',
      component: () => import('@/views/LoginView.vue'),
      meta: { public: true },
    },
    {
      path: '/setup-token',
      name: 'SetupToken',
      component: () => import('@/views/TokenSetupView.vue'),
    },
    {
      path: '/onboarding',
      name: 'Onboarding',
      component: () => import('@/views/OnboardingView.vue'),
    },
    {
      path: '/',
      name: 'MainLayout',
      component: () => import('@/views/MainLayout.vue'),
      children: [
        { path: '', redirect: '/overview' },
        { path: 'overview', name: 'Overview', component: () => import('@/views/OverviewView.vue') },
        { path: 'provider', name: 'Provider', component: () => import('@/views/ProviderView.vue') },
        { path: 'adapter', name: 'Adapter', component: () => import('@/views/AdapterView.vue') },
        { path: 'persona', name: 'Persona', component: () => import('@/views/PersonaView.vue') },
        { path: 'plugin', name: 'Plugin', component: () => import('@/views/PluginView.vue') },
        { path: 'sticker', name: 'Sticker', component: () => import('@/views/StickerView.vue') },
        { path: 'configuration', name: 'Configuration', component: () => import('@/views/ConfigView.vue') },
        { path: 'webchat', name: 'WebChat', component: () => import('@/views/WebChatWorkspaceView.vue') },
        { path: 'sessions', name: 'Sessions', component: () => import('@/views/SessionView.vue') },
        { path: 'logs', name: 'Logs', component: () => import('@/views/LogsView.vue') },
        { path: 'settings', name: 'Settings', component: () => import('@/views/SettingsView.vue') },
        { path: 'plugin-page/:pluginId/:pageRoute(.*)', name: 'PluginPagePlaceholder', component: () => import('@/views/PluginPageView.vue'), props: true, meta: { pluginPage: true } },
        { path: ':pathMatch(.*)*', redirect: '/overview' },
      ],
    },
  ],
})

// Navigation guard
router.beforeEach(async (to) => {
  const token = localStorage.getItem('jwt_token')

  // Resolve auth config if unknown; on failure, use a per-navigation fallback
  // (assume auth enabled) so we don't permanently cache a wrong value and
  // future navigations will retry the fetch.
  let effectiveAuth = authEnabled
  if (effectiveAuth === null) {
    try {
      const { data } = await getAuthConfig()
      authEnabled = data.auth_enabled
      effectiveAuth = authEnabled
    } catch {
      effectiveAuth = true
    }
  }

  // Auth disabled: the user must never see the login form. Mint a fresh
  // sentinel JWT whenever we have no token, OR whenever we land directly on
  // /login (e.g. Electron shell loads ${BACKEND_URL}/login on startup) — in
  // that case any cached token may be stale from a prior enabled-mode session
  // and there's no API call on this page to surface the mode mismatch.
  if (!effectiveAuth) {
    if (!token || to.path === '/login') {
      try {
        const { data } = await login({ access_token: 'disabled' })
        localStorage.setItem('jwt_token', data.access_token)
        return to.path === '/login' ? '/' : to.fullPath
      } catch {
        // sentinel login shouldn't fail; fall through and keep whatever
        // token we had (if any) so the user isn't blocked entirely.
      }
    }
    // Continue to onboarding checks after a valid sentinel token is present.
  } else {
    // Auth enabled: trust whatever token we have. If it was issued under the
    // wrong auth_mode (cached sentinel JWT) the next API call will 401 and the
    // response interceptor will clear the token and route back to /login.
    if (!token) {
      if (to.meta.public) return
      return '/login'
    }
  }

  if (to.meta.public) return '/'

  try {
    if (onboardingCompleted === null) {
      const { data } = await getOnboardingStatus()
      onboardingCompleted = data.completed
      tokenSetupRequired = data.token_setup_required
    }
    if (!onboardingCompleted) {
      // First run: the token-setup page comes before the onboarding wizard.
      if (tokenSetupRequired) {
        if (to.name !== 'SetupToken') return '/setup-token'
      } else if (to.name !== 'Onboarding') {
        return '/onboarding'
      }
    } else if (to.name === 'Onboarding' || to.name === 'SetupToken') {
      return '/overview'
    }
  } catch {
    // Let the destination render so existing API error handling can surface
    // a backend availability problem instead of trapping the user in a loop.
  }
})

export default router
