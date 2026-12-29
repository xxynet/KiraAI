<template>
  <div>
    <!-- Title -->
    <div class="flex items-center mb-6">
      <h3 class="text-lg font-semibold text-theme-strong">{{ $t('settings.title') }}</h3>
    </div>

    <!-- Tabs -->
    <div class="flex space-x-4 mb-6 border-b border-divider">
      <button
        v-for="tab in tabs"
        :key="tab.key"
        type="button"
        class="px-3 py-2 text-sm font-medium border-b-2 focus:outline-none transition-colors duration-150"
        :class="activeTab === tab.key ? 'border-[var(--color-tab-active-border)] text-[var(--color-tab-active-text)]' : 'border-transparent text-theme-subtle text-theme-subtle-hover hover:border-gray-300 dark:hover:border-gray-600'"
        @click="activeTab = tab.key"
      >
        {{ tab.label }}
        <span
          v-if="tab.key === 'custom' && customDirty"
          class="inline-block h-2 w-2 rounded-full bg-[var(--accent-500)] align-middle"
        ><span class="sr-only">{{ $t('settings.custom_unsaved') }}</span></span>
      </button>
    </div>

    <!-- Storage Tab -->
    <div v-show="activeTab === 'storage'" class="space-y-8">
      <!-- Storage Overview -->
      <div>
        <div class="flex items-center justify-between mb-4">
          <h4 class="text-base font-semibold text-theme-strong">{{ $t('settings.storage_title') }}</h4>
          <button
            type="button"
            class="px-3 py-1.5 text-xs font-medium text-theme-supporting bg-gray-100 dark:bg-gray-700 rounded-lg hover:bg-gray-200 dark:hover:bg-gray-600 transition-colors"
            :disabled="storageLoading || cleaningCategory !== null"
            @click="fetchStorageInfo()"
          >
            {{ $t('settings.storage_refresh') }}
          </button>
        </div>

        <div v-if="storageLoading" class="flex items-center justify-center py-12">
          <div class="animate-spin rounded-full h-8 w-8 border-b-2 border-[var(--accent-600)]"></div>
        </div>

        <template v-else-if="storageInfo">
          <div class="rounded-xl border border-divider p-5 mb-5">
            <div class="flex flex-wrap items-start justify-between gap-3">
              <div>
                <h5 class="text-base font-semibold text-theme-strong">{{ $t('settings.storage_instance_usage') }}</h5>
                <p v-if="storageCheckedAt" class="text-sm text-theme-subtle mt-1">
                  {{ $t('settings.storage_checked_at', { time: storageCheckedAt.toLocaleTimeString(locale) }) }}
                </p>
              </div>
              <span class="text-2xl font-semibold tabular-nums text-theme-strong">{{ formatBytes(storageInfo.total_size_bytes) }}</span>
            </div>
            <div class="flex gap-px h-3 mt-5 rounded-full overflow-hidden bg-gray-100 dark:bg-gray-700"
              role="img" :aria-label="$t('settings.storage_instance_usage') + ': ' + formatBytes(storageInfo.total_size_bytes)">
              <div v-for="segment in storageSegments" :key="segment.id"
                :class="segment.color" class="min-w-0 transition-all duration-300"
                :style="{ flexGrow: segment.size_bytes, flexBasis: '0px' }"
                :title="$t('settings.storage_usage_' + segment.id) + ': ' + formatBytes(segment.size_bytes)">
              </div>
            </div>
            <ul v-if="storageSegments.length" class="flex flex-wrap gap-x-6 gap-y-3 mt-4 text-sm">
              <li v-for="segment in storageSegments" :key="segment.id" class="flex items-center gap-2 min-w-0">
                <span class="w-3 h-3 shrink-0 rounded-sm" :class="segment.color" aria-hidden="true"></span>
                <span class="text-theme-body">{{ $t('settings.storage_usage_' + segment.id) }}</span>
                <span class="tabular-nums text-theme-subtle">{{ formatBytes(segment.size_bytes) }}</span>
              </li>
            </ul>
            <p v-else class="text-sm text-theme-subtle mt-3">{{ $t('settings.storage_no_data') }}</p>
          </div>
          <p class="text-sm text-theme-subtle mb-4">{{ $t('settings.storage_cleanup_hint') }}</p>
          <div class="space-y-3 mb-5">
            <div v-for="category in storageInfo.categories" :key="category.id"
              class="rounded-xl border border-divider p-4 sm:p-5 flex flex-col sm:flex-row gap-4 sm:items-center">
              <div class="flex-1 min-w-0">
                <h5 class="font-semibold text-theme-strong">{{ $t('settings.storage_category_' + category.id) }}</h5>
                <p class="text-sm text-theme-subtle mt-1">{{ $t('settings.storage_description_' + category.id) }}</p>
                <p v-if="category.available" class="text-xs text-theme-supporting mt-2">
                  {{ formatBytes(category.size_bytes) }} · {{ $t('settings.storage_items', { count: category.item_count }) }}
                  <template v-if="category.id !== 'message_archives'">
                    · {{ $t('settings.storage_cleanable', { size: formatBytes(category.cleanable_bytes), count: category.cleanable_count }) }}
                  </template>
                </p>
                <p v-else class="text-xs text-theme-subtle mt-2">{{ $t('settings.storage_unavailable') }}</p>
              </div>
              <button type="button"
                class="shrink-0 px-4 py-2 text-sm font-medium border border-red-200 dark:border-red-900 text-status-danger rounded-lg hover:bg-red-50 dark:hover:bg-red-900/20 disabled:opacity-50 disabled:cursor-not-allowed"
                :disabled="!category.available || (category.id === 'message_archives' ? category.item_count === 0 : category.cleanable_count === 0) || cleaningCategory !== null"
                @click="requestStorageCleanup(category)">
                {{ $t(cleaningCategory === category.id ? 'settings.storage_cleaning' : 'settings.storage_clean') }}
              </button>
            </div>
          </div>
          <details class="rounded-lg border border-divider p-4">
            <summary class="cursor-pointer text-sm font-semibold text-theme-body">{{ $t('settings.storage_details') }}</summary>
            <div class="mt-4 space-y-4">
              <!-- Data Path -->
              <div class="bg-gray-50 dark:bg-gray-700/50 rounded-lg p-4 mb-4">
                <div class="flex justify-between items-center">
                  <span class="text-sm text-theme-subtle">{{ $t('settings.storage_data_path') }}</span>
                  <span class="text-sm font-mono font-medium text-theme-strong break-all text-right max-w-[70%]">{{ storageInfo.data_path }}</span>
                </div>
                <div class="flex justify-between items-center mt-2">
                  <span class="text-sm text-theme-subtle">{{ $t('settings.storage_total_size') }}</span>
                  <span class="text-sm font-medium text-theme-strong">{{ formatBytes(storageInfo.total_size_bytes) }}</span>
                </div>
              </div>

              <!-- Disk Usage -->
              <div class="bg-gray-50 dark:bg-gray-700/50 rounded-lg p-4 mb-4">
                <h5 class="text-sm font-semibold text-theme-body mb-3">{{ $t('settings.storage_disk_usage') }}</h5>
                <div class="space-y-2">
                  <div class="flex justify-between text-sm">
                    <span class="text-theme-subtle">{{ $t('settings.storage_disk_total') }}</span>
                    <span class="font-medium text-theme-strong">{{ formatBytes(storageInfo.disk_total_bytes) }}</span>
                  </div>
                  <div class="flex justify-between text-sm">
                    <span class="text-theme-subtle">{{ $t('settings.storage_disk_used') }}</span>
                    <span class="font-medium text-theme-strong">{{ formatBytes(storageInfo.disk_used_bytes) }}</span>
                  </div>
                  <div class="flex justify-between text-sm">
                    <span class="text-theme-subtle">{{ $t('settings.storage_disk_free') }}</span>
                    <span class="font-medium text-theme-strong">{{ formatBytes(diskFreeBytes) }}</span>
                  </div>
                  <!-- Progress bar -->
                  <div class="w-full bg-gray-200 dark:bg-gray-600 rounded-full h-3 mt-2">
                    <div
                      class="h-3 rounded-full transition-all duration-500"
                      :class="diskUsagePercent > 90 ? 'bg-red-500' : diskUsagePercent > 70 ? 'bg-yellow-500' : 'bg-blue-500'"
                      :style="{ width: diskUsagePercent + '%' }"
                    ></div>
                  </div>
                  <div class="text-right text-xs text-theme-subtle">
                    {{ diskUsagePercent.toFixed(1) }}%
                  </div>
                </div>
              </div>

              <!-- Directory Breakdown -->
              <div class="bg-gray-50 dark:bg-gray-700/50 rounded-lg p-4">
                <h5 class="text-sm font-semibold text-theme-body mb-3">{{ $t('settings.storage_directories') }}</h5>
                <div v-if="storageInfo.directories.length === 0" class="text-sm text-theme-faint text-center py-4">
                  {{ $t('settings.storage_no_data') }}
                </div>
                <table v-else class="w-full text-sm">
                  <thead>
                    <tr class="border-b border-divider">
                      <th class="text-left py-2 text-theme-subtle font-medium">{{ $t('settings.storage_dir_name') }}</th>
                      <th class="text-right py-2 text-theme-subtle font-medium">{{ $t('settings.storage_dir_size') }}</th>
                      <th class="text-right py-2 text-theme-subtle font-medium">{{ $t('settings.storage_dir_files') }}</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr v-for="dir in storageInfo.directories" :key="dir.name" class="border-b border-divider-soft last:border-0">
                      <td class="py-2 font-mono text-theme-strong">{{ dir.name }}</td>
                      <td class="py-2 text-right text-theme-supporting">{{ formatBytes(dir.size_bytes) }}</td>
                      <td class="py-2 text-right text-theme-supporting">{{ dir.file_count }}</td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </div>
          </details>
        </template>
      </div>

      <!-- Backup & Restore -->
      <div>
        <h4 class="text-base font-semibold text-theme-strong mb-4">{{ $t('settings.backup_title') }}</h4>

        <div class="flex flex-wrap gap-3 mb-4">
          <button
            type="button"
            class="px-4 py-2 text-sm font-medium bg-[var(--color-button-primary-bg)] text-[var(--color-button-primary-text)] rounded-lg hover:bg-[var(--color-button-primary-hover-bg)] transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
            :disabled="backupLoading || backupChecking"
            @click="backupConfirmRef?.open()"
          >
            {{ backupLoading ? $t('settings.backup_creating') : $t('settings.backup_create') }}
          </button>

          <button
            type="button"
            class="px-4 py-2 text-sm font-medium bg-gray-100 dark:bg-gray-700 text-theme-body rounded-lg hover:bg-gray-200 dark:hover:bg-gray-600 transition-colors"
            @click="restoreModalVisible = true"
          >
            {{ $t('settings.restore_title') }}
          </button>
        </div>

        <div v-if="backupProgress" class="mb-4" aria-live="polite">
          <div class="flex justify-between text-sm text-theme-body mb-2">
            <span>{{ backupProgressLabel }}</span>
            <span>{{ backupProgress.percent }}%</span>
          </div>
          <div
            class="h-2 bg-gray-100 dark:bg-gray-700 rounded-full overflow-hidden"
            role="progressbar"
            :aria-label="$t('settings.backup_progress')"
            :aria-valuenow="backupProgress.percent"
            :aria-valuemin="0"
            :aria-valuemax="100"
          >
            <div class="h-full bg-[var(--accent-600)] rounded-full transition-all" :style="{ width: backupProgress.percent + '%' }"></div>
          </div>
        </div>

        <!-- Backup List -->
        <div v-if="backupList.length > 0">
          <h5 class="text-sm font-semibold text-theme-body mb-2">{{ $t('settings.backup_list') }}</h5>
          <div class="bg-gray-50 dark:bg-gray-700/50 rounded-lg divide-y divide-gray-100 dark:divide-gray-700">
            <div
              v-for="backup in backupList"
              :key="backup.filename"
              class="flex items-center justify-between px-4 py-3"
            >
              <div class="flex-1 min-w-0">
                <p class="text-sm font-mono text-theme-strong truncate">{{ backup.filename }}</p>
                <p class="text-xs text-theme-faint mt-0.5">
                  {{ formatBytes(backup.size_bytes) }} &middot; {{ formatDate(backup.created_at) }}
                </p>
              </div>
              <div class="flex items-center gap-2 ml-4">
                <button
                  type="button"
                  class="px-2.5 py-1 text-xs font-medium text-status-success hover:bg-green-50 dark:hover:bg-green-900/20 rounded transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
                  :disabled="restoreLoading"
                  @click="openListConfirm('restore', backup.filename)"
                >
                  {{ $t('settings.backup_restore') }}
                </button>
                <button
                  type="button"
                  class="px-2.5 py-1 text-xs font-medium text-action hover:bg-action-subtle rounded transition-colors"
                  @click="handleDownloadBackup(backup.filename)"
                >
                  {{ $t('settings.backup_download') }}
                </button>
                <button
                  type="button"
                  class="px-2.5 py-1 text-xs font-medium text-status-danger hover:bg-red-50 dark:hover:bg-red-900/20 rounded transition-colors"
                  @click="openListConfirm('delete', backup.filename)"
                >
                  {{ $t('settings.backup_delete') }}
                </button>
              </div>
            </div>
          </div>
        </div>
        <div v-else class="text-sm text-theme-faint text-center py-4 bg-gray-50 dark:bg-gray-700/50 rounded-lg">
          {{ $t('settings.backup_no_backups') }}
        </div>
      </div>
    </div>

    <!-- System Tab -->
    <div v-show="activeTab === 'system'" class="space-y-4">
      <section aria-labelledby="access-title" class="flex flex-wrap items-center gap-4 rounded-xl border border-divider bg-[var(--color-surface-raised)] p-4 sm:p-5">
        <div class="flex min-w-0 flex-auto items-start gap-3 sm:flex-1">
          <span class="rounded-lg bg-action-subtle p-2.5 text-action">
            <IconKey class="h-5 w-5" aria-hidden="true" />
          </span>
          <div>
            <div class="flex flex-wrap items-center gap-2">
              <h4 id="access-title" class="font-semibold text-theme-strong">{{ $t('settings.system_access') }}</h4>
              <span
                v-if="typeof authEnabled === 'boolean'"
                class="inline-flex items-center rounded-full px-2 py-1 text-xs font-medium leading-none"
                :class="authEnabled ? 'bg-[var(--color-success-soft)] text-green-800 dark:text-green-300' : 'bg-[var(--color-warning-soft)] text-amber-800 dark:text-amber-300'"
              >
                {{ $t(authEnabled ? 'settings.system_auth_on' : 'settings.system_auth_off') }}
              </span>
            </div>
            <p role="status" class="mt-1 text-sm text-theme-subtle">
              {{ $t(authDescription) }}
            </p>
          </div>
        </div>
        <UiButton v-if="authEnabled === true" class="w-full text-sm font-medium sm:w-auto" @click="openChangeTokenModal()">
          {{ $t('settings.token_submit') }}
        </UiButton>
        <UiButton v-else-if="authEnabled === 'error'" variant="secondary" class="w-full text-sm sm:w-auto" @click="loadAuthConfig">
          {{ $t('header.retry') }}
        </UiButton>
      </section>

      <section aria-labelledby="maintenance-title" class="flex flex-wrap items-center gap-4 rounded-xl border border-divider bg-[var(--color-surface-raised)] p-4 sm:p-5">
        <div class="flex min-w-0 flex-auto items-start gap-3 sm:flex-1">
          <span class="rounded-lg bg-red-50 p-2.5 text-status-danger dark:bg-red-900/20">
            <IconServer class="h-5 w-5" aria-hidden="true" />
          </span>
          <div>
            <h4 id="maintenance-title" class="font-semibold text-theme-strong">{{ $t('settings.system_title') }}</h4>
            <p class="mt-1 text-sm text-theme-subtle">{{ $t('settings.system_restart_desc') }}</p>
          </div>
        </div>
        <UiButton
          variant="danger"
          class="inline-flex w-full items-center justify-center gap-2 text-sm font-medium sm:w-auto"
          :disabled="restarting"
          @click="restartConfirmRef?.open()"
        >
          <IconRefresh class="h-4 w-4" :class="{ 'animate-spin': restarting }" aria-hidden="true" />
          {{ restarting ? $t('header.restarting') : $t('settings.system_restart') }}
        </UiButton>
      </section>
    </div>

    <!-- Customization Tab -->
    <div v-show="activeTab === 'custom'" class="space-y-6">
      <div
        class="sticky top-20 z-20 flex items-center justify-between gap-3 rounded-xl border bg-[var(--color-surface)] p-3 shadow-sm transition-colors"
        :class="customDirty ? 'border-[var(--accent-500)]' : 'border-divider'"
      >
        <div role="status" class="flex items-center gap-2 text-sm">
          <IconWarning v-if="customDirty" class="h-5 w-5 shrink-0 text-status-warning" aria-hidden="true" />
          <IconInfo v-else class="h-5 w-5 shrink-0 text-action" aria-hidden="true" />
          <span :class="customDirty ? 'font-medium text-theme-strong' : 'text-theme-subtle'">
            {{ $t(customDirty ? 'settings.custom_unsaved' : 'settings.custom_save_hint') }}
          </span>
        </div>
        <UiButton
          class="shrink-0 text-sm font-medium focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--accent-500)]"
          :disabled="saving || !customDirty"
          @click="handleSave"
        >
          {{ $t('settings.save') }}
        </UiButton>
      </div>

      <section class="space-y-5 rounded-lg border border-control p-4">
        <div>
          <label for="custom-webui-title" class="block text-sm font-medium text-theme-body mb-2">
            {{ $t('settings.custom_webui_title') }}
          </label>
          <UiInput
            id="custom-webui-title"
            v-model="customWebUITitle"
            type="text"
            class="w-full px-3 py-2 text-sm rounded-lg"
            :placeholder="$t('settings.custom_webui_title_placeholder')"
          />
        </div>

        <div class="flex items-center justify-between gap-4">
          <div>
            <label for="sidebar-collapsed-icons" class="block text-sm font-medium text-theme-body">
              {{ $t('settings.sidebar_collapsed_icons') }}
            </label>
            <p id="sidebar-collapsed-icons-description" class="text-xs text-theme-subtle mt-1">
              {{ $t('settings.sidebar_collapsed_icons_desc') }}
            </p>
          </div>
          <ToggleSwitch
            id="sidebar-collapsed-icons"
            v-model="sidebarCollapsedIcons"
            show-state
            :aria-label="$t('settings.sidebar_collapsed_icons')"
            aria-describedby="sidebar-collapsed-icons-description"
          />
        </div>

        <fieldset>
          <legend class="text-sm font-medium text-theme-body mb-2">
            {{ $t('settings.sidebar_group_style') }}
          </legend>
          <div class="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <label
              v-for="option in sidebarGroupStyleOptions"
              :key="option.value"
              class="flex items-start gap-3 p-4 border rounded-lg cursor-pointer transition-colors"
              :class="sidebarGroupStyle === option.value
                ? 'border-[var(--accent-500)] bg-action-subtle'
                : 'border-control hover:border-[var(--accent-400)] dark:hover:border-control'"
            >
              <input
                v-model="sidebarGroupStyle"
                type="radio"
                name="sidebar-group-style"
                :value="option.value"
                class="ui-radio mt-0.5"
              />
              <span>
                <span class="block text-sm font-medium text-theme-body">{{ option.label }}</span>
                <span class="block text-xs text-theme-subtle mt-1">{{ option.description }}</span>
              </span>
            </label>
          </div>
        </fieldset>
      </section>

      <section aria-labelledby="seasonal-title" class="rounded-lg border border-control p-4 text-sm text-theme-body">
        <div class="flex items-center justify-between gap-4">
          <span id="seasonal-title" class="font-medium">{{ $t('settings.seasonal_touches') }}</span>
          <div class="flex shrink-0 items-center gap-2">
            <span class="text-xs text-theme-subtle">{{ $t(seasonal.seasonal_touches ? 'common.on' : 'common.off') }}</span>
            <ToggleSwitch id="seasonal_touches" v-model="seasonal.seasonal_touches" aria-labelledby="seasonal-title" />
          </div>
        </div>
        <div v-if="seasonal.seasonal_touches" class="mt-4 space-y-4 border-t border-control pt-4">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <span id="seasonal-intensity">{{ $t('settings.seasonal_intensity') }}</span>
            <CustomSelect
              v-model="seasonal.seasonal_intensity"
              class="w-36"
              aria-labelledby="seasonal-intensity"
              :options="intensityOptions"
            />
          </div>
          <div
            v-for="effect in seasonalEffects"
            :key="effect"
            class="flex items-center justify-between gap-4"
            :class="{ 'border-t border-control pt-4': effect === 'winter_snow' }"
          >
            <span :id="`${effect}-label`">{{ $t(`settings.${effect}`) }}</span>
            <div class="flex shrink-0 items-center gap-2">
              <span class="text-xs text-theme-subtle">{{ $t(seasonal[effect] ? 'common.on' : 'common.off') }}</span>
              <ToggleSwitch :id="effect" v-model="seasonal[effect]" :aria-labelledby="`${effect}-label`" />
            </div>
          </div>
        </div>
      </section>

      <section class="space-y-5 rounded-lg border border-control p-4">
        <SidebarLayoutEditor v-model="sidebarLayout" v-model:hidden-items="sidebarHiddenItems" />
      </section>

      <CollapsibleSection
        v-model:collapsed="customCodeCollapsed"
        :title="$t('settings.custom_code')"
      >
        <div class="space-y-6">
          <div>
            <label class="block text-sm font-medium text-theme-body mb-2">
              {{ $t('settings.custom_css') }}
            </label>
            <div class="border border-control rounded-lg overflow-hidden" style="height: 300px;">
              <MonacoEditor
                v-model="customCSS"
                language="css"
                :height="300"
              />
            </div>
          </div>

          <div>
            <label class="block text-sm font-medium text-theme-body mb-2">
              {{ $t('settings.custom_js') }}
            </label>
            <div class="border border-control rounded-lg overflow-hidden" style="height: 300px;">
              <MonacoEditor
                v-model="customJS"
                language="javascript"
                :height="300"
              />
            </div>
          </div>
        </div>
      </CollapsibleSection>
    </div>

    <!-- About Tab -->
    <div v-show="activeTab === 'about'" class="mx-auto max-w-3xl space-y-4 text-sm">
      <section class="glass-card overflow-hidden rounded-2xl">
        <div class="flex flex-col items-center gap-5 bg-gradient-to-br from-rose-400/10 via-transparent to-amber-400/10 p-6 text-center sm:flex-row sm:p-8 sm:text-left">
          <img src="/icon.png" alt="" class="h-20 w-20 shrink-0 rounded-2xl object-cover shadow-lg" />
          <div class="min-w-0">
            <h2 class="text-2xl font-bold tracking-tight text-theme-strong">KiraAI</h2>
            <p class="mt-1 text-theme-supporting">{{ $t('settings.about_tagline') }}</p>
            <div class="mt-3 flex flex-wrap justify-center gap-2 text-xs font-medium sm:justify-start">
              <span class="inline-flex items-center break-all rounded-full bg-action-highlight px-2.5 py-1 text-[var(--color-action-highlight-text)]">
                <span class="sr-only">{{ $t('settings.about_version') }}</span> {{ projectVersion }}
              </span>
              <span class="rounded-full border border-control px-2.5 py-1 text-theme-supporting">
                <span class="sr-only">{{ $t('settings.about_license') }}</span> AGPL-3.0
              </span>
            </div>
          </div>
        </div>
        <div class="flex flex-col gap-4 border-t border-divider px-6 py-5 sm:flex-row sm:items-center sm:justify-between sm:px-8">
          <div>
            <h3 class="font-semibold text-theme-strong">{{ $t('settings.about_star_title') }}</h3>
            <p class="mt-1 leading-relaxed text-theme-subtle">{{ $t('settings.about_star_hint') }}</p>
          </div>
          <a
            :href="projectRepo"
            target="_blank"
            rel="noopener noreferrer"
            class="inline-flex shrink-0 items-center justify-center gap-2 rounded-lg border border-control bg-[var(--color-surface-raised)] px-4 py-2.5 font-bold text-[#e3ac39] dark:text-[#f4c860] transition-colors hover:border-current hover:bg-[var(--color-surface-raised-hover)] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-4 active:bg-amber-500/10"
          >
            <StarFilled class="h-5 w-5" aria-hidden="true" />
            {{ $t('settings.about_star_action') }}
            <IconExternalLink class="h-3.5 w-3.5" aria-hidden="true" />
          </a>
        </div>
      </section>

      <div class="grid gap-4 md:grid-cols-2">
        <section class="glass-card rounded-xl p-4">
          <h3 class="mb-2 px-2 font-semibold text-theme-strong">{{ $t('settings.about_resources') }}</h3>
          <a
            v-for="link in projectLinks"
            :key="link.href"
            :href="link.href"
            target="_blank"
            rel="noopener noreferrer"
            class="flex items-center gap-3 rounded-lg px-2 py-3 text-theme-body transition-colors hover:bg-action-subtle focus-visible:outline-offset-2"
          >
            <component :is="link.icon" class="h-5 w-5 shrink-0 text-action" aria-hidden="true" />
            {{ link.label }}
            <IconExternalLink class="ml-auto h-4 w-4 shrink-0 text-theme-subtle" aria-hidden="true" />
          </a>
        </section>
        <section class="glass-card rounded-xl p-4">
          <h3 class="mb-2 px-2 font-semibold text-theme-strong">{{ $t('settings.about_community') }}</h3>
          <button
            type="button"
            class="flex w-full flex-wrap items-center gap-2 rounded-lg px-2 py-3 text-theme-body transition-colors hover:bg-action-subtle focus-visible:outline-offset-2"
            :title="$t('settings.about_copy_group')"
            :aria-label="$t('settings.about_copy_group') + ' ' + qqGroup"
            @click="copyGroupNumber"
          >
            <IconChat class="mr-1 h-5 w-5 text-action" aria-hidden="true" />
            {{ $t('settings.about_group') }}
            <span class="ml-auto select-all tabular-nums text-theme-supporting">{{ qqGroup }}</span>
            <IconCheck v-if="groupCopied" class="h-4 w-4 text-status-success" aria-hidden="true" />
            <IconCopy v-else class="h-4 w-4 text-theme-subtle" aria-hidden="true" />
          </button>
          <a
            href="https://discord.gg/mRNmVmFHn3"
            target="_blank"
            rel="noopener noreferrer"
            class="flex items-center gap-3 rounded-lg px-2 py-3 text-theme-body transition-colors hover:bg-action-subtle focus-visible:outline-offset-2"
          >
            <IconChat class="h-5 w-5 text-action" aria-hidden="true" />
            Discord
            <IconExternalLink class="ml-auto h-4 w-4 text-theme-subtle" aria-hidden="true" />
          </a>
        </section>
      </div>
    </div>

    <!-- Storage Cleanup Confirm Modal -->
    <ConfirmModal
      ref="storageConfirmRef"
      :title="$t('settings.storage_confirm_title', { name: selectedStorageCategory ? $t('settings.storage_category_' + selectedStorageCategory.id) : '' })"
      :message="storageCleanupMessage"
      :confirm-text="$t('settings.storage_clean')"
      :cancel-text="$t('settings.backup_confirm_cancel')"
      :confirm-disabled="archivePreviewLoading || archivePreviewFailed || !selectedStorageCategory?.cleanable_count"
      @confirm="handleStorageCleanup"
      @cancel="cancelStorageCleanup"
    >
      <div v-if="selectedStorageCategory?.id === 'message_archives'" class="mt-4 space-y-3">
        <fieldset>
          <legend class="text-sm font-medium text-theme-body mb-2">{{ $t('settings.storage_archive_range') }}</legend>
          <div class="inline-grid grid-cols-3 rounded-xl bg-gray-100 dark:bg-gray-900/60 p-1">
            <label v-for="days in archiveRetentionOptions" :key="days" class="relative cursor-pointer">
              <input v-model="archiveRetentionDays" type="radio" name="storage-archive-retention"
                :value="days" :disabled="archivePreviewLoading" class="peer sr-only" @change="refreshArchivePreview" />
              <span class="block rounded-lg px-4 py-2 text-center text-base ring-1 ring-inset ring-transparent transition-colors peer-checked:bg-white peer-checked:shadow-sm peer-checked:ring-gray-300 dark:peer-checked:bg-gray-700 dark:peer-checked:ring-gray-500 peer-focus-visible:outline peer-focus-visible:outline-2 peer-focus-visible:outline-[var(--accent-500)] peer-disabled:cursor-wait peer-disabled:opacity-50"
                :class="archiveRetentionDays === days ? 'text-theme-strong' : 'text-theme-subtle'">
                {{ $t('settings.storage_archive_days', { days }) }}
              </span>
            </label>
          </div>
        </fieldset>
        <p v-if="archivePreviewLoading" class="text-sm text-theme-subtle" aria-live="polite">
          {{ $t('settings.storage_preview_loading') }}
        </p>
        <div v-else-if="archivePreviewFailed" class="flex items-center gap-3 text-sm">
          <span class="text-status-danger">{{ $t('settings.storage_load_failed') }}</span>
          <button type="button" class="text-action" @click="refreshArchivePreview">{{ $t('settings.storage_refresh') }}</button>
        </div>
        <p v-else class="text-sm text-theme-supporting" aria-live="polite">
          {{ $t('settings.storage_cleanable', { size: formatBytes(selectedStorageCategory.cleanable_bytes), count: selectedStorageCategory.cleanable_count }) }}
        </p>
      </div>
    </ConfirmModal>
    <!-- Restart Confirm Modal -->
    <ConfirmModal
      ref="restartConfirmRef"
      variant="danger"
      :title="$t('settings.system_restart')"
      :message="$t('settings.system_restart_confirm')"
      :cancel-text="$t('settings.backup_confirm_cancel')"
      :confirm-text="$t('settings.system_restart')"
      @confirm="handleRestart"
    />

    <!-- Backup Confirm Modal -->
    <ConfirmModal
      ref="backupConfirmRef"
      variant="info"
      :title="$t('settings.backup_create')"
      :message="$t('settings.backup_confirm')"
      :cancel-text="$t('settings.backup_confirm_cancel')"
      :confirm-text="$t('settings.backup_confirm_ok')"
      @confirm="handleCreateBackup"
    />

    <!-- List Action Confirm Modal -->
    <ConfirmModal
      ref="listConfirmRef"
      :variant="listAction.type === 'delete' ? 'danger' : 'info'"
      :title="listAction.type === 'delete' ? $t('settings.backup_delete') : $t('settings.backup_restore')"
      :message="listAction.type === 'delete' ? $t('settings.backup_confirm_delete') : $t('settings.restore_confirm')"
      :cancel-text="$t('settings.backup_confirm_cancel')"
      :confirm-text="$t('settings.backup_confirm_ok')"
      @confirm="executeListAction"
    />

    <!-- Restore Modal -->
    <Modal v-model="restoreModalVisible" content-class="max-w-lg">
      <div class="bg-white dark:bg-gray-800 rounded-lg shadow-xl">
        <div class="px-6 py-4">
          <h3 class="text-lg font-semibold text-theme-strong mb-2">
            {{ $t('settings.restore_title') }}
          </h3>
          <p class="text-sm text-theme-subtle mb-4">
            {{ $t('settings.restore_upload_hint') }}
          </p>
          <FileDropzone
            ref="restoreDropzoneRef"
            v-model="restoreFile"
            accept=".zip"
            title-key="settings.restore_dropzone_title"
            title-fallback="拖拽备份文件到此处，或点击选择"
            reselect-key="settings.restore_dropzone_reselect"
            reselect-fallback="点击或拖拽可重新选择文件"
          />
        </div>
        <div class="px-6 py-4 border-t border-divider flex justify-end space-x-3">
          <button
            class="px-4 py-2 border border-control rounded-lg text-theme-body hover:bg-gray-50 dark:hover:bg-gray-700 transition-colors"
            @click="restoreModalVisible = false"
          >
            {{ $t('settings.backup_confirm_cancel') }}
          </button>
          <button
            class="px-4 py-2 bg-[var(--color-button-primary-bg)] dark:bg-[var(--color-button-primary-hover-bg)] text-[var(--color-button-primary-text)] rounded-lg hover:bg-[var(--color-button-primary-hover-bg)] dark:hover:bg-[var(--color-button-primary-bg)] transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
            :disabled="!restoreFile || restoreLoading"
            @click="handleRestore"
          >
            {{ restoreLoading ? $t('settings.restore_uploading') : $t('settings.restore_confirm_ok') }}
          </button>
        </div>
      </div>
    </Modal>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted } from 'vue'
import axios from 'axios'
import { StarFilled } from '@element-plus/icons-vue'
import { IconBook, IconChat, IconCheck, IconCopy, IconExternalLink, IconGithub, IconInfo, IconKey, IconRefresh, IconServer, IconWarning } from '@/components/icons'
import { copyTextToClipboard } from '@/utils/clipboard'
import { useI18n } from 'vue-i18n'
import { useRouter } from 'vue-router'
import { seasonalIntensities, useAppStore } from '@/stores/app'
import CustomSelect from '@/components/common/CustomSelect.vue'
import { useSidebarStore } from '@/stores/sidebar'
import { normalizeSidebarLayout, type SidebarLayoutEntry } from '@/navigation/sidebarLayout'
import { notify } from '@/composables/useNotification'
import { openChangeTokenModal } from '@/composables/useChangeTokenModal'
import apiClient from '@/api/client'
import { getAuthConfig } from '@/api/auth'
import MonacoEditor from '@/components/common/MonacoEditor.vue'
import CollapsibleSection from '@/components/common/CollapsibleSection.vue'
import SidebarLayoutEditor from '@/components/layout/SidebarLayoutEditor.vue'
import ToggleSwitch from '@/components/common/ToggleSwitch.vue'
import ConfirmModal from '@/components/common/ConfirmModal.vue'
import Modal from '@/components/common/Modal.vue'
import FileDropzone from '@/components/common/FileDropzone.vue'
import UiButton from '@/components/ui/UiButton.vue'
import UiInput from '@/components/ui/UiInput.vue'
import { applyWebUITitle, CUSTOM_WEBUI_TITLE_KEY } from '@/utils/customWebUI'
import {
  getStorageInfo,
  cleanupStorage,
  type StorageCategory,
  type StorageCategoryId,
  type ArchiveRetentionDays,
  type StorageUsageEntry,
  createBackup,
  getActiveBackup,
  getBackupProgress,
  type BackupProgress,
  listBackups,
  deleteBackup,
  restoreBackup,
  restoreFromBackup,
  type StorageInfoResponse,
  type BackupItem,
} from '@/api/settings'
import { restartAndWait } from '@/composables/useRestart'

const { t, locale } = useI18n()
const router = useRouter()
const appStore = useAppStore()
const sidebarStore = useSidebarStore()
const saving = ref(false)
const activeTab = ref('storage')
const authEnabled = ref<boolean | 'loading' | 'error'>('loading')
const authDescription = computed(() => {
  if (authEnabled.value === 'loading') return 'settings.system_auth_loading'
  if (authEnabled.value === 'error') return 'settings.system_auth_error'
  return authEnabled.value ? 'settings.token_desc' : 'settings.system_auth_disabled_desc'
})

async function loadAuthConfig() {
  authEnabled.value = 'loading'
  try {
    const { data } = await getAuthConfig()
    authEnabled.value = data.auth_enabled
  } catch (error) {
    console.error('Failed to load authentication settings:', error)
    authEnabled.value = 'error'
  }
}


const projectVersion = ref('dev')
const projectRepo = 'https://github.com/KiraAI-Dev/KiraAI'
const qqGroup = '874381335'
const projectLinks = computed(() => [
  { icon: IconGithub, label: t('settings.about_repo'), href: projectRepo },
  { icon: IconBook, label: t('header.docs'), href: t('header.docs_url') },
])

const groupCopied = ref(false)
let groupCopyTimer: ReturnType<typeof setTimeout> | undefined

async function copyGroupNumber() {
  clearTimeout(groupCopyTimer)
  groupCopied.value = false
  try {
    const copied = await copyTextToClipboard(qqGroup)
    if (disposed) return
    if (!copied) {
      notify(t('settings.about_copy_failed'), 'error')
      return
    }
    groupCopied.value = true
    clearTimeout(groupCopyTimer)
    groupCopyTimer = setTimeout(() => { groupCopied.value = false }, 1500)
    notify(t('settings.about_group_copied'), 'success')
  } catch (error) {
    notify(`${t('settings.about_copy_failed')} ${error}`, 'error')
  }
}


const tabs = computed(() => [
  { key: 'storage', label: t('settings.tab_storage') },
  { key: 'system', label: t('settings.tab_system') },
  { key: 'custom', label: t('settings.tab_custom') },
  { key: 'about', label: t('settings.tab_about') },
])

const customCSS = ref('')
const customJS = ref('')
const customCodeCollapsed = ref(true)
const customWebUITitle = ref('')
const sidebarGroupStyle = ref(appStore.sidebarGroupStyle)
const sidebarCollapsedIcons = ref(appStore.sidebarCollapsedIcons)
const seasonal = ref({ ...appStore.seasonal })
const seasonalEffects = [
  'seasonal_motion', 'seasonal_composer', 'seasonal_theme',
  'winter_snow', 'christmas_decorations', 'new_year_decorations', 'spring_festival_decorations',
] as const
const intensityOptions = computed(() => seasonalIntensities.map(value => ({
  value, label: t(`settings.seasonal_${value}`),
})))
const sidebarLayout = ref<SidebarLayoutEntry[] | null>(normalizeSidebarLayout(sidebarStore.layout))
const sidebarHiddenItems = ref([...sidebarStore.hiddenItems])
const customSnapshot = computed(() => JSON.stringify({
  title: customWebUITitle.value,
  css: customCSS.value,
  js: customJS.value,
  groupStyle: sidebarGroupStyle.value,
  collapsedIcons: sidebarCollapsedIcons.value,
  seasonal: seasonal.value,
  layout: sidebarLayout.value,
  hiddenItems: [...sidebarHiddenItems.value].sort(),
}))
const savedCustomSnapshot = ref('')
const customDirty = computed(() => savedCustomSnapshot.value !== customSnapshot.value)

const sidebarGroupStyleOptions = computed(() => [
  { value: 'section', label: t('settings.sidebar_group_style_section'), description: t('settings.sidebar_group_style_section_desc') },
  { value: 'nested', label: t('settings.sidebar_group_style_nested'), description: t('settings.sidebar_group_style_nested_desc') },
])

// ── Storage ─────────────────────────────────────────────────────────────

const archiveRetentionOptions: ArchiveRetentionDays[] = [7, 30, 90]
const archiveRetentionDays = ref<ArchiveRetentionDays>(30)
const storageLoading = ref(false)
const storageInfo = ref<StorageInfoResponse | null>(null)
const storageCheckedAt = ref<Date | null>(null)
const storageUsageColors: Record<StorageUsageEntry['id'], string> = {
  sessions: 'bg-blue-500',
  media: 'bg-violet-500',
  database: 'bg-cyan-500',
  plugins: 'bg-orange-500',
  runtime: 'bg-emerald-500',
  backups: 'bg-amber-500',
  temp: 'bg-rose-500',
  logs: 'bg-slate-500',
  other: 'bg-gray-400',
}
const storageSegments = computed(() => (storageInfo.value?.usage_breakdown ?? [])
  .filter(entry => entry.size_bytes > 0)
  .map(entry => ({ ...entry, color: storageUsageColors[entry.id] })))
const cleaningCategory = ref<StorageCategoryId | null>(null)
const selectedStorageCategory = ref<StorageCategory | null>(null)
const storageConfirmRef = ref<InstanceType<typeof ConfirmModal>>()
const archivePreviewLoading = ref(false)
const archivePreviewFailed = ref(false)
let archivePreviewRequestId = 0
const storageCleanupMessage = computed(() => {
  const category = selectedStorageCategory.value
  if (!category) return ''
  const range = category.id === 'message_archives'
    ? t('settings.storage_archive_older_than', { days: archiveRetentionDays.value }) + '. '
    : ''
  return range + t('settings.storage_description_' + category.id) + ' ' + t('settings.storage_confirm_message')
})

function requestStorageCleanup(category: StorageCategory) {
  archivePreviewRequestId++
  archivePreviewLoading.value = false
  archivePreviewFailed.value = false
  archiveRetentionDays.value = category.retention_days ?? 30
  selectedStorageCategory.value = category
  storageConfirmRef.value?.open()
}

function cancelStorageCleanup() {
  archivePreviewRequestId++
}

async function refreshArchivePreview() {
  const requestId = ++archivePreviewRequestId
  archivePreviewLoading.value = true
  archivePreviewFailed.value = false
  try {
    const { data } = await getStorageInfo(archiveRetentionDays.value)
    if (requestId !== archivePreviewRequestId || disposed) return
    const category = data.categories.find(item => item.id === 'message_archives')
    if (!category) throw new Error(t('settings.storage_load_failed'))
    selectedStorageCategory.value = category
  } catch (error) {
    if (requestId !== archivePreviewRequestId || disposed) return
    archivePreviewFailed.value = true
    const detail = axios.isAxiosError(error) ? error.response?.data?.detail || error.message : String(error)
    notify(t('settings.storage_load_failed') + ': ' + detail, 'error')
  } finally {
    if (requestId === archivePreviewRequestId) archivePreviewLoading.value = false
  }
}

async function handleStorageCleanup() {
  const category = selectedStorageCategory.value
  if (!category || cleaningCategory.value !== null || archivePreviewLoading.value || archivePreviewFailed.value || category.cleanable_count === 0) return
  cleaningCategory.value = category.id
  try {
    const { data } = await cleanupStorage(category.id, category.retention_days ?? 30)
    notify(t('settings.storage_cleaned', { count: data.deleted_count }), 'success')
    if (data.failed_count) notify(t('settings.storage_partial_failure', { count: data.failed_count }), 'warning')
  } catch (error) {
    const detail = axios.isAxiosError(error) ? error.response?.data?.detail || error.message : String(error)
    notify(t('settings.storage_cleanup_failed') + ': ' + detail, 'error')
  } finally {
    await fetchStorageInfo()
    cleaningCategory.value = null
  }
}

const diskUsagePercent = computed(() => {
  if (!storageInfo.value || storageInfo.value.disk_total_bytes === 0) return 0
  return (storageInfo.value.disk_used_bytes / storageInfo.value.disk_total_bytes) * 100
})

// Compute free from total - used instead of using the API's disk_free_bytes
// (shutil.disk_usage().free). On Linux the OS-reported free can be 0 when ext4
// reserved blocks fill the remaining space, causing a mismatch with the
// used/total progress bar. Clamped to 0 to guard against negative deltas.
const diskFreeBytes = computed(() => {
  if (!storageInfo.value) return 0
  return Math.max(0, storageInfo.value.disk_total_bytes - storageInfo.value.disk_used_bytes)
})

function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return '0 B'
  const k = 1024
  const sizes = ['B', 'KB', 'MB', 'GB', 'TB']
  const i = Math.min(Math.max(0, Math.floor(Math.log(bytes) / Math.log(k))), sizes.length - 1)
  return (bytes / Math.pow(k, i)).toFixed(i > 0 ? 2 : 0) + ' ' + sizes[i]
}

function formatDate(iso: string): string {
  try {
    return new Date(iso).toLocaleString()
  } catch {
    return iso
  }
}

async function fetchStorageInfo() {
  storageLoading.value = true
  try {
    const { data } = await getStorageInfo()
    storageInfo.value = data
    storageCheckedAt.value = new Date()
  } catch (error) {
    const detail = axios.isAxiosError(error) ? error.response?.data?.detail || error.message : String(error)
    notify(t('settings.storage_load_failed') + ': ' + detail, 'error')
  } finally {
    storageLoading.value = false
  }
}

// ── Backup & Restore ────────────────────────────────────────────────────

const backupLoading = ref(false)
const backupChecking = ref(true)
const backupProgress = ref<BackupProgress | null>(null)
const backupPollRetrying = ref(false)
const backupProgressLabel = computed(() => {
  if (backupPollRetrying.value) return t('settings.backup_progress_retrying')
  if (backupProgress.value?.error === 'backup_exists') return t('settings.backup_exists')
  return backupProgress.value ? t('settings.backup_stage_' + backupProgress.value.stage) : ''
})
let backupPollTimer: ReturnType<typeof setTimeout> | undefined
const backupPollController = new AbortController()
let disposed = false
const restoreLoading = ref(false)
const backupList = ref<BackupItem[]>([])
const backupConfirmRef = ref<InstanceType<typeof ConfirmModal>>()
const listConfirmRef = ref<InstanceType<typeof ConfirmModal>>()
const restartConfirmRef = ref<InstanceType<typeof ConfirmModal>>()
const restoreDropzoneRef = ref<InstanceType<typeof FileDropzone>>()
const restoreModalVisible = ref(false)
const restoreFile = ref<File | null>(null)
const listAction = ref<{ type: 'delete' | 'restore'; filename: string }>({ type: 'delete', filename: '' })

const restarting = ref(false)


async function triggerRestart() {
  try {
    await restartAndWait()
  } catch {
    notify(t('header.restart_timeout'), 'warning', 600000)
  }
}

async function handleRestart() {
  restarting.value = true
  notify(t('header.restarting'), 'info')
  try {
    await restartAndWait()
  } catch {
    notify(t('header.restart_timeout'), 'warning', 600000)
  } finally {
    restarting.value = false
  }
}

async function fetchBackupList() {
  try {
    const { data } = await listBackups()
    backupList.value = data as unknown as BackupItem[]
  } catch {
    // silent
  }
}

function applyBackupProgress(progress: BackupProgress) {
  if (disposed) return
  backupProgress.value = progress
  backupPollRetrying.value = false
  backupLoading.value = progress.status === 'queued' || progress.status === 'running'
  if (backupLoading.value) {
    backupPollTimer = setTimeout(() => pollBackup(progress.id), 1000)
  } else if (progress.status === 'completed') {
    backupProgress.value = null
    notify(t('settings.backup_created'), 'success')
    fetchBackupList()
  } else {
    notify(t(progress.error === 'backup_exists' ? 'settings.backup_exists' : 'settings.backup_create_failed'), 'error')
  }
}

async function pollBackup(taskId: string) {
  try {
    const { data } = await getBackupProgress(taskId, backupPollController.signal)
    applyBackupProgress(data)
  } catch (error) {
    if (disposed) return
    if (axios.isAxiosError(error) && error.response?.status === 404) {
      backupLoading.value = false
      backupPollRetrying.value = false
      backupProgress.value = null
      notify(t('settings.backup_task_lost'), 'warning')
      fetchBackupList()
    } else {
      backupPollRetrying.value = true
      backupPollTimer = setTimeout(() => pollBackup(taskId), 3000)
    }
  }
}

async function resumeBackup() {
  try {
    const { data } = await getActiveBackup(backupPollController.signal)
    if (data) applyBackupProgress(data)
    else backupLoading.value = false
  } catch {
    if (!disposed) backupLoading.value = false
  } finally {
    if (!disposed) backupChecking.value = false
  }
}

async function handleCreateBackup() {
  if (backupLoading.value || backupChecking.value) return
  backupLoading.value = true
  backupProgress.value = null
  backupPollRetrying.value = false
  try {
    const { data } = await createBackup()
    applyBackupProgress(data)
  } catch {
    if (disposed) return
    backupLoading.value = false
    notify(t('settings.backup_create_failed'), 'error')
  }
}

function handleDownloadBackup(filename: string) {
  const a = document.createElement('a')
  a.href = `/api/settings/backup/download/${encodeURIComponent(filename)}`
  a.download = filename
  a.style.display = 'none'
  document.body.appendChild(a)
  a.click()
  document.body.removeChild(a)
}

async function handleDeleteBackup(filename: string) {
  try {
    await deleteBackup(filename)
    notify(t('settings.backup_deleted'), 'success')
    await fetchBackupList()
  } catch {
    notify(t('settings.backup_delete_failed'), 'error')
  }
}

async function handleRestoreFromBackup(filename: string) {
  restoreLoading.value = true
  try {
    const { data } = await restoreFromBackup(filename)
    const result = data as unknown as { success: boolean; message: string }
    if (result.success) {
      notify(t('settings.restore_success'), 'success')
      await triggerRestart()
    } else {
      notify(result.message || t('settings.restore_failed'), 'error')
    }
  } catch {
    notify(t('settings.restore_failed'), 'error')
  } finally {
    restoreLoading.value = false
  }
}

function openListConfirm(type: 'delete' | 'restore', filename: string) {
  listAction.value = { type, filename }
  listConfirmRef.value?.open()
}

async function executeListAction() {
  if (listAction.value.type === 'delete') {
    await handleDeleteBackup(listAction.value.filename)
  } else {
    await handleRestoreFromBackup(listAction.value.filename)
  }
}

async function handleRestore() {
  const file = restoreFile.value
  if (!file) return

  restoreLoading.value = true
  try {
    const { data } = await restoreBackup(file)
    const result = data as unknown as { success: boolean; message: string }
    if (result.success) {
      notify(t('settings.restore_success'), 'success')
      restoreModalVisible.value = false
      restoreFile.value = null
      restoreDropzoneRef.value?.reset()
      await triggerRestart()
    } else {
      notify(result.message || t('settings.restore_failed'), 'error')
    }
  } catch {
    notify(t('settings.restore_failed'), 'error')
  } finally {
    restoreLoading.value = false
  }
}

// ── Init ────────────────────────────────────────────────────────────────

onMounted(() => {
  customWebUITitle.value = localStorage.getItem(CUSTOM_WEBUI_TITLE_KEY) || ''
  customCSS.value = localStorage.getItem('custom_css') || ''
  customJS.value = localStorage.getItem('custom_js') || ''

  savedCustomSnapshot.value = customSnapshot.value

  apiClient.get('/version').then(({ data }) => {
    if (data?.version) projectVersion.value = data.version
  }).catch(() => {})

  loadAuthConfig()

  fetchStorageInfo()
  fetchBackupList()
  resumeBackup()
})

onUnmounted(() => {
  disposed = true
  clearTimeout(groupCopyTimer)
  clearTimeout(backupPollTimer)
  backupPollController.abort()
})

function applyCustomCSS() {
  const css = customCSS.value
  let tag = document.getElementById('custom-user-css')
  if (!tag) {
    tag = document.createElement('style')
    tag.id = 'custom-user-css'
    document.head.appendChild(tag)
  }
  tag.textContent = css
}

function applyCustomJS() {
  const js = customJS.value
  const oldTag = document.getElementById('custom-user-js')
  if (oldTag) oldTag.remove()
  if (!js) return
  const tag = document.createElement('script')
  tag.id = 'custom-user-js'
  tag.textContent = js
  document.body.appendChild(tag)
}

async function handleSave() {
  saving.value = true
  try {
    localStorage.setItem(CUSTOM_WEBUI_TITLE_KEY, customWebUITitle.value)
    localStorage.setItem('custom_css', customCSS.value)
    localStorage.setItem('custom_js', customJS.value)
    appStore.setSidebarGroupStyle(sidebarGroupStyle.value)
    appStore.setSidebarCollapsedIcons(sidebarCollapsedIcons.value)
    appStore.setSeasonalTouches(seasonal.value)
    sidebarStore.setLayout(sidebarLayout.value)
    sidebarStore.setHiddenItems(sidebarHiddenItems.value)
    applyWebUITitle(customWebUITitle.value)
    applyCustomCSS()
    applyCustomJS()
    savedCustomSnapshot.value = customSnapshot.value

    notify(t('settings.saved'), 'success')
  } catch (error) {
    console.error('Failed to save custom settings:', error)
    notify(t('settings.save_failed'), 'error')
  } finally {
    saving.value = false
  }
}
</script>
