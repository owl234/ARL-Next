<template>
  <div :class="['asset-search-page', 'arl-page-container', { 'is-virtual-mode': pagination.pageSize >= 100, 'page-wide-text': assetLocale !== 'zh-CN' }]">

    <!-- 1. 统一吸顶 Hero 控制卡片：顶栏胶囊 + 范围上下文条 + 12维页签 + 行级批量工具栏 -->
    <div ref="actionBarRef" class="arl-hero-card">
      <div class="arl-hero-unified-bar">
        <div class="arl-hero-left">
          <div class="arl-hero-title">
            <span class="title-text">{{ assetText('navigation.assetSearch') }}</span>
          </div>

          <div class="arl-capsule-switcher" role="tablist" :aria-label="assetText('assets.dataScopeLabel')">
            <button
              type="button"
              class="arl-capsule-item"
              :class="{ 'is-active': scopeMode === 'all' }"
              @click="handleScopeModeChange('all')"
            >
              <global-outlined class="capsule-icon" />
              <span>{{ assetText('assets.scopeModeAll') }}</span>
            </button>
            <button
              type="button"
              class="arl-capsule-item"
              :class="{ 'is-active': scopeMode === 'managed' }"
              @click="handleScopeModeChange('managed')"
            >
              <appstore-outlined class="capsule-icon" />
              <span>{{ assetText('assets.scopeModeManaged') }}</span>
            </button>
            <button
              type="button"
              class="arl-capsule-item"
              :class="{ 'is-active': scopeMode === 'group' }"
              @click="handleScopeModeChange('group')"
            >
              <apartment-outlined class="capsule-icon" />
              <span>{{ assetText('assets.scopeModeGroup') }}</span>
            </button>
            <button
              type="button"
              class="arl-capsule-item"
              :class="{ 'is-active': scopeMode === 'scope' }"
              @click="handleScopeModeChange('scope')"
            >
              <cluster-outlined class="capsule-icon" />
              <span>{{ assetText('assets.scopeModeScope') }}</span>
            </button>
          </div>
        </div>

        <div class="arl-hero-right">
          <a-button
            v-if="tabConfig[effectiveTab]?.exportName"
            size="small"
            :disabled="!scopeResolution.ready"
            @click="handleExport"
          >
            <template #icon><download-outlined /></template>
            {{ assetText('tasks.exportAssetType', { type: tabConfig[effectiveTab].exportName }) }}
          </a-button>

          <a-button
            v-if="activeTab === 'site'"
            type="primary"
            size="small"
            :disabled="!scopeResolution.ready"
            @click="openRiskModal"
          >
            <template #icon><thunderbolt-outlined /></template>
            {{ assetText('tasks.createRiskScanningTask') }}
          </a-button>
        </div>
      </div>

      <!-- 范围上下文条：条件二级选择器 + 显式口径标注 + 范围快捷操作 -->
      <div class="scope-context-bar">
        <div class="scope-context-left">
          <a-select
            v-if="scopeMode === 'group'"
            v-model:value="selectedGroupId"
            size="small"
            show-search
            allow-clear
            option-filter-prop="label"
            :loading="orgGroupLoading"
            :placeholder="assetText('assets.selectOrganizationGroupPlaceholder')"
            class="scope-picker-select"
            @dropdownVisibleChange="open => { if (open) fetchOrgGroups(); }"
            @change="handleOrgGroupChange"
          >
            <a-select-option value="unassigned" :label="assetText('assets.ungrouped')">
              {{ assetText('assets.ungrouped') }}
            </a-select-option>
            <a-select-option
              v-for="g in orgGroupOptions"
              :key="g._id"
              :value="g._id"
              :label="g.name"
            >
              <span>{{ g.name }}</span>
              <span v-if="g.scope_count != null" class="scope-opt-count">({{ g.scope_count }})</span>
            </a-select-option>
          </a-select>

          <AssetScopeSelect
            v-else-if="scopeMode === 'scope'"
            v-model:value="selectedScopeIds"
            mode="multiple"
            size="small"
            max-tag-count="responsive"
            :placeholder="assetText('assets.selectAssetGroupsPlaceholder')"
            class="scope-picker-multi"
            @change="handleScopeIdsChange"
          />

          <div class="scope-hint-line">
            <span class="scope-hint-tag" :class="{ 'is-scoped': isScopedMode }">{{ scopeHintInfo.tag }}</span>
            <span class="scope-hint-desc">{{ scopeHintInfo.desc }}</span>
          </div>
        </div>

        <div v-if="scopeResolution.singleScopeId || scopeMode !== 'all'" class="scope-context-right">
          <a-button
            v-if="scopeResolution.singleScopeId"
            type="link"
            size="small"
            class="scope-shortcut-btn"
            @click="goToAssetGroupDetail(scopeResolution.singleScopeId)"
          >
            {{ assetText('assets.openAssetGroupDetail') }}
            <right-outlined />
          </a-button>
          <a-button
            v-if="scopeMode !== 'all'"
            size="small"
            @click="resetToAllScope"
          >
            <template #icon><undo-outlined /></template>
            {{ assetText('assets.backToAllAssets') }}
          </a-button>
        </div>
      </div>

      <!-- 12 维资产标签页（复用全局 .arl-tab-item / .arl-tab-badge 计数规范） -->
      <a-tabs v-model:activeKey="activeTab" type="card" size="small" class="arl-detail-tabs asm-tabs-nav">
        <a-tab-pane v-for="t in assetTabList" :key="t.key">
          <template #tab>
            <span class="arl-tab-item">
              <span>{{ t.label }}</span>
              <span
                v-if="getOverviewTabCount(t.key) !== undefined"
                class="arl-tab-badge"
                :class="{ 'has-data': (getOverviewTabCount(t.key) || 0) > 0 }"
              >{{ getOverviewTabCount(t.key) === null ? '-' : getOverviewTabCount(t.key) }}</span>
            </span>
          </template>
        </a-tab-pane>
      </a-tabs>

      <!-- 紧凑单行工具栏：左侧分类与筛选控制，右侧纯行级批量操作 -->
      <div class="arl-toolbar-row asm-toolbar-row">
        <div class="arl-filter-group">
          <span class="toolbar-title-text">{{ assetText('assets.categoryHeading', { category: currentTabLabel }) }}</span>
          <span class="toolbar-meta-count">
            {{ assetText('assets.recordCount', { count: pagination.total || 0 }) }}
          </span>

          <a-button
            v-if="activeSearchFields.length"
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
            <down-outlined v-if="!isAdvancedFilterOpen" class="filter-toggle-arrow" />
            <up-outlined v-else class="filter-toggle-arrow" />
          </a-button>

          <a-button
            v-if="activeFilterCount > 0"
            size="small"
            @click="resetSearch"
          >
            <template #icon><undo-outlined /></template>
            {{ assetText('assets.reset') }}
          </a-button>
        </div>

        <div class="arl-actions-group">
          <a-button v-if="hasSelected" size="small" @click="clearSelection">
            {{ assetText('tasks.clearSelection') }}
          </a-button>

          <a-button
            v-if="activeTab === 'site' && canRowSelect"
            size="small"
            :disabled="!hasSelected"
            @click="openBatchNoteModal"
          >
            <template #icon><file-text-outlined /></template>
            {{ hasSelected ? assetText('assets.batchAddNoteCount', { count: selectedRowKeys.length }) : assetText('assets.batchAddNote') }}
          </a-button>

          <a-tooltip
            v-if="tabConfig[effectiveTab]?.deleteUrl"
            :title="isMultiScopeStatFinger ? assetText('assets.multiScopeStatFingerDeleteDisabled') : ''"
          >
            <a-button
              danger
              size="small"
              :disabled="!hasSelected || isMultiScopeStatFinger || !scopeResolution.ready"
              @click="handleBatchDelete"
            >
              <template #icon><delete-outlined /></template>
              {{ hasSelected ? assetText('assets.batchDeleteCount', { count: selectedRowKeys.length }) : assetText('tasks.deleteSelected') }}
            </a-button>
          </a-tooltip>
        </div>
      </div>
    </div>

    <!-- 2. 独立可折叠多字段筛选卡片（置于吸顶 Hero 外部，滚动列表时释放视口空间） -->
    <transition name="fade-slide">
      <div
        v-show="isAdvancedFilterOpen"
        v-if="activeSearchFields.length"
        ref="filterCardRef"
        class="arl-filter-card asset-filter-panel"
      >
        <a-form :label-wrap="true" :model="searchForm" class="filter-grid-form">
          <a-row :gutter="[12, 6]">
            <a-col
              v-for="field in activeSearchFields.filter(f => !f.hidden)"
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

    <div class="arl-table-card">
    <a-table :sticky="pagination.pageSize >= 100 ? false : stickyConfig"
        :loading="loading"
        :dataSource="dataSource"
        :columns="tableColumns"
        :pagination="false"
        :scroll="pagination.pageSize >= 100 ? { y: tableScrollY, x: 'max-content' } : { x: 'max-content' }"
        :virtual="pagination.pageSize >= 100"
        size="small"
        :rowKey="getAssetRowKey"
        :row-selection="canRowSelect ? { selectedRowKeys: selectedRowKeys, onChange: onSelectChange, preserveSelectedRowKeys: true } : null"
        @change="handleTableSortChange"
    >
            <template #bodyCell="{ column, record, index }">
        <template v-if="column.key === 'index'">
          <a style="">{{ (pagination.current - 1) * pagination.pageSize + index + 1 }}</a>
        </template>
        <template v-else-if="column.key === 'scope_name'">
          <a-tag
            v-if="record.scope_id"
            color="geekblue"
            class="scope-name-tag"
            @click.stop="goToAssetGroupDetail(record.scope_id, record.scope_name)"
          >
            {{ record.scope_name || record.scope_id }}
          </a-tag>
          <span v-else>-</span>
        </template>
<!--表格-站点列-->
        <template v-else-if="column.key === 'site'">
          <div class="site-header">
            <div class="asset-primary-row">
              <a :href="record.site || record.url" target="_blank" style="font-weight: 500; word-break: break-all;">
                <img v-if="record.favicon && record.favicon.data" :src="`data:image/png;base64,${record.favicon.data}`" class="site-img" />
                <img v-else-if="typeof record.favicon === 'string'" :src="`data:image/png;base64,${record.favicon}`" class="site-img" />

                {{ record.site || record.url }}
              </a>
              <button
                v-if="isScopedMode && record.scope_id"
                type="button"
                class="chain-action-btn"
                @click.stop="openChainDrawer(record.hostname || record.site || record.url, record.scope_id)"
              >
                <compass-outlined /><span>{{ assetText('assets.profile') }}</span>
              </button>
            </div>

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

        <template v-else-if="column.key === 'status' || column.key === 'status_code'">
          <a-tag
            v-if="record[column.key] != null && record[column.key] !== ''"
            :color="getHttpStatusColor(record[column.key])"
            class="arl-mono asset-status-tag"
          >
            {{ record[column.key] }}
          </a-tag>
          <span v-else>-</span>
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
        <template v-else-if="column.key === 'ip'">
          <div class="asset-primary-row">
            <span class="arl-mono" style="font-weight: 500;">{{ record.ip || '-' }}</span>
            <button
              v-if="isScopedMode && record.scope_id && record.ip"
              type="button"
              class="chain-action-btn"
              @click.stop="openChainDrawer(record.ip, record.scope_id)"
            >
              <compass-outlined /><span>{{ assetText('assets.profile') }}</span>
            </button>
          </div>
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

          <div v-else-if="typeof record.domain === 'string'" class="asset-primary-row">
            <span style="word-break: break-all;">{{ record.domain }}</span>
            <button
              v-if="isScopedMode && record.scope_id && record.domain"
              type="button"
              class="chain-action-btn"
              @click.stop="openChainDrawer(record.domain, record.scope_id)"
            >
              <compass-outlined /><span>{{ assetText('assets.profile') }}</span>
            </button>
          </div>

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
            :show-secondary="isScopedMode || ['service', 'cip', 'stat_finger'].includes(effectiveTab)"
            :secondary-mode="isScopedMode ? 'update' : 'latest'"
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

        <template v-else-if="column.key === 'vuln_severity'">
          <a-tag
            v-if="record.vuln_severity"
            :color="getNucleiSeverityMeta(record.vuln_severity).color || undefined"
            :class="['asset-severity-tag', getNucleiSeverityMeta(record.vuln_severity).cls]"
          >
            {{ getNucleiSeverityMeta(record.vuln_severity).label }}
          </a-tag>
          <span v-else>-</span>
        </template>

        <template v-else-if="column.key === 'verify_data'">
          <div class="asset-verify-data">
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
          <div class="asset-verify-command">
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
      <template #emptyText>
        <a-button v-if="pagination.failed" type="link" :loading="loading" @click="fetchData()">
          {{ assetText('pages.retryPage', { page: pagination.current }) }}
        </a-button>
        <ArlEmpty v-else
          :description="!scopeResolution.ready
            ? (scopeMode === 'group' ? assetText('assets.orgGroupScopeEmptyHint') : assetText('assets.scopeSelectEmptyHint'))
            : assetText('assets.noAssetData')"
        />
      </template>
    </a-table>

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
    </div>

    <ChainDrawer
      v-model:open="chainDrawerOpen"
      :scope-id="chainDrawerScopeId"
      :target="chainDrawerTarget"
      @note-updated="handleSiteNoteUpdated"
    />

    <SiteNoteDrawer
      v-model:open="siteNoteDrawerOpen"
      :site="siteNoteDrawerSite"
      :site-title="siteNoteDrawerTitle"
      :status="siteNoteDrawerStatus"
      :source-type="isScopedMode ? 'asset_site' : 'site'"
      :scope-id="siteNoteDrawerScopeId"
      :task-id="siteNoteDrawerTaskId"
      @updated="handleSiteNoteUpdated"
    />

    <BatchSiteNoteModal
      v-model:open="batchNoteModalOpen"
      :sites="batchNoteSites"
      :selected-count="selectedRowKeys.length"
      source-type="batch"
      :scope-id="scopeResolution.singleScopeId || ''"
      @submitted="handleBatchNoteSubmitted"
    />

    <WihApiDetailsDrawer v-model:open="wihApiDetailsOpen" :record="wihApiDetailsRecord" :context-key="route.fullPath + ':' + activeTab" />

    <!-- 综合C段详情弹窗 (提取为组件) -->
    <CidrDetailModal v-model:open="cipDetailModalVisible" :record="currentCidrRecord" />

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

    <!-- 指纹统计关联站点弹窗（收归单根节点内并对齐全站主题弹窗壳） -->
    <a-modal
      v-model:open="fingerModalVisible"
      :title="assetText('tasks.websitesWithFingerprintName', { name: currentFingerName })"
      :footer="null"
      width="800px"
      wrapClassName="arl-theme-modal"
      rootClassName="arl-theme-modal"
    >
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
          <template v-else-if="column.key === 'scope_name'">
            <a-tag
              v-if="record.scope_id"
              color="geekblue"
              class="scope-name-tag"
              @click.stop="goToAssetGroupDetail(record.scope_id, record.scope_name)"
            >
              {{ record.scope_name || record.scope_id }}
            </a-tag>
            <span v-else>-</span>
          </template>
          <template v-else-if="column.key === 'site'">
            <a :href="record.site || record.url" target="_blank">{{ record.site || record.url }}</a>
          </template>
          <template v-else-if="column.key === 'status'">
            <a-tag
              v-if="record.status != null && record.status !== ''"
              :color="getHttpStatusColor(record.status)"
              class="arl-mono asset-status-tag"
            >
              {{ record.status }}
            </a-tag>
            <span v-else>-</span>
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

  </div>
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
import AssetScopeSelect from '../components/AssetScopeSelect.vue';
import ArlEmpty from '../components/ArlEmpty.vue';
import ChainDrawer from '../components/ChainDrawer.vue';
import SiteNoteCell from '../components/SiteNoteCell.vue';
import SiteNoteDrawer from '../components/SiteNoteDrawer.vue';
import BatchSiteNoteModal from '../components/BatchSiteNoteModal.vue';
import { applySiteNoteSummaryToList, applyBatchNoteSummariesToList } from '../utils/siteNotes';
import HttpStatusFilter from '../components/HttpStatusFilter.vue';
import {
  buildAssetFilterParams,
  buildAssetSortOrder,
  extractTableSortState,
  formatAssetFilterOperator,
  parseAssetSearchDeepLink,
  buildAssetSearchScopeParams,
  buildAssetSearchRouteQuery,
  normalizeAssetScopeIds,
  MAX_ASSET_SEARCH_SCOPE_IDS,
} from '../utils/assetFilters';
import { message, Modal } from 'ant-design-vue';
import {
  SearchOutlined,
  UndoOutlined,
  DownloadOutlined,
  ThunderboltOutlined,
  FilterOutlined,
  DownOutlined,
  UpOutlined,
  RightOutlined,
  CompassOutlined,
  DeleteOutlined,
  ExclamationCircleOutlined,
  FileTextOutlined,
  GlobalOutlined,
  AppstoreOutlined,
  ApartmentOutlined,
  ClusterOutlined
} from '@ant-design/icons-vue';
import CidrDetailModal from '../components/CidrDetailModal.vue';
import WihApiDetailsDrawer from '../components/WihApiDetailsDrawer.vue';
import { isApiEndpointRecord } from '../utils/wihApi';
import { useGlobalPageSize } from '../utils/useGlobalPageSize';
import {
  createTabStateCache,
  assetMutationVersion,
  deletedScopeIdSet,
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

const getHttpStatusColor = (status) => {
  const code = Number(status);
  if (!Number.isFinite(code) || code <= 0) return 'default';
  if (code >= 200 && code < 300) return 'green';
  if (code >= 300 && code < 400) return 'blue';
  if (code >= 400 && code < 500) return 'orange';
  if (code >= 500 && code < 600) return 'red';
  return 'default';
};

const getNucleiSeverityMeta = (severity) => {
  const level = String(severity || '').trim().toLowerCase();
  if (level === 'critical') return { color: 'red', cls: 'asset-severity-critical', label: assetText('assets.critical') };
  if (level === 'high') return { color: '', cls: 'asset-severity-high', label: assetText('assets.high') };
  if (level === 'medium') return { color: 'gold', cls: '', label: assetText('assets.medium') };
  if (level === 'low') return { color: 'blue', cls: '', label: assetText('assets.low') };
  if (level === 'info' || level === 'informational') return { color: 'default', cls: '', label: assetText('assets.informational') };
  return { color: 'default', cls: '', label: severity || '-' };
};

const filterCardRef = ref(null);
const filterCardHeight = ref(0);
let filterCardObserver = null;

const updateFilterCardHeight = () => {
  const el = filterCardRef.value;
  if (!el || !isAdvancedFilterOpen.value) {
    filterCardHeight.value = 0;
    return;
  }
  const rect = typeof el.getBoundingClientRect === 'function' ? el.getBoundingClientRect() : null;
  filterCardHeight.value = rect && rect.height > 0 ? rect.height : 0;
};

const windowHeight = ref(typeof window !== 'undefined' ? window.innerHeight : 900);
const onWindowResize = () => {
  windowHeight.value = window.innerHeight;
  updateFilterCardHeight();
};

// 动态测算可用纵向高度（100条/页虚拟滚动模式）：
// windowHeight 扣除 Header(64px) + 容器 padding(32px) + Hero 卡片及间距 + 展开态外置筛选面板 + 表格卡片内边距/表头/分页栏
const tableScrollY = computed(() => {
  const barHeight = actionBarHeight.value || 180;
  const extraFilter = isAdvancedFilterOpen.value && filterCardHeight.value > 0
    ? filterCardHeight.value + 12
    : 0;
  const available = windowHeight.value - barHeight - extraFilter - 220;
  return Math.max(220, available);
});

const route = useRoute();
const router = useRouter();
const isHydrating = ref(true);
const activeTab = ref(route.query.tab === 'npoc_service' ? 'service' : (route.query.tab || 'site'));
const effectiveTab = computed(() => activeTab.value);
const loading = ref(false);
const dataSource = ref([]);

// 顶部四档「数据范围」上下文（与 URL query 双向同步，不写入 localStorage）
const scopeMode = ref('all');
const selectedGroupId = ref(undefined);
const selectedScopeIds = ref([]);
const orgGroupOptions = ref([]);
const orgGroupLoading = ref(false);
let orgGroupLoaded = false;

const scopeResolution = computed(() => {
  if (typeof buildAssetSearchScopeParams !== 'function') {
    return {
      scopeMode: 'all',
      isScoped: false,
      ready: true,
      isMultiScope: false,
      singleScopeId: '',
      queryParams: {},
      overviewParams: {},
    };
  }
  return buildAssetSearchScopeParams({
    scopeMode: scopeMode.value,
    groupId: selectedGroupId.value || '',
    scopeIds: selectedScopeIds.value,
  });
});

const isScopedMode = computed(() => scopeResolution.value.isScoped);
const isMultiScope = computed(() => scopeResolution.value.isMultiScope);
const isMultiScopeStatFinger = computed(() => isScopedMode.value && isMultiScope.value && effectiveTab.value === 'stat_finger');

const getScopeSignature = () => {
  const res = scopeResolution.value;
  return `${res.scopeMode}|${res.ready}|${JSON.stringify(res.queryParams)}`;
};

const resolveEndpointUrl = (baseUrl) => {
  if (!baseUrl) return '';
  if (!isScopedMode.value) return baseUrl;
  return baseUrl.startsWith('/asset_') ? baseUrl : `/asset_${baseUrl.slice(1)}`;
};

const scopeHintInfo = computed(() => {
  const mode = scopeMode.value;
  if (mode === 'managed') {
    return {
      tag: assetText('assets.managedScopeTag'),
      desc: assetText('assets.managedScopeHint'),
    };
  }
  if (mode === 'group') {
    if (!scopeResolution.value.ready) {
      return {
        tag: assetText('assets.orgGroupScopeTag'),
        desc: assetText('assets.orgGroupScopeEmptyHint'),
      };
    }
    return {
      tag: assetText('assets.orgGroupScopeTag'),
      desc: assetText('assets.orgGroupScopeHint'),
    };
  }
  if (mode === 'scope') {
    const count = selectedScopeIds.value.length;
    if (count === 0) {
      return {
        tag: assetText('assets.scopeModeScope'),
        desc: assetText('assets.scopeSelectEmptyHint'),
      };
    }
    if (count === 1) {
      return {
        tag: assetText('assets.singleScopeHintTag'),
        desc: assetText('assets.singleScopeHint'),
      };
    }
    return {
      tag: assetText('assets.multiScopeHintTag', { count }),
      desc: assetText('assets.multiScopeHint'),
    };
  }
  return {
    tag: assetText('assets.allAssets'),
    desc: assetText('assets.statisticsAndSearchesCoverAllAssetsAcrossAll'),
  };
});

const fetchOrgGroups = async (force = false) => {
  if (orgGroupLoading.value || (orgGroupLoaded && !force)) return;
  orgGroupLoading.value = true;
  try {
    const res = await request.get('/asset_group/', { params: { size: 1000 } });
    if (res.code === 200) {
      orgGroupOptions.value = res.items || [];
      orgGroupLoaded = true;
    }
  } catch (e) {
    console.error('获取集团列表失败', e);
  } finally {
    orgGroupLoading.value = false;
  }
};

const goToAssetGroupDetail = (scopeId, scopeName = '') => {
  if (!scopeId) return;
  router?.push?.({
    path: '/groupAssetsManagement/groupAssetsDetail',
    query: {
      scope_id: scopeId,
      view: 'asm',
      ...(scopeName ? { targetName: scopeName } : {}),
    },
  });
};

// 全链路画像抽屉（仅在 asset_* 模式下由站点/域名/IP 行触发）
const chainDrawerOpen = ref(false);
const chainDrawerScopeId = ref('');
const chainDrawerTarget = ref('');
const openChainDrawer = (target, scopeId) => {
  if (!target || !scopeId) return;
  chainDrawerScopeId.value = String(scopeId);
  chainDrawerTarget.value = String(target);
  chainDrawerOpen.value = true;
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
  { key: 'nuclei_result', label: 'Nuclei' }
];

// 各维度总量徽标：一次请求取回资产集合计数，供 12 个页签展示（服务页签已融合 Nmap 与 Python 插件服务）
// 取值为 null 表示该维度计数失败，徽标显示 "-" 而非 0
const overviewCounts = ref({});
let overviewReqSeq = 0;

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
  const resScope = scopeResolution.value;
  if (!resScope.ready) {
    overviewCounts.value = {};
    return;
  }
  const reqSeq = ++overviewReqSeq;
  try {
    const reqConfig = Object.keys(resScope.overviewParams).length
      ? { params: resScope.overviewParams }
      : undefined;
    const res = reqConfig
      ? await request.get('/asset_overview/count', reqConfig)
      : await request.get('/asset_overview/count');
    if (reqSeq !== overviewReqSeq) return;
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
const fingerModalColumns = computed(() => {
  const cols = [
    { get title() { return assetText('tasks.no'); }, key: 'index', width: 60, align: 'center' },
    { get title() { return assetText('tasks.websiteUrl'); }, key: 'site', width: 280 },
  ];
  if (isScopedMode.value && isMultiScope.value) {
    cols.push({ get title() { return assetText('assets.belongingAssetGroup'); }, key: 'scope_name', width: 150 });
  }
  cols.push(
    { get title() { return assetText('tasks.title'); }, key: 'title', dataIndex: 'title', width: 200 },
    { get title() { return assetText('tasks.statusCode'); }, key: 'status', dataIndex: 'status', width: 100 }
  );
  return cols;
});

const openFingerModal = async (fingerName) => {
  if (!scopeResolution.value.ready) return;
  currentFingerName.value = fingerName;
  fingerModalVisible.value = true;
  fingerModalLoading.value = true;
  fingerModalData.value = [];
  try {
    const endpoint = resolveEndpointUrl('/site/');
    const res = await request.get(endpoint, {
      params: {
        ...scopeResolution.value.queryParams,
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

// 高级筛选折叠状态（默认收起，释放首屏数据行空间；携带深链过滤参数时自动展开）
const isAdvancedFilterOpen = ref(false);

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
const pagination = reactive({ current: 1, pageSize: globalPageSize.value, total: 0, totalQuery: null, failed: false });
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
      {
        get label() { return assetText('assets.noteStatus'); },
        key: 'has_note',
        type: 'select',
        options: [
          { get label() { return assetText('assets.hasNotesOption'); }, value: 'true' },
          { get label() { return assetText('assets.noNotesOption'); }, value: 'false' },
        ]
      },
      { get label() { return assetText('assets.noteKeyword'); }, key: 'note', operator: '=' },
      { get label() { return assetText('tasks.discoveredAt'); }, key: 'save_date', type: 'dateRange' }
    ],
    cols: [
      { get title() { return assetText('tasks.no'); }, key: 'index', width: 60, align: 'center' },
      { get title() { return assetText('tasks.websites'); }, key: 'site', width: 250 },
      { get title() { return assetText('tasks.statusCode'); }, dataIndex: 'status', key: 'status', width: 100, align: 'center' },
      { get title() { return assetText('tasks.title'); }, dataIndex: 'title', key: 'title', width: 200 },
      { get title() { return assetText('assets.siteNotes'); }, key: 'note', width: 220 },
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

const updateDateSearchField = {
  get label() { return assetText('assets.updatedAtLabel'); },
  key: 'update_date',
  type: 'dateRange',
};

const getActiveSearchFields = (tabKey = effectiveTab.value) => {
  const baseFields = tabConfig[tabKey]?.searchFields || [];
  if (!isScopedMode.value) return baseFields;
  if (baseFields.some(f => f?.key === 'update_date')) return baseFields;
  return [...baseFields, updateDateSearchField];
};

const activeSearchFields = computed(() => getActiveSearchFields(effectiveTab.value));

const scopeNameColumn = {
  get title() { return assetText('assets.belongingAssetGroup'); },
  dataIndex: 'scope_name',
  key: 'scope_name',
  width: 170,
};

const columns = ref(tabConfig[effectiveTab.value]?.cols || tabConfig.site.cols);
const sortState = reactive({ field: '', order: null });
const tableColumns = computed(() => {
  const scoped = isScopedMode.value;
  const showScopeCol = scoped && isMultiScope.value && effectiveTab.value !== 'stat_finger';
  const mapped = (columns.value || []).map(col => {
    const colField = col.key || col.dataIndex;
    const isTimeCol = col.key === 'save_date';
    if (!col?.sorter && !isTimeCol) return col;
    return {
      ...col,
      get title() {
        if (isTimeCol && scoped) return assetText('assets.discoveredUpdatedAtLabel');
        return col.title;
      },
      ...(col?.sorter ? { sortOrder: sortState.field === colField ? sortState.order : null } : {}),
    };
  });
  if (showScopeCol && mapped.length >= 2 && !mapped.some(c => c.key === 'scope_name')) {
    mapped.splice(2, 0, scopeNameColumn);
  }
  return mapped;
});

const getAssetRowKey = (record) => record?._id || record?.id || record?.name || record?.cidr_ip;
const selectedRowKeys = ref([]);
const selectionTracker = createSelectionLabelTracker();
const selectedSiteUrlMap = new Map();
const hasSelected = computed(() => selectedRowKeys.value.length > 0);
const canRowSelect = computed(() => Boolean(tabConfig[effectiveTab.value]?.deleteUrl) && !isMultiScopeStatFinger.value && scopeResolution.value.ready);
let lastObservedMutationVersion = assetMutationVersion.value;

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

const formatSelectionLabel = (tabKey, row) => {
  const base = getAssetRecordDisplayLabel(tabKey, row);
  if (typeof isScopedMode !== 'undefined' && isScopedMode.value && typeof isMultiScope !== 'undefined' && isMultiScope.value && row?.scope_id) {
    const sName = row.scope_name || row.scope_id;
    return `${base} · [${sName}]`;
  }
  return base;
};

const onSelectChange = (keys, selectedRows) => {
  selectedRowKeys.value = keys;
  const tabKey = effectiveTab.value;
  selectionTracker.syncSelection(
    keys,
    selectedRows,
    dataSource.value,
    getAssetRowKey,
    (row) => formatSelectionLabel(tabKey, row)
  );
  if (tabKey === 'site') {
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
const siteNoteDrawerScopeId = ref('');
const siteNoteDrawerTaskId = ref('');
const batchNoteModalOpen = ref(false);
const batchNoteSites = ref([]);

const openSiteNoteDrawer = (record) => {
  const siteUrl = record?.site || record?.url || '';
  if (!siteUrl) return;
  siteNoteDrawerSite.value = siteUrl;
  siteNoteDrawerTitle.value = record?.title || '';
  siteNoteDrawerStatus.value = record?.status ?? '';
  siteNoteDrawerScopeId.value = record?.scope_id || scopeResolution.value.singleScopeId || '';
  siteNoteDrawerTaskId.value = record?.task_id || '';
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
    message.warning(assetText('assets.noteNoValidSite'));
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

const handleBatchDelete = () => {
  const currentTab = effectiveTab.value;
  const config = tabConfig[currentTab];
  if (!config || !config.deleteUrl) {
    message.warning(assetText('tasks.thisAssetTypeDoesNotSupportBatchDeletion'));
    return;
  }
  if (isMultiScopeStatFinger.value) {
    message.warning(assetText('assets.multiScopeStatFingerDeleteDisabled'));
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
  const scoped = isScopedMode.value;
  const singleSid = scopeResolution.value.singleScopeId;

  Modal.confirm({
    title: assetText('tasks.confirmDeletion'),
    icon: createVNode(ExclamationCircleOutlined),
    width: 560,
    content: buildSelectionConfirmContent({
      alertType: scoped ? 'warning' : 'error',
      alertMessage: scoped
        ? assetText('assets.scopedMultiDeleteWarningTitle')
        : assetText('assets.globalCascadeDeleteWarningTitle'),
      alertDescription: scoped
        ? (singleSid ? assetText('assets.scopedCascadeDeleteHint') : assetText('assets.scopedMultiDeleteWarningDesc'))
        : assetText('assets.globalCascadeDeleteWarningDesc'),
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
        const deleteUrl = scoped ? resolveEndpointUrl(config.deleteUrl) : config.deleteUrl;
        const payload = scoped
          ? { _id: validKeys, ...(singleSid ? { scope_id: singleSid } : {}) }
          : { _id: validKeys, source_type: 'global' };
        if (currentTab === 'stat_finger') {
          payload.name = validKeys;
        }
        const res = await request.post(deleteUrl, payload);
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

let fetchReqSeq = 0;

// 支持全库与资产组/集团四档数据范围的统一检索
const fetchData = async () => {
  const currentTab = effectiveTab.value;
  const reqSeq = typeof fetchReqSeq === 'number' ? ++fetchReqSeq : 0;
  let totalQuery = null;
  pagination.failed = false;
  const config = tabConfig[currentTab];
  if (!config) {
    loading.value = false;
    return;
  }

  const resScope = typeof scopeResolution !== 'undefined'
    ? scopeResolution.value
    : { isScoped: false, ready: true, isMultiScope: false, singleScopeId: '', queryParams: {} };

  if (!resScope.ready) {
    dataSource.value = [];
    pagination.total = 0;
    loading.value = false;
    return;
  }

  const currentReqSig = typeof getScopeSignature === 'function' ? getScopeSignature() : 'all';
  const isCurrent = () => effectiveTab.value === currentTab
    && (typeof getScopeSignature !== 'function' || currentReqSig === getScopeSignature())
    && (typeof fetchReqSeq !== 'number' || reqSeq === fetchReqSeq);
  // 即使页码不变，筛选条件也可能已变；请求未完成前不可复用旧切片。
  tabCache.invalidateMemoryCache?.(effectiveTab.value);
  loading.value = true;
  try {
    const activeFields = typeof getActiveSearchFields === 'function'
      ? getActiveSearchFields(currentTab)
      : config.searchFields;
    const params = {
      page: pagination.current,
      size: pagination.pageSize,
      ...(resScope.queryParams || {}),
    };
    Object.assign(params, buildAssetFilterParams(searchForm.value, activeFields));
    const orderParam = typeof sortState !== 'undefined' && typeof buildAssetSortOrder === 'function'
      ? buildAssetSortOrder(sortState)
      : '';
    if (orderParam) {
      params.order = orderParam;
    }
    const endpoint = typeof resolveEndpointUrl === 'function' ? resolveEndpointUrl(config.url) : config.url;
    // 总数只属于同一范围和筛选条件，翻页失败不能把它误报为零。
    totalQuery = JSON.stringify([currentTab, endpoint, { ...params, page: undefined }]);
    const res = await request.get(endpoint, { params });
    if (!isCurrent()) return;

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
      pagination.totalQuery = totalQuery;
      lastFetchedPage = pagination.current;
      lastFetchedSize = pagination.pageSize;
      const labelFn = typeof formatSelectionLabel === 'function'
        ? (row) => formatSelectionLabel(currentTab, row)
        : (row) => getAssetRecordDisplayLabel(currentTab, row);
      selectionTracker.rememberRows(items, getAssetRowKey, labelFn);
      rememberSiteSelectionUrls(items);
      tabCache.updateMemoryCache(currentTab, dataSource.value, pagination.total, pagination.pageSize, pagination.current, totalQuery);
      tabCache.saveCurrentTab(currentTab, searchForm.value, pagination.current, typeof sortState !== 'undefined' ? { ...sortState } : undefined);
    } else {
      throw new Error('List request failed');
    }
  } catch (error) {
    if (!isCurrent()) return;
    dataSource.value = [];
    pagination.failed = true;
    if (!totalQuery || totalQuery !== pagination.totalQuery) pagination.total = 0;
    lastFetchedPage = 0;
    tabCache.invalidateMemoryCache?.(currentTab);
    message.error(assetText('tasks.failedToLoadAssetData'));
  } finally {
    if (isCurrent()) loading.value = false;
  }
};

const handleExport = async () => {
  const currentTab = effectiveTab.value;
  const config = tabConfig[currentTab];
  if (!config || !config.exportUrl) return;

  const resScope = typeof scopeResolution !== 'undefined'
    ? scopeResolution.value
    : { isScoped: false, ready: true, queryParams: {} };
  if (!resScope.ready) return;

  try {
    message.loading({ content: assetText('tasks.generatingTypeExport', { type: config.exportName }), key: 'export_data' });
    const activeFields = typeof getActiveSearchFields === 'function'
      ? getActiveSearchFields(currentTab)
      : config.searchFields;
    const params = {
      page: 1,
      size: 100000,
      ...(resScope.queryParams || {}),
    };
    Object.assign(params, buildAssetFilterParams(searchForm.value, activeFields));
    const exportUrl = typeof resolveEndpointUrl === 'function' ? resolveEndpointUrl(config.exportUrl) : config.exportUrl;
    const res = await request.get(exportUrl, { params, responseType: 'blob' });
    const isCert = currentTab === 'cert';
    const mimeType = isCert ? 'application/json;charset=utf-8' : 'text/plain;charset=utf-8';
    const ext = isCert ? 'json' : 'txt';

    const blob = new Blob([res], { type: mimeType });
    const downloadUrl = window.URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = downloadUrl;
    link.download = `${resScope.isScoped ? 'ARL_Scoped' : 'ARL_Global'}_${currentTab}_Export.${ext}`;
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
let lastSelfSyncedRouteSig = '';

const getRouteDeepLinkSignature = () => {
  const path = route.path || '/asset-search';
  const queryStr = JSON.stringify(route.query || {});
  return `${path}|${route.fullPath || ''}|${queryStr}`;
};

const syncScopeRouteQuery = () => {
  if (route.path && route.path !== '/asset-search') return;
  const nextQuery = typeof buildAssetSearchRouteQuery === 'function'
    ? buildAssetSearchRouteQuery({
        scopeMode: scopeMode.value,
        groupId: selectedGroupId.value || '',
        scopeIds: selectedScopeIds.value,
      })
    : {};
  const currQuery = route.query || {};
  const nextKeys = Object.keys(nextQuery);
  const currKeys = Object.keys(currQuery);
  const sameQuery = nextKeys.length === currKeys.length
    && nextKeys.every(k => String(currQuery[k] ?? '') === String(nextQuery[k] ?? ''));
  if (sameQuery) {
    lastAppliedDeepLinkSig = getRouteDeepLinkSignature();
    return;
  }
  lastAppliedDeepLinkSig = '';
  const res = router?.replace?.({ path: '/asset-search', query: nextQuery });
  lastSelfSyncedRouteSig = getRouteDeepLinkSignature();
  lastAppliedDeepLinkSig = lastSelfSyncedRouteSig;
  if (res && typeof res.then === 'function') {
    res.then(() => {
      lastSelfSyncedRouteSig = getRouteDeepLinkSignature();
      lastAppliedDeepLinkSig = lastSelfSyncedRouteSig;
    }).catch(() => {});
  }
};

const clearRouteQuery = () => {
  syncScopeRouteQuery();
};

const triggerScopeRefresh = ({ syncUrl = true } = {}) => {
  clearSelection();
  if (!isScopedMode.value && searchForm.value && 'update_date' in searchForm.value) {
    const nextForm = { ...searchForm.value };
    delete nextForm.update_date;
    searchForm.value = nextForm;
  }
  pagination.current = 1;
  lastFetchedPage = 1;
  tabCache.invalidateAllMemoryCaches();
  if (syncUrl) {
    syncScopeRouteQuery();
  }
  fetchOverviewCounts();
  fetchData();
};

const handleScopeModeChange = (nextMode) => {
  if (!nextMode || nextMode === scopeMode.value) return;
  scopeMode.value = nextMode;
  if (nextMode === 'all' || nextMode === 'managed') {
    selectedGroupId.value = undefined;
    selectedScopeIds.value = [];
  } else if (nextMode === 'group') {
    selectedScopeIds.value = [];
    fetchOrgGroups();
  } else if (nextMode === 'scope') {
    selectedGroupId.value = undefined;
  }
  triggerScopeRefresh({ syncUrl: true });
};

const handleOrgGroupChange = (val) => {
  selectedGroupId.value = val || undefined;
  triggerScopeRefresh({ syncUrl: true });
};

const handleScopeIdsChange = (ids) => {
  const maxLimit = typeof MAX_ASSET_SEARCH_SCOPE_IDS === 'number' ? MAX_ASSET_SEARCH_SCOPE_IDS : 100;
  const rawList = Array.isArray(ids) ? ids : [];
  if (rawList.length > maxLimit) {
    message.warning(assetText('assets.maxAssetGroupSelectionNotice'));
  }
  selectedScopeIds.value = typeof normalizeAssetScopeIds === 'function'
    ? normalizeAssetScopeIds(rawList)
    : rawList.slice(0, maxLimit);
  triggerScopeRefresh({ syncUrl: true });
};

const resetToAllScope = () => {
  scopeMode.value = 'all';
  selectedGroupId.value = undefined;
  selectedScopeIds.value = [];
  triggerScopeRefresh({ syncUrl: true });
};

const applyDeepLinkFromRoute = () => {
  if (route.path && route.path !== '/asset-search') return false;
  const sig = getRouteDeepLinkSignature();
  if (lastSelfSyncedRouteSig && sig === lastSelfSyncedRouteSig) {
    lastSelfSyncedRouteSig = '';
    lastAppliedDeepLinkSig = sig;
    return true;
  }

  const deepLink = parseAssetSearchDeepLink(route.query, tabConfig);
  if (!deepLink) return false;

  if (lastAppliedDeepLinkSig && sig === lastAppliedDeepLinkSig) {
    return true;
  }

  // 同步深链携带的「数据范围」上下文（未携带范围参数时复位至全库，确保仪表盘漏洞卡片与传统深链口径准确）
  const nextScope = deepLink.scope || { scopeMode: 'all', groupId: '', scopeIds: [] };
  const prevScopeSig = getScopeSignature();
  scopeMode.value = nextScope.scopeMode || 'all';
  selectedGroupId.value = nextScope.groupId || undefined;
  selectedScopeIds.value = Array.isArray(nextScope.scopeIds) ? [...nextScope.scopeIds] : [];
  if (scopeMode.value === 'group') {
    fetchOrgGroups();
  }
  const scopeChanged = prevScopeSig !== getScopeSignature();
  if (scopeChanged) {
    tabCache.invalidateAllMemoryCaches();
  }

  const targetTab = deepLink.tab || effectiveTab.value || 'site';
  const prevTab = activeTab.value;
  if (prevTab !== targetTab) {
    if (!isHydrating.value && prevTab && tabConfig[prevTab]) {
      tabCache.saveCurrentTab(prevTab, searchForm.value, pagination.current, { ...sortState });
    }
    suppressTabWatchTarget = targetTab;
    activeTab.value = targetTab;
  }

  clearSelection();
  // 外部带参下钻（含显式 tab 或筛选字段）时干净重置目标页签的历史筛选/操作符/排序与页码，确保结果数与来源卡片口径严格一致
  if (deepLink.tab || deepLink.hasFilters) {
    tabCache.resetTabState(targetTab);
    columns.value = tabConfig[targetTab].cols;
    searchForm.value = { ...deepLink.filters };
    sortState.field = '';
    sortState.order = null;
    if (deepLink.hasFilters) {
      isAdvancedFilterOpen.value = true;
    }
    tabCache.saveCurrentTab(targetTab, searchForm.value, 1, { field: '', order: null });
  } else {
    columns.value = tabConfig[targetTab].cols;
    if (!isScopedMode.value && searchForm.value && 'update_date' in searchForm.value) {
      const nextForm = { ...searchForm.value };
      delete nextForm.update_date;
      searchForm.value = nextForm;
    }
  }
  pagination.current = 1;
  lastFetchedPage = 1;

  lastAppliedDeepLinkSig = sig;
  if (scopeChanged && !isHydrating.value) {
    fetchOverviewCounts();
  }
  fetchData();
  return true;
};

const onSearch = () => {
  if (typeof syncScopeRouteQuery === 'function') {
    syncScopeRouteQuery();
  } else if (typeof clearRouteQuery === 'function') {
    clearRouteQuery();
  }
  pagination.current = 1;
  lastFetchedPage = 1;
  tabCache.saveCurrentTab(effectiveTab.value, searchForm.value, 1, typeof sortState !== 'undefined' ? { ...sortState } : undefined);
  fetchData();
};
const resetSearch = () => {
  if (typeof syncScopeRouteQuery === 'function') {
    syncScopeRouteQuery();
  } else if (typeof clearRouteQuery === 'function') {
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
    syncScopeRouteQuery();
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
    const cached = tabCache.getMemoryCache(currentTab, pagination.pageSize, pagination.current);
    if (cached) {
      ++fetchReqSeq;
      loading.value = false;
      dataSource.value = cached.dataSource;
      pagination.total = cached.total;
      pagination.totalQuery = cached.totalQuery;
      pagination.failed = false;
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
    if (applyDeepLinkFromRoute()) return;
    // 浏览器后退或菜单干净导航至无参 /asset-search 时，将非全库范围复位为全库
    if (Object.keys(route.query || {}).length === 0 && scopeMode.value !== 'all') {
      scopeMode.value = 'all';
      selectedGroupId.value = undefined;
      selectedScopeIds.value = [];
      triggerScopeRefresh({ syncUrl: false });
    }
  }
);

onMounted(() => {
  isPageActive = true;
  const restoredTab = tabCache.init();
  window.addEventListener('resize', onWindowResize);
  if (typeof ResizeObserver !== 'undefined') {
    filterCardObserver = new ResizeObserver(updateFilterCardHeight);
    if (filterCardRef.value) filterCardObserver.observe(filterCardRef.value);
  }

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

      const cached = tabCache.getMemoryCache(currentTab, pagination.pageSize, pagination.current);
      if (cached) {
        ++fetchReqSeq;
        loading.value = false;
        dataSource.value = cached.dataSource;
        pagination.total = cached.total;
        pagination.totalQuery = cached.totalQuery;
        pagination.failed = false;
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
    if (scopeMode.value === 'group') {
      fetchOrgGroups(true);
    }
  }

  // KeepAlive 复用时自动剔除在其他页面已删除的资产组 ID
  let prunedDeletedScopes = false;
  if (
    typeof deletedScopeIdSet !== 'undefined'
    && deletedScopeIdSet.size > 0
    && scopeMode.value === 'scope'
    && selectedScopeIds.value.length > 0
  ) {
    const surviving = selectedScopeIds.value.filter(id => !deletedScopeIdSet.has(String(id)));
    if (surviving.length !== selectedScopeIds.value.length) {
      selectedScopeIds.value = surviving;
      prunedDeletedScopes = true;
      tabCache.invalidateAllMemoryCaches();
      clearSelection();
      syncScopeRouteQuery();
    }
  }

  if (isFirstActivation) {
    isFirstActivation = false;
    if (mutated || prunedDeletedScopes) {
      fetchOverviewCounts();
      fetchData();
    }
    return;
  }

  // 优先响应来自仪表盘/资产组页/MCP 中心的外部深链参数；
  // 若从左侧菜单干净点击进入无参 /asset-search 且当前残留非全库范围，自动复位回全库避免隐藏过滤误导
  const deepLinkApplied = applyDeepLinkFromRoute();
  if (deepLinkApplied) {
    fetchOverviewCounts();
    return;
  }
  if (Object.keys(route.query || {}).length === 0 && scopeMode.value !== 'all') {
    scopeMode.value = 'all';
    selectedGroupId.value = undefined;
    selectedScopeIds.value = [];
    triggerScopeRefresh({ syncUrl: false });
    return;
  }

  fetchOverviewCounts();
  if (mutated || prunedDeletedScopes) {
    fetchData();
  }
});

watch([filterCardRef, isAdvancedFilterOpen], ([el, open], [prevEl]) => {
  if (filterCardObserver) {
    if (prevEl && prevEl !== el) filterCardObserver.unobserve(prevEl);
    if (el) filterCardObserver.observe(el);
  }
  if (!open) {
    filterCardHeight.value = 0;
  } else {
    nextTick(updateFilterCardHeight);
  }
});

onUnmounted(() => {
  window.removeEventListener('resize', onWindowResize);
  if (filterCardObserver) {
    filterCardObserver.disconnect();
    filterCardObserver = null;
  }
});



// 风险任务下发 (支持全库与资产组范围模式)
const riskVisible = ref(false);
const riskSubmitLoading = ref(false);
const policyOptions = ref([]);
const riskForm = reactive({ policy_id: undefined, name: '' });
const targetCount = ref(0);
const currentResultSetId = ref('');

const openRiskModal = async () => {
  const resScope = typeof scopeResolution !== 'undefined'
    ? scopeResolution.value
    : { isScoped: false, ready: true, singleScopeId: '', queryParams: {} };
  if (!resScope.ready) return;

  const selectedIds = hasSelected.value ? selectedRowKeys.value.filter(k => k != null && k !== '') : [];
  targetCount.value = selectedIds.length > 0 ? selectedIds.length : pagination.total;
  if (targetCount.value === 0) return message.warning(assetText('tasks.noAssetTargetsAreAvailableForScanning'));
  if (selectedIds.length > 500) return message.warning(assetText('assets.maxBatchDeleteLimitNotice'));

  riskForm.policy_id = undefined;
  riskForm.name = '';
  currentResultSetId.value = '';
  message.loading({ content: assetText('assets.preparingAllMatchingAssets'), key: 'risk_prepare' });

  try {
    const saveResultSetUrl = typeof resolveEndpointUrl === 'function'
      ? resolveEndpointUrl('/site/save_result_set/')
      : '/site/save_result_set/';
    const activeFields = typeof getActiveSearchFields === 'function'
      ? getActiveSearchFields(effectiveTab.value)
      : tabConfig[effectiveTab.value].searchFields;
    const policyPromise = request.get('/policy/', { params: { size: 1000 } });
    const resultSetPromise = selectedIds.length > 0
      ? request.post(saveResultSetUrl, {
          _id: selectedIds,
          ...(resScope.singleScopeId ? { scope_id: resScope.singleScopeId } : {}),
        })
      : request.get(saveResultSetUrl, {
          params: {
            ...(resScope.queryParams || {}),
            ...buildAssetFilterParams(searchForm.value, activeFields),
          },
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
    const singleSid = typeof scopeResolution !== 'undefined' ? scopeResolution.value.singleScopeId : '';
    const res = await request.post('/task/policy/', {
      name: riskForm.name,
      task_tag: 'risk_cruising',
      target: '',
      policy_id: riskForm.policy_id,
      result_set_id: currentResultSetId.value,
      ...(singleSid ? { related_scope_id: singleSid } : {}),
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
  lastSelfSyncedRouteSig = '';
  cipDetailModalVisible.value = false;
  previewVisible.value = false;
  riskVisible.value = false;
  fingerModalVisible.value = false;
  chainDrawerOpen.value = false;
});
</script>

<style scoped>
.wih-api-content { display: flex; flex-direction: column; gap: 4px; overflow-wrap: anywhere; }
.wih-api-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 4px; }

.asset-site-count :deep(.ant-badge-count) { background-color: var(--arl-theme-color); color: #fff; cursor: pointer; border-radius: 4px; padding: 0 6px; font-size: 12px; }

/* 顶栏下方紧凑范围上下文条：条件二级选择器 + 显式口径标注 + 范围快捷动作 */
.scope-context-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px 12px;
  padding: 8px 0;
}

.scope-context-left {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px 10px;
  min-width: 0;
  flex: 1 1 auto;
}

.scope-context-right {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
}

.scope-picker-select {
  width: 240px;
  flex-shrink: 0;
}

.scope-picker-multi {
  width: 320px;
  max-width: 100%;
  flex-shrink: 0;
}

.scope-opt-count {
  margin-left: 6px;
  font-size: 11px;
  color: var(--arl-text-secondary);
}

.scope-shortcut-btn {
  padding: 0 4px;
  font-size: 12px;
}

.scope-hint-line {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
  line-height: 1.5;
  color: var(--arl-text-secondary);
  min-width: 0;
}

.scope-hint-desc {
  min-width: 0;
}

.scope-hint-tag {
  flex-shrink: 0;
  padding: 1px 8px;
  border-radius: 10px;
  font-size: 12px;
  font-weight: 500;
  color: var(--arl-theme-text);
  background: var(--arl-theme-soft-bg);
  border: 1px solid var(--arl-theme-soft-border);
}

.asm-tabs-nav {
  margin-bottom: 0 !important;
}

.asm-tabs-nav :deep(.ant-tabs-nav) {
  margin-bottom: 10px !important;
}

/* Tab 下方单行紧凑工具栏（分类标题 + 筛选开关 + 行级批量操作） */
.asm-toolbar-row {
  padding-top: 2px;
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
  padding: 1px 7px;
  border-radius: 9px;
  border: 1px solid var(--arl-border-color);
  font-family: var(--arl-font-mono);
}

.filter-toggle-arrow {
  font-size: 10px;
  margin-left: 2px;
}

/* 外置独立高密度栅格筛选卡片（复用全局 .arl-filter-card 底座） */
.asset-filter-panel {
  padding: 10px 14px 8px 14px;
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
  color: var(--arl-theme-text);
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
  margin-top: 8px;
  padding-top: 6px;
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
  transition: all 0.2s ease-in-out;
}
.fade-slide-enter-from,
.fade-slide-leave-to {
  opacity: 0;
  transform: translateY(-6px);
}

/* 表格语义标签与代码域（Fluent 2 柔色体系，明暗自适应） */
.asset-status-tag {
  margin: 0;
  font-weight: 500;
  min-width: 40px;
  text-align: center;
}

.asset-severity-tag {
  margin: 0;
  font-weight: 500;
}

.asset-severity-critical {
  font-weight: 600;
}

.asset-severity-high {
  color: #CA5010;
  background: #FFF4EE;
  border-color: rgba(202, 80, 16, 0.28);
}
:global(body.dark-mode) .asset-severity-high {
  color: #F08A5D;
  background: rgba(240, 138, 93, 0.14);
  border-color: rgba(240, 138, 93, 0.34);
}

.asset-verify-data {
  max-height: 100px;
  overflow-y: auto;
  color: #C50F1F;
  font-family: var(--arl-font-mono);
  font-size: 12px;
  word-break: break-all;
}
:global(body.dark-mode) .asset-verify-data {
  color: #F1707B;
}

.asset-verify-command {
  max-height: 100px;
  overflow-y: auto;
  background: var(--arl-bg-light);
  border: 1px solid var(--arl-border-color);
  padding: 4px 8px;
  border-radius: 4px;
  font-family: var(--arl-font-mono);
  font-size: 12px;
  word-break: break-all;
}

.scope-name-tag {
  margin: 0;
  cursor: pointer;
  max-width: 155px;
  overflow: hidden;
  text-overflow: ellipsis;
  vertical-align: middle;
}

.asset-primary-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

/* 行内画像按钮：对齐资产组详情页柔和灰胶囊风格，悬停高亮主题色，避免高密度列表常驻强蓝框噪音 */
.chain-action-btn {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  flex-shrink: 0;
  height: 22px;
  padding: 0 8px;
  border-radius: 999px;
  border: 1px solid var(--arl-border-color);
  background: var(--arl-bg-subtle);
  color: var(--arl-text-secondary);
  font-size: 12px;
  line-height: 20px;
  white-space: nowrap;
  cursor: pointer;
  transition: color 0.2s, background-color 0.2s, border-color 0.2s;
}

.asset-primary-row:hover .chain-action-btn {
  border-color: color-mix(in srgb, var(--arl-theme-color) 24%, var(--arl-border-color));
  color: var(--arl-text-color);
}

.chain-action-btn:hover,
.chain-action-btn:focus-visible {
  background: var(--arl-theme-soft-bg);
  border-color: var(--arl-theme-soft-border);
  color: var(--arl-theme-text);
  outline: none;
}

.chain-action-btn:focus-visible {
  box-shadow: 0 0 0 2px color-mix(in srgb, var(--arl-theme-color) 20%, transparent);
}

.site-header { line-height: 1.5; word-break: break-all; }
.site-img { width: 16px; height: 16px; margin-right: 8px; vertical-align: middle; }
.site-word { color: var(--arl-text-color) !important; font-size: 14px !important; margin-top: 4px; margin-bottom: 0; line-height: 1.5; }
.mt5 { margin-top: 5px; }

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
.scroll-x::-webkit-scrollbar { width: 4px; height: 4px; }
.scroll-x::-webkit-scrollbar-track { background: transparent; }
.scroll-x::-webkit-scrollbar-thumb { background-color: rgba(144, 147, 153, 0.35); border-radius: 3px; }
.scroll-x::-webkit-scrollbar-thumb:hover { background-color: rgba(144, 147, 153, 0.65); }

/* 虚拟滚动模式（100条/页）：透传 flex 约束至 .arl-table-card，确保底部分页栏始终完整可见 */
.asset-search-page.is-virtual-mode {
  height: calc(100vh - 64px);
  min-height: auto !important;
  overflow: hidden;
  display: flex;
  flex-direction: column;
}

.asset-search-page.is-virtual-mode .arl-hero-card,
.asset-search-page.is-virtual-mode .asset-filter-panel {
  flex-shrink: 0;
}

.asset-search-page.is-virtual-mode .arl-table-card {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.asset-search-page.is-virtual-mode .arl-table-card :deep(.ant-table-wrapper) {
  flex: 1;
  min-height: 0;
  overflow: hidden;
}

.asset-search-page.is-virtual-mode .arl-pagination-bar {
  flex-shrink: 0;
}

.page-wide-text .arl-capsule-switcher {
  flex-wrap: wrap;
}

.asset-entry-tag { background: var(--arl-bg-light); color: var(--arl-text-color); border-color: var(--arl-border-color); }
.asset-field-hint { color: var(--arl-text-color); opacity: 0.45; margin-top: 2px; }
.asset-section-heading { font-weight: 600; font-size: 14px; margin-bottom: 12px; }
.asset-option-label { width: 120px; text-align: right; margin-right: 12px; font-weight: 500; }
.asset-option-value { flex: 1; color: var(--arl-text-color); }
.asset-risk-form { margin-top: 20px; }
.asset-risk-count { margin-left: 104px; color: var(--arl-text-color); margin-top: 16px; }
</style>
