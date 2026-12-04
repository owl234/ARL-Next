<template>
  <div :class="['asset-search-page', 'arl-page-container', { 'is-virtual-mode': pagination.pageSize >= 100 }]">

    <div ref="actionBarRef" class="arl-hero-card">
      <div class="scope-hint-line">
        <span class="scope-hint-tag">{{ assetText('assets.allAssets') }}</span>
        <span>{{ assetText('assets.statisticsAndSearchesCoverAllAssetsAcrossAll') }}</span>
      </div>
      <a-tabs v-model:activeKey="activeTab" type="card" size="small" class="arl-detail-tabs asm-tabs-nav">
        <a-tab-pane v-for="t in assetTabList" :key="t.key">
          <template #tab>
            <span class="asm-tab-item">
              <span>{{ t.label }}</span>
              <span
                v-if="getOverviewTabCount(t.key) !== undefined"
                class="asm-tab-badge"
                :class="{ 'has-data': (getOverviewTabCount(t.key) || 0) > 0 }"
              >{{ getOverviewTabCount(t.key) === null ? '-' : getOverviewTabCount(t.key) }}</span>
            </span>
          </template>
        </a-tab-pane>
      </a-tabs>

      <!-- 资产列表检索与操作工具栏 (上下分层：业务操作行 + 紧凑折叠栅格卡片) -->
      <div class="asm-toolbar-container">
        <div class="toolbar-row">
          <div class="toolbar-left">
            <span class="toolbar-title-text">{{ assetText('assets.categoryHeading', { category: currentTabLabel }) }}</span>
            <span class="toolbar-meta-count">
              {{ assetText('assets.recordCount', { count: pagination.total || 0 }) }}
            </span>
          </div>

          <div class="toolbar-right">
            <a-button
              v-if="tabConfig[effectiveTab]?.deleteUrl"
              danger
              size="small"
              :disabled="!hasSelected"
              @click="handleBatchDelete"
            >
              <template #icon><delete-outlined /></template>
              {{ hasSelected ? assetText('assets.batchDeleteCount', { count: selectedRowKeys.length }) : assetText('tasks.deleteSelected') }}
            </a-button>

            <a-button v-if="hasSelected" size="small" @click="clearSelection">
              {{ assetText('tasks.clearSelection') }}
            </a-button>

            <a-button v-if="tabConfig[effectiveTab]?.exportName" size="small" @click="handleExport">
              <template #icon><download-outlined /></template>
              {{ assetText('tasks.exportAssetType', { type: tabConfig[effectiveTab].exportName }) }}
            </a-button>

            <a-button v-if="activeTab === 'site'" type="primary" size="small" @click="openRiskModal">
              <template #icon><thunderbolt-outlined /></template>
              {{ assetText('tasks.createRiskScanningTask') }}
            </a-button>

            <!-- 高级筛选折叠展开切换按钮 -->
            <a-button
              v-if="tabConfig[effectiveTab]?.searchFields?.length"
              size="small"
              :type="isAdvancedFilterOpen ? 'primary' : 'default'"
              :ghost="isAdvancedFilterOpen"
              @click="isAdvancedFilterOpen = !isAdvancedFilterOpen"
            >
              <template #icon><filter-outlined /></template>
              {{ isAdvancedFilterOpen ? assetText('tasks.hideFilters') : assetText('tasks.advancedFilters') }}
              <a-badge
                v-if="activeFilterCount > 0"
                :count="activeFilterCount"
                :number-style="{ backgroundColor: 'var(--arl-theme-color)', marginLeft: '4px', fontSize: '10px' }"
              />
              <down-outlined v-if="!isAdvancedFilterOpen" style="font-size: 10px; margin-left: 2px;" />
              <up-outlined v-else style="font-size: 10px; margin-left: 2px;" />
            </a-button>
          </div>
        </div>

        <!-- 可折叠展开的紧凑多字段栅格筛选卡片 -->
        <transition name="fade-slide">
          <div v-show="isAdvancedFilterOpen" v-if="tabConfig[effectiveTab]?.searchFields?.length" class="asm-filter-card">
            <a-form :label-wrap="true" :model="searchForm" class="filter-grid-form">
              <a-row :gutter="[12, 6]">
                <a-col
                  v-for="field in tabConfig[effectiveTab].searchFields.filter(f => !f.hidden)"
                  :key="field.key"
                  :xs="24" :sm="12" :md="assetLocale !== 'zh-CN' ? 12 : 8" :lg="assetLocale !== 'zh-CN' ? 8 : 6"
                >
                  <div class="filter-field-cell">
                    <span class="filter-field-label" :class="{ 'filter-field-label-wide': assetLocale !== 'zh-CN' }" :title="field.label">{{ field.label }}</span>
                    <div class="filter-field-widget">
                      <!-- HTTP 状态码选择 -->
                      <HttpStatusFilter
                        v-if="field.type === 'httpStatus'"
                        v-model:value="searchForm[field.key]"
                        size="small"
                        @change="onSearch"
                      />

                      <!-- 下拉选择 -->
                      <a-select
                        v-else-if="field.type === 'select'"
                        v-model:value="searchForm[field.key]"
                        :placeholder="assetText('tasks.selectField', { field: field.label })"
                        style="width: 100%;"
                        size="small"
                        allowClear
                        @change="onSearch"
                      >
                        <a-select-option v-for="opt in field.options" :key="opt.value" :value="opt.value">
                          {{ opt.label }}
                        </a-select-option>
                      </a-select>

                      <!-- 日期区间选择 -->
                      <a-range-picker
                        v-else-if="field.type === 'dateRange'"
                        v-model:value="searchForm[field.key]"
                        :placeholder="[assetText('tasks.startDate'), assetText('tasks.endDate')]"
                        style="width: 100%;"
                        size="small"
                        @change="onSearch"
                      />

                      <!-- 组合操作符输入框 (如 模糊匹配/精确匹配、等于/大于/小于) -->
                      <div
                        v-else-if="field.hasOperatorSelect"
                        class="filter-operator-box"
                      >
                        <template v-if="field.type === 'select'">
                          <a-select
                            v-model:value="searchForm[field.key]"
                            :placeholder="assetText('tasks.selectField', { field: field.label })"
                            :bordered="false"
                            size="small"
                            class="operator-text-input"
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
                            :placeholder="field.placeholder || assetText('tasks.enterField', { field: field.label })"
                            :bordered="false"
                            size="small"
                            class="operator-text-input"
                            allowClear
                            @pressEnter="onSearch"
                          >
                            <template #suffix>
                              <search-outlined class="filter-search-icon" @click="onSearch" />
                            </template>
                          </a-input>
                        </template>
                        <div class="operator-divider"></div>
                        <a-select
                          v-model:value="field.operator"
                          :bordered="false"
                          size="small"
                          class="operator-op-select" :class="{ 'operator-op-select-wide': assetLocale !== 'zh-CN' }"
                          @change="onSearch"
                        >
                          <a-select-option v-for="op in field.operators" :key="op" :value="op">{{ formatAssetFilterOperator(op) }}</a-select-option>
                        </a-select>
                      </div>

                      <!-- 普通文本输入框 -->
                      <a-input
                        v-else
                        v-model:value="searchForm[field.key]"
                        :placeholder="field.placeholder || assetText('tasks.enterField', { field: field.label })"
                        style="width: 100%;"
                        size="small"
                        allowClear
                        @pressEnter="onSearch"
                      >
                        <template #suffix>
                          <search-outlined class="filter-search-icon" @click="onSearch" />
                        </template>
                      </a-input>
                    </div>
                  </div>
                </a-col>
              </a-row>

              <!-- 底部操作与状态条 -->
              <div class="filter-footer-row">
                <div class="filter-badge-status">
                  <template v-if="activeFilterCount > 0">
                    <span class="active-indicator-dot"></span>
                    <span>{{ assetText('assets.filtersApplied', { count: activeFilterCount }) }}</span>
                  </template>
                  <span v-else class="filter-idle-text">{{ assetText('assets.pressEnterOrClickTheSearchIconTo') }}</span>
                </div>
                <div class="filter-action-btns">
                  <a-button size="small" @click="resetSearch">
                    <template #icon><undo-outlined /></template>
                    {{ assetText('assets.reset') }}
                  </a-button>
                  <a-button type="primary" size="small" @click="onSearch">
                    <template #icon><search-outlined /></template>
                    {{ assetText('tasks.search') }}
                  </a-button>
                </div>
              </div>
            </a-form>
          </div>
        </transition>
      </div>
    </div>

    <a-table :sticky="pagination.pageSize >= 100 ? false : stickyConfig"
        :loading="loading"
        :dataSource="dataSource"
        :columns="tableColumns"
        :pagination="false"
        :scroll="pagination.pageSize >= 100 ? { y: tableScrollY, x: 'max-content' } : { x: 'max-content' }"
        :virtual="pagination.pageSize >= 100"
        size="small"
        :rowKey="getAssetRowKey"
        :row-selection="tabConfig[effectiveTab]?.deleteUrl ? { selectedRowKeys: selectedRowKeys, onChange: onSelectChange, preserveSelectedRowKeys: true } : null"
        @change="handleTableSortChange"
    >
            <template #bodyCell="{ column, record, index }">
        <template v-if="column.key === 'index'">
          <a style="">{{ (pagination.current - 1) * pagination.pageSize + index + 1 }}</a>
        </template>
<!--表格-站点列-->
        <template v-else-if="column.key === 'site'">
          <div class="site-header">
            <a :href="record.site || record.url" target="_blank" style="font-weight: 500;">
              <img v-if="record.favicon && record.favicon.data" :src="`data:image/png;base64,${record.favicon.data}`" class="site-img" />
              <img v-else-if="typeof record.favicon === 'string'" :src="`data:image/png;base64,${record.favicon}`" class="site-img" />

              {{ record.site || record.url }}
            </a>

            <p v-if="record.favicon && record.favicon.hash" class="site-word">{{ assetText('tasks.faviconHash') }}: {{ record.favicon.hash }}</p>
            <p v-else-if="record.favicon_hash" class="site-word">{{ assetText('tasks.faviconHash') }}: {{ record.favicon_hash }}</p>

            <div class="mt5" style="display: flex; align-items: center; flex-wrap: wrap; gap: 4px;">

              <a-tag v-if="record.is_entry || record.isEntry" class="asset-entry-tag">{{ assetText('tasks.entryPoint') }}</a-tag>

              <template v-for="(t, idx) in (record.tags || record.tag || []).filter(Boolean)" :key="idx">
                <a-tag style="background: var(--arl-bg-light); color: var(--arl-text-color); border-color: var(--arl-border-color);">
                  {{ formatAssetTag(t) }}
                </a-tag>
              </template>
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
                <div class="asset-field-hint">{{ assetText('tasks.andMore') }} {{ record.ips.length }} {{ assetText('tasks.itemsLabel') }}</div>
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
                <div class="asset-field-hint">{{ assetText('tasks.andMore') }} {{ record.domain.length }} {{ assetText('tasks.itemsLabel') }}</div>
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

            <div class="asset-section-heading">{{ assetText('tasks.basicInformation') }}</div>

            <div style="display: flex; margin-bottom: 6px;">
              <div class="asset-option-label">{{ assetText('tasks.subject') }}</div>
              <div style="flex: 1; word-break: break-all; color: var(--arl-text-color);">{{ record.cert.subject_dn || '-' }}</div>
            </div>

            <div style="display: flex; margin-bottom: 6px;">
              <div class="asset-option-label">{{ assetText('tasks.issuer') }}</div>
              <div style="flex: 1; word-break: break-all; color: var(--arl-text-color);">{{ record.cert.issuer_dn || '-' }}</div>
            </div>

            <div style="display: flex; margin-bottom: 6px;">
              <div class="asset-option-label">{{ assetText('tasks.subjectAlternativeNames') }}</div>
              <div style="flex: 1; word-break: break-all; color: var(--arl-text-color);">{{ record.cert.extensions?.subjectAltName || '-' }}</div>
            </div>

            <div style="display: flex; margin-bottom: 6px;">
              <div class="asset-option-label">{{ assetText('tasks.serialNumber') }}</div>
              <div style="flex: 1; word-break: break-all; color: var(--arl-text-color);">{{ record.cert.serial_number || '-' }}</div>
            </div>

            <div style="display: flex; margin-bottom: 16px;">
              <div class="asset-option-label">{{ assetText('tasks.time') }}</div>
              <div class="asset-option-value">{{ record.cert.validity?.start || '-' }} {{ assetText('tasks.to') }} {{ record.cert.validity?.end || '-' }}</div>
            </div>

            <div class="asset-section-heading">{{ assetText('tasks.fingerprints') }}</div>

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
            >{{ src === 'npoc' ? assetText('assets.pythonPluginServicesLabel') : 'Nmap' }}</a-tag>
          </div>
        </template>
        <template v-else-if="column.key === 'save_date' || column.key === 'service_time'">
          <AssetTimeCell
            :record="record"
            :show-secondary="['service', 'cip', 'stat_finger'].includes(effectiveTab)"
            secondary-mode="latest"
          />
        </template>

        <template v-else-if="column.key === 'template_id'">
          <div style="display: flex; align-items: center; gap: 6px; flex-wrap: wrap;">
            <span class="arl-mono">{{ record.template_id || '-' }}</span>
            <a-tag v-if="isCustomNucleiResult(record)" color="purple" size="small" style="margin: 0;">{{ assetText('tasks.nucleiSourceCustom') }}</a-tag>
            <a-tag v-else-if="record.template_id" color="default" size="small" style="margin: 0;">{{ assetText('tasks.nucleiSourceCommunity') }}</a-tag>
          </div>
        </template>

        <template v-else-if="column.key === 'fileleak_url' || column.key === 'url_link' || column.key === 'nuclei_vuln_url'">
          <a v-if="isHttpUrl(record.url || record.vuln_url)" :href="record.url || record.vuln_url" target="_blank" style="word-break: break-all;">
            {{ record.url || record.vuln_url }}
          </a>
          <span v-else class="arl-mono" style="word-break: break-all;">{{ record.url || record.vuln_url || '-' }}</span>
        </template>

        <template v-else-if="column.key === 'verify_data'">
          <div style="max-height: 100px; overflow-y: auto; color: #e57373; font-family: monospace; font-size: 12px; word-break: break-all;">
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
          <a style="cursor: pointer;" @click="openFingerModal(record.name)">{{ record.name || '-' }}</a>
        </template>

        <template v-else-if="column.key === 'wih_source'">
          <div style="word-break: break-all; color: var(--arl-text-color); line-height: 1.6;">
            {{ record.source || '-' }}
          </div>
        </template>

        <template v-else-if="column.key === 'content' && activeTab === 'wih'">
          <div class="wih-api-content">
            <span>{{ record.content }}</span>
            <div class="wih-api-actions"><a-button v-if="isApiEndpointRecord(record)" type="link" size="small" @click="showWihApiDetails(record)">{{ assetText('wihApi.viewDetails') }}</a-button></div>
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
              <a-badge :count="assetText('tasks.countWebsites', { count: record.sites.length - 1 })" class="asset-site-count" />
            </a-popover>
          </div>
        </template>

      </template>
    </a-table>

    <WihApiDetailsDrawer v-model:open="wihApiDetailsOpen" :record="wihApiDetailsRecord" :context-key="route.fullPath + ':' + activeTab" />

    <!-- 综合C段详情弹窗 (提取为组件) -->
    <CidrDetailModal v-model:open="cipDetailModalVisible" :record="currentCidrRecord" />

    <div v-if="tabConfig[effectiveTab]" class="arl-pagination-bar">
      <div class="pagination-info">{{ assetText('tasks.paginationSummary', { pages: Math.ceil(pagination.total / pagination.pageSize) || 1, total: pagination.total }) }}</div>
      <a-pagination
        :pageSizeOptions="$pageSizeOptions"
        v-model:current="pagination.current"
        v-model:pageSize="pagination.pageSize"
        :total="pagination.total"
        show-size-changer
        size="small"
        @change="handleTableChange"
        @showSizeChange="handleTableChange"
      />
    </div>

    <a-modal v-model:open="previewVisible" :footer="null" width="85vw" centered @cancel="previewVisible = false" :bodyStyle="{ padding: '16px' }">
      <img :src="previewImage" style="width: 100%; max-height: 85vh; object-fit: contain; display: block;" />
    </a-modal>

    <a-modal v-model:open="riskVisible" :title="assetText('tasks.addRiskScanningTask')" @ok="submitRiskTask" :confirmLoading="riskSubmitLoading" width="520px" wrapClassName="arl-theme-modal" rootClassName="arl-theme-modal" :okText="assetText('tasks.confirm')" :cancelText="assetText('assets.cancel')">
      <a-form :label-wrap="true" :model="riskForm" :label-col="{ span: assetLocale !== 'zh-CN' ? 7 : 5 }" :wrapper-col="{ span: assetLocale !== 'zh-CN' ? 15 : 17 }" class="asset-risk-form">
        <a-form-item :label="assetText('tasks.policyName')" name="policy_id" :rules="[{ required: true, message: assetText('tasks.selectAPolicy') }]">
          <a-select v-model:value="riskForm.policy_id" :placeholder="assetText('tasks.selectAPolicy')" :options="policyOptions" show-search option-filter-prop="label" @change="handlePolicyChange"/>
        </a-form-item>
        <a-form-item :label="assetText('assets.taskName')" name="name" :rules="[{ required: true, message: assetText('tasks.enterATaskName') }]">
          <a-input v-model:value="riskForm.name" />
        </a-form-item>
        <div class="asset-risk-count">{{ assetText('tasks.targetsNumberSelected') }} {{ targetCount }}</div>
      </a-form>
    </a-modal>

  </div>



    <!-- 指纹统计关联站点弹窗 -->
    <a-modal v-model:open="fingerModalVisible" :title="assetText('tasks.websitesWithFingerprintName', { name: currentFingerName })" :footer="null" width="800px">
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

</template>

<script setup>
import { useI18n } from 'vue-i18n';
defineOptions({ name: 'AssetSearch' });

import { ref, onMounted, onActivated, onDeactivated, reactive, watch, onUnmounted, computed, nextTick, createVNode } from 'vue';
import { useSticky } from '../utils/useSticky';
const actionBarRef = ref(null);
const { stickyConfig, actionBarHeight } = useSticky(actionBarRef);
import { useRoute, useRouter } from 'vue-router';
import request from '../utils/request';
import { isCustomNucleiResult, isHttpUrl, formatRiskPolicyLabel } from '../utils/nucleiHelpers';
import AuthenticatedImage from '../components/AuthenticatedImage.vue';
import AssetTimeCell from '../components/AssetTimeCell.vue';
import HttpStatusFilter from '../components/HttpStatusFilter.vue';
import { buildAssetFilterParams, buildAssetSortOrder, extractTableSortState, formatAssetFilterOperator, parseAssetSearchDeepLink } from '../utils/assetFilters';
import { message, Modal } from 'ant-design-vue';
import {
  SearchOutlined,
  UndoOutlined,
  DownloadOutlined,
  ThunderboltOutlined,
  FilterOutlined,
  DownOutlined,
  UpOutlined,
  DeleteOutlined,
  ExclamationCircleOutlined
} from '@ant-design/icons-vue';
import CidrDetailModal from '../components/CidrDetailModal.vue';
import WihApiDetailsDrawer from '../components/WihApiDetailsDrawer.vue';
import { isApiEndpointRecord } from '../utils/wihApi';
import { useGlobalPageSize } from '../utils/useGlobalPageSize';
import {
  createTabStateCache,
  assetMutationVersion,
  notifyAssetMutated,
  createSelectionLabelTracker,
  getAssetRecordDisplayLabel,
  buildSelectionConfirmContent
} from '../utils/useTabStateCache';
import { formatGeo } from '../utils/formatGeo';

const { t: assetText, locale: assetLocale } = useI18n({ useScope: 'global' });

const wihApiDetailsOpen = ref(false);
const wihApiDetailsRecord = ref(null);
const showWihApiDetails = record => {
  if (!isApiEndpointRecord(record)) return;
  wihApiDetailsRecord.value = record;
  wihApiDetailsOpen.value = true;
};

const formatAssetTag = tag => {
  const label = typeof tag === 'string' ? tag : (tag?.name || tag?.tag_name || tag);
  if (label === '入口') return assetText('tasks.entryPoint');
  if (label === '待测试') return assetText('assets.toTest');
  return label;
};

const windowHeight = ref(typeof window !== 'undefined' ? window.innerHeight : 900);
const onWindowResize = () => {
  windowHeight.value = window.innerHeight;
};

// 动态测算可用纵向高度：
// windowHeight 减去 Header(64px) - Layout margin(32px) - 容器 padding(48px) - 底部分页栏(48px) - 表头(55px) 与操作栏动态高度
const tableScrollY = computed(() => {
  const barHeight = actionBarHeight.value || 180;
  const available = windowHeight.value - barHeight - 240;
  return Math.max(280, available);
});

const route = useRoute();
const router = useRouter();
const isHydrating = ref(true);
const activeTab = ref(route.query.tab === 'npoc_service' ? 'service' : (route.query.tab || 'site'));
const effectiveTab = computed(() => activeTab.value);
const loading = ref(false);
const dataSource = ref([]);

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

// 资产维度页签定义（key 需与后端 /asset_overview/count 的 counts 键保持一致）
const assetTabList = [
  { key: 'site', get label() { return assetText('tasks.websites'); } },
  { key: 'domain', get label() { return assetText('tasks.subdomains'); } },
  { key: 'ip', label: 'IP' },
  { key: 'cert', get label() { return assetText('assets.sslCertificates'); } },
  { key: 'service', get label() { return assetText('tasks.services'); } },
  { key: 'fileleak', get label() { return assetText('tasks.fileDisclosure'); } },
  { key: 'url', get label() { return assetText('tasks.urls'); } },
  { key: 'cip', get label() { return assetText('tasks.cClassNetworks'); } },
  { key: 'stat_finger', get label() { return assetText('tasks.fingerprintStatistics'); } },
  { key: 'wih', label: 'WIH' },
  { key: 'vuln', get label() { return assetText('tasks.risks'); } },
  { key: 'nuclei_result', label: 'nuclei' }
];

// 各维度总量徽标：一次请求取回资产集合计数，供 12 个页签展示（服务页签已融合 Nmap 与 Python 插件服务）
// 取值为 null 表示该维度计数失败，徽标显示 "-" 而非 0
const overviewCounts = ref({});

const getOverviewTabCount = (key) => {
  if (key === 'service') {
    const svcCount = overviewCounts.value.service;
    const npocCount = overviewCounts.value.npoc_service;
    if (svcCount === undefined && npocCount === undefined) return undefined;
    if (svcCount === null || npocCount === null) return null;
    const nSvc = Number(svcCount) || 0;
    return nSvc > 0 ? nSvc : (Number(npocCount) || 0);
  }
  return overviewCounts.value[key];
};

const fetchOverviewCounts = async () => {
  try {
    const res = await request.get('/asset_overview/count');
    if (res.code === 200 && res.counts) {
      overviewCounts.value = res.counts;
    }
  } catch (e) {
    console.error('获取资产维度总览计数失败', e);
  }
};

const fingerModalVisible = ref(false);
const currentFingerName = ref('');
const fingerModalLoading = ref(false);
const fingerModalData = ref([]);
const fingerModalColumns = [
  { get title() { return assetText('tasks.no'); }, key: 'index', width: 60, align: 'center' },
  { get title() { return assetText('tasks.websiteUrl'); }, key: 'site', width: 300 },
  { get title() { return assetText('tasks.title'); }, key: 'title', dataIndex: 'title', width: 200 },
  { get title() { return assetText('tasks.statusCode'); }, key: 'status', dataIndex: 'status', width: 100 }
];

const openFingerModal = async (fingerName) => {
  currentFingerName.value = fingerName;
  fingerModalVisible.value = true;
  fingerModalLoading.value = true;
  fingerModalData.value = [];
  try {
    const res = await request.get('/site/', {
      params: {
        finger: fingerName,
        page: 1,
        size: 100
      }
    });
    fingerModalData.value = res.items || res.data?.items || [];
  } catch (error) {
    console.error('Fetch finger sites failed:', error);
    message.error(assetText('tasks.failedToLoadAssociatedWebsites'));
  } finally {
    fingerModalLoading.value = false;
  }
};
const searchForm = ref({});

// 高级筛选折叠状态（默认展开）
const isAdvancedFilterOpen = ref(true);

const activeFilterCount = computed(() => {
  let cnt = 0;
  for (const k in searchForm.value) {
    const val = searchForm.value[k];
    if (val !== '' && val != null) {
      if (Array.isArray(val) && val.length === 0) continue;
      cnt++;
    }
  }
  return cnt;
});

const currentTabLabel = computed(() => {
  if (effectiveTab.value === 'npoc_service') {
    return assetText('assets.pythonPluginServicesLabel');
  }
  const tab = assetTabList.find(t => t.key === activeTab.value);
  return tab ? tab.label : assetText('tasks.assets');
});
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
    if (tabConfig[effectiveTab.value]) {
      fetchData();
    }
  }
});

const previewVisible = ref(false);
const previewImage = ref('');
const handlePreview = (url) => { previewImage.value = url; previewVisible.value = true; };

const tabConfig = reactive({
  site: {
    url: '/site/',
    deleteUrl: '/site/delete/',
    exportUrl: '/site/export/',
    get exportName() { return assetText('tasks.websites'); },
    searchFields: [
      { get label() { return assetText('tasks.websites'); }, key: 'site', operator: '=' },
      { label: 'IP', key: 'ip', operator: '=' },
      { get label() { return assetText('tasks.title'); }, key: 'title', operator: '=' },
      { get label() { return assetText('tasks.webServer'); }, key: 'http_server', operator: '=' },
      { get label() { return assetText('tasks.statusCode'); }, key: 'status', type: 'httpStatus' },
      { get label() { return assetText('tasks.headers'); }, key: 'headers', operator: '=' },
      {
        get label() { return assetText('tasks.fingerprints'); },
        key: 'finger',
        operator: '模糊匹配',
        hasOperatorSelect: true,
        operators: ['模糊匹配', '精确匹配']
      },
      { get label() { return assetText('tasks.faviconHash'); }, key: 'favicon.hash', operator: '=' },
      { get label() { return assetText('tasks.tags'); }, key: 'tag', operator: '=' },
      { get label() { return assetText('tasks.discoveredAt'); }, key: 'save_date', type: 'dateRange' }
    ],
    cols: [
      { get title() { return assetText('tasks.no'); }, key: 'index', width: 60, align: 'center' },
      { get title() { return assetText('tasks.websites'); }, key: 'site', width: 250 },
      { get title() { return assetText('tasks.statusCode'); }, dataIndex: 'status', key: 'status', width: 100, align: 'center' },
      { get title() { return assetText('tasks.title'); }, dataIndex: 'title', key: 'title', width: 200 },
      { get title() { return assetText('tasks.headers'); }, key: 'headers', width: 500 },
      { get title() { return assetText('tasks.fingerprints'); }, key: 'finger', width: 150 },
      { get title() { return assetText('tasks.discoveredAt'); }, dataIndex: 'save_date', key: 'save_date', width: 170, sorter: true },
      { get title() { return assetText('tasks.screenshot'); }, key: 'screenshot', width: 280 } // 保持宽度给图片留足空间
    ]
  },
  domain: {
    url: '/domain/',
    deleteUrl: '/domain/delete/',
    exportUrl: '/domain/export/',
    get exportName() { return assetText('tasks.subdomains'); },
    searchFields: [
      { get label() { return assetText('tasks.domains'); }, key: 'domain', operator: '=' },
      { get label() { return assetText('tasks.recordValue'); }, key: 'record', operator: '=' },
      { get label() { return assetText('tasks.type'); }, key: 'type', operator: '=' },
      { label: 'IP', key: 'ips', operator: '=' },
      { get label() { return assetText('tasks.source'); }, key: 'source', operator: '=' },
      { get label() { return assetText('tasks.discoveredAt'); }, key: 'save_date', type: 'dateRange' }
    ],
    cols: [
      { get title() { return assetText('tasks.no'); }, key: 'index', width: 60, align: 'center' },
      { get title() { return assetText('tasks.domains'); }, dataIndex: 'domain', key: 'domain', width: 250 },
      { get title() { return assetText('tasks.dnsRecordType'); }, dataIndex: 'type', key: 'type', width: 120 },
      { get title() { return assetText('tasks.recordValue'); }, key: 'record', width: 300 },
      { get title() { return assetText('tasks.associatedIps'); }, key: 'ips', width: 250 },
      { get title() { return assetText('tasks.source'); }, dataIndex: 'source', key: 'source', width: 150 },
      { get title() { return assetText('tasks.discoveredAt'); }, dataIndex: 'save_date', key: 'save_date', width: 170, sorter: true }
    ]
  },

  ip: {
    url: '/ip/',
    deleteUrl: '/ip/delete/',
    exportUrl: '/ip/export/',
    get exportName() { return assetText('tasks.ipPorts'); },
    searchFields: [
      { label: 'IP', key: 'ip', operator: '=' },
      { get label() { return assetText('tasks.port'); }, key: 'port_info.port_id', operator: '=' },
      { get label() { return assetText('tasks.operatingSystem'); }, key: 'os_info.name', operator: '=' },
      { get label() { return assetText('tasks.domains'); }, key: 'domain', operator: '=' },
      { label: 'CDN', key: 'cdn_name', operator: '=', get placeholder() { return assetText('tasks.enterACdnProviderOrOriginServer'); } },
      {
        get label() { return assetText('tasks.ipType'); },
        key: 'ip_type',
        operator: '=',
        type: 'select',
        options: [
          { get label() { return assetText('tasks.publicPublic'); }, value: 'PUBLIC' },
          { get label() { return assetText('tasks.privatePrivate'); }, value: 'PRIVATE' }
        ]
      },
      { get label() { return assetText('tasks.discoveredAt'); }, key: 'save_date', type: 'dateRange' }
    ],
    cols: [
      { get title() { return assetText('tasks.no'); }, key: 'index', width: 60, align: 'center' },
      { title: 'IP', dataIndex: 'ip', key: 'ip', width: 160 },
      { get title() { return assetText('tasks.operatingSystem'); }, key: 'os_info', width: 150 },
      { get title() { return assetText('tasks.openPorts'); }, key: 'port_info', width: 200 },
      { get title() { return assetText('tasks.associatedDomains'); }, key: 'domain', width: 250 },
      { title: 'CDN', dataIndex: 'cdn_name', key: 'cdn_name', width: 150 },
      { get title() { return assetText('assets.location'); }, key: 'geo_city', width: 180 },
      { get title() { return assetText('assets.asOrganization'); }, key: 'geo_asn', width: 280 },
      { get title() { return assetText('tasks.discoveredAt'); }, dataIndex: 'save_date', key: 'save_date', width: 170, sorter: true }
    ]
  },
  cert: {
    url: '/cert/',
    deleteUrl: '/cert/delete/',
    exportUrl: '/cert/export/',
    get exportName() { return assetText('assets.sslCertificates'); },
    searchFields: [
      { get label() { return assetText('tasks.ipFields'); }, key: 'ip', operator: '=' },
      { get label() { return assetText('tasks.issuer'); }, key: 'cert.issuer_dn', operator: '=' },
      { get label() { return assetText('tasks.subject'); }, key: 'cert.subject_dn', operator: '=' },
      { label: 'SHA-1', key: 'cert.fingerprint.sha1', operator: '=' },
      { get label() { return assetText('tasks.subjectAlternativeNames'); }, key: 'cert.extensions.subjectAltName', operator: '=' },
      { get label() { return assetText('tasks.discoveredAt'); }, key: 'save_date', type: 'dateRange' }
    ],
    cols: [
      { get title() { return assetText('tasks.no'); }, key: 'index', width: 60, align: 'center' },
      { get title() { return assetText('tasks.host'); }, key: 'host', width: 180 },
      { get title() { return assetText('tasks.sslCertificateInformation'); }, key: 'cert_detail', width: 900 },
      { get title() { return assetText('tasks.discoveredAt'); }, dataIndex: 'save_date', key: 'save_date', width: 170, sorter: true }
    ]
  },

  // 统一服务 Tab 配置（融合 Nmap 端口服务与 Python 插件服务，按单端点跨任务归并）
  service: {
    url: '/service/',
    deleteUrl: '/service/delete/',
    exportUrl: '/service/export/',
    get exportName() { return assetText('tasks.services'); },
    searchFields: [
      { get label() { return assetText('tasks.services'); }, key: 'service_name', operator: '=' },
      { label: 'IP', key: 'ip', operator: '=' },
      { get label() { return assetText('tasks.port'); }, key: 'port_id', operator: '=' },
      { get label() { return assetText('tasks.product'); }, key: 'product', operator: '=' },
      { get label() { return assetText('tasks.version'); }, key: 'version', operator: '=' },
      {
        get label() { return assetText('tasks.source'); },
        key: 'sources',
        operator: '=',
        type: 'select',
        options: [
          { label: 'Nmap', value: 'nmap' },
          { get label() { return assetText('assets.pythonPluginServicesLabel'); }, value: 'npoc' }
        ]
      },
      { get label() { return assetText('tasks.discoveredAt'); }, key: 'save_date', type: 'dateRange' }
    ],
    cols: [
      { get title() { return assetText('tasks.no'); }, key: 'index', width: 60, align: 'center' },
      { get title() { return assetText('tasks.services'); }, dataIndex: 'service_name', key: 'service_name', width: 140, align: 'center' },
      { get title() { return assetText('tasks.ipPort'); }, key: 'ip_port', width: 220 },
      { get title() { return assetText('tasks.product'); }, key: 'product', width: 220 },
      { get title() { return assetText('tasks.version'); }, key: 'version', width: 140 },
      { get title() { return assetText('tasks.source'); }, key: 'service_sources', width: 180 },
      { get title() { return assetText('assets.discoveredLatestAtLabel'); }, dataIndex: 'save_date', key: 'save_date', width: 185, sorter: true }
    ]
  },

  fileleak: {
    url: '/fileleak/',
    deleteUrl: '/fileleak/delete/',
    searchFields: [
      { label: 'URL', key: 'url', operator: '=' },
      { get label() { return assetText('tasks.title'); }, key: 'title', operator: '=' },
      { get label() { return assetText('tasks.statusCode'); }, key: 'status_code', type: 'httpStatus' },
      { get label() { return assetText('tasks.bodyLength'); }, key: 'content_length', operator: '=' },
      { get label() { return assetText('tasks.discoveredAt'); }, key: 'save_date', type: 'dateRange' }
    ],
    cols: [
      { get title() { return assetText('tasks.no'); }, key: 'index', width: 60, align: 'center' },
      { title: 'URL', key: 'fileleak_url', width: 500 },
      { get title() { return assetText('tasks.title'); }, dataIndex: 'title', key: 'title', width: 250 },
      { get title() { return assetText('tasks.statusCode'); }, dataIndex: 'status_code', key: 'status_code', width: 100, align: 'center' },
      { get title() { return assetText('tasks.bodyLength'); }, dataIndex: 'content_length', key: 'content_length', width: 120, align: 'center' },
      { get title() { return assetText('tasks.discoveredAt'); }, dataIndex: 'save_date', key: 'save_date', width: 170, sorter: true }
    ]
  },

  url: {
    url: '/url/',
    deleteUrl: '/url/delete/',
    exportUrl: '/url/export/',
    get exportName() { return assetText('tasks.urls'); },
    searchFields: [
      { label: 'URL', key: 'url', operator: '=' },
      { get label() { return assetText('tasks.title'); }, key: 'title', operator: '=' },
      { get label() { return assetText('tasks.statusCode'); }, key: 'status_code', type: 'httpStatus' },
      {
        get label() { return assetText('tasks.bodyLength'); },
        key: 'content_length',
        operator: '等于',
        hasOperatorSelect: true,
        operators: ['等于', '大于', '小于']
      },
      {
        get label() { return assetText('tasks.source'); },
        key: 'source',
        type: 'select',
        options: [
          { get label() { return assetText('tasks.crawlerSiteSpider'); }, value: 'site_spider' },
          { get label() { return assetText('tasks.searchEngineSearchEngine'); }, value: 'search_engine' },
          { label: 'AlienVault', value: 'alienvault' },
          { label: 'WaybackMachine', value: 'waybackmachine' },
          { label: 'CommonCrawl', value: 'commoncrawl' },
          { get label() { return assetText('tasks.fuzzing'); }, value: 'fuzz' }
        ],
        operator: '='
      },
      { get label() { return assetText('tasks.discoveredAt'); }, key: 'save_date', type: 'dateRange' }
    ],
    cols: [
      { get title() { return assetText('tasks.no'); }, key: 'index', width: 60, align: 'center' },
      { title: 'URL', key: 'url_link', width: 450 },
      { get title() { return assetText('tasks.title'); }, dataIndex: 'title', key: 'title', width: 200 },
      { get title() { return assetText('tasks.statusCode'); }, dataIndex: 'status_code', key: 'status_code', width: 100, align: 'center' },
      { get title() { return assetText('tasks.bodyLength'); }, dataIndex: 'content_length', key: 'content_length', width: 120, align: 'center' },
      { get title() { return assetText('tasks.source'); }, dataIndex: 'source', key: 'source', width: 150 },
      { get title() { return assetText('tasks.discoveredAt'); }, dataIndex: 'save_date', key: 'save_date', width: 170, sorter: true }
    ]
  },

  vuln: {
    url: '/vuln/',
    deleteUrl: '/vuln/delete/',
    searchFields: [
      { get label() { return assetText('tasks.vulnerabilityName'); }, key: 'vul_name', operator: '=' },
      { get label() { return assetText('tasks.category'); }, key: 'vul_category', operator: '=' },
      { get label() { return assetText('tasks.applicationName'); }, key: 'app_name', operator: '=' },
      { get label() { return assetText('tasks.target'); }, key: 'target', operator: '=' },
      { get label() { return assetText('tasks.discoveredAt'); }, key: 'save_date', type: 'dateRange' }
    ],
    cols: [
      { get title() { return assetText('tasks.no'); }, key: 'index', width: 60, align: 'center' },
      { get title() { return assetText('tasks.vulnerabilityName'); }, dataIndex: 'vul_name', key: 'vul_name', width: 250 },
      { get title() { return assetText('tasks.category'); }, dataIndex: 'vul_category', key: 'vul_category', width: 120 },
      { get title() { return assetText('tasks.applicationName'); }, dataIndex: 'app_name', key: 'app_name', width: 150 },
      { get title() { return assetText('tasks.target'); }, dataIndex: 'target', key: 'target', width: 200 },
      { get title() { return assetText('tasks.credentials'); }, key: 'verify_data', width: 350 },
      { get title() { return assetText('tasks.discoveredAt'); }, dataIndex: 'save_date', key: 'save_date', width: 170, sorter: true }
    ]
  },

  npoc_service: {
    url: '/npoc_service/',
    deleteUrl: '/npoc_service/delete/',
    searchFields: [
      { get label() { return assetText('tasks.protocol'); }, key: 'scheme', operator: '=' },
      { get label() { return assetText('tasks.host'); }, key: 'host', operator: '=' },
      { get label() { return assetText('tasks.port'); }, key: 'port', operator: '=' },
      { get label() { return assetText('tasks.target'); }, key: 'target', operator: '=' },
      { get label() { return assetText('tasks.discoveredAt'); }, key: 'save_date', type: 'dateRange' }
    ],
    cols: [
      { get title() { return assetText('tasks.no'); }, key: 'index', width: 60, align: 'center' },
      { get title() { return assetText('tasks.protocol'); }, dataIndex: 'scheme', key: 'scheme', width: 150 },
      { get title() { return assetText('tasks.host'); }, dataIndex: 'host', key: 'host', width: 200 },
      { get title() { return assetText('tasks.port'); }, dataIndex: 'port', key: 'port', width: 100, align: 'center' },
      { get title() { return assetText('tasks.target'); }, dataIndex: 'target', key: 'target', width: 250 },
      { get title() { return assetText('tasks.discoveredAt'); }, dataIndex: 'save_date', key: 'save_date', width: 170, sorter: true }
    ]
  },

  cip: {
    url: '/cip/',
    deleteUrl: '/cip/delete/',
    exportUrl: '/cip/export/',
    get exportName() { return assetText('tasks.cClassNetworks'); },
    searchFields: [
      { get label() { return assetText('tasks.cClassNetworks'); }, key: 'cidr_ip', operator: '=' },
      { get label() { return assetText('tasks.discoveredAt'); }, key: 'save_date', type: 'dateRange' }
    ],
    cols: [
      { get title() { return assetText('tasks.no'); }, key: 'index', width: 60, align: 'center' },
      { get title() { return assetText('tasks.cClassNetworks'); }, dataIndex: 'cidr_ip', key: 'cidr_ip', width: 300 },
      { get title() { return assetText('tasks.ipCount'); }, key: 'ip_count_col', width: 150, align: 'center' },
      { get title() { return assetText('tasks.domainCount'); }, key: 'domain_count_col', width: 150, align: 'center' },
      { get title() { return assetText('assets.discoveredLatestAtLabel'); }, dataIndex: 'save_date', key: 'save_date', width: 185, sorter: true }
    ]
  },

  nuclei_result: {
    url: '/nuclei_result/',
    deleteUrl: '/nuclei_result/delete/',
    searchFields: [
      { get label() { return assetText('tasks.templateId'); }, key: 'template_id', operator: '=' },
      {
        get label() { return assetText('tasks.nucleiTemplateSource'); },
        key: 'template_source',
        operator: '=',
        type: 'select',
        options: [
          { get label() { return assetText('tasks.nucleiSourceCustom'); }, value: 'custom' },
          { get label() { return assetText('tasks.nucleiSourceCommunity'); }, value: 'community' }
        ]
      },
      { get label() { return assetText('tasks.target'); }, key: 'target', operator: '=' },
      { get label() { return assetText('tasks.vulnerableUrl'); }, key: 'vuln_url', operator: '=' },
      { get label() { return assetText('tasks.vulnerabilityName'); }, key: 'vuln_name', operator: '=' },
      {
        get label() { return assetText('tasks.severity'); },
        key: 'vuln_severity',
        operator: '=',
        type: 'select',
        options: [
          { get label() { return assetText('assets.critical'); }, value: 'critical' },
          { get label() { return assetText('assets.high'); }, value: 'high' },
          { get label() { return assetText('assets.medium'); }, value: 'medium' },
          { get label() { return assetText('assets.low'); }, value: 'low' },
          { get label() { return assetText('assets.informational'); }, value: 'info' }
        ]
      },
      { get label() { return assetText('tasks.discoveredAt'); }, key: 'save_date', type: 'dateRange' }
    ],
    cols: [
      { get title() { return assetText('tasks.no'); }, key: 'index', width: 60, align: 'center' },
      { get title() { return assetText('tasks.templateId'); }, dataIndex: 'template_id', key: 'template_id', width: 210 },
      { get title() { return assetText('tasks.target'); }, dataIndex: 'target', key: 'target', width: 200 },
      { get title() { return assetText('tasks.vulnerableUrl'); }, key: 'nuclei_vuln_url', width: 300 },
      { get title() { return assetText('tasks.vulnerabilityName'); }, dataIndex: 'vuln_name', key: 'vuln_name', width: 200 },
      { get title() { return assetText('tasks.severity'); }, dataIndex: 'vuln_severity', key: 'vuln_severity', width: 100, align: 'center' },
      { get title() { return assetText('tasks.discoveredAt'); }, dataIndex: 'save_date', key: 'save_date', width: 170, sorter: true },
      { get title() { return assetText('tasks.verificationCommand'); }, key: 'verify_command', width: 350 }
    ]
  },

  stat_finger: {
    url: '/stat_finger/',
    deleteUrl: '/stat_finger/delete/',
    searchFields: [
      {
        get label() { return assetText('tasks.fingerprints'); },
        key: 'name',
        operator: '模糊匹配',
        hasOperatorSelect: true,
        operators: ['模糊匹配', '精确匹配']
      },
      { get label() { return assetText('tasks.discoveredAt'); }, key: 'save_date', type: 'dateRange' }
    ],
    cols: [
      { get title() { return assetText('tasks.no'); }, key: 'index', width: 80, align: 'center' },
      { get title() { return assetText('tasks.fingerprints'); }, key: 'finger_name', width: 500 },
      { get title() { return assetText('tasks.count'); }, dataIndex: 'cnt', key: 'cnt', width: 200 },
      { get title() { return assetText('assets.discoveredLatestAtLabel'); }, dataIndex: 'save_date', key: 'save_date', width: 185, sorter: true }
    ]
  },

  wih: {
    url: '/wih/',
    deleteUrl: '/wih/delete/',
    exportUrl: '/wih/export/',
    exportName: 'WIH',
    searchFields: [
      {
        get label() { return assetText('tasks.recordType'); },
        key: 'record_type',
        operator: '等于',
        hasOperatorSelect: true,
        operators: ['等于', '不等于']
      },
      { get label() { return assetText('tasks.content'); }, key: 'content', operator: '=' },
      { get label() { return assetText('tasks.sourceJs'); }, key: 'source', operator: '=' },
      { get label() { return assetText('tasks.sourceWebsite'); }, key: 'site', operator: '=' },
      { get label() { return assetText('tasks.discoveredAt'); }, key: 'save_date', type: 'dateRange' }
    ],
    cols: [
      { get title() { return assetText('tasks.no'); }, key: 'index', width: 60, align: 'center' },
      { get title() { return assetText('tasks.recordType'); }, dataIndex: 'record_type', key: 'record_type', width: 120 },
      { get title() { return assetText('tasks.content'); }, dataIndex: 'content', key: 'content', width: 250 },
      { get title() { return assetText('tasks.sourceJs'); }, key: 'wih_source', width: 450 },
      { get title() { return assetText('tasks.sourceWebsite'); }, dataIndex: 'site', key: 'wih_site', width: 250 },
      { get title() { return assetText('tasks.discoveredAt'); }, dataIndex: 'save_date', key: 'save_date', width: 170, sorter: true }
    ]
  }
});

const tabCache = createTabStateCache({
  getStorageKey: () => 'ARL_ASSET_SEARCH_TAB_STATE',
  tabConfig,
  defaultTab: 'site'
});

const columns = ref(tabConfig[effectiveTab.value]?.cols || tabConfig.site.cols);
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

const getAssetRowKey = (record) => record?._id || record?.id || record?.name || record?.cidr_ip;
const selectedRowKeys = ref([]);
const selectionTracker = createSelectionLabelTracker();
const hasSelected = computed(() => selectedRowKeys.value.length > 0);
let lastObservedMutationVersion = assetMutationVersion.value;

const onSelectChange = (keys, selectedRows) => {
  selectedRowKeys.value = keys;
  const tabKey = effectiveTab.value;
  selectionTracker.syncSelection(
    keys,
    selectedRows,
    dataSource.value,
    getAssetRowKey,
    (row) => getAssetRecordDisplayLabel(tabKey, row)
  );
};

const clearSelection = () => {
  selectedRowKeys.value = [];
  selectionTracker.clear();
};

const handleBatchDelete = () => {
  const currentTab = effectiveTab.value;
  const config = tabConfig[currentTab];
  if (!config || !config.deleteUrl) {
    message.warning(assetText('tasks.thisAssetTypeDoesNotSupportBatchDeletion'));
    return;
  }

  const validKeys = selectedRowKeys.value.filter(key => key != null && key !== '');
  if (!validKeys.length) {
    message.warning(assetText('tasks.noDeletableAssetRecordsFoundRefreshThePage'));
    return;
  }
  if (validKeys.length > 500) {
    message.warning(assetText('assets.maxBatchDeleteLimitNotice'));
    return;
  }

  const selectedLabels = selectionTracker.getLabels(validKeys);

  Modal.confirm({
    title: assetText('tasks.confirmDeletion'),
    icon: createVNode(ExclamationCircleOutlined),
    width: 560,
    content: buildSelectionConfirmContent({
      alertType: 'error',
      alertMessage: assetText('assets.globalCascadeDeleteWarningTitle'),
      alertDescription: assetText('assets.globalCascadeDeleteWarningDesc'),
      summary: assetText('tasks.deleteTheSelectedRecordsCountFromType', { count: validKeys.length, type: currentTabLabel.value }),
      listHeading: assetText('assets.selectedRecordsWillBeDeleted'),
      items: selectedLabels,
      expandText: (total) => assetText('assets.expandAllCount', { count: total }),
      collapseText: assetText('assets.collapseList'),
    }),
    okText: assetText('tasks.confirmDeletion'),
    okType: 'danger',
    cancelText: assetText('assets.cancel'),
    async onOk() {
      try {
        const payload = { _id: validKeys, source_type: 'global' };
        if (currentTab === 'stat_finger') {
          payload.name = validKeys;
        }
        const res = await request.post(config.deleteUrl, payload);
        if (res.code === 200) {
          message.success(assetText('tasks.deletedSuccessfully'));
          clearSelection();
          tabCache.invalidateAllMemoryCaches();
          notifyAssetMutated();
          lastObservedMutationVersion = assetMutationVersion.value;
          fetchOverviewCounts();
          fetchData();
        } else {
          message.error(res.message || assetText('tasks.deletionFailedLabel'));
        }
      } catch (e) {
        message.error(assetText('tasks.deletionFailedLabel'));
      }
    }
  });
};

// 🚨 核心逻辑调整：去掉 task_id 参数，纯净的全局搜索
const fetchData = async () => {
  const currentTab = effectiveTab.value;
  const config = tabConfig[currentTab];
  if (!config) return;

  const currentReqTab = currentTab;
  loading.value = true;
  try {
    const params = { page: pagination.current, size: pagination.pageSize };
    Object.assign(params, buildAssetFilterParams(searchForm.value, config.searchFields));
    const orderParam = typeof sortState !== 'undefined' && typeof buildAssetSortOrder === 'function'
      ? buildAssetSortOrder(sortState)
      : '';
    if (orderParam) {
      params.order = orderParam;
    }
    const res = await request.get(config.url, { params });
    // 竞态防御：若响应到达时 Tab 已切换，丢弃过期响应
    if (effectiveTab.value !== currentReqTab) return;

    if (res.code === 200) {
      const items = res.items || [];
      const total = res.total || 0;
      if (items.length === 0 && total > 0 && pagination.current > 1) {
        const maxPage = Math.max(1, Math.ceil(total / (pagination.pageSize || 10)));
        if (pagination.current > maxPage) {
          pagination.current = maxPage;
          lastFetchedPage = maxPage;
          tabCache.saveCurrentTab(currentTab, searchForm.value, maxPage, typeof sortState !== 'undefined' ? { ...sortState } : undefined);
          return await fetchData();
        }
      }
      dataSource.value = items;
      pagination.total = total;
      lastFetchedPage = pagination.current;
      lastFetchedSize = pagination.pageSize;
      selectionTracker.rememberRows(items, getAssetRowKey, (row) => getAssetRecordDisplayLabel(currentTab, row));
      tabCache.updateMemoryCache(currentTab, dataSource.value, pagination.total, pagination.pageSize);
      tabCache.saveCurrentTab(currentTab, searchForm.value, pagination.current, typeof sortState !== 'undefined' ? { ...sortState } : undefined);
    }
  } catch (error) {
    if (effectiveTab.value === currentReqTab) {
      message.error(assetText('tasks.failedToLoadAssetData'));
    }
  } finally {
    if (effectiveTab.value === currentReqTab) {
      loading.value = false;
    }
  }
};

const handleExport = async () => {
  const currentTab = effectiveTab.value;
  const config = tabConfig[currentTab];
  if (!config || !config.exportUrl) return;

  try {
    message.loading({ content: assetText('tasks.generatingTypeExport', { type: config.exportName }), key: 'export_data' });
    const params = { page: 1, size: 100000 };
    Object.assign(params, buildAssetFilterParams(searchForm.value, config.searchFields));
    const res = await request.get(config.exportUrl, { params, responseType: 'blob' });
    const isCert = currentTab === 'cert';
    const mimeType = isCert ? 'application/json;charset=utf-8' : 'text/plain;charset=utf-8';
    const ext = isCert ? 'json' : 'txt';

    const blob = new Blob([res], { type: mimeType });
    const downloadUrl = window.URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = downloadUrl;
    link.download = `ARL_Global_${currentTab}_Export.${ext}`;
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    window.URL.revokeObjectURL(downloadUrl);
    message.success({ content: assetText('tasks.typeExportCompleted', { type: config.exportName }), key: 'export_data', duration: 2 });
  } catch (error) {
    message.error({ content: assetText('assets.exportFailed'), key: 'export_data', duration: 2 });
  }
};

let isFirstActivation = true;
let isPageActive = true;
let suppressTabWatchTarget = null;
let lastAppliedDeepLinkSig = '';

const getRouteDeepLinkSignature = () => {
  const path = route.path || '/asset-search';
  const queryStr = JSON.stringify(route.query || {});
  return `${path}|${route.fullPath || ''}|${queryStr}`;
};

const clearRouteQuery = () => {
  lastAppliedDeepLinkSig = '';
  if ((!route.path || route.path === '/asset-search') && route.query && Object.keys(route.query).length > 0) {
    const res = router?.replace?.({ path: '/asset-search', query: {} });
    if (res && typeof res.catch === 'function') {
      res.catch(() => {});
    }
  }
};

const applyDeepLinkFromRoute = () => {
  if (route.path && route.path !== '/asset-search') return false;
  const deepLink = parseAssetSearchDeepLink(route.query, tabConfig);
  if (!deepLink) return false;

  const sig = getRouteDeepLinkSignature();
  if (lastAppliedDeepLinkSig && sig === lastAppliedDeepLinkSig) {
    return true;
  }

  const targetTab = deepLink.tab;
  const prevTab = activeTab.value;
  if (prevTab !== targetTab) {
    if (!isHydrating.value && prevTab && tabConfig[prevTab]) {
      tabCache.saveCurrentTab(prevTab, searchForm.value, pagination.current, { ...sortState });
    }
    suppressTabWatchTarget = targetTab;
    activeTab.value = targetTab;
  }

  clearSelection();
  // 外部带参下钻时干净重置目标页签的历史筛选/操作符/排序与页码，确保结果数与来源卡片口径严格一致
  tabCache.resetTabState(targetTab);
  columns.value = tabConfig[targetTab].cols;
  searchForm.value = { ...deepLink.filters };
  sortState.field = '';
  sortState.order = null;
  pagination.current = 1;
  lastFetchedPage = 1;
  if (deepLink.hasFilters) {
    isAdvancedFilterOpen.value = true;
  }

  tabCache.saveCurrentTab(targetTab, searchForm.value, 1, { field: '', order: null });
  lastAppliedDeepLinkSig = sig;
  fetchData();
  return true;
};

const onSearch = () => {
  if (typeof clearRouteQuery === 'function') {
    clearRouteQuery();
  }
  pagination.current = 1;
  lastFetchedPage = 1;
  tabCache.saveCurrentTab(effectiveTab.value, searchForm.value, 1, typeof sortState !== 'undefined' ? { ...sortState } : undefined);
  fetchData();
};
const resetSearch = () => {
  if (typeof clearRouteQuery === 'function') {
    clearRouteQuery();
  }
  searchForm.value = {};
  if (typeof sortState !== 'undefined') {
    sortState.field = '';
    sortState.order = null;
  }
  tabCache.resetTabState(effectiveTab.value);
  pagination.current = 1;
  lastFetchedPage = 1;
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

watch(activeTab, (newVal, oldVal) => {
  if (suppressTabWatchTarget && newVal === suppressTabWatchTarget) {
    suppressTabWatchTarget = null;
    return;
  }

  if (oldVal && tabConfig[oldVal] && !isHydrating.value) {
    tabCache.saveCurrentTab(oldVal, searchForm.value, pagination.current, { ...sortState });
  }
  if (!isHydrating.value) {
    clearRouteQuery();
  }
  clearSelection();

  const currentTab = effectiveTab.value;
  if (tabConfig[currentTab]) {
    columns.value = tabConfig[currentTab].cols;

    // 恢复新选项卡的搜索表单、操作符、排序与页码
    searchForm.value = tabCache.getTabSearchForm(currentTab);
    tabCache.applyTabOperators(currentTab);
    const savedSort = tabCache.getTabSort(currentTab);
    sortState.field = savedSort.field;
    sortState.order = savedSort.order;
    pagination.current = tabCache.getTabPage(currentTab);

    // 检查内存数据缓存（同时校验 pageSize）
    const cached = tabCache.getMemoryCache(currentTab, pagination.pageSize);
    if (cached) {
      dataSource.value = cached.dataSource;
      pagination.total = cached.total;
      lastFetchedPage = pagination.current;
      lastFetchedSize = pagination.pageSize;
    } else {
      fetchData();
    }
  }
});

watch(
  () => getRouteDeepLinkSignature(),
  () => {
    if (!isPageActive || (route.path && route.path !== '/asset-search')) return;
    applyDeepLinkFromRoute();
  }
);

onMounted(() => {
  isPageActive = true;
  const restoredTab = tabCache.init();
  window.addEventListener('resize', onWindowResize);

  if (!applyDeepLinkFromRoute()) {
    const normalizedRestored = restoredTab === 'npoc_service' ? 'service' : restoredTab;
    const targetTab = (normalizedRestored && tabConfig[normalizedRestored]) ? normalizedRestored : 'site';

    if (activeTab.value !== targetTab) {
      activeTab.value = targetTab;
    } else {
      const currentTab = effectiveTab.value;
      columns.value = tabConfig[currentTab].cols;
      searchForm.value = tabCache.getTabSearchForm(currentTab);
      tabCache.applyTabOperators(currentTab);
      const savedSort = tabCache.getTabSort(currentTab);
      sortState.field = savedSort.field;
      sortState.order = savedSort.order;
      pagination.current = tabCache.getTabPage(currentTab);

      const cached = tabCache.getMemoryCache(currentTab, pagination.pageSize);
      if (cached) {
        dataSource.value = cached.dataSource;
        pagination.total = cached.total;
        lastFetchedPage = pagination.current;
        lastFetchedSize = pagination.pageSize;
      } else {
        fetchData();
      }
    }
  }

  nextTick(() => {
    isHydrating.value = false;
  });

  // 页签数量徽标：与列表数据并行拉取，不阻塞表格渲染
  fetchOverviewCounts();
});

onActivated(() => {
  isPageActive = true;
  const mutated = assetMutationVersion.value !== lastObservedMutationVersion;
  if (mutated) {
    lastObservedMutationVersion = assetMutationVersion.value;
    tabCache.invalidateAllMemoryCaches();
    clearSelection();
  }
  if (isFirstActivation) {
    isFirstActivation = false;
    if (mutated) {
      fetchOverviewCounts();
      fetchData();
    }
    return;
  }

  // 页面被 keep-alive 复用时同步刷新徽标，并优先响应来自仪表盘/MCP 中心的外部深链参数
  fetchOverviewCounts();
  const deepLinkApplied = applyDeepLinkFromRoute();
  if (!deepLinkApplied && mutated) {
    fetchData();
  }
});

onUnmounted(() => {
  window.removeEventListener('resize', onWindowResize);
});



// 风险任务下发 (全局模式)
const riskVisible = ref(false);
const riskSubmitLoading = ref(false);
const policyOptions = ref([]);
const riskForm = reactive({ policy_id: undefined, name: '' });
const targetCount = ref(0);
const currentResultSetId = ref('');

const openRiskModal = async () => {
  const selectedIds = hasSelected.value ? selectedRowKeys.value.filter(k => k != null && k !== '') : [];
  targetCount.value = selectedIds.length > 0 ? selectedIds.length : pagination.total;
  if (targetCount.value === 0) return message.warning(assetText('tasks.noAssetTargetsAreAvailableForScanning'));
  if (selectedIds.length > 500) return message.warning(assetText('assets.maxBatchDeleteLimitNotice'));

  riskForm.policy_id = undefined;
  riskForm.name = '';
  currentResultSetId.value = '';
  message.loading({ content: assetText('assets.preparingAllMatchingAssets'), key: 'risk_prepare' });

  try {
    const policyPromise = request.get('/policy/', { params: { size: 1000 } });
    const resultSetPromise = selectedIds.length > 0
      ? request.post('/site/save_result_set/', { _id: selectedIds })
      : request.get('/site/save_result_set/', {
          params: buildAssetFilterParams(searchForm.value, tabConfig[effectiveTab.value].searchFields)
        });
    const [policyRes, resultSetRes] = await Promise.all([policyPromise, resultSetPromise]);

    if (policyRes.code === 200) {
      policyOptions.value = (policyRes.items || []).map(item => ({
        value: item._id,
        label: formatRiskPolicyLabel(item, assetText)
      }));
    }
    if (resultSetRes.code !== 200 || !resultSetRes.data?.result_set_id) {
      message.error({ content: resultSetRes.message || assetText('assets.failedToPrepareData'), key: 'risk_prepare', duration: 2 });
      return;
    }
    currentResultSetId.value = resultSetRes.data.result_set_id;
    if (resultSetRes.data.result_total !== undefined) {
      targetCount.value = resultSetRes.data.result_total;
    }

    message.success({ content: assetText('assets.ready'), key: 'risk_prepare', duration: 2 });
    riskVisible.value = true;
  } catch (error) {
    message.error({ content: assetText('assets.failedToPrepareData'), key: 'risk_prepare', duration: 2 });
  }
};

const handlePolicyChange = (val, option) => { if (option) riskForm.name = `风险巡航任务-${option.label}`; };

const submitRiskTask = async () => {
  if (!riskForm.policy_id || !riskForm.name) return message.warning(assetText('assets.completeAllRequiredFields'));
  riskSubmitLoading.value = true;
  try {
    const res = await request.post('/task/policy/', {
      name: riskForm.name, task_tag: 'risk_cruising', target: '',
      policy_id: riskForm.policy_id, result_set_id: currentResultSetId.value
    });
    if (res.code === 200) {
      message.success(assetText('tasks.riskScanningTaskCreated'));
      riskVisible.value = false;
      clearSelection();
    } else message.error(assetText('tasks.failedToCreateTaskLabel') + res.message);
  } catch (error) { message.error(assetText('assets.failedToCreateTask')); }
  finally { riskSubmitLoading.value = false; }
};

// 标签管理相关逻辑已被移除（大盘数据不再支持绑定标签）

// C段详情弹窗 (提取为组件)
const cipDetailModalVisible = ref(false);
const currentCidrRecord = ref(null);

const openCidrDetail = (record) => {
  currentCidrRecord.value = record;
  cipDetailModalVisible.value = true;
};

onDeactivated(() => {
  isPageActive = false;
  lastAppliedDeepLinkSig = '';
  cipDetailModalVisible.value = false;
  previewVisible.value = false;
  riskVisible.value = false;
  fingerModalVisible.value = false;
});
</script>

<style scoped>
.wih-api-content { display: flex; flex-direction: column; gap: 4px; overflow-wrap: anywhere; }
.wih-api-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 4px; }

.asset-site-count :deep(.ant-badge-count) { background-color: var(--arl-theme-color); color: #fff; cursor: pointer; border-radius: 4px; padding: 0 6px; font-size: 12px; }

.asm-tabs-nav {
  margin-bottom: 0 !important;
}

.asm-tabs-nav :deep(.ant-tabs-nav) {
  margin-bottom: 0 !important;
}

/* 资产检索工具栏与操作行 */
.asm-toolbar-container {
  margin-top: 0;
  padding-top: 10px;
  border-top: 1px solid var(--arl-border-color);
}

.toolbar-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.toolbar-left {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.toolbar-title-text {
  font-size: 13px;
  font-weight: 600;
  color: var(--arl-text-color);
}

.toolbar-meta-count {
  font-size: 11px;
  color: var(--arl-text-secondary);
  background: var(--arl-bg-light);
  padding: 1px 6px;
  border-radius: 8px;
  border: 1px solid var(--arl-border-color);
}

.toolbar-right {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

/* 紧凑栅格筛选卡片 */
.asm-filter-card {
  margin-top: 6px;
  padding: 8px 12px 6px 12px;
  background: var(--arl-bg-light);
  border: 1px solid var(--arl-border-color);
  border-radius: 6px;
}

.filter-grid-form {
  width: 100%;
}

.filter-field-cell {
  display: flex;
  align-items: center;
  gap: 6px;
  width: 100%;
}

.filter-field-label {
  width: 72px;
  flex-shrink: 0;
  text-align: right;
  font-size: 12px;
  color: var(--arl-text-secondary);
  font-weight: 500;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  user-select: none;
}

.filter-field-label.filter-field-label-wide {
  width: 112px;
  white-space: normal;
  overflow: visible;
  text-overflow: clip;
}

.filter-field-widget {
  flex: 1;
  min-width: 0;
}

.filter-search-icon {
  color: var(--arl-text-secondary);
  opacity: 0.45;
  cursor: pointer;
  transition: all 0.2s;
  font-size: 11px;
}
.filter-search-icon:hover {
  color: var(--arl-theme-color);
  opacity: 1;
  transform: scale(1.15);
}

/* 操作符组合输入框 (如 等于/不等于) */
.filter-operator-box {
  display: flex;
  align-items: center;
  border: 1px solid var(--arl-border-color);
  border-radius: 4px;
  background: var(--arl-bg-white);
  height: 24px;
  transition: all 0.2s;
  overflow: hidden;
}
.filter-operator-box:hover,
.filter-operator-box:focus-within {
  border-color: var(--arl-theme-color);
  box-shadow: 0 0 0 2px color-mix(in srgb, var(--arl-theme-color) 20%, transparent);
}
.operator-text-input {
  flex: 1;
  min-width: 0;
  box-shadow: none !important;
  font-size: 12px;
}
.operator-divider {
  width: 1px;
  height: 14px;
  background: var(--arl-border-color);
  flex-shrink: 0;
}
.operator-op-select {
  width: 70px;
  flex-shrink: 0;
  box-shadow: none !important;
  font-size: 12px;
}
.operator-op-select-wide {
  width: 130px !important;
  min-width: 130px;
}
.operator-op-select :deep(.ant-select-selector) {
  height: 22px !important;
  padding: 0 4px !important;
  font-size: 12px !important;
}

/* 底部操作行与状态提示 */
.filter-footer-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-top: 6px;
  padding-top: 4px;
  border-top: 1px dashed color-mix(in srgb, var(--arl-border-color) 80%, transparent);
}

.filter-badge-status {
  display: flex;
  align-items: center;
  gap: 5px;
  font-size: 11px;
  color: var(--arl-text-secondary);
}

.active-indicator-dot {
  width: 5px;
  height: 5px;
  border-radius: 50%;
  background: var(--arl-theme-color);
  animation: filter-dot-pulse 2s infinite;
}

@keyframes filter-dot-pulse {
  0% { opacity: 0.6; transform: scale(0.9); }
  50% { opacity: 1; transform: scale(1.2); }
  100% { opacity: 0.6; transform: scale(0.9); }
}

.filter-idle-text {
  color: var(--arl-text-secondary);
  opacity: 0.7;
}

.filter-action-btns {
  display: flex;
  align-items: center;
  gap: 6px;
}

.fade-slide-enter-active,
.fade-slide-leave-active {
  transition: all 0.25s ease-in-out;
}
.fade-slide-enter-from,
.fade-slide-leave-to {
  opacity: 0;
  transform: translateY(-6px);
}

.asset-filter-operator { width: 85px; box-shadow: none; }
.asset-filter-operator-wide { width: 130px; }
.asset-status-field-wide :deep(.ant-form-item-control) { width: 270px; }

/* 页签数量徽标：与资产组详情页 ASM 视图保持同一视觉语言 */
.asm-tab-item {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 12px;
}

.asm-tab-badge {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 16px;
  height: 14px;
  padding: 0 4px;
  border-radius: 7px;
  font-size: 10px;
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-weight: 500;
  background: var(--arl-bg-light);
  color: var(--arl-text-secondary);
  transition: all 0.2s;
}

.asm-tab-badge.has-data {
  background: color-mix(in srgb, var(--arl-theme-color) 12%, transparent);
  color: var(--arl-theme-color);
  font-weight: 600;
}

/* 全库 / 资产组范围的显式标注：两页 tab 结构一致，需明确各自数据范围避免误读 */
.scope-hint-line {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 10px;
  font-size: 12px;
  line-height: 1.5;
  color: var(--arl-text-secondary);
}

.scope-hint-tag {
  flex-shrink: 0;
  padding: 1px 8px;
  border-radius: 10px;
  font-size: 12px;
  font-weight: 500;
  color: var(--arl-theme-color);
  background: var(--arl-theme-soft-bg);
  border: 1px solid var(--arl-theme-soft-border);
}
.site-header { line-height: 1.5; word-break: break-all; }
.site-img { width: 16px; height: 16px; margin-right: 8px; vertical-align: middle; }
.site-word { color: var(--arl-text-color) !important; font-size: 14px !important; margin-top: 4px; margin-bottom: 0; line-height: 1.5; }
.add-tag { color: var(--arl-text-color); cursor: pointer; font-size: 12px; margin-left: 8px; border: 1px dashed var(--arl-border-color); padding: 0 7px; border-radius: 2px; background: var(--arl-bg-light); transition: all 0.3s; }
.add-tag:hover {  }
.mt5 { margin-top: 5px; }

.scroll-x { background: transparent; border: none; padding: 8px; width: 100%; max-width: 600px; overflow-x: auto; overflow-y: hidden; }
.scroll-x pre { margin: 0; padding: 0; background-color: transparent; border: none; font-family: Consolas, Menlo, Courier, monospace; font-size: 12px; line-height: 1.5; color: var(--arl-text-color); opacity: 0.65; white-space: pre; word-wrap: normal; }
.scroll-x::-webkit-scrollbar { height: 6px; }
.scroll-x::-webkit-scrollbar-track { background: transparent; }
.scroll-x::-webkit-scrollbar-thumb { background-color: rgba(144, 147, 153, 0.3); border-radius: 4px; }
.scroll-x::-webkit-scrollbar-thumb:hover { background-color: rgba(144, 147, 153, 0.6); }

.asset-search-page.is-virtual-mode {
  height: calc(100vh - 64px);
  min-height: auto !important;
  overflow: hidden;
  display: flex;
  flex-direction: column;
}

.asset-search-page.is-virtual-mode :deep(.ant-table-wrapper) {
  flex: 1;
  min-height: 0;
  overflow: hidden;
}

.asset-engine-label { font-size: 13px; color: var(--arl-text-secondary); }
.asset-search-row-gap { row-gap: 10px; }
.asset-entry-tag { background: var(--arl-bg-light); color: var(--arl-text-color); border-color: var(--arl-border-color); }
.asset-field-hint { color: var(--arl-text-color); opacity: 0.45; margin-top: 2px; }
.asset-section-heading { font-weight: 600; font-size: 14px; margin-bottom: 12px; }
.asset-option-label { width: 120px; text-align: right; margin-right: 12px; font-weight: 500; }
.asset-option-value { flex: 1; color: var(--arl-text-color); }
.asset-risk-form { margin-top: 20px; }
.asset-risk-count { margin-left: 104px; color: var(--arl-text-color); margin-top: 16px; }
</style>
