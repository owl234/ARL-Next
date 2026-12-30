<template>
  <div class="arl-page-container">
    <EnterpriseTaskDetailPanel v-if="isEnterpriseTask" />
    <div v-else>
      <!-- 1. 统一吸顶 Hero 头部卡片 -->
      <div ref="actionBarRef" class="arl-hero-card">
        <div class="arl-hero-unified-bar">
          <div class="arl-hero-left">
            <button
              type="button"
              class="arl-detail-back-btn"
              @click="handleBack"
            >
              <arrow-left-outlined />
              <span>{{ taskText('pages.backToList').replace(/^<\s*/, '') }}</span>
            </button>

            <div class="arl-hero-v-divider"></div>

            <a-tooltip placement="bottomLeft">
              <template #title>
                <div style="word-break: break-all; max-height: 300px; overflow-y: auto; font-weight: normal; font-size: 13px;">
                  <div v-for="(item, index) in targetList" :key="index">
                    {{ item }}
                  </div>
                </div>
              </template>
              <span class="arl-hero-title">{{ displayTitle }}</span>
            </a-tooltip>

            <a-tag v-if="taskId && taskStatus" :color="formatTaskStatusColor(taskStatus)">
              {{ formatTaskStatus(taskStatus) }}
            </a-tag>
          </div>

          <div v-if="activeTab !== 'syslog'" class="arl-hero-right">
            <a-button
              v-if="tabConfig[effectiveTab]?.exportName"
              :type="activeTab === 'site' ? 'default' : 'primary'"
              size="small"
              @click="handleExport"
            >
              <template #icon><download-outlined /></template>
              {{ taskText('tasks.exportAssetType', { type: tabConfig[effectiveTab].exportName }) }}
            </a-button>
            <a-button
              v-if="activeTab === 'site'"
              type="primary"
              size="small"
              @click="openRiskModal"
            >
              <template #icon><bug-outlined /></template>
              {{ taskText('tasks.createRiskScanningTask') }}
            </a-button>
          </div>
        </div>

        <!-- 维度标签页（与资产搜索 / 资产组详情统一圆角计数徽标风格） -->
        <a-tabs
          v-model:activeKey="activeTab"
          type="card"
          size="small"
          class="arl-detail-tabs task-detail-tabs"
          :class="{ 'is-log-tab': activeTab === 'syslog' }"
        >
          <a-tab-pane key="site">
            <template #tab>
              <span class="arl-tab-item">
                <span>{{ taskText('tasks.websites') }}</span>
                <span v-if="taskId" class="arl-tab-badge" :class="{ 'has-data': queryCounts.site > 0 }">{{ queryCounts.site }}</span>
              </span>
            </template>
          </a-tab-pane>
          <a-tab-pane key="domain">
            <template #tab>
              <span class="arl-tab-item">
                <span>{{ taskText('tasks.subdomains') }}</span>
                <span v-if="taskId" class="arl-tab-badge" :class="{ 'has-data': queryCounts.domain > 0 }">{{ queryCounts.domain }}</span>
              </span>
            </template>
          </a-tab-pane>
          <a-tab-pane key="ip">
            <template #tab>
              <span class="arl-tab-item">
                <span>IP</span>
                <span v-if="taskId" class="arl-tab-badge" :class="{ 'has-data': queryCounts.ip > 0 }">{{ queryCounts.ip }}</span>
              </span>
            </template>
          </a-tab-pane>
          <a-tab-pane key="cert">
            <template #tab>
              <span class="arl-tab-item">
                <span>{{ taskText('tasks.sslCertificates') }}</span>
                <span v-if="taskId" class="arl-tab-badge" :class="{ 'has-data': queryCounts.cert > 0 }">{{ queryCounts.cert }}</span>
              </span>
            </template>
          </a-tab-pane>
          <a-tab-pane key="service">
            <template #tab>
              <span class="arl-tab-item">
                <span>{{ taskText('tasks.services') }}</span>
                <span v-if="taskId" class="arl-tab-badge" :class="{ 'has-data': getTaskServiceCount() > 0 }">{{ getTaskServiceCount() }}</span>
              </span>
            </template>
          </a-tab-pane>
          <a-tab-pane key="fileleak">
            <template #tab>
              <span class="arl-tab-item">
                <span>{{ taskText('tasks.fileDisclosure') }}</span>
                <span v-if="taskId" class="arl-tab-badge" :class="{ 'has-data': queryCounts.fileleak > 0 }">{{ queryCounts.fileleak }}</span>
              </span>
            </template>
          </a-tab-pane>
          <a-tab-pane key="url">
            <template #tab>
              <span class="arl-tab-item">
                <span>{{ taskText('tasks.urls') }}</span>
                <span v-if="taskId" class="arl-tab-badge" :class="{ 'has-data': queryCounts.url > 0 }">{{ queryCounts.url }}</span>
              </span>
            </template>
          </a-tab-pane>
          <a-tab-pane key="cip">
            <template #tab>
              <span class="arl-tab-item">
                <span>{{ taskText('tasks.cClassNetworks') }}</span>
                <span v-if="taskId" class="arl-tab-badge" :class="{ 'has-data': queryCounts.cip > 0 }">{{ queryCounts.cip }}</span>
              </span>
            </template>
          </a-tab-pane>
          <a-tab-pane key="stat_finger">
            <template #tab>
              <span class="arl-tab-item">
                <span>{{ taskText('tasks.fingerprintStatistics') }}</span>
                <span v-if="taskId" class="arl-tab-badge" :class="{ 'has-data': queryCounts.stat_finger > 0 }">{{ queryCounts.stat_finger }}</span>
              </span>
            </template>
          </a-tab-pane>
          <a-tab-pane key="wih">
            <template #tab>
              <span class="arl-tab-item">
                <span>WIH</span>
                <span v-if="taskId" class="arl-tab-badge" :class="{ 'has-data': queryCounts.wih > 0 }">{{ queryCounts.wih }}</span>
              </span>
            </template>
          </a-tab-pane>
          <a-tab-pane key="vuln">
            <template #tab>
              <span class="arl-tab-item">
                <span>{{ taskText('tasks.risks') }}</span>
                <span v-if="taskId" class="arl-tab-badge" :class="{ 'has-data': queryCounts.vuln > 0 }">{{ queryCounts.vuln }}</span>
              </span>
            </template>
          </a-tab-pane>
          <a-tab-pane key="nuclei_result">
            <template #tab>
              <span class="arl-tab-item">
                <span>Nuclei</span>
                <span v-if="taskId" class="arl-tab-badge" :class="{ 'has-data': queryCounts.nuclei_result > 0 }">{{ queryCounts.nuclei_result }}</span>
              </span>
            </template>
          </a-tab-pane>
          <a-tab-pane v-if="taskId" key="syslog" :tab="taskText('tasks.taskLogs')"></a-tab-pane>
        </a-tabs>

        <!-- 紧凑单行工具栏 (折叠筛选开关 + 批量动作) -->
        <div v-show="activeTab !== 'syslog'" class="arl-toolbar-row task-detail-toolbar">
          <div class="arl-filter-group">
            <a-button
              v-if="tabConfig[effectiveTab]?.searchFields"
              size="small"
              :type="filterExpanded ? 'primary' : 'default'"
              :ghost="filterExpanded"
              @click="filterExpanded = !filterExpanded"
            >
              <template #icon><filter-outlined /></template>
              {{ filterExpanded ? taskText('tasks.hideFilters') : taskText('tasks.advancedFilters') }}
              <a-badge
                v-if="activeFilterCount > 0"
                :count="activeFilterCount"
                :number-style="{ backgroundColor: 'var(--arl-theme-color)', marginLeft: '4px' }"
              />
            </a-button>

            <a-button
              v-if="tabConfig[effectiveTab]?.searchFields"
              size="small"
              @click="resetSearch"
            >
              <template #icon><undo-outlined /></template>
              {{ taskText('tasks.clearFilters') }}
            </a-button>
          </div>

          <div class="arl-actions-group">
            <a-button
              v-if="activeTab === 'site' && canSelectAssets"
              size="small"
              :disabled="!hasSelected"
              @click="openBatchNoteModal"
            >
              <template #icon><file-text-outlined /></template>
              {{ hasSelected ? taskText('assets.batchAddNoteCount', { count: selectedRowKeys.length }) : taskText('assets.batchAddNote') }}
            </a-button>
            <a-button
              v-if="canDeleteAssets"
              danger
              size="small"
              :disabled="!hasSelected"
              @click="handleBatchDelete"
            >
              <template #icon><delete-outlined /></template>
              {{ taskText('tasks.deleteSelected') }}
            </a-button>
          </div>
        </div>
      </div>

      <!-- 2. 可折叠检索条件网格面板 -->
      <div v-if="filterExpanded && tabConfig[effectiveTab]?.searchFields && activeTab !== 'syslog'" class="arl-filter-card">
        <div class="arl-filter-grid">
          <div v-for="field in visibleSearchFields" :key="field.key" class="arl-filter-cell">
            <span class="arl-filter-cell-label">{{ field.label }}</span>
            <HttpStatusFilter
              v-if="field.type === 'httpStatus'"
              v-model:value="searchForm[field.key]"
              size="small"
              @change="onSearch"
            />
            <a-select
              v-else-if="field.type === 'select'"
              v-model:value="searchForm[field.key]"
              :placeholder="taskText('tasks.selectField', { field: field.label })"
              size="small"
              style="width: 100%;"
              allowClear
              @change="onSearch"
            >
              <a-select-option v-for="opt in field.options" :key="opt.value" :value="opt.value">
                {{ opt.label }}
              </a-select-option>
            </a-select>

            <div
              v-else-if="field.hasOperatorSelect"
              class="task-operator-box"
            >
              <template v-if="field.type === 'select'">
                <a-select
                  v-model:value="searchForm[field.key]"
                  :placeholder="taskText('tasks.selectField', { field: field.label })"
                  :bordered="false"
                  size="small"
                  style="flex: 1; box-shadow: none;"
                  allowClear
                  @change="onSearch"
                >
                  <a-select-option v-for="opt in field.options" :key="opt.value" :value="opt.value">
                    {{ opt.label }}
                  </a-select-option>
                </a-select>
              </template>
              <template v-else>
                <a-input
                  v-model:value="searchForm[field.key]"
                  :placeholder="field.placeholder || taskText('tasks.enterField', { field: field.label })"
                  :bordered="false"
                  size="small"
                  style="flex: 1; box-shadow: none;"
                  allowClear
                  @pressEnter="onSearch"
                >
                  <template #suffix>
                    <search-outlined @click="onSearch" style="cursor: pointer; color: var(--arl-text-color); opacity: 0.35;" />
                  </template>
                </a-input>
              </template>
              <div style="width: 1px; height: 14px; background-color: var(--arl-border-color);"></div>
              <a-select
                v-model:value="field.operator"
                :bordered="false"
                size="small"
                style="width: 84px; box-shadow: none;"
                @change="onSearch"
              >
                <a-select-option v-for="op in field.operators" :key="op" :value="op">{{ formatAssetFilterOperator(op) }}</a-select-option>
              </a-select>
            </div>

            <a-input
              v-else
              v-model:value="searchForm[field.key]"
              :placeholder="taskText('tasks.enterField', { field: field.label })"
              size="small"
              allowClear
              @pressEnter="onSearch"
            >
              <template #suffix>
                <search-outlined @click="onSearch" style="cursor: pointer; color: var(--arl-text-color); opacity: 0.35;" />
              </template>
            </a-input>
          </div>
        </div>

        <div class="arl-filter-footer">
          <a-button size="small" @click="resetSearch">{{ taskText('tasks.clearFilters') }}</a-button>
          <a-button type="primary" size="small" @click="onSearch">
            <template #icon><search-outlined /></template>
            {{ taskText('tasks.search') }}
          </a-button>
        </div>
      </div>

    <div v-show="activeTab !== 'syslog'" class="arl-table-card">
    <a-table
        :sticky="stickyConfig"
        :row-selection="canSelectAssets ? { selectedRowKeys: selectedRowKeys, onChange: onSelectChange, preserveSelectedRowKeys: true } : null"
        :loading="loading"
        :dataSource="dataSource"
        :columns="tableColumns"
        :pagination="false"
        :scroll="pagination.pageSize >= 100 ? { y: 'calc(100vh - 380px)', x: 'max-content' } : { x: 'max-content' }"
        :virtual="pagination.pageSize >= 100"
        size="small"
        :rowKey="getAssetRowKey"
        @change="handleTableSortChange"
    >
      <template #bodyCell="{ column, record, index }">

        <template v-if="column.key === 'index'">{{ (pagination.current - 1) * pagination.pageSize + index + 1 }}</template>
<!--表格-站点列-->
        <template v-else-if="column.key === 'site'">
          <div class="site-header">
            <a :href="record.site || record.url" target="_blank" style="font-weight: 500;">
              <img v-if="record.favicon && record.favicon.data" :src="`data:image/png;base64,${record.favicon.data}`" class="site-img" />
              <img v-else-if="typeof record.favicon === 'string'" :src="`data:image/png;base64,${record.favicon}`" class="site-img" />

              {{ record.site || record.url }}
            </a>

            <p v-if="record.favicon && record.favicon.hash" class="site-word">{{ taskText('tasks.faviconHash') }}: {{ record.favicon.hash }}</p>
            <p v-else-if="record.favicon_hash" class="site-word">{{ taskText('tasks.faviconHash') }}: {{ record.favicon_hash }}</p>

            <div class="mt5" style="display: flex; align-items: center; flex-wrap: wrap; gap: 4px;">

              <!-- 1. 入口标签 -->
              <a-tag v-if="record.is_entry || record.isEntry" style="background: var(--arl-bg-light); color: var(--arl-text-color); border-color: var(--arl-border-color);">
                {{ taskText('tasks.entryPoint') }}
                <a-popconfirm
                  :title="taskText('tasks.removeTheEntryPointTag')"
                  :ok-text="taskText('tasks.confirm')"
                  :cancel-text="taskText('tasks.cancel')"
                  @confirm="handleDeleteTag(record, '入口')"
                >
                  <span class="ant-tag-close-icon" @click.stop>
                    <close-outlined />
                  </span>
                </a-popconfirm>
              </a-tag>

              <!-- 2. 其余业务自定义标签 -->
              <template v-for="(t, idx) in (record.tags || record.tag || []).filter(Boolean)" :key="idx">
                <a-tag style="background: var(--arl-bg-light); color: var(--arl-text-color); border-color: var(--arl-border-color);">
                  {{ typeof t === 'string' ? t : (t?.name || t?.tag_name || t) }}
                  <a-popconfirm
                    :title="taskText('tasks.removeTagTag', { tag: typeof t === 'string' ? t : (t?.name || t?.tag_name || t) })"
                    :ok-text="taskText('tasks.confirm')"
                    :cancel-text="taskText('tasks.cancel')"
                    @confirm="handleDeleteTag(record, typeof t === 'string' ? t : (t?.name || t?.tag_name || t))"
                  >
                    <span class="ant-tag-close-icon" @click.stop>
                      <close-outlined />
                    </span>
                  </a-popconfirm>
                </a-tag>
              </template>

              <span class="add-tag task-clickable" @click="openTagModal(record)" >{{ taskText('tasks.addTag') }}</span>
            </div>
          </div>
        </template>

        <template v-else-if="column.key === 'title'">
          <a-tooltip placement="topLeft" :overlayStyle="{ maxWidth: '400px' }">
            <template #title>
              <div style="word-break: break-all;">
                {{ record.title }}
              </div>
            </template>
            <div style="max-width: 250px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;">
              {{ record.title }}
            </div>
          </a-tooltip>
        </template>

        <template v-else-if="column.key === 'note'">
          <SiteNoteCell :record="record" @open="openSiteNoteDrawer" />
        </template>

        <template v-else-if="column.key === 'headers'">
          <div class="scroll-x"><pre>{{ record.headers }}</pre></div>
        </template>



        <template v-else-if="column.key === 'finger'">
          <div v-if="record.finger && record.finger.length > 0" style="display: flex; flex-wrap: wrap; gap: 4px;">
            <a-tag v-for="f in record.finger.slice(0, 3)" :key="f.name" color="blue" style="margin: 0; white-space: normal; height: auto; text-align: left;">{{ f.name }}</a-tag>
            <a-popover v-if="record.finger.length > 3" placement="top">
              <template #content>
                <div style="display: flex; flex-wrap: wrap; gap: 4px; max-width: 300px; max-height: 200px; overflow-y: auto;">
                  <a-tag v-for="f in record.finger" :key="f.name" color="blue" style="margin: 0; white-space: normal; height: auto; text-align: left;">{{ f.name }}</a-tag>
                </div>
              </template>
              <a-tag style="margin: 0; cursor: pointer; border-style: dashed;">+{{ record.finger.length - 3 }}</a-tag>
            </a-popover>
          </div>
        </template>


        <template v-else-if="column.key === 'screenshot'">
          <AuthenticatedImage v-if="record.screenshot" :src="`/api${record.screenshot}`" :preview="false" style="width: 280px; height: 160px; object-fit: cover; object-position: top; cursor: pointer; border: 1px solid var(--arl-border-color); border-radius: 4px;" @preview="handlePreview" />
          <span v-else>-</span>
        </template>
<!--        插槽-->
        <template v-else-if="column.key === 'record'">
          <div v-if="record.record && record.record.length">
            <div v-for="(r, i) in record.record" :key="i">{{ r }}</div>
          </div>
          <span v-else>-</span>
        </template>

        <template v-else-if="column.key === 'ips'">
          <div v-if="record.ips && record.ips.length">

            <a-tooltip
                v-if="record.ips.length > 5"
                placement="top"
                :overlayInnerStyle="{ maxHeight: '400px', overflowY: 'auto' }"
            >
              <template #title>
                <div v-for="(ip, i) in record.ips" :key="'all-'+i">{{ ip }}</div>
              </template>

              <div style="cursor: pointer;">
                <div v-for="(ip, i) in record.ips.slice(0, 5)" :key="i">{{ ip }}</div>
                <div class="task-field-hint">{{ taskText('tasks.andMore') }} {{ record.ips.length }} {{ taskText('tasks.itemsLabel') }}</div>
              </div>
            </a-tooltip>

            <div v-else>
              <div v-for="(ip, i) in record.ips" :key="i">{{ ip }}</div>
            </div>

          </div>
          <span v-else>-</span>
        </template>
        <template v-else-if="column.key === 'os_info'">
          <span>{{ record.os_info?.name || '-' }}</span>
        </template>
        <template v-else-if="column.key === 'port_info'">
          <span>{{ record.port_info && record.port_info.length ? record.port_info.map(p => p.port_id).join(', ') : '-' }}</span>
        </template>
        <template v-else-if="column.key === 'domain'">

          <div v-if="Array.isArray(record.domain) && record.domain.length">
            <a-tooltip v-if="record.domain.length > 5" placement="top" :overlayInnerStyle="{ maxHeight: '400px', overflowY: 'auto' }">
              <template #title>
                <div v-for="(dom, i) in record.domain" :key="'all-dom-'+i">{{ dom }}</div>
              </template>
              <div style="cursor: pointer;">
                <div v-for="(dom, i) in record.domain.slice(0, 5)" :key="i">{{ dom }}</div>
                <div class="task-field-hint">{{ taskText('tasks.andMore') }} {{ record.domain.length }} {{ taskText('tasks.itemsLabel') }}</div>
              </div>
            </a-tooltip>
            <div v-else>
              <div v-for="(dom, i) in record.domain" :key="i">{{ dom }}</div>
            </div>
          </div>

          <span v-else-if="typeof record.domain === 'string'">{{ record.domain }}</span>

          <span v-else>-</span>
        </template>
        <template v-else-if="column.key === 'geo_city'">
          <span>{{ formatGeo(record.geo_city) }}</span>
        </template>
        <template v-else-if="column.key === 'geo_asn'">
          <span>{{ record.geo_asn?.organization || '-' }}</span>
        </template>

        <template v-else-if="column.key === 'host'">
          <span>{{ record.ip || record.host }}{{ record.port ? ':' + record.port : '' }}</span>
        </template>
        <template v-else-if="column.key === 'cert_detail'">
          <div v-if="record.cert" style="font-size: 13px; line-height: 1.8; color: var(--arl-text-color); padding: 12px 0;">

            <div class="task-section-heading">{{ taskText('tasks.basicInformation') }}</div>

            <div style="display: flex; margin-bottom: 6px;">
              <div class="task-option-label">{{ taskText('tasks.subject') }}</div>
              <div style="flex: 1; word-break: break-all; color: var(--arl-text-color);">{{ record.cert.subject_dn || '-' }}</div>
            </div>

            <div style="display: flex; margin-bottom: 6px;">
              <div class="task-option-label">{{ taskText('tasks.issuer') }}</div>
              <div style="flex: 1; word-break: break-all; color: var(--arl-text-color);">{{ record.cert.issuer_dn || '-' }}</div>
            </div>

            <div style="display: flex; margin-bottom: 6px;">
              <div class="task-option-label">{{ taskText('tasks.subjectAlternativeNames') }}</div>
              <div style="flex: 1; word-break: break-all; color: var(--arl-text-color);">{{ record.cert.extensions?.subjectAltName || '-' }}</div>
            </div>

            <div style="display: flex; margin-bottom: 6px;">
              <div class="task-option-label">{{ taskText('tasks.serialNumber') }}</div>
              <div style="flex: 1; word-break: break-all; color: var(--arl-text-color);">{{ record.cert.serial_number || '-' }}</div>
            </div>

            <div style="display: flex; margin-bottom: 16px;">
              <div class="task-option-label">{{ taskText('tasks.time') }}</div>
              <div class="task-option-value">{{ record.cert.validity?.start || '-' }} {{ taskText('tasks.to') }} {{ record.cert.validity?.end || '-' }}</div>
            </div>

            <div class="task-section-heading">{{ taskText('tasks.fingerprints') }}</div>

            <div style="display: flex; margin-bottom: 6px;">
              <div style="width: 120px; text-align: right; margin-right: 12px; font-weight: 500;">SHA-256</div>
              <div style="flex: 1; word-break: break-all; color: var(--arl-text-color);">{{ record.cert.fingerprint?.sha256 || '-' }}</div>
            </div>

            <div style="display: flex; margin-bottom: 6px;">
              <div style="width: 120px; text-align: right; margin-right: 12px; font-weight: 500;">SHA-1</div>
              <div style="flex: 1; word-break: break-all; color: var(--arl-text-color);">{{ record.cert.fingerprint?.sha1 || '-' }}</div>
            </div>

            <div style="display: flex; margin-bottom: 6px;">
              <div style="width: 120px; text-align: right; margin-right: 12px; font-weight: 500;">MD5</div>
              <div style="flex: 1; word-break: break-all; color: var(--arl-text-color);">{{ record.cert.fingerprint?.md5 || '-' }}</div>
            </div>

          </div>
          <span v-else>-</span>
        </template>

        <template v-else-if="column.key === 'change_status'">
          <a-tag v-if="record.change_status === 'new' || activeTab === 'stat_finger'" color="green">{{ taskText('tasks.added') }}</a-tag>
          <a-popover v-else-if="record.change_status === 'update' && activeTab !== 'stat_finger'" placement="right">
            <template #content>
              <div class="task-rule-heading">{{ taskText('tasks.keyChanges') }}</div>
              <div style="max-height: 200px; overflow-y: auto;">
                <div v-for="(diff, field) in record.update_diff" :key="field" style="margin-bottom: 6px; font-size: 13px;">
                  <span style="color: var(--arl-text-color); font-weight: 500; margin-right: 4px;">{{ fieldMap[field] || field }}:</span>
                  <template v-if="formatDiffValue(diff.before) === taskText('tasks.longTextCollapsed') || formatDiffValue(diff.after) === taskText('tasks.longTextCollapsed')">
                    <span class="task-empty-hint">{{ taskText('tasks.longTextChanged') }}</span>
                  </template>
                  <template v-else>
                    <span style="color: #ff4d4f; text-decoration: line-through;">{{ formatDiffValue(diff.before) }}</span>
                    <span style="margin: 0 4px; color: #bfbfbf;">➔</span>
                    <span style="color: #52c41a; font-weight: bold;">{{ formatDiffValue(diff.after) }}</span>
                  </template>
                </div>
              </div>
              <a class="task-details-toggle" @click="openDiffModal(record)">{{ taskText('tasks.viewTheCompleteDiff') }}</a>
            </template>
            <a-tag color="blue" class="task-help">{{ taskText('tasks.updated') }}</a-tag>
          </a-popover>
          <span v-else style="color: rgba(255,255,255,0.25);">-</span>
        </template>

        <template v-else-if="column.key === 'ip_port'">
          <template v-if="formatServiceEndpoint(record)">
            <a
              v-if="isWebServiceRecord(record)"
              :href="getServiceEndpointUrl(record)"
              target="_blank"
              rel="noopener noreferrer"
              class="arl-mono"
            >{{ formatServiceEndpoint(record) }}</a>
            <span v-else class="arl-mono">{{ formatServiceEndpoint(record) }}</span>
          </template>
          <span v-else>-</span>
        </template>
        <template v-else-if="column.key === 'product'">
          <span>{{ record.product || record.service_info?.[0]?.product || '-' }}</span>
        </template>
        <template v-else-if="column.key === 'version'">
          <span>{{ record.version || record.service_info?.[0]?.version || '-' }}</span>
        </template>
        <template v-else-if="column.key === 'service_sources'">
          <div style="display: flex; flex-wrap: wrap; gap: 4px;">
            <a-tag
              v-for="src in getServiceSources(record)"
              :key="src"
              :color="src === 'npoc' ? 'purple' : 'blue'"
              style="margin: 0;"
            >{{ src === 'npoc' ? taskText('tasks.pythonPluginServices') : 'Nmap' }}</a-tag>
          </div>
        </template>
        <template v-else-if="column.key === 'save_date' || column.key === 'service_time'">
          <AssetTimeCell
            :record="record"
            :show-secondary="!taskId && ['service', 'cip', 'stat_finger'].includes(effectiveTab)"
            secondary-mode="latest"
          />
        </template>

        <template v-else-if="column.key === 'template_id'">
          <div style="display: flex; align-items: center; gap: 6px; flex-wrap: wrap;">
            <span class="arl-mono">{{ record.template_id || '-' }}</span>
            <a-tag v-if="isCustomNucleiResult(record)" color="purple" size="small" style="margin: 0;">{{ taskText('tasks.nucleiSourceCustom') }}</a-tag>
            <a-tag v-else-if="record.template_id" color="default" size="small" style="margin: 0;">{{ taskText('tasks.nucleiSourceCommunity') }}</a-tag>
          </div>
        </template>

        <template v-else-if="column.key === 'fileleak_url' || column.key === 'url_link' || column.key === 'nuclei_vuln_url'">
          <a v-if="isHttpUrl(record.url || record.vuln_url)" :href="record.url || record.vuln_url" target="_blank" style="word-break: break-all;">
            {{ record.url || record.vuln_url }}
          </a>
          <span v-else class="arl-mono" style="word-break: break-all;">{{ record.url || record.vuln_url || '-' }}</span>
        </template>

        <template v-else-if="column.key === 'verify_data'">
          <div style="max-height: 100px; overflow-y: auto; color: #d93026; font-family: monospace; font-size: 12px; word-break: break-all;">
            {{ record.verify_data || record.proof || '-' }}
          </div>
        </template>

        <template v-else-if="column.key === 'cidr_ip'">
          <a style="cursor: pointer; font-family: monospace; font-size: 14px;" @click="openCidrDetail(record)">{{ record.cidr_ip || '-' }}</a>
        </template>

        <template v-else-if="column.key === 'ip_count_col'">
          <span>{{ record.ip_count || 0 }}</span>
        </template>

        <template v-else-if="column.key === 'domain_count_col'">
          <span>{{ record.domain_count || 0 }}</span>
        </template>

        <template v-else-if="column.key === 'verify_command'">
          <div style="max-height: 100px; overflow-y: auto; background: var(--arl-bg-light); padding: 4px 8px; border-radius: 4px; font-family: monospace; font-size: 12px; word-break: break-all;">
            {{ record.verify_command || record.curl_command || '-' }}
          </div>
        </template>

        <template v-else-if="column.key === 'finger_name'">
          <a style="cursor: pointer; text-decoration: underline;" @click="openFingerModal(record.name)">{{ record.name || '-' }}</a>
        </template>

        <template v-else-if="column.key === 'wih_source'">
          <div style="word-break: break-all; color: var(--arl-text-color); line-height: 1.6;">
            {{ record.source || '-' }}
          </div>
        </template>

        <template v-else-if="column.key === 'wih_site'">
          <div style="display: flex; align-items: center; gap: 8px;">
            <a :href="record.site" target="_blank" style="word-break: break-all;">
              {{ record.site || '-' }}
            </a>
            <a-popover v-if="record.sites && record.sites.length > 1" placement="topLeft">
              <template #content>
                <div style="max-height: 300px; overflow-y: auto; display: flex; flex-direction: column; gap: 4px;">
                  <a v-for="(s, idx) in record.sites.slice(1)" :key="idx" :href="s" target="_blank" style="word-break: break-all;">
                    {{ s }}
                  </a>
                </div>
              </template>
              <a-badge class="task-site-count" :count="taskText('tasks.countWebsites', { count: record.sites.length - 1 })" />
            </a-popover>
          </div>
        </template>

        <template v-else-if="column.key === 'wih_risk_level'">
          <!-- 缺失风险等级时如实显示“未知”，避免被误读为已确认低危 -->
          <a-tag :color="record.risk_level === 'CRITICAL' ? 'red' : (record.risk_level === 'MEDIUM' ? 'orange' : 'default')">
            {{ record.risk_level || taskText('tasks.unknown') }}
          </a-tag>
        </template>

        <template v-else-if="column.key === 'ip_cdn_tag'">
          <a-tag v-if="record.is_cdn || record.cdn_name" color="blue">{{ record.cdn_name || taskText('tasks.cdnNode') }}</a-tag>
          <!-- is_cdn 为 null/undefined 表示该字段未采集，不应表述为“已确认独立源站” -->
          <a-tag v-else-if="record.is_cdn === false" color="green">{{ taskText('tasks.originServer') }}</a-tag>
          <a-tag v-else color="default">{{ taskText('tasks.unidentified') }}</a-tag>
        </template>

        <template v-else-if="column.key === 'content' && activeTab === 'wih'">
          <div class="wih-api-content">
            <span>{{ record.content }}</span>
            <div class="wih-api-actions">
              <a-button v-if="isApiEndpointRecord(record)" type="link" size="small" @click="showWihApiDetails(record)">{{ taskText('wihApi.viewDetails') }}</a-button>
              <a-button type="link" size="small" class="task-icon-action" @click="copyText(record.content)">{{ taskText('tasks.copy') }}</a-button>
            </div>
          </div>
        </template>

      </template>
      <template #emptyText>
        <ArlEmpty :description="taskText('tasks.noData')" />
      </template>
    </a-table>

    <div v-if="tabConfig[effectiveTab]" class="arl-pagination-bar">
      <div class="pagination-info">{{ taskText('tasks.paginationSummary', { pages: Math.ceil(pagination.total / pagination.pageSize) || 1, total: pagination.total }) }}</div>
      <a-pagination size="small" :pageSizeOptions="$pageSizeOptions" v-model:current="pagination.current" v-model:pageSize="pagination.pageSize" :total="pagination.total" show-size-changer @change="handleTableChange" @showSizeChange="handleTableChange" />
    </div>
    </div>

    <WihApiDetailsDrawer v-model:open="wihApiDetailsOpen" :record="wihApiDetailsRecord" :context-key="route.fullPath + ':' + activeTab" />

    <!-- 站点时间线笔记抽屉 -->
    <SiteNoteDrawer
      v-model:open="siteNoteDrawerOpen"
      :site="siteNoteDrawerSite"
      :site-title="siteNoteDrawerTitle"
      :status="siteNoteDrawerStatus"
      source-type="site"
      :task-id="taskId"
      @updated="handleSiteNoteUpdated"
    />

    <!-- 批量追加站点笔记弹窗 -->
    <BatchSiteNoteModal
      v-model:open="batchNoteModalOpen"
      :sites="batchNoteSites"
      :selected-count="selectedRowKeys.length"
      source-type="batch"
      :task-id="taskId"
      @submitted="handleBatchNoteSubmitted"
    />

    <!-- 综合C段详情弹窗 (提取为组件) -->
    <CidrDetailModal v-model:open="cipDetailModalVisible" :record="currentCidrRecord" />

    <!-- 指纹统计关联站点弹窗 -->
    <a-modal v-model:open="fingerModalVisible" :title="taskText('tasks.websitesWithFingerprintName', { name: currentFingerName })" :footer="null" width="800px">
      <a-table
        :dataSource="fingerModalData"
        :columns="fingerModalColumns"
        :loading="fingerModalLoading"
        :pagination="false"
        size="small"
        rowKey="_id"
        :scroll="{ y: 400 }"
      >
        <template #bodyCell="{ column, record, index }">
          <template v-if="column.key === 'index'">{{ index + 1 }}</template>
          <template v-else-if="column.key === 'site'">
            <a :href="record.site || record.url" target="_blank">{{ record.site || record.url }}</a>
          </template>
          <template v-else-if="column.key === 'title'">
            <a-tooltip placement="topLeft" :overlayStyle="{ maxWidth: '400px' }">
              <template #title>
                <div style="word-break: break-all;">
                  {{ record.title }}
                </div>
              </template>
              <div style="max-width: 250px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;">
                {{ record.title }}
              </div>
            </a-tooltip>
          </template>
        </template>
      </a-table>
    </a-modal>

    <div v-show="activeTab === 'syslog'">
      <div style="border: 1px solid var(--arl-border-color); border-radius: 4px; padding: 8px; background-color: var(--arl-bg-light);">
        <div ref="terminalContainer" style="background-color: var(--arl-terminal-bg); color: var(--arl-terminal-text); border: 1px solid var(--arl-terminal-border); font-family: var(--arl-font-mono); padding: 16px; border-radius: 6px; height: calc(100vh - 240px); overflow-y: auto; font-size: 13px; line-height: 1.6; box-shadow: inset 0 2px 8px rgba(0,0,0,0.2);" @mouseenter="pauseScroll = true" @mouseleave="pauseScroll = false">
          <div v-for="(log, idx) in syslogList" :key="log._id || log.id || idx" style="margin-bottom: 6px; word-break: break-all; border-bottom: 1px dashed rgba(255,255,255,0.1); padding-bottom: 4px;">
            <a style="margin-right: 8px;">[{{ log.create_time }}]</a>
            <span :style="{ color: log.level === 'error' ? '#ff4d4f' : log.level === 'warning' ? '#faad14' : '#52c41a', fontWeight: 'bold', marginRight: '8px' }">[{{ (log.level || 'info').toUpperCase() }}]</span>
            <a style="margin-right: 8px;" v-if="log.title">[{{ log.title }}]</a>
            <span style="color: var(--arl-terminal-text);">{{ log.message }}</span>
          </div>
          <div v-if="syslogList.length === 0 && !syslogLoading" class="task-log-empty">{{ taskText('tasks.systemNoLogsYetWaitingForLogs') }}</div>
          <div v-if="syslogLoading && syslogList.length === 0" class="task-log-empty">{{ taskText('tasks.systemLoadingLogs') }}</div>
        </div>
      </div>
    </div>

    <a-modal v-model:open="previewVisible" :footer="null" width="85vw" centered @cancel="previewVisible = false" :bodyStyle="{ padding: '16px' }">
      <img :src="previewImage" style="width: 100%; max-height: 85vh; object-fit: contain; display: block;" />
    </a-modal>

    <!-- 添加标签弹窗 -->
    <a-modal v-model:open="tagVisible" :title="taskText('tasks.addTag')" @ok="submitTag" :confirmLoading="tagSubmitLoading" width="400px" :okText="taskText('tasks.confirm')" :cancelText="taskText('tasks.cancel')">
      <div style="margin-top: 20px;">
        <a-input v-model:value="newTagValue" :placeholder="taskText('tasks.enterATagName')" />
      </div>
    </a-modal>
<!--    风险任务下发弹窗-->
    <a-modal
        v-model:open="riskVisible"
        :title="taskText('tasks.addRiskScanningTask')"
        @ok="submitRiskTask"
        :confirmLoading="riskSubmitLoading"
        width="520px"
        wrapClassName="arl-theme-modal"
        rootClassName="arl-theme-modal"
        :okText="taskText('tasks.confirm')"
        :cancelText="taskText('tasks.cancel')"
    >
      <a-form :label-wrap="true" :model="riskForm" :label-col="{ span: taskLocale !== 'zh-CN' ? 7 : 5 }" :wrapper-col="{ span: taskLocale !== 'zh-CN' ? 15 : 17 }" class="task-risk-form">
        <a-form-item :label="taskText('tasks.policyName')" name="policy_id" :rules="[{ required: true, message: taskText('tasks.selectAPolicy') }]">
          <a-select
              v-model:value="riskForm.policy_id"
              :placeholder="taskText('tasks.selectAPolicy')"
              :options="policyOptions"
              show-search
              option-filter-prop="label"
              @change="handlePolicyChange"
          />
        </a-form-item>

        <a-form-item :label="taskText('tasks.taskName')" name="name" :rules="[{ required: true, message: taskText('tasks.enterATaskName') }]">
          <a-input v-model:value="riskForm.name" />
        </a-form-item>

        <div style="margin-left: 104px; color: var(--arl-text-color); margin-top: 16px;">
          {{ taskText('tasks.targetsNumberSelected') }} {{ targetCount }}
        </div>
      </a-form>
    </a-modal>

    <a-modal v-model:open="diffModalVisible" :title="taskText('tasks.updateDetails')" :footer="null" width="600px">
      <div style="max-height: 500px; overflow-y: auto;">
        <div v-for="(diff, field) in currentDiffData" :key="field" style="margin-bottom: 12px; border: 1px solid var(--arl-border-color); border-radius: 4px; padding: 12px; background: var(--arl-bg-light);">
          <div class="task-diff-heading">{{ taskText('tasks.field') }} {{ field }}</div>
          <div style="color: #ff4d4f; word-break: break-all; font-family: var(--arl-font-mono); line-height: 1.6; margin-bottom: 8px;">
            <div class="task-diff-caption">{{ taskText('tasks.previousValue') }}</div>
            <div class="task-diff-before">{{ diff.before ?? taskText('tasks.empty') }}</div>
          </div>
          <div style="color: #52c41a; word-break: break-all; font-family: var(--arl-font-mono); line-height: 1.6;">
            <div class="task-diff-caption">{{ taskText('tasks.newValue') }}</div>
            <div class="task-diff-after">{{ diff.after ?? taskText('tasks.empty') }}</div>
          </div>
        </div>
      </div>
    </a-modal>
    </div>
  </div>
</template>

<script setup>
import { useI18n } from 'vue-i18n';

defineOptions({ name: 'TaskDetail' });
import { ref, onMounted, onUnmounted, onActivated, onDeactivated, reactive, watch, nextTick, computed, createVNode } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import request from '../utils/request';
import { isCustomNucleiResult, isHttpUrl, formatRiskPolicyLabel } from '../utils/nucleiHelpers';
import AuthenticatedImage from '../components/AuthenticatedImage.vue';
import AssetTimeCell from '../components/AssetTimeCell.vue';
import HttpStatusFilter from '../components/HttpStatusFilter.vue';
import { formatAssetFilterOperator, buildAssetFilterParams, buildAssetSortOrder, extractTableSortState } from '../utils/assetFilters';
import { message, Modal } from 'ant-design-vue';
import {
  ArrowLeftOutlined,
  FilterOutlined,
  DeleteOutlined,
  DownloadOutlined,
  BugOutlined,
  SearchOutlined,
  UndoOutlined,
  ExclamationCircleOutlined,
  CloseOutlined,
  FileTextOutlined
} from '@ant-design/icons-vue';
import CidrDetailModal from '../components/CidrDetailModal.vue';
import WihApiDetailsDrawer from '../components/WihApiDetailsDrawer.vue';
import SiteNoteCell from '../components/SiteNoteCell.vue';
import SiteNoteDrawer from '../components/SiteNoteDrawer.vue';
import BatchSiteNoteModal from '../components/BatchSiteNoteModal.vue';
import { applySiteNoteSummaryToList, applyBatchNoteSummariesToList } from '../utils/siteNotes';
import { isApiEndpointRecord } from '../utils/wihApi';
import EnterpriseTaskDetailPanel from '../components/EnterpriseTaskDetailPanel.vue';
import { formatTaskStatus, formatTaskStatusColor } from '../constants/taskStatus';
import { useSticky } from '../utils/useSticky';
import { useGlobalPageSize } from '../utils/useGlobalPageSize';
import { copyText as copyToClipboard } from '../utils/clipboard';
import {
  createTabStateCache,
  assetMutationVersion,
  notifyAssetMutated,
  createSelectionLabelTracker,
  getAssetRecordDisplayLabel,
  buildSelectionConfirmContent
} from '../utils/useTabStateCache';
import { formatGeo } from '../utils/formatGeo';

const { t: taskText, locale: taskLocale } = useI18n({ useScope: 'global' });

const wihApiDetailsOpen = ref(false);
const wihApiDetailsRecord = ref(null);
const showWihApiDetails = record => {
  if (!isApiEndpointRecord(record)) return;
  wihApiDetailsRecord.value = record;
  wihApiDetailsOpen.value = true;
};

// 更新差异弹窗状态
const diffModalVisible = ref(false);
const currentDiffData = ref({});

const openDiffModal = (record) => {
  currentDiffData.value = record.update_diff || {};
  diffModalVisible.value = true;
};

// 字段汉化映射
const fieldMap = {
  get status_code() { return taskText('tasks.statusCode'); },
  get title() { return taskText('tasks.title'); },
  get content_length() { return taskText('tasks.responseLength'); },
  get ip() { return taskText('tasks.ipAddress'); },
  get port() { return taskText('tasks.openPorts'); },
  get port_id() { return taskText('tasks.openPorts'); },
  get product() { return taskText('tasks.serviceProduct'); },
  get service_name() { return taskText('tasks.serviceName'); },
  get vul_name() { return taskText('tasks.vulnerabilityName'); },
  get vuln_name() { return taskText('tasks.vulnerabilityName'); },
  get vul_category() { return taskText('tasks.vulnerabilityCategory'); },
  get record() { return taskText('tasks.dnsRecord'); },
  get type() { return taskText('tasks.recordType'); },
  get url() { return taskText('tasks.link'); },
  get domain() { return taskText('tasks.domains'); },
  get os_info() { return taskText('tasks.operatingSystem'); },
  cdn_name: 'CDN',
};

const formatDiffValue = (val) => {
  if (val === null || val === undefined) return taskText('tasks.empty');
  let str = typeof val === 'object' ? JSON.stringify(val) : String(val);
  if (str.length > 30) {
    return taskText('tasks.longTextCollapsed');
  }
  return str;
};

const route = useRoute();
const router = useRouter();
const taskId = computed(() => (route.query?.task_id ? String(route.query.task_id) : ''));

const actionBarRef = ref(null);
const { stickyConfig } = useSticky(actionBarRef);

// 复制文字并提示 (复用 utils/clipboard 兼容非 HTTPS 环境)
const copyText = async (text, label = taskText('tasks.content')) => {
  if (!text) return;
  const ok = await copyToClipboard(text);
  if (ok) {
    message.success(taskText('tasks.copiedLabelToClipboard', { label: label }));
  } else {
    message.info(taskText('tasks.copyFailedPleaseSelectAndCopyManually'));
  }
};

// C段详情弹窗 (提取为组件)
const cipDetailModalVisible = ref(false);
const currentCidrRecord = ref(null);

const openCidrDetail = (record) => {
  currentCidrRecord.value = record;
  cipDetailModalVisible.value = true;
};

// 弹窗状态与方法
const fingerModalVisible = ref(false);
const currentFingerName = ref('');
const fingerModalData = ref([]);
const fingerModalLoading = ref(false);

const fingerModalColumns = [
  { get title() { return taskText('tasks.no'); }, key: 'index', width: 60, align: 'center' },
  { get title() { return taskText('tasks.websiteUrl'); }, key: 'site', width: 300 },
  { get title() { return taskText('tasks.title'); }, key: 'title', dataIndex: 'title', width: 200 },
  { get title() { return taskText('tasks.statusCode'); }, key: 'status_code', dataIndex: 'status_code', width: 100 }
];

const openFingerModal = async (fingerName) => {
  currentFingerName.value = fingerName;
  fingerModalVisible.value = true;
  fingerModalLoading.value = true;
  fingerModalData.value = [];
  try {
    const res = await request.get('/site/', {
      params: {
        task_id: taskId.value || undefined,
        finger: fingerName,
        page: 1,
        size: 100
      }
    });
    const rawItems = res.items || res.data?.items || [];
    const uniqueItems = [];
    const siteSet = new Set();
    for (const item of rawItems) {
      const siteUrl = item.site || item.url;
      if (!siteSet.has(siteUrl)) {
        siteSet.add(siteUrl);
        uniqueItems.push(item);
      }
    }
    fingerModalData.value = uniqueItems;
  } catch (error) {
    console.error('Fetch finger sites failed:', error);
    message.error(taskText('tasks.failedToLoadAssociatedWebsites'));
  } finally {
    fingerModalLoading.value = false;
  }
};

// 标签管理逻辑
const tagVisible = ref(false);
const tagSubmitLoading = ref(false);
const newTagValue = ref('');
const currentTagRecord = ref(null);

const openTagModal = (record) => {
  currentTagRecord.value = record;
  newTagValue.value = '';
  tagVisible.value = true;
};

const submitTag = async () => {
  if (!newTagValue.value.trim()) {
    return message.warning(taskText('tasks.tagNameCannotBeEmpty'));
  }
  tagSubmitLoading.value = true;
  try {
    const res = await request.post('/site/add_tag/', {
      _id: currentTagRecord.value._id || currentTagRecord.value.id,
      tag: newTagValue.value.trim()
    });
    if (res.code === 200) {
      message.success(taskText('tasks.tagAdded'));
      tagVisible.value = false;
      tabCache.invalidateMemoryCache(activeTab.value);
      fetchData(); // 重新加载数据
    } else {
      message.error(res.message || taskText('tasks.failedToAddTag'));
    }
  } catch (error) {
    message.error(taskText('tasks.requestFailed'));
  } finally {
    tagSubmitLoading.value = false;
  }
};

const handleDeleteTag = async (record, tag) => {
  const targetId = record._id || record.id;
  if (!targetId || !tag) return;
  try {
    const res = await request.post('/site/delete_tag/', {
      _id: targetId,
      tag: tag
    });
    if (res.code === 200) {
      message.success(taskText('tasks.removedTagTag', { tag: tag }));
      const currentTags = Array.isArray(record.tag) ? record.tag : (record.tag ? [record.tag] : (record.tags || []));
      record.tag = currentTags.filter(t => (typeof t === 'string' ? t : (t?.name || t?.tag_name)) !== tag);
      if (record.tags) {
        record.tags = record.tag;
      }
      if (tag === '入口') {
        record.is_entry = false;
        record.isEntry = false;
      }
      tabCache.invalidateMemoryCache(activeTab.value);
    } else {
      message.error(res.message || taskText('tasks.failedToDeleteTag'));
    }
  } catch (error) {
    message.error(taskText('tasks.requestFailed'));
  }
};

const targetName = ref(route.query?.targetName || '');
const displayTarget = computed(() => !taskId.value && targetName.value === '全局'
  ? taskText('tasks.globalTargets') : targetName.value || taskText('tasks.unknownTarget'));

const targetList = computed(() => {
  return String(targetName.value).split(/[,\s]+/).filter(Boolean);
});
const displayTitle = computed(() => {
  const list = targetList.value;
  if (list.length <= 1) return taskText('tasks.assetsRelatedToTarget', { target: displayTarget.value });
  return taskText('tasks.assetsRelatedToTargetAndOtherTargetsCount', { target: list[0], count: list.length });
});
const isEnterpriseTask = computed(() => {
  const t = route.query?.task_type;
  return t === 'tyc' || t === 'icp' || t === 'icp_enrich';
});
const handleBack = () => {
  if (isEnterpriseTask.value) {
    router.push({ path: '/taskList', query: { tab: 'enterprise' } });
  } else {
    router.push({ path: '/taskList', query: { tab: 'task' } });
  }
};
const taskStatus = ref('');
const isTaskRunning = computed(() => !!taskId.value && !['done', 'error', 'stop'].includes(taskStatus.value));
const isScopeTask = ref(false);
const isHydrating = ref(true);

const activeTab = ref('site');
const effectiveTab = computed(() => activeTab.value);

const getTaskServiceCount = () => {
  const svcCount = Number(queryCounts.service) || 0;
  return svcCount > 0 ? svcCount : (Number(queryCounts.npoc_service) || 0);
};

const formatServiceEndpoint = (record) => {
  const ip = record?.ip || record?.host || record?.service_info?.[0]?.ip;
  const port = record?.port_id ?? record?.port ?? record?.service_info?.[0]?.port_id;
  if (!ip) return '';
  return port != null && port !== '' ? `${ip}:${port}` : String(ip);
};

const isWebServiceRecord = (record) => {
  const sName = String(record?.service_name || record?.scheme || '').toLowerCase();
  if (sName.includes('http') || sName.includes('web')) return true;
  const p = Number(record?.port_id ?? record?.port ?? record?.service_info?.[0]?.port_id);
  return [80, 443, 8080, 8443, 8000, 8888].includes(p);
};

const getServiceEndpointUrl = (record) => {
  const sName = String(record?.service_name || record?.scheme || '').toLowerCase();
  const port = record?.port_id ?? record?.port ?? record?.service_info?.[0]?.port_id;
  const p = Number(port) || 80;
  const isHttps = sName.includes('https') || p === 443 || p === 8443;
  const scheme = isHttps ? 'https' : 'http';
  const ipStr = String(record?.ip || record?.host || record?.service_info?.[0]?.ip || '');
  const host = ipStr.includes(':') && !ipStr.startsWith('[') ? `[${ipStr}]` : ipStr;
  const portSuffix = port ? `:${port}` : '';
  return `${scheme}://${host}${portSuffix}`;
};

const getServiceSources = (record) => {
  if (Array.isArray(record?.sources) && record.sources.length) {
    return record.sources;
  }
  if (record?.scheme && !record?.service_name) {
    return ['npoc'];
  }
  return ['nmap'];
};
const loading = ref(false);
const dataSource = ref([]);

const terminalContainer = ref(null);
const pauseScroll = ref(false);

// 弹窗状态
const previewVisible = ref(false);
const previewImage = ref('');

const handlePreview = (url) => {
  previewImage.value = url;
  previewVisible.value = true;
};

// URL 数量解析
const queryCounts = reactive({
  site: 0,
  domain: 0,
  ip: 0,
  cert: 0,
  service: 0,
  fileleak: 0,
  url: 0,
  vuln: 0,
  npoc_service: 0,
  cip: 0,
  nuclei_result: 0,
  stat_finger: 0,
  wih: 0,
});

const syncQueryCounts = (q = route.query) => {
  queryCounts.site = Number(q?.site_cnt) || 0;
  queryCounts.domain = Number(q?.domain_cnt) || 0;
  queryCounts.ip = Number(q?.ip_cnt) || 0;
  queryCounts.cert = Number(q?.cert_cnt) || 0;
  queryCounts.service = Number(q?.service_cnt) || 0;
  queryCounts.fileleak = Number(q?.fileleak_cnt) || 0;
  queryCounts.url = Number(q?.url_cnt) || 0;
  queryCounts.vuln = Number(q?.vuln_cnt) || 0;
  queryCounts.npoc_service = Number(q?.npoc_service_cnt) || 0;
  queryCounts.cip = Number(q?.cip_cnt) || 0;
  queryCounts.nuclei_result = Number(q?.nuclei_result_cnt) || 0;
  queryCounts.stat_finger = Number(q?.stat_finger_cnt) || 0;
  queryCounts.wih = Number(q?.wih_cnt) || 0;
};
syncQueryCounts();

const selectedRowKeys = ref([]);
const selectionTracker = createSelectionLabelTracker();
const selectedSiteUrlMap = new Map();
const hasSelected = computed(() => selectedRowKeys.value.length > 0);
const rememberSiteSelectionUrls = (rows) => {
  if (effectiveTab.value !== 'site' || !Array.isArray(rows)) return;
  for (const row of rows) {
    const key = getAssetRowKey(row);
    const url = row?.site || row?.url || '';
    if (key != null && key !== '' && url) {
      selectedSiteUrlMap.set(String(key), String(url));
    }
  }
};
const onSelectChange = (keys, selectedRows) => {
  selectedRowKeys.value = keys;
  selectionTracker.syncSelection(
    keys,
    selectedRows,
    dataSource.value,
    getAssetRowKey,
    (row) => getAssetRecordDisplayLabel(effectiveTab.value, row)
  );
  if (effectiveTab.value === 'site') {
    rememberSiteSelectionUrls(dataSource.value);
    rememberSiteSelectionUrls(selectedRows);
    const keepSet = new Set((keys || []).map(k => String(k)));
    for (const key of Array.from(selectedSiteUrlMap.keys())) {
      if (!keepSet.has(key)) selectedSiteUrlMap.delete(key);
    }
  }
};
const clearSelection = () => {
  selectedRowKeys.value = [];
  selectionTracker.clear();
  selectedSiteUrlMap.clear();
};

// 站点时间线笔记状态与联动
const siteNoteDrawerOpen = ref(false);
const siteNoteDrawerSite = ref('');
const siteNoteDrawerTitle = ref('');
const siteNoteDrawerStatus = ref('');
const batchNoteModalOpen = ref(false);
const batchNoteSites = ref([]);

const openSiteNoteDrawer = (record) => {
  const siteUrl = record?.site || record?.url || '';
  if (!siteUrl) return;
  siteNoteDrawerSite.value = siteUrl;
  siteNoteDrawerTitle.value = record?.title || '';
  siteNoteDrawerStatus.value = record?.status ?? '';
  siteNoteDrawerOpen.value = true;
};

const handleSiteNoteUpdated = ({ siteKey, summary }) => {
  if (!siteKey || !summary) return;
  applySiteNoteSummaryToList(dataSource.value, siteKey, summary);
  tabCache.invalidateMemoryCache('site');
  notifyAssetMutated();
  lastObservedMutationVersion = assetMutationVersion.value;
  if (effectiveTab.value === 'site' && (searchForm.value?.has_note || searchForm.value?.note)) {
    fetchData();
  }
};

const openBatchNoteModal = () => {
  if (effectiveTab.value !== 'site' || !hasSelected.value) return;
  rememberSiteSelectionUrls(dataSource.value);
  const sites = selectedRowKeys.value
    .map(k => selectedSiteUrlMap.get(String(k)))
    .filter(Boolean);
  if (!sites.length) {
    message.warning(taskText('assets.noteNoValidSite'));
    return;
  }
  batchNoteSites.value = sites;
  batchNoteModalOpen.value = true;
};

const handleBatchNoteSubmitted = ({ summaries }) => {
  applyBatchNoteSummariesToList(dataSource.value, summaries);
  tabCache.invalidateMemoryCache('site');
  notifyAssetMutated();
  lastObservedMutationVersion = assetMutationVersion.value;
  clearSelection();
  if (effectiveTab.value === 'site' && (searchForm.value?.has_note || searchForm.value?.note)) {
    fetchData();
  }
};
let lastObservedMutationVersion = assetMutationVersion.value;

const searchForm = ref({});
const filterExpanded = ref(false);
const activeFilterCount = computed(() => {
  const fields = tabConfig[effectiveTab.value]?.searchFields;
  if (!Array.isArray(fields)) return 0;
  return fields.reduce((acc, f) => {
    const val = searchForm.value?.[f.key];
    const hasVal = Array.isArray(val) ? val.length > 0 : (val !== undefined && val !== null && val !== '');
    return acc + (hasVal ? 1 : 0);
  }, 0);
});
const visibleSearchFields = computed(() => (tabConfig[effectiveTab.value]?.searchFields || [])
  .filter(field => !field.scopeTaskOnly || !taskId.value || isScopeTask.value));
const globalPageSize = useGlobalPageSize(10);
const pagination = reactive({ current: 1, pageSize: globalPageSize.value, total: 0 });
let lastFetchedPage = 1;
let lastFetchedSize = globalPageSize.value;

watch(() => pagination.pageSize, (newSize) => {
  const target = Number(newSize) || 10;
  if (globalPageSize.value !== target) {
    globalPageSize.value = target;
  }
});

watch(globalPageSize, (newSize) => {
  const target = Number(newSize) || 10;
  if (pagination.pageSize !== target) {
    pagination.pageSize = target;
    tabCache.invalidateAllMemoryCaches();
    if (tabConfig[effectiveTab.value] && activeTab.value !== 'syslog') {
      fetchData();
    }
  }
});

// 💥 核心修改 3：在配置字典中加入 deleteUrl
const tabConfig = reactive({
  site: {
    url: '/site/',
    exportUrl: '/site/export/',
    get exportName() { return taskText('tasks.websites'); },
    deleteUrl: '/site/delete/',
    searchFields: [
      { get label() { return taskText('tasks.websites'); }, key: 'site', operator: '=' },
      { label: 'IP', key: 'ip', operator: '=' },
      { get label() { return taskText('tasks.title'); }, key: 'title', operator: '=' },
      { get label() { return taskText('tasks.webServer'); }, key: 'http_server', operator: '=' },
      { get label() { return taskText('tasks.statusCode'); }, key: 'status', type: 'httpStatus' },
      { get label() { return taskText('tasks.headers'); }, key: 'headers', operator: '=' },
      { get label() { return taskText('tasks.fingerprints'); }, key: 'finger', operator: '=' },
      { get label() { return taskText('tasks.faviconHash'); }, key: 'favicon.hash', operator: '=' },
      { get label() { return taskText('tasks.tags'); }, key: 'tag', operator: '=' },
      {
        get label() { return taskText('assets.noteStatus'); },
        key: 'has_note',
        type: 'select',
        options: [
          { get label() { return taskText('assets.hasNotesOption'); }, value: 'true' },
          { get label() { return taskText('assets.noNotesOption'); }, value: 'false' },
        ]
      },
      { get label() { return taskText('assets.noteKeyword'); }, key: 'note', operator: '=' },
      {
        get label() { return taskText('tasks.changeStatus'); },
        key: 'change_status',
        type: 'select',
        scopeTaskOnly: true,
        options: [
          { get label() { return taskText('tasks.added'); }, value: 'new' },
          { get label() { return taskText('tasks.updated'); }, value: 'update' },
        ]
      }
    ],
    cols: [
      { get title() { return taskText('tasks.no'); }, key: 'index', width: 60, align: 'center' },
      { get title() { return taskText('tasks.changeStatus'); }, key: 'change_status', width: 100, align: 'center' },
      { get title() { return taskText('tasks.websites'); }, key: 'site', width: 250 },
      { get title() { return taskText('tasks.statusCode'); }, dataIndex: 'status', key: 'status', width: 100, align: 'center' },
      { get title() { return taskText('tasks.title'); }, dataIndex: 'title', key: 'title', width: 200 },
      { get title() { return taskText('assets.siteNotes'); }, key: 'note', width: 220 },
      { get title() { return taskText('tasks.headers'); }, key: 'headers', width: 500 },
      { get title() { return taskText('tasks.fingerprints'); }, key: 'finger', width: 150 },
      { get title() { return taskText('tasks.discoveredAt'); }, dataIndex: 'save_date', key: 'save_date', width: 170, sorter: true },
      { get title() { return taskText('tasks.screenshot'); }, key: 'screenshot', width: 280 }
    ]
  },
  domain: {
    url: '/domain/',
    deleteUrl: '/domain/delete/',
    exportUrl: '/domain/export/',
    get exportName() { return taskText('tasks.subdomains'); },
    searchFields: [
      { get label() { return taskText('tasks.domains'); }, key: 'domain', operator: '=' },
      { get label() { return taskText('tasks.recordValue'); }, key: 'record', operator: '=' },
      { get label() { return taskText('tasks.type'); }, key: 'type', operator: '=' },
      { label: 'IP', key: 'ips', operator: '=' },
      { get label() { return taskText('tasks.source'); }, key: 'source', operator: '=' }
    ],
    cols: [
      { get title() { return taskText('tasks.no'); }, key: 'index', width: 60, align: 'center' },
      { get title() { return taskText('tasks.changeStatus'); }, key: 'change_status', width: 100, align: 'center' },
      { get title() { return taskText('tasks.domains'); }, dataIndex: 'domain', key: 'domain', width: 250 },
      { get title() { return taskText('tasks.dnsRecordType'); }, dataIndex: 'type', key: 'type', width: 120 },
      { get title() { return taskText('tasks.recordValue'); }, key: 'record', width: 300 },
      { get title() { return taskText('tasks.associatedIps'); }, key: 'ips', width: 250 },
      { get title() { return taskText('tasks.source'); }, dataIndex: 'source', key: 'source', width: 150 },
      { get title() { return taskText('tasks.discoveredAt'); }, dataIndex: 'save_date', key: 'save_date', width: 170, sorter: true }
    ]
  },
  ip: {
    url: '/ip/',
    deleteUrl: '/ip/delete/',
    exportUrl: '/ip/export/',
    get exportName() { return taskText('tasks.ipPorts'); },
    searchFields: [
      { label: 'IP', key: 'ip', operator: '=' },
      { get label() { return taskText('tasks.cClassNetworks'); }, key: 'c_segment', operator: '=' },
      { get label() { return taskText('tasks.port'); }, key: 'port_info.port_id', operator: '=' },
      { get label() { return taskText('tasks.operatingSystem'); }, key: 'os_info.name', operator: '=' },
      { get label() { return taskText('tasks.domains'); }, key: 'domain', operator: '=' },
      { label: 'CDN', key: 'cdn_name', operator: '=', get placeholder() { return taskText('tasks.enterACdnProviderOrOriginServer'); } },
      {
        get label() { return taskText('tasks.ipType'); },
        key: 'ip_type',
        operator: '=',
        type: 'select',
        options: [
          { get label() { return taskText('tasks.publicPublic'); }, value: 'PUBLIC' },
          { get label() { return taskText('tasks.privatePrivate'); }, value: 'PRIVATE' }
        ]
      }
    ],
    cols: [
      { get title() { return taskText('tasks.no'); }, key: 'index', width: 60, align: 'center' },
      { get title() { return taskText('tasks.changeStatus'); }, key: 'change_status', width: 100, align: 'center' },
      { title: 'IP', dataIndex: 'ip', key: 'ip', width: 160 },
      { get title() { return taskText('tasks.cClassNetworks'); }, dataIndex: 'c_segment', key: 'c_segment', width: 140 },
      { get title() { return taskText('tasks.operatingSystem'); }, key: 'os_info', width: 150 },
      { get title() { return taskText('tasks.openPorts'); }, key: 'port_info', width: 200 },
      { get title() { return taskText('tasks.associatedDomains'); }, key: 'domain', width: 250 },
      { get title() { return taskText('tasks.cdnStatus'); }, key: 'ip_cdn_tag', width: 150 },
      { get title() { return taskText('tasks.geoLocation'); }, key: 'geo_city', width: 180 },
      { title: 'AS', key: 'geo_asn', width: 280 },
      { get title() { return taskText('tasks.discoveredAt'); }, dataIndex: 'save_date', key: 'save_date', width: 170, sorter: true }
    ]
  },
  cert: {
    url: '/cert/',
    deleteUrl: '/cert/delete/',
    exportUrl: '/cert/export/',
    get exportName() { return taskText('tasks.sslCertificateInformation'); },
    searchFields: [
      { get label() { return taskText('tasks.ipFields'); }, key: 'ip', operator: '=' },
      { get label() { return taskText('tasks.issuer'); }, key: 'cert.issuer_dn', operator: '=' },
      { get label() { return taskText('tasks.subject'); }, key: 'cert.subject_dn', operator: '=' },
      { label: 'SHA-1', key: 'cert.fingerprint.sha1', operator: '=' },
      { get label() { return taskText('tasks.subjectAlternativeNames'); }, key: 'cert.extensions.subjectAltName', operator: '=' }
    ],
    cols: [
      { get title() { return taskText('tasks.no'); }, key: 'index', width: 60, align: 'center' },
      { get title() { return taskText('tasks.changeStatus'); }, key: 'change_status', width: 100, align: 'center' },
      { get title() { return taskText('tasks.host'); }, key: 'host', width: 180 },
      { get title() { return taskText('tasks.sslCertificateInformation'); }, key: 'cert_detail', width: 900 },
      { get title() { return taskText('tasks.discoveredAt'); }, dataIndex: 'save_date', key: 'save_date', width: 170, sorter: true }
    ]
  },
  service: {
    url: '/service/',
    deleteUrl: '/service/delete/',
    exportUrl: '/service/export/',
    get exportName() { return taskText('tasks.services'); },
    searchFields: [
      { get label() { return taskText('tasks.services'); }, key: 'service_name', operator: '=' },
      { label: 'IP', key: 'ip', operator: '=' },
      { get label() { return taskText('tasks.port'); }, key: 'port_id', operator: '=' },
      { get label() { return taskText('tasks.product'); }, key: 'product', operator: '=' },
      { get label() { return taskText('tasks.version'); }, key: 'version', operator: '=' },
      {
        get label() { return taskText('tasks.source'); },
        key: 'sources',
        operator: '=',
        type: 'select',
        options: [
          { label: 'Nmap', value: 'nmap' },
          { get label() { return taskText('tasks.pythonPluginServices'); }, value: 'npoc' }
        ]
      }
    ],
    cols: [
      { get title() { return taskText('tasks.no'); }, key: 'index', width: 60, align: 'center' },
      { get title() { return taskText('tasks.changeStatus'); }, key: 'change_status', width: 100, align: 'center' },
      { get title() { return taskText('tasks.services'); }, dataIndex: 'service_name', key: 'service_name', width: 140, align: 'center' },
      { get title() { return taskText('tasks.ipPort'); }, key: 'ip_port', width: 220 },
      { get title() { return taskText('tasks.product'); }, key: 'product', width: 220 },
      { get title() { return taskText('tasks.version'); }, key: 'version', width: 140 },
      { get title() { return taskText('tasks.source'); }, key: 'service_sources', width: 180 },
      { get title() { return taskText('tasks.discoveredAt'); }, dataIndex: 'save_date', key: 'save_date', width: 170, sorter: true }
    ]
  },
  fileleak: {
    url: '/fileleak/',
    deleteUrl: '/fileleak/delete/',
    searchFields: [
      { label: 'URL', key: 'url', operator: '=' },
      { get label() { return taskText('tasks.title'); }, key: 'title', operator: '=' },
      { get label() { return taskText('tasks.statusCode'); }, key: 'status_code', type: 'httpStatus' },
      { get label() { return taskText('tasks.bodyLength'); }, key: 'content_length', operator: '=' }
    ],
    cols: [
      { get title() { return taskText('tasks.no'); }, key: 'index', width: 60, align: 'center' },
      { get title() { return taskText('tasks.changeStatus'); }, key: 'change_status', width: 100, align: 'center' },
      { title: 'URL', key: 'fileleak_url', width: 500 },
      { get title() { return taskText('tasks.title'); }, dataIndex: 'title', key: 'title', width: 250 },
      { get title() { return taskText('tasks.statusCode'); }, dataIndex: 'status_code', key: 'status_code', width: 100, align: 'center' },
      { get title() { return taskText('tasks.bodyLength'); }, dataIndex: 'content_length', key: 'content_length', width: 120, align: 'center' },
      { get title() { return taskText('tasks.discoveredAt'); }, dataIndex: 'save_date', key: 'save_date', width: 170, sorter: true }
    ]
  },
  url: {
    // 任务视图查询任务结果集合；全局查看与同页其他页签一致，使用资产组集合。
    url: '/url/',
    globalUrl: '/asset_url/',
    deleteUrl: '/url/delete/',
    exportUrl: '/url/export/',
    get exportName() { return taskText('tasks.urls'); },
    searchFields: [
      { label: 'URL', key: 'url', operator: '=' },
      { get label() { return taskText('tasks.title'); }, key: 'title', operator: '=' },
      { get label() { return taskText('tasks.statusCode'); }, key: 'status_code', type: 'httpStatus' },
      {
        get label() { return taskText('tasks.bodyLength'); },
        key: 'content_length',
        operator: '等于',
        hasOperatorSelect: true,
        operators: ['等于', '大于', '小于']
      },
      {
        get label() { return taskText('tasks.source'); },
        key: 'source',
        type: 'select',
        options: [
          { get label() { return taskText('tasks.crawlerSiteSpider'); }, value: 'site_spider' },
          { get label() { return taskText('tasks.searchEngineSearchEngine'); }, value: 'search_engine' },
          { label: 'AlienVault', value: 'alienvault' },
          { label: 'WaybackMachine', value: 'waybackmachine' },
          { label: 'CommonCrawl', value: 'commoncrawl' },
          { get label() { return taskText('tasks.fuzzing'); }, value: 'fuzz' }
        ],
        operator: '='
      }
    ],
    cols: [
      { get title() { return taskText('tasks.no'); }, key: 'index', width: 60, align: 'center' },
      { get title() { return taskText('tasks.changeStatus'); }, key: 'change_status', width: 100, align: 'center' },
      { title: 'URL', key: 'url_link', width: 450 },
      { get title() { return taskText('tasks.title'); }, dataIndex: 'title', key: 'title', width: 200 },
      { get title() { return taskText('tasks.statusCode'); }, dataIndex: 'status_code', key: 'status_code', width: 100, align: 'center' },
      { get title() { return taskText('tasks.bodyLength'); }, dataIndex: 'content_length', key: 'content_length', width: 120, align: 'center' },
      { get title() { return taskText('tasks.source'); }, dataIndex: 'source', key: 'source', width: 150 },
      { get title() { return taskText('tasks.discoveredAt'); }, dataIndex: 'save_date', key: 'save_date', width: 170, sorter: true }
    ]
  },
  vuln: {
    url: '/vuln/',
    deleteUrl: '/vuln/delete/',
    searchFields: [
      { get label() { return taskText('tasks.vulnerabilityName'); }, key: 'vul_name', operator: '=' },
      { get label() { return taskText('tasks.category'); }, key: 'vul_category', operator: '=' },
      { get label() { return taskText('tasks.applicationName'); }, key: 'app_name', operator: '=' },
      { get label() { return taskText('tasks.target'); }, key: 'target', operator: '=' }
    ],
    cols: [
      { get title() { return taskText('tasks.no'); }, key: 'index', width: 60, align: 'center' },
      { get title() { return taskText('tasks.changeStatus'); }, key: 'change_status', width: 100, align: 'center' },
      { get title() { return taskText('tasks.vulnerabilityName'); }, dataIndex: 'vul_name', key: 'vul_name', width: 250 },
      { get title() { return taskText('tasks.category'); }, dataIndex: 'vul_category', key: 'vul_category', width: 120 },
      { get title() { return taskText('tasks.applicationName'); }, dataIndex: 'app_name', key: 'app_name', width: 150 },
      { get title() { return taskText('tasks.target'); }, dataIndex: 'target', key: 'target', width: 200 },
      { get title() { return taskText('tasks.credentials'); }, key: 'verify_data', width: 350 },
      { get title() { return taskText('tasks.discoveredAt'); }, dataIndex: 'save_date', key: 'save_date', width: 170, sorter: true }
    ]
  },
  npoc_service: {
    url: '/npoc_service/',
    deleteUrl: '/npoc_service/delete/',
    exportUrl: '/npoc_service/export/',
    get exportName() { return taskText('tasks.pythonPluginServices'); },
    searchFields: [
      { get label() { return taskText('tasks.protocol'); }, key: 'scheme', operator: '=' },
      { get label() { return taskText('tasks.host'); }, key: 'host', operator: '=' },
      { get label() { return taskText('tasks.port'); }, key: 'port', operator: '=' },
      { get label() { return taskText('tasks.target'); }, key: 'target', operator: '=' }
    ],
    cols: [
      { get title() { return taskText('tasks.no'); }, key: 'index', width: 60, align: 'center' },
      { get title() { return taskText('tasks.changeStatus'); }, key: 'change_status', width: 100, align: 'center' },
      { get title() { return taskText('tasks.protocol'); }, dataIndex: 'scheme', key: 'scheme', width: 150 },
      { get title() { return taskText('tasks.host'); }, dataIndex: 'host', key: 'host', width: 200 },
      { get title() { return taskText('tasks.port'); }, dataIndex: 'port', key: 'port', width: 100, align: 'center' },
      { get title() { return taskText('tasks.target'); }, dataIndex: 'target', key: 'target', width: 250 },
      { get title() { return taskText('tasks.discoveredAt'); }, dataIndex: 'save_date', key: 'save_date', width: 170, sorter: true }
    ]
  },
  cip: {
    url: '/cip/',
    globalUrl: '/asset_cip/',
    deleteUrl: '/cip/delete/',
    exportUrl: '/cip/export/',
    get exportName() { return taskText('tasks.cClassNetworks'); },
    searchFields: [
      { get label() { return taskText('tasks.cClassNetworks'); }, key: 'cidr_ip', operator: '=' }
    ],
    cols: [
      { get title() { return taskText('tasks.no'); }, key: 'index', width: 60, align: 'center' },
      { get title() { return taskText('tasks.changeStatus'); }, key: 'change_status', width: 100, align: 'center' },
      { get title() { return taskText('tasks.cClassNetworks'); }, dataIndex: 'cidr_ip', key: 'cidr_ip', width: 300 },
      { get title() { return taskText('tasks.ipCount'); }, key: 'ip_count_col', width: 150, align: 'center' },
      { get title() { return taskText('tasks.domainCount'); }, key: 'domain_count_col', width: 150, align: 'center' },
      { get title() { return taskText('tasks.discoveredAt'); }, dataIndex: 'save_date', key: 'save_date', width: 170, sorter: true }
    ]
  },
  nuclei_result: {
    url: '/nuclei_result/',
    deleteUrl: '/nuclei_result/delete/',
    searchFields: [
      { get label() { return taskText('tasks.templateId'); }, key: 'template_id', operator: '=' },
      {
        get label() { return taskText('tasks.nucleiTemplateSource'); },
        key: 'template_source',
        operator: '=',
        type: 'select',
        options: [
          { get label() { return taskText('tasks.nucleiSourceCustom'); }, value: 'custom' },
          { get label() { return taskText('tasks.nucleiSourceCommunity'); }, value: 'community' }
        ]
      },
      { get label() { return taskText('tasks.target'); }, key: 'target', operator: '=' },
      { get label() { return taskText('tasks.vulnerableUrl'); }, key: 'vuln_url', operator: '=' },
      { get label() { return taskText('tasks.vulnerabilityName'); }, key: 'vuln_name', operator: '=' }
    ],
    cols: [
      { get title() { return taskText('tasks.no'); }, key: 'index', width: 60, align: 'center' },
      { get title() { return taskText('tasks.changeStatus'); }, key: 'change_status', width: 100, align: 'center' },
      { get title() { return taskText('tasks.templateId'); }, dataIndex: 'template_id', key: 'template_id', width: 180 },
      { get title() { return taskText('tasks.target'); }, dataIndex: 'target', key: 'target', width: 200 },
      { get title() { return taskText('tasks.vulnerableUrl'); }, key: 'nuclei_vuln_url', width: 300 },
      { get title() { return taskText('tasks.vulnerabilityName'); }, dataIndex: 'vuln_name', key: 'vuln_name', width: 200 },
      { get title() { return taskText('tasks.severity'); }, dataIndex: 'vuln_severity', key: 'vuln_severity', width: 100, align: 'center' },
      { get title() { return taskText('tasks.discoveredAt'); }, dataIndex: 'save_date', key: 'save_date', width: 170, sorter: true },
      { get title() { return taskText('tasks.verificationCommand'); }, key: 'verify_command', width: 350 }
    ]
  },
  stat_finger: {
    url: '/stat_finger/',
    globalUrl: '/asset_stat_finger/',
    deleteUrl: '/stat_finger/delete/',
    get exportName() { return taskText('tasks.fingerprintStatistics'); },
    searchFields: [
      {
        get label() { return taskText('tasks.fingerprints'); },
        key: 'name',
        operator: '模糊匹配',
        hasOperatorSelect: true,
        operators: ['模糊匹配', '精确匹配']
      }
    ],
    cols: [
      { get title() { return taskText('tasks.no'); }, key: 'index', width: 80, align: 'center' },
      { get title() { return taskText('tasks.changeStatus'); }, key: 'change_status', width: 100, align: 'center' },
      { get title() { return taskText('tasks.fingerprints'); }, key: 'finger_name', width: 500 },
      { get title() { return taskText('tasks.count'); }, dataIndex: 'cnt', key: 'cnt', width: 200 },
      { get title() { return taskText('tasks.discoveredAt'); }, dataIndex: 'save_date', key: 'save_date', width: 170, sorter: true }
    ]
  },

  wih: {
    url: '/wih/',
    deleteUrl: '/wih/delete/',
    exportUrl: '/wih/export/',
    exportName: 'WIH',
    searchFields: [
      {
        get label() { return taskText('tasks.recordType'); },
        key: 'record_type',
        operator: '等于',
        hasOperatorSelect: true,
        operators: ['等于', '不等于']
      },
      { get label() { return taskText('tasks.content'); }, key: 'content', operator: '=' },
      { get label() { return taskText('tasks.sourceJs'); }, key: 'source', operator: '=' },
      { get label() { return taskText('tasks.sourceWebsite'); }, key: 'site', operator: '=' }
    ],
    cols: [
      { get title() { return taskText('tasks.no'); }, key: 'index', width: 60, align: 'center' },
      { get title() { return taskText('tasks.changeStatus'); }, key: 'change_status', width: 100, align: 'center' },
      { get title() { return taskText('tasks.recordType'); }, dataIndex: 'record_type', key: 'record_type', width: 120 },
      { get title() { return taskText('tasks.content'); }, dataIndex: 'content', key: 'content', width: 250 },
      { get title() { return taskText('tasks.sourceJs'); }, key: 'wih_source', width: 450 },
      { get title() { return taskText('tasks.sourceWebsite'); }, dataIndex: 'site', key: 'wih_site', width: 250 },
      { get title() { return taskText('tasks.discoveredAt'); }, dataIndex: 'save_date', key: 'save_date', width: 170, sorter: true }
    ]
  }
});

// 任务视图查询任务结果集合；全局查看与同页其他页签一致，使用资产组集合。
const resolveAssetEndpoint = (config) => (taskId.value ? config?.url : config?.globalUrl || config?.url);

// 仅任务详情上下文（存在 taskId）允许按维度发起批量删除；全局查看回退资产组集合只读展示。
const canDeleteAssets = computed(() => !!taskId.value && !!tabConfig[effectiveTab.value]?.deleteUrl);
const canSelectAssets = computed(() => canDeleteAssets.value);
const getAssetRowKey = (record) => record?._id || record?.id || record?.name || record?.cidr_ip;

const tabCache = createTabStateCache({
  getStorageKey: () => taskId.value ? `ARL_TASK_TAB_STATE_${taskId.value}` : 'ARL_TASK_TAB_STATE_GLOBAL',
  tabConfig,
  defaultTab: 'site',
  canUseMemoryCache: () => !isTaskRunning.value
});

const columns = ref(tabConfig.site.cols);
const sortState = reactive({ field: '', order: null });
const tableColumns = computed(() => (columns.value || []).map(col => {
  if (!col?.sorter) return col;
  const colField = col.key || col.dataIndex;
  return {
    ...col,
    get title() { return col.title; },
    sortOrder: sortState.field === colField ? sortState.order : null
  };
}));

// 加载数据 (兼容单任务与全局查看)
const fetchData = async (isPolling = false) => {
  const currentTaskId = taskId.value;
  // 🚨 核心修改 1：删除了 if (!taskId) return; 让全局查看也能放行！

  const config = tabConfig[effectiveTab.value];
  if (!config) {
    dataSource.value = [];
    return;
  }

  const currentReqTab = effectiveTab.value;
  if (!isPolling) {
    loading.value = true;
  }
  try {
    // 🚨 核心修改 2：动态拼装参数，有 taskId 才传
    const params = { page: pagination.current, size: pagination.pageSize };
    if (currentTaskId) {
      params.task_id = currentTaskId;
    }

    Object.assign(params, buildAssetFilterParams(searchForm.value, config.searchFields));
    const orderParam = typeof sortState !== 'undefined' && typeof buildAssetSortOrder === 'function'
      ? buildAssetSortOrder(sortState)
      : '';
    if (orderParam) {
      params.order = orderParam;
    }

    const res = await request.get(resolveAssetEndpoint(config), { params });
    // 竞态防御：若响应到达时 Tab 已切换，丢弃过期响应
    if (effectiveTab.value !== currentReqTab) return;

    if (res.code === 200) {
      const items = res.items || [];
      const total = res.total || 0;
      if (!isPolling && items.length === 0 && total > 0 && pagination.current > 1) {
        const clampedPage = Math.max(1, Math.ceil(total / pagination.pageSize));
        if (clampedPage !== pagination.current) {
          pagination.current = clampedPage;
          lastFetchedPage = clampedPage;
          tabCache.saveCurrentTab(effectiveTab.value, searchForm.value, clampedPage, typeof sortState !== 'undefined' ? { ...sortState } : undefined);
          return fetchData(isPolling);
        }
      }
      dataSource.value = items;
      pagination.total = total;
      selectionTracker.rememberRows(
        items,
        getAssetRowKey,
        (row) => getAssetRecordDisplayLabel(effectiveTab.value, row)
      );
      rememberSiteSelectionUrls(items);
      lastFetchedPage = pagination.current;
      lastFetchedSize = pagination.pageSize;
      tabCache.updateMemoryCache(effectiveTab.value, dataSource.value, pagination.total, pagination.pageSize);
      tabCache.saveCurrentTab(effectiveTab.value, searchForm.value, pagination.current, typeof sortState !== 'undefined' ? { ...sortState } : undefined);
    }
  } catch (error) {
    if (!isPolling && effectiveTab.value === currentReqTab) {
      message.error(taskText('tasks.failedToLoadAssetData'));
    }
  } finally {
    if (!isPolling && effectiveTab.value === currentReqTab) {
      loading.value = false;
    }
  }
};

// ==========================================
// 💥 导出站点：1:1 对齐导出纯文本文件流
// ==========================================
// ==========================================
// 💥 智能导出：自动识别当前 Tab 导出纯文本
// ==========================================
const handleExport = async () => {
  const config = tabConfig[effectiveTab.value];
  if (!config || !config.exportUrl) return;

  try {
    message.loading({ content: taskText('tasks.generatingTypeExport', { type: config.exportName }), key: 'export_data' });

    const params = { page: 1, size: 100000 };
    if (taskId.value) params.task_id = taskId.value;
    Object.assign(params, buildAssetFilterParams(searchForm.value, config.searchFields));

    const res = await request.get(config.exportUrl, {
      params,
      responseType: 'blob'
    });

    const isCert = effectiveTab.value === 'cert';
    const mimeType = isCert ? 'application/json;charset=utf-8' : 'text/plain;charset=utf-8';
    const ext = isCert ? 'json' : 'txt';

    const blob = new Blob([res], { type: mimeType });
    const downloadUrl = window.URL.createObjectURL(blob);

    const link = document.createElement('a');
    link.href = downloadUrl;
    link.download = `ARL_${effectiveTab.value}_Export_${taskId.value ? taskId.value.substring(0, 8) : 'Global'}.${ext}`;
    document.body.appendChild(link);
    link.click();

    document.body.removeChild(link);
    window.URL.revokeObjectURL(downloadUrl);

    message.success({ content: taskText('tasks.typeExportCompleted', { type: config.exportName }), key: 'export_data', duration: 2 });
  } catch (error) {
    console.error('导出异常:', error);
    message.error({ content: taskText('tasks.exportFailedCheckTheConsole'), key: 'export_data', duration: 2 });
  }
};

// 💥 核心修改 4：通用批量删除函数
// 💥 核心修复：增加 null/undefined 过滤机制
const handleBatchDelete = () => {
  if (!hasSelected.value) return;

  const validKeys = selectedRowKeys.value.filter(key => key != null && key !== '');
  if (validKeys.length === 0) {
    message.error(taskText('tasks.noDeletableAssetRecordsFoundRefreshThePage'));
    return;
  }
  if (validKeys.length > 500) {
    message.warning(taskText('assets.maxBatchDeleteLimitNotice'));
    return;
  }

  const currentTabKey = effectiveTab.value;
  const config = tabConfig[currentTabKey];
  if (!config || !canDeleteAssets.value) {
    message.warning(taskText('tasks.thisAssetTypeDoesNotSupportBatchDeletion'));
    return;
  }

  const targetLabels = selectionTracker.getLabels(validKeys);

  Modal.confirm({
    title: taskText('tasks.deleteSelectedRecords'),
    icon: createVNode(ExclamationCircleOutlined, { style: 'color: #ff4d4f;' }),
    width: 540,
    content: buildSelectionConfirmContent({
      alertType: 'warning',
      alertMessage: taskText('tasks.taskDeleteCascadeHint'),
      summary: taskText('tasks.deleteTheSelectedRecordsCountFromType', { count: validKeys.length, type: config.exportName || taskText('tasks.assets') }),
      listHeading: taskText('assets.selectedRecordsWillBeDeleted'),
      items: targetLabels,
      previewLimit: 20,
      expandText: (total) => taskText('assets.expandAllCount', { count: total }),
      collapseText: taskText('assets.collapseList'),
    }),
    okText: taskText('tasks.confirm'),
    okType: 'danger',
    cancelText: taskText('tasks.cancel'),
    onOk: async () => {
      try {
        const payload = {
          _id: validKeys,
          task_id: taskId.value,
          source_type: 'task',
        };
        if (currentTabKey === 'stat_finger') {
          payload.name = validKeys;
        }
        const res = await request.post(config.deleteUrl, payload);

        if (res.code === 200) {
          message.success(taskText('tasks.assetsDeletedCount', { count: validKeys.length }));
          if (dataSource.value.length <= validKeys.length && pagination.current > 1) {
            pagination.current -= 1;
          }
          clearSelection();
          tabCache.invalidateAllMemoryCaches();
          notifyAssetMutated();
          lastObservedMutationVersion = assetMutationVersion.value;
          fetchTaskStats();
          fetchData();
        } else {
          message.error(taskText('tasks.deletionFailed') + (res.message || taskText('tasks.unknownError')));
        }
      } catch (error) {
        console.error('批量删除异常:', error);
      }
    }
  });
};

const onSearch = () => {
  pagination.current = 1;
  tabCache.saveCurrentTab(effectiveTab.value, searchForm.value, 1, typeof sortState !== 'undefined' ? { ...sortState } : undefined);
  fetchData();
};

const resetSearch = () => {
  searchForm.value = {};
  if (typeof sortState !== 'undefined') {
    sortState.field = '';
    sortState.order = null;
  }
  tabCache.resetTabState(effectiveTab.value);
  pagination.current = 1;
  fetchData();
};

const handleTableSortChange = (_pag, _filters, sorter) => {
  const next = extractTableSortState(sorter, 'save_date');
  if (sortState.field === next.field && sortState.order === next.order) return;
  sortState.field = next.field;
  sortState.order = next.order;
  pagination.current = 1;
  lastFetchedPage = 1;
  tabCache.invalidateMemoryCache(effectiveTab.value);
  tabCache.saveCurrentTab(effectiveTab.value, searchForm.value, 1, { ...sortState });
  fetchData();
};

const handleTableChange = (page, pageSize) => {
  const targetSize = Number(pageSize) || Number(pagination.pageSize) || 10;
  const sizeChanged = targetSize !== lastFetchedSize;
  const targetPage = sizeChanged ? 1 : (Number(page) || 1);

  // 防御重复触发：只有在单页条数未变且目标页码与已拉取页码完全相同时才阻断
  if (!sizeChanged && targetPage === lastFetchedPage && targetSize === lastFetchedSize) {
    return;
  }

  lastFetchedPage = targetPage;
  lastFetchedSize = targetSize;

  pagination.current = targetPage;
  pagination.pageSize = targetSize;

  if (sizeChanged) {
    tabCache.invalidateAllMemoryCaches();
    globalPageSize.value = targetSize;
  }

  tabCache.saveCurrentTab(effectiveTab.value, searchForm.value, pagination.current);
  fetchData();
};

// 💡 独立任务日志状态与拉取机制 (与通用资产表格及 pagination 彻底解耦，防止污染全局分页)
const syslogList = ref([]);
const syslogLoading = ref(false);
let syslogTimer = null;

const fetchSyslog = async (isPolling = false) => {
  const currentTaskId = taskId.value;
  if (!currentTaskId) return;
  try {
    if (!isPolling) syslogLoading.value = true;
    const res = await request.get('/syslog/', {
      params: {
        task_id: currentTaskId,
        size: 5000,
        order: 'create_time',
        _t: Date.now()
      }
    });
    if (activeTab.value !== 'syslog') return;
    if (res.code === 200) {
      syslogList.value = res.items || [];
      if (!pauseScroll.value) {
        nextTick(() => {
          if (terminalContainer.value) {
            terminalContainer.value.scrollTop = terminalContainer.value.scrollHeight;
          }
        });
      }
    }
  } catch (error) {
    if (!isPolling) {
      message.error(taskText('tasks.failedToLoadTaskLogs'));
    }
  } finally {
    if (!isPolling) {
      syslogLoading.value = false;
    }
  }
};

const startSyslogTimer = () => {
  if (syslogTimer) clearInterval(syslogTimer);
  fetchSyslog();
  syslogTimer = setInterval(() => {
    fetchSyslog(true);
  }, 5000); // 每 5 秒拉取一次最新日志
};

const stopSyslogTimer = () => {
  if (syslogTimer) {
    clearInterval(syslogTimer);
    syslogTimer = null;
  }
};

// 💡 新增：全局任务状态轮询，用于实时更新 Tab 栏计数值
let taskStatusTimer = null;

const fetchTaskStats = async () => {
  const currentTaskId = taskId.value;
  if (!currentTaskId) return;
  try {
    const res = await request.get('/task/', { params: { _id: currentTaskId } });
    if (res.code === 200 && taskId.value === currentTaskId) {
      const current = res.items?.[0];
      isScopeTask.value = !!(current?.options?.scope_id || current?.scope_id);
    }
    if (res.code === 200 && res.data && res.data.items && res.data.items.length > 0) {
      const task = res.data.items[0];
      const stat = task.statistic || {};
      queryCounts.site = stat.site_cnt ?? task.site_cnt ?? 0;
      queryCounts.domain = stat.domain_cnt ?? task.domain_cnt ?? 0;
      queryCounts.ip = stat.ip_cnt ?? task.ip_cnt ?? 0;
      queryCounts.cert = stat.cert_cnt ?? task.cert_cnt ?? 0;
      queryCounts.service = stat.service_cnt ?? task.service_cnt ?? 0;
      queryCounts.fileleak = stat.fileleak_cnt ?? task.fileleak_cnt ?? 0;
      queryCounts.url = stat.url_cnt ?? task.url_cnt ?? 0;
      queryCounts.vuln = stat.vuln_cnt ?? task.vuln_cnt ?? 0;
      queryCounts.npoc_service = stat.npoc_service_cnt ?? task.npoc_service_cnt ?? 0;
      queryCounts.cip = stat.cip_cnt ?? task.cip_cnt ?? 0;
      queryCounts.nuclei_result = stat.nuclei_result_cnt ?? task.nuclei_result_cnt ?? 0;
      queryCounts.stat_finger = stat.stat_finger_cnt ?? task.stat_finger_cnt ?? 0;
      queryCounts.wih = stat.wih_cnt ?? task.wih_cnt ?? 0;

      const previousStatus = taskStatus.value;
      taskStatus.value = task.status || '';

      // 如果任务刚变为结束状态，停止轮询，失效旧缓存并自动拉取最新完成数据
      if (task.status === 'done' || task.status === 'error' || task.status === 'stop') {
        stopTaskStatusTimer();
        if (previousStatus && !['done', 'error', 'stop'].includes(previousStatus)) {
          tabCache.invalidateAllMemoryCaches();
          if (activeTab.value !== 'syslog') {
            fetchData();
          }
        }
      }
    }
  } catch (err) {
    console.error('拉取任务全局状态失败:', err);
  }
};

const startTaskStatusTimer = () => {
  if (!taskId.value) return;
  if (taskStatusTimer) clearInterval(taskStatusTimer);
  fetchTaskStats(); // 初始拉取一次
  taskStatusTimer = setInterval(() => {
    fetchTaskStats();
  }, 5000); // 每 5 秒更新一次导航栏计数
};

const stopTaskStatusTimer = () => {
  if (taskStatusTimer) {
    clearInterval(taskStatusTimer);
    taskStatusTimer = null;
  }
};

watch(activeTab, (newVal, oldVal) => {
  if (oldVal === 'syslog') {
    stopSyslogTimer();
  } else if (oldVal && tabConfig[oldVal] && !isHydrating.value) {
    tabCache.saveCurrentTab(oldVal, searchForm.value, pagination.current, { ...sortState });
  }

  if (newVal === 'syslog') {
    stopSyslogTimer();
    startSyslogTimer();
  } else if (tabConfig[newVal]) {
    stopSyslogTimer();
    columns.value = tabConfig[newVal].cols;
    clearSelection();

    // 恢复新选项卡的搜索表单、操作符、排序与页码
    searchForm.value = tabCache.getTabSearchForm(newVal);
    tabCache.applyTabOperators(newVal);
    const savedSort = tabCache.getTabSort(newVal);
    sortState.field = savedSort.field;
    sortState.order = savedSort.order;
    pagination.current = tabCache.getTabPage(newVal) || 1;

    // 检查内存数据缓存（传入 pagination.pageSize 进行容量匹配校验）
    const cached = tabCache.getMemoryCache(newVal, pagination.pageSize);
    if (cached) {
      dataSource.value = cached.dataSource;
      pagination.total = cached.total;
      lastFetchedPage = pagination.current;
      lastFetchedSize = pagination.pageSize;
    } else {
      fetchData();
    }
  } else {
    stopSyslogTimer();
    dataSource.value = [];
    columns.value = [];
  }
});

const loadedTaskId = ref('');

const reloadTaskData = () => {
  stopSyslogTimer();
  stopTaskStatusTimer();

  loadedTaskId.value = taskId.value;
  targetName.value = route.query?.targetName || '';
  syncQueryCounts(route.query);
  taskStatus.value = '';
  isScopeTask.value = false;
  dataSource.value = [];
  clearSelection();

  let restoredTab = tabCache.init();
  if (restoredTab === 'npoc_service') {
    restoredTab = 'service';
  }
  if (restoredTab && tabConfig[restoredTab] && restoredTab !== activeTab.value) {
    activeTab.value = restoredTab;
    nextTick(() => {
      isHydrating.value = false;
    });
  } else {
    if (activeTab.value === 'syslog') {
      startSyslogTimer();
    } else if (tabConfig[effectiveTab.value]) {
      columns.value = tabConfig[effectiveTab.value].cols;
      searchForm.value = tabCache.getTabSearchForm(effectiveTab.value);
      tabCache.applyTabOperators(effectiveTab.value);
      const savedSort = tabCache.getTabSort(effectiveTab.value);
      sortState.field = savedSort.field;
      sortState.order = savedSort.order;
      pagination.current = tabCache.getTabPage(effectiveTab.value) || 1;

      const cached = tabCache.getMemoryCache(effectiveTab.value, pagination.pageSize);
      if (cached) {
        dataSource.value = cached.dataSource;
        pagination.total = cached.total;
        lastFetchedPage = pagination.current;
        lastFetchedSize = pagination.pageSize;
      } else {
        fetchData();
      }
    }
    nextTick(() => {
      isHydrating.value = false;
    });
  }
  startTaskStatusTimer();
};

watch(() => [taskId.value, isEnterpriseTask.value], ([newId, isEnterprise]) => {
  if (!route.path.startsWith('/taskList/taskDetail')) return;
  if (isEnterprise) return;
  reloadTaskData();
});

onMounted(() => {
  if (isEnterpriseTask.value) {
    return;
  }
  reloadTaskData();
});

onUnmounted(() => {
  stopSyslogTimer();
  stopTaskStatusTimer();
});

// ==========================================
// 💥 风险任务下发：生成临时集合、拉取策略、下发任务
// ==========================================
const riskVisible = ref(false);
const riskSubmitLoading = ref(false);
const policyOptions = ref([]);
const riskForm = reactive({ policy_id: undefined, name: '' });
const targetCount = ref(0);
const currentResultSetId = ref('');

// 1. 打开弹窗
const openRiskModal = async () => {
  targetCount.value = hasSelected.value ? selectedRowKeys.value.length : pagination.total;
  if (targetCount.value === 0) {
    message.warning(taskText('tasks.noAssetTargetsAreAvailableForScanning'));
    return;
  }

  const selectedIds = hasSelected.value ? selectedRowKeys.value.filter(k => k != null && k !== '') : [];
  if (selectedIds.length > 500) {
    message.warning(taskText('assets.maxBatchDeleteLimitNotice'));
    return;
  }

  riskForm.policy_id = undefined;
  riskForm.name = '';
  currentResultSetId.value = '';

  message.loading({ content: taskText('tasks.preparingAssetsAndLoadingPolicies'), key: 'risk_prepare' });

  try {
    const policyPromise = request.get('/policy/', { params: { size: 1000 } });

    let resultSetPromise;
    if (selectedIds.length > 0) {
      const payload = { _id: selectedIds };
      if (taskId.value) payload.task_id = taskId.value;
      resultSetPromise = request.post('/site/save_result_set/', payload);
    } else {
      const setParams = {};
      if (taskId.value) setParams.task_id = taskId.value;
      Object.assign(setParams, buildAssetFilterParams(searchForm.value, tabConfig[effectiveTab.value].searchFields));
      resultSetPromise = request.get('/site/save_result_set/', { params: setParams });
    }

    const [policyRes, resultSetRes] = await Promise.all([policyPromise, resultSetPromise]);

    if (policyRes.code === 200) {
      policyOptions.value = (policyRes.items || []).map(item => ({
        value: item._id,
        label: formatRiskPolicyLabel(item, taskText)
      }));
    }

    if (resultSetRes.code !== 200 || !resultSetRes.data?.result_set_id) {
      message.error({ content: resultSetRes.message || taskText('tasks.failedToPrepareDataCheckTheConsole'), key: 'risk_prepare', duration: 2 });
      return;
    }

    currentResultSetId.value = resultSetRes.data.result_set_id;
    if (resultSetRes.data.result_total !== undefined) {
      targetCount.value = resultSetRes.data.result_total;
    }

    message.success({ content: taskText('tasks.dataIsReady'), key: 'risk_prepare', duration: 2 });
    riskVisible.value = true;
  } catch (error) {
    console.error('准备风险任务异常:', error);
    message.error({ content: taskText('tasks.failedToPrepareDataCheckTheConsole'), key: 'risk_prepare', duration: 2 });
  }
};

// 2. 监听下拉框选择，自动拼装任务名称
const handlePolicyChange = (val, option) => {
  if (option) {
    riskForm.name = `风险巡航任务-${option.label}`;
  }
};

// 3. 确定下发任务
const submitRiskTask = async () => {
  if (!riskForm.policy_id || !riskForm.name) {
    message.warning(taskText('tasks.selectAPolicyAndEnterATaskName'));
    return;
  }
  if (!currentResultSetId.value) {
    message.error(taskText('tasks.assetSetIdIsUnavailableCloseTheDialog'));
    return;
  }

  riskSubmitLoading.value = true;
  try {
    const res = await request.post('/task/policy/', {
      name: riskForm.name,
      task_tag: 'risk_cruising',
      target: '',
      policy_id: riskForm.policy_id,
      result_set_id: currentResultSetId.value
    });

    if (res.code === 200) {
      message.success(taskText('tasks.riskScanningTaskCreated'));
      riskVisible.value = false;
      clearSelection();
    } else {
      message.error(taskText('tasks.failedToCreateTaskLabel') + (res.message || taskText('tasks.unknownError')));
    }
  } catch (error) {
    message.error(taskText('tasks.networkRequestFailed'));
  } finally {
    riskSubmitLoading.value = false;
  }
};

onActivated(() => {
  if (isEnterpriseTask.value) return;
  const mutated = assetMutationVersion.value !== lastObservedMutationVersion;
  if (mutated) {
    lastObservedMutationVersion = assetMutationVersion.value;
    tabCache.invalidateAllMemoryCaches();
    clearSelection();
  }
  if (loadedTaskId.value !== taskId.value) {
    reloadTaskData();
  } else {
    if (mutated) {
      fetchTaskStats();
      if (activeTab.value !== 'syslog') {
        fetchData();
      }
    }
    if (activeTab.value === 'syslog') {
      startSyslogTimer();
    }
    startTaskStatusTimer();
  }
});

onDeactivated(() => {
  stopSyslogTimer();
  stopTaskStatusTimer();
  diffModalVisible.value = false;
  cipDetailModalVisible.value = false;
  fingerModalVisible.value = false;
  tagVisible.value = false;
  previewVisible.value = false;
  riskVisible.value = false;
});
</script>

<style scoped>
.wih-api-content { display: flex; flex-direction: column; gap: 4px; overflow-wrap: anywhere; }
.wih-api-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 4px; }

.task-detail-tabs :deep(.ant-tabs-nav) { margin-bottom: 10px; }
.task-detail-tabs.is-log-tab :deep(.ant-tabs-nav) { margin-bottom: 0; }
.task-detail-toolbar { padding-top: 2px; }
.task-operator-box {
  display: flex;
  align-items: center;
  border: 1px solid var(--arl-border-color);
  border-radius: 6px;
  background: var(--arl-bg-white);
  overflow: hidden;
  height: 24px;
}

.task-option-heading { font-weight: 600; font-size: 13px; color: var(--arl-text-color); }
.task-clickable { cursor: pointer; }
.task-field-hint { color: var(--arl-text-color); opacity: 0.45; margin-top: 2px; }
.task-section-heading { font-weight: 600; font-size: 14px; margin-bottom: 12px; }
.task-option-label { width: 120px; text-align: right; margin-right: 12px; font-weight: 500; }
.task-option-value { flex: 1; color: var(--arl-text-color); }
.task-rule-heading { margin-bottom: 8px; font-weight: bold; color: var(--arl-text-color); border-bottom: 1px solid var(--arl-border-color); padding-bottom: 4px; }
.task-empty-hint { color: #8c8c8c; font-style: italic; }
.task-details-toggle { display: block; margin-top: 12px; text-align: center; cursor: pointer; border-top: 1px dashed var(--arl-border-color); padding-top: 8px; }
.task-help { cursor: help; }
.task-icon-action { padding: 0; }
.task-log-empty { color: rgba(255,255,255,0.45); font-style: italic; }
.task-diff-heading { font-weight: bold; font-size: 14px; margin-bottom: 8px; border-bottom: 1px solid var(--arl-border-color); padding-bottom: 4px; }
.task-diff-caption { font-weight: bold; margin-bottom: 4px; }
.task-diff-before { white-space: pre-wrap; background: rgba(255, 77, 79, 0.1); padding: 8px; border-radius: 4px; }
.task-diff-after { white-space: pre-wrap; background: rgba(82, 196, 26, 0.1); padding: 8px; border-radius: 4px; }

.task-risk-form { margin-top: 20px; }
.task-site-count :deep(.ant-badge-count) { background-color: var(--arl-theme-color); color: #fff; cursor: pointer; border-radius: 4px; padding: 0 6px; font-size: 12px; }

.site-header { line-height: 1.5; word-break: break-all; }
.site-img { width: 16px; height: 16px; margin-right: 8px; vertical-align: middle; }
.site-word { color: var(--arl-text-color); opacity: 0.45; font-size: 12px; margin: 4px 0; }
/* "添加标签" 按钮样式 (灰色虚线框) */
.add-tag {
  color: var(--arl-text-color);
  cursor: pointer;
  font-size: 12px;
  margin-left: 8px;
  border: 1px dashed var(--arl-border-color);
  padding: 0 7px;
  border-radius: 2px;
  background: var(--arl-bg-light);
  transition: all 0.3s;
}
.add-tag:hover {
  color: var(--arl-theme-text);
  border-color: var(--arl-theme-color);
}
.mt5 { margin-top: 5px; }

/* ================= Headers 样式 ================= */
.scroll-x {
  background: var(--arl-bg-subtle);
  border: 1px solid var(--arl-border-color);
  border-radius: 4px;
  padding: 5px 8px;
  width: 100%;
  max-width: 440px;
  max-height: 85px;
  overflow: auto;
  box-sizing: content-box;
}

.scroll-x pre {
  margin: 0;
  padding: 0;
  background-color: transparent;
  border: none;
  font-family: var(--arl-font-mono);
  font-size: 11px;
  line-height: 17px;
  color: var(--arl-text-color);
  opacity: 0.82;
  white-space: pre;
  word-wrap: normal;
}

.scroll-x::-webkit-scrollbar {
  width: 4px;
  height: 4px;
}
.scroll-x::-webkit-scrollbar-track {
  background: transparent;
}
.scroll-x::-webkit-scrollbar-thumb {
  background-color: rgba(144, 147, 153, 0.3);
  border-radius: 4px;
}
.scroll-x::-webkit-scrollbar-thumb:hover {
  background-color: rgba(144, 147, 153, 0.6);
}

/* ================= 6. 站点列细节补充 ================= */
/* Favicon Hash 次级文本与紧凑间距样式 */
/* 修复 Favicon Hash 发虚的问题：恢复原版字号和深色 */
.site-word {
  color: var(--arl-text-color) !important; /* 恢复为标准的深黑色，去掉导致发虚的浅灰 */
  font-size: 14px !important;            /* 恢复标准字号，不缩小 */
  margin-top: 4px;
  margin-bottom: 0;
  line-height: 1.5;
}
</style>
