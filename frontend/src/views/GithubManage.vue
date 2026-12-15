<template>
  <div class="arl-page-container">
    <!-- 1. 吸顶 Hero 控制卡片：主域胶囊切换 + Token/额度状态 + 自动轮询 + 主操作 + 子页签 + 工具栏 -->
    <div ref="actionBarRef" class="arl-hero-card">
      <div class="arl-hero-unified-bar">
        <div class="arl-hero-left">
          <div class="arl-hero-title">
            <github-outlined class="hero-brand-icon" />
            <span>{{ pageText('pages.githubMonitoring') }}</span>
          </div>

          <div class="arl-capsule-switcher">
            <button
              type="button"
              class="arl-capsule-item"
              :class="{ 'is-active': mainTab === 'dlp' }"
              @click="switchMainTab('dlp')"
            >
              <safety-outlined />
              <span>{{ pageText('pages.codeLeakMonitoring') }}</span>
              <span v-if="findingsStats.pending > 0 || findingsStats.running_tasks > 0" class="arl-capsule-count">
                <span v-if="findingsStats.running_tasks > 0" class="arl-capsule-dot is-pulse"></span>
                {{ findingsStats.pending }}
              </span>
            </button>

            <button
              type="button"
              class="arl-capsule-item"
              :class="{ 'is-active': mainTab === 'ti' }"
              @click="switchMainTab('ti')"
            >
              <radar-chart-outlined />
              <span>{{ pageText('pages.threatIntelligence') }}</span>
              <span v-if="runningRadarCount > 0" class="arl-capsule-count">
                <span class="arl-capsule-dot is-pulse"></span>
                {{ runningRadarCount }}
              </span>
            </button>
          </div>
        </div>

        <div class="arl-hero-right">
          <!-- Token 与三桶配额胶囊 -->
          <div class="gh-token-pill-wrap">
            <a-popover placement="bottomRight" trigger="hover">
              <template #content>
                <div class="gh-token-popover">
                  <div class="gh-token-popover-summary">{{ tokenTooltipText }}</div>
                  <div v-if="tokenStatus.tokens.length > 0" class="gh-token-popover-list">
                    <div
                      v-for="(tk, idx) in tokenStatus.tokens"
                      :key="`${tk.mask}-${idx}`"
                      class="gh-token-popover-row"
                    >
                      <span class="gh-token-mask">{{ tk.mask }}</span>
                      <a-tag :color="tk.status === 'valid' ? 'success' : (tk.status === 'rate_limited' ? 'warning' : 'error')">
                        <template v-if="tk.code_search && tk.code_search.limit > 0">
                          Code {{ tk.code_search.remaining }}/{{ tk.code_search.limit }} · Core {{ tk.core?.remaining ?? 0 }}
                        </template>
                        <template v-else-if="tk.core">
                          Search {{ tk.search?.remaining ?? 0 }}/{{ tk.search?.limit ?? 30 }} · Core {{ tk.core?.remaining ?? 0 }}
                        </template>
                        <template v-else>{{ tk.msg || tk.status }}</template>
                      </a-tag>
                    </div>
                  </div>
                </div>
              </template>
              <a-tag
                :color="tokenTagColor"
                class="gh-token-pill"
                @click="goToGithubTokenConfig"
              >
                <key-outlined />
                <span>{{ tokenPillLabel }}</span>
              </a-tag>
            </a-popover>
            <a-tooltip :title="pageText('pages.githubRecheckToken')">
              <a-button type="text" size="small" :loading="tokenChecking" @click="fetchTokenStatus">
                <template #icon><reload-outlined /></template>
              </a-button>
            </a-tooltip>
          </div>

          <a-tooltip :title="pageText('pages.githubAutoPollTooltip')">
            <div class="gh-auto-poll">
              <a-switch v-model:checked="autoPollEnabled" size="small" />
              <span class="gh-auto-poll-label">{{ pageText('pages.githubAutoPollLabel') }}</span>
            </div>
          </a-tooltip>

          <a-button size="small" :loading="isRefreshingActive" @click="refreshActiveView">
            <template #icon><sync-outlined :spin="isRefreshingActive" /></template>
            {{ pageText('tasks.refresh') }}
          </a-button>

          <a-divider type="vertical" style="height: 18px; margin: 0 2px;" />

          <template v-if="mainTab === 'dlp'">
            <template v-if="activeTabDlp === 'scheduler'">
              <a-button type="primary" size="small" @click="openSchedulerAdd">
                <template #icon><plus-outlined /></template>
                {{ pageText('pages.addPolicy') }}
              </a-button>
            </template>
            <template v-else-if="activeTabDlp === 'task'">
              <a-button type="primary" size="small" @click="openTaskAdd">
                <template #icon><plus-outlined /></template>
                {{ pageText('pages.newOneTimeTask') }}
              </a-button>
            </template>
            <template v-else>
              <a-button size="small" @click="openSchedulerAdd">
                <template #icon><clock-circle-outlined /></template>
                {{ pageText('pages.addPolicy') }}
              </a-button>
              <a-button type="primary" size="small" @click="openTaskAdd">
                <template #icon><plus-outlined /></template>
                {{ pageText('pages.newOneTimeTask') }}
              </a-button>
            </template>
          </template>
          <template v-else>
            <a-button
              v-if="activeTabTi === 'tools_target'"
              type="primary"
              size="small"
              @click="openToolAdd"
            >
              <template #icon><plus-outlined /></template>
              {{ pageText('pages.monitorATool') }}
            </a-button>
            <a-button
              v-else-if="activeTabTi === 'hackers_target'"
              type="primary"
              size="small"
              @click="openHackerAdd"
            >
              <template #icon><plus-outlined /></template>
              {{ pageText('pages.monitorAResearcher') }}
            </a-button>
            <a-button
              v-else
              type="primary"
              size="small"
              :loading="cveRunLoading || cveConfig.is_running"
              @click="runCveOnce"
            >
              <template #icon><thunderbolt-outlined /></template>
              {{ cveConfig.is_running ? pageText('pages.scanningInTheBackground') : pageText('pages.scanOnceNow') }}
            </a-button>
          </template>
        </div>
      </div>

      <!-- 仅在 Token 未配置、失效、限流或网络异常时展开提示条 -->
      <a-alert
        v-if="showTokenWarningAlert"
        :type="tokenStatus.status === 'rate_limited' ? 'warning' : 'error'"
        show-icon
        class="gh-token-alert"
      >
        <template #message>
          <span>{{ pageText('pages.githubTokenStatus') }} {{ tokenStatus.msg }}</span>
          <a class="gh-settings-link" @click="goToGithubTokenConfig">{{ pageText('tasks.openSettings') }}</a>
        </template>
        <template #description>
          {{ pageText('pages.thisModuleUsesAGithubTokenForCodeLeak') }}
        </template>
      </a-alert>

      <!-- 二级视角页签 (.arl-detail-tabs) -->
      <a-tabs
        v-if="mainTab === 'dlp'"
        v-model:activeKey="activeTabDlp"
        type="card"
        size="small"
        class="arl-detail-tabs gh-sub-tabs"
      >
        <a-tab-pane key="findings">
          <template #tab>
            <span class="gh-tab-label">
              <span>{{ pageText('pages.githubFindingsOverview') }}</span>
              <span class="gh-tab-badge" :class="{ 'is-highlight': findingsStats.pending > 0 }">
                {{ findingsStats.pending }}
              </span>
            </span>
          </template>
        </a-tab-pane>
        <a-tab-pane key="scheduler">
          <template #tab>
            <span class="gh-tab-label">
              <span>{{ pageText('pages.githubPoliciesTab') }}</span>
              <span class="gh-tab-badge">{{ schedulerPagination.total }}</span>
            </span>
          </template>
        </a-tab-pane>
        <a-tab-pane key="task">
          <template #tab>
            <span class="gh-tab-label">
              <span>{{ pageText('pages.githubTasksTab') }}</span>
              <span class="gh-tab-badge" :class="{ 'is-running': findingsStats.running_tasks > 0 }">
                {{ taskPagination.total }}
              </span>
            </span>
          </template>
        </a-tab-pane>
      </a-tabs>

      <a-tabs
        v-else
        v-model:activeKey="activeTabTi"
        type="card"
        size="small"
        class="arl-detail-tabs gh-sub-tabs"
      >
        <a-tab-pane key="cve_history">
          <template #tab>
            <span class="gh-tab-label">
              <span>{{ pageText('pages.cveMonitoring') }}</span>
              <span class="gh-tab-badge">{{ cveAllTotal }}</span>
            </span>
          </template>
        </a-tab-pane>
        <a-tab-pane key="tools_target">
          <template #tab>
            <span class="gh-tab-label">
              <span>{{ pageText('pages.securityToolTracking') }}</span>
              <span class="gh-tab-badge">{{ toolsData.length }}</span>
            </span>
          </template>
        </a-tab-pane>
        <a-tab-pane key="hackers_target">
          <template #tab>
            <span class="gh-tab-label">
              <span>{{ pageText('pages.researcherActivity') }}</span>
              <span class="gh-tab-badge">{{ hackersData.length }}</span>
            </span>
          </template>
        </a-tab-pane>
      </a-tabs>

      <!-- 三级：当前子页签紧凑工具栏 (.arl-toolbar-row) -->
      <!-- 1. 泄露命中总览工具栏 -->
      <div v-if="mainTab === 'dlp' && activeTabDlp === 'findings'" class="gh-findings-toolbar-wrap">
        <div class="arl-toolbar-row">
          <div class="arl-filter-group">
            <a-radio-group
              v-model:value="findingsQuickFilter"
              size="small"
              button-style="solid"
              @change="onFindingsQuickFilterChange"
            >
              <a-radio-button value="all">{{ pageText('pages.githubTriageAll') }} ({{ findingsStats.total }})</a-radio-button>
              <a-radio-button value="pending">{{ pageText('pages.githubTriagePending') }} ({{ findingsStats.pending }})</a-radio-button>
              <a-radio-button value="confirmed">{{ pageText('pages.githubTriageConfirmed') }} ({{ findingsStats.confirmed }})</a-radio-button>
              <a-radio-button value="false_positive">{{ pageText('pages.githubTriageFalsePositive') }} ({{ findingsStats.false_positive }})</a-radio-button>
              <a-radio-button value="ignored">{{ pageText('pages.githubTriageIgnoredView') }}</a-radio-button>
            </a-radio-group>

            <a-input
              v-model:value="findingsSearchForm.repo_full_name"
              :placeholder="pageText('pages.repositoryEGUserRepo')"
              size="small"
              class="gh-width-170"
              allowClear
              @pressEnter="onFindingsSearch"
            >
              <template #prefix><search-outlined class="gh-input-icon" /></template>
            </a-input>

            <a-button
              size="small"
              :type="findingsAdvancedFilterOpen ? 'primary' : 'default'"
              :ghost="findingsAdvancedFilterOpen"
              @click="findingsAdvancedFilterOpen = !findingsAdvancedFilterOpen"
            >
              <template #icon><filter-outlined /></template>
              {{ findingsAdvancedFilterOpen ? pageText('tasks.hideFilters') : pageText('tasks.advancedFilters') }}
              <a-badge
                v-if="findingsAdvancedFilterCount > 0"
                :count="findingsAdvancedFilterCount"
                :number-style="{ backgroundColor: 'var(--arl-theme-color)', marginLeft: '4px', fontSize: '10px' }"
              />
            </a-button>

            <a-button size="small" @click="resetFindingsSearch">
              <template #icon><undo-outlined /></template>
              {{ pageText('assets.reset') }}
            </a-button>

            <a-tag
              v-if="findingsSourceLabel"
              color="blue"
              closable
              @close="clearFindingsSourceContext"
            >
              {{ pageText('pages.githubFilterBySourceCleared', { name: findingsSourceLabel }) }}
            </a-tag>
          </div>

          <div class="arl-actions-group">
            <a-radio-group
              v-model:value="findingsGroupMode"
              size="small"
              @change="onFindingsGroupModeChange"
            >
              <a-radio-button value="flat">{{ pageText('pages.githubViewFlat') }}</a-radio-button>
              <a-radio-button value="repo">{{ pageText('pages.githubViewRepo') }}</a-radio-button>
            </a-radio-group>

            <a-button size="small" @click="openIgnoredReposDrawer">
              <template #icon><eye-invisible-outlined /></template>
              {{ pageText('pages.githubIgnoredRepoManage', { count: findingsStats.ignored_repos || 0 }) }}
            </a-button>

            <a-dropdown>
              <a-button size="small" :loading="findingsExportLoading">
                <template #icon><download-outlined /></template>
                {{ pageText('pages.export') }}
                <down-outlined />
              </a-button>
              <template #overlay>
                <a-menu @click="({ key }) => handleExportFindings(key)">
                  <a-menu-item key="csv">{{ pageText('pages.githubExportCsv') }}</a-menu-item>
                  <a-menu-item key="json">{{ pageText('pages.githubExportJson') }}</a-menu-item>
                </a-menu>
              </template>
            </a-dropdown>
          </div>
        </div>

        <div v-show="findingsAdvancedFilterOpen" class="gh-advanced-filter-row">
          <a-select
            v-model:value="findingsSearchForm.source_type"
            size="small"
            class="gh-width-120"
            @change="onFindingsSearch"
          >
            <a-select-option value="all">{{ pageText('pages.githubSourceAll') }}</a-select-option>
            <a-select-option value="task">{{ pageText('pages.githubSourceManual') }}</a-select-option>
            <a-select-option value="scheduler">{{ pageText('pages.githubSourceScheduler') }}</a-select-option>
          </a-select>

          <a-select
            v-model:value="findingsSearchForm.channel"
            size="small"
            class="gh-width-120"
            allowClear
            :placeholder="pageText('pages.githubChannelAll')"
            @change="onFindingsSearch"
          >
            <a-select-option v-for="ch in githubChannelsList" :key="ch.id" :value="ch.id">
              {{ pageText(ch.labelKey) }}
            </a-select-option>
          </a-select>

          <a-select
            v-model:value="findingsSearchForm.risk_level"
            size="small"
            class="gh-width-120"
            allowClear
            :placeholder="pageText('pages.githubRiskAll')"
            @change="onFindingsSearch"
          >
            <a-select-option value="high">{{ pageText('pages.githubRiskHigh') }} ({{ findingsStats.high_risk || 0 }})</a-select-option>
            <a-select-option value="medium">{{ pageText('pages.githubRiskMedium') }} ({{ findingsStats.medium_risk || 0 }})</a-select-option>
            <a-select-option value="low">{{ pageText('pages.githubRiskLow') }}</a-select-option>
          </a-select>

          <a-select
            v-model:value="findingsSearchForm.sort_by"
            size="small"
            class="gh-width-120"
            @change="onFindingsSearch"
          >
            <a-select-option value="latest">{{ pageText('pages.githubSortLatest') }}</a-select-option>
            <a-select-option value="risk">{{ pageText('pages.githubSortRisk') }}</a-select-option>
          </a-select>

          <a-input
            v-model:value="findingsSearchForm.path"
            :placeholder="pageText('pages.filePathEGConfigPy')"
            size="small"
            class="gh-width-160"
            allowClear
            @pressEnter="onFindingsSearch"
          />

          <a-input
            v-model:value="findingsSearchForm.human_content"
            :placeholder="pageText('pages.keywordInCode')"
            size="small"
            class="gh-width-160"
            allowClear
            @pressEnter="onFindingsSearch"
          />
        </div>
      </div>

      <!-- 2. 周期监控策略工具栏 -->
      <div v-else-if="mainTab === 'dlp' && activeTabDlp === 'scheduler'" class="arl-toolbar-row">
        <div class="arl-filter-group">
          <div class="arl-filter-item">
            <span class="arl-filter-label">{{ pageText('pages.policyName') }}</span>
            <a-input
              v-model:value="schedulerSearchForm.name"
              :placeholder="pageText('pages.enterAPolicyName')"
              size="small"
              class="gh-width-160"
              allowClear
              @pressEnter="onSchedulerSearch"
            />
          </div>
          <div class="arl-filter-item">
            <span class="arl-filter-label">{{ pageText('pages.keyword') }}</span>
            <a-input
              v-model:value="schedulerSearchForm.keyword"
              :placeholder="pageText('pages.enterAKeyword')"
              size="small"
              class="gh-width-160"
              allowClear
              @pressEnter="onSchedulerSearch"
            />
          </div>
          <div class="arl-filter-item">
            <span class="arl-filter-label">{{ pageText('tasks.statusLabel') }}</span>
            <a-select
              v-model:value="schedulerSearchForm.status"
              :placeholder="pageText('pages.selectAStatus')"
              size="small"
              class="gh-width-130"
              allowClear
              @change="onSchedulerSearch"
            >
              <a-select-option value="running">{{ TASK_STATUS_LABEL.running }}</a-select-option>
              <a-select-option value="stop">{{ TASK_STATUS_LABEL.stop }}</a-select-option>
              <a-select-option value="error">{{ TASK_STATUS_LABEL.error }}</a-select-option>
            </a-select>
          </div>
          <a-button size="small" @click="resetSchedulerSearch">
            <template #icon><undo-outlined /></template>
            {{ pageText('assets.reset') }}
          </a-button>
        </div>
      </div>

      <!-- 3. 扫描任务记录工具栏 -->
      <div v-else-if="mainTab === 'dlp' && activeTabDlp === 'task'" class="arl-toolbar-row">
        <div class="arl-filter-group">
          <div class="arl-filter-item">
            <span class="arl-filter-label">{{ pageText('tasks.taskNameLabel') }}</span>
            <a-input
              v-model:value="taskSearchForm.name"
              :placeholder="pageText('tasks.enterATaskName')"
              size="small"
              class="gh-width-160"
              allowClear
              @pressEnter="onTaskSearch"
            />
          </div>
          <div class="arl-filter-item">
            <span class="arl-filter-label">{{ pageText('pages.keyword') }}</span>
            <a-input
              v-model:value="taskSearchForm.keyword"
              :placeholder="pageText('pages.enterAKeyword')"
              size="small"
              class="gh-width-160"
              allowClear
              @pressEnter="onTaskSearch"
            />
          </div>
          <div class="arl-filter-item">
            <span class="arl-filter-label">{{ pageText('pages.githubSourceFilterLabel') }}</span>
            <a-select
              v-model:value="taskSearchForm.source_type"
              size="small"
              class="gh-width-120"
              @change="onTaskSearch"
            >
              <a-select-option value="all">{{ pageText('pages.githubSourceAll') }}</a-select-option>
              <a-select-option value="task">{{ pageText('pages.githubSourceManual') }}</a-select-option>
              <a-select-option value="scheduler">{{ pageText('pages.githubSourceScheduler') }}</a-select-option>
            </a-select>
          </div>
          <div class="arl-filter-item">
            <span class="arl-filter-label">{{ pageText('tasks.statusLabel') }}</span>
            <a-select
              v-model:value="taskSearchForm.status"
              :placeholder="pageText('pages.selectAStatus')"
              size="small"
              class="gh-width-130"
              allowClear
              @change="onTaskSearch"
            >
              <a-select-option value="waiting">{{ TASK_STATUS_LABEL.waiting }}</a-select-option>
              <a-select-option value="running">{{ TASK_STATUS_LABEL.running }}</a-select-option>
              <a-select-option value="done">{{ TASK_STATUS_LABEL.done }}</a-select-option>
              <a-select-option value="error">{{ TASK_STATUS_LABEL.error }}</a-select-option>
              <a-select-option value="stop">{{ TASK_STATUS_LABEL.stop }}</a-select-option>
            </a-select>
          </div>
          <a-button size="small" @click="resetTaskSearch">
            <template #icon><undo-outlined /></template>
            {{ pageText('assets.reset') }}
          </a-button>
        </div>
      </div>

      <!-- 4. CVE 漏洞雷达工具栏 -->
      <div v-else-if="mainTab === 'ti' && activeTabTi === 'cve_history'" class="arl-toolbar-row">
        <div class="arl-filter-group">
          <div class="arl-filter-item">
            <span class="arl-filter-label">{{ pageText('pages.cveId') }}</span>
            <a-input
              v-model:value="cveSearchForm.cve_name"
              :placeholder="pageText('pages.enterACveId')"
              size="small"
              class="gh-width-160"
              allowClear
              @change="onCveKeywordInput"
              @pressEnter="onCveSearch"
            />
          </div>
          <div class="arl-filter-item">
            <span class="arl-filter-label">{{ pageText('pages.description') }}</span>
            <a-input
              v-model:value="cveSearchForm.desc"
              :placeholder="pageText('pages.enterADescription')"
              size="small"
              class="gh-width-180"
              allowClear
              @change="onCveKeywordInput"
              @pressEnter="onCveSearch"
            />
          </div>
          <div class="arl-filter-item">
            <span class="arl-filter-label">{{ pageText('pages.githubCveSeverityLabel') }}</span>
            <a-select
              v-model:value="cveSearchForm.severity"
              :placeholder="pageText('pages.githubCveSeverityAll')"
              size="small"
              class="gh-width-110"
              allowClear
              @change="onCveSearch"
            >
              <a-select-option value="critical">{{ pageText('pages.githubCveSevCritical') }}</a-select-option>
              <a-select-option value="high">{{ pageText('pages.githubCveSevHigh') }}</a-select-option>
              <a-select-option value="medium">{{ pageText('pages.githubCveSevMedium') }}</a-select-option>
              <a-select-option value="low">{{ pageText('pages.githubCveSevLow') }}</a-select-option>
            </a-select>
          </div>
          <div class="arl-filter-item">
            <span class="arl-filter-label">{{ pageText('pages.githubCveSortLabel') }}</span>
            <a-select
              v-model:value="cveSearchForm.sort_by"
              size="small"
              class="gh-width-120"
              @change="onCveSearch"
            >
              <a-select-option value="active">{{ pageText('pages.githubCveSortActive') }}</a-select-option>
              <a-select-option value="insert_time">{{ pageText('pages.githubCveSortInsertTime') }}</a-select-option>
              <a-select-option value="poc_count">{{ pageText('pages.githubCveSortPocCount') }}</a-select-option>
            </a-select>
          </div>
          <div class="gh-inline-switch-box">
            <a-switch v-model:checked="cveSearchForm.todayOnly" size="small" @change="onCveSearch" />
            <span>{{ pageText('pages.githubOnlyTodayCve') }}</span>
          </div>
          <div class="gh-inline-switch-box">
            <a-switch v-model:checked="cveSearchForm.onlyAssetMatched" size="small" @change="onCveSearch" />
            <span>{{ pageText('pages.githubCveOnlyAssetMatched') }}</span>
          </div>
          <a-button size="small" @click="resetCveSearch">
            <template #icon><undo-outlined /></template>
            {{ pageText('assets.reset') }}
          </a-button>
        </div>

        <div class="arl-actions-group">
          <a-popover trigger="click" placement="bottomRight">
            <template #title>{{ pageText('pages.githubCvePushFilterTitle') }}</template>
            <template #content>
              <div class="gh-cve-filter-popover">
                <div class="gh-cve-filter-field">
                  <span class="gh-cve-filter-label">{{ pageText('pages.githubCveMinSeverityLabel') }}</span>
                  <a-select v-model:value="cveConfig.min_severity" size="small" style="width: 100%">
                    <a-select-option value="all">{{ pageText('pages.githubCveSeverityAll') }}</a-select-option>
                    <a-select-option value="medium">{{ pageText('pages.githubCveSevMedium') }}+</a-select-option>
                    <a-select-option value="high">{{ pageText('pages.githubCveSevHigh') }}+</a-select-option>
                    <a-select-option value="critical">{{ pageText('pages.githubCveSevCritical') }}</a-select-option>
                  </a-select>
                </div>
                <div class="gh-cve-filter-field">
                  <span class="gh-cve-filter-label">{{ pageText('pages.githubCveWatchKeywordsLabel') }}</span>
                  <a-input
                    v-model:value="cveConfig.watch_keywords_text"
                    size="small"
                    :placeholder="pageText('pages.githubCveWatchKeywordsPlaceholder')"
                  />
                </div>
                <div class="gh-cve-filter-field">
                  <a-checkbox v-model:checked="cveConfig.only_asset_matched">
                    {{ pageText('pages.githubCveOnlyAssetMatchedPush') }}
                  </a-checkbox>
                </div>
                <div class="gh-cve-filter-actions">
                  <a-button type="primary" ghost size="small" @click="saveCveConfig">
                    {{ pageText('pages.confirm') }}
                  </a-button>
                </div>
              </div>
            </template>
            <a-button size="small">{{ pageText('pages.githubCvePushFilterBtn') }}</a-button>
          </a-popover>
          <div class="gh-schedule-strip">
            <span>{{ pageText('pages.scheduledMonitoring') }}</span>
            <a-switch size="small" v-model:checked="cveConfig.enabled" @change="saveCveConfig" />
            <a-select
              v-if="cveConfig.enabled"
              size="small"
              v-model:value="cveConfig.interval"
              class="gh-width-110"
              @change="saveCveConfig"
            >
              <a-select-option :value="6">{{ pageText('pages.every6Hours') }}</a-select-option>
              <a-select-option :value="12">{{ pageText('pages.every12Hours') }}</a-select-option>
              <a-select-option :value="24">{{ pageText('pages.every24Hours') }}</a-select-option>
            </a-select>
          </div>
        </div>
      </div>

      <!-- 5. 武器库追踪工具栏 -->
      <div v-else-if="mainTab === 'ti' && activeTabTi === 'tools_target'" class="arl-toolbar-row">
        <div class="arl-filter-group">
          <div class="arl-filter-item">
            <span class="arl-filter-label">{{ pageText('pages.toolUrl') }}</span>
            <a-input
              v-model:value="toolsSearchForm.repo_url"
              :placeholder="pageText('pages.enterAToolUrl')"
              size="small"
              class="gh-width-220"
              allowClear
              @pressEnter="onToolsSearch"
            />
          </div>
          <a-button size="small" @click="resetToolsSearch">
            <template #icon><undo-outlined /></template>
            {{ pageText('assets.reset') }}
          </a-button>
        </div>

        <div class="arl-actions-group">
          <div class="gh-schedule-strip">
            <span>{{ pageText('pages.monitoringEnabled') }}</span>
            <a-switch size="small" v-model:checked="toolsConfig.enabled" @change="saveToolsConfig" />
            <a-select
              v-if="toolsConfig.enabled"
              size="small"
              v-model:value="toolsConfig.interval"
              class="gh-width-110"
              @change="saveToolsConfig"
            >
              <a-select-option :value="1">{{ pageText('pages.everyHour') }}</a-select-option>
              <a-select-option :value="2">{{ pageText('pages.every2Hours') }}</a-select-option>
              <a-select-option :value="6">{{ pageText('pages.every6Hours') }}</a-select-option>
              <a-select-option :value="12">{{ pageText('pages.every12Hours') }}</a-select-option>
              <a-select-option :value="24">{{ pageText('pages.onceADay') }}</a-select-option>
            </a-select>
          </div>
          <a-button
            size="small"
            type="primary"
            ghost
            :loading="toolsRunLoading || toolsConfig.is_running"
            @click="runToolsOnce"
          >
            {{ toolsConfig.is_running ? pageText('pages.scanningInTheBackground') : pageText('pages.scanOnceNow') }}
          </a-button>
        </div>
      </div>

      <!-- 6. 安全研究员动态工具栏 -->
      <div v-else-if="mainTab === 'ti' && activeTabTi === 'hackers_target'" class="arl-toolbar-row">
        <div class="arl-filter-group">
          <div class="arl-filter-item">
            <span class="arl-filter-label">GitHub ID</span>
            <a-input
              v-model:value="hackersSearchForm.github_id"
              :placeholder="pageText('pages.enterAGithubId')"
              size="small"
              class="gh-width-180"
              allowClear
              @pressEnter="onHackersSearch"
            />
          </div>
          <a-button size="small" @click="resetHackersSearch">
            <template #icon><undo-outlined /></template>
            {{ pageText('assets.reset') }}
          </a-button>
        </div>

        <div class="arl-actions-group">
          <a-button size="small" @click="openHackersHistoryDrawer('')">
            <template #icon><history-outlined /></template>
            {{ pageText('pages.viewAllDiscoveredTools') }}
          </a-button>
          <div class="gh-schedule-strip">
            <span>{{ pageText('pages.githubHackerTrackDimsLabel') }}</span>
            <a-checkbox v-model:checked="hackersConfig.track_repos" @change="saveHackersConfig">
              {{ pageText('pages.githubHackerTrackRepos') }}
            </a-checkbox>
            <a-checkbox v-model:checked="hackersConfig.track_stars" @change="saveHackersConfig">
              {{ pageText('pages.githubHackerTrackStars') }}
            </a-checkbox>
            <a-checkbox v-model:checked="hackersConfig.track_gists" @change="saveHackersConfig">
              {{ pageText('pages.githubHackerTrackGists') }}
            </a-checkbox>
          </div>
          <div class="gh-schedule-strip">
            <span>{{ pageText('pages.monitoringEnabled') }}</span>
            <a-switch size="small" v-model:checked="hackersConfig.enabled" @change="saveHackersConfig" />
            <a-select
              v-if="hackersConfig.enabled"
              size="small"
              v-model:value="hackersConfig.interval"
              class="gh-width-110"
              @change="saveHackersConfig"
            >
              <a-select-option :value="1">{{ pageText('pages.everyHour') }}</a-select-option>
              <a-select-option :value="2">{{ pageText('pages.every2Hours') }}</a-select-option>
              <a-select-option :value="6">{{ pageText('pages.every6Hours') }}</a-select-option>
              <a-select-option :value="12">{{ pageText('pages.every12Hours') }}</a-select-option>
              <a-select-option :value="24">{{ pageText('pages.onceADay') }}</a-select-option>
            </a-select>
          </div>
          <a-button
            size="small"
            type="primary"
            ghost
            :loading="hackersRunLoading || hackersConfig.is_running"
            @click="runHackersOnce"
          >
            {{ hackersConfig.is_running ? pageText('pages.scanningInTheBackground') : pageText('pages.scanOnceNow') }}
          </a-button>
        </div>
      </div>
    </div>

    <!-- ================= 主内容表区域（统一 Fluent 表格外卡） ================= -->
    <div class="arl-table-card">
    <!-- A1. 泄露命中总览（平铺明细 / 按仓库聚合） -->
    <template v-if="mainTab === 'dlp' && activeTabDlp === 'findings'">
      <a-table
        v-if="findingsGroupMode === 'flat'"
        :sticky="stickyConfig"
        :row-selection="{
          selectedRowKeys: findingsSelectedRowKeys,
          onChange: onFindingsSelectChange,
          preserveSelectedRowKeys: true
        }"
        :loading="findingsLoading"
        :dataSource="findingsData"
        :columns="findingsFlatColumns"
        :pagination="false"
        size="small"
        rowKey="hash_md5"
      >
        <template #emptyText>
          <ArlEmpty :description="pageText('pages.noCodeLeakFindings')" />
        </template>
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'repo_file'">
            <div class="gh-repo-file-cell">
              <div class="gh-repo-line">
                <a
                  :href="`https://github.com/${record.repo_full_name}`"
                  target="_blank"
                  rel="noopener noreferrer"
                  class="gh-repo-link"
                >
                  {{ record.repo_full_name }}
                </a>
                <a-tag v-if="record.channel && record.channel !== 'code'" :color="channelTagColor(record.channel)">
                  {{ channelLabel(record.channel) }}
                </a-tag>
                <a-tag v-if="record.is_repo_ignored" color="default">{{ pageText('pages.githubTriageIgnoredView') }}</a-tag>
                <a-tag v-if="record.content_updated" color="orange">{{ pageText('pages.githubContentUpdatedTag') }}</a-tag>
                <a-tag v-if="record.source_count > 1" color="purple">
                  {{ pageText('pages.githubHitSourcesCount', { count: record.source_count }) }}
                </a-tag>
              </div>
              <a
                :href="record.html_url || `https://github.com/${record.repo_full_name}/blob/HEAD/${record.path}`"
                target="_blank"
                rel="noopener noreferrer"
                class="gh-path-link"
              >
                {{ record.path }} <link-outlined />
              </a>
              <div class="gh-source-meta">
                <a-tag :color="record.source_type === 'scheduler' ? 'purple' : 'blue'">
                  {{ record.source_type === 'scheduler' ? pageText('pages.githubSourceScheduler') : pageText('pages.githubSourceManual') }}
                </a-tag>
                <span v-if="record.source_names?.length" class="gh-source-names">
                  {{ record.source_names.join(' / ') }}
                </span>
              </div>
            </div>
          </template>

          <template v-else-if="column.key === 'human_content'">
            <GithubCodeReader
              :content="record.human_content"
              :keyword="record.keyword"
              :html-url="record.html_url"
              :repo-full-name="record.repo_full_name"
              max-height="190px"
              @expand="openFindingDetailDrawer(record)"
            />
          </template>

          <template v-else-if="column.key === 'triage_status'">
            <div class="gh-triage-cell">
              <div class="gh-triage-badges">
                <a-tag :color="riskLevelColor(record.risk_level)">
                  {{ riskLevelLabel(record.risk_level) }}
                </a-tag>
                <a-tag :color="triageStatusColor(record.triage_status)">
                  {{ triageStatusLabel(record.triage_status) }}
                </a-tag>
              </div>
              <div v-if="record.matched_rules?.length" class="gh-matched-rules-row">
                <a-tag v-for="rule in record.matched_rules.slice(0, 2)" :key="rule" color="volcano" class="gh-mini-rule-tag">
                  {{ rule }}
                </a-tag>
                <a-tooltip v-if="record.matched_rules.length > 2" :title="record.matched_rules.join(', ')">
                  <span class="gh-more-rules">+{{ record.matched_rules.length - 2 }}</span>
                </a-tooltip>
              </div>
              <div v-if="record.triage_note" class="gh-triage-note-preview" :title="record.triage_note">
                {{ record.triage_note }}
              </div>
            </div>
          </template>

          <template v-else-if="column.key === 'keyword_time'">
            <div class="gh-meta-stack">
              <a-tag color="blue">{{ record.keyword }}</a-tag>
              <span class="gh-time-text">{{ record.commit_date || record.insert_time || '-' }}</span>
            </div>
          </template>

          <template v-else-if="column.key === 'action'">
            <div class="gh-row-actions">
              <a-tooltip v-if="record.channel === 'repo'" :title="pageText('pages.githubDeepScanRepoBtn')">
                <a-button size="small" type="primary" ghost @click="quickScanShadowRepo(record.repo_full_name)">
                  <template #icon><search-outlined /></template>
                </a-button>
              </a-tooltip>
              <a-tooltip :title="pageText('pages.githubMarkConfirmed')">
                <a-button
                  size="small"
                  :type="record.triage_status === 'confirmed' ? 'primary' : 'default'"
                  @click="updateTriageStatus([record.hash_md5], 'confirmed')"
                >
                  <template #icon><check-outlined /></template>
                </a-button>
              </a-tooltip>
              <a-tooltip :title="pageText('pages.githubMarkFalsePositive')">
                <a-button
                  size="small"
                  :danger="record.triage_status === 'false_positive'"
                  @click="updateTriageStatus([record.hash_md5], 'false_positive')"
                >
                  <template #icon><close-outlined /></template>
                </a-button>
              </a-tooltip>
              <a-tooltip v-if="!record.is_repo_ignored" :title="pageText('pages.githubIgnoreRepo')">
                <a-popconfirm
                  :title="pageText('pages.githubIgnoreRepoConfirm', { repo: record.repo_full_name })"
                  :ok-text="pageText('pages.confirm')"
                  :cancel-text="pageText('tasks.cancel')"
                  @confirm="handleIgnoreRepos('add', [record.repo_full_name])"
                >
                  <a-button size="small">
                    <template #icon><eye-invisible-outlined /></template>
                  </a-button>
                </a-popconfirm>
              </a-tooltip>
              <a-tooltip v-else :title="pageText('pages.githubUnignoreRepo')">
                <a-button size="small" @click="handleIgnoreRepos('remove', [record.repo_full_name])">
                  <template #icon><eye-outlined /></template>
                </a-button>
              </a-tooltip>
            </div>
          </template>
        </template>
      </a-table>

      <!-- 按仓库聚合折叠表格 -->
      <a-table
        v-else
        :sticky="stickyConfig"
        :row-selection="{
          selectedRowKeys: findingsRepoSelectedKeys,
          onChange: onFindingsRepoSelectChange,
          preserveSelectedRowKeys: true
        }"
        :loading="findingsLoading"
        :dataSource="findingsRepoData"
        :columns="findingsRepoColumns"
        :pagination="false"
        size="small"
        rowKey="repo_full_name"
      >
        <template #emptyText>
          <ArlEmpty :description="pageText('pages.noCodeLeakFindings')" />
        </template>
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'repo_full_name'">
            <div class="gh-repo-line">
              <a
                :href="`https://github.com/${record.repo_full_name}`"
                target="_blank"
                rel="noopener noreferrer"
                class="gh-repo-link"
              >
                {{ record.repo_full_name }} <link-outlined />
              </a>
              <a-tag v-if="record.is_repo_ignored" color="default">{{ pageText('pages.githubTriageIgnoredView') }}</a-tag>
            </div>
          </template>

          <template v-else-if="column.key === 'file_count'">
            <a-tag color="blue">{{ record.file_count }}</a-tag>
          </template>

          <template v-else-if="column.key === 'breakdown'">
            <div class="gh-breakdown-tags">
              <a-tag v-if="record.pending_count > 0" color="warning">
                {{ pageText('pages.githubRepoPendingTag', { count: record.pending_count }) }}
              </a-tag>
              <a-tag v-if="record.confirmed_count > 0" color="error">
                {{ pageText('pages.githubRepoConfirmedTag', { count: record.confirmed_count }) }}
              </a-tag>
              <a-tag v-if="record.false_positive_count > 0" color="default">
                {{ pageText('pages.githubRepoFalsePositiveTag', { count: record.false_positive_count }) }}
              </a-tag>
            </div>
          </template>

          <template v-else-if="column.key === 'keywords'">
            <div class="gh-breakdown-tags">
              <a-tag v-for="kw in (record.keywords || [])" :key="kw" color="blue">{{ kw }}</a-tag>
            </div>
          </template>

          <template v-else-if="column.key === 'action'">
            <div class="gh-row-actions">
              <a-button
                size="small"
                @click="updateTriageStatus((record.files || []).map(f => f.hash_md5), 'false_positive')"
              >
                {{ pageText('pages.githubMarkFalsePositive') }}
              </a-button>
              <a-popconfirm
                v-if="!record.is_repo_ignored"
                :title="pageText('pages.githubIgnoreRepoConfirm', { repo: record.repo_full_name })"
                :ok-text="pageText('pages.confirm')"
                :cancel-text="pageText('tasks.cancel')"
                @confirm="handleIgnoreRepos('add', [record.repo_full_name])"
              >
                <a-button size="small">{{ pageText('pages.githubIgnoreRepo') }}</a-button>
              </a-popconfirm>
              <a-button
                v-else
                size="small"
                @click="handleIgnoreRepos('remove', [record.repo_full_name])"
              >
                {{ pageText('pages.githubUnignoreRepo') }}
              </a-button>
              <a-button size="small" @click="copyCloneForRepo(record.repo_full_name)">
                <template #icon><copy-outlined /></template>
              </a-button>
            </div>
          </template>
        </template>

        <template #expandedRowRender="{ record }">
          <div class="gh-repo-expanded-list">
            <div v-for="file in (record.files || [])" :key="file.hash_md5" class="gh-repo-expanded-item">
              <div class="gh-repo-expanded-head">
                <a
                  :href="file.html_url || `https://github.com/${file.repo_full_name}/blob/HEAD/${file.path}`"
                  target="_blank"
                  rel="noopener noreferrer"
                  class="gh-path-link"
                >
                  {{ file.path }} <link-outlined />
                </a>
                <div class="gh-row-actions">
                  <a-tag :color="riskLevelColor(file.risk_level)">{{ riskLevelLabel(file.risk_level) }}</a-tag>
                  <a-tag v-if="file.content_updated" color="orange">{{ pageText('pages.githubContentUpdatedTag') }}</a-tag>
                  <a-tag :color="triageStatusColor(file.triage_status)">{{ triageStatusLabel(file.triage_status) }}</a-tag>
                  <span class="gh-time-text">{{ file.commit_date || '-' }}</span>
                  <a-button size="small" @click="updateTriageStatus([file.hash_md5], 'confirmed')">
                    {{ pageText('pages.githubMarkConfirmed') }}
                  </a-button>
                  <a-button size="small" @click="updateTriageStatus([file.hash_md5], 'false_positive')">
                    {{ pageText('pages.githubMarkFalsePositive') }}
                  </a-button>
                </div>
              </div>
              <GithubCodeReader
                :content="file.human_content"
                :keyword="file.keyword"
                :html-url="file.html_url"
                :repo-full-name="file.repo_full_name"
                max-height="170px"
                compact
                @expand="openFindingDetailDrawer(file)"
              />
            </div>
          </div>
        </template>
      </a-table>

      <div class="arl-pagination-bar">
        <div class="pagination-info">
          {{ pageText('tasks.paginationSummary', { pages: Math.ceil(findingsPager.total / findingsPager.pageSize) || 1, total: findingsPager.total }) }}
        </div>
        <a-pagination
          size="small"
          :pageSizeOptions="$pageSizeOptions"
          v-model:current="findingsPager.current"
          v-model:pageSize="findingsPager.pageSize"
          :total="findingsPager.total"
          show-size-changer
          @change="handleFindingsTableChange"
          @showSizeChange="handleFindingsTableChange"
        />
      </div>
    </template>

    <!-- A2. 周期监控策略列表 -->
    <template v-else-if="mainTab === 'dlp' && activeTabDlp === 'scheduler'">
      <a-table
        :sticky="stickyConfig"
        :row-selection="{
          selectedRowKeys: schedulerSelectedRowKeys,
          onChange: onSchedulerSelectChange,
          preserveSelectedRowKeys: true
        }"
        :loading="schedulerLoading"
        :dataSource="schedulerData"
        :columns="schedulerColumns"
        :pagination="false"
        size="small"
        :rowKey="(record) => record._id"
      >
        <template #emptyText>
          <ArlEmpty :description="pageText('pages.noPolicies')" />
        </template>
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'name'">
            <a class="gh-primary-link" @click="openResultDrawer(record, 'scheduler')">{{ record.name }}</a>
          </template>
          <template v-else-if="column.key === 'keyword'">
            <a-tag color="blue">{{ record.keyword }}</a-tag>
          </template>
          <template v-else-if="column.key === 'result_count'">
            <a-tooltip :title="pageText('pages.githubResultCountLinkTip')">
              <a-tag
                :color="(record.result_count || 0) > 0 ? 'geekblue' : 'default'"
                class="gh-clickable-tag"
                @click="jumpToFindingsFromSource('scheduler', record)"
              >
                {{ record.result_count || 0 }}
              </a-tag>
            </a-tooltip>
          </template>
          <template v-else-if="column.key === 'status'">
            <div class="gh-status-cell">
              <a-tag :color="formatGithubStatusColor(record.status)">
                {{ formatTaskStatus(record.status) }}
              </a-tag>
              <a-tooltip v-if="record.error_msg" :title="record.error_msg">
                <exclamation-circle-outlined class="gh-status-error-icon" />
              </a-tooltip>
              <a-tooltip v-else-if="record.warning_msg" :title="record.warning_msg">
                <warning-outlined class="gh-status-warn-icon" />
              </a-tooltip>
            </div>
          </template>
          <template v-else-if="column.key === 'action'">
            <div class="gh-row-actions">
              <a-button size="small" type="link" class="gh-link-btn" @click="openResultDrawer(record, 'scheduler')">
                {{ pageText('pages.view') }}
              </a-button>
              <a-button size="small" type="primary" ghost @click="handleSchedulerRunNow([record._id])">
                {{ pageText('pages.githubRunNow') }}
              </a-button>
              <a-button
                size="small"
                :disabled="record.status !== 'running'"
                @click="handleSchedulerSingleAction('stop', record._id)"
              >
                {{ pageText('tasks.stop') }}
              </a-button>
              <a-button
                size="small"
                :disabled="record.status !== 'stop'"
                @click="handleSchedulerSingleAction('recover', record._id)"
              >
                {{ pageText('tasks.resume') }}
              </a-button>
              <a-button size="small" @click="openSchedulerEdit(record)">
                {{ pageText('pages.edit') }}
              </a-button>
              <a-popconfirm
                :title="pageText('pages.deleteThisPolicy')"
                :ok-text="pageText('pages.confirm')"
                :cancel-text="pageText('tasks.cancel')"
                @confirm="handleSchedulerSingleAction('delete', record._id)"
              >
                <a-button size="small" danger>{{ pageText('tasks.delete') }}</a-button>
              </a-popconfirm>
            </div>
          </template>
        </template>
      </a-table>

      <div class="arl-pagination-bar">
        <div class="pagination-info">
          {{ pageText('tasks.paginationSummary', { pages: Math.ceil(schedulerPagination.total / schedulerPagination.pageSize) || 1, total: schedulerPagination.total }) }}
        </div>
        <a-pagination
          size="small"
          :pageSizeOptions="$pageSizeOptions"
          v-model:current="schedulerPagination.current"
          v-model:pageSize="schedulerPagination.pageSize"
          :total="schedulerPagination.total"
          show-size-changer
          @change="handleSchedulerTableChange"
          @showSizeChange="handleSchedulerTableChange"
        />
      </div>
    </template>

    <!-- A3. 扫描任务记录列表 -->
    <template v-else-if="mainTab === 'dlp' && activeTabDlp === 'task'">
      <a-table
        :sticky="stickyConfig"
        :row-selection="{
          selectedRowKeys: taskSelectedRowKeys,
          onChange: onTaskSelectChange,
          preserveSelectedRowKeys: true
        }"
        :loading="taskLoading"
        :dataSource="taskData"
        :columns="taskColumns"
        :pagination="false"
        size="small"
        :rowKey="(record) => record._id"
      >
        <template #emptyText>
          <ArlEmpty :description="pageText('pages.noScanningTasks')" />
        </template>
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'name'">
            <a class="gh-primary-link" @click="openResultDrawer(record, 'task')">{{ record.name }}</a>
          </template>
          <template v-else-if="column.key === 'source_type'">
            <a-tag :color="record.source_type === 'scheduler' ? 'purple' : 'blue'">
              {{ record.source_type === 'scheduler' ? pageText('pages.githubSourceScheduler') : pageText('pages.githubSourceManual') }}
            </a-tag>
          </template>
          <template v-else-if="column.key === 'keyword'">
            <a-tag color="blue">{{ record.keyword }}</a-tag>
          </template>
          <template v-else-if="column.key === 'result_count'">
            <div class="gh-status-cell">
              <a-tooltip :title="pageText('pages.githubTaskResultCountTip')">
                <a-tag
                  :color="(record.result_count || 0) > 0 ? 'geekblue' : 'default'"
                  class="gh-clickable-tag"
                  @click="openResultDrawer(record, 'task')"
                >
                  {{ record.result_count || 0 }}
                </a-tag>
              </a-tooltip>
              <a-tooltip
                v-if="record.truncated"
                :title="pageText('pages.githubTruncatedTooltip', { total: record.api_total_count || 0 })"
              >
                <a-tag color="warning" style="margin: 0;">{{ pageText('pages.githubTruncatedTag') }}</a-tag>
              </a-tooltip>
            </div>
          </template>
          <template v-else-if="column.key === 'status'">
            <div class="gh-status-cell">
              <a-tag :color="formatGithubStatusColor(record.status)">
                {{ formatTaskStatus(record.status) }}
              </a-tag>
              <a-tooltip v-if="record.error_msg" :title="record.error_msg">
                <exclamation-circle-outlined class="gh-status-error-icon" />
              </a-tooltip>
              <a-tooltip v-else-if="record.warning_msg" :title="record.warning_msg">
                <warning-outlined class="gh-status-warn-icon" />
              </a-tooltip>
            </div>
          </template>
          <template v-else-if="column.key === 'action'">
            <div class="gh-row-actions">
              <a-button size="small" type="link" class="gh-link-btn" @click="openResultDrawer(record, 'task')">
                {{ pageText('pages.view') }}
              </a-button>
              <a-button size="small" type="primary" ghost @click="handleTaskRestart(record)">
                {{ pageText('tasks.restart') }}
              </a-button>
              <a-button
                size="small"
                :disabled="['done', 'stop', 'error'].includes(record.status)"
                @click="handleTaskSingleAction('stop', record._id)"
              >
                {{ pageText('tasks.stop') }}
              </a-button>
              <a-popconfirm
                :title="pageText('pages.deleteThisTask')"
                :ok-text="pageText('pages.confirm')"
                :cancel-text="pageText('tasks.cancel')"
                @confirm="handleTaskSingleAction('delete', record._id)"
              >
                <a-button size="small" danger>{{ pageText('tasks.delete') }}</a-button>
              </a-popconfirm>
            </div>
          </template>
        </template>
      </a-table>

      <div class="arl-pagination-bar">
        <div class="pagination-info">
          {{ pageText('tasks.paginationSummary', { pages: Math.ceil(taskPagination.total / taskPagination.pageSize) || 1, total: taskPagination.total }) }}
        </div>
        <a-pagination
          size="small"
          :pageSizeOptions="$pageSizeOptions"
          v-model:current="taskPagination.current"
          v-model:pageSize="taskPagination.pageSize"
          :total="taskPagination.total"
          show-size-changer
          @change="handleTaskTableChange"
          @showSizeChange="handleTaskTableChange"
        />
      </div>
    </template>

    <!-- B1. CVE 漏洞雷达列表 -->
    <template v-else-if="mainTab === 'ti' && activeTabTi === 'cve_history'">
      <a-table
        :sticky="stickyConfig"
        :row-selection="{
          selectedRowKeys: cveSelectedRowKeys,
          onChange: onCveSelectChange,
          preserveSelectedRowKeys: true
        }"
        :loading="cveLoading"
        :dataSource="cveData"
        :columns="cveColumns"
        :pagination="false"
        size="small"
        rowKey="cve_name"
      >
        <template #emptyText>
          <ArlEmpty :description="pageText('pages.githubNoCveRecords')" />
        </template>
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'cve_name'">
            <div class="gh-cve-cell">
              <div class="gh-cve-title-row">
                <a :href="record.cve_url" target="_blank" rel="noopener noreferrer" class="gh-cve-link">
                  {{ record.cve_name }} <link-outlined />
                </a>
                <a-tag v-if="record.severity && record.severity !== 'unknown'" :color="cveSeverityColor(record.severity)">
                  {{ cveSeverityLabel(record.severity) }}<template v-if="record.cvss_score !== null && record.cvss_score !== undefined"> {{ record.cvss_score }}</template>
                </a-tag>
                <a-tag v-if="isTodayRecord(record.insert_time, record.last_pushed_at, record.pushed_at)" color="red">
                  {{ pageText('pages.githubTodayNewTag') }}
                </a-tag>
              </div>
              <div class="gh-cve-tags-row">
                <a-tag v-if="record.nuclei_matched" color="green">
                  {{ pageText('pages.githubCveNucleiCovered') }}
                </a-tag>
                <a-tag
                  v-if="(record.poc_count || record.poc_repos?.length || 0) > 1"
                  color="blue"
                  class="gh-clickable-tag"
                  @click="openCvePocDrawer(record)"
                >
                  {{ pageText('pages.githubCvePocCountTag', { count: formatCvePocCount(record) }) }}
                </a-tag>
                <a-tag v-if="hasSuspiciousPocFlag(record)" color="warning">
                  {{ pageText('pages.githubCveSuspiciousPocTag') }}
                </a-tag>
              </div>
              <div class="gh-cve-quick-ops">
                <a-button type="link" size="small" class="gh-mini-op" @click="copyString(record.cve_name)">
                  {{ pageText('pages.githubCopyCve') }}
                </a-button>
                <a-button type="link" size="small" class="gh-mini-op" @click="copyCloneForRepo(record.cve_url)">
                  git clone
                </a-button>
              </div>
            </div>
          </template>
          <template v-else-if="column.key === 'desc'">
            <a-typography-paragraph :ellipsis="{ rows: 2, expandable: true, symbol: pageText('pages.expand') }" class="page-flush-bottom">
              {{ record.desc }}
            </a-typography-paragraph>
            <div v-if="record.asset_matched_tags?.length || record.affected_products?.length || record.cwes?.length" class="gh-cve-tags-row">
              <a-tag v-if="record.asset_matched_tags?.length" color="volcano">
                {{ pageText('pages.githubCveAssetHitTag', { tags: record.asset_matched_tags.slice(0, 3).join(', ') }) }}
              </a-tag>
              <a-tag v-for="prod in (record.affected_products || []).slice(0, 3)" :key="prod" color="geekblue">
                {{ prod }}
              </a-tag>
              <a-tag v-for="cwe in (record.cwes || []).slice(0, 2)" :key="cwe" color="default">
                {{ cwe }}
              </a-tag>
            </div>
          </template>
          <template v-else-if="column.key === 'last_pushed_at'">
            <span>{{ record.last_pushed_at || record.pushed_at || '-' }}</span>
          </template>
          <template v-else-if="column.key === 'action'">
            <div class="gh-row-actions">
              <a-button size="small" type="primary" ghost @click="goToNucleiSearch(record.cve_name)">
                {{ pageText('pages.githubCheckNuclei') }}
              </a-button>
              <a-popconfirm
                :title="pageText('tasks.confirmDeletionLabel')"
                :ok-text="pageText('pages.confirm')"
                :cancel-text="pageText('tasks.cancel')"
                @confirm="handleCveDelete(record.cve_name)"
              >
                <a-button size="small" danger>{{ pageText('tasks.delete') }}</a-button>
              </a-popconfirm>
            </div>
          </template>
        </template>
      </a-table>

      <div class="arl-pagination-bar">
        <div class="pagination-info">
          {{ pageText('tasks.paginationSummary', { pages: Math.ceil(cveTotal / cvePagination.pageSize) || 1, total: cveTotal }) }}
        </div>
        <a-pagination
          size="small"
          :pageSizeOptions="$pageSizeOptions"
          v-model:current="cvePagination.current"
          v-model:pageSize="cvePagination.pageSize"
          :total="cveTotal"
          show-size-changer
          @change="onCveTableChange"
          @showSizeChange="onCveTableChange"
        />
      </div>
    </template>

    <!-- B2. 武器库追踪列表 -->
    <template v-else-if="mainTab === 'ti' && activeTabTi === 'tools_target'">
      <a-table
        :sticky="stickyConfig"
        :row-selection="{
          selectedRowKeys: toolsSelectedRowKeys,
          onChange: onToolsSelectChange,
          preserveSelectedRowKeys: true
        }"
        :loading="toolsLoading"
        :dataSource="pagedToolsData"
        :columns="toolsColumns"
        :pagination="false"
        size="small"
        rowKey="repo_url"
      >
        <template #emptyText>
          <ArlEmpty :description="pageText('pages.githubNoToolsMonitored')" />
        </template>
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'repo_url'">
            <div>
              <a :href="toGithubWebUrl(record.repo_url)" target="_blank" rel="noopener noreferrer" class="gh-primary-link">
                {{ extractRepoSlugFromApiUrl(record.repo_url) || record.repo_url }} <link-outlined />
              </a>
              <div v-if="record.release_name" class="gh-sub-caption">{{ record.release_name }}</div>
            </div>
          </template>
          <template v-else-if="column.key === 'last_tag'">
            <div class="gh-repo-line">
              <a
                v-if="record.last_tag && record.release_url"
                :href="record.release_url"
                target="_blank"
                rel="noopener noreferrer"
              >
                <a-tag color="cyan">{{ record.last_tag }} <link-outlined /></a-tag>
              </a>
              <a-tag v-else-if="record.last_tag" color="cyan">{{ record.last_tag }}</a-tag>
              <span v-else class="page-placeholder">{{ pageText('pages.noVersionAvailable') }}</span>
              <a-tag v-if="record.track_mode" :color="toolTrackModeColor(record.track_mode)" class="gh-mini-rule-tag">
                {{ toolTrackModeLabel(record.track_mode) }}
              </a-tag>
            </div>
          </template>
          <template v-else-if="column.key === 'action'">
            <div class="gh-row-actions">
              <a-tooltip :title="pageText('pages.githubToolIncludePrerelease')">
                <a-switch
                  size="small"
                  :checked="Boolean(record.include_prerelease)"
                  @change="(checked) => toggleToolPrerelease(record, checked)"
                />
              </a-tooltip>
              <a-button size="small" @click="openToolNotesDrawer(record)">
                {{ pageText('pages.githubToolReleaseNotes') }}
              </a-button>
              <a
                v-if="record.release_url"
                :href="record.release_url"
                target="_blank"
                rel="noopener noreferrer"
              >
                <a-button size="small" type="primary" ghost>{{ pageText('pages.githubToolReleasePage') }}</a-button>
              </a>
              <a-popconfirm
                :title="pageText('pages.stopMonitoringThisTool')"
                :ok-text="pageText('pages.confirm')"
                :cancel-text="pageText('tasks.cancel')"
                @confirm="handleToolDelete(record.repo_url)"
              >
                <a-button size="small" danger>{{ pageText('tasks.delete') }}</a-button>
              </a-popconfirm>
            </div>
          </template>
        </template>
      </a-table>

      <div class="arl-pagination-bar">
        <div class="pagination-info">
          {{ pageText('tasks.paginationSummary', { pages: Math.ceil(filteredToolsData.length / toolsPagination.pageSize) || 1, total: filteredToolsData.length }) }}
        </div>
        <a-pagination
          size="small"
          :pageSizeOptions="$pageSizeOptions"
          v-model:current="toolsPagination.current"
          v-model:pageSize="toolsPagination.pageSize"
          :total="filteredToolsData.length"
          show-size-changer
          @change="onToolsTableChange"
          @showSizeChange="onToolsTableChange"
        />
      </div>
    </template>

    <!-- B3. 安全研究员动态列表 -->
    <template v-else-if="mainTab === 'ti' && activeTabTi === 'hackers_target'">
      <a-table
        :sticky="stickyConfig"
        :row-selection="{
          selectedRowKeys: hackersSelectedRowKeys,
          onChange: onHackersSelectChange,
          preserveSelectedRowKeys: true
        }"
        :loading="hackersLoading"
        :dataSource="pagedHackersData"
        :columns="hackersColumns"
        :pagination="false"
        size="small"
        rowKey="github_id"
      >
        <template #emptyText>
          <ArlEmpty :description="pageText('pages.noResearchersMonitored')" />
        </template>
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'github_id'">
            <div class="gh-researcher-cell">
              <a-avatar :src="`https://github.com/${(record.github_id || '').trim()}.png`" size="default" />
              <a
                :href="`https://github.com/${(record.github_id || '').trim()}`"
                target="_blank"
                rel="noopener noreferrer"
                class="gh-primary-link"
              >
                {{ record.github_id }} <link-outlined />
              </a>
            </div>
          </template>
          <template v-else-if="column.key === 'found_count'">
            <a-tooltip :title="pageText('pages.githubDrawerClickFoundTip')">
              <a-tag
                :color="(record.found_count || 0) > 0 ? 'green' : 'default'"
                class="gh-clickable-tag"
                @click="openHackersHistoryDrawer(record.github_id)"
              >
                {{ record.found_count || 0 }}
              </a-tag>
            </a-tooltip>
          </template>
          <template v-else-if="column.key === 'action'">
            <div class="gh-row-actions">
              <a-button size="small" @click="openHackersHistoryDrawer(record.github_id)">
                {{ pageText('pages.view') }}
              </a-button>
              <a :href="`https://github.com/${record.github_id}`" target="_blank" rel="noopener noreferrer">
                <a-button size="small" type="primary" ghost>{{ pageText('pages.profile') }}</a-button>
              </a>
              <a-popconfirm
                :title="pageText('pages.stopMonitoring')"
                :ok-text="pageText('pages.confirm')"
                :cancel-text="pageText('tasks.cancel')"
                @confirm="handleHackerDelete(record.github_id)"
              >
                <a-button size="small" danger>{{ pageText('tasks.delete') }}</a-button>
              </a-popconfirm>
            </div>
          </template>
        </template>
      </a-table>

      <div class="arl-pagination-bar">
        <div class="pagination-info">
          {{ pageText('tasks.paginationSummary', { pages: Math.ceil(filteredHackersData.length / hackersPagination.pageSize) || 1, total: filteredHackersData.length }) }}
        </div>
        <a-pagination
          size="small"
          :pageSizeOptions="$pageSizeOptions"
          v-model:current="hackersPagination.current"
          v-model:pageSize="hackersPagination.pageSize"
          :total="filteredHackersData.length"
          show-size-changer
          @change="onHackersTableChange"
          @showSizeChange="onHackersTableChange"
        />
      </div>
    </template>
    </div>

    <!-- ================= 底部悬浮批量操作条 (.arl-floating-action-bar) ================= -->
    <transition name="floating-slide">
      <div v-if="activeSelectedKeys.length > 0" class="arl-floating-action-bar">
        <div class="floating-info">
          <a-tag color="blue">{{ pageText('pages.githubSelectedCount', { count: activeSelectedKeys.length }) }}</a-tag>
          <a-button type="link" size="small" @click="clearActiveSelection">
            {{ pageText('pages.githubClearSelection') }}
          </a-button>
        </div>

        <div class="floating-actions">
          <template v-if="mainTab === 'dlp' && activeTabDlp === 'findings'">
            <template v-if="findingsGroupMode === 'flat'">
              <a-button size="small" type="primary" @click="updateTriageStatus(findingsSelectedRowKeys, 'confirmed')">
                {{ pageText('pages.githubMarkConfirmed') }}
              </a-button>
              <a-button size="small" @click="updateTriageStatus(findingsSelectedRowKeys, 'false_positive')">
                {{ pageText('pages.githubMarkFalsePositive') }}
              </a-button>
              <a-button size="small" @click="updateTriageStatus(findingsSelectedRowKeys, 'pending')">
                {{ pageText('pages.githubMarkPending') }}
              </a-button>
            </template>
            <a-button size="small" danger @click="confirmBatchIgnoreSelectedRepos">
              {{ pageText('pages.githubBatchIgnoreRepos') }}
            </a-button>
          </template>

          <template v-else-if="mainTab === 'dlp' && activeTabDlp === 'scheduler'">
            <a-button size="small" type="primary" @click="handleSchedulerRunNow(schedulerSelectedRowKeys)">
              {{ pageText('pages.githubRunSelected') }}
            </a-button>
            <a-button size="small" @click="confirmSchedulerBatchAction('stop')">
              {{ pageText('tasks.stopSelected') }}
            </a-button>
            <a-button size="small" danger @click="confirmSchedulerBatchAction('delete')">
              {{ pageText('tasks.deleteSelected') }}
            </a-button>
          </template>

          <template v-else-if="mainTab === 'dlp' && activeTabDlp === 'task'">
            <a-button size="small" @click="confirmTaskBatchAction('stop')">
              {{ pageText('tasks.stopSelected') }}
            </a-button>
            <a-button size="small" danger @click="confirmTaskBatchAction('delete')">
              {{ pageText('tasks.deleteSelected') }}
            </a-button>
          </template>

          <template v-else-if="mainTab === 'ti' && activeTabTi === 'cve_history'">
            <a-button size="small" danger @click="confirmThreatBatchDelete('cve')">
              {{ pageText('tasks.deleteSelected') }}
            </a-button>
          </template>

          <template v-else-if="mainTab === 'ti' && activeTabTi === 'tools_target'">
            <a-button size="small" danger @click="confirmThreatBatchDelete('tools')">
              {{ pageText('tasks.deleteSelected') }}
            </a-button>
          </template>

          <template v-else-if="mainTab === 'ti' && activeTabTi === 'hackers_target'">
            <a-button size="small" danger @click="confirmThreatBatchDelete('hackers')">
              {{ pageText('tasks.deleteSelected') }}
            </a-button>
          </template>
        </div>
      </div>
    </transition>

    <!-- ================= 抽屉 1: 泄露命中详情与研判备注 ================= -->
    <a-drawer
      :title="pageText('pages.githubFindingDetailTitle')"
      placement="right"
      :width="760"
      :open="findingDetailDrawerVisible"
      @close="findingDetailDrawerVisible = false"
    >
      <template v-if="findingDetailRecord">
        <div class="gh-drawer-summary-bar">
          <div class="gh-repo-line">
            <a
              :href="`https://github.com/${findingDetailRecord.repo_full_name}`"
              target="_blank"
              rel="noopener noreferrer"
              class="gh-repo-link"
            >
              {{ findingDetailRecord.repo_full_name }} <link-outlined />
            </a>
            <a-tag v-if="findingDetailRecord.channel && findingDetailRecord.channel !== 'code'" :color="channelTagColor(findingDetailRecord.channel)">
              {{ channelLabel(findingDetailRecord.channel) }}
            </a-tag>
            <a-tag color="blue">{{ findingDetailRecord.keyword }}</a-tag>
            <a-tag :color="riskLevelColor(findingDetailRecord.risk_level)">
              {{ riskLevelLabel(findingDetailRecord.risk_level) }}
            </a-tag>
            <a-tag :color="triageStatusColor(findingDetailRecord.triage_status)">
              {{ triageStatusLabel(findingDetailRecord.triage_status) }}
            </a-tag>
            <a-button
              v-if="findingDetailRecord.channel === 'repo'"
              size="small"
              type="primary"
              ghost
              @click="quickScanShadowRepo(findingDetailRecord.repo_full_name)"
            >
              {{ pageText('pages.githubDeepScanRepoBtn') }}
            </a-button>
          </div>
          <div v-if="findingDetailRecord.matched_rules?.length" class="gh-drawer-rules-row">
            <a-tag v-for="r in findingDetailRecord.matched_rules" :key="r" color="volcano">{{ r }}</a-tag>
          </div>
          <div v-if="findingDetailRecord.secret_previews?.length" class="gh-secret-previews-box">
            <div class="gh-commits-title">{{ pageText('pages.githubSecretPreviewsTitle') }}</div>
            <div v-for="(sp, idx) in findingDetailRecord.secret_previews" :key="`${sp.rule}-${idx}`" class="gh-secret-preview-row">
              <a-tag :color="sp.severity === 'high' ? 'error' : 'warning'">{{ sp.rule }}</a-tag>
              <code class="gh-secret-preview-code">{{ sp.masked }}</code>
            </div>
          </div>
          <div class="gh-drawer-submeta">
            <a
              :href="findingDetailRecord.html_url || `https://github.com/${findingDetailRecord.repo_full_name}/blob/HEAD/${findingDetailRecord.path}`"
              target="_blank"
              rel="noopener noreferrer"
              class="gh-path-link"
            >
              {{ findingDetailRecord.path }}
            </a>
            <span class="gh-time-text">{{ findingDetailRecord.commit_date || findingDetailRecord.insert_time || '-' }}</span>
          </div>
        </div>

        <GithubCodeReader
          :content="findingRawContent.loaded ? findingRawContent.content : findingDetailRecord.human_content"
          :keyword="findingDetailRecord.keyword"
          :html-url="findingDetailRecord.html_url"
          :repo-full-name="findingDetailRecord.repo_full_name"
          :max-height="findingRawContent.loaded ? '460px' : '380px'"
          :expandable="false"
        />

        <div v-if="(findingDetailRecord.channel || 'code') === 'code'" class="gh-raw-content-bar">
          <div class="gh-raw-content-meta">
            <a-button
              size="small"
              :loading="findingRawContent.loading"
              @click="fetchFindingRawContent"
            >
              {{ findingRawContent.loaded ? pageText('pages.githubReloadFullSource') : pageText('pages.githubLoadFullSource') }}
            </a-button>
            <a-tag v-if="findingRawContent.loaded" color="blue">
              {{ pageText('pages.githubFullSourceLoadedSize', { kb: (findingRawContent.size / 1024).toFixed(1) }) }}
            </a-tag>
            <a-tag v-if="findingRawContent.truncated" color="warning">
              {{ pageText('pages.githubFullSourceTruncated') }}
            </a-tag>
            <span v-if="findingRawContent.error" class="gh-raw-content-err">{{ findingRawContent.error }}</span>
          </div>
          <div v-if="findingRawContent.commits.length > 0" class="gh-commits-panel">
            <div class="gh-commits-title">{{ pageText('pages.githubRecentCommitsTitle') }}</div>
            <div v-for="c in findingRawContent.commits" :key="c.sha" class="gh-commit-row">
              <a
                v-if="c.html_url"
                :href="c.html_url"
                target="_blank"
                rel="noopener noreferrer"
                class="gh-commit-sha"
              >
                {{ c.short_sha }}
              </a>
              <span v-else class="gh-commit-sha">{{ c.short_sha }}</span>
              <span class="gh-commit-msg" :title="c.message">{{ c.message }}</span>
              <span class="gh-commit-meta">{{ c.author }} · {{ c.date }}</span>
            </div>
          </div>
        </div>

        <div v-if="findingExtractedCandidates.length > 0" class="gh-extracted-assets-box">
          <div class="gh-extracted-assets-head">
            <span class="gh-commits-title">{{ pageText('pages.githubExtractedAssetsTitle', { count: findingExtractedCandidates.length }) }}</span>
            <a-button
              type="primary"
              ghost
              size="small"
              :loading="reconDispatchLoading"
              :disabled="selectedExtractedAssets.length === 0"
              @click="createReconTaskFromFinding"
            >
              {{ pageText('pages.githubCreateReconTaskBtn', { count: selectedExtractedAssets.length }) }}
            </a-button>
          </div>
          <a-checkbox-group v-model:value="selectedExtractedAssets" class="gh-extracted-assets-list">
            <a-checkbox v-for="cand in findingExtractedCandidates" :key="cand.value" :value="cand.value">
              <a-tag :color="cand.kind === 'domain' ? 'blue' : 'cyan'">{{ cand.kind.toUpperCase() }}</a-tag>
              <span class="gh-asset-val">{{ cand.value }}</span>
            </a-checkbox>
          </a-checkbox-group>
        </div>

        <div class="gh-triage-editor">
          <div class="gh-editor-row">
            <span class="gh-editor-label">{{ pageText('pages.githubColTriageStatus') }}</span>
            <a-radio-group v-model:value="findingDetailForm.triage_status" button-style="solid" size="small">
              <a-radio-button value="pending">{{ pageText('pages.githubTriagePending') }}</a-radio-button>
              <a-radio-button value="confirmed">{{ pageText('pages.githubTriageConfirmed') }}</a-radio-button>
              <a-radio-button value="false_positive">{{ pageText('pages.githubTriageFalsePositive') }}</a-radio-button>
            </a-radio-group>
          </div>
          <div class="gh-editor-row-col">
            <span class="gh-editor-label">{{ pageText('pages.githubTriageNoteLabel') }}</span>
            <a-textarea
              v-model:value="findingDetailForm.note"
              :rows="3"
              :placeholder="pageText('pages.githubTriageNotePlaceholder')"
            />
          </div>
          <div class="gh-editor-actions">
            <a-button type="primary" size="small" :loading="findingDetailSaving" @click="saveFindingDetailTriage">
              {{ pageText('pages.githubSaveTriageNote') }}
            </a-button>
          </div>
        </div>
      </template>
    </a-drawer>

    <!-- ================= 抽屉 2: 已屏蔽仓库管理 ================= -->
    <a-drawer
      :title="pageText('pages.githubIgnoredReposTitle')"
      placement="right"
      :width="620"
      :open="ignoredDrawerVisible"
      @close="ignoredDrawerVisible = false"
    >
      <div class="gh-ignored-add-row">
        <a-input
          v-model:value="newIgnoredRepoInput"
          :placeholder="pageText('pages.githubAddIgnoredRepoPlaceholder')"
          size="small"
          allowClear
          @pressEnter="submitNewIgnoredRepo"
        />
        <a-button type="primary" size="small" @click="submitNewIgnoredRepo">
          {{ pageText('pages.confirm') }}
        </a-button>
      </div>

      <a-table
        :loading="ignoredLoading"
        :dataSource="ignoredReposList"
        :columns="ignoredRepoColumns"
        :pagination="false"
        size="small"
        rowKey="repo_full_name"
      >
        <template #emptyText>
          <ArlEmpty :description="pageText('pages.githubIgnoredReposEmpty')" compact />
        </template>
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'repo_full_name'">
            <a :href="`https://github.com/${record.repo_full_name}`" target="_blank" rel="noopener noreferrer" class="gh-primary-link">
              {{ record.repo_full_name }} <link-outlined />
            </a>
          </template>
          <template v-else-if="column.key === 'action'">
            <a-button size="small" @click="handleIgnoreRepos('remove', [record.repo_full_name])">
              {{ pageText('pages.githubUnignoreRepo') }}
            </a-button>
          </template>
        </template>
      </a-table>
    </a-drawer>

    <!-- ================= 抽屉 3: 研究员发现记录抽屉 ================= -->
    <a-drawer
      :title="pageText('pages.toolsDiscoveredFromTrackedResearchers')"
      placement="right"
      :width="760"
      :open="historyDrawerVisible"
      @close="closeHackersHistoryDrawer"
    >
      <div class="gh-drawer-filter-row">
        <div class="arl-filter-item">
          <span class="arl-filter-label">{{ pageText('pages.githubDrawerResearcherFilter') }}</span>
          <a-select
            v-model:value="historyFilter.github_id"
            size="small"
            class="gh-width-170"
            @change="fetchHackersHistory"
          >
            <a-select-option value="">{{ pageText('pages.githubAllResearchersOption') }}</a-select-option>
            <a-select-option v-for="h in hackersData" :key="h.github_id" :value="h.github_id">
              {{ h.github_id }}
            </a-select-option>
          </a-select>
        </div>

        <div class="arl-filter-item">
          <span class="arl-filter-label">{{ pageText('pages.githubHackerEventTypeLabel') }}</span>
          <a-select
            v-model:value="historyFilter.event_type"
            size="small"
            class="gh-width-120"
            @change="fetchHackersHistory"
          >
            <a-select-option value="">{{ pageText('pages.githubHackerEventAll') }}</a-select-option>
            <a-select-option value="repo">{{ pageText('pages.githubHackerEventRepo') }}</a-select-option>
            <a-select-option value="star">{{ pageText('pages.githubHackerEventStar') }}</a-select-option>
            <a-select-option value="gist">{{ pageText('pages.githubHackerEventGist') }}</a-select-option>
          </a-select>
        </div>

        <a-input
          v-model:value="historyFilter.q"
          :placeholder="pageText('pages.githubDrawerRepoSearchPlaceholder')"
          size="small"
          class="gh-width-220"
          allowClear
          @pressEnter="fetchHackersHistory"
        >
          <template #suffix><search-outlined class="gh-input-icon" @click="fetchHackersHistory" /></template>
        </a-input>
      </div>

      <a-table
        :loading="historyLoading"
        :dataSource="hackersHistoryData"
        :columns="historyColumns"
        :pagination="{ pageSize: globalPageSize, showSizeChanger: true, pageSizeOptions: $pageSizeOptions, size: 'small' }"
        size="small"
        :rowKey="(r) => `${r.event_type || 'repo'}:${r.owner || ''}:${r.gist_id || r.full_name}`"
      >
        <template #emptyText>
          <ArlEmpty :description="pageText('tasks.noData')" compact />
        </template>
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'full_name'">
            <div>
              <div class="gh-repo-line">
                <a-tag :color="hackerEventTypeColor(record.event_type)" class="gh-mini-rule-tag">
                  {{ hackerEventTypeLabel(record.event_type) }}
                </a-tag>
                <a
                  :href="record.html_url || `https://github.com/${record.full_name}`"
                  target="_blank"
                  rel="noopener noreferrer"
                  class="gh-primary-link"
                >
                  {{ record.full_name }} <link-outlined />
                </a>
              </div>
              <div v-if="record.description" class="gh-sub-caption">{{ record.description }}</div>
            </div>
          </template>
          <template v-else-if="column.key === 'meta'">
            <div class="gh-meta-stack">
              <a-tag v-if="record.language" color="geekblue">{{ record.language }}</a-tag>
              <span v-if="record.event_type !== 'gist' && record.stargazers_count !== undefined" class="gh-time-text">★ {{ record.stargazers_count }}</span>
            </div>
          </template>
          <template v-else-if="column.key === 'insert_time'">
            <span class="gh-time-text">{{ record.starred_at || record.created_at || record.insert_time }}</span>
          </template>
          <template v-else-if="column.key === 'action'">
            <a-button v-if="record.event_type !== 'gist'" size="small" @click="copyCloneForRepo(record.full_name)">git clone</a-button>
            <a v-else :href="record.html_url" target="_blank" rel="noopener noreferrer">
              <a-button size="small">{{ pageText('pages.view') }}</a-button>
            </a>
          </template>
        </template>
      </a-table>
    </a-drawer>

    <!-- ================= 抽屉 4: 工具更新日志与产物预览抽屉 ================= -->
    <a-drawer
      :title="pageText('pages.githubToolReleaseDrawerTitle', { name: extractRepoSlugFromApiUrl(toolNotesRecord?.repo_url) || '' })"
      placement="right"
      :width="640"
      :open="toolNotesDrawerVisible"
      @close="toolNotesDrawerVisible = false"
    >
      <template v-if="toolNotesRecord">
        <div class="gh-drawer-summary-bar">
          <div class="gh-repo-line">
            <a-tag color="cyan">{{ toolNotesRecord.last_tag || pageText('pages.noVersionAvailable') }}</a-tag>
            <a-tag v-if="toolNotesRecord.track_mode" :color="toolTrackModeColor(toolNotesRecord.track_mode)">
              {{ toolTrackModeLabel(toolNotesRecord.track_mode) }}
            </a-tag>
            <span class="gh-time-text">{{ toolNotesRecord.last_commit_time || '-' }}</span>
          </div>
          <a
            v-if="toolNotesRecord.release_url"
            :href="toolNotesRecord.release_url"
            target="_blank"
            rel="noopener noreferrer"
          >
            <a-button size="small" type="primary" ghost>{{ pageText('pages.githubToolReleasePage') }}</a-button>
          </a>
        </div>
        <div v-if="toolNotesRecord.release_assets?.length" class="gh-assets-box">
          <div class="gh-commits-title">{{ pageText('pages.githubToolAssetsTitle', { count: toolNotesRecord.release_assets.length }) }}</div>
          <div v-for="asset in toolNotesRecord.release_assets" :key="asset.name" class="gh-asset-row">
            <a :href="asset.download_url" target="_blank" rel="noopener noreferrer" class="gh-primary-link">
              {{ asset.name }} <link-outlined />
            </a>
            <span class="gh-time-text">{{ formatAssetBytes(asset.size) }}</span>
          </div>
        </div>
        <pre v-if="toolNotesRecord.release_notes" class="gh-release-notes-box">{{ toolNotesRecord.release_notes }}</pre>
        <ArlEmpty v-else :description="pageText('pages.githubToolNoReleaseNotes')" compact />
      </template>
    </a-drawer>

    <!-- ================= 抽屉 4.5: CVE 聚合 PoC 列表抽屉 ================= -->
    <a-drawer
      :title="pageText('pages.githubCvePocDrawerTitle', { cve: cvePocDrawerRecord?.cve_name || '' })"
      placement="right"
      :width="660"
      :open="cvePocDrawerVisible"
      @close="cvePocDrawerVisible = false"
    >
      <template v-if="cvePocDrawerRecord">
        <a-alert
          v-if="(cvePocDrawerRecord.poc_count || 0) > (cvePocDrawerRecord.poc_repos?.length || 0)"
          type="info"
          show-icon
          class="gh-drawer-msg-alert"
          :message="pageText('pages.githubCvePocTruncatedHint', { total: formatCvePocCount(cvePocDrawerRecord), shown: cvePocDrawerRecord.poc_repos.length })"
        />
        <div v-for="poc in (cvePocDrawerRecord.poc_repos || [])" :key="poc.full_name" class="gh-poc-card">
          <div class="gh-repo-line">
            <a :href="poc.html_url" target="_blank" rel="noopener noreferrer" class="gh-primary-link">
              {{ poc.full_name }} <link-outlined />
            </a>
            <a-tag color="blue">{{ pageText('pages.githubCveQualityScore', { score: poc.quality_score ?? 0 }) }}</a-tag>
            <a-tag v-if="poc.language" color="geekblue">{{ poc.language }}</a-tag>
            <span class="gh-time-text">★ {{ poc.stars || 0 }}</span>
            <a-tag v-if="poc.risk_flags?.includes('commercial_lure') || poc.risk_flags?.includes('suspicious_lure')" color="warning">
              {{ pageText('pages.githubCveSuspiciousPocTag') }}
            </a-tag>
            <a-button size="small" type="link" class="gh-mini-op" @click="copyCloneForRepo(poc.html_url)">git clone</a-button>
          </div>
          <div v-if="poc.description" class="gh-sub-caption">{{ poc.description }}</div>
        </div>
      </template>
    </a-drawer>

    <!-- ================= 抽屉 5: 单次任务 / 策略详情抽屉 ================= -->
    <a-drawer
      :title="resultDrawerTitle"
      placement="right"
      :width="960"
      :open="resultDrawerVisible"
      @close="closeResultDrawer"
    >
      <div class="gh-drawer-summary-bar">
        <div class="gh-repo-line">
          <a-tag :color="resultDrawerType === 'task' ? 'blue' : 'purple'">
            {{ resultDrawerType === 'task' ? pageText('pages.oneTimeScanningTasks') : pageText('pages.recurringMonitoringPolicy') }}
          </a-tag>
          <span class="gh-drawer-title-name">{{ resultCurrentRecord?.name }}</span>
          <span class="page-summary-caption">{{ pageText('pages.keyword') }} {{ resultCurrentRecord?.keyword }}</span>
        </div>
        <div class="gh-row-actions">
          <a-button size="small" @click="jumpToFindingsFromDrawer">
            {{ pageText('pages.githubViewInOverview') }}
          </a-button>
          <a-button type="dashed" size="small" :loading="resultLoading" @click="fetchResultData">
            <template #icon><sync-outlined /></template> {{ pageText('tasks.refresh') }}
          </a-button>
        </div>
      </div>

      <a-alert
        v-if="resultDrawerType === 'task' && resultCurrentRecord?.error_msg"
        type="error"
        show-icon
        class="gh-drawer-msg-alert"
        :message="pageText('pages.githubTaskErrorAlertTitle')"
        :description="resultCurrentRecord.error_msg"
      />
      <a-alert
        v-else-if="resultDrawerType === 'task' && resultCurrentRecord?.warning_msg"
        type="warning"
        show-icon
        class="gh-drawer-msg-alert"
        :message="pageText('pages.githubTaskWarningAlertTitle')"
        :description="resultCurrentRecord.warning_msg"
      />
      <a-alert
        v-if="resultDrawerType === 'task' && resultCurrentRecord?.truncated"
        type="info"
        show-icon
        class="gh-drawer-msg-alert"
        :message="pageText('pages.githubTruncatedAlertTitle')"
        :description="pageText('pages.githubTruncatedTooltip', { total: resultCurrentRecord.api_total_count || 0 })"
      />

      <a-tabs v-model:activeKey="resultActiveTab" type="card" class="arl-detail-tabs">
        <a-tab-pane key="result" :tab="pageText('pages.codeLeakFindings')">
          <div class="gh-drawer-filter-row">
            <a-input
              size="small"
              v-model:value="resultSearchForm.repo_full_name"
              :placeholder="pageText('pages.repositoryEGUserRepo')"
              class="page-width-180"
              allowClear
              @pressEnter="onResultSearch"
            />
            <a-input
              size="small"
              v-model:value="resultSearchForm.path"
              :placeholder="pageText('pages.filePathEGConfigPy')"
              class="page-width-180"
              allowClear
              @pressEnter="onResultSearch"
            />
            <a-input
              size="small"
              v-model:value="resultSearchForm.human_content"
              :placeholder="pageText('pages.keywordInCode')"
              class="page-width-180"
              allowClear
              @pressEnter="onResultSearch"
            />
            <a-button size="small" @click="resetResultSearch">{{ pageText('assets.reset') }}</a-button>
          </div>

          <a-table
            :loading="resultLoading"
            :dataSource="resultDataSource"
            :columns="resultColumns"
            :pagination="false"
            size="small"
            rowKey="_id"
          >
            <template #emptyText>
              <ArlEmpty :description="pageText('pages.noCodeLeakFindings')" />
            </template>
            <template #bodyCell="{ column, record }">
              <template v-if="column.key === 'repo_full_name'">
                <a :href="`https://github.com/${record.repo_full_name}`" target="_blank" rel="noopener noreferrer" class="gh-primary-link">
                  {{ record.repo_full_name }} <link-outlined />
                </a>
                <div class="gh-drawer-triage-inline">
                  <a-tag :color="triageStatusColor(record.triage_status)">
                    {{ triageStatusLabel(record.triage_status) }}
                  </a-tag>
                  <a-button size="small" type="link" @click="updateTriageStatus([record.hash_md5], 'confirmed')">
                    {{ pageText('pages.githubMarkConfirmed') }}
                  </a-button>
                  <a-button size="small" type="link" @click="updateTriageStatus([record.hash_md5], 'false_positive')">
                    {{ pageText('pages.githubMarkFalsePositive') }}
                  </a-button>
                </div>
              </template>
              <template v-else-if="column.key === 'path'">
                <a
                  :href="record.html_url || `https://github.com/${record.repo_full_name}/blob/HEAD/${record.path}`"
                  target="_blank"
                  rel="noopener noreferrer"
                  style="word-break: break-all;"
                >
                  {{ record.path }}
                </a>
              </template>
              <template v-else-if="column.key === 'human_content'">
                <GithubCodeReader
                  :content="record.human_content"
                  :keyword="record.keyword"
                  :html-url="record.html_url"
                  :repo-full-name="record.repo_full_name"
                  max-height="200px"
                  compact
                  @expand="openFindingDetailDrawer(record)"
                />
              </template>
              <template v-else-if="column.key === 'keyword'">
                <a-tag color="blue">{{ record.keyword }}</a-tag>
              </template>
              <template v-else-if="column.key === 'commit_date'">
                <span class="gh-time-text">{{ record.commit_date || record.insert_time || '-' }}</span>
              </template>
            </template>
          </a-table>

          <div class="arl-pagination-bar">
            <div class="pagination-info">
              {{ pageText('tasks.paginationSummary', { pages: Math.ceil(resultPagination.total / resultPagination.pageSize) || 1, total: resultPagination.total }) }}
            </div>
            <a-pagination
              size="small"
              :pageSizeOptions="$pageSizeOptions"
              v-model:current="resultPagination.current"
              v-model:pageSize="resultPagination.pageSize"
              :total="resultPagination.total"
              show-size-changer
              @change="handleResultTableChange"
              @showSizeChange="handleResultTableChange"
            />
          </div>
        </a-tab-pane>

        <a-tab-pane v-if="resultDrawerType === 'task'" key="log" :tab="pageText('pages.taskLogs')">
          <div ref="resultTerminalContainer" class="arl-mono-terminal gh-log-terminal">
            <div v-for="(log, idx) in resultLogDataSource" :key="log._id || idx" class="gh-log-line">
              <span class="gh-log-time">[{{ log.create_time }}]</span>
              <span :class="`gh-log-level is-${log.level || 'info'}`">[{{ (log.level || 'info').toUpperCase() }}]</span>
              <span v-if="log.title" class="gh-log-title">[{{ log.title }}]</span>
              <span>{{ log.message }}</span>
            </div>
            <div v-if="resultLogDataSource.length === 0 && !resultLogLoading" class="page-log-empty">{{ pageText('pages.systemNoLogsYet') }}</div>
            <div v-if="resultLogLoading" class="page-log-empty">{{ pageText('tasks.systemLoadingLogs') }}</div>
          </div>
        </a-tab-pane>
      </a-tabs>
    </a-drawer>

    <!-- ================= 弹窗 1: 监控策略弹窗 (场景化极简首屏 + 高级设置折叠) ================= -->
    <a-modal
      v-model:open="schedulerModalVisible"
      :title="schedulerIsEdit ? pageText('pages.editPolicy') : pageText('pages.addPolicy')"
      @ok="submitSchedulerModal"
      :confirmLoading="schedulerSubmitLoading"
      width="580px"
      :okText="pageText('pages.confirm')"
      :cancelText="pageText('tasks.cancel')"
      destroyOnClose
      wrapClassName="arl-theme-modal"
    >
      <a-form :model="schedulerForm" layout="vertical" class="page-modal-form gh-compact-modal-form">
        <!-- 1. 扫描目标 / 表达式 -->
        <a-form-item
          v-if="schedulerForm.query_mode === 'template'"
          :label="pageText('pages.githubScanTargetLabel')"
          required
          class="gh-compact-item"
        >
          <a-input
            v-model:value="schedulerForm.target_expr"
            :placeholder="pageText('pages.githubScanTargetPlaceholder')"
            allowClear
          />
        </a-form-item>

        <a-form-item
          v-else
          required
          class="gh-compact-item"
          :validate-status="schedulerKeywordError ? 'error' : undefined"
          :help="schedulerKeywordError || undefined"
        >
          <template #label>
            <div class="gh-label-with-link">
              <span>{{ pageText('pages.keywordLabel2') }}</span>
              <a
                v-if="schedulerForm.keyword && schedulerForm.keyword.trim()"
                :href="buildGithubWebSearchUrl(schedulerForm.keyword)"
                target="_blank"
                rel="noopener noreferrer"
                class="gh-web-verify-link"
              >
                {{ pageText('pages.githubVerifyOnWeb') }} <link-outlined />
              </a>
            </div>
          </template>
          <a-input
            v-model:value="schedulerForm.keyword"
            :placeholder="pageText('pages.enterAKeyword')"
            allowClear
          />
          <div class="gh-preset-chips gh-preset-chips-tight">
            <a-tag
              v-for="preset in dorkPresetsList"
              :key="preset.id"
              color="blue"
              class="gh-clickable-tag"
              @click="schedulerForm.keyword = applyDorkPresetHelper(schedulerForm.keyword, preset)"
            >
              + {{ pageText(preset.labelKey) }}
            </a-tag>
          </div>
        </a-form-item>

        <!-- 2. 扫描场景卡片 -->
        <a-form-item :label="pageText('pages.githubScanScenarioLabel')" class="gh-compact-item">
          <div class="gh-scenario-grid">
            <div
              v-for="preset in scanPresetsList"
              :key="preset.id"
              :class="['gh-scenario-card', { 'is-active': schedulerForm.scan_preset === preset.id }]"
              @click="applyScanPreset(schedulerForm, preset.id)"
            >
              <div class="gh-scenario-head">
                <span class="gh-scenario-title">{{ pageText(preset.labelKey) }}</span>
                <span class="gh-scenario-badge">{{ pageText(preset.badgeKey) }}</span>
              </div>
              <div class="gh-scenario-desc">{{ pageText(preset.descKey) }}</div>
            </div>
          </div>
        </a-form-item>

        <!-- 3. 策略专属：执行频率 + 告警推送 -->
        <a-form-item :label="pageText('pages.cronExpression')" required class="gh-compact-item">
          <div class="gh-cron-quick-row">
            <a-radio-group
              :value="schedulerCronCustom ? 'custom' : schedulerForm.cron"
              button-style="solid"
              size="small"
              @change="(e) => handleSchedulerCronModeChange(e.target.value)"
            >
              <a-radio-button v-for="cp in cronPresetsList" :key="cp.cron" :value="cp.cron">
                {{ pageText(cp.labelKey) }}
              </a-radio-button>
              <a-radio-button value="custom">{{ pageText('pages.githubCronCustomLabel') }}</a-radio-button>
            </a-radio-group>
          </div>
          <a-input
            v-if="schedulerCronCustom"
            v-model:value="schedulerForm.cron"
            size="small"
            class="gh-cron-custom-input"
            :placeholder="pageText('pages.enterACronExpressionEG30')"
          />
        </a-form-item>

        <a-form-item :label="pageText('pages.githubPushMinRiskLabel')" class="gh-compact-item">
          <a-radio-group v-model:value="schedulerForm.push_min_risk" button-style="solid" size="small">
            <a-radio-button value="all">{{ pageText('pages.githubPushRiskAll') }}</a-radio-button>
            <a-radio-button value="medium">{{ pageText('pages.githubPushRiskMedium') }}</a-radio-button>
            <a-radio-button value="high">{{ pageText('pages.githubPushRiskHigh') }}</a-radio-button>
          </a-radio-group>
        </a-form-item>

        <!-- 4. 可折叠高级设置 -->
        <div class="gh-advanced-section">
          <div class="gh-advanced-toggle" @click="schedulerAdvancedOpen = !schedulerAdvancedOpen">
            <span class="gh-advanced-title">
              <down-outlined v-if="schedulerAdvancedOpen" />
              <right-outlined v-else />
              {{ pageText('pages.githubAdvancedSettingsLabel') }}
            </span>
            <span class="gh-advanced-summary">{{ schedulerAdvancedSummary }}</span>
          </div>

          <div v-if="schedulerAdvancedOpen" class="gh-advanced-body">
            <a-form-item :label="pageText('tasks.policyName')" class="gh-compact-item">
              <a-input
                v-model:value="schedulerForm.name"
                size="small"
                :placeholder="pageText('pages.githubAutoNamePlaceholder')"
                allowClear
              />
            </a-form-item>

            <a-form-item :label="pageText('pages.githubChannelsLabel')" class="gh-compact-item">
              <a-checkbox-group v-model:value="schedulerForm.channels" class="gh-compact-check-wrap">
                <a-tooltip v-for="ch in githubChannelsList" :key="ch.id" :title="pageText(ch.descKey)">
                  <a-checkbox :value="ch.id">{{ pageText(ch.labelKey) }}</a-checkbox>
                </a-tooltip>
              </a-checkbox-group>
            </a-form-item>

            <a-form-item
              v-if="schedulerForm.query_mode === 'template'"
              :label="pageText('pages.githubIntentTemplatesLabel')"
              class="gh-compact-item"
            >
              <a-checkbox-group v-model:value="schedulerForm.intent_templates" class="gh-compact-check-wrap">
                <a-tooltip v-for="tpl in intentTemplatesList" :key="tpl.id" :title="pageText(tpl.descKey)">
                  <a-checkbox :value="tpl.id">{{ pageText(tpl.labelKey) }}</a-checkbox>
                </a-tooltip>
              </a-checkbox-group>
              <div v-if="schedulerCompiledPreview.length > 0" class="gh-compiled-preview">
                {{ pageText('pages.githubCompiledSubqueryCount', { count: schedulerCompiledPreview.length }) }}
                <code>{{ schedulerCompiledPreview.slice(0, 2).join(' | ') }}</code>
              </div>
            </a-form-item>

            <a-form-item :label="pageText('pages.githubExcludeKeywordsLabel')" class="gh-compact-item">
              <a-input
                v-model:value="schedulerForm.exclude_keywords_text"
                size="small"
                :placeholder="pageText('pages.githubExcludeKeywordsPlaceholder')"
                allowClear
              />
            </a-form-item>

            <div class="gh-advanced-switches-row">
              <div v-if="schedulerForm.query_mode === 'raw'" class="gh-advanced-switch-item">
                <a-switch v-model:checked="schedulerForm.use_builtin_rules" size="small" />
                <span>{{ pageText('pages.githubUseBuiltinRulesLabel') }}</span>
                <a-tooltip>
                  <template #title>
                    <div>{{ pageText('pages.githubUseBuiltinRulesHint') }}</div>
                    <div v-for="bucket in builtinBucketsList" :key="bucket">{{ bucket }}</div>
                  </template>
                  <question-circle-outlined class="gh-help-icon" />
                </a-tooltip>
              </div>
              <div class="gh-advanced-switch-item">
                <a-switch v-model:checked="schedulerForm.enable_size_sharding" size="small" />
                <span>{{ pageText('pages.githubSizeShardingLabel') }}</span>
                <a-tooltip :title="pageText('pages.githubSizeShardingHint')">
                  <question-circle-outlined class="gh-help-icon" />
                </a-tooltip>
              </div>
            </div>
          </div>
        </div>
      </a-form>
    </a-modal>

    <!-- ================= 弹窗 2: 单次扫描弹窗 (场景化极简首屏 + 高级设置折叠) ================= -->
    <a-modal
      v-model:open="taskModalVisible"
      :title="pageText('pages.newOneTimeScan')"
      @ok="submitTaskModal"
      :confirmLoading="taskSubmitLoading"
      width="580px"
      :okText="pageText('pages.confirm')"
      :cancelText="pageText('tasks.cancel')"
      destroyOnClose
      wrapClassName="arl-theme-modal"
    >
      <a-form :model="taskForm" layout="vertical" class="page-modal-form gh-compact-modal-form">
        <!-- 1. 扫描目标 / 表达式 -->
        <a-form-item
          v-if="taskForm.query_mode === 'template'"
          :label="pageText('pages.githubScanTargetLabel')"
          required
          class="gh-compact-item"
        >
          <a-input
            v-model:value="taskForm.target_expr"
            :placeholder="pageText('pages.githubScanTargetPlaceholder')"
            allowClear
          />
        </a-form-item>

        <a-form-item
          v-else
          required
          class="gh-compact-item"
          :validate-status="taskKeywordError ? 'error' : undefined"
          :help="taskKeywordError || undefined"
        >
          <template #label>
            <div class="gh-label-with-link">
              <span>{{ pageText('pages.keywordLabel2') }}</span>
              <a
                v-if="taskForm.keyword && taskForm.keyword.trim()"
                :href="buildGithubWebSearchUrl(taskForm.keyword)"
                target="_blank"
                rel="noopener noreferrer"
                class="gh-web-verify-link"
              >
                {{ pageText('pages.githubVerifyOnWeb') }} <link-outlined />
              </a>
            </div>
          </template>
          <a-input
            v-model:value="taskForm.keyword"
            :placeholder="pageText('pages.enterAKeyword')"
            allowClear
          />
          <div class="gh-preset-chips gh-preset-chips-tight">
            <a-tag
              v-for="preset in dorkPresetsList"
              :key="preset.id"
              color="blue"
              class="gh-clickable-tag"
              @click="taskForm.keyword = applyDorkPresetHelper(taskForm.keyword, preset)"
            >
              + {{ pageText(preset.labelKey) }}
            </a-tag>
          </div>
        </a-form-item>

        <!-- 2. 扫描场景卡片 -->
        <a-form-item :label="pageText('pages.githubScanScenarioLabel')" class="gh-compact-item">
          <div class="gh-scenario-grid">
            <div
              v-for="preset in scanPresetsList"
              :key="preset.id"
              :class="['gh-scenario-card', { 'is-active': taskForm.scan_preset === preset.id }]"
              @click="applyScanPreset(taskForm, preset.id)"
            >
              <div class="gh-scenario-head">
                <span class="gh-scenario-title">{{ pageText(preset.labelKey) }}</span>
                <span class="gh-scenario-badge">{{ pageText(preset.badgeKey) }}</span>
              </div>
              <div class="gh-scenario-desc">{{ pageText(preset.descKey) }}</div>
            </div>
          </div>
        </a-form-item>

        <!-- 3. 可折叠高级设置 -->
        <div class="gh-advanced-section">
          <div class="gh-advanced-toggle" @click="taskAdvancedOpen = !taskAdvancedOpen">
            <span class="gh-advanced-title">
              <down-outlined v-if="taskAdvancedOpen" />
              <right-outlined v-else />
              {{ pageText('pages.githubAdvancedSettingsLabel') }}
            </span>
            <span class="gh-advanced-summary">{{ taskAdvancedSummary }}</span>
          </div>

          <div v-if="taskAdvancedOpen" class="gh-advanced-body">
            <a-form-item :label="pageText('assets.taskName')" class="gh-compact-item">
              <a-input
                v-model:value="taskForm.name"
                size="small"
                :placeholder="pageText('pages.githubAutoNamePlaceholder')"
                allowClear
              />
            </a-form-item>

            <a-form-item :label="pageText('pages.githubChannelsLabel')" class="gh-compact-item">
              <a-checkbox-group v-model:value="taskForm.channels" class="gh-compact-check-wrap">
                <a-tooltip v-for="ch in githubChannelsList" :key="ch.id" :title="pageText(ch.descKey)">
                  <a-checkbox :value="ch.id">{{ pageText(ch.labelKey) }}</a-checkbox>
                </a-tooltip>
              </a-checkbox-group>
            </a-form-item>

            <a-form-item
              v-if="taskForm.query_mode === 'template'"
              :label="pageText('pages.githubIntentTemplatesLabel')"
              class="gh-compact-item"
            >
              <a-checkbox-group v-model:value="taskForm.intent_templates" class="gh-compact-check-wrap">
                <a-tooltip v-for="tpl in intentTemplatesList" :key="tpl.id" :title="pageText(tpl.descKey)">
                  <a-checkbox :value="tpl.id">{{ pageText(tpl.labelKey) }}</a-checkbox>
                </a-tooltip>
              </a-checkbox-group>
              <div v-if="taskCompiledPreview.length > 0" class="gh-compiled-preview">
                {{ pageText('pages.githubCompiledSubqueryCount', { count: taskCompiledPreview.length }) }}
                <code>{{ taskCompiledPreview.slice(0, 2).join(' | ') }}</code>
              </div>
            </a-form-item>

            <a-form-item :label="pageText('pages.githubExcludeKeywordsLabel')" class="gh-compact-item">
              <a-input
                v-model:value="taskForm.exclude_keywords_text"
                size="small"
                :placeholder="pageText('pages.githubExcludeKeywordsPlaceholder')"
                allowClear
              />
            </a-form-item>

            <div class="gh-advanced-switches-row">
              <div v-if="taskForm.query_mode === 'raw'" class="gh-advanced-switch-item">
                <a-switch v-model:checked="taskForm.use_builtin_rules" size="small" />
                <span>{{ pageText('pages.githubUseBuiltinRulesLabel') }}</span>
                <a-tooltip>
                  <template #title>
                    <div>{{ pageText('pages.githubUseBuiltinRulesHint') }}</div>
                    <div v-for="bucket in builtinBucketsList" :key="bucket">{{ bucket }}</div>
                  </template>
                  <question-circle-outlined class="gh-help-icon" />
                </a-tooltip>
              </div>
              <div class="gh-advanced-switch-item">
                <a-switch v-model:checked="taskForm.enable_size_sharding" size="small" />
                <span>{{ pageText('pages.githubSizeShardingLabel') }}</span>
                <a-tooltip :title="pageText('pages.githubSizeShardingHint')">
                  <question-circle-outlined class="gh-help-icon" />
                </a-tooltip>
              </div>
            </div>
          </div>
        </div>
      </a-form>
    </a-modal>

    <!-- ================= 弹窗 3: 工具监控新增 (批量 + 常用安全工具包) ================= -->
    <a-modal
      v-model:open="toolModalVisible"
      :title="pageText('pages.monitorATool')"
      @ok="submitToolModal"
      :confirmLoading="toolSubmitLoading"
      width="580px"
      :okText="pageText('pages.confirm')"
      :cancelText="pageText('tasks.cancel')"
      destroyOnClose
      wrapClassName="arl-theme-modal"
    >
      <a-form :label-wrap="true" :model="toolForm" layout="vertical" class="page-modal-form">
        <a-form-item :label="pageText('pages.repositoryUrl')" required :extra="pageText('pages.githubAddToolsBatchHint')">
          <a-textarea
            v-model:value="toolForm.repo_url"
            :rows="4"
            :placeholder="pageText('pages.githubToolsBatchPlaceholder')"
          />
        </a-form-item>
        <a-form-item>
          <a-checkbox v-model:checked="toolForm.include_prerelease">
            {{ pageText('pages.githubToolIncludePrerelease') }}
          </a-checkbox>
        </a-form-item>
        <div class="gh-preset-block">
          <div class="gh-preset-label">{{ pageText('pages.githubPresetToolsLabel') }}</div>
          <div class="gh-preset-chips">
            <a-tag
              v-for="tool in redteamToolPresetsList"
              :key="tool.repo"
              color="cyan"
              class="gh-clickable-tag"
              @click="appendToolPreset(tool.repo)"
            >
              + {{ tool.repo }}
            </a-tag>
          </div>
        </div>
      </a-form>
    </a-modal>

    <!-- ================= 弹窗 4: 研究员监控新增 (支持批量) ================= -->
    <a-modal
      v-model:open="hackerModalVisible"
      :title="pageText('pages.monitorAResearcher')"
      @ok="submitHackerModal"
      :confirmLoading="hackerSubmitLoading"
      width="540px"
      :okText="pageText('pages.confirm')"
      :cancelText="pageText('tasks.cancel')"
      destroyOnClose
      wrapClassName="arl-theme-modal"
    >
      <a-form :label-wrap="true" :model="hackerForm" layout="vertical" class="page-modal-form">
        <a-form-item label="GitHub ID" required :extra="pageText('pages.githubAddHackersHint')">
          <a-textarea
            v-model:value="hackerForm.github_id"
            :rows="4"
            :placeholder="pageText('pages.githubHackersBatchPlaceholder')"
          />
        </a-form-item>
      </a-form>
    </a-modal>
  </div>
</template>

<script setup>
import { useI18n } from 'vue-i18n';
defineOptions({ name: 'GithubManage' });
import { ref, reactive, onMounted, onActivated, onDeactivated, onUnmounted, computed, watch, nextTick, createVNode } from 'vue';
import { useRouter, useRoute } from 'vue-router';
import request from '../utils/request';
import { message, Modal } from 'ant-design-vue';
import {
  SearchOutlined,
  SyncOutlined,
  LinkOutlined,
  ClockCircleOutlined,
  GithubOutlined,
  SafetyOutlined,
  RadarChartOutlined,
  KeyOutlined,
  ReloadOutlined,
  PlusOutlined,
  ThunderboltOutlined,
  UndoOutlined,
  DownloadOutlined,
  DownOutlined,
  RightOutlined,
  QuestionCircleOutlined,
  EyeInvisibleOutlined,
  EyeOutlined,
  CheckOutlined,
  CloseOutlined,
  CopyOutlined,
  HistoryOutlined,
  ExclamationCircleOutlined,
  WarningOutlined,
  FilterOutlined,
} from '@ant-design/icons-vue';
import { useGlobalPageSize } from '../utils/useGlobalPageSize';
import { useSticky } from '../utils/useSticky';
import { TASK_STATUS_LABEL, formatTaskStatus, formatTaskStatusColor, isGithubStageStatus } from '../constants/taskStatus';
import { copyText } from '../utils/clipboard';
import GithubCodeReader from '../components/github/GithubCodeReader.vue';
import {
  GITHUB_BUILTIN_BUCKETS,
  GITHUB_CHANNELS,
  GITHUB_SCAN_PRESETS,
  GITHUB_DORK_PRESETS,
  GITHUB_INTENT_TEMPLATES,
  GITHUB_CRON_PRESETS,
  REDTEAM_TOOL_PRESETS,
  applyDorkPreset,
  buildAutoScanName,
  buildGithubWebSearchUrl,
  inferScanPreset,
  previewTemplateSubqueries,
  validateGithubCodeQuery,
  parseMultilineList,
  extractRepoSlugFromApiUrl,
  toGithubWebUrl,
  buildGitCloneCmd,
} from '../utils/githubHelpers';

const { t: pageText } = useI18n({ useScope: 'global' });
const router = useRouter();
const route = useRoute();
const globalPageSize = useGlobalPageSize(10);

const actionBarRef = ref(null);
const { stickyConfig } = typeof useSticky === 'function' ? useSticky(actionBarRef) : { stickyConfig: computed(() => false) };

const dorkPresetsList = computed(() => GITHUB_DORK_PRESETS);
const githubChannelsList = computed(() => GITHUB_CHANNELS);
const scanPresetsList = computed(() => GITHUB_SCAN_PRESETS);
const intentTemplatesList = computed(() => GITHUB_INTENT_TEMPLATES);
const cronPresetsList = computed(() => GITHUB_CRON_PRESETS);
const builtinBucketsList = computed(() => GITHUB_BUILTIN_BUCKETS);
const redteamToolPresetsList = computed(() => REDTEAM_TOOL_PRESETS);

const applyDorkPresetHelper = (current, preset) => applyDorkPreset(current, preset);

const applyScanPreset = (form, presetId) => {
  const preset = GITHUB_SCAN_PRESETS.find(p => p.id === presetId);
  if (!preset) return;
  const prevMode = form.query_mode;
  if (preset.query_mode === 'raw' && prevMode === 'template' && !(form.keyword || '').trim() && (form.target_expr || '').trim()) {
    form.keyword = form.target_expr.trim();
  } else if (preset.query_mode === 'template' && prevMode === 'raw' && !(form.target_expr || '').trim() && (form.keyword || '').trim()) {
    form.target_expr = form.keyword.trim();
  }
  form.scan_preset = preset.id;
  form.query_mode = preset.query_mode;
  form.channels = [...preset.channels];
  form.intent_templates = [...preset.intent_templates];
};

const formatAdvancedSummary = (form) => {
  const parts = [];
  const activeChs = Array.isArray(form.channels) && form.channels.length > 0 ? form.channels : ['code'];
  if (activeChs.length === 1 && activeChs[0] === 'code') {
    parts.push(pageText('pages.githubChannelCode'));
  } else {
    parts.push(pageText('pages.githubSummaryChannels', { count: activeChs.length }));
  }
  if (form.query_mode === 'template') {
    parts.push(pageText('pages.githubSummaryTemplates', { count: (form.intent_templates || []).length }));
  } else {
    parts.push(pageText('pages.githubSummaryCustomDork'));
  }
  const excludes = parseMultilineList(form.exclude_keywords_text || '');
  if (excludes.length > 0) {
    parts.push(pageText('pages.githubSummaryExcludes', { count: excludes.length }));
  }
  if (!(form.name || '').trim()) {
    parts.push(pageText('pages.githubSummaryAutoName'));
  }
  return parts.join(' · ');
};

const formatGithubQueryError = (keyword) => {
  if (!keyword || !keyword.trim()) return '';
  const check = validateGithubCodeQuery(keyword);
  if (check.valid) return '';
  if (check.code === 'regex') return pageText('pages.githubQueryErrRegex');
  if (check.code === 'parentheses') return pageText('pages.githubQueryErrParens');
  if (check.code === 'or_operator') return pageText('pages.githubQueryErrOr');
  if (check.code === 'unsupported_qualifier') {
    return pageText('pages.githubQueryErrUnsupportedQual', { qualifier: check.params.qualifier });
  }
  if (check.code === 'too_many_operators') {
    return pageText('pages.githubQueryErrTooManyOps', { count: check.params.count, max: check.params.max });
  }
  if (check.code === 'missing_term') return pageText('pages.githubQueryErrMissingTerm');
  if (check.code === 'too_long') {
    return pageText('pages.githubQueryErrTooLong', { length: check.params.length, max: check.params.max });
  }
  return pageText('pages.githubQueryErrEmpty');
};

const goToGithubTokenConfig = () => {
  router.push({ path: '/systemSettings', query: { tab: 'api_config', focus: 'github_token' } });
};

const goToNucleiSearch = (cveName) => {
  router.push({ path: '/pocList', query: { tab: 'nuclei', search: cveName } });
};

// ==========================================
// 顶层双域切换 & 路由同步
// ==========================================
const mainTab = ref('dlp');
const activeTabDlp = ref('findings');
const activeTabTi = ref('cve_history');
const autoPollEnabled = ref(true);
const isRefreshingActive = ref(false);

const applyRouteTabQuery = (tabVal) => {
  if (!tabVal) return;
  if (['findings', 'scheduler', 'task'].includes(tabVal)) {
    mainTab.value = 'dlp';
    activeTabDlp.value = tabVal;
  } else if (['cve_history', 'tools_target', 'hackers_target'].includes(tabVal)) {
    mainTab.value = 'ti';
    activeTabTi.value = tabVal;
  }
};

const switchMainTab = (tab) => {
  mainTab.value = tab;
};

// ==========================================
// Token 与三桶限流状态
// ==========================================
const tokenChecking = ref(false);
const tokenStatus = reactive({
  status: '',
  msg: '',
  pool_size: 0,
  healthy_count: 0,
  core: { remaining: 0, limit: 0 },
  search: { remaining: 0, limit: 0 },
  code_search: { remaining: 0, limit: 0 },
  tokens: [],
});

const fetchTokenStatus = async () => {
  tokenChecking.value = true;
  try {
    const res = await request.get('/github_threat/token_status');
    if (res.code === 200 && res.data) {
      tokenStatus.status = res.data.status || '';
      tokenStatus.msg = res.data.msg || '';
      tokenStatus.pool_size = Number(res.data.pool_size || 0);
      tokenStatus.healthy_count = Number(res.data.healthy_count || 0);
      tokenStatus.core = res.data.core || { remaining: 0, limit: 0 };
      tokenStatus.search = res.data.search || { remaining: 0, limit: 0 };
      tokenStatus.code_search = res.data.code_search || { remaining: 0, limit: 0 };
      tokenStatus.tokens = Array.isArray(res.data.tokens) ? res.data.tokens : [];
    }
  } catch (error) {
    console.error(error);
  } finally {
    tokenChecking.value = false;
  }
};

const tokenTagColor = computed(() => {
  if (tokenStatus.status === 'valid') return 'success';
  if (tokenStatus.status === 'rate_limited') return 'warning';
  if (['missing', 'invalid', 'error'].includes(tokenStatus.status)) return 'error';
  return 'default';
});

const tokenPillLabel = computed(() => {
  if (!tokenStatus.status) return pageText('pages.githubTokenChecking');
  const hasCodeQuota = (tokenStatus.code_search?.limit ?? 0) > 0;
  const poolPrefix = tokenStatus.pool_size > 1
    ? pageText('pages.githubTokenPoolPrefix', { healthy: tokenStatus.healthy_count, total: tokenStatus.pool_size })
    : '';
  if (tokenStatus.status === 'valid') {
    if (hasCodeQuota) {
      return `${poolPrefix}${pageText('pages.githubTokenHealthyCodePill', {
        code: tokenStatus.code_search?.remaining ?? 0,
        codeLimit: tokenStatus.code_search?.limit ?? 10,
        core: tokenStatus.core?.remaining ?? 0,
      })}`;
    }
    return `${poolPrefix}${pageText('pages.githubTokenHealthyPill', {
      core: tokenStatus.core?.remaining ?? 0,
      search: tokenStatus.search?.remaining ?? 0,
    })}`;
  }
  if (tokenStatus.status === 'rate_limited') {
    if (hasCodeQuota) {
      return pageText('pages.githubTokenRateLimitedCodePill', {
        code: tokenStatus.code_search?.remaining ?? 0,
        codeLimit: tokenStatus.code_search?.limit ?? 10,
      });
    }
    return pageText('pages.githubTokenRateLimitedPill', {
      search: tokenStatus.search?.remaining ?? 0,
      limit: tokenStatus.search?.limit ?? 30,
    });
  }
  if (tokenStatus.status === 'missing') return pageText('pages.githubTokenMissingPill');
  if (tokenStatus.status === 'invalid') return pageText('pages.githubTokenInvalidPill');
  return pageText('pages.githubTokenErrorPill');
});

const tokenTooltipText = computed(() => {
  if ((tokenStatus.code_search?.limit ?? 0) > 0) {
    return pageText('pages.githubTokenQuotaTooltipV2', {
      code: tokenStatus.code_search?.remaining ?? 0,
      codeLimit: tokenStatus.code_search?.limit ?? 10,
      search: tokenStatus.search?.remaining ?? 0,
      searchLimit: tokenStatus.search?.limit ?? 30,
      core: tokenStatus.core?.remaining ?? 0,
      coreLimit: tokenStatus.core?.limit ?? 5000,
    });
  }
  return pageText('pages.githubTokenQuotaTooltip', {
    core: tokenStatus.core?.remaining ?? 0,
    coreLimit: tokenStatus.core?.limit ?? 5000,
    search: tokenStatus.search?.remaining ?? 0,
    searchLimit: tokenStatus.search?.limit ?? 30,
  });
});

const showTokenWarningAlert = computed(() =>
  ['missing', 'invalid', 'error', 'rate_limited'].includes(tokenStatus.status)
);

// ==========================================
// 通用工具：复制、状态格式化、批量确认框
// ==========================================
const copyString = async (text) => {
  if (!text) return;
  try {
    await copyText(text);
    message.success(pageText('pages.copiedToClipboard'));
  } catch {
    message.error(pageText('pages.requestFailed'));
  }
};

const copyCloneForRepo = (repoOrUrl) => {
  const cmd = buildGitCloneCmd(repoOrUrl);
  if (cmd) copyString(cmd);
};

const formatGithubStatusColor = (status) => {
  if (isGithubStageStatus(status)) return 'processing';
  return formatTaskStatusColor(status);
};

const triageStatusColor = (st) => {
  if (st === 'confirmed') return 'error';
  if (st === 'false_positive') return 'default';
  return 'warning';
};

const triageStatusLabel = (st) => {
  if (st === 'confirmed') return pageText('pages.githubTriageConfirmed');
  if (st === 'false_positive') return pageText('pages.githubTriageFalsePositive');
  return pageText('pages.githubTriagePending');
};

const riskLevelColor = (level) => {
  if (level === 'high') return 'error';
  if (level === 'medium') return 'warning';
  return 'default';
};

const riskLevelLabel = (level) => {
  if (level === 'high') return pageText('pages.githubRiskHigh');
  if (level === 'medium') return pageText('pages.githubRiskMedium');
  return pageText('pages.githubRiskLow');
};

const channelTagColor = (ch) => {
  const found = GITHUB_CHANNELS.find(item => item.id === ch);
  return found ? found.color : 'blue';
};

const channelLabel = (ch) => {
  const found = GITHUB_CHANNELS.find(item => item.id === ch);
  return found ? pageText(found.labelKey) : pageText('pages.githubChannelCode');
};

const isTodayRecord = (...dateStrs) => {
  const now = new Date();
  const today = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`;
  return dateStrs.some(s => typeof s === 'string' && s.startsWith(today));
};

const confirmBatchItems = ({ actionLabel, items, danger = false, onOk }) => {
  const preview = items.slice(0, 8);
  const remain = items.length - preview.length;
  Modal.confirm({
    title: pageText('pages.githubConfirmBatchTitle', { count: items.length }),
    icon: createVNode(ExclamationCircleOutlined),
    okText: pageText('pages.confirm'),
    cancelText: pageText('tasks.cancel'),
    okButtonProps: { danger },
    content: createVNode('div', null, [
      createVNode('p', { style: 'margin-bottom: 8px;' }, pageText('pages.githubConfirmBatchSummary', { action: actionLabel })),
      createVNode(
        'ul',
        { style: 'max-height: 180px; overflow-y: auto; padding-left: 18px; margin: 0;' },
        [
          ...preview.map(label => createVNode('li', { style: 'word-break: break-all;' }, label)),
          ...(remain > 0 ? [createVNode('li', { style: 'opacity: 0.7;' }, pageText('pages.githubConfirmBatchMore', { count: remain }))] : []),
        ]
      ),
    ]),
    onOk,
  });
};

// ==========================================
// 模块 0: 泄露命中总览 (Triage Inbox)
// ==========================================
const findingsLoading = ref(false);
const findingsExportLoading = ref(false);
const findingsData = ref([]);
const findingsRepoData = ref([]);
const findingsGroupMode = ref('flat');
const findingsQuickFilter = ref('all');
const findingsSourceLabel = ref('');
const findingsStats = reactive({
  pending: 0,
  confirmed: 0,
  false_positive: 0,
  total: 0,
  high_risk: 0,
  medium_risk: 0,
  ignored_repos: 0,
  running_tasks: 0,
  running_schedulers: 0,
});
const findingsAdvancedFilterOpen = ref(false);
const findingsSearchForm = reactive({
  source_type: 'all',
  github_task_id: '',
  github_scheduler_id: '',
  repo_full_name: '',
  path: '',
  human_content: '',
  keyword: '',
  triage_status: '',
  risk_level: undefined,
  channel: undefined,
  sort_by: 'latest',
  only_ignored: false,
});
const findingsAdvancedFilterCount = computed(() => {
  let cnt = 0;
  if (findingsSearchForm.source_type && findingsSearchForm.source_type !== 'all') cnt += 1;
  if (findingsSearchForm.channel) cnt += 1;
  if (findingsSearchForm.risk_level) cnt += 1;
  if (findingsSearchForm.sort_by && findingsSearchForm.sort_by !== 'latest') cnt += 1;
  if (String(findingsSearchForm.path || '').trim()) cnt += 1;
  if (String(findingsSearchForm.human_content || '').trim()) cnt += 1;
  return cnt;
});
const findingsPager = reactive({ current: 1, pageSize: globalPageSize.value, total: 0 });
const findingsSelectedRowKeys = ref([]);
const findingsSelectedMap = ref({});
const findingsRepoSelectedKeys = ref([]);

const onFindingsSelectChange = (keys, rows) => {
  findingsSelectedRowKeys.value = keys;
  const nextMap = { ...findingsSelectedMap.value };
  (rows || []).forEach((r) => {
    if (r?.hash_md5) nextMap[r.hash_md5] = r;
  });
  findingsSelectedMap.value = nextMap;
};
const onFindingsRepoSelectChange = (keys) => {
  findingsRepoSelectedKeys.value = keys;
};

const findingsFlatColumns = [
  { get title() { return pageText('pages.githubColRepoAndFile'); }, key: 'repo_file', width: 290 },
  { get title() { return pageText('pages.codeMatchedContent'); }, key: 'human_content' },
  { get title() { return pageText('pages.githubColTriageStatus'); }, key: 'triage_status', width: 130 },
  { get title() { return pageText('pages.keywordLabel2'); }, key: 'keyword_time', width: 165 },
  { get title() { return pageText('tasks.actions'); }, key: 'action', width: 120 },
];

const findingsRepoColumns = [
  { get title() { return pageText('pages.repository'); }, dataIndex: 'repo_full_name', key: 'repo_full_name', width: 280 },
  { get title() { return pageText('pages.githubColFileCount'); }, dataIndex: 'file_count', key: 'file_count', width: 110 },
  { get title() { return pageText('pages.githubColTriageBreakdown'); }, key: 'breakdown', width: 240 },
  { get title() { return pageText('pages.keywordLabel2'); }, key: 'keywords' },
  { get title() { return pageText('pages.committedRecordedAt'); }, dataIndex: 'latest_commit_date', key: 'latest_commit_date', width: 170 },
  { get title() { return pageText('tasks.actions'); }, key: 'action', width: 240 },
];

const buildFindingsQueryParams = () => {
  const params = {
    page: findingsPager.current,
    size: findingsPager.pageSize,
    group_by: findingsGroupMode.value,
    source_type: findingsSearchForm.source_type || 'all',
  };
  if (findingsSearchForm.github_task_id) params.github_task_id = findingsSearchForm.github_task_id;
  if (findingsSearchForm.github_scheduler_id) params.github_scheduler_id = findingsSearchForm.github_scheduler_id;
  if (findingsSearchForm.repo_full_name) params.repo_full_name = findingsSearchForm.repo_full_name;
  if (findingsSearchForm.path) params.path = findingsSearchForm.path;
  if (findingsSearchForm.human_content) params.human_content = findingsSearchForm.human_content;
  if (findingsSearchForm.keyword) params.keyword = findingsSearchForm.keyword;
  if (findingsSearchForm.risk_level) params.risk_level = findingsSearchForm.risk_level;
  if (findingsSearchForm.channel) params.channel = findingsSearchForm.channel;
  if (findingsSearchForm.sort_by && findingsSearchForm.sort_by !== 'latest') {
    params.sort_by = findingsSearchForm.sort_by;
  }
  if (findingsSearchForm.only_ignored) {
    params.only_ignored = 'true';
  } else if (findingsSearchForm.triage_status) {
    params.triage_status = findingsSearchForm.triage_status;
  }
  return params;
};

const fetchFindingsStats = async () => {
  try {
    const res = await request.get('/github_result/stats/');
    if (res.code === 200 && res.data) {
      Object.assign(findingsStats, res.data);
    }
  } catch (e) {
    console.error(e);
  }
};

const fetchFindingsData = async () => {
  findingsLoading.value = true;
  try {
    const res = await request.get('/github_result/overview/', { params: buildFindingsQueryParams() });
    if (res.code === 200 && res.data) {
      if (findingsGroupMode.value === 'repo') {
        findingsRepoData.value = res.data.items || [];
      } else {
        findingsData.value = res.data.items || [];
      }
      findingsPager.total = res.data.total || 0;
    }
  } catch {
    message.error(pageText('pages.failedToLoadFindings'));
  } finally {
    findingsLoading.value = false;
  }
};

const onFindingsQuickFilterChange = () => {
  const val = findingsQuickFilter.value;
  findingsSearchForm.only_ignored = val === 'ignored';
  findingsSearchForm.triage_status = ['pending', 'confirmed', 'false_positive'].includes(val) ? val : '';
  findingsPager.current = 1;
  findingsSelectedRowKeys.value = [];
  findingsRepoSelectedKeys.value = [];
  fetchFindingsData();
};

const onFindingsGroupModeChange = () => {
  findingsPager.current = 1;
  findingsSelectedRowKeys.value = [];
  findingsRepoSelectedKeys.value = [];
  fetchFindingsData();
};

const onFindingsSearch = () => {
  findingsPager.current = 1;
  fetchFindingsData();
};

const resetFindingsSearch = () => {
  findingsQuickFilter.value = 'all';
  findingsSourceLabel.value = '';
  Object.assign(findingsSearchForm, {
    source_type: 'all',
    github_task_id: '',
    github_scheduler_id: '',
    repo_full_name: '',
    path: '',
    human_content: '',
    keyword: '',
    triage_status: '',
    risk_level: undefined,
    channel: undefined,
    sort_by: 'latest',
    only_ignored: false,
  });
  findingsPager.current = 1;
  fetchFindingsData();
};

const clearFindingsSourceContext = () => {
  findingsSourceLabel.value = '';
  findingsSearchForm.github_task_id = '';
  findingsSearchForm.github_scheduler_id = '';
  findingsSearchForm.source_type = 'all';
  findingsPager.current = 1;
  fetchFindingsData();
};

const jumpToFindingsFromSource = (type, record) => {
  mainTab.value = 'dlp';
  activeTabDlp.value = 'findings';
  findingsQuickFilter.value = 'all';
  findingsSearchForm.triage_status = '';
  findingsSearchForm.only_ignored = false;
  if (type === 'scheduler') {
    findingsSearchForm.source_type = 'scheduler';
    findingsSearchForm.github_scheduler_id = record._id;
    findingsSearchForm.github_task_id = '';
  } else {
    findingsSearchForm.source_type = 'all';
    findingsSearchForm.github_task_id = record._id;
    findingsSearchForm.github_scheduler_id = '';
  }
  findingsSourceLabel.value = record.name || record.keyword || record._id;
  findingsPager.current = 1;
  fetchFindingsData();
};

const jumpToFindingsFromDrawer = () => {
  const rec = resultCurrentRecord.value;
  if (!rec) return;
  closeResultDrawer();
  jumpToFindingsFromSource(resultDrawerType.value, rec);
};

const handleFindingsTableChange = (page, pageSize) => {
  findingsPager.current = page;
  findingsPager.pageSize = pageSize;
  fetchFindingsData();
};

const updateTriageStatus = async (hashList, status, note) => {
  const clean = [...new Set((hashList || []).filter(Boolean))];
  if (!clean.length) return;
  try {
    const payload = { hash_md5s: clean, triage_status: status };
    if (typeof note === 'string') payload.note = note;
    const res = await request.post('/github_result/triage/', payload);
    if (res.code === 200) {
      message.success(pageText('pages.githubTriageUpdated'));
      findingsSelectedRowKeys.value = [];
      await Promise.all([fetchFindingsData(), fetchFindingsStats()]);
      if (resultDrawerVisible.value) {
        fetchResultData();
      }
    } else {
      message.error(res.message || pageText('tasks.operationFailedLabel'));
    }
  } catch {
    message.error(pageText('tasks.requestFailed'));
  }
};

// 详情与备注抽屉
const findingDetailDrawerVisible = ref(false);
const findingDetailRecord = ref(null);
const findingDetailSaving = ref(false);
const findingDetailForm = reactive({ triage_status: 'pending', note: '' });
const findingRawContent = reactive({
  loading: false,
  loaded: false,
  content: '',
  size: 0,
  truncated: false,
  commits: [],
  error: '',
});

const resetFindingRawContent = () => {
  findingRawContent.loading = false;
  findingRawContent.loaded = false;
  findingRawContent.content = '';
  findingRawContent.size = 0;
  findingRawContent.truncated = false;
  findingRawContent.commits = [];
  findingRawContent.error = '';
};

const fetchFindingRawContent = async () => {
  const rec = findingDetailRecord.value;
  if (!rec) return;
  findingRawContent.loading = true;
  findingRawContent.error = '';
  try {
    const params = rec.hash_md5
      ? { hash_md5: rec.hash_md5 }
      : { repo_full_name: rec.repo_full_name, path: rec.path };
    const res = await request.get('/github_result/raw_content/', { params });
    if (res.code === 200 && res.data) {
      findingRawContent.loaded = true;
      findingRawContent.content = res.data.content || '';
      findingRawContent.size = Number(res.data.size || 0);
      findingRawContent.truncated = Boolean(res.data.truncated);
      findingRawContent.commits = Array.isArray(res.data.commits) ? res.data.commits : [];
    } else {
      findingRawContent.error = res.data?.error || res.message || pageText('tasks.requestFailed');
    }
  } catch {
    findingRawContent.error = pageText('tasks.requestFailed');
  } finally {
    findingRawContent.loading = false;
  }
};

const openFindingDetailDrawer = (record) => {
  findingDetailRecord.value = record;
  findingDetailForm.triage_status = record.triage_status || 'pending';
  findingDetailForm.note = record.triage_note || '';
  selectedExtractedAssets.value = [];
  resetFindingRawContent();
  findingDetailDrawerVisible.value = true;
};

const selectedExtractedAssets = ref([]);
const reconDispatchLoading = ref(false);
const findingExtractedCandidates = computed(() => {
  const assets = findingDetailRecord.value?.extracted_assets;
  if (!assets || typeof assets !== 'object') return [];
  const out = [];
  const seen = new Set();
  for (const dom of (assets.domains || [])) {
    if (dom && !seen.has(dom)) {
      seen.add(dom);
      out.push({ kind: 'domain', value: dom });
    }
  }
  for (const ip of (assets.ips || [])) {
    if (ip && !seen.has(ip)) {
      seen.add(ip);
      out.push({ kind: 'ip', value: ip });
    }
  }
  return out.slice(0, 30);
});

const createReconTaskFromFinding = async () => {
  const targets = [...selectedExtractedAssets.value].filter(Boolean);
  if (targets.length === 0) return;
  reconDispatchLoading.value = true;
  try {
    const repoSlug = findingDetailRecord.value?.repo_full_name || 'github';
    const res = await request.post('/task/', {
      name: `GitHub泄露资产探测-${repoSlug}`,
      target: targets.join(' '),
      domain_brute: false,
      port_scan: true,
      port_scan_type: 'top100',
      site_identify: true,
      site_capture: true,
    });
    if (res.code === 200) {
      message.success(pageText('pages.githubReconTaskQueued', { count: targets.length }));
      selectedExtractedAssets.value = [];
    } else {
      message.error(res.data?.error || res.message || pageText('tasks.operationFailedLabel'));
    }
  } catch {
    message.error(pageText('tasks.requestFailed'));
  } finally {
    reconDispatchLoading.value = false;
  }
};

const saveFindingDetailTriage = async () => {
  if (!findingDetailRecord.value?.hash_md5) return;
  findingDetailSaving.value = true;
  try {
    await updateTriageStatus(
      [findingDetailRecord.value.hash_md5],
      findingDetailForm.triage_status,
      findingDetailForm.note,
    );
    findingDetailRecord.value.triage_status = findingDetailForm.triage_status;
    findingDetailRecord.value.triage_note = findingDetailForm.note;
    findingDetailDrawerVisible.value = false;
  } finally {
    findingDetailSaving.value = false;
  }
};

// 屏蔽仓库抽屉与批量屏蔽
const ignoredDrawerVisible = ref(false);
const ignoredLoading = ref(false);
const ignoredReposList = ref([]);
const newIgnoredRepoInput = ref('');
const ignoredRepoColumns = [
  { get title() { return pageText('pages.repository'); }, dataIndex: 'repo_full_name', key: 'repo_full_name' },
  { get title() { return pageText('pages.githubIgnoredCreatedAt'); }, dataIndex: 'created_at', key: 'created_at', width: 170 },
  { get title() { return pageText('tasks.actions'); }, key: 'action', width: 110 },
];

const fetchIgnoredRepos = async () => {
  ignoredLoading.value = true;
  try {
    const res = await request.get('/github_result/ignored_repos/');
    if (res.code === 200) {
      ignoredReposList.value = res.data?.items || [];
    }
  } finally {
    ignoredLoading.value = false;
  }
};

const openIgnoredReposDrawer = () => {
  ignoredDrawerVisible.value = true;
  fetchIgnoredRepos();
};

const handleIgnoreRepos = async (action, repoList) => {
  const clean = [...new Set((repoList || []).filter(Boolean))];
  if (!clean.length) return;
  try {
    const res = await request.post('/github_result/ignored_repos/', {
      action,
      repo_full_names: clean,
    });
    if (res.code === 200) {
      message.success(
        action === 'add' ? pageText('pages.githubRepoIgnoredSuccess') : pageText('pages.githubRepoUnignoredSuccess')
      );
      findingsSelectedRowKeys.value = [];
      findingsRepoSelectedKeys.value = [];
      await Promise.all([fetchFindingsData(), fetchFindingsStats()]);
      if (ignoredDrawerVisible.value) {
        fetchIgnoredRepos();
      }
    } else {
      message.error(res.message || pageText('tasks.operationFailedLabel'));
    }
  } catch {
    message.error(pageText('tasks.requestFailed'));
  }
};

const submitNewIgnoredRepo = async () => {
  const val = newIgnoredRepoInput.value.trim();
  if (!val) return;
  await handleIgnoreRepos('add', [val]);
  newIgnoredRepoInput.value = '';
};

const confirmBatchIgnoreSelectedRepos = () => {
  let repos = [];
  if (findingsGroupMode.value === 'repo') {
    repos = [...findingsRepoSelectedKeys.value];
  } else {
    repos = findingsSelectedRowKeys.value
      .map((hash) => {
        const fromCurrent = findingsData.value.find(item => item.hash_md5 === hash);
        return (fromCurrent || findingsSelectedMap.value[hash])?.repo_full_name;
      })
      .filter(Boolean);
    repos = [...new Set(repos)];
  }
  if (!repos.length) return;
  confirmBatchItems({
    actionLabel: pageText('pages.githubBatchIgnoreRepos'),
    items: repos,
    danger: true,
    onOk: () => handleIgnoreRepos('add', repos),
  });
};

const handleExportFindings = async (format) => {
  findingsExportLoading.value = true;
  try {
    const params = { ...buildFindingsQueryParams(), format };
    delete params.page;
    delete params.size;
    delete params.group_by;
    const res = await request.get('/github_result/export/', { params, responseType: 'blob' });
    const mime = format === 'json' ? 'application/json;charset=utf-8' : 'text/csv;charset=utf-8';
    const blob = new Blob([res], { type: mime });
    const url = window.URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = `github_leak_findings.${format === 'json' ? 'json' : 'csv'}`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    window.URL.revokeObjectURL(url);
  } catch {
    message.error(pageText('tasks.exportFailed'));
  } finally {
    findingsExportLoading.value = false;
  }
};

// ==========================================
// ⚙️ 模块 A: 监控策略管理 (github_scheduler)
// ==========================================
const schedulerLoading = ref(false);
const schedulerData = ref([]);
const schedulerSearchForm = reactive({ name: '', keyword: '', status: undefined });
const schedulerPagination = reactive({ current: 1, pageSize: globalPageSize.value, total: 0 });
const schedulerSelectedRowKeys = ref([]);
const onSchedulerSelectChange = (keys) => { schedulerSelectedRowKeys.value = keys; };

const schedulerColumns = [
  { get title() { return pageText('tasks.policyName'); }, dataIndex: 'name', key: 'name', width: 160 },
  { get title() { return pageText('pages.keywordLabel2'); }, dataIndex: 'keyword', key: 'keyword', width: 160 },
  { get title() { return pageText('pages.cronExpression'); }, dataIndex: 'cron', key: 'cron', width: 130 },
  { get title() { return pageText('pages.results'); }, dataIndex: 'result_count', key: 'result_count', width: 95 },
  { get title() { return pageText('tasks.status'); }, dataIndex: 'status', key: 'status', width: 110 },
  { get title() { return pageText('tasks.runCount'); }, dataIndex: 'run_number', key: 'run_number', width: 85 },
  { get title() { return pageText('tasks.lastRun'); }, dataIndex: 'last_run_date', key: 'last_run_date', width: 165 },
  { get title() { return pageText('tasks.nextRun'); }, dataIndex: 'next_run_date', key: 'next_run_date', width: 165 },
  { get title() { return pageText('tasks.actions'); }, key: 'action', width: 290 },
];

const fetchSchedulerData = async () => {
  schedulerLoading.value = true;
  try {
    const params = { page: schedulerPagination.current, size: schedulerPagination.pageSize };
    if (schedulerSearchForm.name) params.name = schedulerSearchForm.name;
    if (schedulerSearchForm.keyword) params.keyword = schedulerSearchForm.keyword;
    if (schedulerSearchForm.status) params.status = schedulerSearchForm.status;

    const res = await request.get('/github_scheduler/', { params });
    if (res.code === 200) {
      schedulerData.value = res.items || [];
      schedulerPagination.total = res.total || 0;
      schedulerSelectedRowKeys.value = [];
    }
  } catch {
    message.error(pageText('pages.failedToLoadMonitoringPolicies'));
  } finally {
    schedulerLoading.value = false;
  }
};

const resetSchedulerSearch = () => {
  Object.assign(schedulerSearchForm, { name: '', keyword: '', status: undefined });
  schedulerPagination.current = 1;
  onSchedulerSearch();
};
const onSchedulerSearch = () => { schedulerPagination.current = 1; fetchSchedulerData(); };
const handleSchedulerTableChange = (page, pageSize) => {
  schedulerPagination.current = page;
  schedulerPagination.pageSize = pageSize;
  fetchSchedulerData();
};

const performSchedulerAction = async (actionType, idArray) => {
  try {
    const res = await request.post(`/github_scheduler/${actionType}/`, { _id: idArray });
    if (res.code === 200) {
      message.success(pageText('tasks.operationCompleted'));
      fetchSchedulerData();
      fetchFindingsStats();
    } else {
      message.error(res.message || pageText('tasks.operationFailedLabel'));
    }
  } catch {
    message.error(pageText('tasks.requestFailed'));
  }
};

const handleSchedulerRunNow = async (idArray) => {
  try {
    const res = await request.post('/github_scheduler/run/', { _id: idArray });
    if (res.code === 200) {
      message.success(pageText('pages.githubPolicyTriggered'));
      schedulerSelectedRowKeys.value = [];
      fetchSchedulerData();
      fetchTaskData();
      fetchFindingsStats();
    } else {
      message.error(res.message || pageText('tasks.operationFailedLabel'));
    }
  } catch {
    message.error(pageText('tasks.requestFailed'));
  }
};

const handleSchedulerSingleAction = (type, id) => performSchedulerAction(type, [id]);

const resolveSelectedNames = (keys, list, idField = '_id', labelField = 'name') =>
  keys.map((k) => list.find(item => item[idField] === k)?.[labelField] || k);

const confirmSchedulerBatchAction = (actionType) => {
  const ids = [...schedulerSelectedRowKeys.value];
  if (!ids.length) return;
  const labels = resolveSelectedNames(ids, schedulerData.value, '_id', 'name');
  confirmBatchItems({
    actionLabel: actionType === 'delete' ? pageText('tasks.deleteSelected') : pageText('tasks.stopSelected'),
    items: labels,
    danger: actionType === 'delete',
    onOk: () => performSchedulerAction(actionType, ids),
  });
};

// 策略弹窗逻辑
const schedulerModalVisible = ref(false);
const schedulerSubmitLoading = ref(false);
const schedulerIsEdit = ref(false);
const schedulerEditId = ref('');
const schedulerAdvancedOpen = ref(false);
const schedulerCronCustom = ref(false);
const schedulerForm = reactive({
  name: '',
  keyword: '',
  scan_preset: 'quick',
  query_mode: 'template',
  target_expr: '',
  intent_templates: ['creds', 'cloud_aksk', 'sensitive_files'],
  channels: ['code'],
  exclude_keywords_text: '',
  push_min_risk: 'medium',
  cron: '0 */6 * * *',
  use_builtin_rules: true,
  enable_size_sharding: false,
});
const schedulerHasCodeChannel = computed(() => (
  !Array.isArray(schedulerForm.channels) || schedulerForm.channels.length === 0 || schedulerForm.channels.includes('code')
));
const schedulerKeywordError = computed(() => (
  schedulerForm.query_mode === 'raw' && schedulerHasCodeChannel.value ? formatGithubQueryError(schedulerForm.keyword) : ''
));
const schedulerCompiledPreview = computed(() => (
  schedulerForm.query_mode === 'template'
    ? previewTemplateSubqueries(schedulerForm.target_expr, schedulerForm.intent_templates)
    : []
));
const schedulerAdvancedSummary = computed(() => formatAdvancedSummary(schedulerForm));

const handleSchedulerCronModeChange = (val) => {
  if (val === 'custom') {
    schedulerCronCustom.value = true;
  } else {
    schedulerCronCustom.value = false;
    schedulerForm.cron = val;
  }
};

const openSchedulerAdd = () => {
  schedulerIsEdit.value = false;
  schedulerEditId.value = '';
  schedulerAdvancedOpen.value = false;
  schedulerCronCustom.value = false;
  Object.assign(schedulerForm, {
    name: '',
    keyword: '',
    scan_preset: 'quick',
    query_mode: 'template',
    target_expr: '',
    intent_templates: ['creds', 'cloud_aksk', 'sensitive_files'],
    channels: ['code'],
    exclude_keywords_text: '',
    push_min_risk: 'medium',
    cron: '0 */6 * * *',
    use_builtin_rules: true,
    enable_size_sharding: false,
  });
  schedulerModalVisible.value = true;
};

const openSchedulerEdit = (record) => {
  schedulerIsEdit.value = true;
  schedulerEditId.value = record._id;
  const presetId = inferScanPreset(record);
  const excludesText = Array.isArray(record.exclude_keywords) ? record.exclude_keywords.join(', ') : '';
  schedulerCronCustom.value = !GITHUB_CRON_PRESETS.some(cp => cp.cron === record.cron);
  schedulerAdvancedOpen.value = Boolean(
    excludesText
    || record.enable_size_sharding
    || record.use_builtin_rules === false
  );
  Object.assign(schedulerForm, {
    name: record.name,
    keyword: record.keyword,
    scan_preset: presetId,
    query_mode: record.query_mode === 'template' ? 'template' : 'raw',
    target_expr: record.target_expr || '',
    intent_templates: Array.isArray(record.intent_templates) && record.intent_templates.length > 0
      ? [...record.intent_templates]
      : ['creds', 'cloud_aksk', 'sensitive_files'],
    channels: Array.isArray(record.channels) && record.channels.length > 0 ? [...record.channels] : ['code'],
    exclude_keywords_text: excludesText,
    push_min_risk: record.push_min_risk || 'all',
    cron: record.cron,
    use_builtin_rules: record.use_builtin_rules !== false,
    enable_size_sharding: Boolean(record.enable_size_sharding),
  });
  schedulerModalVisible.value = true;
};

const submitSchedulerModal = async () => {
  const isTpl = schedulerForm.query_mode === 'template';
  const activeChannels = Array.isArray(schedulerForm.channels) && schedulerForm.channels.length > 0
    ? [...schedulerForm.channels]
    : ['code'];
  const hasCode = activeChannels.includes('code');
  if (
    !schedulerForm.cron
    || (!isTpl && !(schedulerForm.keyword || '').trim())
    || (isTpl && (!(schedulerForm.target_expr || '').trim() || (hasCode && !schedulerForm.intent_templates.length)))
  ) {
    return message.warning(pageText('pages.completeAllRequiredFields'));
  }
  if (!isTpl && hasCode) {
    const kwErr = formatGithubQueryError(schedulerForm.keyword);
    if (kwErr) {
      return message.warning(kwErr);
    }
  }
  const explicitName = (schedulerForm.name || '').trim();
  let resolvedName = explicitName;
  if (!resolvedName) {
    const presetMeta = typeof GITHUB_SCAN_PRESETS !== 'undefined'
      ? GITHUB_SCAN_PRESETS.find(p => p.id === schedulerForm.scan_preset)
      : null;
    const suffix = presetMeta ? pageText(presetMeta.labelKey) : '';
    resolvedName = typeof buildAutoScanName === 'function'
      ? buildAutoScanName(schedulerForm, suffix)
      : (isTpl ? schedulerForm.target_expr : schedulerForm.keyword).trim();
  }
  const excludes = parseMultilineList(schedulerForm.exclude_keywords_text || '');
  const basePayload = {
    name: resolvedName,
    cron: schedulerForm.cron,
    use_builtin_rules: schedulerForm.use_builtin_rules,
    enable_size_sharding: schedulerForm.enable_size_sharding,
  };
  if (isTpl) {
    basePayload.query_mode = 'template';
    basePayload.target_expr = schedulerForm.target_expr.trim();
    basePayload.intent_templates = [...schedulerForm.intent_templates];
  } else {
    basePayload.keyword = schedulerForm.keyword;
  }
  if (activeChannels.length > 1 || activeChannels[0] !== 'code') {
    basePayload.channels = activeChannels;
  } else if (schedulerIsEdit.value) {
    basePayload.channels = ['code'];
  }
  if (excludes.length > 0) {
    basePayload.exclude_keywords = excludes;
  }
  if (schedulerForm.push_min_risk && schedulerForm.push_min_risk !== 'all') {
    basePayload.push_min_risk = schedulerForm.push_min_risk;
  } else if (schedulerIsEdit.value) {
    basePayload.push_min_risk = 'all';
  }
  schedulerSubmitLoading.value = true;
  try {
    let res;
    if (schedulerIsEdit.value) {
      const payload = { _id: schedulerEditId.value, ...basePayload };
      res = await request.post('/github_scheduler/update/', payload);
    } else {
      res = await request.post('/github_scheduler/', basePayload);
    }
    if (res.code === 200) {
      message.success(schedulerIsEdit.value ? pageText('pages.policyUpdated') : pageText('pages.policyCreated'));
      schedulerModalVisible.value = false;
      onSchedulerSearch();
    } else {
      message.error(res.data?.error || res.message || pageText('tasks.operationFailedLabel'));
    }
  } catch {
    message.error(pageText('tasks.requestFailed'));
  } finally {
    schedulerSubmitLoading.value = false;
  }
};

// ==========================================
// 👷 模块 B: 扫描任务记录 (github_task)
// ==========================================
const taskLoading = ref(false);
const taskData = ref([]);
const taskSearchForm = reactive({ name: '', keyword: '', status: undefined, source_type: 'all' });
const taskPagination = reactive({ current: 1, pageSize: globalPageSize.value, total: 0 });
const taskSelectedRowKeys = ref([]);
const onTaskSelectChange = (keys) => { taskSelectedRowKeys.value = keys; };

const taskColumns = [
  { get title() { return pageText('tasks.taskName'); }, dataIndex: 'name', key: 'name', width: 170 },
  { get title() { return pageText('pages.githubSourceLabel'); }, dataIndex: 'source_type', key: 'source_type', width: 110 },
  { get title() { return pageText('pages.keywordLabel2'); }, dataIndex: 'keyword', key: 'keyword', width: 160 },
  { get title() { return pageText('pages.results'); }, dataIndex: 'result_count', key: 'result_count', width: 95 },
  { get title() { return pageText('tasks.status'); }, dataIndex: 'status', key: 'status', width: 150 },
  { get title() { return pageText('tasks.startTime'); }, dataIndex: 'start_time', key: 'start_time', width: 165 },
  { get title() { return pageText('tasks.endTime'); }, dataIndex: 'end_time', key: 'end_time', width: 165 },
  { get title() { return pageText('tasks.actions'); }, key: 'action', width: 220 },
];

const fetchTaskData = async () => {
  taskLoading.value = true;
  try {
    const params = { page: taskPagination.current, size: taskPagination.pageSize };
    if (taskSearchForm.name) params.name = taskSearchForm.name;
    if (taskSearchForm.keyword) params.keyword = taskSearchForm.keyword;
    if (taskSearchForm.status) params.status = taskSearchForm.status;
    if (taskSearchForm.source_type && taskSearchForm.source_type !== 'all') {
      params.source_type = taskSearchForm.source_type;
    }

    const res = await request.get('/github_task/', { params });
    if (res.code === 200) {
      taskData.value = (res.items || []).map((item) => {
        if (item.statistic && item.statistic.github_result_cnt !== undefined) {
          item.result_count = item.statistic.github_result_cnt;
        } else if (!item.result_count) {
          item.result_count = 0;
        }
        return item;
      });
      taskPagination.total = res.total || 0;
      taskSelectedRowKeys.value = [];
    }
  } catch {
    message.error(pageText('pages.failedToLoadScanningTasks'));
  } finally {
    taskLoading.value = false;
  }
};

const resetTaskSearch = () => {
  Object.assign(taskSearchForm, { name: '', keyword: '', status: undefined, source_type: 'all' });
  taskPagination.current = 1;
  onTaskSearch();
};
const onTaskSearch = () => { taskPagination.current = 1; fetchTaskData(); };
const handleTaskTableChange = (page, pageSize) => {
  taskPagination.current = page;
  taskPagination.pageSize = pageSize;
  fetchTaskData();
};

const performTaskAction = async (actionType, idArray) => {
  try {
    const res = await request.post(`/github_task/${actionType}/`, { _id: idArray });
    if (res.code === 200) {
      message.success(pageText('tasks.operationCompleted'));
      fetchTaskData();
      fetchFindingsStats();
    } else {
      message.error(res.message || pageText('tasks.operationFailedLabel'));
    }
  } catch {
    message.error(pageText('tasks.requestFailed'));
  }
};

const handleTaskSingleAction = (type, id) => performTaskAction(type, [id]);

const confirmTaskBatchAction = (actionType) => {
  const ids = [...taskSelectedRowKeys.value];
  if (!ids.length) return;
  const labels = resolveSelectedNames(ids, taskData.value, '_id', 'name');
  confirmBatchItems({
    actionLabel: actionType === 'delete' ? pageText('tasks.deleteSelected') : pageText('tasks.stopSelected'),
    items: labels,
    danger: actionType === 'delete',
    onOk: () => performTaskAction(actionType, ids),
  });
};

const handleTaskRestart = async (record) => {
  try {
    const payload = {
      name: record.name,
      keyword: record.keyword,
      use_builtin_rules: record.use_builtin_rules !== false,
      enable_size_sharding: Boolean(record.enable_size_sharding),
      skip_syntax_check: true,
    };
    if (record.query_mode === 'template') {
      payload.query_mode = 'template';
      payload.target_expr = record.target_expr || '';
      payload.intent_templates = Array.isArray(record.intent_templates) ? [...record.intent_templates] : [];
    }
    if (Array.isArray(record.exclude_keywords) && record.exclude_keywords.length > 0) {
      payload.exclude_keywords = [...record.exclude_keywords];
    }
    if (Array.isArray(record.channels) && (record.channels.length > 1 || (record.channels.length === 1 && record.channels[0] !== 'code'))) {
      payload.channels = [...record.channels];
    }
    const res = await request.post('/github_task/', payload);
    if (res.code === 200) {
      message.success(pageText('pages.taskRestartedANewTaskWasQueued'));
      onTaskSearch();
      fetchFindingsStats();
    } else {
      message.error(pageText('tasks.failedToRestartTask') + (res.data?.error || res.message));
    }
  } catch {
    message.error(pageText('tasks.requestFailed'));
  }
};

const taskModalVisible = ref(false);
const taskSubmitLoading = ref(false);
const taskAdvancedOpen = ref(false);
const taskForm = reactive({
  name: '',
  keyword: '',
  scan_preset: 'quick',
  query_mode: 'template',
  target_expr: '',
  intent_templates: ['creds', 'cloud_aksk', 'sensitive_files'],
  channels: ['code'],
  exclude_keywords_text: '',
  use_builtin_rules: true,
  enable_size_sharding: false,
});
const taskHasCodeChannel = computed(() => (
  !Array.isArray(taskForm.channels) || taskForm.channels.length === 0 || taskForm.channels.includes('code')
));
const taskKeywordError = computed(() => (
  taskForm.query_mode === 'raw' && taskHasCodeChannel.value ? formatGithubQueryError(taskForm.keyword) : ''
));
const taskCompiledPreview = computed(() => (
  taskForm.query_mode === 'template'
    ? previewTemplateSubqueries(taskForm.target_expr, taskForm.intent_templates)
    : []
));
const taskAdvancedSummary = computed(() => formatAdvancedSummary(taskForm));

const openTaskAdd = () => {
  taskAdvancedOpen.value = false;
  Object.assign(taskForm, {
    name: '',
    keyword: '',
    scan_preset: 'quick',
    query_mode: 'template',
    target_expr: '',
    intent_templates: ['creds', 'cloud_aksk', 'sensitive_files'],
    channels: ['code'],
    exclude_keywords_text: '',
    use_builtin_rules: true,
    enable_size_sharding: false,
  });
  taskModalVisible.value = true;
};

const quickScanShadowRepo = (repoFullName) => {
  if (!repoFullName) return;
  findingDetailDrawerVisible.value = false;
  taskAdvancedOpen.value = false;
  Object.assign(taskForm, {
    name: `RepoDeepScan-${repoFullName}`,
    keyword: '',
    scan_preset: 'quick',
    query_mode: 'template',
    target_expr: `repo:${repoFullName}`,
    intent_templates: ['creds', 'cloud_aksk', 'db_dsn', 'sensitive_files'],
    channels: ['code'],
    exclude_keywords_text: '',
    use_builtin_rules: true,
    enable_size_sharding: false,
  });
  taskModalVisible.value = true;
};

const submitTaskModal = async () => {
  const isTpl = taskForm.query_mode === 'template';
  const activeChannels = Array.isArray(taskForm.channels) && taskForm.channels.length > 0
    ? [...taskForm.channels]
    : ['code'];
  const hasCode = activeChannels.includes('code');
  if (
    (!isTpl && !(taskForm.keyword || '').trim())
    || (isTpl && (!(taskForm.target_expr || '').trim() || (hasCode && !taskForm.intent_templates.length)))
  ) {
    return message.warning(pageText('pages.githubTargetRequiredWarn'));
  }
  if (!isTpl && hasCode) {
    const kwErr = formatGithubQueryError(taskForm.keyword);
    if (kwErr) {
      return message.warning(kwErr);
    }
  }
  const explicitName = (taskForm.name || '').trim();
  let resolvedName = explicitName;
  if (!resolvedName) {
    const presetMeta = typeof GITHUB_SCAN_PRESETS !== 'undefined'
      ? GITHUB_SCAN_PRESETS.find(p => p.id === taskForm.scan_preset)
      : null;
    const suffix = presetMeta ? pageText(presetMeta.labelKey) : '';
    resolvedName = typeof buildAutoScanName === 'function'
      ? buildAutoScanName(taskForm, suffix)
      : (isTpl ? taskForm.target_expr : taskForm.keyword).trim();
  }
  const excludes = parseMultilineList(taskForm.exclude_keywords_text || '');
  const payload = {
    name: resolvedName,
    use_builtin_rules: taskForm.use_builtin_rules,
    enable_size_sharding: taskForm.enable_size_sharding,
  };
  if (isTpl) {
    payload.query_mode = 'template';
    payload.target_expr = taskForm.target_expr.trim();
    payload.intent_templates = [...taskForm.intent_templates];
  } else {
    payload.keyword = taskForm.keyword;
  }
  if (activeChannels.length > 1 || activeChannels[0] !== 'code') {
    payload.channels = activeChannels;
  }
  if (excludes.length > 0) {
    payload.exclude_keywords = excludes;
  }
  taskSubmitLoading.value = true;
  try {
    const res = await request.post('/github_task/', payload);
    if (res.code === 200) {
      message.success(pageText('pages.oneTimeScanningTaskCreated'));
      taskModalVisible.value = false;
      onTaskSearch();
      fetchFindingsStats();
    } else {
      message.error(pageText('tasks.failedToCreateTaskLabel') + (res.data?.error || res.message));
    }
  } catch {
    message.error(pageText('tasks.requestFailed'));
  } finally {
    taskSubmitLoading.value = false;
  }
};

// ================= GitHub 任务与监控命中结果抽屉 =================
const resultDrawerVisible = ref(false);
const resultDrawerType = ref('task');
const resultCurrentRecord = ref(null);
const resultDrawerTitle = computed(() => {
  const record = resultCurrentRecord.value;
  if (!record) return '';
  return resultDrawerType.value === 'task'
    ? pageText('pages.oneTimeScanResultsName', { name: record.name })
    : pageText('pages.recurringMonitoringFindingsName', { name: record.name });
});
const resultActiveTab = ref('result');
const resultLoading = ref(false);
const resultDataSource = ref([]);
const resultSearchForm = reactive({ path: '', repo_full_name: '', human_content: '' });
const resultPagination = reactive({ current: 1, pageSize: globalPageSize.value, total: 0 });

const resultColumns = [
  { get title() { return pageText('pages.repository'); }, dataIndex: 'repo_full_name', key: 'repo_full_name', width: 220 },
  { get title() { return pageText('pages.filePath'); }, dataIndex: 'path', key: 'path', width: 210 },
  { get title() { return pageText('pages.codeMatchedContent'); }, dataIndex: 'human_content', key: 'human_content' },
  { get title() { return pageText('pages.committedRecordedAt'); }, dataIndex: 'commit_date', key: 'commit_date', width: 155 },
  { get title() { return pageText('pages.keywordLabel2'); }, dataIndex: 'keyword', key: 'keyword', width: 110 },
];

const openResultDrawer = (record, type) => {
  resultCurrentRecord.value = record;
  resultDrawerType.value = type;
  resultActiveTab.value = 'result';
  resultSearchForm.path = '';
  resultSearchForm.repo_full_name = '';
  resultSearchForm.human_content = '';
  resultPagination.current = 1;
  resultDrawerVisible.value = true;
  fetchResultData();
};

const closeResultDrawer = () => {
  resultDrawerVisible.value = false;
  stopResultSyslogTimer();
};

const fetchResultData = async () => {
  if (!resultCurrentRecord.value?._id) return;
  resultLoading.value = true;
  try {
    const params = {
      page: resultPagination.current,
      size: resultPagination.pageSize,
    };
    if (resultDrawerType.value === 'task') {
      params.github_task_id = resultCurrentRecord.value._id;
    } else {
      params.github_scheduler_id = resultCurrentRecord.value._id;
    }
    if (resultSearchForm.path) params.path = resultSearchForm.path;
    if (resultSearchForm.repo_full_name) params.repo_full_name = resultSearchForm.repo_full_name;
    if (resultSearchForm.human_content) params.human_content = resultSearchForm.human_content;

    const apiUrl = resultDrawerType.value === 'task' ? '/github_result/' : '/github_monitor_result/';
    const res = await request.get(apiUrl, { params });
    if (res.code === 200) {
      resultDataSource.value = res.items || [];
      resultPagination.total = res.total || 0;
    }
  } catch {
    message.error(pageText('pages.failedToLoadFindings'));
  } finally {
    resultLoading.value = false;
  }
};

const onResultSearch = () => {
  resultPagination.current = 1;
  fetchResultData();
};

const resetResultSearch = () => {
  resultSearchForm.path = '';
  resultSearchForm.repo_full_name = '';
  resultSearchForm.human_content = '';
  resultPagination.current = 1;
  fetchResultData();
};

const handleResultTableChange = (page, pageSize) => {
  resultPagination.current = page;
  if (pageSize && pageSize !== resultPagination.pageSize) {
    resultPagination.pageSize = pageSize;
  }
  fetchResultData();
};

// ================= 日志查询 (单次扫描) =================
const resultLogLoading = ref(false);
const resultLogDataSource = ref([]);
const resultTerminalContainer = ref(null);
let resultSyslogTimer = null;

const fetchResultLogData = async (isPolling = false) => {
  if (!resultCurrentRecord.value?._id || resultDrawerType.value !== 'task') return;
  if (!isPolling) resultLogLoading.value = true;
  try {
    const params = {
      size: 50000,
      task_id: resultCurrentRecord.value._id,
      order: 'create_time',
    };
    const res = await request.get('/syslog/', { params });
    if (res.code === 200) {
      resultLogDataSource.value = res.items || [];
      nextTick(() => {
        if (resultTerminalContainer.value) {
          resultTerminalContainer.value.scrollTop = resultTerminalContainer.value.scrollHeight;
        }
      });
    }
  } catch {
    if (!isPolling) message.error(pageText('tasks.failedToLoadTaskLogs'));
  } finally {
    if (!isPolling) resultLogLoading.value = false;
  }
};

const startResultSyslogTimer = () => {
  stopResultSyslogTimer();
  fetchResultLogData();
  resultSyslogTimer = setInterval(() => fetchResultLogData(true), 5000);
};

const stopResultSyslogTimer = () => {
  if (resultSyslogTimer) {
    clearInterval(resultSyslogTimer);
    resultSyslogTimer = null;
  }
};

watch(resultActiveTab, (tab) => {
  if (tab === 'result') {
    stopResultSyslogTimer();
    fetchResultData();
  } else if (tab === 'log') {
    startResultSyslogTimer();
  }
});

// ==========================================
// 🛠️ 模块 C: 武器库追踪 (github_tools_target)
// ==========================================
const toolsLoading = ref(false);
const toolsData = ref([]);
const toolsSearchForm = reactive({ repo_url: '' });
const appliedToolsSearchForm = reactive({ repo_url: '' });
const onToolsSearch = () => { Object.assign(appliedToolsSearchForm, toolsSearchForm); toolsPagination.current = 1; };

const filteredToolsData = computed(() =>
  toolsData.value.filter((item) => {
    if (appliedToolsSearchForm.repo_url && !item.repo_url.toLowerCase().includes(appliedToolsSearchForm.repo_url.toLowerCase())) {
      return false;
    }
    return true;
  })
);

const toolsPagination = reactive({ current: 1, pageSize: globalPageSize.value });
const pagedToolsData = computed(() => {
  const start = (toolsPagination.current - 1) * toolsPagination.pageSize;
  return filteredToolsData.value.slice(start, start + toolsPagination.pageSize);
});
const onToolsTableChange = (page, pageSize) => { toolsPagination.current = page; toolsPagination.pageSize = pageSize; };
const resetToolsSearch = () => { toolsSearchForm.repo_url = ''; Object.assign(appliedToolsSearchForm, toolsSearchForm); toolsPagination.current = 1; };

const toolsSelectedRowKeys = ref([]);
const onToolsSelectChange = (keys) => { toolsSelectedRowKeys.value = keys; };

const toolModalVisible = ref(false);
const toolSubmitLoading = ref(false);
const toolForm = reactive({ repo_url: '', include_prerelease: false });

const toolNotesDrawerVisible = ref(false);
const toolNotesRecord = ref(null);
const openToolNotesDrawer = (record) => {
  toolNotesRecord.value = record;
  toolNotesDrawerVisible.value = true;
};

const toolTrackModeLabel = (mode) => {
  if (mode === 'tag') return pageText('pages.githubToolTrackTag');
  if (mode === 'commit') return pageText('pages.githubToolTrackCommit');
  return pageText('pages.githubToolTrackRelease');
};

const toolTrackModeColor = (mode) => {
  if (mode === 'tag') return 'blue';
  if (mode === 'commit') return 'orange';
  return 'green';
};

const formatAssetBytes = (bytes) => {
  const num = Number(bytes || 0);
  if (num <= 0) return '-';
  if (num >= 1024 * 1024) return `${(num / (1024 * 1024)).toFixed(1)} MB`;
  if (num >= 1024) return `${(num / 1024).toFixed(1)} KB`;
  return `${num} B`;
};

const toggleToolPrerelease = async (record, checked) => {
  if (!record?.repo_url) return;
  try {
    const res = await request.post('/github_threat/tools_target/update', {
      repo_url: record.repo_url,
      include_prerelease: Boolean(checked),
    });
    if (res.code === 200) {
      record.include_prerelease = Boolean(checked);
      message.success(pageText('pages.configurationSaved'));
    } else {
      message.error(res.data?.error || res.message || pageText('pages.failedToSaveConfiguration'));
    }
  } catch {
    message.error(pageText('pages.failedToSaveConfiguration'));
  }
};

const toolsColumns = [
  { get title() { return pageText('pages.toolNameUrl'); }, dataIndex: 'repo_url', key: 'repo_url', width: 320 },
  { get title() { return pageText('pages.latestVersion'); }, dataIndex: 'last_tag', key: 'last_tag', width: 150 },
  { get title() { return pageText('pages.releasedAt'); }, dataIndex: 'last_commit_time', key: 'last_commit_time', width: 145 },
  { get title() { return pageText('pages.recordedAt'); }, dataIndex: 'insert_time', key: 'insert_time', width: 165 },
  { get title() { return pageText('tasks.actions'); }, key: 'action', width: 220 },
];

const fetchToolsData = async () => {
  toolsLoading.value = true;
  try {
    const res = await request.get('/github_threat/tools_target');
    if (res.code === 200) {
      toolsData.value = res.data || [];
    }
  } catch {
    message.error(pageText('pages.failedToLoadMonitoredTools'));
  } finally {
    toolsLoading.value = false;
  }
};

const handleToolDelete = async (repo_url) => {
  const res = await request.post('/github_threat/tools_target/delete', { repo_url });
  if (res.code === 200) {
    message.success(pageText('pages.monitoringStopped'));
    fetchToolsData();
  }
};

const openToolAdd = () => {
  toolForm.repo_url = '';
  toolForm.include_prerelease = false;
  toolModalVisible.value = true;
};

const appendToolPreset = (repoSlug) => {
  const existing = parseMultilineList(toolForm.repo_url);
  const full = `https://github.com/${repoSlug}`;
  if (!existing.includes(repoSlug) && !existing.includes(full)) {
    existing.push(full);
    toolForm.repo_url = existing.join('\n');
  }
};

const submitToolModal = async () => {
  const items = parseMultilineList(toolForm.repo_url);
  if (!items.length) return message.warning(pageText('pages.urlCannotBeEmpty'));

  toolSubmitLoading.value = true;
  try {
    const payload = items.length > 1 ? { repo_urls: items } : { repo_url: items[0] };
    if (toolForm.include_prerelease) {
      payload.include_prerelease = true;
    }
    const res = await request.post('/github_threat/tools_target', payload);
    if (res.code === 200) {
      message.success(res.data?.msg || pageText('pages.added'));
      toolModalVisible.value = false;
      fetchToolsData();
    } else {
      message.error(res.data?.error || res.message);
    }
  } finally {
    toolSubmitLoading.value = false;
  }
};

// ==========================================
// 🧑‍💻 模块 D: 安全研究员动态 (github_hackers_target)
// ==========================================
const hackersLoading = ref(false);
const hackersData = ref([]);
const hackersSearchForm = reactive({ github_id: '' });
const appliedHackersSearchForm = reactive({ github_id: '' });
const onHackersSearch = () => { Object.assign(appliedHackersSearchForm, hackersSearchForm); hackersPagination.current = 1; };

const filteredHackersData = computed(() =>
  hackersData.value.filter((item) => {
    if (appliedHackersSearchForm.github_id && !item.github_id.toLowerCase().includes(appliedHackersSearchForm.github_id.toLowerCase())) {
      return false;
    }
    return true;
  })
);

const hackersPagination = reactive({ current: 1, pageSize: globalPageSize.value });
const pagedHackersData = computed(() => {
  const start = (hackersPagination.current - 1) * hackersPagination.pageSize;
  return filteredHackersData.value.slice(start, start + hackersPagination.pageSize);
});
const onHackersTableChange = (page, pageSize) => { hackersPagination.current = page; hackersPagination.pageSize = pageSize; };
const resetHackersSearch = () => { hackersSearchForm.github_id = ''; Object.assign(appliedHackersSearchForm, hackersSearchForm); hackersPagination.current = 1; };

const hackersSelectedRowKeys = ref([]);
const onHackersSelectChange = (keys) => { hackersSelectedRowKeys.value = keys; };

const hackerModalVisible = ref(false);
const hackerSubmitLoading = ref(false);
const hackerForm = reactive({ github_id: '' });

const historyDrawerVisible = ref(false);
const historyLoading = ref(false);
const hackersHistoryData = ref([]);
const historyFilter = reactive({ github_id: '', q: '', event_type: '' });

const hackerEventTypeLabel = (eventType) => {
  if (eventType === 'star') return pageText('pages.githubHackerEventStar');
  if (eventType === 'gist') return pageText('pages.githubHackerEventGist');
  return pageText('pages.githubHackerEventRepo');
};

const hackerEventTypeColor = (eventType) => {
  if (eventType === 'star') return 'gold';
  if (eventType === 'gist') return 'purple';
  return 'blue';
};

const hackersColumns = [
  { get title() { return pageText('pages.githubIdResearcherTeam'); }, dataIndex: 'github_id', key: 'github_id', width: 250 },
  { get title() { return pageText('pages.openSourceToolsDiscovered'); }, dataIndex: 'found_count', key: 'found_count', width: 170 },
  { get title() { return pageText('pages.monitoringAddedAt'); }, dataIndex: 'insert_time', key: 'insert_time', width: 180 },
  { get title() { return pageText('tasks.actions'); }, key: 'action', width: 200 },
];

const historyColumns = [
  { get title() { return pageText('pages.toolRepositoryPath'); }, dataIndex: 'full_name', key: 'full_name' },
  { get title() { return pageText('pages.githubRepoLanguage'); }, key: 'meta', width: 140 },
  { get title() { return pageText('tasks.discoveredAt'); }, dataIndex: 'insert_time', key: 'insert_time', width: 165 },
  { get title() { return pageText('tasks.actions'); }, key: 'action', width: 100 },
];

const fetchHackersHistory = async () => {
  historyLoading.value = true;
  try {
    const params = {};
    if (historyFilter.github_id) params.github_id = historyFilter.github_id;
    if (historyFilter.q) params.q = historyFilter.q;
    if (historyFilter.event_type) params.event_type = historyFilter.event_type;
    const res = await request.get('/github_threat/hackers_history', { params });
    if (res.code === 200) {
      hackersHistoryData.value = res.data || [];
    }
  } catch {
    message.error(pageText('pages.failedToLoadDiscoveredTools'));
  } finally {
    historyLoading.value = false;
  }
};

const openHackersHistoryDrawer = (githubId = '') => {
  historyFilter.github_id = typeof githubId === 'string' ? githubId : '';
  historyFilter.q = '';
  historyFilter.event_type = '';
  historyDrawerVisible.value = true;
  fetchHackersHistory();
};

const closeHackersHistoryDrawer = () => {
  historyDrawerVisible.value = false;
};

const fetchHackersData = async () => {
  hackersLoading.value = true;
  try {
    const res = await request.get('/github_threat/hackers_target');
    if (res.code === 200) {
      hackersData.value = res.data || [];
    }
  } catch {
    message.error(pageText('pages.failedToLoadTrackedResearchers'));
  } finally {
    hackersLoading.value = false;
  }
};

const handleHackerDelete = async (github_id) => {
  const res = await request.post('/github_threat/hackers_target/delete', { github_id });
  if (res.code === 200) {
    message.success(pageText('pages.monitoringStopped'));
    fetchHackersData();
  }
};

const openHackerAdd = () => {
  hackerForm.github_id = '';
  hackerModalVisible.value = true;
};

const submitHackerModal = async () => {
  const ids = parseMultilineList(hackerForm.github_id);
  if (!ids.length) return message.warning(pageText('pages.idCannotBeEmpty'));

  hackerSubmitLoading.value = true;
  try {
    const payload = ids.length > 1 ? { github_ids: ids } : { github_id: ids[0] };
    const res = await request.post('/github_threat/hackers_target', payload);
    if (res.code === 200) {
      message.success(res.data?.msg || pageText('pages.added'));
      hackerModalVisible.value = false;
      fetchHackersData();
    } else {
      message.error(res.data?.error || res.message);
    }
  } finally {
    hackerSubmitLoading.value = false;
  }
};

// ==========================================
// 🛡️ 模块 E: CVE 漏洞雷达 (github_cve_history)
// ==========================================
const cveLoading = ref(false);
const cveData = ref([]);
const cveTotal = ref(0);
const cveAllTotal = ref(0);
let cveFetchSeq = 0;
let cveSearchTimer = null;
const cveSearchForm = reactive({
  cve_name: '',
  desc: '',
  severity: undefined,
  sort_by: 'active',
  todayOnly: false,
  onlyAssetMatched: false,
});
const onCveSearch = () => {
  if (cveSearchTimer) {
    clearTimeout(cveSearchTimer);
    cveSearchTimer = null;
  }
  cvePagination.current = 1;
  fetchCveData();
};
const onCveKeywordInput = () => {
  if (cveSearchTimer) clearTimeout(cveSearchTimer);
  cveSearchTimer = setTimeout(() => {
    cveSearchTimer = null;
    cvePagination.current = 1;
    fetchCveData();
  }, 300);
};

const cvePocDrawerVisible = ref(false);
const cvePocDrawerRecord = ref(null);
const openCvePocDrawer = (record) => {
  cvePocDrawerRecord.value = record;
  cvePocDrawerVisible.value = true;
};

const cveSeverityColor = (sev) => {
  const s = String(sev || '').toLowerCase();
  if (s === 'critical') return 'magenta';
  if (s === 'high') return 'red';
  if (s === 'medium') return 'orange';
  if (s === 'low') return 'blue';
  return 'default';
};

const cveSeverityLabel = (sev) => {
  const s = String(sev || '').toLowerCase();
  if (s === 'critical') return pageText('pages.githubCveSevCritical');
  if (s === 'high') return pageText('pages.githubCveSevHigh');
  if (s === 'medium') return pageText('pages.githubCveSevMedium');
  if (s === 'low') return pageText('pages.githubCveSevLow');
  return pageText('pages.githubCveSevUnknown');
};

const hasSuspiciousPocFlag = (record) => {
  const flags = record?.risk_flags || [];
  return flags.includes('commercial_lure') || flags.includes('suspicious_lure');
};

const CVE_MAX_TRACKED_POC_COUNT = 500;
const formatCvePocCount = (record) => {
  const count = Number(record?.poc_count || record?.poc_repos?.length || 0);
  return count >= CVE_MAX_TRACKED_POC_COUNT ? `${CVE_MAX_TRACKED_POC_COUNT}+` : String(count);
};

const cvePagination = reactive({ current: 1, pageSize: globalPageSize.value });

// 所有分页状态初始化后再注册监听，同步全局每页条数
watch(globalPageSize, (newSize) => {
  findingsPager.pageSize = newSize;
  schedulerPagination.pageSize = newSize;
  taskPagination.pageSize = newSize;
  toolsPagination.pageSize = newSize;
  hackersPagination.pageSize = newSize;
  cvePagination.pageSize = newSize;
  resultPagination.pageSize = newSize;
});

watch(() => findingsPager.pageSize, (newSize) => { globalPageSize.value = newSize; });
watch(() => schedulerPagination.pageSize, (newSize) => { globalPageSize.value = newSize; });
watch(() => taskPagination.pageSize, (newSize) => { globalPageSize.value = newSize; });
watch(() => toolsPagination.pageSize, (newSize) => { globalPageSize.value = newSize; });
watch(() => hackersPagination.pageSize, (newSize) => { globalPageSize.value = newSize; });
watch(() => cvePagination.pageSize, (newSize) => { globalPageSize.value = newSize; });
watch(() => resultPagination.pageSize, (newSize) => { globalPageSize.value = newSize; });

const onCveTableChange = (page, pageSize) => {
  const sizeChanged = pageSize !== cvePagination.pageSize;
  cvePagination.current = sizeChanged ? 1 : page;
  cvePagination.pageSize = pageSize;
  fetchCveData();
};
const resetCveSearch = () => {
  if (cveSearchTimer) {
    clearTimeout(cveSearchTimer);
    cveSearchTimer = null;
  }
  Object.assign(cveSearchForm, {
    cve_name: '',
    desc: '',
    severity: undefined,
    sort_by: 'active',
    todayOnly: false,
    onlyAssetMatched: false,
  });
  cvePagination.current = 1;
  fetchCveData();
};

const cveSelectedRowKeys = ref([]);
const onCveSelectChange = (keys) => { cveSelectedRowKeys.value = keys; };

const handleCveDelete = async (cve_name) => {
  const res = await request.post('/github_threat/cve_history/delete', { cve_name });
  if (res.code === 200) {
    message.success(pageText('tasks.deletedSuccessfully'));
    fetchCveData();
  } else {
    message.error(res.message);
  }
};

const confirmThreatBatchDelete = (kind) => {
  if (kind === 'cve') {
    const names = [...cveSelectedRowKeys.value];
    if (!names.length) return;
    confirmBatchItems({
      actionLabel: pageText('tasks.deleteSelected'),
      items: names,
      danger: true,
      onOk: async () => {
        const res = await request.post('/github_threat/cve_history/delete', { cve_names: names });
        if (res.code === 200) {
          message.success(pageText('pages.selectedRecordsDeleted'));
          cveSelectedRowKeys.value = [];
          fetchCveData();
        } else {
          message.error(res.message);
        }
      },
    });
  } else if (kind === 'tools') {
    const urls = [...toolsSelectedRowKeys.value];
    if (!urls.length) return;
    const labels = urls.map(u => extractRepoSlugFromApiUrl(u) || u);
    confirmBatchItems({
      actionLabel: pageText('tasks.deleteSelected'),
      items: labels,
      danger: true,
      onOk: async () => {
        const res = await request.post('/github_threat/tools_target/delete', { repo_urls: urls });
        if (res.code === 200) {
          message.success(pageText('pages.selectedRecordsDeleted'));
          toolsSelectedRowKeys.value = [];
          fetchToolsData();
        } else {
          message.error(res.message);
        }
      },
    });
  } else if (kind === 'hackers') {
    const ids = [...hackersSelectedRowKeys.value];
    if (!ids.length) return;
    confirmBatchItems({
      actionLabel: pageText('tasks.deleteSelected'),
      items: ids,
      danger: true,
      onOk: async () => {
        const res = await request.post('/github_threat/hackers_target/delete', { github_ids: ids });
        if (res.code === 200) {
          message.success(pageText('pages.selectedRecordsDeleted'));
          hackersSelectedRowKeys.value = [];
          fetchHackersData();
        } else {
          message.error(res.message);
        }
      },
    });
  }
};

const cveColumns = [
  { get title() { return pageText('pages.cveIdLabel2'); }, dataIndex: 'cve_name', key: 'cve_name', width: 200 },
  { get title() { return pageText('pages.officialDescription'); }, dataIndex: 'desc', key: 'desc' },
  { get title() { return pageText('pages.latestPush'); }, dataIndex: 'last_pushed_at', key: 'last_pushed_at', width: 165 },
  { get title() { return pageText('pages.recordedAtLabel2'); }, dataIndex: 'insert_time', key: 'insert_time', width: 165 },
  { get title() { return pageText('tasks.actions'); }, key: 'action', width: 195 },
];

const fetchCveData = async () => {
  const seq = ++cveFetchSeq;
  cveLoading.value = true;
  try {
    const params = {
      page: cvePagination.current,
      size: cvePagination.pageSize,
      sort_by: cveSearchForm.sort_by || 'active',
    };
    const cveName = (cveSearchForm.cve_name || '').trim();
    const descKw = (cveSearchForm.desc || '').trim();
    if (cveName) params.cve_name = cveName;
    if (descKw) params.desc = descKw;
    if (cveSearchForm.severity) params.severity = cveSearchForm.severity;
    if (cveSearchForm.todayOnly) params.today_only = 'true';
    if (cveSearchForm.onlyAssetMatched) params.asset_matched = 'true';

    const res = await request.get('/github_threat/cve_history', { params });
    if (seq !== cveFetchSeq) return;
    if (res.code === 200) {
      const rows = Array.isArray(res.data) ? res.data : [];
      const total = typeof res.total === 'number' ? res.total : rows.length;
      const allTotal = typeof res.all_total === 'number' ? res.all_total : total;
      if (rows.length === 0 && total > 0 && cvePagination.current > 1) {
        cvePagination.current = Math.max(1, Math.ceil(total / cvePagination.pageSize));
        fetchCveData();
        return;
      }
      cveData.value = rows;
      cveTotal.value = total;
      cveAllTotal.value = allTotal;
    }
  } catch {
    if (seq === cveFetchSeq) {
      message.error(pageText('pages.failedToLoadCveMonitoringRecords'));
    }
  } finally {
    if (seq === cveFetchSeq) {
      cveLoading.value = false;
    }
  }
};

// ==========================================
// 威胁情报三雷达统一配置与静默轮询
// ==========================================
const cveConfig = reactive({
  enabled: false,
  interval: 6,
  is_running: false,
  min_severity: 'all',
  watch_keywords_text: '',
  only_asset_matched: false,
});
const cveRunLoading = ref(false);
const toolsConfig = reactive({ enabled: false, interval: 6, is_running: false });
const toolsRunLoading = ref(false);
const hackersConfig = reactive({
  enabled: false,
  interval: 6,
  is_running: false,
  track_repos: true,
  track_stars: false,
  track_gists: false,
});
const hackersRunLoading = ref(false);

const runningRadarCount = computed(() =>
  [cveConfig.is_running, toolsConfig.is_running, hackersConfig.is_running].filter(Boolean).length
);

const fetchCveConfig = async () => {
  try {
    const res = await request.get('/github_threat/cve_config');
    if (res.code === 200 && res.data) {
      const wasRunning = cveConfig.is_running;
      cveConfig.enabled = res.data.enabled;
      cveConfig.interval = res.data.interval;
      cveConfig.is_running = !!res.data.is_running;
      cveConfig.min_severity = res.data.min_severity || 'all';
      cveConfig.watch_keywords_text = Array.isArray(res.data.watch_keywords) ? res.data.watch_keywords.join(', ') : '';
      cveConfig.only_asset_matched = Boolean(res.data.only_asset_matched);
      if (wasRunning && !cveConfig.is_running) fetchCveData();
    }
  } catch (e) { console.error(e); }
};

const saveCveConfig = async () => {
  try {
    const payload = {
      enabled: cveConfig.enabled,
      interval: cveConfig.interval,
      min_severity: cveConfig.min_severity || 'all',
      watch_keywords: parseMultilineList(cveConfig.watch_keywords_text || ''),
      only_asset_matched: Boolean(cveConfig.only_asset_matched),
    };
    const res = await request.post('/github_threat/cve_config', payload);
    if (res.code === 200) message.success(pageText('pages.configurationSaved'));
    else message.error(res.message || pageText('pages.failedToSaveConfiguration'));
  } catch {
    message.error(pageText('pages.failedToSaveConfiguration'));
  }
};

const runCveOnce = async () => {
  cveRunLoading.value = true;
  try {
    const res = await request.post('/github_threat/cve_run_once');
    if (res.code === 200) {
      message.success(res.data?.msg || pageText('pages.cveMonitoringTaskQueued'));
      cveConfig.is_running = true;
      fetchCveConfig();
    } else {
      message.warning(res.data?.msg || res.message || pageText('pages.unableToStart'));
    }
  } catch {
    message.error(pageText('pages.requestFailed'));
  } finally {
    cveRunLoading.value = false;
  }
};

const fetchToolsConfig = async () => {
  try {
    const res = await request.get('/github_threat/tools_config');
    if (res.code === 200 && res.data) {
      const wasRunning = toolsConfig.is_running;
      toolsConfig.enabled = res.data.enabled;
      toolsConfig.interval = res.data.interval;
      toolsConfig.is_running = !!res.data.is_running;
      if (wasRunning && !toolsConfig.is_running) fetchToolsData();
    }
  } catch (e) { console.error(e); }
};

const saveToolsConfig = async () => {
  try {
    const res = await request.post('/github_threat/tools_config', toolsConfig);
    if (res.code === 200) message.success(pageText('pages.configurationSaved'));
    else message.error(res.message || pageText('pages.failedToSaveConfiguration'));
  } catch {
    message.error(pageText('pages.failedToSaveConfiguration'));
  }
};

const runToolsOnce = async () => {
  toolsRunLoading.value = true;
  try {
    const res = await request.post('/github_threat/tools_run_once');
    if (res.code === 200) {
      message.success(res.data?.msg || pageText('pages.securityToolMonitoringTaskQueued'));
      toolsConfig.is_running = true;
      fetchToolsConfig();
    } else {
      message.warning(res.data?.msg || res.message || pageText('pages.unableToStart'));
    }
  } catch {
    message.error(pageText('pages.requestFailed'));
  } finally {
    toolsRunLoading.value = false;
  }
};

const fetchHackersConfig = async () => {
  try {
    const res = await request.get('/github_threat/hackers_config');
    if (res.code === 200 && res.data) {
      const wasRunning = hackersConfig.is_running;
      hackersConfig.enabled = res.data.enabled;
      hackersConfig.interval = res.data.interval;
      hackersConfig.is_running = !!res.data.is_running;
      hackersConfig.track_repos = res.data.track_repos !== false;
      hackersConfig.track_stars = Boolean(res.data.track_stars);
      hackersConfig.track_gists = Boolean(res.data.track_gists);
      if (wasRunning && !hackersConfig.is_running) fetchHackersData();
    }
  } catch (e) { console.error(e); }
};

const saveHackersConfig = async () => {
  try {
    const payload = {
      enabled: hackersConfig.enabled,
      interval: hackersConfig.interval,
      track_repos: Boolean(hackersConfig.track_repos),
      track_stars: Boolean(hackersConfig.track_stars),
      track_gists: Boolean(hackersConfig.track_gists),
    };
    const res = await request.post('/github_threat/hackers_config', payload);
    if (res.code === 200) message.success(pageText('pages.configurationSaved'));
    else message.error(res.message || pageText('pages.failedToSaveConfiguration'));
  } catch {
    message.error(pageText('pages.failedToSaveConfiguration'));
  }
};

const runHackersOnce = async () => {
  hackersRunLoading.value = true;
  try {
    const res = await request.post('/github_threat/hackers_run_once');
    if (res.code === 200) {
      message.success(res.data?.msg || pageText('pages.researcherMonitoringTaskQueued'));
      hackersConfig.is_running = true;
      fetchHackersConfig();
    } else {
      message.warning(res.data?.msg || res.message || pageText('pages.unableToStart'));
    }
  } catch {
    message.error(pageText('pages.requestFailed'));
  } finally {
    hackersRunLoading.value = false;
  }
};

// ==========================================
// 当前激活页签多选状态与全局刷新/静默轮询
// ==========================================
const activeSelectedKeys = computed(() => {
  if (mainTab.value === 'dlp') {
    if (activeTabDlp.value === 'findings') {
      return findingsGroupMode.value === 'repo' ? findingsRepoSelectedKeys.value : findingsSelectedRowKeys.value;
    }
    if (activeTabDlp.value === 'scheduler') return schedulerSelectedRowKeys.value;
    if (activeTabDlp.value === 'task') return taskSelectedRowKeys.value;
  } else {
    if (activeTabTi.value === 'cve_history') return cveSelectedRowKeys.value;
    if (activeTabTi.value === 'tools_target') return toolsSelectedRowKeys.value;
    if (activeTabTi.value === 'hackers_target') return hackersSelectedRowKeys.value;
  }
  return [];
});

const clearActiveSelection = () => {
  findingsSelectedRowKeys.value = [];
  findingsRepoSelectedKeys.value = [];
  schedulerSelectedRowKeys.value = [];
  taskSelectedRowKeys.value = [];
  cveSelectedRowKeys.value = [];
  toolsSelectedRowKeys.value = [];
  hackersSelectedRowKeys.value = [];
};

const refreshActiveView = async () => {
  isRefreshingActive.value = true;
  try {
    await fetchFindingsStats();
    if (mainTab.value === 'dlp') {
      if (activeTabDlp.value === 'findings') await fetchFindingsData();
      else if (activeTabDlp.value === 'scheduler') await fetchSchedulerData();
      else if (activeTabDlp.value === 'task') await fetchTaskData();
    } else {
      if (activeTabTi.value === 'cve_history') await Promise.all([fetchCveData(), fetchCveConfig()]);
      else if (activeTabTi.value === 'tools_target') await Promise.all([fetchToolsData(), fetchToolsConfig()]);
      else if (activeTabTi.value === 'hackers_target') await Promise.all([fetchHackersData(), fetchHackersConfig()]);
    }
  } finally {
    isRefreshingActive.value = false;
  }
};

let backgroundPollTimer = null;
const startBackgroundPoll = () => {
  stopBackgroundPoll();
  backgroundPollTimer = setInterval(() => {
    if (!autoPollEnabled.value) return;
    if (runningRadarCount.value > 0) {
      fetchCveConfig();
      fetchToolsConfig();
      fetchHackersConfig();
    }
    if (findingsStats.running_tasks > 0) {
      fetchFindingsStats();
      if (mainTab.value === 'dlp') {
        if (activeTabDlp.value === 'task') fetchTaskData();
        else if (activeTabDlp.value === 'findings') fetchFindingsData();
      }
    }
  }, 6000);
};

const stopBackgroundPoll = () => {
  if (backgroundPollTimer) {
    clearInterval(backgroundPollTimer);
    backgroundPollTimer = null;
  }
};

watch(() => route.query.tab, (newTab) => {
  applyRouteTabQuery(newTab);
});

watch(activeTabDlp, (newTab) => {
  if (newTab === 'findings') fetchFindingsData();
  else if (newTab === 'scheduler') fetchSchedulerData();
  else if (newTab === 'task') fetchTaskData();
});

watch(activeTabTi, (newTab) => {
  if (newTab === 'cve_history') fetchCveData();
  else if (newTab === 'tools_target') fetchToolsData();
  else if (newTab === 'hackers_target') fetchHackersData();
});

onMounted(() => {
  applyRouteTabQuery(route.query.tab);
  fetchFindingsStats();
  fetchFindingsData();
  fetchSchedulerData();
  fetchTaskData();
  fetchToolsData();
  fetchHackersData();
  fetchCveData();
  fetchCveConfig();
  fetchToolsConfig();
  fetchHackersConfig();
  fetchTokenStatus();
  startBackgroundPoll();
});

onActivated(() => {
  startBackgroundPoll();
});

onDeactivated(() => {
  historyDrawerVisible.value = false;
  findingDetailDrawerVisible.value = false;
  ignoredDrawerVisible.value = false;
  toolNotesDrawerVisible.value = false;
  cvePocDrawerVisible.value = false;
  schedulerModalVisible.value = false;
  taskModalVisible.value = false;
  toolModalVisible.value = false;
  hackerModalVisible.value = false;
  resultDrawerVisible.value = false;
  stopResultSyslogTimer();
  stopBackgroundPoll();
});

onUnmounted(() => {
  if (cveSearchTimer) {
    clearTimeout(cveSearchTimer);
    cveSearchTimer = null;
  }
  stopResultSyslogTimer();
  stopBackgroundPoll();
});
</script>

<style scoped>
.hero-brand-icon {
  margin-right: 6px;
  color: var(--arl-theme-text);
}

.gh-token-pill-wrap {
  display: inline-flex;
  align-items: center;
  gap: 2px;
}

.gh-token-pill {
  margin: 0;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 12px;
}

.gh-auto-poll {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.gh-auto-poll-label {
  font-size: 12px;
  color: var(--arl-text-secondary);
}

.gh-token-alert {
  margin-top: 10px;
}

.gh-settings-link {
  margin-left: 8px;
  font-weight: 500;
}

.gh-sub-tabs {
  margin-top: 10px;
}

.gh-tab-label {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.gh-tab-badge {
  font-family: var(--arl-font-mono);
  font-size: 11px;
  padding: 0 6px;
  border-radius: 9px;
  background: var(--arl-bg-hover);
  color: var(--arl-text-secondary);
}

.gh-tab-badge.is-highlight {
  background: rgba(250, 173, 20, 0.2);
  color: #d48806;
  font-weight: 600;
}

.gh-tab-badge.is-running {
  background: rgba(24, 144, 255, 0.16);
  color: var(--arl-theme-text);
  font-weight: 600;
}

.gh-findings-toolbar-wrap {
  width: 100%;
}
.gh-advanced-filter-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 8px;
  padding-top: 8px;
  border-top: 1px dashed var(--arl-border-color);
}

.gh-width-110 { width: 110px; }
.gh-width-120 { width: 120px; }
.gh-width-130 { width: 130px; }
.gh-width-160 { width: 160px; }
.gh-width-170 { width: 170px; }
.gh-width-180 { width: 180px; }
.gh-width-220 { width: 220px; }
.page-width-180 { width: 180px; }

.gh-input-icon {
  color: var(--arl-text-color);
  opacity: 0.35;
}

.gh-inline-switch-box,
.gh-schedule-strip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  background: var(--arl-bg-light);
  border: 1px solid var(--arl-border-color);
  border-radius: 6px;
  padding: 3px 8px;
  font-size: 12px;
  color: var(--arl-text-color);
}

.gh-repo-file-cell {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.gh-repo-line {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.gh-repo-link,
.gh-primary-link {
  color: var(--arl-theme-text);
  font-weight: 500;
  word-break: break-all;
}

.gh-path-link {
  font-family: var(--arl-font-mono);
  font-size: 12px;
  word-break: break-all;
  color: var(--arl-text-color);
}

.gh-path-link:hover {
  color: var(--arl-theme-text);
}

.gh-source-meta {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px;
}

.gh-source-names {
  font-size: 12px;
  color: var(--arl-text-secondary);
}

.gh-triage-cell,
.gh-meta-stack {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 4px;
}

.gh-triage-note-preview {
  font-size: 12px;
  color: var(--arl-text-secondary);
  max-width: 120px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.gh-time-text {
  font-size: 12px;
  color: var(--arl-text-secondary);
}

.gh-row-actions {
  display: inline-flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.gh-link-btn {
  padding: 0 4px;
}

.gh-clickable-tag {
  cursor: pointer;
}

.gh-breakdown-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.gh-repo-expanded-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 6px 8px;
}

.gh-repo-expanded-item {
  border: 1px solid var(--arl-border-color);
  border-radius: 6px;
  padding: 8px 10px;
  background: var(--arl-bg-card);
}

.gh-repo-expanded-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 6px;
}

.gh-cve-cell {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.gh-cve-title-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.gh-cve-link {
  color: #cf1322;
  font-weight: 600;
  font-size: 13px;
}

:global(body.dark-mode) .gh-cve-link {
  color: #ff7875;
}

.gh-cve-quick-ops {
  display: flex;
  align-items: center;
  gap: 8px;
}

.gh-mini-op {
  padding: 0;
  height: auto;
  font-size: 12px;
}

.gh-researcher-cell {
  display: flex;
  align-items: center;
  gap: 10px;
}

.gh-sub-caption {
  font-size: 12px;
  color: var(--arl-text-secondary);
  margin-top: 2px;
}

.gh-drawer-summary-bar {
  margin-bottom: 14px;
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  background: var(--arl-bg-light);
  border: 1px solid var(--arl-border-color);
  padding: 10px 14px;
  border-radius: 6px;
}

.gh-drawer-submeta {
  width: 100%;
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.gh-drawer-title-name {
  font-weight: 600;
  font-size: 14px;
}

.gh-drawer-filter-row {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  margin-bottom: 12px;
  align-items: center;
}

.gh-drawer-triage-inline {
  margin-top: 6px;
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px;
}

.gh-triage-editor {
  margin-top: 16px;
  padding: 12px 14px;
  border: 1px solid var(--arl-border-color);
  border-radius: 6px;
  background: var(--arl-bg-light);
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.gh-editor-row {
  display: flex;
  align-items: center;
  gap: 12px;
}

.gh-editor-row-col {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.gh-editor-label {
  font-size: 13px;
  font-weight: 500;
  color: var(--arl-text-color);
}

.gh-editor-actions {
  display: flex;
  justify-content: flex-end;
}

.gh-ignored-add-row {
  display: flex;
  gap: 8px;
  margin-bottom: 14px;
}

.gh-release-notes-box {
  white-space: pre-wrap;
  word-break: break-word;
  font-family: var(--arl-font-mono);
  font-size: 12px;
  line-height: 1.6;
  background: var(--arl-bg-light);
  border: 1px solid var(--arl-border-color);
  border-radius: 6px;
  padding: 12px 14px;
  max-height: 540px;
  overflow-y: auto;
  color: var(--arl-text-color);
}

.gh-log-terminal {
  height: 480px;
  overflow-y: auto;
}

.gh-log-line {
  margin-bottom: 4px;
  word-break: break-all;
  border-bottom: 1px dashed rgba(255, 255, 255, 0.08);
  padding-bottom: 2px;
}

.gh-log-time {
  margin-right: 8px;
  opacity: 0.7;
}

.gh-log-level {
  font-weight: bold;
  margin-right: 8px;
  color: #52c41a;
}

.gh-log-level.is-error { color: #ff4d4f; }
.gh-log-level.is-warning { color: #faad14; }

.gh-log-title {
  margin-right: 8px;
}

.gh-preset-block {
  margin-top: 8px;
}

.gh-preset-label {
  font-size: 12px;
  color: var(--arl-text-secondary);
  margin-bottom: 6px;
}

.gh-preset-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.gh-status-cell {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.gh-status-error-icon {
  color: #ff4d4f;
  cursor: help;
}

.gh-status-warn-icon {
  color: #faad14;
  cursor: help;
}

.gh-drawer-msg-alert {
  margin-bottom: 12px;
}

.gh-token-popover {
  max-width: 380px;
}

.gh-token-popover-summary {
  font-size: 12px;
  color: var(--arl-text-color);
  line-height: 1.5;
}

.gh-token-popover-list {
  margin-top: 8px;
  padding-top: 8px;
  border-top: 1px solid var(--arl-border-color);
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.gh-token-popover-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.gh-token-mask {
  font-family: var(--arl-font-mono);
  font-size: 11px;
  color: var(--arl-text-secondary);
}

.gh-web-verify-link {
  font-size: 12px;
  white-space: nowrap;
}

.gh-raw-content-bar {
  margin-top: 10px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.gh-raw-content-meta {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.gh-raw-content-err {
  font-size: 12px;
  color: #ff4d4f;
}

.gh-commits-panel {
  border: 1px solid var(--arl-border-color);
  border-radius: 6px;
  padding: 8px 10px;
  background: var(--arl-bg-light);
}

.gh-commits-title {
  font-size: 12px;
  font-weight: 600;
  margin-bottom: 6px;
  color: var(--arl-text-color);
}

.gh-commit-row {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
  line-height: 1.6;
}

.gh-commit-sha {
  font-family: var(--arl-font-mono);
  flex-shrink: 0;
}

.gh-commit-msg {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.gh-commit-meta {
  flex-shrink: 0;
  font-size: 11px;
  color: var(--arl-text-secondary);
}

.gh-triage-badges {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px;
}

.gh-matched-rules-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px;
  margin-top: 4px;
}

.gh-mini-rule-tag {
  font-size: 11px;
  line-height: 16px;
  margin: 0;
}

.gh-more-rules {
  font-size: 11px;
  color: var(--arl-text-secondary);
}

.gh-drawer-rules-row {
  margin-top: 6px;
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.gh-secret-previews-box,
.gh-extracted-assets-box {
  margin-top: 10px;
  border: 1px solid var(--arl-border-color);
  border-radius: 6px;
  padding: 8px 10px;
  background: var(--arl-bg-light);
}

.gh-secret-preview-row {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-top: 4px;
  flex-wrap: wrap;
}

.gh-secret-preview-code {
  font-family: var(--arl-font-mono);
  font-size: 12px;
  word-break: break-all;
}

.gh-extracted-assets-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 6px;
}

.gh-extracted-assets-list {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.gh-asset-val {
  font-family: var(--arl-font-mono);
  font-size: 12px;
}

.gh-compiled-preview {
  margin-top: 6px;
  font-size: 12px;
  color: var(--arl-text-secondary);
  word-break: break-all;
}

.gh-cve-tags-row {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  margin-top: 4px;
}

.gh-cve-filter-popover {
  width: 260px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.gh-cve-filter-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.gh-cve-filter-label {
  font-size: 12px;
  color: var(--arl-text-secondary);
}

.gh-cve-filter-actions {
  display: flex;
  justify-content: flex-end;
}

.gh-assets-box {
  margin-bottom: 12px;
  border: 1px solid var(--arl-border-color);
  border-radius: 6px;
  padding: 8px 10px;
  background: var(--arl-bg-light);
}

.gh-asset-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-size: 12px;
  line-height: 1.8;
}

.gh-poc-card {
  border: 1px solid var(--arl-border-color);
  border-radius: 6px;
  padding: 10px 12px;
  margin-bottom: 10px;
  background: var(--arl-bg-light);
}

.gh-compact-modal-form {
  margin-top: 8px;
}

.gh-compact-item {
  margin-bottom: 14px;
}

.gh-label-with-link {
  width: 100%;
  display: inline-flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.gh-preset-chips-tight {
  margin-top: 6px;
}

.gh-scenario-grid {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 8px;
}

.gh-scenario-card {
  border: 1px solid var(--arl-border-color);
  border-radius: 8px;
  padding: 10px 10px 8px;
  cursor: pointer;
  background: var(--arl-bg-light);
  transition: border-color 0.18s ease, background-color 0.18s ease, box-shadow 0.18s ease;
}

.gh-scenario-card:hover {
  border-color: var(--arl-theme-color);
}

.gh-scenario-card.is-active {
  border-color: var(--arl-theme-color);
  background: rgba(24, 144, 255, 0.08);
  box-shadow: 0 0 0 1px rgba(24, 144, 255, 0.25);
}

.gh-scenario-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 4px;
  margin-bottom: 4px;
}

.gh-scenario-title {
  font-size: 13px;
  font-weight: 600;
  color: var(--arl-text-color);
}

.gh-scenario-badge {
  font-size: 10px;
  line-height: 16px;
  padding: 0 5px;
  border-radius: 9px;
  background: var(--arl-bg-hover);
  color: var(--arl-text-secondary);
  white-space: nowrap;
}

.gh-scenario-card.is-active .gh-scenario-badge {
  background: rgba(24, 144, 255, 0.18);
  color: var(--arl-theme-text);
  font-weight: 600;
}

.gh-scenario-desc {
  font-size: 11px;
  line-height: 1.45;
  color: var(--arl-text-secondary);
}

.gh-cron-quick-row {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.gh-cron-custom-input {
  margin-top: 6px;
}

.gh-advanced-section {
  border: 1px solid var(--arl-border-color);
  border-radius: 8px;
  overflow: hidden;
  background: var(--arl-bg-light);
}

.gh-advanced-toggle {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 12px;
  cursor: pointer;
  user-select: none;
  font-size: 12px;
}

.gh-advanced-toggle:hover {
  background: var(--arl-bg-hover);
}

.gh-advanced-title {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-weight: 600;
  color: var(--arl-text-color);
  flex-shrink: 0;
}

.gh-advanced-summary {
  font-size: 11px;
  color: var(--arl-text-secondary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.gh-advanced-body {
  padding: 10px 12px 6px;
  border-top: 1px solid var(--arl-border-color);
}

.gh-compact-check-wrap {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 14px;
}

.gh-advanced-switches-row {
  display: flex;
  flex-wrap: wrap;
  gap: 16px;
  padding: 2px 0 6px;
}

.gh-advanced-switch-item {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  color: var(--arl-text-color);
}

.gh-help-icon {
  color: var(--arl-text-secondary);
  cursor: help;
}

.page-flush-bottom { margin-bottom: 0; }
.page-placeholder { color: var(--arl-text-color); opacity: 0.3; }
.page-summary-caption { color: var(--arl-text-secondary); font-size: 12px; }
.page-log-empty { color: rgba(255, 255, 255, 0.45); font-style: italic; }
.page-modal-form { margin-top: 16px; }
</style>
