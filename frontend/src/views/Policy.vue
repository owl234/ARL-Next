<template>
  <div class="arl-page-container">
    <!-- 吸顶 Hero 操作卡片 -->
    <div ref="actionBarRef" class="arl-hero-card">
      <div class="arl-toolbar-row">
        <!-- 左侧：紧凑搜索与重置 -->
        <div class="arl-filter-group">
          <div class="arl-filter-item">
            <span class="arl-filter-label">{{ pageText('pages.policyName') }}</span>
            <a-input
              v-model:value="searchForm.name"
              :placeholder="pageText('pages.enterAPolicyName')"
              style="width: 210px;"
              allowClear
              size="small"
              @pressEnter="onSearch"
            >
              <template #suffix><search-outlined @click="onSearch" style="cursor: pointer; color: var(--arl-text-color); opacity: 0.35;" /></template>
            </a-input>
          </div>
          <a-button size="small" @click="resetSearch">
            <template #icon><undo-outlined /></template>
            {{ pageText('assets.reset') }}
          </a-button>
        </div>

        <!-- 右侧：批量删除与主操作（最右端固定为主创建按钮） -->
        <div class="arl-actions-group">
          <a-popconfirm
            :title="pageText('pages.deleteTheSelectedPoliciesLabel2')"
            :ok-text="pageText('assets.confirm')"
            :cancel-text="pageText('tasks.cancel')"
            @confirm="handleBatchDelete"
            :disabled="selectedRowKeys.length === 0"
          >
            <a-button danger size="small" :disabled="selectedRowKeys.length === 0">
              <template #icon><delete-outlined /></template>
              {{ pageText('tasks.deleteSelected') }}
            </a-button>
          </a-popconfirm>
          <a-button type="primary" size="small" @click="goToDetail">
            <template #icon><plus-outlined /></template>
            {{ pageText('pages.newPolicy') }}
          </a-button>
        </div>
      </div>
    </div>

    <!-- 表格容器：统一 Fluent 纯白柔影外框 -->
    <div class="arl-table-card">
    <a-table
      :sticky="stickyConfig"
      :row-selection="{ selectedRowKeys: selectedRowKeys, onChange: keys => selectedRowKeys = keys, preserveSelectedRowKeys: true }"
      :loading="loading"
      :dataSource="dataSource"
      :columns="columns"
      :pagination="false"
      size="small"
      :rowKey="(record) => record._id"
    >
      <template #bodyCell="{ column, record, index }">
        <template v-if="column.key === 'index'"><span>{{ (pagination.current - 1) * pagination.pageSize + index + 1 }}</span></template>

        <template v-else-if="column.key === 'action'">
          <div class="policy-action-links">
            <a-button type="link" size="small" class="policy-link-btn" @click="openDispatchModal(record)">{{ pageText('tasks.runDiscoveryNow') }}</a-button>
            <a-divider type="vertical" style="margin: 0;" />
            <a-button type="link" size="small" class="policy-link-btn" @click="router.push({ path: '/policyDetail', query: { _id: record._id } })">{{ pageText('assets.edit') }}</a-button>
            <a-divider type="vertical" style="margin: 0;" />
            <a-popconfirm
                :title="pageText('pages.deleteTheSelectedRecordsLabel2')"
                :ok-text="pageText('assets.confirm')"
                :cancel-text="pageText('tasks.cancel')"
                @confirm="handleDelete(record)"
            >
              <a-button type="link" size="small" danger class="policy-link-btn">{{ pageText('tasks.delete') }}</a-button>
            </a-popconfirm>
          </div>
        </template>
      </template>

      <template #expandedRowRender="{ record }">
        <div class="policy-expanded-box">
          <div class="policy-section">
            <div class="policy-title">{{ pageText('tasks.domainsAndAssetDiscovery') }}</div>
            <div class="policy-row"><span class="policy-label">{{ pageText('tasks.subdomainWordlist') }}</span><span class="policy-val">{{ getDomainBruteText(record.policy) }}</span></div>
            <div class="policy-row"><span class="policy-label">{{ pageText('tasks.generatedSubdomainWordlist') }}</span><span class="policy-val">{{ getAltDnsText(record.policy) }}</span></div>
            <div class="policy-row"><span class="policy-label">{{ pageText('pages.enabledFeatures') }}</span><span class="policy-val">{{ getDomainConfigText(record.policy) }}</span></div>
          </div>
          <div class="policy-divider"></div>
          <div class="policy-section">
            <div class="policy-title">{{ pageText('tasks.portsAndServices') }}</div>
            <div class="policy-row"><span class="policy-label">{{ pageText('pages.portScanPolicy') }}</span><span class="policy-val">{{ getPortScanPolicyText(record.policy) }}</span></div>
            <div class="policy-row"><span class="policy-label">{{ pageText('pages.enabledFeatures') }}</span><span class="policy-val">{{ getIpConfigText(record.policy) }}</span></div>
          </div>
          <div class="policy-divider"></div>
          <div class="policy-section">
            <div class="policy-title">{{ pageText('tasks.webDiscovery') }}</div>
            <div class="policy-row"><span class="policy-label">{{ pageText('pages.fileDisclosureDictionary') }}</span><span class="policy-val">{{ getFileLeakText(record.policy) }}</span></div>
            <div class="policy-row"><span class="policy-label">{{ pageText('pages.enabledFeatures') }}</span><span class="policy-val">{{ getSiteConfigText(record.policy) }}</span></div>
          </div>
          <div class="policy-divider"></div>
          <div class="policy-section">
            <div class="policy-title">{{ pageText('tasks.vulnerabilityAndRiskScanning') }}</div>
            <div class="policy-row"><span class="policy-label">{{ pageText('tasks.nucleiScanning') }}</span><span class="policy-val">{{ formatNucleiPolicySummary(record.policy?.site_config, pageText) }}</span></div>
            <div class="policy-row"><span class="policy-label">{{ pageText('pages.pocVerification') }}</span><span class="policy-val">{{ getPocConfigText(record.policy) }}</span></div>
            <div class="policy-row"><span class="policy-label">{{ pageText('tasks.stageWeakBrute') }}</span><span class="policy-val">{{ getBruteConfigText(record.policy) }}</span></div>
          </div>
        </div>
      </template>
    </a-table>

    <!-- 统一微型分页栏 -->
    <div class="arl-pagination-bar">
      <div class="pagination-info">{{ pageText('tasks.paginationSummary', { pages: Math.ceil(pagination.total / pagination.pageSize) || 1, total: pagination.total }) }}</div>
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
  </div>

  <a-modal
      v-model:open="dispatchModalVisible"
      :title="pageText('tasks.runDiscoveryNow')"
      @ok="submitDispatch"
      :confirmLoading="dispatchLoading"
      :okButtonProps="{ disabled: scopeDetailLoading || scopeSiteLoading }"
      width="620px"
      :okText="pageText('tasks.confirm')"
      :cancelText="pageText('assets.cancel')"
      destroyOnClose
  >
    <a-form :label-wrap="true" :model="dispatchForm" layout="vertical" class="page-modal-form">
      <a-row :gutter="16">
        <a-col :xs="24" :sm="12">
          <a-form-item :label="pageText('tasks.taskTypeLabel')" required>
            <a-select v-model:value="dispatchForm.task_tag" @change="onTaskTagChange">
              <a-select-option value="task">{{ pageText('tasks.assetDiscoveryTasks') }}</a-select-option>
              <a-select-option value="risk_cruising">{{ pageText('tasks.riskScanningTask') }}</a-select-option>
            </a-select>
          </a-form-item>
        </a-col>
        <a-col :xs="24" :sm="12">
          <a-form-item
            :label="pageText('tasks.assetGroupOptional')"
            :extra="pageText('tasks.resultsWillSyncToThisGroupAfterScanning')"
          >
            <AssetScopeSelect v-model:value="dispatchForm.related_scope_id" @change="onScopeChange" />
          </a-form-item>
        </a-col>
      </a-row>

      <a-form-item :label="pageText('assets.taskName')" required>
        <a-input
          v-model:value="dispatchForm.name"
          :placeholder="pageText('tasks.enterATaskName')"
          @input="isNameManuallyEdited = true"
        />
      </a-form-item>

      <!-- 风险巡航策略能力摘要与空插件提醒 -->
      <template v-if="dispatchForm.task_tag === 'risk_cruising' && currentPolicy">
        <a-alert
          v-if="!riskCapabilities.hasAnyRiskPlugin"
          type="warning"
          show-icon
          class="policy-dispatch-alert"
          :message="pageText('pages.policyRiskNoCapabilitiesWarn')"
        >
          <template #action>
            <a-button type="link" size="small" @click="goToEditCurrentPolicy">
              {{ pageText('pages.policyEditThisPolicy') }}
            </a-button>
          </template>
        </a-alert>
        <div v-else class="policy-risk-cap-bar">
          <info-circle-outlined />
          <span>{{ pageText('pages.policyRiskCapabilitiesBar', {
            poc: riskCapabilities.pocCount,
            brute: riskCapabilities.bruteCount,
            nuclei: riskCapabilities.nucleiEnabled ? pageText('pages.enabled') : pageText('tasks.disabled'),
            fileLeak: riskCapabilities.fileLeakEnabled ? pageText('pages.enabled') : pageText('tasks.disabled'),
          }) }}</span>
        </div>
      </template>

      <!-- 资产组加载与异常兜底 -->
      <div v-if="dispatchForm.related_scope_id && (scopeDetailLoading || scopeSiteLoading)" class="policy-scope-loading">
        <a-spin size="small" />
        <span>{{ pageText('pages.policyScopeLoading') }}</span>
      </div>
      <a-alert
        v-else-if="dispatchForm.related_scope_id && scopeDetailError"
        type="error"
        show-icon
        class="policy-dispatch-alert"
        :message="pageText('pages.policyScopeLoadFailed')"
      >
        <template #action>
          <a-button type="link" size="small" @click="retryLoadSelectedScope">
            {{ pageText('pages.policyScopeRetryLoad') }}
          </a-button>
        </template>
      </a-alert>

      <!-- 风险巡航且已绑定资产组：目标来源模式切换 -->
      <template v-if="dispatchForm.task_tag === 'risk_cruising' && dispatchForm.related_scope_id && selectedScopeDetail && !scopeDetailLoading && !scopeSiteLoading">
        <a-form-item :label="pageText('pages.policyRiskTargetModeLabel')">
          <a-radio-group v-model:value="dispatchForm.risk_target_mode" button-style="solid" size="small" @change="onRiskModeChange">
            <a-radio-button value="scope_sites" :disabled="scopeSiteTotal === 0">
              {{ pageText('pages.policyRiskModeScopeSites') }} ({{ scopeSiteTotal }})
            </a-radio-button>
            <a-radio-button value="manual">
              {{ pageText('pages.policyRiskModeManual') }}
            </a-radio-button>
          </a-radio-group>
        </a-form-item>

        <!-- 组内无站点回退提示（区分可直填域名/单 IP vs 仅含 CIDR 网段） -->
        <a-alert
          v-if="scopeSiteTotal === 0 && riskDirectScopeInfo.directEntries.length === 0 && riskDirectScopeInfo.skippedRanges.length > 0"
          type="warning"
          show-icon
          class="policy-dispatch-alert"
          :message="pageText('pages.policyRiskOnlyRangesNotice', { name: selectedScopeName })"
        >
          <template #action>
            <a-button type="link" size="small" @click="switchToDiscoveryTask">
              {{ pageText('pages.policySwitchToDiscovery') }}
            </a-button>
          </template>
        </a-alert>
        <a-alert
          v-else-if="scopeSiteTotal === 0"
          type="info"
          show-icon
          class="policy-dispatch-alert"
          :message="pageText('pages.policyRiskNoSitesNotice', { name: selectedScopeName })"
        >
          <template v-if="riskDirectScopeInfo.directEntries.length > 0" #action>
            <a-button type="link" size="small" @click="handleFillScopeEntriesForRisk">
              {{ pageText('pages.policyFillScopeEntries', { count: riskDirectScopeInfo.directEntries.length }) }}
            </a-button>
          </template>
        </a-alert>

        <!-- 结果集模式摘要卡 -->
        <div v-if="isRiskScopeSitesMode" class="policy-risk-resultset-card">
          <div class="policy-risk-resultset-summary">
            {{ pageText('pages.policyRiskScopeSitesSummary', { name: selectedScopeName, count: scopeSiteTotal }) }}
          </div>
          <div class="policy-risk-resultset-actions">
            <a-button
              v-if="scopeSiteTotal <= RISK_IMPORT_SITE_LIMIT"
              type="link"
              size="small"
              class="policy-inline-action-btn"
              :loading="riskImportLoading"
              @click="handleImportScopeSites"
            >
              {{ pageText('pages.policyRiskImportSites', { count: scopeSiteTotal }) }}
            </a-button>
            <template v-else>
              <span class="policy-risk-limit-hint">
                {{ pageText('pages.policyRiskTooManySitesHint', { limit: RISK_IMPORT_SITE_LIMIT }) }}
              </span>
              <a-button type="link" size="small" class="policy-inline-action-btn" @click="openScopeDetailForFilter">
                {{ pageText('pages.policyRiskGoToScopeDetail') }}
              </a-button>
            </template>
          </div>
        </div>
      </template>

      <!-- 目标输入框（资产侦查模式、未绑定资产组、或风险巡航手动编辑模式） -->
      <a-form-item v-if="!isRiskScopeSitesMode" :label="pageText('tasks.target')" required>
        <!-- 空范围警告 -->
        <a-alert
          v-if="dispatchForm.related_scope_id && selectedScopeDetail && !scopeDetailLoading && scopeFilterCounts.all === 0 && (dispatchForm.task_tag === 'task' || scopeSiteTotal === 0)"
          type="warning"
          show-icon
          class="policy-dispatch-alert"
          :message="pageText('pages.policyScopeEmptyWarning')"
        />

        <!-- 手改目标防误覆盖提示 -->
        <a-alert
          v-if="targetOverwriteDeferred && dispatchForm.related_scope_id && selectedScopeDetail"
          type="info"
          show-icon
          class="policy-dispatch-alert"
          :message="pageText('pages.policyTargetModifiedNotice')"
        >
          <template #action>
            <a-button type="link" size="small" @click="reloadTargetsFromSelectedScope">
              {{ pageText('pages.policyReloadScopeTargets', { name: selectedScopeName }) }}
            </a-button>
          </template>
        </a-alert>

        <!-- 资产侦查快捷筛选条 -->
        <div
          v-if="dispatchForm.task_tag === 'task' && dispatchForm.related_scope_id && selectedScopeDetail && !scopeDetailLoading && scopeFilterCounts.all > 0"
          class="policy-quick-filter-bar"
        >
          <span class="policy-quick-filter-label">{{ pageText('pages.policyQuickFillLabel') }}</span>
          <a-space :size="6" wrap>
            <a-button
              size="small"
              :type="activeScopeFilter === 'all' && !isTargetManuallyEdited ? 'primary' : 'default'"
              @click="applyScopeQuickFilter('all')"
            >
              {{ pageText('pages.policyFilterAll', { count: scopeFilterCounts.all }) }}
            </a-button>
            <a-button
              size="small"
              :disabled="scopeFilterCounts.unprobed === 0"
              :type="activeScopeFilter === 'unprobed' && !isTargetManuallyEdited ? 'primary' : 'default'"
              @click="applyScopeQuickFilter('unprobed')"
            >
              {{ pageText('pages.policyFilterUnprobed', { count: scopeFilterCounts.unprobed }) }}
            </a-button>
            <a-button
              size="small"
              :disabled="scopeFilterCounts.domain === 0"
              :type="activeScopeFilter === 'domain' && !isTargetManuallyEdited ? 'primary' : 'default'"
              @click="applyScopeQuickFilter('domain')"
            >
              {{ pageText('pages.policyFilterDomains', { count: scopeFilterCounts.domain }) }}
            </a-button>
            <a-button
              size="small"
              :disabled="scopeFilterCounts.ip === 0"
              :type="activeScopeFilter === 'ip' && !isTargetManuallyEdited ? 'primary' : 'default'"
              @click="applyScopeQuickFilter('ip')"
            >
              {{ pageText('pages.policyFilterIps', { count: scopeFilterCounts.ip }) }}
            </a-button>
          </a-space>
        </div>

        <!-- 风险巡航手动模式快捷导入条 -->
        <div
          v-if="dispatchForm.task_tag === 'risk_cruising' && dispatchForm.related_scope_id && selectedScopeDetail && !scopeDetailLoading && !scopeSiteLoading"
          class="policy-quick-filter-bar"
        >
          <a-space :size="6" wrap>
            <a-button
              v-if="scopeSiteTotal > 0 && scopeSiteTotal <= RISK_IMPORT_SITE_LIMIT"
              size="small"
              :loading="riskImportLoading"
              @click="handleImportScopeSites"
            >
              {{ pageText('pages.policyRiskImportSites', { count: scopeSiteTotal }) }}
            </a-button>
            <a-button
              v-else-if="scopeSiteTotal > RISK_IMPORT_SITE_LIMIT"
              size="small"
              @click="openScopeDetailForFilter"
            >
              {{ pageText('pages.policyRiskGoToScopeDetail') }} ({{ scopeSiteTotal }})
            </a-button>
            <a-button
              v-if="riskDirectScopeInfo.directEntries.length > 0"
              size="small"
              @click="handleFillScopeEntriesForRisk"
            >
              {{ pageText('pages.policyFillScopeEntries', { count: riskDirectScopeInfo.directEntries.length }) }}
            </a-button>
          </a-space>
        </div>

        <a-textarea
          v-model:value="dispatchForm.target"
          :rows="5"
          :status="(effectiveOutOfScope.length > 0 || unsupportedRiskRanges.length > 0 || invalidTaskUrls.length > 0) ? 'error' : undefined"
          :placeholder="dispatchForm.task_tag === 'risk_cruising' ? pageText('pages.policyRiskManualPlaceholder') : pageText('pages.enterTargetIpsOrDomainsOnePerLine')"
          @input="onTargetInput"
        />

        <!-- 资产侦查非法 URL 格式告警与一键移除 -->
        <a-alert
          v-if="dispatchForm.task_tag === 'task' && invalidTaskUrls.length > 0"
          type="error"
          show-icon
          class="policy-out-of-scope-alert"
          :message="pageText('pages.policyTaskInvalidUrlsTitle', { count: invalidTaskUrls.length })"
        >
          <template #description>
            <div class="policy-risk-range-desc">{{ pageText('pages.policyTaskInvalidUrlsDesc') }}</div>
            <div class="policy-out-of-scope-list">
              <a-tag v-for="item in invalidTaskUrls.slice(0, 8)" :key="item" color="error">{{ item }}</a-tag>
              <a-tag v-if="invalidTaskUrls.length > 8" color="error">
                {{ pageText('pages.policyOutOfScopeMore', { count: invalidTaskUrls.length - 8 }) }}
              </a-tag>
            </div>
          </template>
          <template #action>
            <a-button type="link" size="small" danger @click="handleRemoveInvalidTaskUrls">
              {{ pageText('pages.policyTaskRemoveInvalidUrls') }}
            </a-button>
          </template>
        </a-alert>

        <!-- 风险巡航禁止 CIDR/IP 区间告警与一键移除 -->
        <a-alert
          v-if="dispatchForm.task_tag === 'risk_cruising' && unsupportedRiskRanges.length > 0"
          type="error"
          show-icon
          class="policy-out-of-scope-alert"
          :message="pageText('pages.policyRiskUnsupportedRangesTitle', { count: unsupportedRiskRanges.length })"
        >
          <template #description>
            <div class="policy-risk-range-desc">{{ pageText('pages.policyRiskUnsupportedRangesDesc') }}</div>
            <div class="policy-out-of-scope-list">
              <a-tag v-for="item in unsupportedRiskRanges.slice(0, 8)" :key="item" color="error">{{ item }}</a-tag>
              <a-tag v-if="unsupportedRiskRanges.length > 8" color="error">
                {{ pageText('pages.policyOutOfScopeMore', { count: unsupportedRiskRanges.length - 8 }) }}
              </a-tag>
            </div>
          </template>
          <template #action>
            <a-button type="link" size="small" danger @click="handleRemoveUnsupportedRanges">
              {{ pageText('pages.policyRiskRemoveUnsupportedRanges') }}
            </a-button>
          </template>
        </a-alert>

        <!-- 实时越界告警与一键移除 -->
        <a-alert
          v-if="dispatchForm.related_scope_id && effectiveOutOfScope.length > 0"
          type="error"
          show-icon
          class="policy-out-of-scope-alert"
          :message="pageText('pages.policyOutOfScopeTitle', { count: effectiveOutOfScope.length, name: selectedScopeName })"
        >
          <template #description>
            <div class="policy-out-of-scope-list">
              <a-tag v-for="item in effectiveOutOfScope.slice(0, 8)" :key="item" color="error">{{ item }}</a-tag>
              <a-tag v-if="effectiveOutOfScope.length > 8" color="error">
                {{ pageText('pages.policyOutOfScopeMore', { count: effectiveOutOfScope.length - 8 }) }}
              </a-tag>
            </div>
          </template>
          <template #action>
            <a-button type="link" size="small" danger @click="handleRemoveOutOfScope">
              {{ pageText('pages.policyRemoveOutOfScope') }}
            </a-button>
          </template>
        </a-alert>

        <!-- 资产侦查派生任务数预告与大网段直扫提醒 -->
        <div v-if="fanoutHint.text" class="policy-fanout-hint">
          <info-circle-outlined />
          <span>{{ fanoutHint.text }}</span>
        </div>
        <a-alert
          v-if="directScanWarning.show"
          type="warning"
          show-icon
          class="policy-dispatch-alert"
          :message="directScanWarning.text"
        />
      </a-form-item>
    </a-form>
  </a-modal>

</template>

<script setup>
import { useI18n } from 'vue-i18n';
defineOptions({ name: 'Policy' });

import { ref, reactive, computed, h, onMounted, onActivated, onDeactivated, watch } from 'vue';
import { useSticky } from '../utils/useSticky';
const actionBarRef = ref(null);
const { stickyConfig } = useSticky(actionBarRef);

import { useRouter } from 'vue-router'; // 引入路由
import request from '../utils/request';
import { Button, message, notification } from 'ant-design-vue';
import { SearchOutlined, PlusOutlined, DeleteOutlined, UndoOutlined, InfoCircleOutlined } from '@ant-design/icons-vue';
import AssetScopeSelect from '../components/AssetScopeSelect.vue';
import { useGlobalPageSize } from '../utils/useGlobalPageSize';
import { formatNucleiPolicySummary } from '../utils/nucleiHelpers';
import { formatPortPolicyLabel } from '../utils/dictHelpers';
import { describeBlockedSeedSites, describeTaskFanout, estimateDirectScanWarning } from '../utils/targetParse';
import {
  RISK_IMPORT_SITE_LIMIT,
  extractScopeQuickTargets,
  extractRiskDirectScopeEntries,
  findUnsupportedRiskTargets,
  findInvalidTaskUrlTargets,
  getScopeFilterCounts,
  checkTargetsAgainstScope,
  removeOutOfScopeTargets,
  summarizePolicyRiskCapabilities,
  buildPolicyTaskName,
} from '../utils/scopeTargetCheck';

const { t: pageText, locale: pageLocale } = useI18n({ useScope: 'global' });

const router = useRouter(); // 实例化路由
const loading = ref(false);
const dataSource = ref([]);
const searchForm = ref({});
const globalPageSize = useGlobalPageSize(10);
const pagination = reactive({ current: 1, pageSize: globalPageSize.value, total: 0 });

watch(() => pagination.pageSize, (newSize) => {
  globalPageSize.value = newSize;
});

watch(globalPageSize, (newSize) => {
  pagination.pageSize = newSize;
});
const selectedRowKeys = ref([]);

const columns = [
  { get title() { return pageText('tasks.no'); }, key: 'index', width: 80, align: 'center' },
  { get title() { return pageText('tasks.name'); }, dataIndex: 'name', key: 'name', width: 250 },
  { get title() { return pageText('assets.description'); }, dataIndex: 'desc', key: 'desc', width: 300 },
  { get title() { return pageText('assets.updatedAtLabel'); }, dataIndex: 'update_date', key: 'update_date', width: 200 },
  { get title() { return pageText('tasks.actions'); }, key: 'action', width: 250 }
];

const fetchData = async () => {
  loading.value = true;
  try {
    const params = { page: pagination.current, size: pagination.pageSize, order: '-update_date' };
    if (searchForm.value.name) params.name = searchForm.value.name;
    const res = await request.get('/policy/', { params });
    if (res.code === 200) {
      dataSource.value = res.items || [];
      pagination.total = res.total || 0;
    }
  } catch (error) { message.error(pageText('pages.failedToLoadPolicies')); } finally { loading.value = false; }
};

const resetSearch = () => {
  searchForm.value = {};
  pagination.current = 1;
  onSearch();
};

const onSearch = () => { pagination.current = 1; fetchData(); };
const handleTableChange = (page, pageSize) => { pagination.current = page; pagination.pageSize = pageSize; fetchData(); };

// 🚨 核心跳转函数
const goToDetail = () => {
  router.push('/policyDetail'); // 跳往独立的配置页面
};

// ======================== 展开行字典与摘要翻译 ========================
const dictNameMap = {
  get 'big'() { return pageText('pages.largeDictionaryDomain2wTxt'); },
  get 'test'() { return pageText('pages.testDictionaryDomainTop300Txt'); },
  get 'domain_2w.txt'() { return pageText('pages.largeDictionaryDomain2wTxt'); },
  get 'domain_top300.txt'() { return pageText('pages.testDictionaryDomainTop300Txt'); },
  get 'top100'() { return pageText('tasks.top100Ports'); },
  get 'top1000'() { return pageText('tasks.top1000Ports'); },
  get 'bughunter'() { return pageText('pages.bughunterPorts'); },
  get 'port_top100.txt'() { return pageText('tasks.top100Ports'); },
  get 'port_top1000.txt'() { return pageText('tasks.top1000Ports'); },
  get 'port_bughunter.txt'() { return pageText('pages.bughunterPorts'); },
  get 'port_custom.txt'() { return pageText('tasks.customPorts'); },
  get 'port_all.txt'() { return pageText('tasks.allPorts165535'); },
  get 'all'() { return pageText('tasks.allPorts165535'); },
  get 'custom'() { return pageText('tasks.customPorts'); }
};
const getDictName = (val) => (dictNameMap[val] || val || '-');

const getDomainBruteText = (p) => {
  if (!p?.domain_config?.domain_brute) return pageText('tasks.disabled');
  return getDictName(p.domain_config.domain_brute_type);
};

const getAltDnsText = (p) => {
  if (!p?.domain_config?.alt_dns) return pageText('tasks.disabled');
  return p.domain_config.alt_dns_dict || 'altdnsdict.txt';
};

const getPortScanPolicyText = (p) => {
  if (!p?.ip_config?.port_scan) return pageText('tasks.disabled');
  return formatPortPolicyLabel(p.ip_config.port_scan_type, p.ip_config.port_custom, pageText);
};

const getFileLeakText = (p) => {
  const enabled = p?.file_leak || p?.site_config?.file_leak;
  if (!enabled) return pageText('tasks.disabled');
  return p?.file_leak_dict || p?.site_config?.file_leak_dict || 'file_top_2000.txt';
};

const getDomainConfigText = (p) => {
  if (!p) return '-'; const l = [];
  if (p.domain_config?.dns_query_plugin) l.push(pageText('tasks.domainLookupPlugins'));
  if (p.domain_config?.domain_brute) l.push(pageText('tasks.subdomainBruteForce'));
  if (p.domain_config?.alt_dns) l.push(pageText('tasks.dnsWordlistGeneration'));
  if (p.domain_config?.arl_search) l.push(pageText('pages.arlHistory'));
  return l.join('、') || '-';
};

const getIpConfigText = (p) => {
  if (!p) return '-'; const l = [];
  if (p.ip_config?.skip_scan_cdn_ip) l.push(pageText('tasks.skipCdn'));
  if (p.ip_config?.port_scan) l.push(pageText('tasks.portScanning'));
  if (p.ip_config?.service_detection || p.npoc_service_detection) l.push(pageText('tasks.serviceDetection'));
  if (p.ip_config?.os_detection) l.push(pageText('tasks.osDetection'));
  if (p.ip_config?.ssl_cert) l.push(pageText('tasks.stageSslCert'));
  return l.join('、') || '-';
};

const getSiteConfigText = (p) => {
  if (!p) return '-'; const l = [];
  if (p.site_config?.site_identify) l.push(pageText('tasks.websiteDiscoveryAndFingerprinting'));
  if (p.site_config?.site_capture !== false) l.push(pageText('tasks.websiteScreenshot'));
  if (p.file_leak || p.site_config?.file_leak) l.push(pageText('tasks.fileDisclosure'));
  if (p.site_config?.search_engines) l.push(pageText('tasks.searchEngines'));
  if (p.site_config?.site_spider) l.push(pageText('tasks.websiteCrawler'));
  if (p.site_config?.web_info_hunter) l.push(pageText('tasks.wihExtraction'));
  if (p.site_config?.findvhost) l.push(pageText('tasks.hostCollision'));
  return l.join('、') || '-';
};

const getPocConfigText = (p) => {
  const active = p?.poc_config?.filter(x => x.enable) || [];
  if (active.length === 0) return pageText('pages.noPluginsEnabled');
  return pageText('pages.enabledCountNamesSuffix', { count: active.length, names: active.slice(0, 3).map(x => x.vul_name || x.plugin_name).join('、'), suffix: active.length > 3 ? pageText('pages.etc') : '' });
};

const getBruteConfigText = (p) => {
  const active = p?.brute_config?.filter(x => x.enable) || [];
  if (active.length === 0) return pageText('pages.credentialChecksDisabled');
  return pageText('pages.enabledCountNamesSuffix', { count: active.length, names: active.slice(0, 3).map(x => x.vul_name || x.plugin_name).join('、'), suffix: active.length > 3 ? pageText('pages.etc') : '' });
};

let firstActivation = true;
onMounted(() => fetchData());

onActivated(async () => {
  // KeepAlive 首次激活时 onMounted 已启动加载，消除并发双重触发
  if (firstActivation) {
    firstActivation = false;
    return;
  }
  await fetchData();
});

// ================= 任务下发逻辑 =================
const dispatchModalVisible = ref(false);
const dispatchLoading = ref(false);
const currentPolicy = ref(null);

const dispatchForm = reactive({
  task_tag: 'task',
  related_scope_id: undefined,
  name: '',
  target: '',
  risk_target_mode: 'scope_sites'
});

const isNameManuallyEdited = ref(false);
const isTargetManuallyEdited = ref(false);
const targetOverwriteDeferred = ref(false);
const activeScopeFilter = ref('all');
const selectedScopeDetail = ref(null);
const selectedScopeFallbackLabel = ref('');
const scopeDetailLoading = ref(false);
const scopeDetailError = ref(false);
const scopeSiteTotal = ref(0);
const scopeSiteLoading = ref(false);
const riskImportLoading = ref(false);
const importedScopeSites = ref([]);
const serverOutOfScope = ref([]);
let scopeLoadSeq = 0;

const selectedScopeName = computed(() => selectedScopeDetail.value?.name || selectedScopeFallbackLabel.value || '');
const scopeFilterCounts = computed(() => getScopeFilterCounts(selectedScopeDetail.value));
const riskDirectScopeInfo = computed(() => extractRiskDirectScopeEntries(selectedScopeDetail.value));
const riskCapabilities = computed(() => summarizePolicyRiskCapabilities(currentPolicy.value));
const isRiskScopeSitesMode = computed(() => (
  dispatchForm.task_tag === 'risk_cruising'
  && Boolean(dispatchForm.related_scope_id)
  && dispatchForm.risk_target_mode === 'scope_sites'
  && scopeSiteTotal.value > 0
));

const unsupportedRiskRanges = computed(() => (
  dispatchForm.task_tag === 'risk_cruising' && !isRiskScopeSitesMode.value
    ? findUnsupportedRiskTargets(dispatchForm.target)
    : []
));

const invalidTaskUrls = computed(() => (
  dispatchForm.task_tag === 'task'
    ? findInvalidTaskUrlTargets(dispatchForm.target)
    : []
));

const clientScopeCheck = computed(() => {
  if (!dispatchForm.related_scope_id || !selectedScopeDetail.value || isRiskScopeSitesMode.value) {
    return { total: 0, validTargets: [], outOfScope: [], unsupportedTargets: [], hasOutOfScope: false };
  }
  return checkTargetsAgainstScope({
    target: dispatchForm.target,
    taskTag: dispatchForm.task_tag,
    scope: selectedScopeDetail.value,
    knownScopeSites: importedScopeSites.value,
  });
});

const effectiveOutOfScope = computed(() => (
  clientScopeCheck.value.outOfScope.length > 0
    ? clientScopeCheck.value.outOfScope
    : serverOutOfScope.value
));

const fanoutHint = computed(() => (
  dispatchForm.task_tag === 'task'
    ? describeTaskFanout(dispatchForm.target, currentPolicy.value?.policy?.ip_config?.exclude_ports)
    : { taskCount: 0, total: 0, text: '' }
));

const directScanWarning = computed(() => {
  if (dispatchForm.task_tag !== 'task') {
    return { show: false, ipCount: 0, scope: '', text: '' };
  }
  const ipCfg = currentPolicy.value?.policy?.ip_config || {};
  return estimateDirectScanWarning({
    target: dispatchForm.target,
    portScanEnabled: Boolean(ipCfg.port_scan),
    portScanType: ipCfg.port_scan_type,
    hostDiscoveryMode: ipCfg.host_discovery_mode,
  });
});

const syncAutoTaskName = () => {
  if (isNameManuallyEdited.value) return;
  dispatchForm.name = buildPolicyTaskName({
    taskTag: dispatchForm.task_tag,
    policyName: currentPolicy.value?.name,
    scopeName: dispatchForm.related_scope_id ? selectedScopeName.value : '',
    t: pageText,
  });
};

const resetScopeBindingState = () => {
  scopeLoadSeq += 1;
  selectedScopeDetail.value = null;
  selectedScopeFallbackLabel.value = '';
  scopeDetailLoading.value = false;
  scopeDetailError.value = false;
  scopeSiteTotal.value = 0;
  scopeSiteLoading.value = false;
  riskImportLoading.value = false;
  importedScopeSites.value = [];
  serverOutOfScope.value = [];
  targetOverwriteDeferred.value = false;
  activeScopeFilter.value = 'all';
};

watch(dispatchModalVisible, (open) => {
  if (!open) {
    scopeLoadSeq += 1;
    scopeDetailLoading.value = false;
    scopeSiteLoading.value = false;
    riskImportLoading.value = false;
  }
});

// 打开弹窗并初始化数据
const openDispatchModal = (record) => {
  currentPolicy.value = record;
  dispatchForm.task_tag = 'task';
  dispatchForm.related_scope_id = undefined;
  dispatchForm.target = '';
  dispatchForm.risk_target_mode = 'scope_sites';
  isNameManuallyEdited.value = false;
  isTargetManuallyEdited.value = false;
  resetScopeBindingState();
  syncAutoTaskName();
  dispatchModalVisible.value = true;
};

const applyScopeQuickFilter = (filterKey = 'all') => {
  activeScopeFilter.value = filterKey;
  const targets = extractScopeQuickTargets(selectedScopeDetail.value, filterKey);
  dispatchForm.target = targets.join('\n');
  isTargetManuallyEdited.value = false;
  targetOverwriteDeferred.value = false;
  serverOutOfScope.value = [];
};

const onTargetInput = () => {
  isTargetManuallyEdited.value = true;
  targetOverwriteDeferred.value = false;
  serverOutOfScope.value = [];
};

const handleRemoveOutOfScope = () => {
  dispatchForm.target = removeOutOfScopeTargets(dispatchForm.target, effectiveOutOfScope.value);
  serverOutOfScope.value = [];
};

const handleRemoveUnsupportedRanges = () => {
  dispatchForm.target = removeOutOfScopeTargets(dispatchForm.target, unsupportedRiskRanges.value);
  serverOutOfScope.value = [];
};

const handleRemoveInvalidTaskUrls = () => {
  dispatchForm.target = removeOutOfScopeTargets(dispatchForm.target, invalidTaskUrls.value);
  serverOutOfScope.value = [];
};

const goToEditCurrentPolicy = () => {
  const pid = currentPolicy.value?._id;
  dispatchModalVisible.value = false;
  if (!pid) return;
  router.push({ path: '/policyDetail', query: { _id: pid } });
};

const switchToDiscoveryTask = () => {
  dispatchForm.task_tag = 'task';
  isTargetManuallyEdited.value = false;
  onTaskTagChange('task');
};

const retryLoadSelectedScope = () => {
  if (!dispatchForm.related_scope_id) return;
  return onScopeChange(dispatchForm.related_scope_id, {
    value: dispatchForm.related_scope_id,
    label: selectedScopeFallbackLabel.value,
  });
};

const onRiskModeChange = () => {
  serverOutOfScope.value = [];
  if (dispatchForm.risk_target_mode === 'scope_sites') {
    targetOverwriteDeferred.value = false;
  }
};

const reloadTargetsFromSelectedScope = () => {
  if (!selectedScopeDetail.value) return;
  if (dispatchForm.task_tag === 'task') {
    applyScopeQuickFilter('all');
    return;
  }
  if (scopeSiteTotal.value > 0) {
    dispatchForm.risk_target_mode = 'scope_sites';
    dispatchForm.target = '';
    isTargetManuallyEdited.value = false;
    targetOverwriteDeferred.value = false;
    serverOutOfScope.value = [];
  } else {
    handleFillScopeEntriesForRisk();
  }
};

const onScopeChange = async (scopeId, option) => {
  serverOutOfScope.value = [];
  importedScopeSites.value = [];
  scopeDetailError.value = false;

  if (!scopeId) {
    const shouldClearAutoTarget = !isTargetManuallyEdited.value;
    resetScopeBindingState();
    dispatchForm.risk_target_mode = 'manual';
    if (shouldClearAutoTarget) {
      dispatchForm.target = '';
    }
    syncAutoTaskName();
    return;
  }

  selectedScopeFallbackLabel.value = option?.label || '';
  syncAutoTaskName();

  const seq = ++scopeLoadSeq;
  scopeDetailLoading.value = true;
  scopeSiteLoading.value = true;
  try {
    const [scopeRes, siteRes] = await Promise.all([
      request.get('/asset_scope/', { params: { _id: scopeId, size: 1 } }),
      request.get('/asset_site/', { params: { scope_id: scopeId, page: 1, size: 1 } }),
    ]);
    if (seq !== scopeLoadSeq) return;

    const scopeItem = scopeRes?.code === 200 ? (scopeRes.items?.[0] || null) : null;
    if (!scopeItem) {
      selectedScopeDetail.value = null;
      scopeSiteTotal.value = 0;
      scopeDetailError.value = true;
      return;
    }

    selectedScopeDetail.value = scopeItem;
    scopeSiteTotal.value = siteRes?.code === 200 ? Number(siteRes.total || 0) : 0;
    syncAutoTaskName();

    if (dispatchForm.task_tag === 'task') {
      if (!isTargetManuallyEdited.value || !dispatchForm.target.trim()) {
        applyScopeQuickFilter('all');
      } else {
        targetOverwriteDeferred.value = true;
      }
    } else if (scopeSiteTotal.value > 0) {
      if (!isTargetManuallyEdited.value || !dispatchForm.target.trim()) {
        dispatchForm.risk_target_mode = 'scope_sites';
        dispatchForm.target = '';
        isTargetManuallyEdited.value = false;
        targetOverwriteDeferred.value = false;
      } else {
        dispatchForm.risk_target_mode = 'manual';
        targetOverwriteDeferred.value = true;
      }
    } else {
      dispatchForm.risk_target_mode = 'manual';
      if (!isTargetManuallyEdited.value) {
        dispatchForm.target = '';
      } else if (dispatchForm.target.trim()) {
        targetOverwriteDeferred.value = true;
      }
    }
  } catch (error) {
    if (seq === scopeLoadSeq) {
      selectedScopeDetail.value = null;
      scopeSiteTotal.value = 0;
      scopeDetailError.value = true;
    }
  } finally {
    if (seq === scopeLoadSeq) {
      scopeDetailLoading.value = false;
      scopeSiteLoading.value = false;
    }
  }
};

// 监听任务类型切换，动态联动名称与资产组目标承载模式
const onTaskTagChange = (val) => {
  serverOutOfScope.value = [];
  syncAutoTaskName();
  if (!dispatchForm.related_scope_id || !selectedScopeDetail.value) return;

  if (val === 'risk_cruising') {
    if (scopeSiteTotal.value > 0 && (!isTargetManuallyEdited.value || !dispatchForm.target.trim())) {
      dispatchForm.risk_target_mode = 'scope_sites';
      dispatchForm.target = '';
      isTargetManuallyEdited.value = false;
      targetOverwriteDeferred.value = false;
    } else {
      dispatchForm.risk_target_mode = 'manual';
      if (!isTargetManuallyEdited.value) {
        dispatchForm.target = '';
      } else if (dispatchForm.target.trim()) {
        targetOverwriteDeferred.value = true;
      }
    }
  } else if (!isTargetManuallyEdited.value || !dispatchForm.target.trim()) {
    applyScopeQuickFilter('all');
  } else {
    targetOverwriteDeferred.value = true;
  }
};

const handleImportScopeSites = async () => {
  const scopeId = dispatchForm.related_scope_id;
  if (!scopeId) return;
  riskImportLoading.value = true;
  try {
    const res = await request.get('/asset_site/', {
      params: { scope_id: scopeId, page: 1, size: RISK_IMPORT_SITE_LIMIT }
    });
    if (res?.code !== 200) {
      message.error(res?.message || pageText('pages.policyRiskImportSitesFailed'));
      return;
    }
    const sites = Array.from(new Set((res.items || []).map(item => String(item?.site || '').trim()).filter(Boolean)));
    importedScopeSites.value = sites;
    dispatchForm.target = sites.join('\n');
    dispatchForm.risk_target_mode = 'manual';
    isTargetManuallyEdited.value = false;
    targetOverwriteDeferred.value = false;
    serverOutOfScope.value = [];
  } catch (error) {
    message.error(pageText('pages.policyRiskImportSitesFailed'));
  } finally {
    riskImportLoading.value = false;
  }
};

const handleFillScopeEntriesForRisk = () => {
  const { directEntries, skippedRanges } = extractRiskDirectScopeEntries(selectedScopeDetail.value);
  dispatchForm.target = directEntries.join('\n');
  dispatchForm.risk_target_mode = 'manual';
  isTargetManuallyEdited.value = false;
  targetOverwriteDeferred.value = false;
  serverOutOfScope.value = [];
  if (skippedRanges.length > 0) {
    message.info(pageText('pages.policyRiskSkippedRangesHint', { count: skippedRanges.length }));
  }
};

const openScopeDetailForFilter = () => {
  const scopeId = dispatchForm.related_scope_id;
  const scopeName = selectedScopeName.value;
  dispatchModalVisible.value = false;
  if (!scopeId) return;
  router.push({
    path: '/groupAssetsManagement/groupAssetsDetail',
    query: { scope_id: scopeId, targetName: scopeName },
  });
};

const showDispatchSuccessNotification = (createdCount, scopeName) => {
  const notifKey = `policy-dispatch-${Date.now()}`;
  notification.success({
    key: notifKey,
    message: pageText('pages.policyDispatchQueuedTitle'),
    description: scopeName
      ? pageText('pages.policyDispatchQueuedDescWithScope', { count: createdCount, name: scopeName })
      : pageText('pages.policyDispatchQueuedDescStandalone', { count: createdCount }),
    duration: 5,
    btn: () => h(
      Button,
      {
        type: 'primary',
        size: 'small',
        onClick: () => {
          notification.close(notifKey);
          router.push('/taskList');
        },
      },
      { default: () => pageText('pages.policyGoToTaskList') }
    ),
  });
};

// 提交发包
const submitDispatch = async () => {
  const trimmedName = String(dispatchForm.name || '').trim();
  if (!trimmedName) {
    return message.warning(pageText('pages.policyEnterTaskName'));
  }

  if (scopeDetailLoading.value || scopeSiteLoading.value) {
    return message.warning(pageText('pages.policyWaitScopeLoading'));
  }

  if (dispatchForm.related_scope_id && scopeDetailError.value) {
    return message.error(pageText('pages.policyScopeLoadFailed'));
  }

  const useRiskResultSet = isRiskScopeSitesMode.value;
  if (!useRiskResultSet) {
    if (!String(dispatchForm.target || '').trim()) {
      return message.warning(pageText('pages.enterBothATaskNameAndTargets'));
    }
    if (dispatchForm.task_tag === 'risk_cruising' && unsupportedRiskRanges.value.length > 0) {
      return message.warning(pageText('pages.policyRiskUnsupportedRangesToast'));
    }
    if (dispatchForm.task_tag === 'task' && invalidTaskUrls.value.length > 0) {
      return message.warning(pageText('pages.policyTaskInvalidUrlsToast'));
    }
    if (dispatchForm.related_scope_id && clientScopeCheck.value.hasOutOfScope) {
      return message.warning(pageText('pages.policyOutOfScopeBlockedToast'));
    }
  }

  dispatchLoading.value = true;
  serverOutOfScope.value = [];
  try {
    const payload = {
      policy_id: currentPolicy.value._id,
      name: trimmedName,
      task_tag: dispatchForm.task_tag,
      target: useRiskResultSet ? '' : dispatchForm.target,
    };

    if (dispatchForm.related_scope_id) {
      payload.related_scope_id = dispatchForm.related_scope_id;
    }

    if (useRiskResultSet) {
      // 单请求原子打包资产组全部已沉淀站点，规避两步请求失败残留孤儿 result_set 文档
      payload.use_scope_sites = true;
    }

    const res = await request.post('/task/policy/', payload);

    if (res.code === 200) {
      const createdCount = Array.isArray(res.data?.items) && res.data.items.length > 0 ? res.data.items.length : 1;
      const scopeName = dispatchForm.related_scope_id ? selectedScopeName.value : '';
      dispatchModalVisible.value = false;
      showDispatchSuccessNotification(createdCount, scopeName);
      const blockedSeedSites = describeBlockedSeedSites(res.data?.items);
      if (blockedSeedSites) message.warning(blockedSeedSites, 8);
    } else {
      if (Array.isArray(res.data?.out_of_scope) && res.data.out_of_scope.length > 0 && !Array.isArray(res.data?.invalid_targets)) {
        serverOutOfScope.value = res.data.out_of_scope;
      }
      const errDetail = res.data?.error || res.message || pageText('pages.systemError');
      message.error(errDetail);
    }
  } catch (error) {
    message.error(pageText('pages.requestFailedTaskWasNotQueued'));
  } finally {
    dispatchLoading.value = false;
  }
};

// ================= 单个删除策略逻辑 =================
const handleDelete = async (record) => {
  try {
    // 🚨 核心对齐：抓包显示哪怕删除一个，Payload 也必须是包含 ID 的数组
    const payload = {
      policy_id: [record._id]
    };

    const res = await request.post('/policy/delete/', payload);

    if (res.code === 200) {
      message.success(pageText('pages.policyDeleted'));

      // 体验优化：如果当前页只有一条数据，删除后自动退回上一页
      if (dataSource.value.length === 1 && pagination.current > 1) {
        pagination.current -= 1;
      }

      // 重新拉取列表数据
      fetchData();
    } else {
      message.error(pageText('tasks.deletionFailed') + res.message);
    }
  } catch (error) {
    message.error(pageText('assets.requestFailedAssetGroupWasNotDeleted'));
  }
};

// ================= 批量删除策略逻辑 =================
const handleBatchDelete = async () => {
  if (selectedRowKeys.value.length === 0) {
    return message.warning(pageText('pages.selectPoliciesToDeleteFirst'));
  }
  try {
    const payload = {
      policy_id: selectedRowKeys.value
    };

    const res = await request.post('/policy/delete/', payload);

    if (res.code === 200) {
      message.success(pageText('pages.selectedPoliciesDeleted'));
      
      // 体验优化：如果当前页数据全被删除了，退回上一页
      if (dataSource.value.length === selectedRowKeys.value.length && pagination.current > 1) {
        pagination.current -= 1;
      }
      
      selectedRowKeys.value = []; // 清空选中
      fetchData(); // 重新拉取列表数据
    } else {
      message.error(pageText('pages.bulkDeletionFailed') + res.message);
    }
  } catch (error) {
    message.error(pageText('pages.requestFailedSelectedRecordsWereNotDeleted'));
  }
};

onDeactivated(() => {
  dispatchModalVisible.value = false;
});
</script>

<style scoped>
.policy-expanded-box { margin: 8px 16px 16px 16px; background: var(--arl-bg-white); border: 1px solid var(--arl-border-color); border-radius: 6px; }
.policy-section { padding: 16px 24px; }
.policy-title { font-weight: bold; color: var(--arl-text-color); margin-bottom: 16px; }
.policy-row { display: flex; margin-bottom: 12px; line-height: 1.5; }
.policy-row:last-child { margin-bottom: 0; }
.policy-label { color: var(--arl-text-color); width: 130px; flex-shrink: 0; }
.policy-val { color: var(--arl-text-color); word-break: break-word; }
.policy-divider { height: 1px; background: var(--arl-border-color); margin: 0; }

.page-modal-form { margin-top: 12px; }
.policy-action-links { display: inline-flex; align-items: center; gap: 4px; flex-wrap: nowrap; }
.policy-link-btn { padding: 0 4px; height: 22px; }
.policy-scope-loading { display: flex; align-items: center; gap: 8px; margin-bottom: 12px; color: var(--arl-text-secondary); font-size: 13px; }
.policy-dispatch-alert { margin-bottom: 12px; }
.policy-quick-filter-bar { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; margin-bottom: 8px; }
.policy-quick-filter-label { font-size: 12px; color: var(--arl-text-secondary); }
.policy-risk-resultset-card { padding: 12px 14px; margin-bottom: 8px; border: 1px solid var(--arl-border-color); border-radius: 6px; background: var(--arl-bg-soft, var(--arl-bg-white)); }
.policy-risk-resultset-summary { font-size: 13px; color: var(--arl-text-color); line-height: 1.5; }
.policy-risk-resultset-actions { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; margin-top: 8px; }
.policy-inline-action-btn { padding: 0; height: auto; }
.policy-risk-limit-hint { font-size: 12px; color: var(--arl-text-secondary); }
.policy-out-of-scope-alert { margin-top: 8px; }
.policy-out-of-scope-list { display: flex; flex-wrap: wrap; gap: 4px; margin-top: 4px; }
.policy-fanout-hint { display: flex; align-items: center; gap: 6px; margin-top: 6px; font-size: 12px; color: var(--arl-text-secondary); }
.policy-risk-cap-bar { display: flex; align-items: center; gap: 6px; margin-bottom: 12px; padding: 6px 10px; border-radius: 6px; background: var(--arl-bg-soft, var(--arl-bg-white)); border: 1px solid var(--arl-border-color); font-size: 12px; color: var(--arl-text-secondary); }
.policy-risk-range-desc { font-size: 12px; color: var(--arl-text-secondary); margin-bottom: 4px; }
</style>