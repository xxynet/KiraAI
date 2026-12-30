<template>
  <section class="flex grow flex-col gap-4" :aria-label="t('pluginComments.title')">
    <PluginDetailState v-if="!github.connected" :icon="IconGithub">
      <UiButton @click="github.open()">{{ t('pluginComments.login') }}</UiButton>
    </PluginDetailState>
    <template v-else>
      <PluginDetailState v-if="!loading && !comments.length" :icon="error ? IconWarning : IconChat">
        <p v-if="error" role="alert" class="whitespace-pre-wrap break-words text-status-danger">{{ error }}</p>
        <p v-else>{{ t(discussion ? 'pluginComments.empty' : 'github.error_discussion_pending') }}</p>
      </PluginDetailState>
      <p v-else-if="error" role="alert" class="whitespace-pre-wrap break-words text-sm text-status-danger">{{ error }}</p>
      <article v-for="comment in comments" :key="comment.id" :data-comment-id="comment.id" class="rounded-lg border border-divider p-4">
        <div class="flex items-start gap-3">
          <div class="flex h-9 w-9 shrink-0 items-center justify-center overflow-hidden rounded-full bg-gray-100 dark:bg-gray-800 text-theme-subtle">
            <img v-if="comment.author?.avatarUrl" :src="comment.author.avatarUrl" alt="" loading="lazy" class="h-full w-full object-cover" />
            <IconUser v-else class="h-5 w-5" />
          </div>
          <div class="min-w-0 flex-1">
            <div class="flex items-start gap-2">
              <div class="min-w-0 flex-1">
                <p class="break-words text-sm font-medium text-theme-high">{{ comment.author?.login || t('pluginComments.deleted_user') }}</p>
                <a :href="comment.url" target="_blank" rel="noopener noreferrer" class="text-xs text-theme-subtle hover:underline">{{ new Date(comment.createdAt).toLocaleString() }}</a>
              </div>
              <button type="button" :class="iconButtonClass" :title="t('pluginComments.reply')" :aria-label="t('pluginComments.reply')" :disabled="sending" @click="replyTo = comment">
                <IconChat class="h-4 w-4" />
              </button>
            </div>
            <p class="mt-2 whitespace-pre-wrap break-words text-sm leading-relaxed text-theme-body">{{ comment.body }}</p>
            <div v-if="comment.replies?.nodes.length" class="mt-4 space-y-4 border-l border-divider pl-3">
              <div v-for="reply in comment.replies.nodes" :key="reply.id" :data-comment-id="reply.id" class="flex items-start gap-2.5">
                <div class="flex h-7 w-7 shrink-0 items-center justify-center overflow-hidden rounded-full bg-gray-100 dark:bg-gray-800 text-theme-subtle">
                  <img v-if="reply.author?.avatarUrl" :src="reply.author.avatarUrl" alt="" loading="lazy" class="h-full w-full object-cover" />
                  <IconUser v-else class="h-4 w-4" />
                </div>
                <div class="min-w-0 flex-1">
                  <div class="flex flex-wrap items-baseline gap-x-2 gap-y-1">
                    <span class="break-words text-xs font-medium text-theme-high">{{ reply.author?.login || t('pluginComments.deleted_user') }}</span>
                    <a :href="reply.url" target="_blank" rel="noopener noreferrer" class="text-xs text-theme-subtle hover:underline">{{ new Date(reply.createdAt).toLocaleString() }}</a>
                  </div>
                  <p class="mt-1 whitespace-pre-wrap break-words text-sm leading-relaxed text-theme-body">{{ reply.body }}</p>
                </div>
              </div>
            </div>
            <UiButton v-if="comment.replies?.pageInfo.hasNextPage" variant="secondary" class="mt-3 text-xs" :disabled="loading || sending" @click="loadReplies(comment)">{{ t('pluginComments.more_replies') }}</UiButton>
          </div>
        </div>
      </article>
      <div v-if="loading" role="status" :aria-label="t('pluginComments.loading')" class="space-y-4">
        <div v-for="index in (comments.length ? 1 : 3)" :key="index" aria-hidden="true" class="flex gap-3 rounded-lg border border-divider p-4 motion-safe:animate-pulse">
          <div class="h-9 w-9 shrink-0 rounded-full bg-gray-200 dark:bg-gray-700" />
          <div class="min-w-0 flex-1 space-y-2">
            <div class="h-4 w-24 rounded bg-gray-200 dark:bg-gray-700" />
            <div class="h-3 w-32 rounded bg-gray-100 dark:bg-gray-800" />
            <div class="space-y-2 pt-2">
              <div class="h-3 w-full rounded bg-gray-200 dark:bg-gray-700" />
              <div class="h-3 w-2/3 rounded bg-gray-200 dark:bg-gray-700" />
            </div>
          </div>
        </div>
      </div>
      <UiButton v-if="pageInfo.hasNextPage" variant="secondary" class="self-start" :disabled="loading || sending" @click="load(true)">{{ t('pluginComments.more') }}</UiButton>
      <form class="space-y-3 border-t border-divider pt-4" @submit.prevent="send">
        <div v-if="replyTo" class="flex items-center gap-3 text-sm text-theme-subtle">
          <span>{{ t('pluginComments.replying', { account: replyTo.author?.login || t('pluginComments.deleted_user') }) }}</span>
          <button type="button" class="text-action hover:underline" :disabled="sending" @click="replyTo = null">{{ t('pluginComments.cancel_reply') }}</button>
        </div>
        <label :for="inputId" class="block text-sm text-theme-body">{{ t('pluginComments.write') }}</label>
        <UiTextarea :id="inputId" v-model="body" maxlength="10000" rows="4" :disabled="sending" class="w-full rounded-lg px-3 py-2 text-sm transition-colors" />
        <div class="flex flex-wrap items-center justify-between gap-3">
          <div v-if="github.user" class="flex min-w-0 items-center gap-2 text-xs text-theme-subtle">
            <img v-if="github.user.avatar_url" :src="github.user.avatar_url" alt="" class="h-6 w-6 shrink-0 rounded-full object-cover" />
            <span class="break-words">{{ t('pluginComments.account', { account: github.user.login }) }}</span>
          </div>
          <div class="ml-auto flex items-center gap-2">
            <a v-if="discussion" :href="discussion.url" target="_blank" rel="noopener noreferrer" :class="iconButtonClass" :title="t('pluginComments.open_github')" :aria-label="t('pluginComments.open_github')">
              <IconGithub class="h-4 w-4" />
            </a>
            <button type="button" :class="iconButtonClass" :title="t('pluginComments.refresh')" :aria-label="t('pluginComments.refresh')" :disabled="loading || sending" @click="load()">
              <IconRefresh class="h-4 w-4" :class="{ 'animate-spin': loading }" />
            </button>
            <UiButton type="submit" class="text-sm" :disabled="loading || sending || !body.trim()">{{ t(sending ? 'pluginComments.sending' : 'pluginComments.send') }}</UiButton>
          </div>
        </div>
      </form>
    </template>
  </section>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { IconChat, IconGithub, IconRefresh, IconUser, IconWarning } from '@/components/icons'
import PluginDetailState from '@/components/common/PluginDetailState.vue'
import UiButton from '@/components/ui/UiButton.vue'
import UiTextarea from '@/components/ui/UiTextarea.vue'
import { useGitHubStore } from '@/stores/github'
import { getPluginComments, postPluginComment, gitHubErrorCode, gitHubErrorMessage, type DiscussionComment, type DiscussionPageInfo } from '@/api/github'

const iconButtonClass = 'inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg text-theme-subtle transition-colors hover:bg-gray-100 hover:text-theme-high dark:hover:bg-gray-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-500)] disabled:cursor-not-allowed disabled:opacity-50'

const props = defineProps<{ pluginId: string }>()
const { t, te } = useI18n()
const github = useGitHubStore()
const inputId = computed(() => `plugin-comment-${props.pluginId}`)
const comments = ref<DiscussionComment[]>([])
const discussion = ref<{ id: string; url: string } | null>(null)
const pageInfo = ref<DiscussionPageInfo>({ endCursor: null, hasNextPage: false })
const body = ref('')
const replyTo = ref<DiscussionComment | null>(null)
const loading = ref(false)
const sending = ref(false)
const error = ref('')
const published = new Map<string, DiscussionComment>()
const publishedReplies = new Map<string, DiscussionComment[]>()
let draftPlugin = props.pluginId
let revision = 0

function mergeComments(existing: DiscussionComment[], incoming: DiscussionComment[]) {
  return [...new Map([...existing, ...incoming].map(comment => [comment.id, comment])).values()]
    .sort((a, b) => a.createdAt.localeCompare(b.createdAt))
}

function requestError(caught: unknown) {
  error.value = gitHubErrorMessage(caught, t, te)
  if (['expired', 'disconnected'].includes(gitHubErrorCode(caught))) void github.initialize()
}
onBeforeUnmount(() => { revision++ })

async function load(append = false) {
  if (loading.value) return
  const version = revision
  loading.value = true
  error.value = ''
  try {
    const page = await getPluginComments(props.pluginId, append ? pageInfo.value.endCursor : null)
    if (version !== revision) return
    comments.value = mergeComments(append ? comments.value : [...published.values()], page.nodes)
    for (const comment of comments.value) {
      if (comment.replies) comment.replies.nodes = mergeComments(comment.replies.nodes, publishedReplies.get(comment.id) || [])
      if (published.has(comment.id)) published.set(comment.id, comment)
    }
    discussion.value = page.discussion
    pageInfo.value = page.pageInfo
  } catch (caught) {
    if (version === revision) requestError(caught)
  } finally {
    if (version === revision) loading.value = false
  }
}

async function loadReplies(comment: DiscussionComment) {
  if (loading.value) return
  const version = revision
  loading.value = true
  error.value = ''
  try {
    const page = await getPluginComments(props.pluginId, comment.replies?.pageInfo.endCursor, comment.id)
    if (version !== revision || !comment.replies) return
    comment.replies.nodes = mergeComments(comment.replies.nodes, page.nodes)
    comment.replies.pageInfo = page.pageInfo
    if (published.has(comment.id)) published.set(comment.id, comment)
  } catch (caught) {
    if (version === revision) requestError(caught)
  } finally {
    if (version === revision) loading.value = false
  }
}

async function send() {
  if (loading.value || sending.value || !body.value.trim()) return
  const version = revision
  const target = replyTo.value
  sending.value = true
  error.value = ''
  try {
    const result = await postPluginComment(props.pluginId, body.value, target?.id)
    if (version !== revision) return
    discussion.value = result.discussion
    const visibleTarget = comments.value.find(comment => comment.id === target?.id)
    if (visibleTarget?.replies) {
      publishedReplies.set(visibleTarget.id, mergeComments(publishedReplies.get(visibleTarget.id) || [], [result.comment]))
      visibleTarget.replies.nodes = mergeComments(visibleTarget.replies.nodes, [result.comment])
    } else if (!target) {
      const comment = {
        ...result.comment,
        replies: { nodes: [], pageInfo: { hasNextPage: false, endCursor: null } },
      }
      published.set(comment.id, comment)
      comments.value = mergeComments(comments.value, [comment])
    }
    body.value = ''
    replyTo.value = null
    await nextTick()
    if (version === revision) {
      const element = Array.from(document.querySelectorAll<HTMLElement>('[data-comment-id]'))
        .find(node => node.dataset.commentId === result.comment.id)
      element?.scrollIntoView({ behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth', block: 'nearest' })
    }
  } catch (caught) {
    if (version === revision) requestError(caught)
  } finally {
    if (version === revision) sending.value = false
  }
}

watch([() => props.pluginId, () => github.user], () => {
  revision++
  comments.value = []
  discussion.value = null
  pageInfo.value = { endCursor: null, hasNextPage: false }
  if (draftPlugin !== props.pluginId) {
    body.value = ''
    replyTo.value = null
    published.clear()
    publishedReplies.clear()
    draftPlugin = props.pluginId
  }
  error.value = ''
  loading.value = false
  sending.value = false
  if (github.connected) void load()
}, { immediate: true })
</script>
