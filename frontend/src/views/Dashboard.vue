<template>
  <div class="dashboard-container" :class="{ 'is-dark-mode': isDarkMode, 'page-wide-text': pageLocale !== 'zh-CN' }">
    <!-- 顶部 Microsoft Defender EASM 风格 Command Bar -->
    <div class="dashboard-meta-bar">
      <div class="meta-bar-left">
        <span class="meta-subtitle">{{ pageText('pages.dashboardOverviewSubtitle') }}</span>
        <span
          class="meta-status-pill"
          :class="{
            'is-active': (sysInfo.tasks?.running || 0) > 0,
            'is-queued': !(sysInfo.tasks?.running || 0) && (sysInfo.tasks?.waiting || 0) > 0,
            'is-healthy': !(sysInfo.tasks?.running || 0) && !(sysInfo.tasks?.waiting || 0),
          }"
        >
          <span
            class="status-dot-sm"
            :class="{
              'is-running pulse-subtle': (sysInfo.tasks?.running || 0) > 0,
              'is-waiting': !(sysInfo.tasks?.running || 0) && (sysInfo.tasks?.waiting || 0) > 0,
              'is-ok': !(sysInfo.tasks?.running || 0) && !(sysInfo.tasks?.waiting || 0),
            }"
          ></span>
          <template v-if="(sysInfo.tasks?.running || 0) > 0">
            {{ pageText('pages.activeTasksSummary', { count: sysInfo.tasks.running }) }}
          </template>
          <template v-else-if="(sysInfo.tasks?.waiting || 0) > 0">
            {{ pageText('pages.queuedTasksSummary', { count: sysInfo.tasks.waiting }) }}
          </template>
          <template v-else>
            {{ pageText('pages.schedulerIdle') }}
          </template>
        </span>
      </div>

      <div class="meta-command-bar">
        <button
          type="button"
          class="fluent-cmd-btn"
          @click="router.push({ path: '/taskList', query: { tab: 'task' } })"
        >
          <PlusOutlined class="cmd-icon" />
          <span>{{ pageText('pages.newDiscoveryTask') }}</span>
        </button>
        <button
          type="button"
          class="fluent-cmd-btn"
          @click="router.push({ path: '/asset-search', query: { tab: 'site' } })"
        >
          <SearchOutlined class="cmd-icon" />
          <span>{{ pageText('navigation.assetSearch') }}</span>
        </button>
        <button
          type="button"
          class="fluent-cmd-btn"
          :disabled="isManualRefreshing"
          @click="handleManualRefresh"
        >
          <ReloadOutlined class="cmd-icon" :spin="isManualRefreshing" />
          <span>{{ pageText('pages.refresh') }}</span>
        </button>
        <span v-if="lastUpdatedTime" class="cmd-divider"></span>
        <span v-if="lastUpdatedTime" class="meta-updated-time">
          {{ pageText('pages.lastUpdatedAt', { time: lastUpdatedTime }) }}
        </span>
      </div>
    </div>

    <!-- Row 1: 4 组 Defender EASM 攻击面摘要指标卡（纯白柔影浮层，去灰框图标盒） -->
    <div class="dashboard-section section-posture">
      <a-row :gutter="[16, 16]" class="stat-row">
        <!-- 卡片 1: 站点资产总量 -->
        <a-col :xs="24" :sm="12" :md="12" :lg="6">
          <a-card
            class="easm-card posture-card clickable-card"
            :bordered="false"
            @click="router.push({ path: '/asset-search', query: { scope_mode: 'managed', tab: 'site' } })"
          >
            <a-skeleton :loading="initialLoading" active :paragraph="{ rows: 2 }" :title="false">
              <div class="card-inner">
                <div class="card-top-header">
                  <span class="card-title-text">{{ pageText('pages.totalWebsiteAssets') }}</span>
                  <DatabaseOutlined class="card-header-glyph is-brand" />
                </div>
                <div class="card-metric-num is-brand-link">
                  {{ Number(stats.total_assets || 0).toLocaleString() }}
                </div>
                <div class="card-footer-ribbon">
                  <div class="status-indicator">
                    <span class="status-dot-sm is-ok"></span>
                    <span class="status-text">{{ pageText('pages.websiteMonitoringActive') }}</span>
                  </div>
                  <span class="footer-link-hint">{{ pageText('pages.viewWebsiteAssets') }}</span>
                </div>
              </div>
            </a-skeleton>
          </a-card>
        </a-col>

        <!-- 卡片 2: 今日扫描动向 -->
        <a-col :xs="24" :sm="12" :md="12" :lg="6">
          <a-card class="easm-card posture-card" :bordered="false">
            <a-skeleton :loading="initialLoading" active :paragraph="{ rows: 2 }" :title="false">
              <div class="card-inner">
                <div class="card-top-header">
                  <span class="card-title-text">{{ pageText('pages.todaySScanningActivity') }}</span>
                  <SyncOutlined class="card-header-glyph is-brand" />
                </div>
                <div class="dual-metric-wrap">
                  <div class="metric-cell clickable-cell" @click="router.push({ path: '/taskList', query: { tab: 'task' } })">
                    <div class="cell-val">{{ stats.today_tasks || 0 }}</div>
                    <div class="cell-lbl">{{ pageText('pages.newScanningTasks') }}</div>
                  </div>
                  <div class="metric-divider"></div>
                  <div class="metric-cell clickable-cell" @click="router.push({ path: '/asset-search', query: { scope_mode: 'managed', tab: 'site' } })">
                    <div class="cell-val is-brand">{{ stats.today_new_assets || 0 }}</div>
                    <div class="cell-lbl">{{ pageText('pages.newWebsitesDiscovered') }}</div>
                  </div>
                </div>
                <div class="card-footer-ribbon">
                  <div class="status-indicator">
                    <span class="status-dot-sm is-running"></span>
                    <span class="status-text">{{ pageText('pages.activeAssetDiscovery') }}</span>
                  </div>
                  <span class="footer-link-hint" @click="router.push({ path: '/taskList', query: { tab: 'task' } })">{{ pageText('pages.viewTaskActivity') }}</span>
                </div>
              </div>
            </a-skeleton>
          </a-card>
        </a-col>

        <!-- 卡片 3: 漏洞风险概览（8px Fluent 堆叠条 + 5 级微色点下钻） -->
        <a-col :xs="24" :sm="12" :md="12" :lg="6">
          <a-card class="easm-card posture-card" :bordered="false">
            <a-skeleton :loading="initialLoading" active :paragraph="{ rows: 2 }" :title="false">
              <div class="card-inner">
                <div class="card-top-header">
                  <span class="card-title-text">{{ pageText('pages.vulnerabilityOverview') }}</span>
                  <AlertOutlined class="card-header-glyph" :class="criticalVulnCount > 0 ? 'is-danger' : 'is-brand'" />
                </div>
                <div class="vuln-matrix-header">
                  <span class="vuln-total-num">{{ totalVulnCount }}</span>
                  <span v-if="criticalVulnCount > 0" class="risk-status-badge is-alert">
                    <span class="status-dot-sm is-danger pulse-subtle"></span>
                    {{ pageText('pages.highCriticalCount', { count: criticalVulnCount }) }}
                  </span>
                  <span v-else class="risk-status-badge is-healthy">
                    <span class="status-dot-sm is-ok"></span>
                    {{ pageText('pages.nucleiNoCriticalOrHighFindings') }}
                  </span>
                </div>
                <div class="vuln-total-unit" :title="pageText('pages.findingsAllEnginesCombinedWithoutDeduplication')">
                  {{ pageText('pages.findingsAllEnginesCombinedWithoutDeduplication') }}
                </div>

                <!-- 8px 清澈 Fluent 5 级堆叠比例条 -->
                <div class="vuln-stack-bar" aria-hidden="true">
                  <template v-if="totalVulnCount > 0">
                    <span
                      v-for="item in vulnBreakdownItems"
                      :key="item.key"
                      v-show="item.count > 0"
                      class="vuln-stack-seg"
                      :class="item.key"
                      :style="{ width: getVulnSegmentWidth(item.count) }"
                    ></span>
                  </template>
                  <span v-else class="vuln-stack-empty"></span>
                </div>

                <!-- 5 项清爽微色点计数（保留一键下钻） -->
                <div class="vuln-breakdown-row">
                  <a-tooltip v-for="item in vulnBreakdownItems" :key="item.key" :title="item.tooltip">
                    <div
                      class="vuln-stat-item"
                      :class="{ 'is-empty': !item.count }"
                      @click="handleVulnBreakdownClick(item.key)"
                    >
                      <div class="vuln-stat-top">
                        <span class="vuln-dot" :class="item.key"></span>
                        <span class="vuln-stat-name">{{ item.label }}</span>
                      </div>
                      <span class="vuln-stat-cnt">{{ item.count }}</span>
                    </div>
                  </a-tooltip>
                </div>
              </div>
            </a-skeleton>
          </a-card>
        </a-col>

        <!-- 卡片 4: GitHub 威胁与情报 (今日) -->
        <a-col :xs="24" :sm="12" :md="12" :lg="6">
          <a-card
            class="easm-card posture-card clickable-card"
            :bordered="false"
            @click="router.push('/GitHubTasks/GitHubTasksList')"
          >
            <a-skeleton :loading="initialLoading" active :paragraph="{ rows: 2 }" :title="false">
              <div class="card-inner">
                <div class="card-top-header">
                  <span class="card-title-text">{{ pageText('pages.githubThreatsAndIntelligenceToday') }}</span>
                  <GithubOutlined class="card-header-glyph" :class="(sysInfo.github_today?.leaks || 0) > 0 ? 'is-danger' : 'is-muted'" />
                </div>
                <div class="dual-metric-wrap">
                  <div class="metric-cell clickable-cell" @click.stop="router.push('/GitHubTasks/GitHubTasksList?tab=scheduler')">
                    <div class="cell-val" :class="{ 'val-danger': (sysInfo.github_today?.leaks || 0) > 0 }">
                      {{ sysInfo.github_today?.leaks || 0 }}
                      <span v-if="(sysInfo.github_today?.leaks || 0) > 0" class="status-dot-sm is-danger pulse-subtle inline-dot"></span>
                    </div>
                    <div class="cell-lbl">{{ pageText('pages.codeLeaksToday') }}</div>
                  </div>
                  <div class="metric-divider"></div>
                  <a-tooltip placement="bottom">
                    <template #title>
                      <div class="intel-tooltip-box">
                        <div class="tooltip-title">{{ pageText('pages.newIntelligenceToday') }}</div>
                        <div>{{ pageText('pages.newCves') }}{{ sysInfo.github_today_breakdown?.cves || 0 }}</div>
                        <div>{{ pageText('pages.trackedResearchers') }}{{ sysInfo.github_today_breakdown?.hackers || 0 }}</div>
                        <div>{{ pageText('pages.otherIntelligence') }}{{ sysInfo.github_today_breakdown?.general || 0 }}</div>
                        <div class="tooltip-sep"></div>
                        <div class="tooltip-title">{{ pageText('pages.allTimeTotals') }}</div>
                        <div>{{ pageText('pages.cves') }}{{ sysInfo.github_totals?.cves || 0 }}</div>
                        <div>{{ pageText('pages.monitoredTools') }}{{ sysInfo.github_totals?.tools || 0 }}</div>
                        <div>{{ pageText('pages.trackedResearchers') }}{{ sysInfo.github_totals?.hackers || 0 }}</div>
                      </div>
                    </template>
                    <div class="metric-cell clickable-cell" @click.stop="router.push('/GitHubTasks/GitHubTasksList?tab=cve_history')">
                      <div class="cell-val" :class="{ 'is-brand': (sysInfo.github_today?.intel || 0) > 0 }">
                        {{ sysInfo.github_today?.intel || 0 }}
                      </div>
                      <div class="cell-lbl">{{ pageText('pages.threatIntelligenceToday') }}</div>
                    </div>
                  </a-tooltip>
                </div>
                <div class="card-footer-ribbon">
                  <div class="status-indicator">
                    <span class="status-dot-sm is-ok"></span>
                    <span class="status-text">{{ pageText('pages.monitorTaskCount', { count: stats.github_monitors || 0 }) }}</span>
                  </div>
                  <span class="footer-link-hint" @click.stop="router.push('/GitHubTasks/GitHubTasksList')">{{ pageText('pages.intelligenceDashboard') }}</span>
                </div>
              </div>
            </a-skeleton>
          </a-card>
        </a-col>
      </a-row>
    </div>

    <!-- Row 2: 通透系统算力与调度健康状态条（微软蓝进度条 + 微软绿健康标识） -->
    <div class="dashboard-section section-health-ribbon">
      <div class="health-ribbon-bar">
        <a-skeleton :loading="initialLoading" active :paragraph="{ rows: 1 }" :title="false">
          <div class="ribbon-items-container">
            <!-- CPU 指标 -->
            <div class="ribbon-item">
              <span class="ribbon-icon"><DashboardOutlined /></span>
              <span class="ribbon-name">CPU</span>
              <span class="ribbon-val" :class="{ 'text-danger': sysInfo.cpu_percent > 80 }">
                {{ sysInfo.cpu_percent }}%
              </span>
              <div class="ribbon-progress-track">
                <div
                  class="ribbon-progress-bar"
                  :class="{ 'is-danger': sysInfo.cpu_percent > 80 }"
                  :style="{ width: Math.min(sysInfo.cpu_percent || 0, 100) + '%' }"
                ></div>
              </div>
            </div>

            <div class="ribbon-divider"></div>

            <!-- 内存指标 -->
            <a-tooltip placement="bottom">
              <template #title>
                <div class="tooltip-detail-box">
                  <div>{{ pageText('pages.hostPhysicalMemory') }}{{ sysInfo.mem_used_gb }} / {{ sysInfo.mem_total_gb }} {{ pageText('pages.gbAvailable') }} {{ sysInfo.mem_available_gb }} GB）</div>
                  <div>{{ pageText('pages.swapUsage') }} {{ sysInfo.swap_percent }}{{ pageText('pages.total') }} {{ sysInfo.swap_total_gb }} GB）</div>
                  <div v-if="sysInfo.mem_alert === 'critical'" class="page-error-note">{{ pageText('pages.hostMemoryUsageIsVeryHighReviewTheNumber') }}</div>
                  <div v-else-if="sysInfo.mem_alert === 'warning'" class="page-warning-note">{{ pageText('pages.hostMemoryUsageIsElevatedMonitorOverallResourceUsage') }}</div>
                </div>
              </template>
              <div class="ribbon-item cursor-help">
                <span class="ribbon-icon"><DatabaseOutlined /></span>
                <span class="ribbon-name">{{ pageText('pages.memory') }}</span>
                <span class="ribbon-val" :class="{ 'text-danger': sysInfo.mem_alert === 'critical', 'text-warning': sysInfo.mem_alert === 'warning' }">
                  {{ sysInfo.mem_percent }}%
                </span>
                <span class="ribbon-subval">({{ sysInfo.mem_used_gb }}/{{ sysInfo.mem_total_gb }}G)</span>
                <div class="ribbon-progress-track">
                  <div
                    class="ribbon-progress-bar"
                    :class="{
                      'is-danger': sysInfo.mem_alert === 'critical',
                      'is-warning': sysInfo.mem_alert === 'warning',
                    }"
                    :style="{ width: Math.min(sysInfo.mem_percent || 0, 100) + '%' }"
                  ></div>
                </div>
                <span v-if="sysInfo.mem_alert === 'critical'" class="ribbon-alert-pill is-danger">{{ pageText('pages.criticalWarning') }}</span>
                <span v-else-if="sysInfo.mem_alert === 'warning'" class="ribbon-alert-pill is-warning">{{ pageText('pages.elevated') }}</span>
              </div>
            </a-tooltip>

            <div class="ribbon-divider"></div>

            <!-- 磁盘指标 -->
            <div class="ribbon-item">
              <span class="ribbon-icon"><HddOutlined /></span>
              <span class="ribbon-name">{{ pageText('pages.disk') }}</span>
              <span class="ribbon-val" :class="{ 'text-danger': sysInfo.disk_percent > 90 }">
                {{ sysInfo.disk_percent }}%
              </span>
              <div class="ribbon-progress-track">
                <div
                  class="ribbon-progress-bar"
                  :class="{ 'is-danger': sysInfo.disk_percent > 90 }"
                  :style="{ width: Math.min(sysInfo.disk_percent || 0, 100) + '%' }"
                ></div>
              </div>
            </div>

            <div class="ribbon-divider"></div>

            <!-- 扫描调度流水线 (Celery) -->
            <div class="ribbon-item cursor-pointer ribbon-tasks-item" @click="handleTaskRibbonClick">
              <span class="ribbon-icon"><ThunderboltOutlined /></span>
              <span class="ribbon-name">{{ pageText('pages.scanScheduling') }}</span>
              <div class="ribbon-task-badges">
                <span
                  class="task-badge"
                  :class="{ 'is-running': (sysInfo.tasks?.running || 0) > 0 }"
                  @click.stop="handleRunningBadgeClick"
                >
                  <span v-if="(sysInfo.tasks?.running || 0) > 0" class="status-dot-sm is-running pulse-subtle"></span>
                  <span class="num">{{ sysInfo.tasks?.running || 0 }}</span> {{ pageText('pages.running') }}
                </span>
                <span
                  class="task-badge"
                  :class="{ 'is-waiting': (sysInfo.tasks?.waiting || 0) > 0 }"
                  @click.stop="handleWaitingBadgeClick"
                >
                  <span class="num">{{ sysInfo.tasks?.waiting || 0 }}</span> {{ pageText('pages.queued') }}
                </span>
              </div>
              <RightOutlined class="ribbon-arrow" />
            </div>

            <div class="ribbon-divider"></div>

            <!-- OSINT 出口代理状态 -->
            <div class="ribbon-item cursor-pointer ribbon-proxy-item" @click="router.push({ path: '/systemSettings', query: { tab: 'proxy', focus: 'osint' } })">
              <span class="ribbon-icon"><GlobalOutlined /></span>
              <span class="ribbon-name">{{ pageText('pages.proxyRibbonExitTitle') }}</span>
              <span class="proxy-ribbon-pill" :class="proxyRibbonClass">
                <span v-if="proxyRibbonPulse" class="status-dot-sm pulse-subtle" :class="'is-pulse-' + proxyRibbonPulse"></span>
                <span v-else-if="proxyRibbonClass === 'is-ok'" class="status-dot-sm is-ok"></span>
                {{ proxyRibbonText }}
              </span>
              <RightOutlined class="ribbon-arrow" />
            </div>
          </div>
        </a-skeleton>
      </div>
    </div>

    <!-- Row 3: 主体态势（近 7 天暴露面与风险趋势 + 无嵌套 Fluent 安全动态流） -->
    <div class="dashboard-section section-main">
      <a-row :gutter="[16, 16]" class="main-row">
        <!-- 左侧：近 7 天站点与风险演进趋势 -->
        <a-col :xs="24" :lg="16" class="main-col">
          <a-card class="easm-card main-card trend-card" :bordered="false">
            <template #title>
              <div class="card-header-flex">
                <div class="card-header-title">
                  <LineChartOutlined class="card-header-icon" />
                  <span>{{ pageText('pages.websiteExposureAndRiskTrends') }}</span>
                </div>
                <div class="trend-controls">
                  <div class="fluent-pivot-group">
                    <span
                      class="pivot-item"
                      :class="{ active: trendFilter === 'all' }"
                      @click="setTrendFilter('all')"
                    >{{ pageText('pages.combined') }}</span>
                    <span
                      class="pivot-item"
                      :class="{ active: trendFilter === 'assets' }"
                      @click="setTrendFilter('assets')"
                    >{{ pageText('pages.websitesOnly') }}</span>
                    <span
                      class="pivot-item"
                      :class="{ active: trendFilter === 'risks' }"
                      @click="setTrendFilter('risks')"
                    >{{ pageText('pages.risksAndIntelligenceOnly') }}</span>
                  </div>
                  <span class="range-tag">{{ pageText('tasks.last7Days') }}</span>
                </div>
              </div>
            </template>
            <div class="card-body-wrapper">
              <a-skeleton v-if="initialLoading" active :paragraph="{ rows: 6 }" style="padding: 12px;" />
              <div v-show="!initialLoading" ref="chartRef" class="echarts-box"></div>
            </div>
          </a-card>
        </a-col>

        <!-- 右侧：无“框套框”极简安全动态流 -->
        <a-col :xs="24" :lg="8" class="main-col">
          <a-card class="easm-card main-card log-card" :bordered="false">
            <template #title>
              <div class="card-header-flex">
                <div class="card-header-title">
                  <ClockCircleOutlined class="card-header-icon" />
                  <span>{{ pageText('pages.securityAndSchedulingActivity') }}</span>
                </div>
                <div class="fluent-pivot-group compact">
                  <span
                    class="pivot-item"
                    :class="{ active: logFilter === 'all' }"
                    @click="logFilter = 'all'"
                  >{{ pageText('pages.all') }}</span>
                  <span
                    class="pivot-item"
                    :class="{ active: logFilter === 'warn' }"
                    @click="logFilter = 'warn'"
                  >{{ pageText('pages.warningsErrors') }}</span>
                  <span
                    class="pivot-item"
                    :class="{ active: logFilter === 'task' }"
                    @click="logFilter = 'task'"
                  >{{ pageText('pages.taskActivity') }}</span>
                </div>
              </div>
            </template>
            <div class="card-body-wrapper">
              <a-skeleton v-if="initialLoading" active :paragraph="{ rows: 4 }" style="padding: 12px;" />
              <div v-else class="log-scroll-area">
                <div v-if="filteredGroupedLogs.length > 0" class="log-list-container">
                  <template v-for="(item, idx) in filteredGroupedLogs" :key="idx">
                    <!-- 心跳聚合折叠条 -->
                    <div
                      v-if="item.isHeartbeatGroup"
                      class="heartbeat-group-row"
                      @click="item.expanded = !item.expanded"
                    >
                      <div class="heartbeat-info">
                        <SyncOutlined class="heartbeat-icon" />
                        <span>{{ pageText('pages.schedulerHeartbeatsGrouped', { count: item.count }) }}</span>
                      </div>
                      <span class="heartbeat-toggle">
                        {{ item.expanded ? pageText('pages.collapse') : pageText('pages.expand') }}
                        <DownOutlined v-if="!item.expanded" class="toggle-chevron" />
                        <UpOutlined v-else class="toggle-chevron" />
                      </span>
                    </div>

                    <!-- 展开的心跳详情 -->
                    <div v-if="item.isHeartbeatGroup && item.expanded" class="heartbeat-expanded-box">
                      <div
                        v-for="(subLog, subIdx) in item.items"
                        :key="subIdx"
                        class="log-list-row heartbeat-sub-item"
                        @click="showLogDetail(subLog)"
                      >
                        <span class="log-type-tag info">{{ pageText('pages.schedulerHeartbeat') }}</span>
                        <span class="log-msg-preview">{{ subLog.message }}</span>
                        <span class="log-item-time">{{ subLog.create_time ? subLog.create_time.substring(11, 19) : '' }}</span>
                      </div>
                    </div>

                    <!-- 纯白底极细分割线动态条目（彻底去除框套框） -->
                    <div
                      v-if="!item.isHeartbeatGroup"
                      class="log-list-row"
                      :class="[getLogMeta(item).type, { 'is-error-row': item.level === 'error' }]"
                      @click="showLogDetail(item)"
                    >
                      <div class="log-item-top">
                        <div class="log-tag-group">
                          <span class="log-type-tag" :class="getLogMeta(item).type">
                            {{ getLogMeta(item).tag }}
                          </span>
                          <span v-if="getLogMeta(item).isCve" class="cve-inline-pill">{{ getLogMeta(item).mainText }}</span>
                        </div>
                        <span class="log-item-time">{{ formatTime(item.create_time) }}</span>
                      </div>
                      <div class="log-item-msg">
                        <span v-if="!getLogMeta(item).isCve">{{ getLogMeta(item).desc || item.message }}</span>
                        <span v-else class="cve-msg-highlight">{{ getLogMeta(item).desc }}</span>
                      </div>
                    </div>
                  </template>
                </div>
                <div v-else class="empty-log-box">
                  <a-empty :description="pageText('pages.noActivityInThisCategory')" :image="simpleImage" />
                </div>
              </div>
            </div>
          </a-card>
        </a-col>
      </a-row>
    </div>

    <!-- Row 4: 底部三栏洞察（EASM 指纹横向条形分布 + 清澈漏洞环形图 + 无边框任务流水） -->
    <div class="dashboard-section section-widgets">
      <a-row :gutter="[16, 16]" class="widget-row">
        <!-- 模块 1: Web 指纹与组件 TOP 5 -->
        <a-col :xs="24" :lg="8" class="widget-col">
          <a-card class="easm-card widget-card" :bordered="false">
            <template #title>
              <div class="card-header-flex">
                <div class="card-header-title">
                  <TagsOutlined class="card-header-icon" />
                  <span>{{ pageText('pages.top5WebTechnologyFingerprints') }}</span>
                </div>
                <span class="widget-extra-link" @click="router.push('/fingerprint')">
                  {{ pageText('pages.fingerprintLibrary') }} <RightOutlined class="page-small-label" />
                </span>
              </div>
            </template>
            <div class="widget-body-wrapper">
              <a-skeleton v-if="initialLoading" active :paragraph="{ rows: 4 }" />
              <div v-else-if="widgetsData.top_fingerprints && widgetsData.top_fingerprints.length > 0" class="finger-list-container">
                <div
                  v-for="(item, idx) in widgetsData.top_fingerprints"
                  :key="idx"
                  class="finger-rank-row"
                  @click="router.push({ path: '/asset-search', query: { scope_mode: 'managed', tab: 'site', finger: item.name } })"
                  :title="pageText('pages.clickToFindWebsitesWithThisFingerprint')"
                >
                  <div class="finger-row-head">
                    <div class="finger-left-box">
                      <span class="rank-index" :class="{ 'is-top': idx === 0 }">{{ idx + 1 }}</span>
                      <span class="finger-name" :title="item.name">{{ item.name }}</span>
                      <span class="finger-category-tag" :class="getFingerCategory(item.name).toLowerCase()">
                        {{ formatFingerCategory(getFingerCategory(item.name)) }}
                      </span>
                    </div>
                    <div class="finger-count-box">
                      <span class="finger-count-num">{{ item.count }}</span>
                      <span class="finger-pct-lbl">{{ getFingerRatio(item.count) }}</span>
                    </div>
                  </div>
                  <a-tooltip :title="pageText('pages.barLengthsAreRelativeToTheMostCommonFingerprint')">
                    <div class="finger-progress-bar">
                      <div class="finger-progress-fill" :style="{ width: getFingerPercent(item.count) + '%' }"></div>
                    </div>
                  </a-tooltip>
                </div>
              </div>
              <div v-else class="empty-widget-box">
                <a-empty :description="pageText('pages.noAggregatedFingerprintData')" :image="simpleImage" />
              </div>
            </div>
          </a-card>
        </a-col>

        <!-- 模块 2: 漏洞严重级别分布 -->
        <a-col :xs="24" :lg="8" class="widget-col">
          <a-card class="easm-card widget-card" :bordered="false">
            <template #title>
              <div class="card-header-flex">
                <div class="card-header-title">
                  <PieChartOutlined class="card-header-icon" />
                  <span>{{ pageText('pages.vulnerabilitySeverityDistribution') }}</span>
                </div>
                <div class="fluent-pivot-group compact">
                  <span
                    class="pivot-item"
                    :class="{ active: vulnEngineMode === 'all' }"
                    @click="setVulnEngineMode('all')"
                  >{{ pageText('pages.allLabel2') }}</span>
                  <span
                    class="pivot-item"
                    :class="{ active: vulnEngineMode === 'nuclei' }"
                    @click="setVulnEngineMode('nuclei')"
                  >Nuclei</span>
                  <span
                    class="pivot-item"
                    :class="{ active: vulnEngineMode === 'arl' }"
                    @click="setVulnEngineMode('arl')"
                  >ARL</span>
                </div>
              </div>
            </template>
            <div class="widget-body-wrapper">
              <a-skeleton v-if="initialLoading" active :paragraph="{ rows: 4 }" />
              <div v-show="!initialLoading" ref="vulnChartRef" class="echarts-widget-box"></div>
            </div>
          </a-card>
        </a-col>

        <!-- 模块 3: 实时侦察流水线（无框套框极简列表） -->
        <a-col :xs="24" :lg="8" class="widget-col">
          <a-card class="easm-card widget-card" :bordered="false">
            <template #title>
              <div class="card-header-flex">
                <div class="card-header-title">
                  <ThunderboltOutlined class="card-header-icon" />
                  <span>{{ pageText('pages.liveDiscoveryPipeline') }}</span>
                </div>
                <span class="widget-extra-link" @click="router.push({ path: '/taskList', query: { tab: 'task' } })">
                  {{ pageText('pages.tasks') }} <RightOutlined class="page-small-label" />
                </span>
              </div>
            </template>
            <div class="widget-body-wrapper">
              <a-skeleton v-if="initialLoading" active :paragraph="{ rows: 4 }" />
              <div v-else-if="widgetsData.active_tasks && widgetsData.active_tasks.length > 0" class="task-stream-container">
                <div
                  v-for="(task, idx) in widgetsData.active_tasks"
                  :key="idx"
                  class="task-list-row"
                  @click="router.push({ path: '/taskList', query: { tab: 'task' } })"
                >
                  <div class="task-card-top">
                    <div class="task-name-box">
                      <span class="task-type-badge" :class="task.type || 'scan'">
                        {{ task.type === 'ip' ? 'IP' : (task.type === 'domain' ? pageText('tasks.domains') : pageText('pages.scan')) }}
                      </span>
                      <span class="task-name" :title="task.name">{{ formatTaskTitle(task.name) }}</span>
                    </div>
                    <div class="task-status-pill" :class="task.status || 'done'">
                      <span v-if="task.status === 'running'" class="status-dot-sm is-running pulse-subtle"></span>
                      <SyncOutlined v-if="task.status === 'running'" spin class="status-icon" />
                      <ClockCircleOutlined v-else-if="task.status === 'waiting'" class="status-icon" />
                      <PauseCircleOutlined v-else-if="task.status === 'stop'" class="status-icon" />
                      <CloseCircleOutlined v-else-if="task.status === 'error'" class="status-icon" />
                      <CheckCircleOutlined v-else class="status-icon" />
                      <span class="status-text">{{ getTaskStatusLabel(task.status) }}</span>
                    </div>
                  </div>
                  <div class="task-card-bottom">
                    <span class="task-target" :title="task.target">
                      <span class="target-lbl">{{ pageText('assets.target') }}</span> <code>{{ task.target }}</code>
                    </span>
                    <span class="task-time-wrap">
                      <ClockCircleOutlined class="task-time-icon" />
                      {{ task.start_time ? task.start_time.substring(5, 16) : '-' }}
                    </span>
                  </div>
                </div>
              </div>
              <div v-else class="empty-widget-box">
                <a-empty :description="pageText('pages.noActiveScanningTasks')" :image="simpleImage">
                  <a-button type="primary" size="small" @click="router.push({ path: '/taskList', query: { tab: 'task' } })">{{ pageText('pages.newDiscoveryTask') }}</a-button>
                </a-empty>
              </div>
            </div>
          </a-card>
        </a-col>
      </a-row>
    </div>

    <!-- 系统动态详情弹窗 -->
    <a-modal
      v-model:open="isLogModalVisible"
      :title="pageText('pages.systemActivityDetails')"
      :footer="null"
      width="600px"
      wrapClassName="arl-theme-modal"
      rootClassName="arl-theme-modal"
    >
      <div v-if="currentLog" class="log-detail-content">
        <p><strong>{{ pageText('pages.level') }}</strong> <a-tag :color="getLogColor(currentLog.level)">{{ currentLog.level }}</a-tag></p>
        <p><strong>{{ pageText('pages.time') }}</strong> {{ currentLog.create_time }}</p>
        <p><strong>{{ pageText('pages.title') }}</strong> {{ currentLog.title || (currentLog.level === 'error' ? pageText('pages.systemError') : pageText('pages.notification')) }}</p>
        <div class="log-detail-section">
          <strong>{{ pageText('pages.details') }}</strong>
          <div class="log-message-box">
            {{ currentLog.message }}
          </div>
        </div>
      </div>
    </a-modal>
  </div>
</template>

<script setup>
import { useI18n } from 'vue-i18n';
defineOptions({
  name: 'Dashboard'
});

import { ref, computed, onMounted, onUnmounted, onActivated, onDeactivated, nextTick, watch } from 'vue';
import { useRouter } from 'vue-router';
import { assetMutationVersion } from '@/utils/useTabStateCache';
import { formatProxyEgressLabel, formatProxyLevelClass, formatProxyPulse } from '@/constants/proxyStatus';
import {
  DatabaseOutlined,
  SyncOutlined,
  AlertOutlined,
  GithubOutlined,
  LineChartOutlined,
  ClockCircleOutlined,
  TagsOutlined,
  PieChartOutlined,
  ThunderboltOutlined,
  RightOutlined,
  CheckCircleOutlined,
  PauseCircleOutlined,
  CloseCircleOutlined,
  DashboardOutlined,
  HddOutlined,
  DownOutlined,
  UpOutlined,
  GlobalOutlined,
  ReloadOutlined,
  PlusOutlined,
  SearchOutlined
} from '@ant-design/icons-vue';
import { Empty, message } from 'ant-design-vue';
import * as echarts from 'echarts/core';
import { LineChart, BarChart, PieChart } from 'echarts/charts';
import { TitleComponent, TooltipComponent, GridComponent, LegendComponent } from 'echarts/components';
import { CanvasRenderer } from 'echarts/renderers';

echarts.use([
  LineChart,
  BarChart,
  PieChart,
  TitleComponent,
  TooltipComponent,
  GridComponent,
  LegendComponent,
  CanvasRenderer
]);
import request from '@/utils/request';
import { formatTaskStatus } from '@/constants/taskStatus';

const { t: pageText, locale: pageLocale } = useI18n({ useScope: 'global' });

const simpleImage = Empty.PRESENTED_IMAGE_SIMPLE;
const router = useRouter();

// 首次加载骨架屏与刷新反馈状态
const initialLoading = ref(true);
const isManualRefreshing = ref(false);
const lastUpdatedTime = ref('');
const isDarkMode = ref(localStorage.getItem('darkMode') === 'true');

const stampUpdatedTime = () => {
  const now = new Date();
  const hh = String(now.getHours()).padStart(2, '0');
  const mm = String(now.getMinutes()).padStart(2, '0');
  const ss = String(now.getSeconds()).padStart(2, '0');
  lastUpdatedTime.value = `${hh}:${mm}:${ss}`;
};

// 趋势图控制器
const chartRef = ref(null);
let myChart = null;
let lastTrendData = null;
let resizeObserver = null;
const trendFilter = ref('all'); // 'all', 'assets', 'risks'

// 漏洞环形图控制器
const vulnChartRef = ref(null);
let myVulnChart = null;
let vulnResizeObserver = null;
const vulnEngineMode = ref('all'); // 'all', 'nuclei', 'arl'

// 日志动态筛选与弹窗
const logFilter = ref('all'); // 'all', 'warn', 'task'
const isLogModalVisible = ref(false);
const currentLog = ref(null);

const showLogDetail = (log) => {
  currentLog.value = log;
  isLogModalVisible.value = true;
};

// 响应式业务状态数据
const stats = ref({
  total_assets: 0,
  today_tasks: 0,
  today_new_assets: 0,
  vuln: { arl_total: 0, nuclei_critical: 0, nuclei_high: 0, nuclei_medium: 0, nuclei_low: 0 },
  github_monitors: 0
});

const sysInfo = ref({
  cpu_percent: 0,
  mem_percent: 0,
  mem_total_gb: 0,
  mem_used_gb: 0,
  mem_available_gb: 0,
  mem_alert: 'ok',
  swap_percent: 0,
  swap_total_gb: 0,
  disk_percent: 0,
  tasks: { running: 0, waiting: 0, task_waiting: 0, icp_waiting: 0, task_running: 0, task_running_old: 0, icp_running: 0 },
  github_today: { leaks: 0, intel: 0 },
  github_today_breakdown: { cves: 0, hackers: 0, general: 0 },
  github_totals: { cves: 0, tools: 0, hackers: 0 },
  proxy: { state: 'direct_ok', active_node_name: '', cooldown_remaining_sec: 0, enabled_node_count: 0, bound_node_count: 0 }
});

const proxyRibbonText = computed(() => formatProxyEgressLabel(sysInfo.value?.proxy));

const proxyRibbonClass = computed(() => formatProxyLevelClass(sysInfo.value?.proxy?.state));

const proxyRibbonPulse = computed(() => formatProxyPulse(sysInfo.value?.proxy?.state));

const handleRunningBadgeClick = () => {
  const icpRun = sysInfo.value?.tasks?.icp_running || 0;
  const taskRun = sysInfo.value?.tasks?.task_running || 0;
  if (icpRun > 0 && taskRun === 0) {
    router.push({ path: '/taskList', query: { tab: 'enterprise', status: 'running' } });
  } else {
    router.push({ path: '/taskList', query: { tab: 'task', status: 'running' } });
  }
};

const handleWaitingBadgeClick = () => {
  const icpWait = sysInfo.value?.tasks?.icp_waiting || 0;
  const taskWait = sysInfo.value?.tasks?.task_waiting || 0;
  if (icpWait > 0 && taskWait === 0) {
    router.push({ path: '/taskList', query: { tab: 'enterprise', status: 'waiting' } });
  } else {
    router.push({ path: '/taskList', query: { tab: 'task', status: 'waiting' } });
  }
};

const handleTaskRibbonClick = () => {
  const waiting = sysInfo.value?.tasks?.waiting || 0;
  const running = sysInfo.value?.tasks?.running || 0;
  if (waiting > 0 && running === 0) {
    handleWaitingBadgeClick();
  } else if (running > 0) {
    handleRunningBadgeClick();
  } else {
    router.push({ path: '/taskList', query: { tab: 'task' } });
  }
};

const widgetsData = ref({
  top_fingerprints: [],
  active_tasks: []
});

const logs = ref([]);

// 全库漏洞总数计算（多引擎累计，未去重）
const totalVulnCount = computed(() => {
  const v = stats.value.vuln || {};
  return (v.nuclei_critical || 0) + (v.nuclei_high || 0) + (v.nuclei_medium || 0) + (v.nuclei_low || 0) + (v.arl_total || 0);
});

// 高危/严重漏洞计数
const criticalVulnCount = computed(() => {
  const v = stats.value.vuln || {};
  return (v.nuclei_critical || 0) + (v.nuclei_high || 0);
});

// Row 1 漏洞卡 5 级细分摘要项（与 Row 4 环形图共享同一口径与下钻目标）
const vulnBreakdownItems = computed(() => {
  const v = stats.value.vuln || {};
  return [
    { key: 'critical', label: pageText('assets.critical'), count: v.nuclei_critical || 0, tooltip: pageText('pages.criticalVulnerabilitiesNuclei') },
    { key: 'high', label: pageText('assets.high'), count: v.nuclei_high || 0, tooltip: pageText('pages.highVulnerabilitiesNuclei') },
    { key: 'medium', label: pageText('assets.medium'), count: v.nuclei_medium || 0, tooltip: pageText('pages.mediumVulnerabilitiesNuclei') },
    { key: 'low', label: pageText('assets.low'), count: v.nuclei_low || 0, tooltip: pageText('pages.lowVulnerabilitiesNuclei') },
    { key: 'arl', label: 'ARL', count: v.arl_total || 0, tooltip: pageText('pages.arlBuiltInVulnerabilityChecks') },
  ];
});

const getVulnSegmentWidth = (count) => {
  if (!count || !totalVulnCount.value) return '0%';
  const pct = (count / totalVulnCount.value) * 100;
  return `${Math.max(pct, 2.5)}%`;
};

const handleVulnBreakdownClick = (key) => {
  if (key === 'arl') {
    router.push({ path: '/asset-search', query: { tab: 'vuln' } });
  } else {
    router.push({ path: '/asset-search', query: { tab: 'nuclei_result', vuln_severity: key } });
  }
};

// 格式化任务标题（去除冗余的一次性前缀，突出目标与实体）
const formatTaskTitle = (name) => {
  if (!name) return pageText('pages.unnamedTask');
  return name.replace(/^(一次性扫描|周期监控|定时任务)-/, '');
};

// 后端日志函数名映射为人类可读业务标签，避免内部 Python 符号直接暴露在控制台
const resolveLogSourceTag = (rawTitle) => {
  const normalized = String(rawTitle || '').trim();
  if (!normalized) return pageText('pages.schedulingNotification');
  const lower = normalized.toLowerCase();
  if (lower === 'run_forever' || lower.includes('heartbeat')) {
    return pageText('pages.logTagSchedulerHeartbeat');
  }
  if (lower === 'run') {
    return pageText('pages.scheduledActivity');
  }
  if (lower.includes('threat') || lower.includes('github') || lower.includes('cve')) {
    return pageText('pages.logTagThreatMonitor');
  }
  if (lower.includes('task') || lower.includes('worker') || lower.includes('signal')) {
    return pageText('pages.logTagTaskExecution');
  }
  // 兜底收敛其余内部下划线函数名
  if (/^_?[a-z0-9]+(?:_[a-z0-9]+)+$/i.test(normalized)) {
    return pageText('pages.schedulingNotification');
  }
  return normalized;
};

// 智能结构化日志元数据解析
const getLogMeta = (item) => {
  const msg = item?.message || '';
  const title = item?.title || '';
  const level = item?.level || 'info';

  if (msg.includes('New CVE found:')) {
    const rawCve = msg.replace('New CVE found:', '').trim();
    const cveMatch = rawCve.match(/^(CVE-\d{4}-\d+)(?:\s*(.*))?$/i);
    const cveId = cveMatch ? cveMatch[1].toUpperCase() : rawCve.split(/\s+/)[0];
    const cveExtra = cveMatch && cveMatch[2] ? cveMatch[2].replace(/^\(|\)$/g, '').trim() : '';
    const baseDesc = pageText('pages.assetDiscoveryFoundAPotentialDisclosureThreatAndSaved');
    return {
      type: 'cve',
      tag: pageText('pages.cveDiscovered'),
      mainText: cveId,
      desc: cveExtra ? `${cveExtra} · ${baseDesc}` : baseDesc,
      isCve: true
    };
  }
  if (msg.includes('Starting Github CVE Monitor Task')) {
    return {
      type: 'monitor',
      tag: pageText('pages.githubMonitoring'),
      mainText: pageText('pages.startCveMonitoringTask'),
      desc: pageText('pages.searchForCvesAndOpenSourceThreatIntelligence'),
      isCve: false
    };
  }
  if (level === 'error') {
    return {
      type: 'error',
      tag: pageText('pages.systemError'),
      mainText: resolveLogSourceTag(title) || pageText('pages.errorAlert'),
      isCve: false
    };
  }
  if (level === 'warning') {
    return {
      type: 'warning',
      tag: pageText('pages.riskWarning'),
      mainText: resolveLogSourceTag(title) || pageText('pages.alert'),
      isCve: false
    };
  }
  return {
    type: 'info',
    tag: resolveLogSourceTag(title),
    mainText: msg,
    isCve: false
  };
};

const formatTime = (timeStr) => {
  if (!timeStr) return '';
  if (timeStr.length >= 19) {
    return timeStr.substring(5, 19);
  }
  return timeStr;
};

// 动态获取日志等级颜色
const getLogColor = (level) => {
  const map = {
    'info': 'blue',
    'success': 'success',
    'warning': 'warning',
    'error': 'error'
  };
  return map[level] || 'default';
};

// 任务状态文案映射（唯一事实源见 @/constants/taskStatus）
const getTaskStatusLabel = (status) => {
  return status ? formatTaskStatus(status) : pageText('tasks.unknown');
};

// 指纹分类识别器
const getFingerCategory = (name) => {
  const n = (name || '').toLowerCase();
  if (n.includes('cdn') || n.includes('cloudflare') || n.includes('akamai') || n.includes('bytedance-cdn')) return 'CDN';
  if (n.includes('nginx') || n.includes('apache') || n.includes('iis') || n.includes('tengine') || n.includes('openresty')) return 'Server';
  if (n.includes('vue') || n.includes('react') || n.includes('jquery') || n.includes('bootstrap')) return 'Front';
  if (n.includes('spring') || n.includes('django') || n.includes('laravel') || n.includes('express') || n.includes('flask')) return 'Frame';
  if (n.includes('tomcat') || n.includes('jboss') || n.includes('weblogic') || n.includes('sunlogin')) return 'App';
  return 'Web';
};

// 分类标识继续用于样式选择，显示名称单独响应语言切换。
const fingerCategoryKeys = {
  CDN: 'pages.fingerCategoryCdn', Server: 'pages.fingerCategoryServer',
  Front: 'pages.fingerCategoryFrontend', Frame: 'pages.fingerCategoryFramework',
  App: 'pages.fingerCategoryApplication', Web: 'pages.fingerCategoryWeb'
};
const formatFingerCategory = (category) => pageText(fingerCategoryKeys[category] || fingerCategoryKeys.Web);

// 指纹占比进度条宽度 (相对于 TOP1)
const maxFingerCount = computed(() => {
  if (!widgetsData.value.top_fingerprints || widgetsData.value.top_fingerprints.length === 0) return 1;
  return Math.max(...widgetsData.value.top_fingerprints.map(x => x.count || 0), 1);
});

const getFingerPercent = (cnt) => {
  if (!cnt) return 0;
  return Math.min(Math.round((cnt / maxFingerCount.value) * 100), 100);
};

// 指纹相对全库站点的绝对占比（与左侧“以 TOP1 为基准”的条形长度口径不同）
const getFingerRatio = (cnt) => {
  if (!cnt || !stats.value.total_assets) return '0%';
  const ratio = (cnt / stats.value.total_assets) * 100;
  return ratio < 0.1 ? '<0.1%' : ratio.toFixed(1) + '%';
};

// 日志智能聚类与去噪处理 (收敛 [run_forever] start scheduler server 等心跳刷屏)
const filteredGroupedLogs = computed(() => {
  const raw = logs.value || [];
  let filtered = raw;

  if (logFilter.value === 'warn') {
    filtered = raw.filter(x => x.level === 'error' || x.level === 'warning');
  } else if (logFilter.value === 'task') {
    filtered = raw.filter(x => !((x.message || '').includes('start scheduler server') || (x.title || '').includes('run_forever')));
  }

  const result = [];
  let heartbeatBuffer = [];

  const flushHeartbeats = () => {
    if (heartbeatBuffer.length === 0) return;
    if (heartbeatBuffer.length === 1) {
      result.push(heartbeatBuffer[0]);
    } else {
      result.push({
        isHeartbeatGroup: true,
        count: heartbeatBuffer.length,
        items: [...heartbeatBuffer],
        expanded: false
      });
    }
    heartbeatBuffer = [];
  };

  for (const log of filtered) {
    const isHeartbeat = (log.message || '').includes('start scheduler server') || (log.title || '') === 'run_forever';
    if (isHeartbeat) {
      heartbeatBuffer.push(log);
    } else {
      flushHeartbeats();
      result.push(log);
    }
  }
  flushHeartbeats();

  return result;
});

// 颜色工具
const colorToRgba = (color, opacity = 1) => {
  if (!color) return `rgba(15, 108, 189, ${opacity})`;
  const c = color.trim();
  if (c.startsWith('#')) {
    let hex = c.slice(1);
    if (hex.length === 3 || hex.length === 4) {
      hex = hex.slice(0, 3).split('').map(char => char + char).join('');
    } else if (hex.length >= 6) {
      hex = hex.slice(0, 6);
    }
    const r = parseInt(hex.substring(0, 2), 16) || 0;
    const g = parseInt(hex.substring(2, 4), 16) || 0;
    const b = parseInt(hex.substring(4, 6), 16) || 0;
    return `rgba(${r}, ${g}, ${b}, ${opacity})`;
  }
  if (c.startsWith('rgb(')) {
    return c.replace('rgb(', 'rgba(').replace(')', `, ${opacity})`);
  }
  if (c.startsWith('rgba(')) {
    return c.replace(/rgba\(([^,]+),([^,]+),([^,]+),[^)]+\)/, `rgba($1,$2,$3, ${opacity})`);
  }
  return c;
};

const handleDarkModeChange = (e) => {
  isDarkMode.value = typeof e?.detail === 'boolean' ? e.detail : (localStorage.getItem('darkMode') === 'true');
  nextTick(() => {
    renderTrendChart();
    renderVulnChart();
  });
};

const handleThemeChange = (e) => {
  const newColor = typeof e?.detail === 'string' ? e.detail : undefined;
  nextTick(() => {
    renderTrendChart(newColor);
    renderVulnChart();
  });
};

// 切换趋势图过滤维度
const setTrendFilter = (filterType) => {
  trendFilter.value = filterType;
  renderTrendChart();
};

// 切换漏洞引擎环形图
const setVulnEngineMode = (mode) => {
  vulnEngineMode.value = mode;
  renderVulnChart();
};

watch(pageLocale, () => {
  renderTrendChart();
  renderVulnChart();
  myChart?.resize();
  myVulnChart?.resize();
}, { flush: 'post' });

const fetchStats = async () => {
  try {
    const res = await request.get('/api/dashboard/stats');
    if (res.code === 200) {
      stats.value = res.data;
      renderVulnChart();
      return true;
    }
  } catch (error) {
    console.error('Failed to fetch stats:', error);
  }
  return false;
};

const fetchSysInfo = async () => {
  try {
    const res = await request.get('/api/dashboard/sysinfo');
    if (res.code === 200) {
      sysInfo.value = { ...sysInfo.value, ...res.data };
      return true;
    }
  } catch (error) {
    console.error('Failed to fetch sysinfo:', error);
  }
  return false;
};

const fetchWidgetsData = async () => {
  try {
    const res = await request.get('/api/dashboard/widgets');
    if (res.code === 200) {
      widgetsData.value = res.data || { top_fingerprints: [], active_tasks: [] };
      return true;
    }
  } catch (error) {
    console.error('Failed to fetch widgets data:', error);
  }
  return false;
};

const fetchLogs = async () => {
  try {
    const res = await request.get('/api/dashboard/logs');
    if (res.code === 200) {
      logs.value = res.data.logs || [];
      return true;
    }
  } catch (error) {
    console.error('Failed to fetch logs:', error);
  }
  return false;
};

// 渲染趋势图（Fluent UI 2 明朗数据色板 + 浅/暗双模式自适应 + 防撞色）
const renderTrendChart = (customColor) => {
  if (!chartRef.value) return;
  if (!myChart) {
    myChart = echarts.getInstanceByDom(chartRef.value) || echarts.init(chartRef.value);
  }
  if (!myChart || !lastTrendData) return;

  const days = lastTrendData.days || [];
  const assets = lastTrendData.assets || [];
  const vulns = lastTrendData.vulns || [];
  const leaks = lastTrendData.leaks || [];
  const cves = lastTrendData.cves || [];

  const rawThemeColor = (
    customColor ||
    getComputedStyle(document.documentElement).getPropertyValue('--arl-theme-color').trim() ||
    '#0F6CBD'
  );
  const isDark = isDarkMode.value;
  const normalizedTheme = rawThemeColor.trim().toLowerCase();

  // Fluent 2 Dark 模式下将主色提亮为清澈高可读色
  const darkPrimaryMap = {
    '#0f6cbd': '#479EF5',
    '#038387': '#4FD1D5',
    '#107c10': '#54B054',
    '#ca5010': '#F08A5D',
    '#5b5fc7': '#8B8FF5',
  };
  const assetLineColor = isDark ? (darkPrimaryMap[normalizedTheme] || rawThemeColor) : rawThemeColor;

  // 若用户选择琥珀橙主题，代码泄露线切为微软蓝规避同色相冲突
  const isAmberTheme = normalizedTheme === '#ca5010';
  const leakLineColor = isAmberTheme
    ? (isDark ? '#479EF5' : '#0078D4')
    : (isDark ? '#F2C94C' : '#D89000');

  // 若用户选择海青主题，CVE 情报线切为鸢尾蓝规避撞色
  const isTealTheme = normalizedTheme === '#038387';
  const cveLineColor = isTealTheme
    ? (isDark ? '#8B8FF5' : '#5B5FC7')
    : (isDark ? '#4FD1D5' : '#038387');

  const vulnBarColor = isDark ? 'rgba(241, 112, 123, 0.85)' : 'rgba(209, 52, 56, 0.82)';

  const seriesList = [];
  const legends = [];

  // 1. 新增站点系列
  if (trendFilter.value === 'all' || trendFilter.value === 'assets') {
    legends.push(pageText('pages.newWebsites'));
    seriesList.push({
      name: pageText('pages.newWebsites'),
      type: 'line',
      smooth: 0.28,
      showSymbol: false,
      symbol: 'circle',
      symbolSize: 6,
      data: assets,
      itemStyle: { color: assetLineColor, borderColor: isDark ? '#292929' : '#FFFFFF', borderWidth: 1.5 },
      lineStyle: { width: 2.5, color: assetLineColor },
      areaStyle: {
        color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
          { offset: 0, color: colorToRgba(assetLineColor, isDark ? 0.22 : 0.16) },
          { offset: 1, color: colorToRgba(assetLineColor, 0.01) }
        ])
      }
    });
  }

  // 2. 风险与情报系列
  if (trendFilter.value === 'all' || trendFilter.value === 'risks') {
    legends.push(pageText('pages.vulnerabilitiesDetected'));
    seriesList.push({
      name: pageText('pages.vulnerabilitiesDetected'),
      type: 'bar',
      yAxisIndex: 1,
      barMaxWidth: 16,
      itemStyle: {
        color: vulnBarColor,
        borderRadius: [3, 3, 0, 0]
      },
      data: vulns
    });

    legends.push(pageText('pages.codeLeaks'));
    seriesList.push({
      name: pageText('pages.codeLeaks'),
      type: 'line',
      yAxisIndex: 1,
      smooth: 0.28,
      showSymbol: false,
      symbol: 'circle',
      symbolSize: 5,
      data: leaks,
      itemStyle: { color: leakLineColor },
      lineStyle: { width: 2, type: 'dashed', color: leakLineColor }
    });

    legends.push(pageText('pages.cveIntelligence'));
    seriesList.push({
      name: pageText('pages.cveIntelligence'),
      type: 'line',
      yAxisIndex: 1,
      smooth: 0.28,
      showSymbol: false,
      symbol: 'circle',
      symbolSize: 5,
      data: cves,
      itemStyle: { color: cveLineColor },
      lineStyle: { width: 2, color: cveLineColor }
    });
  }

  const axisTextColor = isDark ? '#ADADAD' : '#616161';
  const gridLineColor = isDark ? '#363636' : '#EDEBE9';

  const option = {
    tooltip: {
      trigger: 'axis',
      axisPointer: {
        type: 'line',
        lineStyle: { color: isDark ? 'rgba(255, 255, 255, 0.22)' : 'rgba(15, 108, 189, 0.28)', width: 1, type: 'dashed' }
      },
      backgroundColor: isDark ? '#333333' : '#FFFFFF',
      borderColor: isDark ? '#454545' : '#E6E6E6',
      borderWidth: 1,
      textStyle: {
        color: isDark ? '#F5F5F5' : '#242424',
        fontSize: 12,
        fontFamily: '-apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif'
      },
      extraCssText: 'border-radius: 6px; box-shadow: 0 4px 16px rgba(0, 0, 0, 0.14);',
      padding: [10, 14]
    },
    legend: {
      data: legends,
      top: 2,
      left: 4,
      icon: 'roundRect',
      textStyle: {
        color: isDark ? '#D6D6D6' : '#424242',
        fontWeight: 500,
        fontSize: 12
      },
      itemGap: 18,
      itemWidth: 12,
      itemHeight: 8
    },
    grid: {
      left: 10,
      right: 12,
      bottom: 8,
      top: 50,
      containLabel: true
    },
    xAxis: [
      {
        type: 'category',
        data: days,
        axisLine: { show: true, lineStyle: { color: gridLineColor } },
        axisTick: { show: false },
        axisLabel: {
          color: axisTextColor,
          margin: 12,
          fontSize: 11,
          fontFamily: 'ui-monospace, SFMono-Regular, Menlo, monospace'
        }
      }
    ],
    yAxis: [
      {
        type: 'value',
        name: pageText('pages.websiteCount'),
        nameGap: 14,
        nameTextStyle: { color: axisTextColor, padding: [0, 0, 0, 12], fontSize: 11 },
        axisLabel: { color: axisTextColor, fontSize: 11, fontFamily: 'ui-monospace, monospace' },
        minInterval: 1,
        splitLine: {
          show: true,
          lineStyle: { color: gridLineColor, type: 'dashed' }
        },
        axisLine: { show: false },
        axisTick: { show: false }
      },
      {
        type: 'value',
        name: pageText('pages.risksEvents'),
        nameGap: 14,
        nameTextStyle: { color: axisTextColor, padding: [0, 12, 0, 0], fontSize: 11 },
        axisLabel: { color: axisTextColor, fontSize: 11, fontFamily: 'ui-monospace, monospace' },
        minInterval: 1,
        splitLine: { show: false },
        axisLine: { show: false },
        axisTick: { show: false }
      }
    ],
    series: seriesList
  };

  myChart.setOption(option, true);
};

// 渲染漏洞环形图（与 Row 1 漏洞卡共享 Microsoft Fluent 2 明朗 5 级色阶）
const renderVulnChart = () => {
  if (!vulnChartRef.value) return;
  if (!myVulnChart) {
    myVulnChart = echarts.getInstanceByDom(vulnChartRef.value) || echarts.init(vulnChartRef.value);
  }
  if (!myVulnChart) return;

  const v = stats.value.vuln || {};
  const isDark = isDarkMode.value;
  const palette = isDark
    ? { critical: '#F1707B', high: '#F08A5D', medium: '#F2C94C', low: '#479EF5', arl: '#4FD1D5' }
    : { critical: '#C50F1F', high: '#DA3B01', medium: '#D89000', low: '#0078D4', arl: '#038387' };

  let dataList = [];

  if (vulnEngineMode.value === 'nuclei') {
    dataList = [
      { value: v.nuclei_critical || 0, name: pageText('assets.critical'), itemStyle: { color: palette.critical }, tabKey: 'critical' },
      { value: v.nuclei_high || 0, name: pageText('assets.high'), itemStyle: { color: palette.high }, tabKey: 'high' },
      { value: v.nuclei_medium || 0, name: pageText('assets.medium'), itemStyle: { color: palette.medium }, tabKey: 'medium' },
      { value: v.nuclei_low || 0, name: pageText('assets.low'), itemStyle: { color: palette.low }, tabKey: 'low' }
    ];
  } else if (vulnEngineMode.value === 'arl') {
    dataList = [
      { value: v.arl_total || 0, name: pageText('pages.arlBuiltIn'), itemStyle: { color: palette.arl }, tabKey: 'arl' }
    ];
  } else {
    dataList = [
      { value: v.nuclei_critical || 0, name: pageText('assets.critical'), itemStyle: { color: palette.critical }, tabKey: 'critical' },
      { value: v.nuclei_high || 0, name: pageText('assets.high'), itemStyle: { color: palette.high }, tabKey: 'high' },
      { value: v.nuclei_medium || 0, name: pageText('assets.medium'), itemStyle: { color: palette.medium }, tabKey: 'medium' },
      { value: v.nuclei_low || 0, name: pageText('assets.low'), itemStyle: { color: palette.low }, tabKey: 'low' },
      { value: v.arl_total || 0, name: pageText('pages.arlBuiltIn'), itemStyle: { color: palette.arl }, tabKey: 'arl' }
    ];
  }

  const totalFilteredVulns = dataList.reduce((acc, cur) => acc + cur.value, 0);

  const option = {
    tooltip: {
      trigger: 'item',
      backgroundColor: isDark ? '#333333' : '#FFFFFF',
      borderColor: isDark ? '#454545' : '#E6E6E6',
      borderWidth: 1,
      textStyle: { color: isDark ? '#F5F5F5' : '#242424', fontSize: 12 },
      extraCssText: 'border-radius: 6px; box-shadow: 0 4px 14px rgba(0, 0, 0, 0.14);',
      formatter: value => pageText('pages.chartFindingCount', { name: value.name, count: value.value, percent: value.percent })
    },
    legend: {
      orient: 'vertical',
      right: '4%',
      top: 'center',
      icon: 'circle',
      itemWidth: 9,
      itemHeight: 9,
      itemGap: 12,
      textStyle: {
        color: isDark ? '#D6D6D6' : '#424242',
        fontSize: 12
      },
      formatter: (name) => {
        const item = dataList.find(d => d.name === name);
        const val = item ? item.value : 0;
        const pct = totalFilteredVulns > 0 ? ((val / totalFilteredVulns) * 100).toFixed(0) : 0;
        return `${name}  ${val} (${pct}%)`;
      }
    },
    series: [
      {
        name: pageText('pages.vulnerabilitySeverity'),
        type: 'pie',
        radius: ['58%', '78%'],
        center: ['32%', '50%'],
        avoidLabelOverlap: false,
        itemStyle: {
          borderRadius: 4,
          borderColor: isDark ? '#292929' : '#FFFFFF',
          borderWidth: 2
        },
        label: {
          show: true,
          position: 'center',
          formatter: () => `{total|${totalFilteredVulns}}\n{label|${vulnEngineMode.value === 'nuclei' ? pageText('pages.nucleiFindings') : (vulnEngineMode.value === 'arl' ? pageText('pages.arlBuiltInLabel2') : pageText('pages.allFindings'))}}`,
          rich: {
            total: {
              fontSize: 26,
              fontWeight: 600,
              color: isDark ? '#F5F5F5' : '#242424',
              lineHeight: 30,
              fontFamily: 'ui-monospace, SFMono-Regular, Menlo, monospace'
            },
            label: {
              fontSize: 11,
              color: isDark ? '#ADADAD' : '#616161',
              padding: [4, 0, 0, 0]
            }
          }
        },
        labelLine: { show: false },
        data: dataList
      }
    ]
  };

  myVulnChart.setOption(option, true);

  const navigateByVulnChartName = (name) => {
    const item = dataList.find(d => d.name === name);
    if (!item) return;
    if (item.tabKey === 'arl') {
      router.push({ path: '/asset-search', query: { tab: 'vuln' } });
    } else {
      router.push({ path: '/asset-search', query: { tab: 'nuclei_result', vuln_severity: item.tabKey } });
    }
  };

  // 绑定扇区点击跳转
  myVulnChart.off('click');
  myVulnChart.on('click', (params) => {
    navigateByVulnChartName(params?.name);
  });

  // 绑定右侧图例点击跳转（保持扇区选中态，不隐藏切片）
  myVulnChart.off('legendselectchanged');
  myVulnChart.on('legendselectchanged', (params) => {
    if (params?.selected && params.selected[params.name] === false) {
      myVulnChart.dispatchAction?.({ type: 'legendSelect', name: params.name });
      navigateByVulnChartName(params.name);
    }
  });
};

const fetchTrendAndRender = async () => {
  try {
    const res = await request.get('/api/dashboard/trend');
    if (res.code === 200) {
      lastTrendData = res.data;
      await nextTick();
      renderTrendChart();
      return true;
    }
  } catch (error) {
    console.error('Failed to fetch trend:', error);
  }
  return false;
};

const initResizeObserver = () => {
  if (typeof ResizeObserver !== 'undefined' && chartRef.value) {
    if (resizeObserver) resizeObserver.disconnect();
    resizeObserver = new ResizeObserver(() => {
      if (myChart && chartRef.value && chartRef.value.clientWidth > 0 && chartRef.value.clientHeight > 0) {
        myChart.resize();
      }
    });
    resizeObserver.observe(chartRef.value);
  }

  if (typeof ResizeObserver !== 'undefined' && vulnChartRef.value) {
    if (vulnResizeObserver) vulnResizeObserver.disconnect();
    vulnResizeObserver = new ResizeObserver(() => {
      if (myVulnChart && vulnChartRef.value && vulnChartRef.value.clientWidth > 0 && vulnChartRef.value.clientHeight > 0) {
        myVulnChart.resize();
      }
    });
    vulnResizeObserver.observe(vulnChartRef.value);
  }
};

const fetchAllData = async (isInitial = false) => {
  if (isInitial) {
    initialLoading.value = true;
  }
  try {
    const results = await Promise.allSettled([
      fetchStats(),
      fetchLogs(),
      fetchTrendAndRender(),
      fetchSysInfo(),
      fetchWidgetsData()
    ]);
    const complete = results.every(r => r.status === 'fulfilled' && r.value === true);
    if (complete) stampUpdatedTime();
    return complete;
  } finally {
    if (isInitial) {
      initialLoading.value = false;
      await nextTick();
      if (chartRef.value) {
        if (!myChart) myChart = echarts.getInstanceByDom(chartRef.value) || echarts.init(chartRef.value);
        if (lastTrendData) renderTrendChart();
      }
      if (vulnChartRef.value) {
        if (!myVulnChart) myVulnChart = echarts.getInstanceByDom(vulnChartRef.value) || echarts.init(vulnChartRef.value);
        renderVulnChart();
      }
      initResizeObserver();
      if (myChart && chartRef.value?.clientWidth > 0) myChart.resize();
      if (myVulnChart && vulnChartRef.value?.clientWidth > 0) myVulnChart.resize();
    }
  }
};

const handleManualRefresh = async () => {
  if (isManualRefreshing.value) return;
  isManualRefreshing.value = true;
  try {
    if (!await fetchAllData(false)) message.warning(pageText('tasks.refreshFailed'));
  } finally {
    isManualRefreshing.value = false;
  }
};

let sysInfoTimer = null;
let isFirstMounted = true;
let lastObservedMutationVersion = assetMutationVersion.value;
const isPageActive = ref(false);

const startPolling = () => {
  stopPolling();
  sysInfoTimer = setInterval(async () => {
    if (isPageActive.value && document.visibilityState === 'visible') {
      await Promise.allSettled([fetchSysInfo(), fetchWidgetsData()]);
    }
  }, 5000);
};

const stopPolling = () => {
  if (sysInfoTimer) {
    clearInterval(sysInfoTimer);
    sysInfoTimer = null;
  }
};

const handleVisibilityChange = () => {
  if (isPageActive.value && document.visibilityState === 'visible') {
    Promise.allSettled([fetchSysInfo(), fetchWidgetsData()]);
    startPolling();
  } else {
    stopPolling();
  }
};

const handleResize = () => {
  if (myChart && chartRef.value?.clientWidth > 0) myChart.resize();
  if (myVulnChart && vulnChartRef.value?.clientWidth > 0) myVulnChart.resize();
};

onMounted(async () => {
  isDarkMode.value = localStorage.getItem('darkMode') === 'true' || document.body.classList.contains('dark-mode');
  window.addEventListener('theme-changed', handleThemeChange);
  window.addEventListener('dark-mode-changed', handleDarkModeChange);
  window.addEventListener('resize', handleResize);
  document.addEventListener('visibilitychange', handleVisibilityChange);

  isPageActive.value = true;
  await fetchAllData(true);
  startPolling();
  isFirstMounted = false;
});

onActivated(() => {
  isPageActive.value = true;
  isDarkMode.value = localStorage.getItem('darkMode') === 'true' || document.body.classList.contains('dark-mode');
  const mutated = assetMutationVersion.value !== lastObservedMutationVersion;
  if (mutated) {
    lastObservedMutationVersion = assetMutationVersion.value;
  }
  if (!isFirstMounted || mutated) {
    fetchAllData(false);
    startPolling();
  }
  nextTick(() => {
    if (chartRef.value) {
      if (!myChart) myChart = echarts.getInstanceByDom(chartRef.value) || echarts.init(chartRef.value);
      if (lastTrendData) renderTrendChart();
    }
    if (vulnChartRef.value) {
      if (!myVulnChart) myVulnChart = echarts.getInstanceByDom(vulnChartRef.value) || echarts.init(vulnChartRef.value);
      renderVulnChart();
    }
    initResizeObserver();
    if (myChart && chartRef.value?.clientWidth > 0) myChart.resize();
    if (myVulnChart && vulnChartRef.value?.clientWidth > 0) myVulnChart.resize();
  });
});

onDeactivated(() => {
  isPageActive.value = false;
  stopPolling();
  if (resizeObserver) {
    resizeObserver.disconnect();
    resizeObserver = null;
  }
  if (vulnResizeObserver) {
    vulnResizeObserver.disconnect();
    vulnResizeObserver = null;
  }
});

onUnmounted(() => {
  isPageActive.value = false;
  stopPolling();
  window.removeEventListener('theme-changed', handleThemeChange);
  window.removeEventListener('dark-mode-changed', handleDarkModeChange);
  window.removeEventListener('resize', handleResize);
  document.removeEventListener('visibilitychange', handleVisibilityChange);

  if (resizeObserver) {
    resizeObserver.disconnect();
    resizeObserver = null;
  }
  if (vulnResizeObserver) {
    vulnResizeObserver.disconnect();
    vulnResizeObserver = null;
  }

  if (myChart) {
    myChart.dispose();
    myChart = null;
  }
  if (myVulnChart) {
    myVulnChart.dispose();
    myVulnChart = null;
  }
});
</script>

<style scoped>
/* ========================================================
   Microsoft Defender EASM / Fluent UI 2 语义色板 Token
   明朗清澈、纯白柔影、极简去框套框
   ======================================================== */
.dashboard-container {
  --easm-brand: var(--arl-theme-color);
  --easm-brand-soft: color-mix(in srgb, var(--arl-theme-color) 10%, #FFFFFF);
  --easm-critical: #C50F1F;
  --easm-critical-bg: #FDF3F4;
  --easm-high: #DA3B01;
  --easm-medium: #D89000;
  --easm-medium-text: #8A5300;
  --easm-medium-bg: #FFF9E6;
  --easm-low: #0078D4;
  --easm-low-bg: #EFF6FC;
  --easm-arl: #038387;
  --easm-ok: #107C10;
  --easm-ok-bg: #DFF6DD;
  --easm-neutral-pill-bg: #F3F2F1;
  --easm-track: #EDEBE9;
  --easm-divider: #F0F0F0;
  --easm-card-border: rgba(0, 0, 0, 0.05);
  --easm-card-shadow: 0 1.6px 3.6px 0 rgba(0, 0, 0, 0.06), 0 0.3px 0.9px 0 rgba(0, 0, 0, 0.04);
  --easm-card-shadow-hover: 0 3.2px 7.2px 0 rgba(0, 0, 0, 0.09), 0 0.6px 1.8px 0 rgba(0, 0, 0, 0.05);

  display: flex;
  flex-direction: column;
  box-sizing: border-box;
  padding: 12px 20px 20px;
  background: var(--arl-bg-layout);
  gap: 12px;
  min-height: 100%;
}

.dashboard-container.is-dark-mode {
  --easm-brand: var(--arl-theme-text, #479EF5);
  --easm-brand-soft: color-mix(in srgb, var(--arl-theme-color) 22%, #292929);
  --easm-critical: #F1707B;
  --easm-critical-bg: rgba(241, 112, 123, 0.16);
  --easm-high: #F08A5D;
  --easm-medium: #F2C94C;
  --easm-medium-text: #F2C94C;
  --easm-medium-bg: rgba(242, 201, 76, 0.16);
  --easm-low: #479EF5;
  --easm-low-bg: rgba(71, 158, 245, 0.16);
  --easm-arl: #4FD1D5;
  --easm-ok: #54B054;
  --easm-ok-bg: rgba(84, 176, 84, 0.16);
  --easm-neutral-pill-bg: #363636;
  --easm-track: #3D3D3D;
  --easm-divider: #363636;
  --easm-card-border: #383838;
  --easm-card-shadow: 0 2px 6px 0 rgba(0, 0, 0, 0.28);
  --easm-card-shadow-hover: 0 4px 12px 0 rgba(0, 0, 0, 0.38);
}

.dashboard-section {
  width: 100%;
}

/* ========================================================
   顶部 Microsoft Defender Command Bar
   ======================================================== */
.dashboard-meta-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px 16px;
  padding: 2px 2px 4px;
}

.meta-bar-left {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}

.meta-subtitle {
  font-size: 14px;
  font-weight: 600;
  color: var(--arl-text-color);
  letter-spacing: -0.1px;
}

.meta-status-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  font-weight: 500;
  padding: 2px 10px;
  border-radius: 12px;
  background: var(--easm-neutral-pill-bg);
  color: var(--arl-text-secondary);
}

.meta-status-pill.is-active {
  background: var(--easm-brand-soft);
  color: var(--easm-brand);
}

.meta-status-pill.is-queued {
  background: var(--easm-medium-bg);
  color: var(--easm-medium-text);
}

.meta-status-pill.is-healthy {
  background: var(--easm-ok-bg);
  color: var(--easm-ok);
}

.meta-command-bar {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-wrap: wrap;
}

.fluent-cmd-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 30px;
  padding: 0 10px;
  border: none;
  border-radius: 6px;
  background: transparent;
  color: var(--arl-text-color);
  font-size: 13px;
  font-weight: 500;
  font-family: inherit;
  cursor: pointer;
  transition: background-color 0.16s ease, color 0.16s ease;
}

.fluent-cmd-btn:hover:not(:disabled) {
  background: var(--arl-bg-hover);
}

.fluent-cmd-btn:disabled {
  opacity: 0.55;
  cursor: default;
}

.fluent-cmd-btn .cmd-icon {
  font-size: 14px;
  color: var(--easm-brand);
}

.cmd-divider {
  width: 1px;
  height: 16px;
  background: var(--arl-border-color);
  margin: 0 6px;
}

.meta-updated-time {
  font-size: 12px;
  color: var(--arl-text-secondary);
  font-family: var(--arl-font-mono);
  font-variant-numeric: tabular-nums;
}

/* 克制状态圆点 */
.status-dot-sm {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  display: inline-block;
  flex-shrink: 0;
  background: var(--arl-text-muted);
}

.status-dot-sm.is-running { background: var(--easm-brand); }
.status-dot-sm.is-ok,
.status-dot-sm.is-pulse-green { background: var(--easm-ok); }
.status-dot-sm.is-waiting,
.status-dot-sm.is-pulse-orange { background: var(--easm-medium); }
.status-dot-sm.is-danger,
.status-dot-sm.is-pulse-red { background: var(--easm-critical); }

.status-dot-sm.pulse-subtle {
  animation: subtle-breathe 2.4s ease-in-out infinite;
}

.inline-dot {
  margin-left: 6px;
  vertical-align: middle;
}

@keyframes subtle-breathe {
  0%, 100% { opacity: 1; }
  50% { opacity: 0.35; }
}

.stat-row,
.main-row,
.widget-row {
  margin-left: -8px !important;
  margin-right: -8px !important;
  margin-top: 0 !important;
  margin-bottom: 0 !important;
  align-items: stretch;
}

.main-col,
.widget-col {
  display: flex;
  flex-direction: column;
}

/* ========================================================
   Fluent UI 2 纯白柔影浮层卡基底
   ======================================================== */
.easm-card {
  border-radius: 8px;
  border: 1px solid var(--easm-card-border) !important;
  background: var(--arl-bg-container);
  box-shadow: var(--easm-card-shadow) !important;
  transition: box-shadow 0.2s ease, border-color 0.2s ease;
  overflow: hidden;
}

.posture-card {
  height: 100%;
}

.posture-card.clickable-card {
  cursor: pointer;
}

.posture-card:hover {
  box-shadow: var(--easm-card-shadow-hover) !important;
}

.posture-card :deep(.ant-card-body) {
  padding: 15px 18px 14px;
  height: 100%;
  box-sizing: border-box;
  display: flex;
  flex-direction: column;
}

.card-inner {
  display: flex;
  flex-direction: column;
  height: 100%;
  justify-content: space-between;
  gap: 8px;
}

.card-top-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.card-title-text {
  font-size: 13px;
  color: var(--arl-text-secondary);
  font-weight: 600;
}

/* 去除厚重灰色图标盒，采用清澈无框 Fluent 图标 */
.card-header-glyph {
  font-size: 17px;
  flex-shrink: 0;
  color: var(--easm-brand);
  opacity: 0.9;
}

.card-header-glyph.is-danger {
  color: var(--easm-critical);
}

.card-header-glyph.is-muted {
  color: var(--arl-text-secondary);
}

.card-metric-num {
  font-size: 34px;
  font-weight: 600;
  color: var(--arl-text-color);
  line-height: 1.15;
  letter-spacing: -0.6px;
  font-variant-numeric: tabular-nums;
  font-feature-settings: "tnum";
  margin: 2px 0 4px;
}

.card-metric-num.is-brand-link {
  color: var(--easm-brand);
}

.posture-card.clickable-card:hover .card-metric-num.is-brand-link {
  text-decoration: underline;
  text-decoration-thickness: 2px;
  text-underline-offset: 4px;
}

.card-footer-ribbon {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding-top: 8px;
  font-size: 12px;
}

.status-indicator {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.status-text {
  font-size: 12px;
  color: var(--arl-text-secondary);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.footer-link-hint {
  font-size: 12px;
  font-weight: 500;
  color: var(--easm-brand);
  cursor: pointer;
  flex-shrink: 0;
}

.footer-link-hint:hover {
  text-decoration: underline;
}

/* 双指标单元排版 */
.dual-metric-wrap {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin: 2px 0;
}

.metric-cell {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  padding: 4px 8px;
  margin: 0 -8px;
  border-radius: 6px;
  transition: background-color 0.16s ease;
}

.metric-cell.clickable-cell {
  cursor: pointer;
}

.metric-cell.clickable-cell:hover {
  background: var(--arl-bg-hover);
}

.cell-val {
  font-size: 28px;
  font-weight: 600;
  line-height: 1.2;
  color: var(--arl-text-color);
  font-variant-numeric: tabular-nums;
  font-feature-settings: "tnum";
}

.cell-val.is-brand {
  color: var(--easm-brand);
}

.cell-val.val-danger {
  color: var(--easm-critical);
}

.cell-lbl {
  font-size: 12px;
  color: var(--arl-text-secondary);
  margin-top: 3px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.metric-divider {
  width: 1px;
  height: 32px;
  background: var(--easm-divider);
  margin: 0 14px;
  flex-shrink: 0;
}

/* 卡片 3: 漏洞风险概览（8px Fluent 堆叠条 + 清爽微色点） */
.vuln-matrix-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.vuln-total-num {
  font-size: 28px;
  font-weight: 600;
  line-height: 1.15;
  color: var(--arl-text-color);
  font-variant-numeric: tabular-nums;
}

.vuln-total-unit {
  font-size: 11px;
  color: var(--arl-text-secondary);
  font-weight: 400;
  line-height: 1.35;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  margin-top: -2px;
}

.risk-status-badge {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 11px;
  font-weight: 600;
  padding: 2px 9px;
  border-radius: 12px;
  line-height: 16px;
  flex-shrink: 0;
  white-space: nowrap;
}

.risk-status-badge.is-alert {
  color: var(--easm-critical);
  background: var(--easm-critical-bg);
}

.risk-status-badge.is-healthy {
  color: var(--easm-ok);
  background: var(--easm-ok-bg);
}

.vuln-stack-bar {
  width: 100%;
  height: 8px;
  border-radius: 4px;
  background: var(--easm-track);
  overflow: hidden;
  display: flex;
  gap: 2px;
}

.vuln-stack-seg {
  height: 100%;
  border-radius: 2px;
  transition: width 0.3s ease;
}

.vuln-stack-seg.critical { background: var(--easm-critical); }
.vuln-stack-seg.high { background: var(--easm-high); }
.vuln-stack-seg.medium { background: var(--easm-medium); }
.vuln-stack-seg.low { background: var(--easm-low); }
.vuln-stack-seg.arl { background: var(--easm-arl); }

.vuln-stack-empty {
  width: 100%;
  height: 100%;
  background: var(--easm-track);
}

.vuln-breakdown-row {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 4px;
  padding-top: 2px;
}

.vuln-stat-item {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 2px;
  padding: 4px 2px;
  border-radius: 6px;
  cursor: pointer;
  transition: background-color 0.16s ease;
}

.vuln-stat-item:hover {
  background: var(--arl-bg-hover);
}

.vuln-stat-item.is-empty {
  opacity: 0.48;
}

.vuln-stat-item.is-empty:hover {
  opacity: 0.88;
}

.vuln-stat-top {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  max-width: 100%;
}

.vuln-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  flex-shrink: 0;
}

.vuln-dot.critical { background: var(--easm-critical); }
.vuln-dot.high { background: var(--easm-high); }
.vuln-dot.medium { background: var(--easm-medium); }
.vuln-dot.low { background: var(--easm-low); }
.vuln-dot.arl { background: var(--easm-arl); }

.vuln-stat-name {
  font-size: 11px;
  color: var(--arl-text-secondary);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.vuln-stat-cnt {
  font-size: 13px;
  font-weight: 600;
  color: var(--arl-text-color);
  font-family: var(--arl-font-mono);
  font-variant-numeric: tabular-nums;
  line-height: 1.2;
}

.intel-tooltip-box,
.tooltip-detail-box {
  font-size: 12px;
  line-height: 1.6;
}

.tooltip-title {
  font-weight: 600;
  color: #FFFFFF;
  margin-bottom: 2px;
}

.tooltip-sep {
  border-top: 1px dashed rgba(255, 255, 255, 0.25);
  margin: 6px 0;
}

/* ========================================================
   Row 2: 通透系统算力与调度健康状态条
   ======================================================== */
.health-ribbon-bar {
  background: var(--arl-bg-container);
  border: 1px solid var(--easm-card-border);
  border-radius: 8px;
  padding: 10px 18px;
  box-shadow: var(--easm-card-shadow);
  display: flex;
  align-items: center;
}

.ribbon-items-container {
  display: flex;
  align-items: center;
  justify-content: space-between;
  width: 100%;
  flex-wrap: wrap;
  gap: 12px 16px;
}

.ribbon-item {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
}

.ribbon-item.cursor-help {
  cursor: help;
}

.ribbon-item.cursor-pointer {
  cursor: pointer;
  padding: 4px 8px;
  margin: -4px -8px;
  border-radius: 6px;
  transition: background-color 0.16s ease;
}

.ribbon-item.cursor-pointer:hover {
  background: var(--arl-bg-hover);
}

.ribbon-icon {
  font-size: 14px;
  color: var(--easm-brand);
  opacity: 0.85;
}

.ribbon-name {
  color: var(--arl-text-secondary);
  font-weight: 500;
}

.ribbon-val {
  font-weight: 600;
  font-family: var(--arl-font-mono);
  font-variant-numeric: tabular-nums;
  color: var(--arl-text-color);
}

.ribbon-val.text-danger { color: var(--easm-critical) !important; }
.ribbon-val.text-warning { color: var(--easm-medium-text) !important; }

.ribbon-subval {
  font-size: 11px;
  color: var(--arl-text-muted);
  font-family: var(--arl-font-mono);
}

.ribbon-progress-track {
  width: 64px;
  height: 6px;
  background: var(--easm-track);
  border-radius: 3px;
  overflow: hidden;
}

.ribbon-progress-bar {
  height: 100%;
  border-radius: 3px;
  background: var(--easm-brand);
  transition: width 0.3s ease, background-color 0.2s ease;
}

.ribbon-progress-bar.is-warning {
  background: var(--easm-medium);
}

.ribbon-progress-bar.is-danger {
  background: var(--easm-critical);
}

.ribbon-alert-pill {
  font-size: 11px;
  font-weight: 600;
  padding: 1px 7px;
  border-radius: 10px;
  line-height: 16px;
}

.ribbon-alert-pill.is-danger {
  color: var(--easm-critical);
  background: var(--easm-critical-bg);
}

.ribbon-alert-pill.is-warning {
  color: var(--easm-medium-text);
  background: var(--easm-medium-bg);
}

.ribbon-divider {
  width: 1px;
  height: 18px;
  background: var(--easm-divider);
}

.ribbon-task-badges {
  display: flex;
  align-items: center;
  gap: 6px;
}

.task-badge {
  font-size: 12px;
  font-weight: 500;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  cursor: pointer;
  padding: 2px 9px;
  border-radius: 12px;
  color: var(--arl-text-secondary);
  background: var(--easm-neutral-pill-bg);
  transition: filter 0.16s ease;
}

.task-badge:hover {
  filter: brightness(0.96);
}

.task-badge.is-running {
  color: var(--easm-brand);
  background: var(--easm-brand-soft);
}

.task-badge.is-waiting {
  color: var(--easm-medium-text);
  background: var(--easm-medium-bg);
}

.task-badge .num {
  font-family: var(--arl-font-mono);
  font-weight: 600;
}

.proxy-ribbon-pill {
  font-size: 12px;
  font-weight: 500;
  padding: 2px 10px;
  border-radius: 12px;
  display: inline-flex;
  align-items: center;
  gap: 5px;
}

.proxy-ribbon-pill.is-ok {
  color: var(--easm-ok);
  background: var(--easm-ok-bg);
}

.proxy-ribbon-pill.is-warning {
  color: var(--easm-medium-text);
  background: var(--easm-medium-bg);
}

.proxy-ribbon-pill.is-info {
  color: var(--easm-low);
  background: var(--easm-low-bg);
}

.proxy-ribbon-pill.is-danger {
  color: var(--easm-critical);
  background: var(--easm-critical-bg);
}

.ribbon-arrow {
  font-size: 10px;
  color: var(--arl-text-muted);
}

/* ========================================================
   Row 3: 主体态势卡片（306px 紧凑比例，确保 1440x900 首屏可见 Row 4）
   ======================================================== */
.main-card {
  height: 306px;
  display: flex;
  flex-direction: column;
}

.main-card :deep(.ant-card-head),
.widget-card :deep(.ant-card-head) {
  min-height: 44px;
  padding: 0 18px;
  border-bottom: 1px solid var(--easm-divider) !important;
  font-size: 14px;
  font-weight: 600;
  display: flex;
  align-items: center;
  flex-shrink: 0;
}

.main-card :deep(.ant-card-head-wrapper),
.widget-card :deep(.ant-card-head-wrapper) {
  width: 100%;
}

.main-card :deep(.ant-card-body) {
  flex: 1;
  display: flex;
  flex-direction: column;
  min-height: 0;
  padding: 12px 18px 14px;
  overflow: hidden;
}

.card-header-flex {
  display: flex;
  align-items: center;
  justify-content: space-between;
  width: 100%;
  gap: 8px;
}

.card-header-title {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 14px;
  font-weight: 600;
  color: var(--arl-text-color);
  min-width: 0;
}

.card-header-icon {
  color: var(--easm-brand);
  font-size: 15px;
  flex-shrink: 0;
}

.trend-controls {
  display: flex;
  align-items: center;
  gap: 10px;
}

/* Fluent 轻量无框 Pivot 切换器 */
.fluent-pivot-group {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.pivot-item {
  font-size: 12px;
  padding: 3px 9px;
  border-radius: 6px;
  cursor: pointer;
  color: var(--arl-text-secondary);
  font-weight: 500;
  transition: color 0.16s ease, background-color 0.16s ease;
  user-select: none;
  white-space: nowrap;
}

.fluent-pivot-group.compact .pivot-item {
  font-size: 11px;
  padding: 2px 8px;
}

.pivot-item:hover {
  color: var(--arl-text-color);
  background: var(--arl-bg-hover);
}

.pivot-item.active {
  background: var(--easm-brand-soft);
  color: var(--easm-brand);
  font-weight: 600;
}

.range-tag {
  font-size: 11px;
  color: var(--arl-text-secondary);
  background: var(--easm-neutral-pill-bg);
  padding: 2px 8px;
  border-radius: 10px;
  white-space: nowrap;
}

.card-body-wrapper {
  flex: 1;
  display: flex;
  flex-direction: column;
  min-height: 0;
  height: 100%;
  width: 100%;
  position: relative;
}

.echarts-box {
  width: 100%;
  height: 100%;
  min-height: 224px;
}

/* ========================================================
   安全动态流（去“框套框”：纯白底 + 极淡分割线）
   ======================================================== */
.log-scroll-area {
  flex: 1;
  min-height: 0;
  height: 100%;
  overflow-y: auto;
  overflow-x: hidden;
  padding-right: 4px;
}

.log-scroll-area::-webkit-scrollbar,
.task-stream-container::-webkit-scrollbar {
  width: 5px;
}

.log-scroll-area::-webkit-scrollbar-track,
.task-stream-container::-webkit-scrollbar-track {
  background: transparent;
}

.log-scroll-area::-webkit-scrollbar-thumb,
.task-stream-container::-webkit-scrollbar-thumb {
  background: var(--arl-border-color);
  border-radius: 4px;
}

.log-list-container {
  display: flex;
  flex-direction: column;
}

.heartbeat-group-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 7px 10px;
  margin: 4px 0;
  background: var(--easm-neutral-pill-bg);
  border-radius: 6px;
  cursor: pointer;
  font-size: 12px;
  color: var(--arl-text-secondary);
  transition: color 0.16s ease, background-color 0.16s ease;
}

.heartbeat-group-row:hover {
  color: var(--arl-text-color);
  background: var(--arl-bg-hover);
}

.heartbeat-info {
  display: flex;
  align-items: center;
  gap: 6px;
}

.heartbeat-icon {
  font-size: 11px;
  color: var(--easm-brand);
}

.heartbeat-toggle {
  font-size: 11px;
  color: var(--easm-brand);
  font-weight: 500;
  display: inline-flex;
  align-items: center;
  gap: 3px;
}

.toggle-chevron {
  font-size: 10px;
}

.heartbeat-expanded-box {
  display: flex;
  flex-direction: column;
  padding-left: 12px;
  border-left: 2px solid var(--easm-divider);
  margin-bottom: 4px;
}

.log-list-row {
  cursor: pointer;
  padding: 10px 8px;
  border-bottom: 1px solid var(--easm-divider);
  border-radius: 4px;
  transition: background-color 0.16s ease;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.log-list-row:last-child {
  border-bottom: none;
}

.log-list-row:hover {
  background: var(--arl-bg-hover);
}

.log-list-row.is-error-row {
  background: var(--easm-critical-bg);
}

.heartbeat-sub-item {
  flex-direction: row;
  align-items: center;
  gap: 8px;
  padding: 6px 8px;
  font-size: 11px;
}

.log-msg-preview {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--arl-text-secondary);
}

.log-item-top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
}

.log-tag-group {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  flex-wrap: wrap;
}

.log-type-tag {
  font-size: 11px;
  font-weight: 500;
  padding: 1px 7px;
  border-radius: 10px;
  line-height: 16px;
  color: var(--arl-text-secondary);
  background: var(--easm-neutral-pill-bg);
}

.log-type-tag.monitor {
  color: var(--easm-brand);
  background: var(--easm-brand-soft);
}

.log-type-tag.cve,
.log-type-tag.warning {
  color: var(--easm-medium-text);
  background: var(--easm-medium-bg);
}

.log-type-tag.error {
  color: var(--easm-critical);
  background: var(--easm-critical-bg);
}

.cve-inline-pill {
  font-size: 11px;
  font-weight: 600;
  font-family: var(--arl-font-mono);
  color: var(--easm-critical);
  background: var(--easm-critical-bg);
  padding: 0 6px;
  border-radius: 4px;
  line-height: 18px;
  white-space: nowrap;
}

.log-item-time {
  font-size: 11px;
  color: var(--arl-text-muted);
  font-family: var(--arl-font-mono);
  flex-shrink: 0;
}

.log-item-msg {
  font-size: 12px;
  color: var(--arl-text-color);
  line-height: 1.45;
  word-break: break-word;
}

.cve-msg-highlight {
  color: var(--arl-text-secondary);
}

.empty-log-box {
  flex: 1;
  display: flex;
  align-items: center;
  justify-content: center;
  min-height: 180px;
}

/* ========================================================
   Row 4: 底部三栏洞察（280px 紧凑比例）
   ======================================================== */
.widget-card {
  height: 280px;
  display: flex;
  flex-direction: column;
}

.widget-card :deep(.ant-card-body) {
  flex: 1;
  display: flex;
  flex-direction: column;
  min-height: 0;
  padding: 12px 18px 14px;
  overflow: hidden;
}

.widget-extra-link {
  font-size: 12px;
  font-weight: 500;
  color: var(--easm-brand);
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 3px;
  flex-shrink: 0;
}

.widget-extra-link:hover {
  text-decoration: underline;
}

.widget-body-wrapper {
  flex: 1;
  display: flex;
  flex-direction: column;
  min-height: 0;
  height: 100%;
  width: 100%;
  position: relative;
}

.echarts-widget-box {
  width: 100%;
  height: 100%;
  min-height: 196px;
}

.empty-widget-box {
  flex: 1;
  display: flex;
  align-items: center;
  justify-content: center;
}

/* Defender EASM 横向条形分布：Web 组件指纹 TOP 5 */
.finger-list-container {
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  gap: 8px;
}

.finger-rank-row {
  display: flex;
  flex-direction: column;
  gap: 5px;
  cursor: pointer;
  padding: 5px 8px;
  margin: 0 -8px;
  border-radius: 6px;
  transition: background-color 0.16s ease;
}

.finger-rank-row:hover {
  background-color: var(--arl-bg-hover);
}

.finger-row-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.finger-left-box {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  flex: 1;
}

.rank-index {
  font-size: 12px;
  font-weight: 600;
  font-family: var(--arl-font-mono);
  color: var(--arl-text-muted);
  width: 14px;
  text-align: center;
  flex-shrink: 0;
}

.rank-index.is-top {
  color: var(--easm-brand);
  font-weight: 700;
}

.finger-name {
  font-size: 13px;
  font-weight: 500;
  color: var(--arl-text-color);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.finger-category-tag {
  font-size: 10px;
  padding: 0 6px;
  border-radius: 10px;
  line-height: 16px;
  background: var(--easm-neutral-pill-bg);
  color: var(--arl-text-secondary);
  flex-shrink: 0;
}

.finger-progress-bar {
  height: 6px;
  background: var(--easm-track);
  border-radius: 3px;
  overflow: hidden;
}

.finger-progress-fill {
  height: 100%;
  background: var(--easm-brand);
  border-radius: 3px;
  transition: width 0.35s ease;
}

.finger-count-box {
  display: flex;
  align-items: baseline;
  justify-content: flex-end;
  gap: 6px;
  flex-shrink: 0;
}

.finger-count-num {
  font-size: 12px;
  font-weight: 600;
  color: var(--arl-text-color);
  font-family: var(--arl-font-mono);
  font-variant-numeric: tabular-nums;
}

.finger-pct-lbl {
  font-size: 11px;
  color: var(--arl-text-muted);
  font-family: var(--arl-font-mono);
}

/* 实时侦察流水线（去“框套框”：纯白底极淡分割线） */
.task-stream-container {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  padding-right: 4px;
}

.task-list-row {
  padding: 9px 8px;
  border-bottom: 1px solid var(--easm-divider);
  border-radius: 4px;
  cursor: pointer;
  transition: background-color 0.16s ease;
}

.task-list-row:last-child {
  border-bottom: none;
}

.task-list-row:hover {
  background: var(--arl-bg-hover);
}

.task-card-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 4px;
}

.task-name-box {
  display: flex;
  align-items: center;
  gap: 6px;
  flex: 1;
  min-width: 0;
}

.task-type-badge {
  font-size: 10px;
  font-weight: 500;
  padding: 0 6px;
  border-radius: 10px;
  line-height: 17px;
  flex-shrink: 0;
  background: var(--easm-neutral-pill-bg);
  color: var(--arl-text-secondary);
}

.task-name {
  font-size: 13px;
  font-weight: 500;
  color: var(--arl-text-color);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.task-status-pill {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 11px;
  font-weight: 500;
  padding: 1px 8px;
  border-radius: 10px;
  line-height: 17px;
  flex-shrink: 0;
  background: var(--easm-neutral-pill-bg);
  color: var(--arl-text-secondary);
}

.task-status-pill .status-icon {
  font-size: 11px;
}

.task-status-pill.running {
  background: var(--easm-brand-soft);
  color: var(--easm-brand);
}

.task-status-pill.waiting {
  background: var(--easm-medium-bg);
  color: var(--easm-medium-text);
}

.task-status-pill.done {
  background: var(--easm-ok-bg);
  color: var(--easm-ok);
}

.task-status-pill.stop {
  background: var(--easm-neutral-pill-bg);
  color: var(--arl-text-secondary);
}

.task-status-pill.error {
  background: var(--easm-critical-bg);
  color: var(--easm-critical);
}

.task-card-bottom {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 11px;
  color: var(--arl-text-secondary);
}

.task-target {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  flex: 1;
}

.task-target code {
  font-family: var(--arl-font-mono);
  font-size: 11px;
  background: var(--arl-bg-subtle);
  padding: 1px 5px;
  border-radius: 4px;
  color: var(--arl-text-color);
}

.target-lbl {
  color: var(--arl-text-muted);
  margin-right: 3px;
}

.task-time-wrap {
  flex-shrink: 0;
  margin-left: 8px;
  font-family: var(--arl-font-mono);
  font-size: 11px;
  color: var(--arl-text-muted);
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.task-time-icon {
  font-size: 10px;
}

.log-detail-section {
  margin-top: 16px;
}

.log-message-box {
  margin-top: 8px;
  padding: 12px;
  background-color: var(--arl-bg-light);
  border-radius: 6px;
  font-family: var(--arl-font-mono);
  white-space: pre-wrap;
  word-wrap: break-word;
  color: var(--arl-text-color);
  border: 1px solid var(--arl-border-color);
}

@media (max-width: 991px) {
  .main-row,
  .widget-row {
    flex-direction: column;
    gap: 16px;
  }
  .main-col,
  .widget-col {
    width: 100%;
  }
  .main-card,
  .widget-card {
    height: auto;
    min-height: 296px;
  }
}

.page-error-note { color: var(--easm-critical); margin-top: 2px; }
.page-warning-note { color: var(--easm-medium-text); margin-top: 2px; }
.page-small-label { font-size: 10px; }

.page-wide-text .vuln-matrix-header { flex-direction: column; align-items: flex-start; gap: 6px; }
.page-wide-text .vuln-total-unit { display: block; line-height: 1.45; }
.page-wide-text .risk-status-badge { white-space: normal; max-width: 100%; }
.page-wide-text .cell-lbl { white-space: normal; line-height: 1.4; }
.page-wide-text .card-header-flex { flex-wrap: wrap; row-gap: 8px; }
.page-wide-text .trend-controls { flex-wrap: wrap; }
.page-wide-text .main-card :deep(.ant-card-head-title) { white-space: normal; }
@media (min-width: 992px) and (max-width: 1599px) {
  .page-wide-text .stat-row > :deep(.ant-col) { flex: 0 0 50%; max-width: 50%; }
}
</style>
