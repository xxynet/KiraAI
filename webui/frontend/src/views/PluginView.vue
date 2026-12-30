<template>
  <div>
    <!-- Title -->
    <div class="flex items-center mb-6">
      <h3 class="text-lg font-semibold text-theme-strong">{{ $t('plugin.title') }}</h3>
    </div>

    <div v-if="!taskQueueDismissed && (pluginTasks.length || taskQueueLoadError)" class="relative mb-4 rounded-lg border border-blue-200 bg-blue-50 p-4 dark:border-blue-800 dark:bg-blue-900/20">
      <button
        type="button"
        class="absolute right-3 top-3 rounded p-1 text-theme-faint text-theme-faint-hover focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--accent-500)] disabled:opacity-50"
        :aria-label="$t('plugin.task_queue_close')"
        :title="$t('plugin.task_queue_close')"
        :disabled="clearingPluginTasks"
        @click="dismissTaskQueue"
      >
        <IconSpinner v-if="clearingPluginTasks" class="h-4 w-4 animate-spin" />
        <IconClose v-else class="h-4 w-4" />
      </button>
      <div class="flex flex-wrap items-center gap-3 pr-8 text-sm">
        <span class="font-medium text-theme-strong">{{ $t('plugin.task_queue_title') }}</span>
        <span class="text-theme-supporting" role="status">{{ $t('plugin.task_queue_summary', taskQueueSummary) }}</span>
        <button type="button" class="text-action hover:underline disabled:opacity-50" :disabled="refreshingPluginTasks" @click="refreshPluginTasks">{{ $t('common.refresh') }}</button>
        <button v-if="retryablePluginTasks.length" type="button" class="text-action hover:underline disabled:opacity-50" :disabled="enqueueingUpdates" @click="retryFailedTasks">{{ $t('plugin.update_retry_failed') }}</button>
      </div>
      <p v-if="taskQueueLoadError" class="mt-2 text-sm text-status-danger">{{ $t('plugin.task_queue_status_failed') }}</p>
      <p v-if="pluginOperationsBusy" class="mt-2 text-xs text-theme-subtle">{{ $t('plugin.task_queue_busy') }}</p>
      <details v-if="pluginTasks.length" class="mt-3" :open="pluginOperationsBusy">
        <summary class="cursor-pointer text-sm text-theme-body">{{ $t('plugin.task_queue_details') }}</summary>
        <ul class="mt-2 max-h-64 space-y-2 overflow-y-auto">
          <li v-for="task in pluginTasks" :key="task.task_id" class="rounded-md bg-white p-3 text-sm dark:bg-gray-900">
            <div class="flex items-center gap-2">
              <IconSpinner v-if="task.status === 'running'" class="h-4 w-4 shrink-0 animate-spin text-status-info" />
              <span class="min-w-0 flex-1 break-words text-theme-strong">{{ $t('plugin.task_operation_' + task.operation) }} · {{ pluginTaskName(task) }}</span>
              <span class="shrink-0 text-theme-subtle">{{ taskStageLabel(task.stage) }}</span>
              <button v-if="storeTaskItem(task)" type="button" class="shrink-0 text-action hover:underline" @click="viewStoreInstallTask(task)">{{ $t('pluginStore.install_view_progress') }}</button>
              <button v-if="task.status === 'queued' || (task.status === 'running' && task.operation === 'install' && task.stage !== 'loading')" type="button" class="shrink-0 text-status-danger hover:underline" @click="cancelQueuedTask(task)">{{ $t('plugin.cancel') }}</button>
              <button v-if="retryablePluginTasks.some(item => item.task_id === task.task_id)" type="button" class="shrink-0 text-action hover:underline disabled:opacity-50" :disabled="enqueueingUpdates" @click="retryPluginTasks([task])">{{ $t('plugin.update_retry') }}</button>
            </div>
            <p v-if="task.error" class="mt-1 break-words text-status-danger">{{ task.error }}</p>
            <p v-if="task.status === 'failed' && task.source === 'upload'" class="mt-1 text-theme-subtle">{{ $t('plugin.task_upload_retry') }}</p>
            <p v-for="(warning, index) in task.warnings" :key="index" class="mt-1 break-words text-amber-700 dark:text-amber-400">{{ warning }}</p>
          </li>
        </ul>
      </details>
    </div>

    <!-- Custom Tabs -->
    <div class="flex flex-wrap gap-x-4 mb-4 border-b border-divider">
      <button
        type="button"
        class="px-3 py-2 text-sm font-medium border-b-2 focus:outline-none transition-colors duration-150"
        :class="activeTab === 'plugins' ? 'border-[var(--color-tab-active-border)] text-[var(--color-tab-active-text)]' : 'border-transparent text-theme-subtle text-theme-subtle-hover hover:border-gray-300 dark:hover:border-gray-600'"
        @click="activeTab = 'plugins'"
      >
        {{ $t('plugin.plugins') }}
      </button>
      <button
        type="button"
        class="px-3 py-2 text-sm font-medium border-b-2 focus:outline-none transition-colors duration-150"
        :class="activeTab === 'pluginStore' ? 'border-[var(--color-tab-active-border)] text-[var(--color-tab-active-text)]' : 'border-transparent text-theme-subtle text-theme-subtle-hover hover:border-gray-300 dark:hover:border-gray-600'"
        @click="activeTab = 'pluginStore'"
      >
        {{ $t('pluginStore.title') }}
      </button>
      <button
        type="button"
        class="px-3 py-2 text-sm font-medium border-b-2 focus:outline-none transition-colors duration-150"
        :class="activeTab === 'mcp' ? 'border-[var(--color-tab-active-border)] text-[var(--color-tab-active-text)]' : 'border-transparent text-theme-subtle text-theme-subtle-hover hover:border-gray-300 dark:hover:border-gray-600'"
        @click="activeTab = 'mcp'"
      >
        {{ $t('plugin.tab_mcp') }}
      </button>
      <button
        type="button"
        class="px-3 py-2 text-sm font-medium border-b-2 focus:outline-none transition-colors duration-150"
        :class="activeTab === 'skills' ? 'border-[var(--color-tab-active-border)] text-[var(--color-tab-active-text)]' : 'border-transparent text-theme-subtle text-theme-subtle-hover hover:border-gray-300 dark:hover:border-gray-600'"
        @click="activeTab = 'skills'"
      >
        {{ $t('plugin.skills') }}
      </button>
      <button
        type="button"
        class="px-3 py-2 text-sm font-medium border-b-2 focus:outline-none transition-colors duration-150"
        :class="activeTab === 'subagents' ? 'border-[var(--color-tab-active-border)] text-[var(--color-tab-active-text)]' : 'border-transparent text-theme-subtle text-theme-subtle-hover hover:border-gray-300 dark:hover:border-gray-600'"
        @click="activeTab = 'subagents'"
      >
        {{ $t('plugin.tab_subagents') }}
      </button>
      <button
        type="button"
        class="px-3 py-2 text-sm font-medium border-b-2 focus:outline-none transition-colors duration-150"
        :class="activeTab === 'scope' ? 'border-[var(--color-tab-active-border)] text-[var(--color-tab-active-text)]' : 'border-transparent text-theme-subtle text-theme-subtle-hover hover:border-gray-300 dark:hover:border-gray-600'"
        @click="activeTab = 'scope'"
      >
        {{ $t('plugin.scope') }}
      </button>
    </div>

    <!-- Plugins Tab Content -->
    <div v-show="activeTab === 'plugins'">
      <div class="flex flex-wrap items-center gap-2 mb-4">
        <button
          type="button"
          class="inline-flex items-center px-3 py-1.5 border border-control rounded-md text-xs font-medium text-theme-body bg-white dark:bg-gray-800 hover:bg-gray-50 dark:hover:bg-gray-700 transition-colors"
          :disabled="installing"
          @click="openInstallDialog"
        >
          <span class="mr-1">+</span>
          <span>{{ $t('plugin.install_add') }}</span>
        </button>
        <button
          type="button"
          class="inline-flex shrink-0 items-center whitespace-nowrap px-3 py-1.5 border border-control rounded-md text-xs font-medium text-theme-body bg-white dark:bg-gray-800 hover:bg-gray-50 dark:hover:bg-gray-700 transition-colors"
          :disabled="refreshingPlugins"
          @click="refreshPlugins"
        >
          <IconRefresh class="w-4 h-4 mr-1" :class="{ 'animate-spin': refreshingPlugins }" />
          <span>{{ $t('common.refresh') }}</span>
        </button>
        <button
          v-if="availableUpdateItems.length"
          type="button"
          class="inline-flex items-center rounded-md border border-green-300 px-3 py-1.5 text-xs font-medium text-status-success hover:bg-green-50 disabled:opacity-50 dark:border-green-600 dark:hover:bg-green-900/30"
          :disabled="enqueueingUpdates"
          @click="openBatchUpdate"
        >
          {{ $t('plugin.update_batch', { count: availableUpdateItems.length }) }}
        </button>
        <div class="relative w-full sm:ml-auto sm:w-56">
          <UiInput
            v-model="pluginsSearchTerm"
            type="text"
            :placeholder="$t('plugin.search_placeholder')"
            :aria-label="$t('plugin.search_placeholder')"
            class="w-full rounded-lg pl-9 pr-3 py-1.5 text-sm transition-colors"
          />
          <IconSearch class="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-theme-faint" />
        </div>
      </div>

      <div v-if="pluginsError" class="flex justify-center items-center py-12">
        <div class="text-center">
          <IconPuzzle class="w-16 h-16 text-red-400 mx-auto mb-4" />
          <p class="text-red-500">{{ pluginsError }}</p>
        </div>
      </div>

      <div v-else-if="plugins.length === 0" class="flex justify-center items-center py-12">
        <div class="text-center">
          <IconPuzzle class="w-16 h-16 text-theme-faint mx-auto mb-4" />
          <p class="text-theme-subtle">{{ $t('plugin.no_plugins') }}</p>
        </div>
      </div>

      <div v-else-if="filteredPlugins.length === 0" class="flex justify-center items-center py-12">
        <div class="text-center">
          <IconSearch class="w-8 h-8 text-theme-faint mx-auto mb-2 opacity-50" />
          <p class="text-sm text-theme-faint">{{ $t('plugin.no_search_results') }}</p>
        </div>
      </div>

      <div v-else class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
        <PluginCard
          v-for="plugin in filteredPlugins"
          :key="plugin.id"
          mode="installed"
          :id="plugin.id"
          :name="localize(plugin, 'display_name', plugin.name)"
          :version="plugin.version"
          :author="plugin.author"
          :description="localize(plugin, 'description', plugin.description)"
          :repo="plugin.repo"
          :enabled="plugin.enabled"
          :builtin="plugin.builtin"
          :uninstallable="plugin.uninstallable"
          :tags="plugin.tags"
          :core-version="plugin.core_version"
          :error="plugin.error"
          :status="plugin.status"
          :icon="plugin.icon"
          :icon-dark="plugin.icon_dark"
          :reloading="reloadingPlugins.has(plugin.id)"
          :has-update="pluginUpdates.has(plugin.id)"
          :latest-version="pluginUpdates.get(plugin.id)?.latest_version ?? null"
          :updating="updatingPlugins.has(plugin.id)"
          :queued="queuedPlugins.has(plugin.id)"
          :operations-busy="pluginOperationsBusy"
          @toggle="togglePlugin(plugin)"
          @configure="openPluginConfig(plugin)"
          @uninstall="handleDeletePlugin(plugin.id)"
          @reload="handleReloadPlugin(plugin)"
          @update="handleUpdatePlugin(plugin)"
          @details="openPluginDetails(plugin)"
        />
      </div>
    </div>

    <!-- MCP Tab Content -->
    <div v-show="activeTab === 'mcp'">
      <div class="flex flex-wrap items-center gap-2 mb-4">
        <button
          type="button"
          class="inline-flex items-center px-3 py-1.5 border border-control rounded-md text-xs font-medium text-theme-body bg-white dark:bg-gray-800 hover:bg-gray-50 dark:hover:bg-gray-700 transition-colors"
          @click="openMcpCreate"
        >
          <span class="mr-1">+</span>
          <span>{{ $t('plugin.mcp_add') }}</span>
        </button>
        <UiSearchInput
          v-model="mcpQuery"
          compact
          class="w-full sm:ml-auto sm:w-56"
          :placeholder="$t('plugin.mcp_search')"
        />
      </div>

      <PluginDetailState v-if="mcpServersError" :icon="IconWarning" role="alert" class="py-12">
        <p class="text-status-danger">{{ mcpServersError }}</p>
      </PluginDetailState>

      <div v-else-if="mcpServers.length === 0" class="flex justify-center items-center py-12">
        <div class="text-center">
          <IconServer class="w-16 h-16 text-theme-faint mx-auto mb-4" />
          <p class="text-theme-subtle">{{ $t('plugin.no_mcp_servers') }}</p>
        </div>
      </div>

      <PluginDetailState v-else-if="!filteredMcpServers.length" :icon="IconSearch" role="status" class="py-12">
        {{ $t('plugin.mcp_no_matches') }}
      </PluginDetailState>

      <div v-else class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
        <div
          v-for="server in filteredMcpServers"
          :key="server.id"
          class="glass-card rounded-lg shadow p-4 flex flex-col cursor-pointer transition-shadow"
          @click="openMcpTools(server)"
        >
          <div class="flex items-start justify-between mb-3">
            <div>
              <div class="text-base font-semibold text-theme-high">{{ server.name || server.id }}</div>
              <div
                v-if="server.type"
                class="mt-1 inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium bg-blue-50 text-blue-700 dark:bg-blue-900/40 dark:text-blue-300"
              >
                {{ server.type }}
              </div>
            </div>
            <ToggleSwitch
              class="ml-2"
              :model-value="server.enabled"
              :aria-label="server.name"
              @click.stop="toggleMcp(server)"
            />
          </div>
          <p v-if="server.description" class="text-sm text-theme-supporting line-clamp-3 mb-3">
            {{ server.description }}
          </p>
          <div class="mt-2 text-xs text-theme-subtle">
            {{ $t('plugin.mcp_tools_label') }}: {{ server.tools_count }}
          </div>
          <div class="mt-4 flex items-center justify-end space-x-3 mt-auto">
            <button
              type="button"
              class="px-3 py-1.5 text-xs font-medium rounded-md border border-control text-theme-body hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors"
              @click.stop="openMcpEdit(server)"
            >
              {{ $t('plugin.mcp_edit') }}
            </button>
            <button
              type="button"
              class="px-3 py-1.5 text-xs font-medium rounded-md border border-red-300 text-status-danger hover:bg-red-50 dark:border-red-600 dark:hover:bg-red-900/30 transition-colors"
              @click.stop="handleDeleteMcp(server.id)"
            >
              {{ $t('plugin.mcp_delete') }}
            </button>
          </div>
        </div>
      </div>
    </div>

    <!-- Skills Tab Content -->
    <div v-show="activeTab === 'skills'">
      <div class="flex flex-wrap items-center gap-2 mb-4">
        <button
          type="button"
          class="inline-flex items-center px-3 py-1.5 border border-control rounded-md text-xs font-medium text-theme-body bg-white dark:bg-gray-800 hover:bg-gray-50 dark:hover:bg-gray-700 transition-colors mr-2"
          @click="openSkillsUploadDialog"
        >
          <IconUpload class="w-4 h-4 mr-1" />
          <span>{{ $t('plugin.skills_upload') }}</span>
        </button>
        <button
          type="button"
          class="inline-flex shrink-0 items-center whitespace-nowrap px-3 py-1.5 border border-control rounded-md text-xs font-medium text-theme-body bg-white dark:bg-gray-800 hover:bg-gray-50 dark:hover:bg-gray-700 transition-colors"
          @click="refreshSkillList"
        >
          <IconRefresh class="w-4 h-4 mr-1" />
          <span>{{ $t('common.refresh') }}</span>
        </button>
        <UiSearchInput
          v-model="skillsQuery"
          compact
          class="w-full sm:ml-auto sm:w-56"
          :placeholder="$t('plugin.skills_search')"
        />
      </div>

      <div v-if="skillsError" class="flex justify-center items-center py-12">
        <div class="text-center">
          <IconLightbulb class="w-16 h-16 text-red-400 mx-auto mb-4" />
          <p class="text-red-500">{{ skillsError }}</p>
        </div>
      </div>

      <div v-else-if="skills.length === 0" class="flex justify-center items-center py-12">
        <div class="text-center">
          <IconLightbulb class="w-16 h-16 text-theme-faint mx-auto mb-4" />
          <p class="text-theme-subtle">{{ $t('plugin.no_skills') }}</p>
        </div>
      </div>

      <PluginDetailState v-else-if="!filteredSkills.length" :icon="IconSearch" role="status" class="py-12">
        {{ $t('plugin.skills_no_matches') }}
      </PluginDetailState>

      <div v-else class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
        <div
          v-for="skill in filteredSkills"
          :key="skill.id"
          class="glass-card rounded-lg shadow p-4 flex flex-col cursor-pointer focus:outline-none"
          role="button"
          tabindex="0"
          :aria-label="$t('plugin.skills_preview_label', { name: skill.name })"
          @click="openSkillDetails(skill)"
          @keydown.enter.self.prevent="openSkillDetails(skill)"
          @keydown.space.self.prevent="openSkillDetails(skill)"
        >
          <div class="flex items-start justify-between mb-3">
            <div class="min-w-0 flex flex-col">
              <div class="text-base font-semibold text-theme-high break-words">{{ skill.name || skill.id }}</div>
              <CardTag v-if="skill.plugin_id" class="self-start mt-1" :label="$t('plugin.from_plugin', { plugin: skill.plugin_id })" />
            </div>
            <ToggleSwitch
              class="ml-2"
              :model-value="skill.enabled"
              :aria-label="skill.name || skill.id"
              @click.stop="toggleSkillItem(skill)"
            />
          </div>
          <p v-if="skill.description" class="text-sm text-theme-supporting line-clamp-3 mb-3">
            {{ skill.description }}
          </p>
          <div class="mt-auto">
            <div class="text-xs font-mono text-theme-faint break-all mb-3">{{ skill.path }}</div>
            <div class="flex items-center justify-between gap-3">
              <div class="text-xs text-theme-faint">{{ formatBytes(skill.size_bytes) }}</div>
              <div class="flex items-center justify-end space-x-3">
              <button
                type="button"
                class="px-3 py-1.5 text-xs font-medium rounded-md border border-control text-theme-body hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors"
                :title="$t('plugin.skills_export')"
                @click.stop="handleExportSkill(skill)"
              >
                <IconDownload class="w-3.5 h-3.5 inline-block mr-1" />{{ $t('plugin.skills_export') }}
              </button>
              <button
                v-if="!skill.plugin_id"
                type="button"
                class="px-3 py-1.5 text-xs font-medium rounded-md border border-red-300 text-status-danger hover:bg-red-50 dark:border-red-600 dark:hover:bg-red-900/30 transition-colors"
                :title="$t('plugin.skills_delete')"
                @click.stop="handleDeleteSkill(skill)"
              >
                <IconTrash class="w-3.5 h-3.5 inline-block mr-1" />{{ $t('plugin.skills_delete') }}
              </button>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>

    <SubagentsPanel v-if="activeTab === 'subagents'" />

    <!-- Scope Tab Content -->
    <div v-show="activeTab === 'scope'">
      <!-- Loading -->
      <div v-if="scopeLoading" class="flex justify-center items-center py-12">
        <IconSpinner class="w-8 h-8 text-[var(--accent-500)] animate-spin" />
      </div>

      <!-- Error -->
      <PluginDetailState v-else-if="scopeError" :icon="IconWarning" role="alert" class="py-12">
        <p class="text-status-danger">{{ scopeError }}</p>
      </PluginDetailState>

      <div v-else-if="hasScopeResources" class="space-y-4">
        <div class="sticky top-0 z-10 flex items-center gap-3 rounded-xl border border-divider bg-[var(--color-surface)] p-3">
          <UiSearchInput v-model="scopeQuery" class="flex-1 text-sm sm:max-w-sm" :placeholder="$t('plugin.scope_search')" />
          <UiButton class="ml-auto inline-flex shrink-0 items-center gap-2 text-sm font-medium" :disabled="savingScope" @click="saveScope">
            <IconSpinner v-if="savingScope" class="h-4 w-4 animate-spin" aria-hidden="true" />
            {{ $t('plugin.scope_save_all') }}
          </UiButton>
        </div>
        <p class="flex items-start gap-2 text-sm text-theme-subtle">
          <IconInfo class="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
          {{ $t('plugin.scope_help') }}
        </p>
        <p v-if="!visibleScopeGroups.length" role="status" class="py-10 text-center text-sm text-theme-subtle">
          {{ $t('plugin.scope_no_matches') }}
        </p>
        <section v-for="group in visibleScopeGroups" :key="group.type" class="glass-card rounded-xl">
          <h4 class="flex items-center gap-2 rounded-t-xl border-b border-divider bg-action-subtle px-4 py-3 text-sm font-semibold text-theme-strong">
            <component :is="group.icon" class="h-4 w-4 text-action" aria-hidden="true" />
            {{ $t(group.label) }}
            <span class="rounded-full border border-control px-2 py-0.5 text-xs font-medium tabular-nums text-theme-supporting">
              {{ group.resources.length }}
            </span>
          </h4>
          <div v-for="resource in group.resources" :key="resource.id" class="border-b border-divider-soft px-4 py-3 last:border-0">
            <div class="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between sm:gap-4">
              <span class="min-w-0 break-all text-sm font-medium text-theme-strong">{{ resource.name }}</span>
              <div
                role="group"
                :aria-label="resource.name"
                class="grid shrink-0 grid-cols-3 gap-1 rounded-lg border border-control bg-gray-50 p-0.5 dark:bg-gray-900"
              >
                <button
                  v-for="option in scopeModes"
                  :key="option.mode"
                  type="button"
                  :aria-pressed="resource.mode === option.mode"
                  :disabled="savingScope"
                  class="inline-flex items-center justify-center gap-1 rounded-md border px-1.5 py-1.5 text-xs font-medium transition-colors focus-visible:outline-offset-2 disabled:cursor-not-allowed disabled:opacity-60 sm:px-3"
                  :class="resource.mode === option.mode ? option.selected : 'border-transparent text-theme-subtle hover:bg-gray-200 dark:hover:bg-gray-700'"
                  @click="onScopeModeChange(resource, option.mode)"
                >
                  <IconCheck v-if="resource.mode === option.mode" class="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  {{ $t(option.label) }}
                </button>
              </div>
            </div>
            <div v-if="resource.mode !== 'global'" class="mt-3 rounded-lg border border-divider-soft bg-gray-50 p-3 dark:bg-gray-900/50">
              <div class="flex flex-wrap items-center justify-between gap-2 text-xs">
                <p class="text-theme-supporting">
                  {{ $t(resource.mode === 'allow' ? 'plugin.scope_mode_allow_hint' : 'plugin.scope_mode_deny_hint') }}
                </p>
                <span class="font-medium" :class="resource.mode === 'allow' ? 'text-blue-700 dark:text-blue-300' : 'text-red-700 dark:text-red-300'">
                  {{ $t('plugin.scope_selected', { count: resource.sessions.size }) }}
                </span>
              </div>
              <div v-if="scopeSessions.length" class="mt-2 grid max-h-60 grid-cols-1 gap-x-5 overflow-y-auto sm:grid-cols-2">
                <div v-for="session in scopeSessions" :key="session.id" class="flex items-center justify-between gap-3 px-1 py-2">
                  <div class="min-w-0">
                    <p class="break-all text-sm text-theme-body">{{ session.title || session.id }}</p>
                    <p v-if="session.title" class="break-all text-xs text-theme-subtle">{{ session.id }}</p>
                  </div>
                  <ToggleSwitch
                    :model-value="resource.sessions.has(session.id)"
                    :color="resource.mode === 'allow' ? 'blue' : 'red'"
                    :disabled="savingScope"
                    size="sm"
                    :aria-label="session.title ? `${session.title} | ${session.id}` : session.id"
                    @update:model-value="onScopeSessionToggle(resource, session.id)"
                  />
                </div>
              </div>
              <p v-else class="mt-2 text-xs text-theme-subtle">{{ $t('plugin.scope_no_sessions') }}</p>
            </div>
          </div>
        </section>
      </div>
      <PluginDetailState v-else :icon="IconBox" class="py-12">{{ $t('plugin.scope_empty') }}</PluginDetailState>
    </div>

    <!-- Plugin Store Tab Content -->
    <div v-show="activeTab === 'pluginStore'">
      <!-- Plugin Sources Button -->
      <div class="flex flex-wrap items-center gap-2 mb-4">
        <button
          type="button"
          class="inline-flex shrink-0 items-center whitespace-nowrap px-3 py-1.5 border border-control rounded-md text-xs font-medium text-theme-body bg-white dark:bg-gray-800 hover:bg-gray-50 dark:hover:bg-gray-700 transition-colors"
          @click="openSourceManage"
        >
          <IconCog class="w-4 h-4 mr-1" />
          <span>{{ $t('pluginStore.sources') }}</span>
        </button>
        <button
          v-if="currentStoreSource"
          type="button"
          class="inline-flex shrink-0 items-center whitespace-nowrap px-3 py-1.5 border border-control rounded-md text-xs font-medium text-theme-body bg-white dark:bg-gray-800 hover:bg-gray-50 dark:hover:bg-gray-700 transition-colors"
          :disabled="storeLoading"
          @click="() => fetchStorePlugins(true)"
        >
          <IconRefresh class="w-4 h-4 mr-1" :class="{ 'animate-spin': storeLoading }" />
          <span>{{ $t('common.refresh') }}</span>
        </button>
        <GitHubAccountButton />
        <div v-if="currentStoreSource && !storeLoading && storePlugins.length > 0" class="flex w-full flex-col gap-3 sm:w-auto sm:flex-row sm:flex-wrap sm:items-center sm:justify-end">
          <label class="flex w-full items-center justify-between gap-2 text-sm text-theme-supporting sm:w-auto sm:justify-start">
            <span>{{ $t('pluginStore.category') }}</span>
            <div class="w-32 shrink-0 plugin-store-select">
              <CustomSelect v-model="storeCategory" :options="storeCategoryOptions" />
            </div>
          </label>
          <label class="flex w-full items-center justify-between gap-2 text-sm text-theme-supporting sm:w-auto sm:justify-start">
            <span>{{ $t('pluginStore.sort') }}</span>
            <div class="w-32 shrink-0 plugin-store-select">
              <CustomSelect v-model="storeSort" :options="storeSortOptions" />
            </div>
          </label>
          <div class="relative w-full sm:w-56">
            <UiInput
              v-model="storeSearchTerm"
              type="text"
              :placeholder="$t('plugin.search_placeholder')"
              :aria-label="$t('plugin.search_placeholder')"
              class="w-full rounded-lg pl-9 pr-3 py-1.5 text-sm transition-colors"
            />
            <IconSearch class="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-theme-faint" />
          </div>
        </div>
      </div>

      <!-- Plugin Store Error -->
      <div v-if="storeError" class="flex justify-center items-center py-12">
        <div class="text-center">
          <IconInfo class="w-16 h-16 text-red-400 mx-auto mb-4" />
          <p class="text-red-500">{{ storeError }}</p>
          <button
            type="button"
            class="mt-3 px-4 py-2 border border-control rounded-md text-sm text-theme-body hover:bg-gray-50 dark:hover:bg-gray-700 transition-colors"
            @click="() => fetchStorePlugins()"
          >
            {{ $t('common.refresh') }}
          </button>
        </div>
      </div>

      <!-- No Source Configured -->
      <div v-else-if="!currentStoreSource" class="flex justify-center items-center py-12">
        <div class="text-center">
          <IconPackage class="w-16 h-16 text-theme-faint mx-auto mb-4" />
          <p class="text-theme-subtle mb-3">{{ $t('pluginStore.no_sources') }}</p>
          <button
            type="button"
            class="px-4 py-2 bg-[var(--color-button-primary-bg)] dark:bg-[var(--color-button-primary-hover-bg)] text-[var(--color-button-primary-text)] rounded-lg hover:bg-[var(--color-button-primary-hover-bg)] dark:hover:bg-[var(--color-button-primary-bg)] transition-colors"
            @click="openSourceManage"
          >
            {{ $t('pluginStore.add_source') }}
          </button>
        </div>
      </div>

      <!-- Loading -->
      <div v-else-if="storeLoading" class="flex justify-center items-center py-12">
        <IconSpinner class="animate-spin h-8 w-8 text-action" />
      </div>

      <!-- No Plugins Available -->
      <div v-else-if="storePlugins.length === 0" class="flex justify-center items-center py-12">
        <div class="text-center">
          <IconBox class="w-16 h-16 text-theme-faint mx-auto mb-4" />
          <p class="text-theme-subtle">{{ $t('pluginStore.no_plugins') }}</p>
        </div>
      </div>

      <!-- No Search Results -->
      <div v-else-if="filteredStorePlugins.length === 0" class="flex justify-center items-center py-12">
        <div class="text-center">
          <IconSearch class="w-8 h-8 text-theme-faint mx-auto mb-2 opacity-50" />
          <p class="text-sm text-theme-faint">{{ $t('plugin.no_search_results') }}</p>
        </div>
      </div>

      <!-- Plugin Cards Grid -->
      <div v-else class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
        <PluginCard
          v-for="item in paginatedStorePlugins"
          :key="item.id"
          mode="store"
          :id="item.id"
          :name="localize(item, 'display_name', item.name)"
          :version="item.version"
          :author="item.author"
          :description="localize(item, 'description', item.description)"
          :repo="item.repo"
          :icon="item.icon"
          :icon-dark="item.icon_dark"
          :tags="item.tags"
          :core-version="item.core_version"
          :installed="item.installed"
          :installing="pendingStoreInstall(item)"
          :has-update="item.installed && pluginUpdates.has(item.id)"
          :latest-version="pluginUpdates.get(item.id)?.latest_version ?? null"
          :updating="updatingPlugins.has(item.id)"
          :queued="queuedPlugins.has(item.id)"
          :operations-busy="pluginOperationsBusy"
          @install="handleStoreInstall(item)"
          @update="handleStoreUpdate(item)"
          @details="openPluginDetails(item)"
          @comments="openPluginDetails(item, 'comments')"
        />
      </div>

      <nav v-if="filteredStorePlugins.length > STORE_PAGE_SIZE" :aria-label="$t('pluginStore.pagination_label')" class="mt-6 flex flex-wrap items-center justify-center gap-2">
        <button
          type="button"
          class="px-3 py-1.5 text-sm font-medium rounded-md border border-control text-theme-body hover:bg-gray-50 disabled:cursor-not-allowed disabled:opacity-50 dark:hover:bg-gray-800"
          :disabled="storePage === 1"
          @click="storePage--"
        >
          {{ $t('pluginStore.pagination_previous') }}
        </button>
        <template v-for="page in storePageNumbers" :key="page">
          <button
            v-if="typeof page === 'number'"
            type="button"
            class="min-w-8 px-2 py-1.5 text-sm font-medium rounded-md border transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--accent-500)]"
            :class="page === storePage
              ? 'border-[var(--color-button-primary-bg)] bg-[var(--color-button-primary-bg)] text-[var(--color-button-primary-text)] dark:border-[var(--color-button-primary-bright-bg)] dark:bg-[var(--color-button-primary-bright-bg)]'
              : 'border-control text-theme-body hover:bg-gray-50 dark:hover:bg-gray-800'"
            :aria-label="$t('pluginStore.pagination_page', { page })"
            :aria-current="page === storePage ? 'page' : undefined"
            @click="storePage = page"
          >
            {{ page }}
          </button>
          <span v-else class="px-1 text-sm text-theme-subtle" aria-hidden="true">…</span>
        </template>
        <button
          type="button"
          class="px-3 py-1.5 text-sm font-medium rounded-md border border-control text-theme-body hover:bg-gray-50 disabled:cursor-not-allowed disabled:opacity-50 dark:hover:bg-gray-800"
          :disabled="storePage === storeTotalPages"
          @click="storePage++"
        >
          {{ $t('pluginStore.pagination_next') }}
        </button>
      </nav>

      <!-- Plugin Sources Management Modal -->
      <Modal v-model="sourceManageVisible" content-class="max-w-lg" :title="$t('pluginStore.source_manage')">
        <div class="space-y-4 overflow-y-auto px-4 py-5 text-sm sm:px-6">
          <ul v-if="pluginSources.length" class="space-y-2">
            <li
              v-for="(src, index) in pluginSources"
              :key="src.id"
              class="flex items-start gap-3 rounded-xl border p-3"
              :class="isCurrentSource(src) ? 'border-[var(--accent-300)] bg-action-subtle dark:border-[var(--accent-700)]' : 'border-divider'"
            >
              <span
                class="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg"
                :class="isCurrentSource(src) ? 'bg-action-soft text-action' : 'bg-gray-100 text-theme-subtle dark:bg-gray-800'"
              >
                <IconServer class="h-5 w-5" aria-hidden="true" />
              </span>
              <div class="min-w-0 flex-1">
                <div class="flex flex-wrap items-center gap-x-2 gap-y-1">
                  <span class="break-all font-semibold text-theme-strong">{{ src.name }}</span>
                  <span v-if="isCurrentSource(src)" class="inline-flex items-center gap-1 rounded-full border border-green-300 bg-status-success-soft px-2 py-0.5 text-xs font-medium text-green-800 dark:border-green-700 dark:text-green-300">
                    <IconCheck class="h-3 w-3" aria-hidden="true" />
                    {{ $t('pluginStore.current_source') }}
                  </span>
                  <button
                    v-else
                    type="button"
                    class="rounded-md bg-action-soft px-2 py-1 text-xs font-medium text-action hover:underline focus-visible:outline-offset-2"
                    :aria-label="$t('pluginStore.switch_source', { name: src.name })"
                    @click="switchToSource(src)"
                  >
                    {{ $t('pluginStore.switch_action') }}
                  </button>
                </div>
                <p class="mt-1 break-all text-xs leading-5 text-theme-subtle">{{ src.url }}</p>
              </div>
              <button
                type="button"
                class="flex h-8 w-8 shrink-0 self-center items-center justify-center rounded-lg text-theme-subtle transition-colors hover:bg-red-50 hover:text-status-danger focus-visible:outline-offset-2 dark:hover:bg-red-900/30"
                :title="$t('pluginStore.remove_source', { name: src.name })"
                :aria-label="$t('pluginStore.remove_source', { name: src.name })"
                @click="removeSource(index)"
              >
                <IconTrash class="h-4 w-4" aria-hidden="true" />
              </button>
            </li>
          </ul>
          <p v-else class="text-center text-theme-subtle">{{ $t('pluginStore.no_sources') }}</p>

          <button
            v-if="!showSourceForm"
            ref="addSourceButton"
            type="button"
            class="flex w-full items-center justify-center gap-2 rounded-lg border border-dashed border-control py-3 font-medium text-action transition-colors hover:bg-action-subtle focus-visible:outline-offset-2"
            @click="toggleSourceForm(true)"
          >
            <IconPlus class="h-4 w-4" aria-hidden="true" />
            {{ $t('pluginStore.add_source') }}
          </button>
          <form v-else class="space-y-3 border-t border-divider pt-4" @submit.prevent="addNewSource">
            <h4 class="font-semibold text-theme-strong">{{ $t('pluginStore.add_source') }}</h4>
            <label class="block space-y-1 text-theme-body">
              <span>{{ $t('pluginStore.source_name') }}</span>
              <UiInput
                ref="sourceNameInput"
                v-model="newSourceName"
                :disabled="addingSource"
                :placeholder="$t('pluginStore.source_name_placeholder')"
                class="w-full rounded-lg px-3 py-2 transition-colors"
              />
            </label>
            <label class="block space-y-1 text-theme-body">
              <span>{{ $t('pluginStore.source_url') }}</span>
              <UiInput
                v-model="newSourceUrl"
                inputmode="url"
                :spellcheck="false"
                :disabled="addingSource"
                :placeholder="$t('pluginStore.source_url_placeholder')"
                class="w-full rounded-lg px-3 py-2 transition-colors"
              />
            </label>
            <div class="flex justify-end gap-3 pt-1">
              <UiButton variant="secondary" :disabled="addingSource" @click="toggleSourceForm(false)">
                {{ $t('pluginStore.cancel') }}
              </UiButton>
              <UiButton type="submit" :disabled="addingSource || !newSourceName.trim() || !newSourceUrl.trim()">
                {{ $t('pluginStore.add_source') }}
              </UiButton>
            </div>
          </form>
        </div>
      </Modal>
    </div>

    <Modal
      v-model="storeInstallVisible"
      content-class="max-w-lg"
      :title="$t('pluginStore.install_details_title')"
      footer-class="flex justify-end gap-3 border-t border-divider px-6 py-4"
    >
      <div v-if="storeInstallTarget" class="px-6 py-5 space-y-4 overflow-y-auto">
          <div class="flex min-w-0 items-start gap-3">
            <div v-if="storeInstallIcon" class="flex h-12 w-12 shrink-0 items-center justify-center overflow-hidden rounded-[10px]">
              <img :src="storeInstallIcon" :alt="''" class="h-full w-full object-contain" />
            </div>
            <div class="min-w-0">
              <p class="truncate text-base font-semibold text-theme-high">{{ storePluginName(storeInstallTarget) }}</p>
              <p v-if="storeInstallTarget.version || storeInstallTarget.author" class="mt-1 text-xs text-theme-subtle">v{{ storeInstallTarget.version }}<span v-if="storeInstallTarget.version && storeInstallTarget.author"> · </span>{{ storeInstallTarget.author }}</p>
            </div>
          </div>
          <p v-if="storeInstallTarget.description" class="whitespace-pre-wrap text-sm leading-6 text-theme-supporting">{{ localize(storeInstallTarget, 'description', storeInstallTarget.description) }}</p>
          <div v-if="storeInstallTarget.tags?.length" class="flex flex-wrap gap-1.5">
            <span v-for="tag in storeInstallTarget.tags" :key="tag" class="inline-block rounded-full bg-action-soft px-2 py-0.5 text-xs font-medium text-action">{{ tag }}</span>
          </div>
          <dl class="grid grid-cols-1 gap-3 text-sm sm:grid-cols-2">
            <div><dt class="text-theme-subtle">{{ $t('plugin.plugin_id') }}</dt><dd class="mt-1 font-mono break-all text-theme-high">{{ storeInstallTarget.id }}</dd></div>
            <div v-if="storeInstallRepo" class="sm:col-span-2"><dt class="text-theme-subtle">{{ $t('plugin.repo_url') }}</dt><dd class="mt-1 break-all"><a :href="storeInstallRepo" target="_blank" rel="noopener noreferrer" class="text-action hover:text-[var(--accent-700)] dark:hover:text-action hover:underline">{{ storeInstallRepo }}</a></dd></div>
          </dl>
          <div v-if="storeInstallTask" class="rounded-md border border-divider p-3 text-sm">
            <div class="flex items-center gap-2 text-theme-body"><IconSpinner v-if="storeInstallTask.status === 'running'" class="h-4 w-4 animate-spin text-status-info" /><span>{{ storeInstallStageLabel }}</span></div>
            <p v-if="storeInstallTask.error" class="mt-2 break-words text-status-danger">{{ storeInstallTask.error }}</p>
          </div>
      </div>
      <template #footer>
        <template v-if="storeInstallPending">
          <button type="button" class="px-4 py-2 border border-red-300 text-status-danger rounded-lg hover:bg-red-50 dark:border-red-700 dark:hover:bg-red-900/30 transition-colors disabled:opacity-50" :disabled="storeInstallTask?.stage === 'loading'" @click="cancelStoreInstall">{{ $t('pluginStore.install_cancel') }}</button>
          <button type="button" class="px-4 py-2 bg-[var(--color-button-primary-bg)] dark:bg-[var(--color-button-primary-hover-bg)] text-[var(--color-button-primary-text)] rounded-lg hover:bg-[var(--color-button-primary-hover-bg)] dark:hover:bg-[var(--color-button-primary-bg)] transition-colors" @click="storeInstallVisible = false">{{ $t('pluginStore.install_silent') }}</button>
        </template>
        <button v-else-if="storeInstallTask" type="button" class="px-4 py-2 bg-[var(--color-button-primary-bg)] dark:bg-[var(--color-button-primary-hover-bg)] text-[var(--color-button-primary-text)] rounded-lg hover:bg-[var(--color-button-primary-hover-bg)] dark:hover:bg-[var(--color-button-primary-bg)] transition-colors" @click="storeInstallVisible = false">{{ $t('plugin.close') }}</button>
        <template v-else>
          <button type="button" class="px-4 py-2 border border-control rounded-lg text-theme-body hover:bg-gray-50 dark:hover:bg-gray-700 transition-colors" @click="storeInstallVisible = false">{{ $t('plugin.cancel') }}</button>
          <button type="button" class="px-4 py-2 bg-[var(--color-button-primary-bg)] dark:bg-[var(--color-button-primary-hover-bg)] text-[var(--color-button-primary-text)] rounded-lg hover:bg-[var(--color-button-primary-hover-bg)] dark:hover:bg-[var(--color-button-primary-bg)] transition-colors" :disabled="installing" @click="startStoreInstall(storeInstallTarget)">{{ $t('pluginStore.install') }}</button>
        </template>
      </template>
    </Modal>

    <!-- Install Plugin Dialog -->
    <Modal v-model="installDialogVisible" content-class="max-w-md" :title="$t('plugin.install_add')">
      <template #subheader>
        <div class="flex border-b border-divider px-6">
          <button
            type="button"
            class="px-4 py-3 text-sm font-medium border-b-2 focus:outline-none transition-colors duration-150"
            :class="installTab === 'github' ? 'border-[var(--color-tab-active-border)] text-[var(--color-tab-active-text)]' : 'border-transparent text-theme-subtle text-theme-subtle-hover hover:border-gray-300 dark:hover:border-gray-600'"
            @click="installTab = 'github'"
          >
            GitHub
          </button>
          <button
            type="button"
            class="px-4 py-3 text-sm font-medium border-b-2 focus:outline-none transition-colors duration-150"
            :class="installTab === 'upload' ? 'border-[var(--color-tab-active-border)] text-[var(--color-tab-active-text)]' : 'border-transparent text-theme-subtle text-theme-subtle-hover hover:border-gray-300 dark:hover:border-gray-600'"
            @click="installTab = 'upload'"
          >
            {{ $t('plugin.upload_zip') }}
          </button>
        </div>
      </template>
      <div class="px-6 py-5 flex-1 overflow-y-auto">
        <div v-show="installTab === 'github'">
          <div class="mb-4">
            <label class="block text-sm font-medium text-theme-body mb-2">{{ $t('plugin.repo_url') }}</label>
            <UiInput
              v-model="installForm.repo_url"
              type="text"
              placeholder="https://github.com/owner/repo"
              class="w-full rounded-lg px-3 py-2 transition-colors"
            />
          </div>
        </div>
        <div v-show="installTab === 'upload'">
          <label class="block text-sm font-medium text-theme-body mb-2">{{ $t('plugin.install_upload_label') }}</label>
          <FileDropzone
            ref="installDropzoneRef"
            v-model="uploadFile"
            accept=".zip"
            :title-fallback="$t('plugin.upload_hint')"
            :reselect-fallback="$t('plugin.upload_hint')"
          />
        </div>
      </div>
      <template #footer>
        <UiButton variant="secondary" @click="installDialogVisible = false">{{ $t('plugin.cancel') }}</UiButton>
        <UiButton :disabled="installing" @click="handleInstall">{{ $t('plugin.install') }}</UiButton>
      </template>
    </Modal>

    <!-- Update Plugin Dialog -->
    <Modal v-model="updateDialogVisible" content-class="max-w-md" :title="$t('plugin.update')" footer-class="flex justify-end px-6 py-4 border-t border-divider">
      <div class="px-6 py-5 flex-1 overflow-y-auto">
        <p class="text-sm text-theme-supporting mb-4">
          {{ selectedUpdateItems.length === 1 ? $t('plugin.update_confirm', { name: updateItemName(selectedUpdateItems[0]!) }) : $t('plugin.update_batch_confirm', { count: selectedUpdateItems.length }) }}
        </p>
        <ul class="max-h-40 space-y-2 overflow-y-auto text-sm text-theme-body">
          <li v-for="item in updateTargetItems" :key="item.plugin_id">
            <label class="flex cursor-pointer items-start gap-2">
              <input
                v-model="selectedUpdatePluginIds"
                type="checkbox"
                :value="item.plugin_id"
                :disabled="enqueueingUpdates"
                class="ui-checkbox mt-0.5"
              />
              <span class="min-w-0 break-words">{{ updateItemName(item) }}</span>
            </label>
          </li>
        </ul>
      </div>
      <template #footer>
        <UiButton variant="secondary" @click="updateDialogVisible = false">{{ $t('plugin.cancel') }}</UiButton>
        <UiButton variant="success" class="ml-2" :disabled="enqueueingUpdates || !selectedUpdateItems.length" @click="submitUpdates(selectedUpdateItems)">{{ $t('plugin.update') }}</UiButton>
      </template>
    </Modal>

    <!-- Plugin Details Dialog -->
    <Modal v-model="pluginDetailsVisible" content-class="max-w-4xl">
      <div v-if="selectedPlugin" class="modal-card rounded-lg shadow-xl w-full h-[90dvh] flex flex-col overflow-hidden">
        <div class="flex items-center justify-between px-6 py-4 border-b border-divider">
          <h3 class="text-lg font-semibold text-theme-strong">{{ $t('plugin.details_title') }}</h3>
          <button type="button" class="flex-shrink-0 text-theme-faint text-theme-faint-hover" :aria-label="$t('plugin.close')" @click="pluginDetailsVisible = false">
            <IconClose class="w-6 h-6" />
          </button>
        </div>
        <div class="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto px-6 pt-5 [overflow-wrap:anywhere] [&>*]:shrink-0">
          <div class="flex items-center gap-3">
            <div class="flex h-14 w-14 shrink-0 items-center justify-center overflow-hidden rounded-xl">
              <img v-if="pluginDetailsIcon && !pluginIconFailed" :src="pluginDetailsIcon" alt="" class="h-full w-full object-contain" @error="pluginIconFailed = true" />
              <div v-else class="flex h-full w-full items-center justify-center bg-blue-50 text-status-info dark:bg-blue-900/30">
                <IconPuzzle class="h-7 w-7" aria-hidden="true" />
              </div>
            </div>
            <div class="min-w-0 flex-1">
              <h4 class="text-xl font-semibold text-theme-strong">
                {{ localize(selectedPlugin, 'display_name', selectedPlugin.name || selectedPlugin.id) }}
              </h4>
              <div v-if="selectedPlugin.version || selectedPlugin.author" class="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-theme-subtle">
                <span v-if="selectedPlugin.version">v{{ selectedPlugin.version }}</span>
                <span v-if="selectedPlugin.author"><span class="sr-only">{{ $t('plugin.author') }}</span>{{ selectedPlugin.author }}</span>
              </div>
            </div>
            <UiButton
              v-if="detailsStoreItem?.installed && selectedInstalledPlugin?.repo && pluginUpdates.has(detailsStoreItem.id)"
              class="inline-flex shrink-0 items-center gap-1.5 text-sm font-medium"
              variant="success"
              :disabled="enqueueingUpdates || updatingPlugins.has(detailsStoreItem.id)"
              @click="handleStoreUpdate(detailsStoreItem, false)"
            >
              <template v-if="updatingPlugins.has(detailsStoreItem.id)">
                <IconSpinner class="h-4 w-4 animate-spin" aria-hidden="true" />
                {{ queuedPlugins.has(detailsStoreItem.id) ? $t('plugin.update_stage_queued') : $t('plugin.updating') }}
              </template>
              <template v-else>{{ $t('plugin.update') }}</template>
            </UiButton>
            <UiButton
              v-else-if="detailsStoreItem && pluginDetailsRepo"
              class="inline-flex shrink-0 items-center gap-1.5 text-sm font-medium"
              :variant="detailsStoreItem.installed ? 'secondary' : 'primary'"
              :disabled="detailsStoreItem.installed || installing || detailsInstalling"
              @click="startStoreInstall(detailsStoreItem, false)"
            >
              <IconSpinner v-if="detailsInstalling" class="h-4 w-4 animate-spin" aria-hidden="true" />
              <IconDownload v-else-if="!detailsStoreItem.installed" class="h-4 w-4" aria-hidden="true" />
              {{ detailsInstalling ? $t('pluginStore.installing') : detailsStoreItem.installed ? $t('pluginStore.installed') : $t('pluginStore.install') }}
            </UiButton>
          </div>

          <div v-if="pluginDetailsLinks.length" class="flex flex-wrap gap-2">
            <a
              v-for="link in pluginDetailsLinks"
              :key="link.label"
              :href="link.href"
              :title="link.href"
              target="_blank"
              rel="noopener noreferrer"
              class="inline-flex items-center gap-1 rounded-lg bg-black/5 px-2.5 py-1 text-xs font-medium text-theme-subtle transition-colors hover:bg-black/10 dark:bg-white/5 dark:hover:bg-white/10"
            >
              {{ link.label }}
              <IconExternalLink class="h-3 w-3" aria-hidden="true" />
            </a>
          </div>

          <p v-if="localize(selectedPlugin, 'description', selectedPlugin.description)" class="whitespace-pre-wrap text-sm leading-6 text-theme-supporting">
            {{ localize(selectedPlugin, 'description', selectedPlugin.description) }}
          </p>
          <p v-else class="text-sm text-theme-faint">{{ $t('plugin.no_description') }}</p>

          <div v-if="pluginDetailsOpening" class="flex grow flex-col">
            <div aria-hidden="true" class="flex h-10 items-center gap-6 border-b border-divider px-3 motion-safe:animate-pulse sm:gap-10">
              <div class="h-4 w-14 rounded bg-gray-200 dark:bg-gray-700" />
              <div v-for="index in 2" :key="index" class="h-4 w-9 rounded bg-gray-200 dark:bg-gray-700" />
            </div>
            <MarkdownPreview class="py-4" :readme="null" loading :repo-url="pluginDetailsRepo" :repo-ref="pluginReadmeRef" />
          </div>
          <div v-else class="flex grow flex-col">
            <div role="tablist" :aria-label="$t('plugin.details_title')" class="flex gap-1 overflow-x-auto whitespace-nowrap border-b border-divider sm:gap-4" @keydown="onPluginDetailsTabKeydown">
              <button
                v-for="tab in pluginDetailsTabs"
                :id="`plugin-details-tab-${tab}`"
                :key="tab"
                type="button"
                role="tab"
                :aria-selected="pluginDetailsTab === tab"
                :aria-controls="`plugin-details-panel-${tab}`"
                :tabindex="pluginDetailsTab === tab ? 0 : -1"
                class="px-3 py-2 text-sm font-medium border-b-2 transition-colors duration-150 focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--accent-500)]"
                :class="pluginDetailsTab === tab ? 'border-[var(--color-tab-active-border)] text-[var(--color-tab-active-text)]' : 'border-transparent text-theme-subtle text-theme-subtle-hover hover:border-gray-300 dark:hover:border-gray-600'"
                @click="requestedPluginTab = tab"
              >
                {{ $t(pluginDetailsTabLabels[tab]) }}
              </button>
            </div>
            <div v-if="pluginDetailsTabs.includes('readme')" v-show="pluginDetailsTab === 'readme'" id="plugin-details-panel-readme" role="tabpanel" aria-labelledby="plugin-details-tab-readme" tabindex="0" class="flex grow flex-col py-4">
              <MarkdownPreview :readme="pluginReadme" :loading="false" :repo-url="pluginDetailsRepo" :repo-ref="pluginReadmeRef" />
            </div>
            <div v-show="pluginDetailsTab === 'details'" id="plugin-details-panel-details" role="tabpanel" aria-labelledby="plugin-details-tab-details" tabindex="0" class="flex grow flex-col py-4">
              <dl class="flex flex-wrap gap-3 text-sm text-theme-subtle">
                <div class="min-w-0 flex-[1_1_13rem] rounded-xl border border-divider bg-[var(--color-surface-raised)] p-4">
                  <dt class="mb-2 flex items-center gap-2 text-xs font-medium">
                    <IconPuzzle class="h-4 w-4 text-action" aria-hidden="true" />
                    {{ $t('plugin.plugin_id') }}
                  </dt>
                  <dd class="select-all break-all font-mono font-medium text-theme-high">{{ selectedPlugin.id }}</dd>
                </div>
                <div v-if="'category' in selectedPlugin && selectedPlugin.category" class="min-w-0 flex-[1_1_13rem] rounded-xl border border-divider bg-[var(--color-surface-raised)] p-4">
                  <dt class="mb-2 flex items-center gap-2 text-xs font-medium">
                    <IconBox class="h-4 w-4 text-action" aria-hidden="true" />
                    {{ $t('plugin.category') }}
                  </dt>
                  <dd class="break-words font-semibold text-theme-high">{{ storeCategoryName(selectedPlugin) }}</dd>
                </div>
                <div v-if="'core_version' in selectedPlugin && selectedPlugin.core_version" class="min-w-0 flex-[1_1_13rem] rounded-xl border border-divider bg-[var(--color-surface-raised)] p-4">
                  <dt class="mb-2 flex items-center gap-2 text-xs font-medium">
                    <IconCpu class="h-4 w-4 text-action" aria-hidden="true" />
                    {{ $t('plugin.core_version') }}
                  </dt>
                  <dd class="break-words font-semibold text-theme-high">{{ selectedPlugin.core_version }}</dd>
                </div>
                <div v-if="selectedPlugin.tags?.length" class="w-full min-w-0 rounded-xl border border-divider bg-[var(--color-surface-raised)] p-4">
                  <dt class="mb-2 flex items-center gap-2 text-xs font-medium">
                    <span class="w-4 text-center font-mono text-sm leading-4 text-action" aria-hidden="true">#</span>
                    {{ $t('plugin.tags') }}
                  </dt>
                  <dd class="flex flex-wrap gap-2">
                    <span v-for="tag in selectedPlugin.tags" :key="tag" class="max-w-full break-words rounded-full bg-action-soft px-3 py-1 text-xs font-medium text-action">{{ tag }}</span>
                  </dd>
                </div>
              </dl>
            </div>
            <div v-if="pluginDetailsTab === 'comments'" id="plugin-details-panel-comments" role="tabpanel" aria-labelledby="plugin-details-tab-comments" tabindex="0" class="flex grow flex-col py-4">
              <PluginComments :key="selectedPlugin.id" :plugin-id="selectedPlugin.id" />
            </div>
            <div v-if="selectedInstalledPlugin" v-show="pluginDetailsTab === 'components'" id="plugin-details-panel-components" role="tabpanel" aria-labelledby="plugin-details-tab-components" tabindex="0" class="flex grow flex-col py-4">
              <PluginDetailState v-if="pluginComponentsLoading" :icon="IconSpinner" role="status" class="[&>svg]:animate-spin">
                <p>{{ $t('plugin.status_loading') }}</p>
              </PluginDetailState>
              <PluginDetailState v-else-if="pluginComponentsError" :icon="IconWarning" role="alert">
                <p class="text-status-danger">{{ $t('plugin.components_load_error') }}</p>
                <button type="button" class="text-action hover:underline" @click="loadPluginComponents(selectedPlugin.id, pluginDetailsRequest)">{{ $t('plugin.components_retry') }}</button>
              </PluginDetailState>
              <PluginComponents v-else :components="pluginComponents ?? []" :plugin-id="selectedPlugin.id" />
            </div>
          </div>
        </div>
      </div>
    </Modal>

    <Modal
      v-model="pluginConfigVisible"
      content-class="max-w-md"
      :title="$t('plugin.config_modal_title')"
      :description="configPluginName"
    >
      <div class="px-6 py-4 flex-1 overflow-y-auto">
        <div v-if="configLoading" class="flex justify-center items-center py-12">
          <IconSpinner class="animate-spin h-6 w-6 text-action" />
        </div>
        <div v-else-if="hasPluginConfigFields">
          <ConfigForm ref="configFormRef" v-model="pluginConfigValues" :schema="pluginConfigSchema" />
        </div>
        <div v-else class="text-center py-8 text-theme-faint">
          <CircleCheck class="mx-auto mb-3 h-10 w-10" />
          <p>{{ $t('plugin.no_config') }}</p>
        </div>
      </div>
      <template #footer>
        <UiButton variant="secondary" @click="pluginConfigVisible = false">{{ $t('plugin.cancel') }}</UiButton>
        <UiButton :disabled="!hasPluginConfigFields || savingConfig" @click="savePluginConfig">{{ $t('plugin.save') }}</UiButton>
      </template>
    </Modal>

    <SkillDetails v-model="skillDetailsVisible" :skill="selectedSkill" @saved="loadSkills" />

    <!-- Skills Upload Dialog -->
    <Modal v-model="skillsUploadVisible" content-class="max-w-md" :title="$t('plugin.skills_upload')">
      <div class="px-6 py-5 flex-1 overflow-y-auto">
        <label class="block text-sm font-medium text-theme-body mb-2">{{ $t('plugin.skills_upload_label') }}</label>
        <FileDropzone
          ref="skillsDropzoneRef"
          v-model="skillUploadFile"
          accept=".zip"
          :title-fallback="$t('plugin.upload_hint')"
          :reselect-fallback="$t('plugin.upload_hint')"
        />
      </div>
      <template #footer>
        <UiButton variant="secondary" @click="skillsUploadVisible = false">{{ $t('plugin.cancel') }}</UiButton>
        <UiButton :disabled="uploadingSkill" @click="handleSkillUpload">{{ $t('plugin.skills_upload_btn') }}</UiButton>
      </template>
    </Modal>

    <!-- MCP Config Dialog -->
    <Modal
      v-model="mcpDialogVisible"
      content-class="max-w-4xl"
      max-height="95vh"
      :title="mcpEditMode ? $t('plugin.mcp_edit') : $t('plugin.mcp_add')"
    >
      <div class="px-6 py-4 flex-1 overflow-y-auto space-y-4">
        <div>
          <label class="block text-sm font-medium text-theme-body mb-2">{{ $t('plugin.mcp_name') }}</label>
          <UiInput
            v-model="mcpForm.name"
            type="text"
            class="w-full rounded-lg px-3 py-2 transition-colors"
          />
        </div>
        <div>
          <label class="block text-sm font-medium text-theme-body mb-2">{{ $t('plugin.mcp_description') }}</label>
          <UiTextarea
            v-model="mcpForm.description"
            rows="2"
            class="w-full rounded-lg px-3 py-2 transition-colors resize-none"
          />
        </div>
        <div>
          <label class="block text-sm font-medium text-theme-body mb-2">{{ $t('plugin.mcp_template') }}</label>
          <CustomSelect
            :model-value="mcpTemplate"
            :options="mcpTemplateOptions"
            @update:model-value="onMcpTemplateChange"
          />
          <p class="mt-1 text-xs text-theme-faint">{{ $t('plugin.mcp_template_hint') }}</p>
        </div>
        <div>
          <label class="block text-sm font-medium text-theme-body mb-2">{{ $t('plugin.mcp_config') }}</label>
          <MonacoEditor v-model="mcpConfigJson" language="json" height="300px" />
        </div>
      </div>
      <template #footer>
        <UiButton variant="secondary" @click="mcpDialogVisible = false">{{ $t('plugin.cancel') }}</UiButton>
        <UiButton :disabled="savingMcp" @click="saveMcpForm">{{ $t('plugin.save') }}</UiButton>
      </template>
    </Modal>

    <!-- MCP Tools Dialog -->
    <Modal
      v-model="mcpToolsDialogVisible"
      content-class="max-w-2xl"
      max-height="80vh"
      :title="$t('plugin.mcp_tools_title', { name: selectedMcpServer?.name || selectedMcpServer?.id || '' })"
    >
      <div class="px-6 py-4 flex-1 overflow-y-auto">
        <div v-if="mcpToolsLoading" class="flex justify-center py-8">
          <IconSpinner class="w-6 h-6 animate-spin text-theme-faint" />
        </div>
        <p v-else-if="mcpToolsError" class="text-sm text-red-500">{{ mcpToolsError }}</p>
        <p v-else-if="mcpTools.length === 0" class="py-4 text-center text-sm text-theme-subtle">{{ $t('plugin.mcp_tools_empty') }}</p>
        <div v-else class="space-y-3">
          <p class="text-xs text-theme-faint">{{ $t('plugin.mcp_tool_toggle_hint') }}</p>
          <div v-for="tool in mcpTools" :key="tool.name" class="rounded-lg border border-divider p-3">
            <div class="flex items-start justify-between gap-3">
              <div class="min-w-0">
                <code class="text-sm font-medium text-theme-high">{{ tool.name }}</code>
                <p v-if="tool.description" class="mt-1 text-sm text-theme-supporting whitespace-pre-wrap">{{ tool.description }}</p>
              </div>
              <ToggleSwitch
                :model-value="tool.enabled"
                :aria-label="$t('plugin.mcp_tool_toggle_label', { name: tool.name })"
                @update:model-value="toggleMcpToolItem(tool)"
              />
            </div>
          </div>
        </div>
      </div>
    </Modal>

    <Modal
      v-if="versionWarnings.length"
      :model-value="true"
      :title="t('plugin.version_warning_title')"
      content-class="max-w-lg"
      :close-disabled="answeringVersionWarning"
      @close="answerVersionWarning(false)"
    >
      <div class="overflow-y-auto px-6 py-5 text-sm text-theme-body">
        <div class="flex items-center gap-3">
          <div class="shrink-0 rounded-full bg-status-warning-soft p-3">
            <IconWarning class="h-6 w-6 text-status-warning" />
          </div>
          <p>{{ t('plugin.version_warning', {
            count: versionWarnings.length,
            current: versionWarnings[0]?.current_core_version,
          }) }}</p>
        </div>
        <fieldset class="mt-4 min-w-0" :disabled="answeringVersionWarning">
          <label class="flex cursor-pointer items-center gap-3 py-2">
            <input
              type="checkbox"
              class="ui-checkbox"
              :checked="selectedWarnings.length === versionWarnings.length"
              :indeterminate="selectedWarnings.length > 0 && selectedWarnings.length < versionWarnings.length"
              @change="selectedWarnings = ($event.target as HTMLInputElement).checked ? versionWarnings.map(task => task.confirmation_id) : []"
            />
            {{ t('plugin.select_all') }}
          </label>
          <label
            v-for="task in versionWarnings"
            :key="task.confirmation_id"
            class="flex cursor-pointer items-center gap-3 border-t border-gray-200 py-3 dark:border-gray-700"
          >
            <input v-model="selectedWarnings" type="checkbox" class="ui-checkbox shrink-0" :value="task.confirmation_id" />
            <span class="min-w-0 flex-1 break-words text-theme-high">
              {{ pluginTaskName(task) }}
              <small v-if="mixedOperations">{{ t(task.operation === 'update' ? 'plugin.update' : 'pluginStore.install') }}</small>
            </span>
            <span class="max-w-[50%] break-words text-right">{{ t('plugin.version_required', { required: task.required_core_version }) }}</span>
          </label>
        </fieldset>
      </div>
      <template #footer>
        <UiButton variant="secondary" :disabled="answeringVersionWarning" @click="answerVersionWarning(false)">
          {{ t('plugin.skip_all') }}
        </UiButton>
        <UiButton variant="danger" :disabled="answeringVersionWarning || !selectedWarnings.length" @click="answerVersionWarning(true)">
          {{ t(versionAction, { count: selectedWarnings.length }) }}
        </UiButton>
      </template>
    </Modal>

    <!-- Confirm Modal -->
    <ConfirmModal
      ref="confirmModalRef"
      :title="confirmTitle"
      :message="confirmMessage"
      :cancel-text="t('plugin.cancel')"
      :confirm-text="confirmButtonText"
      @confirm="onConfirmAction"
      @cancel="onCancelAction"
    >
      <div v-if="isUninstallConfirm" class="px-6 pb-2 space-y-2">
        <label class="flex items-center gap-2 text-sm text-theme-body cursor-pointer">
          <input type="checkbox" v-model="uninstallDeleteConfig" class="ui-checkbox" />
          {{ t('plugin.delete_config') }}
        </label>
        <label class="flex items-center gap-2 text-sm text-theme-body cursor-pointer">
          <input type="checkbox" v-model="uninstallDeleteData" class="ui-checkbox" />
          {{ t('plugin.delete_data') }}
        </label>
      </div>
    </ConfirmModal>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, watch, nextTick, onMounted, onUnmounted } from 'vue'
import { useI18n } from 'vue-i18n'
import { CircleCheck } from '@element-plus/icons-vue'
import { useLocalized } from '@/composables/useLocalized'
import { notify } from '@/composables/useNotification'
import { useTheme } from '@/composables/useTheme'
import { usePluginMenuStore } from '@/stores/pluginMenu'
import { IconCpu, IconWarning } from '@/components/icons'
import Modal from '@/components/common/Modal.vue'
import ConfirmModal from '@/components/common/ConfirmModal.vue'
import FileDropzone from '@/components/common/FileDropzone.vue'
import UiSearchInput from '@/components/ui/UiSearchInput.vue'
import PluginComments from '@/components/common/PluginComments.vue'
import MarkdownPreview from '@/components/common/MarkdownPreview.vue'
import SkillDetails from '@/components/common/SkillDetails.vue'
import { fetchStoreReadme, getStoreReadmeRef, parseGitHubRepoUrl } from '@/utils/pluginReadme'
import PluginComponents from '@/components/common/PluginComponents.vue'
import PluginDetailState from '@/components/common/PluginDetailState.vue'
import GitHubAccountButton from '@/components/common/GitHubAccountButton.vue'
import UiInput from '@/components/ui/UiInput.vue'
import UiTextarea from '@/components/ui/UiTextarea.vue'
import UiButton from '@/components/ui/UiButton.vue'

import {
  getPlugins, getPluginConfig, getPluginReadme, getPluginComponents, updatePluginConfig,
  togglePlugin as apiTogglePlugin, deletePlugin,
  enqueueGithubInstall, enqueueUploadInstall, retryPluginTask,
  reloadPlugin as apiReloadPlugin,
  checkPluginUpdates, enqueueTaskUpdates, getPluginTasks, confirmPluginTask, cancelPluginTask, clearFinishedPluginTasks,
} from '@/api/plugin'
import {
  getMcpServers, getMcpServerConfig, getMcpServerTools, createMcpServer, updateMcpServerConfig,
  deleteMcpServer, toggleMcpServer, toggleMcpTool,
} from '@/api/mcp'
import {
  getSkills, toggleSkill as apiToggleSkill, refreshSkills as apiRefreshSkills, uploadSkill as apiUploadSkill,
  exportSkill as apiExportSkill, deleteSkill as apiDeleteSkill,
  type SkillItem,
} from '@/api/skills'
import { getScope, updateScope } from '@/api/scope'
import MonacoEditor from '@/components/common/MonacoEditor.vue'
import ConfigForm from '@/components/common/ConfigForm.vue'
import CustomSelect from '@/components/common/CustomSelect.vue'
import CardTag from '@/components/common/CardTag.vue'
import ToggleSwitch from '@/components/common/ToggleSwitch.vue'
import PluginCard from '@/components/common/PluginCard.vue'
import SubagentsPanel from '@/components/subagents/SubagentsPanel.vue'
import {
  IconPuzzle, IconExternalLink, IconServer, IconUpload, IconRefresh,
  IconLightbulb, IconCog, IconSpinner, IconInfo, IconPackage, IconBox, IconClose, IconSearch, IconDownload, IconTrash, IconPlus, IconCheck,
} from '@/components/icons'
import type { PluginComponent, PluginItem, McpServerItem, McpToolItem, PluginStoreSource, PluginStoreItem, PluginUpdateCheckItem, PluginTask, PluginUpdateQueueItem, ScopeEntry, ScopeResponse } from '@/types'
import { getSources, addSource as apiAddSource, deleteSource as apiDeleteSource, setCurrentSource as apiSetCurrentSource, fetchPluginsFromSource } from '@/api/pluginStore'

const { t } = useI18n()
const { localize } = useLocalized()
const { isDark } = useTheme()
const pluginMenuStore = usePluginMenuStore()
const activeTab = ref('plugins')

// Plugins
const plugins = ref<PluginItem[]>([])
const installDialogVisible = ref(false)
const installTab = ref('github')
const installForm = ref({ repo_url: '' })
const uploadFile = ref<File | null>(null)
const installDropzoneRef = ref<InstanceType<typeof FileDropzone> | null>(null)
const installing = ref(false)
const reloadingPlugins = ref(new Set<string>())
const refreshingPlugins = ref(false)
const pluginUpdates = ref<Map<string, PluginUpdateCheckItem>>(new Map())
const checkingUpdates = ref(false)
const pluginTasks = ref<PluginTask[]>([])
const submittingUpdateIds = ref(new Set<string>())
const updatingPlugins = computed(() => new Set([
  ...submittingUpdateIds.value,
  ...pluginTasks.value.filter(task => task.operation === 'update' && task.plugin_id && ['queued', 'running'].includes(task.status)).map(task => task.plugin_id!),
]))
const queuedPlugins = computed(() => new Set(pluginTasks.value.filter(task => task.status === 'queued' && task.plugin_id).map(task => task.plugin_id!)))
const pluginOperationsBusy = computed(() =>
  installing.value || pluginTasks.value.some(task => ['queued', 'running'].includes(task.status)),
)
const availableUpdateItems = computed<PluginUpdateQueueItem[]>(() =>
  plugins.value.filter(plugin => !plugin.builtin && plugin.repo && pluginUpdates.value.has(plugin.id) && !updatingPlugins.value.has(plugin.id))
    .map(plugin => ({ plugin_id: plugin.id, commit_sha: pluginUpdates.value.get(plugin.id)?.commit_sha ?? null })),
)
const latestPluginTasks = computed(() => {
  const latest = new Map<string, PluginTask>()
  for (const task of pluginTasks.value) {
    const target = task.operation === 'update' ? task.plugin_id : task.repo_url || task.task_id
    latest.set(`${task.operation}:${target}`, task)
  }
  return [...latest.values()]
})
const retryablePluginTasks = computed(() => latestPluginTasks.value.filter(task =>
  task.status === 'failed' && task.source !== 'upload' && !hasPendingTask(task),
))
const taskQueueSummary = computed(() => ({
  queued: pluginTasks.value.filter(task => task.status === 'queued').length,
  running: pluginTasks.value.filter(task => task.status === 'running').length,
  completed: pluginTasks.value.filter(task => task.status === 'completed').length,
  failed: pluginTasks.value.filter(task => task.status === 'failed').length,
  cancelled: pluginTasks.value.filter(task => task.status === 'cancelled').length,
}))
const enqueueingUpdates = ref(false)
const refreshingPluginTasks = ref(false)
const taskQueueLoadError = ref(false)
const taskQueueDismissed = ref(false)
const clearingPluginTasks = ref(false)
const updateDialogVisible = ref(false)
const updateTargetItems = ref<PluginUpdateQueueItem[]>([])
const selectedUpdatePluginIds = ref<string[]>([])
const selectedUpdateItems = computed(() =>
  updateTargetItems.value.filter(item => selectedUpdatePluginIds.value.includes(item.plugin_id)),
)
let taskPollTimer: ReturnType<typeof setTimeout> | null = null
let taskPollFailures = 0
let taskQueueRevision = 0
let taskQueueMounted = true
const pluginDetailsTabLabels = {
  readme: 'plugin.readme_title',
  details: 'plugin.details_tab',
  components: 'plugin.components_title',
  comments: 'pluginComments.title',
} as const
type PluginDetailsTab = keyof typeof pluginDetailsTabLabels
const requestedPluginTab = ref<PluginDetailsTab>('readme')
const pluginComponents = ref<PluginComponent[] | null>(null)
const pluginComponentsLoading = ref(false)
const pluginComponentsError = ref(false)
const selectedInstalledPlugin = computed(() => plugins.value.find(item => item.id === selectedPlugin.value?.id))
const pluginDetailsVisible = ref(false)
const selectedPlugin = ref<PluginItem | PluginStoreItem | null>(null)
const pluginReadme = ref<string | null>(null)
const pluginDetailsOpening = ref(false)
const pluginDetailsTabs = computed<PluginDetailsTab[]>(() => {
  const tabs: PluginDetailsTab[] = []
  if (pluginReadme.value?.trim()) tabs.push('readme')
  tabs.push('details')
  if (selectedInstalledPlugin.value) tabs.push('components')
  if (!selectedInstalledPlugin.value?.builtin) tabs.push('comments')
  return tabs
})
const pluginDetailsTab = computed(() =>
  pluginDetailsTabs.value.includes(requestedPluginTab.value) ? requestedPluginTab.value : 'details',
)
const pluginReadmeRef = ref('HEAD')
let pluginDetailsRequest = 0
const detailsStoreItem = computed(() => {
  const plugin = selectedPlugin.value
  return plugin && 'installed' in plugin ? plugin : null
})
const detailsInstalling = computed(() => !!detailsStoreItem.value && pendingStoreInstall(detailsStoreItem.value))
const pluginIconFailed = ref(false)
const pluginDetailsIcon = computed(() => {
  const plugin = selectedPlugin.value
  return isDark.value ? plugin?.icon_dark || plugin?.icon : plugin?.icon
})
watch(pluginDetailsIcon, () => { pluginIconFailed.value = false })
const pluginDetailsRepo = computed(() => {
  const repo = selectedPlugin.value?.repo
  if (!repo) return null
  try {
    const url = new URL(repo)
    return ['http:', 'https:'].includes(url.protocol) ? url.toString() : null
  } catch {
    return null
  }
})
const pluginDetailsLinks = computed(() => {
  const repo = pluginDetailsRepo.value
  if (!repo) return []
  const links = [{ label: t('plugin.source_code'), href: repo }]
  const github = parseGitHubRepoUrl(repo)
  const url = new URL(repo)
  if (github) {
    url.pathname = `/${github.owner}/${github.name}/issues`
  } else {
    const path = url.pathname.replace(/\/+$/, '').replace(/\.git$/, '')
    if (path.split('/').filter(Boolean).length < 2) return links
    url.pathname = path + (url.hostname === 'gitlab.com' ? '/-/issues' : '/issues')
  }
  url.search = ''
  url.hash = ''
  links.push({ label: t('plugin.feedback'), href: url.href })
  return links
})

// Plugin Config
const pluginConfigVisible = ref(false)
const pluginConfigSchema = ref<any>(null)
const pluginConfigValues = ref<Record<string, any>>({})
const configPluginId = ref('')
const configPluginName = ref('')
const configFormRef = ref<InstanceType<typeof ConfigForm> | null>(null)
const configLoading = ref(false)
const savingConfig = ref(false)
const hasPluginConfigFields = computed(() =>
  !!pluginConfigSchema.value && Object.keys(pluginConfigSchema.value).length > 0
)

// MCP
const mcpServers = ref<McpServerItem[]>([])
const mcpQuery = ref('')
const filteredMcpServers = computed(() => {
  const query = mcpQuery.value.trim().toLowerCase()
  if (!query) return mcpServers.value
  return mcpServers.value.filter((server) =>
    [server.name, server.id, server.description, server.type].some(field => field?.toLowerCase().includes(query)),
  )
})
const mcpDialogVisible = ref(false)
const mcpEditMode = ref(false)
const mcpEditId = ref<string | null>(null)
const mcpForm = ref({ name: '', description: '' })
const mcpConfigJson = ref('{}')
type McpTemplate = 'stdio' | 'sse' | 'streamable_http'
const mcpTemplates: Record<McpTemplate, Record<string, unknown>> = {
  stdio: { type: 'stdio', command: '', args: [], env: {} },
  sse: { type: 'sse', url: '', headers: {} },
  streamable_http: { type: 'streamable_http', url: '', headers: {} },
}
const mcpTemplate = ref<McpTemplate>('stdio')
const mcpToolsDialogVisible = ref(false)
const selectedMcpServer = ref<McpServerItem | null>(null)
const mcpTools = ref<McpToolItem[]>([])
const mcpToolsLoading = ref(false)
const mcpToolsError = ref<string | null>(null)
const mcpTemplateOptions = computed(() => [
  { value: 'stdio', label: t('plugin.mcp_template_stdio') },
  { value: 'sse', label: t('plugin.mcp_template_sse') },
  { value: 'streamable_http', label: t('plugin.mcp_template_streamable_http') },
])
const savingMcp = ref(false)

// Skills
const skills = ref<SkillItem[]>([])
const skillsQuery = ref('')
const filteredSkills = computed(() => {
  const query = skillsQuery.value.trim().toLowerCase()
  if (!query) return skills.value
  return skills.value.filter((skill) =>
    [skill.name, skill.id, skill.description, skill.plugin_id].some(field => field?.toLowerCase().includes(query)),
  )
})
const selectedSkill = ref<SkillItem | null>(null)
const skillDetailsVisible = ref(false)
const skillsError = ref<string | null>(null)
const skillsUploadVisible = ref(false)
const skillUploadFile = ref<File | null>(null)
const uploadingSkill = ref(false)
const skillsDropzoneRef = ref<InstanceType<typeof FileDropzone> | null>(null)

// Scope state
type ScopeMode = 'global' | 'allow' | 'deny'
type ScopeResource = {
  id: string
  name: string
  mode: ScopeMode
  sessions: Set<string>
}

const scopeSections = [
  { type: 'mcp', label: 'plugin.scope_mcp_section', icon: IconServer },
  { type: 'skill', label: 'plugin.scope_skills_section', icon: IconLightbulb },
  { type: 'subagent', label: 'plugin.scope_subagents_section', icon: IconCpu },
] as const
const scopeModes = [
  { mode: 'global', label: 'plugin.scope_global', selected: 'border-green-300 bg-status-success-soft text-green-800 dark:border-green-700 dark:text-green-300' },
  { mode: 'allow', label: 'plugin.scope_mode_allow', selected: 'border-blue-300 bg-status-info-soft text-blue-800 dark:border-blue-700 dark:text-blue-300' },
  { mode: 'deny', label: 'plugin.scope_mode_deny', selected: 'border-red-300 bg-red-100 text-red-800 dark:border-red-700 dark:bg-red-900/50 dark:text-red-300' },
] as const
const scopeLoading = ref(false)
const scopeError = ref<string | null>(null)
const scopeSessions = ref<ScopeResponse['sessions']>([])
const scopeResources = ref<Record<(typeof scopeSections)[number]['type'], ScopeResource[]>>({
  mcp: [],
  skill: [],
  subagent: [],
})
const savingScope = ref(false)
const scopeQuery = ref('')
const hasScopeResources = computed(() => scopeSections.some(({ type }) => scopeResources.value[type].length))
const visibleScopeGroups = computed(() => {
  const query = scopeQuery.value.trim().toLowerCase()
  return scopeSections.map(section => ({
    ...section,
    resources: scopeResources.value[section.type].filter(resource => resource.name.toLowerCase().includes(query)),
  })).filter(group => group.resources.length)
})

// Confirm modal state
const confirmModalRef = ref<InstanceType<typeof ConfirmModal> | null>(null)
const confirmTitle = ref('')
const confirmMessage = ref('')
const confirmButtonText = ref('')
let pendingConfirmAction: (() => void) | null = null
const isUninstallConfirm = ref(false)
const uninstallDeleteConfig = ref(false)
const uninstallDeleteData = ref(false)

function openConfirm(title: string, message: string, buttonText: string, action: () => void) {
  confirmTitle.value = title
  confirmMessage.value = message
  confirmButtonText.value = buttonText
  pendingConfirmAction = action
  confirmModalRef.value?.open()
}

function openPluginDetails(plugin: PluginItem | PluginStoreItem, tab: PluginDetailsTab = 'readme') {
  requestedPluginTab.value = tab
  pluginIconFailed.value = false
  selectedPlugin.value = plugin
  pluginComponents.value = null
  pluginComponentsError.value = false
  pluginComponentsLoading.value = false
  pluginDetailsOpening.value = true
  pluginReadme.value = null
  pluginDetailsVisible.value = true
  void loadPluginDetailsContent()
}

async function loadPluginDetailsContent() {
  const plugin = selectedPlugin.value
  if (!plugin) return
  const request = ++pluginDetailsRequest
  const installedPlugin = selectedInstalledPlugin.value
  const readmeRef = installedPlugin ? 'HEAD' : getStoreReadmeRef('commit_sha' in plugin ? plugin.commit_sha : null)

  const componentsRequest = installedPlugin && loadPluginComponents(installedPlugin.id, request)
  try {
    const readme = installedPlugin
      ? (await getPluginReadme(installedPlugin.id)).data.readme
      : await fetchStoreReadme(pluginDetailsRepo.value, readmeRef)
    if (request === pluginDetailsRequest) {
      pluginReadmeRef.value = readmeRef
      pluginReadme.value = readme
    }
  } catch {
    if (request === pluginDetailsRequest) pluginReadme.value = null
  } finally {
    if (request === pluginDetailsRequest) pluginDetailsOpening.value = false
  }
  await componentsRequest
}

async function loadPluginComponents(pluginId: string, request: number) {
  pluginComponentsLoading.value = pluginComponents.value === null || pluginComponentsError.value
  pluginComponentsError.value = false
  try {
    const res = await getPluginComponents(pluginId)
    if (request === pluginDetailsRequest) pluginComponents.value = res.data
  } catch {
    if (request === pluginDetailsRequest) pluginComponentsError.value = true
  } finally {
    if (request === pluginDetailsRequest) pluginComponentsLoading.value = false
  }
}

function onPluginDetailsTabKeydown(event: KeyboardEvent) {
  const tabs = pluginDetailsTabs.value
  const index = tabs.indexOf(pluginDetailsTab.value)
  let nextIndex: number
  switch (event.key) {
    case 'ArrowLeft': nextIndex = (index + tabs.length - 1) % tabs.length; break
    case 'ArrowRight': nextIndex = (index + 1) % tabs.length; break
    case 'Home': nextIndex = 0; break
    case 'End': nextIndex = tabs.length - 1; break
    default: return
  }
  event.preventDefault()
  requestedPluginTab.value = tabs[nextIndex]!
  document.getElementById(`plugin-details-tab-${pluginDetailsTab.value}`)?.focus()
}

function onConfirmAction() {
  pendingConfirmAction?.()
  pendingConfirmAction = null
  isUninstallConfirm.value = false
  uninstallDeleteConfig.value = false
  uninstallDeleteData.value = false
}

function onCancelAction() {
  pendingConfirmAction = null
  isUninstallConfirm.value = false
  uninstallDeleteConfig.value = false
  uninstallDeleteData.value = false
}

// Error flags so the UI can distinguish "no data" from "fetch failed"
const pluginsError = ref<string | null>(null)
const mcpServersError = ref<string | null>(null)

async function loadPlugins(): Promise<boolean> {
  try {
    const res = await getPlugins()
    plugins.value = Array.isArray(res.data) ? res.data : []
    pluginMenuStore.syncMenus(plugins.value)
    const installedIds = new Set(plugins.value.map(plugin => plugin.id))
    for (const item of storePlugins.value) {
      item.installed = installedIds.has(item.id)
    }
    pluginsError.value = null
    return true
  } catch (e: any) {
    plugins.value = []
    pluginsError.value = e?.message || t('plugin.load_failed')
    notify(pluginsError.value!, 'error')
    return false
  }
}

async function refreshPlugins() {
  refreshingPlugins.value = true
  try {
    if (await loadPlugins()) {
      notify(t('plugin.refresh_success'), 'success')
    }
  } finally {
    refreshingPlugins.value = false
  }
}

async function handleCheckUpdates(silent = false) {
  checkingUpdates.value = true
  try {
    const res = await checkPluginUpdates()
    const installedIds = new Set(plugins.value.map(plugin => plugin.id))
    const map = new Map<string, PluginUpdateCheckItem>()
    for (const item of res.data) {
      if (item.has_update && installedIds.has(item.plugin_id)) {
        map.set(item.plugin_id, item)
      }
    }
    pluginUpdates.value = map
    if (!silent) {
      if (map.size > 0) {
        notify(t('plugin.updates_found', { count: map.size }), 'success')
      } else {
        notify(t('plugin.no_updates'), 'success')
      }
    }
  } catch {
    if (!silent) {
      notify(t('plugin.update_check_failed'), 'error')
    }
  } finally {
    checkingUpdates.value = false
  }
}

function updateItemName(item: PluginUpdateQueueItem): string {
  const plugin = plugins.value.find(plugin => plugin.id === item.plugin_id)
  return plugin ? localize(plugin, 'display_name', plugin.name || plugin.id) : item.plugin_id
}

function pluginTaskName(task: PluginTask): string {
  const plugin = plugins.value.find(plugin => plugin.id === task.plugin_id)
  if (plugin) return localize(plugin, 'display_name', plugin.name || plugin.id)
  const storeItem = storeTaskItem(task)
  return storeItem ? storePluginName(storeItem) : task.name
}

function openUpdateDialog(items: PluginUpdateQueueItem[]) {
  updateTargetItems.value = items
  selectedUpdatePluginIds.value = items.map(item => item.plugin_id)
  updateDialogVisible.value = items.length > 0
}

function handleUpdatePlugin(
  plugin: PluginItem,
  commitSha = pluginUpdates.value.get(plugin.id)?.commit_sha ?? null,
  requireConfirmation = true,
) {
  if (updatingPlugins.value.has(plugin.id)) return
  const targets = [{ plugin_id: plugin.id, commit_sha: commitSha }]
  if (requireConfirmation) openUpdateDialog(targets)
  else void submitUpdates(targets)
}

function openBatchUpdate() {
  openUpdateDialog([...availableUpdateItems.value])
}

function hasPendingTask(task: PluginTask): boolean {
  return pluginTasks.value.some(item => ['queued', 'running'].includes(item.status) && item.operation === task.operation
    && (task.operation === 'update' ? item.plugin_id === task.plugin_id : item.repo_url === task.repo_url))
}

async function retryPluginTasks(tasks: PluginTask[]) {
  if (enqueueingUpdates.value) return
  enqueueingUpdates.value = true
  try {
    for (const task of tasks) {
      const response = await retryPluginTask(task.task_id)
      acceptPluginTasks([response.data])
    }
  } catch {
    notify(t('plugin.task_enqueue_failed'), 'error')
  } finally {
    enqueueingUpdates.value = false
    scheduleTaskPoll(0)
  }
}

function retryFailedTasks() {
  void retryPluginTasks(retryablePluginTasks.value)
}

function acceptPluginTasks(tasks: PluginTask[]) {
  taskQueueDismissed.value = false
  taskQueueRevision += 1
  const merged = new Map(pluginTasks.value.map(task => [task.task_id, task]))
  for (const task of tasks) merged.set(task.task_id, task)
  pluginTasks.value = [...merged.values()]
  scheduleTaskPoll(0)
}

async function submitUpdates(items: PluginUpdateQueueItem[]) {
  if (enqueueingUpdates.value || !items.length) return
  enqueueingUpdates.value = true
  submittingUpdateIds.value = new Set(items.map(item => item.plugin_id))
  try {
    const response = await enqueueTaskUpdates(items)
    acceptPluginTasks(response.data)
    updateDialogVisible.value = false
    notify(t('plugin.update_queued', { count: response.data.length }), 'success')
  } catch {
    notify(t('plugin.update_enqueue_failed'), 'error')
  } finally {
    submittingUpdateIds.value.clear()
    enqueueingUpdates.value = false
    scheduleTaskPoll(0)
  }
}

function taskStageLabel(stage: PluginTask['stage']): string {
  if (['queued', 'completed', 'failed', 'cancelled'].includes(stage)) {
    return t('plugin.task_stage_' + stage)
  }
  if (stage === 'awaiting_confirmation') return t('plugin.task_stage_awaiting_confirmation')
  if (stage === 'extracting') return t('plugin.task_stage_extracting')
  return t('pluginStore.install_stage_' + (stage === 'installing_dependencies' ? 'dependencies' : stage))
}

function scheduleTaskPoll(delay = 1500) {
  if (!taskQueueMounted) return
  if (taskPollTimer) clearTimeout(taskPollTimer)
  taskPollTimer = setTimeout(() => {
    taskPollTimer = null
    void refreshPluginTasks()
  }, delay)
}

async function dismissTaskQueue() {
  if (clearingPluginTasks.value) return
  clearingPluginTasks.value = true
  const revision = ++taskQueueRevision
  try {
    const response = await clearFinishedPluginTasks()
    if (!taskQueueMounted) return
    if (revision !== taskQueueRevision) return
    pluginTasks.value = response.data
    taskQueueLoadError.value = false
    taskQueueDismissed.value = !response.data.some(task => ['queued', 'running'].includes(task.status))
  } catch {
    if (taskQueueMounted) notify(t('plugin.task_queue_clear_failed'), 'error')
  } finally {
    clearingPluginTasks.value = false
    scheduleTaskPoll(0)
  }
}

async function refreshPluginTasks() {
  if (!taskQueueMounted) return
  if (refreshingPluginTasks.value || clearingPluginTasks.value) {
    scheduleTaskPoll()
    return
  }
  refreshingPluginTasks.value = true
  try {
    const revision = taskQueueRevision
    const response = await getPluginTasks()
    if (!taskQueueMounted) return
    if (revision !== taskQueueRevision) {
      scheduleTaskPoll(0)
      return
    }
    const previous = new Map(pluginTasks.value.map(task => [task.task_id, task.status]))
    const activeTasks = pluginTasks.value.filter(task => ['queued', 'running'].includes(task.status))
    const wasActive = activeTasks.length > 0
    const lostTasks = activeTasks.some(task => !response.data.some(item => item.task_id === task.task_id))
    pluginTasks.value = response.data
    taskQueueLoadError.value = false
    taskPollFailures = 0
    const finishedTasks = response.data.filter(task =>
      ['completed', 'failed'].includes(task.status) && previous.has(task.task_id) && previous.get(task.task_id) !== task.status,
    )
    if (lostTasks || finishedTasks.length) {
      await loadPlugins()
      const selected = selectedPlugin.value
      if (taskQueueMounted && pluginDetailsVisible.value && selected && selectedInstalledPlugin.value
        && finishedTasks.some(task => task.status === 'completed'
          && (task.plugin_id ?? storeTaskItem(task)?.id) === selected.id)) {
        void loadPluginDetailsContent()
      }
      for (const task of response.data.filter(task => task.status === 'completed')) {
        if (task.operation === 'update' && task.plugin_id && pluginUpdates.value.get(task.plugin_id)?.commit_sha === task.commit_sha) {
          pluginUpdates.value.delete(task.plugin_id)
        }
      }
    }
    if (response.data.some(task => ['queued', 'running'].includes(task.status))) {
      scheduleTaskPoll()
    } else if (wasActive) {
      void handleCheckUpdates(true)
      if (activeTab.value === 'pluginStore') void fetchStorePlugins()
      notify(t(lostTasks ? 'plugin.task_queue_reset' : 'plugin.task_queue_finished'), lostTasks ? 'error' : 'success')
    }
  } catch {
    taskQueueLoadError.value = true
    taskPollFailures += 1
    scheduleTaskPoll(Math.min(30000, 1500 * 2 ** Math.min(taskPollFailures, 5)))
  } finally {
    refreshingPluginTasks.value = false
  }
}

const answeringVersionWarning = ref(false)
const selectedWarnings = ref<string[]>([])
const versionWarnings = computed(() => {
  // Wait for the worker to finish checking the rest of the queue.
  if (pluginTasks.value.some(task => ['queued', 'running'].includes(task.status) && !task.confirmation_id)) return []
  return pluginTasks.value.filter((task): task is PluginTask & { confirmation_id: string } => !!task.confirmation_id)
})
const mixedOperations = computed(() => versionWarnings.value.some(task => task.operation !== versionWarnings.value[0]?.operation))
const versionAction = computed(() => {
  if (mixedOperations.value) return 'plugin.continue_anyway'
  return versionWarnings.value[0]?.operation === 'update' ? 'plugin.update_anyway' : 'plugin.install_anyway'
})

watch(versionWarnings, tasks => {
  const ids = new Set(tasks.map(task => task.confirmation_id))
  selectedWarnings.value = selectedWarnings.value.filter(id => ids.has(id))
})

async function answerVersionWarning(approved: boolean) {
  if (answeringVersionWarning.value || !versionWarnings.value.length) return
  answeringVersionWarning.value = true
  const selected = new Set(approved ? selectedWarnings.value : [])
  try {
    const results = await Promise.allSettled(versionWarnings.value.map(task =>
      selected.has(task.confirmation_id)
        ? confirmPluginTask(task.task_id, task.confirmation_id)
        : cancelPluginTask(task.task_id),
    ))
    acceptPluginTasks(results.flatMap(result => result.status === 'fulfilled' ? [result.value.data] : []))
    if (results.some(result => result.status === 'rejected')) {
      notify(t('plugin.version_action_failed'), 'error')
    }
  } finally {
    answeringVersionWarning.value = false
  }
}

async function cancelQueuedTask(task: PluginTask) {
  try {
    const response = await cancelPluginTask(task.task_id)
    taskQueueRevision += 1
    pluginTasks.value = pluginTasks.value.map(item => item.task_id === task.task_id ? response.data : item)
  } catch {
    notify(t('plugin.task_cancel_failed'), 'error')
  } finally {
    scheduleTaskPoll(0)
  }
}

// Auto-poll while any enabled plugin is in a transient state
const hasTransientPlugins = computed(() =>
  plugins.value.some(p => p.enabled && ['installing', 'loading'].includes(p.status || ''))
)
let pluginPollTimer: ReturnType<typeof setInterval> | null = null

watch(hasTransientPlugins, (hasTransient) => {
  if (hasTransient && !pluginPollTimer) {
    pluginPollTimer = setInterval(async () => {
      try {
        const res = await getPlugins()
        if (Array.isArray(res.data)) {
          plugins.value = res.data
          pluginMenuStore.syncMenus(plugins.value)
        }
      } catch { /* keep stale data during poll */ }
    }, 5000)
  } else if (!hasTransient && pluginPollTimer) {
    clearInterval(pluginPollTimer)
    pluginPollTimer = null
  }
})

onUnmounted(() => {
  taskQueueMounted = false
  if (taskPollTimer) clearTimeout(taskPollTimer)
  if (pluginPollTimer) {
    clearInterval(pluginPollTimer)
    pluginPollTimer = null
  }
})

async function loadMcpServers() {
  try {
    const res = await getMcpServers()
    mcpServers.value = Array.isArray(res.data) ? res.data : []
    mcpServersError.value = null
  } catch (e: any) {
    mcpServers.value = []
    mcpServersError.value = e?.message || t('plugin.mcp_load_failed')
    notify(mcpServersError.value!, 'error')
  }
}

async function togglePlugin(plugin: PluginItem) {
  try {
    await apiTogglePlugin(plugin.id, !plugin.enabled)
    notify(t('plugin.toggle_success'), 'success')
  } catch {
    notify(t('plugin.toggle_failed'), 'error')
  } finally {
    // Always resync so the switch reflects the backend's view, even if the
    // call failed half-way and we can't be sure which side of the toggle
    // actually took effect.
    await loadPlugins()
  }
}

function handleDeletePlugin(id: string) {
  isUninstallConfirm.value = true
  uninstallDeleteConfig.value = false
  uninstallDeleteData.value = false
  openConfirm(
    t('plugin.uninstall'),
    t('plugin.uninstall_confirm'),
    t('plugin.uninstall'),
    async () => {
      try {
        await deletePlugin(id, {
          deleteConfig: uninstallDeleteConfig.value,
          deleteData: uninstallDeleteData.value,
        })
        plugins.value = plugins.value.filter(plugin => plugin.id !== id)
        pluginUpdates.value.delete(id)
        for (const item of storePlugins.value) {
          if (item.id === id) item.installed = false
        }
        notify(t('plugin.uninstall_success'), 'success')
        await loadPlugins()
      } catch {
        notify(t('plugin.uninstall_failed'), 'error')
      }
    }
  )
}

async function handleReloadPlugin(plugin: PluginItem) {
  reloadingPlugins.value.add(plugin.id)
  try {
    const res = await apiReloadPlugin(plugin.id)
    if (res.data.reloaded) {
      notify(t('plugin.reload_success'), 'success')
    } else {
      notify(t('plugin.reload_failed') + ': ' + (res.data.error || ''), 'error')
    }
    await loadPlugins()
  } catch {
    notify(t('plugin.reload_failed'), 'error')
  } finally {
    reloadingPlugins.value.delete(plugin.id)
  }
}

async function openPluginConfig(plugin: PluginItem) {
  configPluginId.value = plugin.id
  configPluginName.value = localize(plugin, 'display_name', plugin.name || plugin.id)
  pluginConfigSchema.value = null
  pluginConfigValues.value = {}
  configLoading.value = true
  pluginConfigVisible.value = true
  try {
    const res = await getPluginConfig(plugin.id)
    pluginConfigSchema.value = res.data.schema || null
    pluginConfigValues.value = res.data.config || {}
  } catch {
    notify(t('plugin.config_load_failed'), 'error')
    pluginConfigVisible.value = false
    pluginConfigSchema.value = null
    pluginConfigValues.value = {}
  } finally {
    configLoading.value = false
  }
}

async function savePluginConfig() {
  // Guard: the "no_config" placeholder leaves pluginConfigValues empty.
  // Posting {} back would wipe any legitimately-managed config for a plugin
  // that has no schema, so refuse to save instead of overwriting.
  if (!hasPluginConfigFields.value) return
  const validateRes = configFormRef.value?.validate()
  if (validateRes && !validateRes.valid) {
    notify(validateRes.message!, 'error')
    return
  }
  savingConfig.value = true
  try {
    await updatePluginConfig(configPluginId.value, { config: pluginConfigValues.value })
    notify(t('plugin.config_saved'), 'success')
    pluginConfigVisible.value = false
  } catch {
    notify(t('plugin.config_save_failed'), 'error')
  } finally {
    savingConfig.value = false
  }
}

// Upload file is now bound directly via v-model on FileDropzone

// Modal preserves its child state across closes; reset the form before
// opening so the user never sees stale data.
function resetInstallForm() {
  installForm.value = { repo_url: '' }
  uploadFile.value = null
  installDropzoneRef.value?.reset()
  installTab.value = 'github'
}

function openInstallDialog() {
  resetInstallForm()
  installDialogVisible.value = true
}

function openSkillsUploadDialog() {
  skillUploadFile.value = null
  skillsDropzoneRef.value?.reset()
  skillsUploadVisible.value = true
}

async function handleInstall() {
  installing.value = true
  try {
    if (installTab.value === 'github') {
      const repoUrl = installForm.value.repo_url?.trim()
      if (!repoUrl) {
        notify(t('plugin.repo_url_required'), 'error')
        installing.value = false
        return
      }
      const response = await enqueueGithubInstall({ repo_url: repoUrl })
      acceptPluginTasks([response.data])
    } else {
      if (!uploadFile.value) {
        notify(t('plugin.file_required'), 'error')
        installing.value = false
        return
      }
      const response = await enqueueUploadInstall(uploadFile.value)
      acceptPluginTasks([response.data])
      uploadFile.value = null
    }
    installDialogVisible.value = false
    notify(t('plugin.task_queued'), 'success')
  } catch (e: any) {
    if (e?.response?.status === 409) {
      notify(e?.response?.data?.detail || t('plugin.install_failed'), 'error')
    } else {
      notify(t('plugin.install_failed'), 'error')
    }
  } finally {
    installing.value = false
  }
}

async function toggleMcp(server: McpServerItem) {
  try {
    await toggleMcpServer(server.id, !server.enabled)
    notify(t('plugin.mcp_toggle_success'), 'success')
  } catch (e: any) {
    const detail = e?.response?.data?.detail
    notify(detail ? `${t('plugin.mcp_toggle_failed')}: ${detail}` : t('plugin.mcp_toggle_failed'), 'error')
  } finally {
    await loadMcpServers()
  }
}

async function openMcpTools(server: McpServerItem) {
  selectedMcpServer.value = server
  mcpTools.value = []
  mcpToolsError.value = null
  mcpToolsDialogVisible.value = true
  mcpToolsLoading.value = true

  try {
    const res = await getMcpServerTools(server.id)
    if (selectedMcpServer.value?.id === server.id) {
      mcpTools.value = Array.isArray(res.data) ? res.data : []
    }
  } catch (e: any) {
    if (selectedMcpServer.value?.id === server.id) {
      const detail = e?.response?.data?.detail
      mcpToolsError.value = detail ? `${t('plugin.mcp_tools_load_failed')}: ${detail}` : t('plugin.mcp_tools_load_failed')
    }
  } finally {
    if (selectedMcpServer.value?.id === server.id) {
      mcpToolsLoading.value = false
    }
  }
}

const mcpToolPending = ref<Set<string>>(new Set())

async function toggleMcpToolItem(tool: McpToolItem) {
  if (!selectedMcpServer.value || mcpToolPending.value.has(tool.name)) return
  const serverId = selectedMcpServer.value.id
  const previous = tool.enabled
  tool.enabled = !previous
  mcpToolPending.value.add(tool.name)
  try {
    await toggleMcpTool(serverId, tool.name, !previous)
  } catch (e: any) {
    tool.enabled = previous
    const detail = e?.response?.data?.detail
    notify(detail ? `${t('plugin.mcp_tool_toggle_failed')}: ${detail}` : t('plugin.mcp_tool_toggle_failed'), 'error')
  } finally {
    mcpToolPending.value.delete(tool.name)
  }
}

function openMcpCreate() {
  mcpEditMode.value = false
  mcpEditId.value = null
  mcpForm.value = { name: '', description: '' }
  mcpTemplate.value = 'stdio'
  applyMcpTemplate()
  mcpDialogVisible.value = true
}

function getMcpTemplate(config: Record<string, unknown>): McpTemplate {
  if (config.type === 'sse' || config.type === 'streamable_http' || config.type === 'stdio') {
    return config.type
  }
  if (typeof config.url === 'string') {
    return config.url.endsWith('/sse') ? 'sse' : 'streamable_http'
  }
  return 'stdio'
}

function applyMcpTemplate() {
  mcpConfigJson.value = JSON.stringify(mcpTemplates[mcpTemplate.value], null, 2)
}

function onMcpTemplateChange(template: string) {
  if (template !== 'stdio' && template !== 'sse' && template !== 'streamable_http') return
  mcpTemplate.value = template
  applyMcpTemplate()
}

async function openMcpEdit(server: McpServerItem) {
  try {
    const res = await getMcpServerConfig(server.id)
    const config = res.data?.config ?? {}
    mcpEditMode.value = true
    mcpEditId.value = server.id
    mcpForm.value = { name: res.data?.name || server.name, description: res.data?.description || server.description || '' }
    mcpTemplate.value = getMcpTemplate(config)
    mcpConfigJson.value = JSON.stringify(config, null, 2)
    mcpDialogVisible.value = true
  } catch (e: any) {
    // Abort opening the editor — a lossy fallback built from list fields
    // would silently overwrite the real config if the user hits Save. Use
    // the load-specific key so the toast isn't misleading (the user never
    // tried to save anything).
    const detail = e?.response?.data?.detail
    notify(detail ? `${t('plugin.mcp_config_load_failed')}: ${detail}` : t('plugin.mcp_config_load_failed'), 'error')
  }
}

let mcpSaving = false

async function saveMcpForm() {
  if (mcpSaving) return
  if (!mcpForm.value.name?.trim()) {
    notify(t('plugin.mcp_name_required'), 'error')
    return
  }
  mcpSaving = true
  savingMcp.value = true
  let config: any
  try {
    config = JSON.parse(mcpConfigJson.value)
  } catch {
    notify(t('plugin.mcp_invalid_json'), 'error')
    savingMcp.value = false
    mcpSaving = false
    return
  }
  // Backend expects a JSON object; reject arrays, null, and primitives up
  // front so the user sees the same error as the catch branch instead of a
  // 400 from the server.
  if (config === null || typeof config !== 'object' || Array.isArray(config)) {
    notify(t('plugin.mcp_invalid_json'), 'error')
    savingMcp.value = false
    mcpSaving = false
    return
  }
  try {
    if (mcpEditMode.value && mcpEditId.value) {
      await updateMcpServerConfig(mcpEditId.value, { name: mcpForm.value.name, description: mcpForm.value.description, config })
    } else {
      await createMcpServer({ name: mcpForm.value.name, description: mcpForm.value.description, config })
    }
    mcpDialogVisible.value = false
    notify(t('plugin.mcp_save_success'), 'success')
    await loadMcpServers()
  } catch (e: any) {
    const detail = e?.response?.data?.detail
    notify(detail ? `${t('plugin.mcp_save_failed')}: ${detail}` : t('plugin.mcp_save_failed'), 'error')
  } finally {
    savingMcp.value = false
    mcpSaving = false
  }
}

function handleDeleteMcp(id: string) {
  openConfirm(
    t('plugin.mcp_delete'),
    t('plugin.mcp_delete_confirm'),
    t('plugin.mcp_delete'),
    async () => {
      try {
        await deleteMcpServer(id)
        notify(t('plugin.mcp_delete_success'), 'success')
        await loadMcpServers()
      } catch (e: any) {
        const detail = e?.response?.data?.detail
        notify(detail ? `${t('plugin.mcp_delete_failed')}: ${detail}` : t('plugin.mcp_delete_failed'), 'error')
      }
    }
  )
}

async function loadSkills() {
  try {
    const res = await getSkills()
    skills.value = Array.isArray(res.data) ? res.data : []
    skillsError.value = null
  } catch (e: any) {
    skills.value = []
    skillsError.value = e?.message || t('plugin.skills_load_failed')
    notify(skillsError.value!, 'error')
  }
}

function openSkillDetails(skill: SkillItem) {
  selectedSkill.value = skill
  skillDetailsVisible.value = true
}

function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return '0 B'
  const units = ['B', 'KB', 'MB', 'GB']
  const index = Math.min(Math.floor(Math.log(bytes) / Math.log(1024)), units.length - 1)
  return `${(bytes / Math.pow(1024, index)).toFixed(index === 0 ? 0 : 2)} ${units[index]}`
}

async function handleExportSkill(skill: any) {
  try {
    const response = await apiExportSkill(skill.id)
    const blobUrl = URL.createObjectURL(response.data)
    const link = document.createElement('a')
    link.href = blobUrl
    link.download = `${skill.id}.zip`
    link.click()
    URL.revokeObjectURL(blobUrl)
    notify(t('plugin.skills_export_success'), 'success')
  } catch {
    notify(t('plugin.skills_export_error'), 'error')
  }
}

function handleDeleteSkill(skill: any) {
  openConfirm(
    t('plugin.skills_delete'),
    t('plugin.skills_delete_confirm', { name: skill.name || skill.id }),
    t('plugin.skills_delete'),
    async () => {
      try {
        await apiDeleteSkill(skill.id)
        notify(t('plugin.skills_delete_success'), 'success')
        await loadSkills()
      } catch (e: any) {
        const detail = e?.response?.data?.detail
        notify(detail ? `${t('plugin.skills_delete_error')}: ${detail}` : t('plugin.skills_delete_error'), 'error')
      }
    },
  )
}

async function toggleSkillItem(skill: any) {
  try {
    await apiToggleSkill(skill.id, !skill.enabled)
    notify(t('plugin.skills_toggle_success'), 'success')
  } catch {
    notify(t('plugin.skills_toggle_error'), 'error')
  } finally {
    await loadSkills()
  }
}

async function refreshSkillList() {
  try {
    await apiRefreshSkills()
    notify(t('plugin.skills_refresh_success'), 'success')
    await loadSkills()
  } catch {
    notify(t('plugin.skills_refresh_error'), 'error')
  }
}

// Skill upload file is now bound directly via v-model on FileDropzone

async function handleSkillUpload() {
  if (!skillUploadFile.value) {
    notify(t('plugin.skills_upload_no_file'), 'error')
    return
  }
  uploadingSkill.value = true
  try {
    await apiUploadSkill(skillUploadFile.value)
    skillsUploadVisible.value = false
    notify(t('plugin.skills_upload_success'), 'success')
    await loadSkills()
  } catch (e: any) {
    const msg = e?.response?.data?.detail || e?.message || ''
    notify(`${t('plugin.skills_upload_error')}${msg ? ': ' + msg : ''}`, 'error')
  } finally {
    uploadingSkill.value = false
    skillUploadFile.value = null
    skillsDropzoneRef.value?.reset()
  }
}

// Scope
let scopeLoadId = 0

watch(activeTab, (tab) => {
  if (tab === 'scope') void loadScope()
})

async function loadScope() {
  const loadId = ++scopeLoadId
  scopeLoading.value = true
  scopeError.value = null
  try {
    const { data } = await getScope()
    if (loadId !== scopeLoadId) return
    scopeSessions.value = Array.isArray(data.sessions) ? data.sessions : []
    const mcp = Array.isArray(data.mcp_servers) ? data.mcp_servers : []
    const skills = Array.isArray(data.skills) ? data.skills : []
    const subagents = Array.isArray(data.subagent_presets) ? data.subagent_presets : []
    scopeResources.value = {
      mcp: buildScopeResources(mcp, data.mcp_scopes ?? {}),
      skill: buildScopeResources(
        skills.map(({ name }) => ({ id: name, name })),
        data.skill_scopes ?? {},
      ),
      subagent: buildScopeResources(subagents, data.subagent_scopes ?? {}),
    }
  } catch {
    if (loadId === scopeLoadId) scopeError.value = t('plugin.scope_load_failed')
  } finally {
    if (loadId === scopeLoadId) scopeLoading.value = false
  }
}

function buildScopeResources(
  items: { id: string; name: string }[],
  scopes: Record<string, ScopeEntry>,
): ScopeResource[] {
  return items.map(({ id, name }) => {
    const entry = scopes[id]
    if (entry && 'allow' in entry) {
      return { id, name, mode: 'allow', sessions: new Set(entry.allow) }
    }
    if (entry && 'deny' in entry) {
      return { id, name, mode: 'deny', sessions: new Set(entry.deny) }
    }
    return { id, name, mode: 'global', sessions: new Set() }
  })
}

function onScopeModeChange(resource: ScopeResource, mode: ScopeMode) {
  resource.mode = mode
  if (mode === 'global') {
    resource.sessions.clear()
  }
}

function onScopeSessionToggle(resource: ScopeResource, sessionId: string) {
  if (resource.sessions.has(sessionId)) {
    resource.sessions.delete(sessionId)
  } else {
    resource.sessions.add(sessionId)
  }
}

function buildScopePayload(resources: ScopeResource[], keepEmptyRules = false): Record<string, ScopeEntry> {
  const entries: [string, ScopeEntry][] = []
  for (const { id, mode, sessions } of resources) {
    if (mode === 'global' || (!keepEmptyRules && sessions.size === 0)) continue
    entries.push([id, mode === 'allow' ? { allow: [...sessions] } : { deny: [...sessions] }])
  }
  return Object.fromEntries(entries)
}

async function saveScope() {
  savingScope.value = true
  try {
    await updateScope({
      mcp_scopes: buildScopePayload(scopeResources.value.mcp),
      skill_scopes: buildScopePayload(scopeResources.value.skill),
      subagent_scopes: buildScopePayload(scopeResources.value.subagent, true),
    })
    notify(t('plugin.scope_save_success'), 'success')
    await loadScope()
  } catch (e: any) {
    const msg = e?.response?.data?.detail || e?.message || ''
    notify(`${t('plugin.scope_save_failed')}${msg ? ': ' + msg : ''}`, 'error')
  } finally {
    savingScope.value = false
  }
}

const pluginsSearchTerm = ref('')

// Plugin Store
const pluginSources = ref<PluginStoreSource[]>([])
const currentStoreSource = ref<PluginStoreSource | null>(null)
const storePlugins = ref<PluginStoreItem[]>([])
const storeLoading = ref(false)
const storeError = ref<string | null>(null)
const storeInstallVisible = ref(false)
const storeInstallTarget = ref<PluginStoreItem | null>(null)
const storeInstallTaskId = ref<string | null>(null)
const storeInstallTask = computed(() => pluginTasks.value.find(task => task.task_id === storeInstallTaskId.value) || null)
const storeInstallPending = computed(() => !!storeInstallTask.value && ['queued', 'running'].includes(storeInstallTask.value.status))
const storeInstallStageLabel = computed(() => {
  const stage = storeInstallTask.value?.stage
  return stage ? taskStageLabel(stage) : ''
})

function storeTaskItem(task: PluginTask): PluginStoreItem | undefined {
  if (task.operation !== 'install' || !task.repo_url) return undefined
  const candidates = storeInstallTarget.value ? [storeInstallTarget.value, ...storePlugins.value] : storePlugins.value
  return candidates.find(item => item.repo?.trim().replace(/\/+$/, '') === task.repo_url)
}

function viewStoreInstallTask(task: PluginTask) {
  const item = storeTaskItem(task)
  if (!item) return
  storeInstallTarget.value = item
  storeInstallTaskId.value = task.task_id
  storeInstallVisible.value = true
}

async function cancelStoreInstall() {
  const task = storeInstallTask.value
  if (task) await cancelQueuedTask(task)
}

function pendingStoreInstall(item: PluginStoreItem): boolean {
  const repo = item.repo?.trim().replace(/\/+$/, '')
  return pluginTasks.value.some(task => task.operation === 'install' && task.repo_url === repo
    && ['queued', 'running'].includes(task.status))
}

const storeInstallIcon = computed(() => {
  const item = storeInstallTarget.value
  return isDark.value ? item?.icon_dark || item?.icon : item?.icon || null
})
const storeInstallRepo = computed(() => {
  const repo = storeInstallTarget.value?.repo
  if (!repo) return null
  try {
    const url = new URL(repo)
    return ['http:', 'https:'].includes(url.protocol) ? url.toString() : null
  } catch {
    return null
  }
})
const sourceManageVisible = ref(false)
const showSourceForm = ref(false)
const addingSource = ref(false)
const sourceNameInput = ref<InstanceType<typeof UiInput>>()
const addSourceButton = ref<HTMLButtonElement>()
const newSourceName = ref('')
const newSourceUrl = ref('')
const storeSearchTerm = ref('')
const storeCategory = ref('all')
const storeSort = ref('stars')
const STORE_PAGE_SIZE = 12
const storePage = ref(1)

const storeCategoryOptions = computed(() => {
  const categories = new Map<string, PluginStoreItem>()
  for (const item of storePlugins.value) {
    const category = item.category?.trim()
    if (category && !categories.has(category)) categories.set(category, item)
  }
  return [
    { value: 'all', label: t('pluginStore.all_categories') },
    ...Array.from(categories.entries())
      .sort(([left], [right]) => left.localeCompare(right))
      .map(([category, item]) => ({ value: category, label: storeCategoryName(item) })),
  ]
})

const storeSortOptions = computed(() => [
  { value: 'stars', label: t('pluginStore.sort_most_starred') },
  { value: 'updated', label: t('pluginStore.sort_recently_updated') },
  { value: 'name', label: t('pluginStore.sort_name') },
])

const filteredPlugins = computed(() => {
  const q = pluginsSearchTerm.value.trim().toLowerCase()
  const filtered = !q
    ? [...plugins.value]
    : plugins.value.filter(p => {
        const name = (localize(p, 'display_name', p.name) || '').toLowerCase()
        const desc = (localize(p, 'description', p.description) || '').toLowerCase()
        const author = (p.author || '').toLowerCase()
        const id = p.id.toLowerCase()
        const tags = (p.tags || []).join(' ').toLowerCase()
        return name.includes(q) || desc.includes(q) || author.includes(q) || id.includes(q) || tags.includes(q)
      })

  // Built-in plugins stay grouped ahead of user plugins; each group is ordered by name.
  return filtered.sort((a, b) => {
    const builtinDiff = Number(Boolean(b.builtin)) - Number(Boolean(a.builtin))
    if (builtinDiff !== 0) return builtinDiff
    return storePluginName(a).localeCompare(storePluginName(b)) || a.id.localeCompare(b.id)
  })
})

const filteredStorePlugins = computed(() => {
  const q = storeSearchTerm.value.trim().toLowerCase()
  const filtered = storePlugins.value.filter(item => {
    if (storeCategory.value !== 'all' && item.category?.trim() !== storeCategory.value) return false
    if (!q) return true
    const name = (localize(item, 'display_name', item.name) || '').toLowerCase()
    const desc = (localize(item, 'description', item.description) || '').toLowerCase()
    const author = (item.author || '').toLowerCase()
    const id = item.id.toLowerCase()
    const tags = (item.tags || []).join(' ').toLowerCase()
    return name.includes(q) || desc.includes(q) || author.includes(q) || id.includes(q) || tags.includes(q)
  })

  return [...filtered].sort((a, b) => {
    if (storeSort.value === 'name') {
      return storePluginName(a).localeCompare(storePluginName(b)) || a.id.localeCompare(b.id)
    }

    const valueA = storeSort.value === 'stars' ? Number(a.stars || 0) : storePluginUpdatedAt(a)
    const valueB = storeSort.value === 'stars' ? Number(b.stars || 0) : storePluginUpdatedAt(b)
    return valueB - valueA || storePluginName(a).localeCompare(storePluginName(b)) || a.id.localeCompare(b.id)
  })
})

const storeTotalPages = computed(() => Math.max(1, Math.ceil(filteredStorePlugins.value.length / STORE_PAGE_SIZE)))

const storePageNumbers = computed<(number | string)[]>(() => {
  const total = storeTotalPages.value
  const current = storePage.value
  if (total <= 7) return Array.from({ length: total }, (_, index) => index + 1)
  if (current <= 4) return [1, 2, 3, 4, 5, 'end-ellipsis', total]
  if (current >= total - 3) {
    return [1, 'start-ellipsis', total - 4, total - 3, total - 2, total - 1, total]
  }
  return [1, 'start-ellipsis', current - 1, current, current + 1, 'end-ellipsis', total]
})

const paginatedStorePlugins = computed(() => {
  const start = (storePage.value - 1) * STORE_PAGE_SIZE
  return filteredStorePlugins.value.slice(start, start + STORE_PAGE_SIZE)
})

watch([storeSearchTerm, storeCategory, storeSort], () => {
  storePage.value = 1
})

watch(storeTotalPages, totalPages => {
  if (storePage.value > totalPages) storePage.value = totalPages
})

function storePluginName(item: PluginStoreItem): string {
  return localize(item, 'display_name', item.name || item.id)
}

function storeCategoryName(item: {
  category?: string | null
  category_name?: string | null
  category_locales?: Record<string, Record<string, string>>
}): string {
  const category = item.category?.trim() || ''
  return localize(
    { name: item.category_name || category, locales: item.category_locales },
    'name',
    category,
  )
}

function storePluginUpdatedAt(item: PluginStoreItem): number {
  const value = item.updated_at
  const normalizeTimestamp = (timestamp: number) => timestamp < 100_000_000_000 ? timestamp * 1000 : timestamp
  if (typeof value === 'number') return Number.isFinite(value) ? normalizeTimestamp(value) : 0
  if (!value) return 0
  const numericValue = Number(value)
  if (Number.isFinite(numericValue)) return normalizeTimestamp(numericValue)
  const timestamp = Date.parse(value)
  return Number.isNaN(timestamp) ? 0 : timestamp
}

function isCurrentSource(src: PluginStoreSource): boolean {
  return currentStoreSource.value?.id === src.id
}

async function loadSourcesFromBackend() {
  try {
    const sources = await getSources()
    pluginSources.value = sources
    const current = sources.find(s => s.is_current) || null
    currentStoreSource.value = current
  } catch {
    pluginSources.value = []
    currentStoreSource.value = null
  }
}

async function toggleSourceForm(open: boolean) {
  showSourceForm.value = open
  newSourceName.value = ''
  newSourceUrl.value = ''
  await nextTick()
  if (open) sourceNameInput.value?.focus()
  else addSourceButton.value?.focus()
}

async function openSourceManage() {
  await loadSourcesFromBackend()
  showSourceForm.value = !pluginSources.value.length
  sourceManageVisible.value = true
  if (showSourceForm.value) await toggleSourceForm(true)
}

async function addNewSource() {
  const name = newSourceName.value.trim()
  const url = newSourceUrl.value.trim()
  if (addingSource.value || !name || !url) return
  addingSource.value = true
  try {
    const created = await apiAddSource(name, url)
    pluginSources.value.push(created)
    // If this is the first source, auto-select it
    if (!currentStoreSource.value) {
      await switchToSource(created)
    }
    await toggleSourceForm(false)
    notify(t('pluginStore.source_added'), 'success')
  } catch (e: any) {
    const msg = e?.response?.data?.detail || e?.message || ''
    notify(`${t('pluginStore.source_add_error')}${msg ? ': ' + msg : ''}`, 'error')
  } finally {
    addingSource.value = false
  }
}

async function removeSource(idx: number) {
  const removed = pluginSources.value[idx]
  try {
    await apiDeleteSource(removed.id)
    pluginSources.value.splice(idx, 1)
    if (removed && isCurrentSource(removed)) {
      const next = pluginSources.value.length > 0 ? pluginSources.value[0] : null
      if (next) {
        await apiSetCurrentSource(next.id)
        currentStoreSource.value = next
        await fetchStorePlugins()
      } else {
        currentStoreSource.value = null
        storePlugins.value = []
      }
    }
    notify(t('pluginStore.source_removed'), 'success')
  } catch (e: any) {
    const msg = e?.response?.data?.detail || e?.message || ''
    notify(`${t('pluginStore.source_remove_error')}${msg ? ': ' + msg : ''}`, 'error')
  }
}

async function switchToSource(src: PluginStoreSource) {
  try {
    await apiSetCurrentSource(src.id)
    currentStoreSource.value = src
    // Mark the is_current flag locally
    pluginSources.value.forEach(s => { s.is_current = s.id === src.id })
    sourceManageVisible.value = false
    notify(`${t('pluginStore.source_switched')}: ${src.name}`, 'success')
    await fetchStorePlugins()
  } catch (e: any) {
    const msg = e?.response?.data?.detail || e?.message || ''
    notify(`${t('pluginStore.source_switch_error')}${msg ? ': ' + msg : ''}`, 'error')
  }
}

async function fetchStorePlugins(forceRefresh: boolean = false) {
  if (!currentStoreSource.value) return
  storeLoading.value = true
  storeError.value = null
  try {
    const { items, usedCacheFallback, cacheFallbackStatus } = await fetchPluginsFromSource(currentStoreSource.value.id, forceRefresh)
    // Mark already-installed plugins
    const installedIds = new Set(plugins.value.map(p => p.id))
    storePlugins.value = items.map(item => ({
      ...item,
      installed: installedIds.has(item.id),
    }))

    storePage.value = 1
    if (storeCategory.value !== 'all' && !storePlugins.value.some(item => item.category?.trim() === storeCategory.value)) {
      storeCategory.value = 'all'
    }
    if (usedCacheFallback) {
      const errorMessage = cacheFallbackStatus === null
        ? ''
        : t('pluginStore.request_failed_status', { status: cacheFallbackStatus })
      notify(`${t('pluginStore.cache_fallback_warning')}${errorMessage ? ` ${errorMessage}` : ''}`, 'error')
    } else if (forceRefresh) {
      notify(t('pluginStore.refresh_success'), 'success')
    }
  } catch (e: any) {
    storePlugins.value = []
    storeError.value = e?.message || t('pluginStore.fetch_failed')
  } finally {
    storeLoading.value = false
  }
}

function handleStoreInstall(item: PluginStoreItem) {
  if (item.installed || pendingStoreInstall(item)) return
  storeInstallTarget.value = item
  storeInstallTaskId.value = null
  storeInstallVisible.value = true
}

async function startStoreInstall(item: PluginStoreItem | null, trackInModal = true) {
  if (!item?.repo || item.installed || installing.value || pendingStoreInstall(item)) return
  if (trackInModal && storeInstallTaskId.value) return
  installing.value = true
  try {
    const response = await enqueueGithubInstall({
      repo_url: item.repo,
      display_name: storePluginName(item),
      commit_sha: item.commit_sha,
    })
    acceptPluginTasks([response.data])
    if (trackInModal && storeInstallTarget.value === item && !storeInstallTaskId.value) {
      storeInstallTaskId.value = response.data.task_id
    }
    notify(t('plugin.task_queued'), 'success')
  } catch (e: any) {
    notify(e?.response?.data?.detail || t('pluginStore.install_failed'), 'error')
  } finally {
    installing.value = false
  }
}

function handleStoreUpdate(item: PluginStoreItem, requireConfirmation = true) {
  const plugin = plugins.value.find(p => p.id === item.id)
  if (!plugin) return
  handleUpdatePlugin(plugin, item.commit_sha, requireConfirmation)
}

onMounted(async () => {
  void refreshPluginTasks()
  await loadPlugins()
  loadMcpServers()
  loadSkills()
  // Plugin Store: load saved sources and current source from backend
  loadSourcesFromBackend().then(() => {
    if (currentStoreSource.value) {
      fetchStorePlugins()
    }
  })
  // Auto-check for plugin updates on page load (silent: no notification if none)
  handleCheckUpdates(true)
})
</script>

<style>
.plugin-store-select .custom-select-trigger {
  min-height: 34px;
  padding: 6px 12px;
}
</style>
