<template>
  <section class="space-y-4" :aria-label="t('pluginComments.title')">
    <div class="flex flex-wrap items-center justify-between gap-3 text-sm">
      <span v-if="github.user" class="text-theme-body">{{ t('pluginComments.account', { account: github.user.login }) }}</span>
      <a v-if="discussion" :href="discussion.url" target="_blank" rel="noopener noreferrer" class="text-status-info hover:underline">{{ t('pluginComments.open_github') }}</a>
      <UiButton v-if="github.connected" variant="secondary" :disabled="loading || sending" @click="load()">{{ t('pluginComments.refresh') }}</UiButton>
    </div>
    <UiButton v-if="!github.connected" @click="github.open()">{{ t('pluginComments.login') }}</UiButton>
    <template v-else>
      <p v-if="error" role="alert" class="whitespace-pre-wrap break-words text-sm text-status-danger">{{ error }}</p>
      <p v-if="loading" role="status" class="text-sm text-theme-subtle">{{ t('pluginComments.loading') }}</p>
      <p v-if="!loading && !comments.length && !error" class="text-sm text-theme-subtle">{{ t('pluginComments.empty') }}</p>
      <article v-for="comment in comments" :key="comment.id" class="space-y-3 rounded-lg border border-divider p-4">
        <div class="flex flex-wrap items-center gap-3 text-xs text-theme-subtle">
          <span class="font-medium text-theme-high">{{ comment.author?.login || t('pluginComments.deleted_user') }}</span>
          <a :href="comment.url" target="_blank" rel="noopener noreferrer" class="hover:underline">{{ new Date(comment.createdAt).toLocaleString() }}</a>
          <button type="button" class="text-status-info hover:underline" :disabled="sending" @click="replyTo = comment">{{ t('pluginComments.reply') }}</button>
        </div>
        <p class="whitespace-pre-wrap break-words text-sm text-theme-body">{{ comment.body }}</p>
        <div v-for="reply in comment.replies?.nodes" :key="reply.id" class="ml-3 border-l border-divider pl-3">
          <div class="flex flex-wrap gap-3 text-xs text-theme-subtle">
            <span class="font-medium text-theme-high">{{ reply.author?.login || t('pluginComments.deleted_user') }}</span>
            <a :href="reply.url" target="_blank" rel="noopener noreferrer" class="hover:underline">{{ new Date(reply.createdAt).toLocaleString() }}</a>
          </div>
          <p class="mt-2 whitespace-pre-wrap break-words text-sm text-theme-body">{{ reply.body }}</p>
        </div>
        <UiButton v-if="comment.replies?.pageInfo.hasNextPage" variant="secondary" :disabled="loading || sending" @click="loadReplies(comment)">{{ t('pluginComments.more_replies') }}</UiButton>
      </article>
      <UiButton v-if="pageInfo.hasNextPage" variant="secondary" :disabled="loading || sending" @click="load(true)">{{ t('pluginComments.more') }}</UiButton>
      <a v-if="postedUrl" :href="postedUrl" target="_blank" rel="noopener noreferrer" role="status" class="block text-sm text-status-info hover:underline">{{ t('pluginComments.posted') }}</a>
      <form class="space-y-3" @submit.prevent="send">
        <div v-if="replyTo" class="flex items-center gap-3 text-sm text-theme-subtle">
          <span>{{ t('pluginComments.replying', { account: replyTo.author?.login || t('pluginComments.deleted_user') }) }}</span>
          <button type="button" class="text-status-info hover:underline" :disabled="sending" @click="replyTo = null">{{ t('pluginComments.cancel_reply') }}</button>
        </div>
        <label :for="inputId" class="block text-sm text-theme-body">{{ t('pluginComments.write') }}</label>
        <UiTextarea :id="inputId" v-model="body" maxlength="10000" rows="4" :disabled="sending" class="w-full rounded-lg px-3 py-2 text-sm transition-colors" />
        <UiButton type="submit" :disabled="loading || sending || !body.trim()">{{ t(sending ? 'pluginComments.sending' : 'pluginComments.send') }}</UiButton>
      </form>
    </template>
  </section>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import UiButton from '@/components/ui/UiButton.vue'
import UiTextarea from '@/components/ui/UiTextarea.vue'
import { useGitHubStore } from '@/stores/github'
import { getPluginComments, postPluginComment, gitHubErrorMessage, type DiscussionComment, type DiscussionPageInfo } from '@/api/github'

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
const postedUrl = ref('')
let revision = 0
onBeforeUnmount(() => { revision++ })

async function load(append = false) {
  if (loading.value) return
  const version = revision
  loading.value = true
  error.value = ''
  try {
    const page = await getPluginComments(props.pluginId, append ? pageInfo.value.endCursor : null)
    if (version !== revision) return
    comments.value = append ? [...comments.value, ...page.nodes] : page.nodes
    discussion.value = page.discussion
    pageInfo.value = page.pageInfo
  } catch (caught) {
    if (version === revision) error.value = gitHubErrorMessage(caught, t, te)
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
    comment.replies.nodes.push(...page.nodes)
    comment.replies.pageInfo = page.pageInfo
  } catch (caught) {
    if (version === revision) error.value = gitHubErrorMessage(caught, t, te)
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
    postedUrl.value = result.comment.url
    discussion.value = result.discussion
    const visibleTarget = comments.value.find(comment => comment.id === target?.id)
    if (visibleTarget?.replies && !visibleTarget.replies.pageInfo.hasNextPage) {
      visibleTarget.replies.nodes.push(result.comment)
    } else if (!target && !pageInfo.value.hasNextPage) {
      comments.value.push({
        ...result.comment,
        replies: { nodes: [], pageInfo: { hasNextPage: false, endCursor: null } },
      })
    }
    body.value = ''
    replyTo.value = null
  } catch (caught) {
    if (version === revision) error.value = gitHubErrorMessage(caught, t, te)
  } finally {
    if (version === revision) sending.value = false
  }
}

watch([() => props.pluginId, () => github.user], () => {
  revision++
  comments.value = []
  discussion.value = null
  pageInfo.value = { endCursor: null, hasNextPage: false }
  replyTo.value = null
  body.value = ''
  postedUrl.value = ''
  error.value = ''
  loading.value = false
  sending.value = false
  if (github.connected) void load()
}, { immediate: true })
</script>
