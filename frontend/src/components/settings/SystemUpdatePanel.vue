<template>
  <div class="update-panel-root">
    <a-card data-setting-anchor="update" :title="pageText('pages.systemUpdateManagement')" size="small" class="page-dialog-content">
      <template #extra>
        <a-button size="small" :loading="checkingVersion || sourceStatusLoading" @click="handleRefreshAll">
          <template #icon><ReloadOutlined /></template>
          {{ pageText('pages.checkForUpdates') }}
        </a-button>
      </template>
      <a-descriptions bordered :column="1">
        <a-descriptions-item :label="pageText('pages.currentVersionLabel2')">
          <a-tag color="blue">{{ formatSystemVersion(localVersion) }}</a-tag>
        </a-descriptions-item>
        <a-descriptions-item :label="pageText('pages.latestAvailableVersion')">
          <a-tag :color="hasNewVersion ? 'red' : (isOffline ? 'orange' : 'green')">{{ formatSystemVersion(remoteVersion) }}</a-tag>
          <span v-if="hasNewVersion" style="margin-left: 10px; color: #f5222d; font-weight: bold;">
            {{ pageText('pages.newVersionAvailableAnUpdateIsRecommended') }}
          </span>
          <span v-else-if="isOffline" style="margin-left: 10px; color: #faad14;">
            {{ pageText('pages.unableToReachGithubCheckNetwork') }}
          </span>
          <span v-else-if="remoteVersion" style="margin-left: 10px; color: #52c41a;">
            {{ pageText('pages.alreadyUpToDate') }}
          </span>
        </a-descriptions-item>
        <a-descriptions-item :label="pageText('pages.imageRegistryAndUpdater')">
          <div class="registry-status-row">
            <a-tag :color="updaterOnline ? 'green' : (updaterLegacy ? 'blue' : 'default')">
              {{ updaterOnline ? pageText('pages.updaterOnlineStatus') : (updaterLegacy ? pageText('pages.updaterLegacyOnlineStatus') : pageText('pages.updaterOfflineStatus')) }}
            </a-tag>
            <template v-if="updaterOnline">
              <a-tag :color="registrySourceTagColor">{{ registrySourceLabel }}</a-tag>
              <a-tag :color="isPinnedTag ? 'orange' : 'default'">
                {{ pageText('pages.imageTagChannel', { tag: imageTag }) }}
              </a-tag>
              <a-popconfirm
                v-if="canSwitchRegistrySource"
                :title="pageText('pages.confirmSwitchRegistrySource', { target: alternateRegistryLabel })"
                @confirm="handleSwitchRegistrySource(alternateRegistrySource)"
              >
                <a-button size="small" :loading="switchingSource" :disabled="updateInProgress">
                  {{ alternateRegistryActionLabel }}
                </a-button>
              </a-popconfirm>
            </template>
          </div>
          <div v-if="updaterOnline && registrySource === 'custom'" class="registry-hint-text">
            {{ pageText('pages.customRegistryReadonlyHint', { registry: imageRegistry }) }}
          </div>
          <a-alert
            v-if="updaterLegacy"
            type="info"
            show-icon
            style="margin-top: 8px;"
            :message="pageText('pages.updaterLegacyOnlineHint')"
          />
          <a-alert
            v-else-if="!updaterOnline && updaterOfflineReason"
            type="warning"
            show-icon
            style="margin-top: 8px;"
            :message="pageText('pages.updaterOfflineTroubleshootHint', { reason: updaterOfflineReason })"
          />
          <a-alert
            v-if="updaterOnline && isPinnedTag"
            type="warning"
            show-icon
            style="margin-top: 8px;"
            :message="pageText('pages.pinnedTagBlocksOnlineUpdate', { tag: imageTag })"
          />
          <a-alert
            v-if="updaterOnline && updateInProgress"
            type="info"
            show-icon
            style="margin-top: 8px;"
            :message="pageText('pages.updateAlreadyInProgressHint')"
          >
            <template v-if="hasStoredLogToken" #action>
              <a-button size="small" type="primary" @click="handleReattachUpdateLogs">
                {{ pageText('pages.viewLiveUpdateLogs') }}
              </a-button>
            </template>
          </a-alert>
        </a-descriptions-item>
        <a-descriptions-item :label="pageText('pages.releaseNotes')">
          <div v-if="checkingVersion && !renderedReleaseNotes" class="release-notes-placeholder">
            {{ pageText('pages.loadingLabel2') }}
          </div>
          <div
            v-else-if="renderedReleaseNotes"
            class="markdown-release-notes"
            v-html="renderedReleaseNotes"
          ></div>
          <div v-else class="release-notes-empty">
            <span>{{ hasNewVersion ? pageText('pages.releaseNotesLoadFailedHint') : pageText('pages.noLocalReleaseNotesFound') }}</span>
            <div class="release-notes-empty-actions">
              <a-button size="small" :loading="checkingVersion" @click="checkVersion(true)">
                <template #icon><ReloadOutlined /></template>
                {{ pageText('pages.retryFetchReleaseNotes') }}
              </a-button>
              <a :href="releaseHtmlUrl" target="_blank" rel="noopener noreferrer">
                {{ pageText('pages.viewOnGithubReleases') }}
              </a>
            </div>
          </div>
        </a-descriptions-item>
      </a-descriptions>

      <div style="margin-top: 20px; text-align: center;">
        <a-popconfirm :title="pageText('pages.thisWillDownloadTheLatestImagesAndRestartSystem')" :disabled="isUpdateButtonDisabled" @confirm="handleStartUpdateClick">
          <a-button type="primary" size="large" danger :loading="updateButtonLoading" :disabled="isUpdateButtonDisabled">
            {{ pageText('pages.updateSystem') }}
          </a-button>
        </a-popconfirm>
        <div style="margin-top: 10px;">
          <a-checkbox v-model:checked="forceUpdateMode" :disabled="isPinnedTag || updateInProgress">{{ pageText('pages.forceShowUpdateButton') }}</a-checkbox>
        </div>
      </div>

      <!-- 开源仓库入口：纯文本外链，不嵌外部 badge/iframe，保证离线内网环境无破图 -->
      <a-divider style="margin: 20px 0 12px;" />
      <div style="text-align: center; font-size: 12px; color: var(--arl-text-color); opacity: 0.55;">
        <GithubOutlined style="margin-right: 4px;" />
        <span>{{ pageText('pages.sourceRepository') }}</span>
        <a href="https://github.com/owl234/ARL-Next" target="_blank" rel="noopener noreferrer">github.com/owl234/ARL-Next</a>
        <a-divider type="vertical" />
        <a href="https://github.com/owl234/ARL-Next/releases" target="_blank" rel="noopener noreferrer">{{ pageText('pages.releaseHistory') }}</a>
      </div>
    </a-card>

    <!-- 系统更新日志 Modal -->
    <a-modal
      v-model:open="updateModalVisible"
      :closable="updateFinished || pollDisconnectStalled"
      :maskClosable="false"
      :footer="null"
      width="840px"
      @cancel="handleModalCancel"
    >
      <template #title>
        <div style="display: flex; align-items: center; justify-content: space-between; padding-right: 24px;">
          <div style="display: flex; align-items: center; gap: 8px;">
            <RocketOutlined style="font-size: 17px; color: var(--arl-theme-text);" />
            <span class="page-sidebar-heading">{{ pageText('pages.arlNextOnlineSystemUpdate') }}</span>
          </div>
          <div style="display: flex; align-items: center; gap: 12px;">
            <div v-if="!updateFinished" class="update-heartbeat-badge">
              <span class="heartbeat-dot"></span>
              <span>{{ pageText('pages.runningLabel2') }}</span>
            </div>
            <div style="font-family: monospace; font-size: 13px; font-weight: 600; color: var(--arl-text-color); background: var(--arl-bg-subtle); padding: 2px 8px; border-radius: 4px;">
              {{ pageText('pages.elapsed') }} {{ formattedElapsedTime }}
            </div>
          </div>
        </div>
      </template>

      <!-- 阶段与总进度 -->
      <div style="margin-bottom: 12px; background: var(--arl-bg-light); border: 1px solid var(--arl-border-color); padding: 10px 14px; border-radius: 6px;">
        <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px;">
          <span style="font-size: 13px; font-weight: 500; color: var(--arl-text-color);">{{ currentStageTitle }}</span>
          <span style="font-size: 13px; font-weight: 600; color: var(--arl-theme-text);">{{ updateProgress }}%</span>
        </div>
        <a-progress :percent="updateProgress" :show-info="false" :status="updateHasError ? 'exception' : (updateFinished ? 'success' : 'active')" stroke-linecap="square" />
      </div>

      <!-- 实时镜像分层动态传输芯片 -->
      <div v-if="Object.keys(activeLayers).length > 0" class="update-layer-box">
        <div class="update-layer-header">
          <ThunderboltOutlined style="font-size: 14px;" />
          <span class="page-small-heading">{{ pageText('pages.transferringImageLayers') }}{{ Object.keys(activeLayers).length }} {{ pageText('pages.activeLayers') }}</span>
        </div>
        <div class="update-layer-list">
          <div v-for="(statusText, layerId) in activeLayers" :key="layerId" class="layer-chip">
            <span class="layer-id">{{ String(layerId).slice(0, 12) }}</span>
            <span class="layer-status">{{ statusText }}</span>
          </div>
        </div>
      </div>

      <!-- 终端控制台 -->
      <div class="arl-mono-terminal" style="height: 380px; overflow-y: auto; box-shadow: inset 0 2px 8px rgba(0,0,0,0.4);" ref="terminalRef">
        <pre style="margin: 0; white-space: pre-wrap; font-family: inherit; color: inherit; background: transparent; border: none; padding: 0; font-size: 12px; line-height: 1.6;">{{ updateLogs }}</pre>
      </div>

      <a-alert
        v-if="pollDisconnectStalled && !updateFinished"
        type="warning"
        show-icon
        style="margin-top: 12px;"
        :message="pageText('pages.updatePollStalledWarning')"
      />

      <div v-if="updateFinished || pollDisconnectStalled" style="margin-top: 16px; text-align: center;">
        <a-button v-if="updateFinished && !updateHasError" type="primary" size="large" @click="reloadPage" class="page-primary-action">{{ pageText('pages.updateCompletedReloadThePage') }}</a-button>
        <a-button v-else type="default" size="large" @click="handleModalCancel" class="page-rounded">{{ pageText('pages.closeWindow') }}</a-button>
      </div>
    </a-modal>
  </div>
</template>

<script setup>
import { ref, computed, watch, onMounted, onActivated, onDeactivated, onUnmounted, nextTick } from 'vue';
import { useI18n } from 'vue-i18n';
import { message, Modal } from 'ant-design-vue';
import { GithubOutlined, ReloadOutlined, RocketOutlined, ThunderboltOutlined } from '@ant-design/icons-vue';
import request from '@/utils/request';

const { t: pageText, locale: pageLocale } = useI18n({ useScope: 'global' });

const reloadPage = () => {
  window.location.reload();
};

const formatSystemVersion = (version) => {
  if (!version) return pageText('pages.loadingLabel2');
  return version === '未知版本' ? pageText('pages.unknownVersion') : version;
};

const localVersion = ref('');
const remoteVersion = ref('');
const releaseNotes = ref('');
const releaseHtmlUrl = ref('https://github.com/owl234/ARL-Next/releases');
const hasNewVersion = ref(false);
const isOffline = ref(false);
const checkingVersion = ref(false);
const checkVersionSeq = ref(0);
const forceUpdateMode = ref(false);

const POLL_STALL_THRESHOLD = 25;

const updaterOnline = ref(false);
const updaterLegacy = ref(false);
const updaterOfflineReason = ref('');
const sourceStatusLoading = ref(false);
const switchingSource = ref(false);
const registrySource = ref('aliyun');
const imageRegistry = ref('');
const imageTag = ref('latest');
const isPinnedTag = ref(false);
const updateInProgress = ref(false);
const hasStoredLogToken = ref(false);
const consecutivePollFailures = ref(0);
const pollDisconnectStalled = ref(false);

const registrySourceTagColor = computed(() => {
  if (registrySource.value === 'dockerhub') return 'geekblue';
  if (registrySource.value === 'custom') return 'purple';
  return 'cyan';
});

const registrySourceLabel = computed(() => {
  if (registrySource.value === 'dockerhub') return pageText('pages.registrySourceDockerHub');
  if (registrySource.value === 'custom') return pageText('pages.registrySourceCustom');
  return pageText('pages.registrySourceAliyun');
});

const canSwitchRegistrySource = computed(
  () => updaterOnline.value && (registrySource.value === 'aliyun' || registrySource.value === 'dockerhub')
);

const alternateRegistrySource = computed(() => (registrySource.value === 'dockerhub' ? 'aliyun' : 'dockerhub'));

const alternateRegistryLabel = computed(() =>
  alternateRegistrySource.value === 'dockerhub'
    ? pageText('pages.registrySourceDockerHub')
    : pageText('pages.registrySourceAliyun')
);

const alternateRegistryActionLabel = computed(() =>
  alternateRegistrySource.value === 'dockerhub'
    ? pageText('pages.switchToDockerHub')
    : pageText('pages.switchToAliyunAcr')
);

const isUpdateButtonDisabled = computed(
  () => isPinnedTag.value || updateInProgress.value || (!hasNewVersion.value && !forceUpdateMode.value)
);

const updateModalVisible = ref(false);
const updateLogs = ref('');
const updateProgress = ref(0);
const updatePollInterval = ref(null);
const logByteOffset = ref(0);
const updateFinished = ref(false);
const terminalRef = ref(null);
const updateButtonLoading = ref(false);
const updateHasError = ref(false);
const updateOfflineNotices = ref('');

const updateElapsedSeconds = ref(0);
const updateTimer = ref(null);
const activeLayers = ref({});
const currentStageKey = ref('pages.preparingTheUpdateEnvironment');
const currentStageTitle = computed(() => pageText(currentStageKey.value));

const formattedElapsedTime = computed(() => {
  const mins = Math.floor(updateElapsedSeconds.value / 60);
  const secs = updateElapsedSeconds.value % 60;
  return `${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}`;
});

const renderedReleaseNotes = computed(() => {
  const source = (releaseNotes.value || '').replace(/\u0000/g, '').trim();
  if (!source) return '';

  const tokens = [];
  const stash = (fragment) => {
    const idx = tokens.length;
    tokens.push(fragment);
    return `\u0000TOKEN_${idx}\u0000`;
  };

  let html = source
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');

  html = html.replace(/`([^`\n]+)`/g, (_, code) => stash(`<code>${code}</code>`));

  html = html.replace(/\[([^\]]+)\]\(((?:https?:\/\/|\.?\/)[^)\s]+)\)/g, (_, label, rawHref) => {
    const resolved = rawHref.startsWith('http')
      ? rawHref
      : `https://github.com/owl234/ARL-Next/blob/main/${rawHref.replace(/^\.\//, '')}`;
    return stash(`<a href="${resolved}" target="_blank" rel="noopener noreferrer">${label}</a>`);
  });

  html = html.replace(/https?:\/\/[^\s<>"')\]]+?(?=[.,;:!?]?(?:\s|$))/g, (url) =>
    stash(`<a href="${url}" target="_blank" rel="noopener noreferrer">${url}</a>`)
  );

  html = html.replace(/^\s*(?:-{3,}|\*{3,}|_{3,})\s*$/gm, '<hr/>');
  html = html.replace(/^### (.*$)/gim, '<h4>$1</h4>');
  html = html.replace(/^## (.*$)/gim, '<h3>$1</h3>');
  html = html.replace(/^# (.*$)/gim, '<h2>$1</h2>');
  html = html.replace(/^&gt;\s?(.*$)/gim, '<blockquote>$1</blockquote>');

  html = html.replace(/\*\*([^*\n]+)\*\*/g, '<strong>$1</strong>');

  html = html.replace(/^\s*[-*]\s+(.*$)/gim, '<li class="md-ul">$1</li>');
  html = html.replace(/^\s*\d+\.\s+(.*$)/gim, '<li class="md-ol">$1</li>');

  html = html.replace(/\r?\n\r?\n/g, '<div class="md-gap"></div>');
  html = html.replace(/\r?\n/g, '<br/>');
  html = html
    .replace(/(<\/h[234]>|<hr\/>|<\/blockquote>)\s*<br\/>/g, '$1')
    .replace(/<br\/>\s*(<h[234]>|<hr\/>|<blockquote>|<li\b)/g, '$1')
    .replace(/<\/li>\s*<br\/>/g, '</li>');

  return html.replace(/\u0000TOKEN_(\d+)\u0000/g, (_, idx) => tokens[Number(idx)] ?? '');
});

const checkVersion = async (force = false) => {
  if (force && checkingVersion.value) return;
  const seq = ++checkVersionSeq.value;
  checkingVersion.value = true;
  try {
    const params = { lang: pageLocale.value || 'zh-CN' };
    if (force) params.refresh = 1;
    const res = await request.get('/api/system_config/check_update', { params });
    if (seq !== checkVersionSeq.value) return;
    if (res.code === 200 && res.data) {
      localVersion.value = res.data.local_version || '未知版本';
      remoteVersion.value = res.data.remote_version || localVersion.value;
      hasNewVersion.value = Boolean(res.data.has_new_version);
      isOffline.value = Boolean(res.data.is_offline);
      releaseNotes.value = res.data.release_notes || '';
      releaseHtmlUrl.value = res.data.html_url || 'https://github.com/owl234/ARL-Next/releases';
    }
  } catch (e) {
    if (seq !== checkVersionSeq.value) return;
    console.error('检查版本更新失败', e);
    try {
      const localRes = await request.get('/api/system_config/local_version');
      if (seq === checkVersionSeq.value && localRes.code === 200) {
        localVersion.value = localRes.data.version;
      }
    } catch (_) {}
  } finally {
    if (seq === checkVersionSeq.value) {
      checkingVersion.value = false;
    }
  }
};

const fetchRegistrySourceStatus = async () => {
  sourceStatusLoading.value = true;
  try {
    const tokenRes = await request.post('/api/system_config/request_update_token', { purpose: 'status' });
    if (tokenRes.code !== 200 || !tokenRes.data?.token) {
      updaterOnline.value = false;
      if (typeof updaterLegacy !== 'undefined') updaterLegacy.value = false;
      if (typeof updaterOfflineReason !== 'undefined') updaterOfflineReason.value = 'token';
      return;
    }
    const resp = await fetch('/update_stream/source_status', {
      headers: { 'X-Update-Token': tokenRes.data.token }
    });
    if (!resp.ok) {
      updaterOnline.value = false;
      if (resp.status === 404) {
        if (typeof updaterLegacy !== 'undefined') updaterLegacy.value = true;
        if (typeof updaterOfflineReason !== 'undefined') updaterOfflineReason.value = '';
      } else {
        if (typeof updaterLegacy !== 'undefined') updaterLegacy.value = false;
        if (typeof updaterOfflineReason !== 'undefined') updaterOfflineReason.value = `HTTP ${resp.status || 'error'}`;
      }
      return;
    }
    const data = await resp.json();
    if (data && data.status === 'ok') {
      updaterOnline.value = Boolean(data.updater_online ?? true);
      if (typeof updaterLegacy !== 'undefined') updaterLegacy.value = false;
      if (typeof updaterOfflineReason !== 'undefined') updaterOfflineReason.value = '';
      registrySource.value = data.registry_source || 'aliyun';
      imageRegistry.value = data.image_registry || '';
      imageTag.value = data.image_tag || 'latest';
      isPinnedTag.value = Boolean(data.is_pinned_tag);
      updateInProgress.value = Boolean(data.update_in_progress);
      if (typeof sessionStorage !== 'undefined') {
        try {
          if (!updateInProgress.value) {
            sessionStorage.removeItem('arl_update_log_token');
            if (typeof hasStoredLogToken !== 'undefined') hasStoredLogToken.value = false;
          } else if (typeof hasStoredLogToken !== 'undefined') {
            hasStoredLogToken.value = Boolean(sessionStorage.getItem('arl_update_log_token'));
          }
        } catch (_) {}
      }
    } else {
      updaterOnline.value = false;
      if (typeof updaterLegacy !== 'undefined') updaterLegacy.value = false;
      if (typeof updaterOfflineReason !== 'undefined') updaterOfflineReason.value = 'invalid response';
    }
  } catch (_) {
    updaterOnline.value = false;
    if (typeof updaterLegacy !== 'undefined') updaterLegacy.value = false;
    if (typeof updaterOfflineReason !== 'undefined') updaterOfflineReason.value = 'network';
  } finally {
    sourceStatusLoading.value = false;
  }
};

const handleSwitchRegistrySource = async (targetSource) => {
  if (switchingSource.value) return;
  switchingSource.value = true;
  try {
    const tokenRes = await request.post('/api/system_config/request_update_token', { purpose: 'control' });
    if (tokenRes.code !== 200 || !tokenRes.data?.token) {
      message.error(tokenRes.message || pageText('pages.failedToObtainUpdateToken'));
      return;
    }
    const resp = await fetch('/update_stream/set_source', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-Update-Token': tokenRes.data.token
      },
      body: JSON.stringify({ source: targetSource })
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok || data.status !== 'ok') {
      const reason = data.message || `HTTP ${resp.status}`;
      message.error(pageText('pages.registrySourceSwitchFailed', { reason }));
      return;
    }
    registrySource.value = data.registry_source || targetSource;
    imageRegistry.value = data.image_registry || '';
    imageTag.value = data.image_tag || 'latest';
    isPinnedTag.value = Boolean(data.is_pinned_tag);
    updateInProgress.value = Boolean(data.update_in_progress);
    const label = registrySource.value === 'dockerhub'
      ? pageText('pages.registrySourceDockerHub')
      : pageText('pages.registrySourceAliyun');
    message.success(pageText('pages.registrySourceSwitchedSuccess', { target: label }));
  } catch (err) {
    message.error(pageText('pages.registrySourceSwitchFailed', { reason: err?.message || 'network error' }));
  } finally {
    switchingSource.value = false;
  }
};

const handleRefreshAll = () => {
  checkVersion(true);
  fetchRegistrySourceStatus();
};

const applyUpdateStageFromPayload = (data, logsText) => {
  const stageMap = {
    snapshot: { key: 'pages.stage13CreatingAStableSnapshotOfThe', progress: 15 },
    pull_core: { key: 'pages.stage13PullingTheCoreImageToExtract', progress: 30 },
    pull_images: { key: 'pages.stage23PullingTheLatestImagesFromThe', progress: 55 },
    extract_files: { key: 'pages.stage23SyncingHostInfrastructureFiles', progress: 70 },
    deploy: { key: 'pages.stage33StartingServiceContainersAndCheckingTheir', progress: 80 }
  };

  const structuredStage = data?.stage && stageMap[data.stage];
  if (structuredStage) {
    currentStageKey.value = structuredStage.key;
    updateProgress.value = Math.max(updateProgress.value, structuredStage.progress);
  }

  const text = logsText || '';
  if (!structuredStage) {
    if (text.includes('正在为当前运行版本创建稳定备份快照')) {
      currentStageKey.value = 'pages.stage13CreatingAStableSnapshotOfThe';
      updateProgress.value = Math.max(updateProgress.value, 15);
    }
    if (text.includes('正在拉取核心镜像')) {
      currentStageKey.value = 'pages.stage13PullingTheCoreImageToExtract';
      updateProgress.value = Math.max(updateProgress.value, 30);
    }
    if (
      text.includes('正在预拉取全量微服务镜像') ||
      text.includes('正在拉取最新微服务镜像') ||
      text.includes('正在从阿里云镜像库极速拉取最新构建')
    ) {
      currentStageKey.value = 'pages.stage23PullingTheLatestImagesFromThe';
      updateProgress.value = Math.max(updateProgress.value, 60);
    }
    if (text.includes('核心镜像拉取完成') || text.includes('基础架构同步完毕')) {
      currentStageKey.value = 'pages.stage23SyncingHostInfrastructureFiles';
      updateProgress.value = Math.max(updateProgress.value, 70);
    }
    if (text.includes('所有微服务镜像拉取完成') || text.includes('正在启动生产多服务容器组')) {
      currentStageKey.value = 'pages.stage33StartingServiceContainersAndCheckingTheir';
      updateProgress.value = Math.max(updateProgress.value, 80);
    }
  }
  if (text.includes('后端服务已完全就绪')) {
    currentStageKey.value = 'pages.stage33BackendServicesAndDatabaseAreReady';
    updateProgress.value = Math.max(updateProgress.value, 95);
  }
};

const handleStartUpdateClick = async () => {
  try {
    const res = await request.get('/api/system_config/running_task_count');
    const runningCount = res.code === 200 && res.data ? (res.data.running_count || 0) : 0;
    if (runningCount > 0) {
      Modal.confirm({
        title: pageText('pages.scanningTasksAreRunning'),
        content: pageText('pages.thereAreCountRunningScanningTasksUpdatingTheSystem', { count: runningCount }),
        okText: pageText('pages.interruptTasksAndUpdate'),
        okType: 'danger',
        cancelText: pageText('pages.cancelAndWaitForTasksToFinish'),
        onOk: () => {
          startUpdate();
        }
      });
      return;
    }
  } catch (e) {
    console.warn('获取运行中任务数量失败，跳过前置阻断', e);
  }
  startUpdate();
};

// 面板由 KeepAlive 缓存；已离开页面的异步回调不能结束下一次更新。
let updateSession = null;
const stopUpdateTimers = () => {
  const previous = updateSession;
  updateSession = null;
  previous?.cancel?.();
  updateButtonLoading.value = false;
  if (updatePollInterval.value) {
    clearInterval(updatePollInterval.value);
    updatePollInterval.value = null;
  }
  if (updateTimer.value) {
    clearInterval(updateTimer.value);
    updateTimer.value = null;
  }
  activeLayers.value = {};
};

const finishUpdate = (stageKey, { progress = null, hasError = false } = {}) => {
  stopUpdateTimers();
  currentStageKey.value = stageKey;
  if (progress !== null) updateProgress.value = progress;
  updateFinished.value = true;
  updateHasError.value = hasError;
  updateOfflineNotices.value = '';
  if (typeof consecutivePollFailures !== 'undefined') consecutivePollFailures.value = 0;
  if (typeof pollDisconnectStalled !== 'undefined') pollDisconnectStalled.value = false;
  if (typeof sessionStorage !== 'undefined') {
    try {
      sessionStorage.removeItem('arl_update_log_token');
    } catch (_) {}
  }
  if (typeof hasStoredLogToken !== 'undefined') hasStoredLogToken.value = false;
};

const handleModalCancel = () => {
  updateModalVisible.value = false;
  stopUpdateTimers();
  if (typeof pollDisconnectStalled !== 'undefined') pollDisconnectStalled.value = false;
  if (typeof consecutivePollFailures !== 'undefined') consecutivePollFailures.value = 0;
  if (typeof fetchRegistrySourceStatus === 'function') {
    fetchRegistrySourceStatus();
  }
};

const scrollToBottom = () => {
  nextTick(() => {
    if (terminalRef.value) {
      terminalRef.value.scrollTop = terminalRef.value.scrollHeight;
    }
  });
};

const startUpdate = async (reattachLogToken = '') => {
  const isReattach = typeof reattachLogToken === 'string' && Boolean(reattachLogToken);
  if (!isReattach && updateButtonLoading.value) return;
  stopUpdateTimers();
  const session = {};
  updateSession = session;
  const isCurrent = () => updateSession === session;
  if (!isReattach) updateButtonLoading.value = true;
  try {
    let token = '';
    if (!isReattach) {
      const res = await request.post('/api/system_config/request_update_token');
      if (!isCurrent()) return;
      if (res.code !== 200) {
        message.error(res.message || pageText('pages.failedToObtainUpdateToken'));
        updateButtonLoading.value = false;
        return;
      }
      token = res.data.token;
    }

    updateModalVisible.value = true;
    updateHasError.value = false;
    updateOfflineNotices.value = '';
    if (typeof consecutivePollFailures !== 'undefined') consecutivePollFailures.value = 0;
    if (typeof pollDisconnectStalled !== 'undefined') pollDisconnectStalled.value = false;
    updateLogs.value = isReattach
      ? pageText('pages.reattachingUpdateLogs')
      : pageText('pages.startingTheUpdateService');
    updateProgress.value = 10;
    updateFinished.value = false;
    updateButtonLoading.value = false;
    logByteOffset.value = 0;
    activeLayers.value = {};
    updateElapsedSeconds.value = 0;
    currentStageKey.value = 'pages.preparingTheUpdateEnvironment';

    updateTimer.value = setInterval(() => {
      if (!isCurrent()) return;
      updateElapsedSeconds.value++;
    }, 1000);

    let logToken = isReattach ? reattachLogToken : '';
    if (!isReattach) {
      const triggerUrl = '/update_stream/trigger';
      const controller = typeof AbortController !== 'undefined' ? new AbortController() : null;
      const timeout = controller ? setTimeout(() => controller.abort(), 30000) : null;
      session.cancel = () => {
        if (timeout !== null) clearTimeout(timeout);
        controller?.abort();
      };
      try {
        const triggerRes = await fetch(triggerUrl, {
          method: 'POST', headers: { 'X-Update-Token': token }, signal: controller?.signal,
        });
        const triggerData = await triggerRes.json().catch(() => ({}));
        if (!isCurrent()) return;
        if (controller?.signal.aborted) throw new Error('Update trigger timed out');
        if (!triggerRes.ok) {
          if (triggerRes.status === 409 && triggerData.error_code === 'pinned_tag') {
            if (typeof isPinnedTag !== 'undefined') isPinnedTag.value = true;
            const pinnedHint = pageText('pages.pinnedTagBlocksOnlineUpdate', { tag: triggerData.image_tag || (typeof imageTag !== 'undefined' ? imageTag.value : 'latest') });
            updateLogs.value += `[ERROR] ${pinnedHint}\n`;
            finishUpdate('pages.failedToStartUpdate', { hasError: true });
            return;
          }
          if (triggerRes.status === 409 && triggerData.error_code === 'update_in_progress') {
            if (typeof updateInProgress !== 'undefined') updateInProgress.value = true;
            updateLogs.value += `[ERROR] ${pageText('pages.updateAlreadyInProgressHint')}\n`;
            finishUpdate('pages.failedToStartUpdate', { hasError: true });
            return;
          }
          if (triggerRes.status === 409 && triggerData.error_code === 'deploy_in_progress') {
            updateLogs.value += `[ERROR] ${pageText('pages.deployInProgressBlocksOnlineUpdate')}\n`;
            finishUpdate('pages.failedToStartUpdate', { hasError: true });
            return;
          }
          if (triggerRes.status) {
            const detail = triggerData.message || (triggerRes.status === 502 ? 'Bad Gateway (arl-updater.service offline)' : 'Unexpected response');
            updateLogs.value += pageText('pages.errorUpdateRequestFailedWithDetail', { status: triggerRes.status, detail });
          } else {
            updateLogs.value += pageText('pages.errorUpdateRequestFailedTheServiceReturnedAnUnexpected');
          }
          finishUpdate('pages.failedToStartUpdate', { hasError: true });
          return;
        }
        logToken = triggerData.log_token;
        if (!logToken) throw new Error('Missing updater log token');
        if (typeof sessionStorage !== 'undefined') {
          try {
            sessionStorage.setItem('arl_update_log_token', logToken);
          } catch (_) {}
        }
        if (typeof hasStoredLogToken !== 'undefined') hasStoredLogToken.value = true;
      } catch (e) {
        if (!isCurrent()) return;
        if (controller?.signal.aborted) {
          updateLogs.value += pageText('pages.updateTriggerTimeout');
          finishUpdate('pages.updateTriggerTimeout', { hasError: true });
          fetchRegistrySourceStatus();
          return;
        }
        updateLogs.value += pageText('pages.errorCannotConnectToTheUpdateServiceCheckThe');
        finishUpdate('pages.cannotConnectToUpdateService', { hasError: true });
        return;
      } finally {
        session.cancel = null;
        if (timeout !== null) clearTimeout(timeout);
      }
    }

    if (updatePollInterval.value) {
      clearInterval(updatePollInterval.value);
    }

    const stallThreshold = typeof POLL_STALL_THRESHOLD !== 'undefined' ? POLL_STALL_THRESHOLD : 25;
    let pollInFlight = false;
    const pollOnce = async () => {
      if (!isCurrent() || pollInFlight || updateFinished.value) return;
      pollInFlight = true;
      const controller = typeof AbortController !== 'undefined' ? new AbortController() : null;
      const abortTimer = controller && typeof setTimeout === 'function' ? setTimeout(() => controller.abort(), 8000) : null;
      session.cancel = () => {
        if (abortTimer) clearTimeout(abortTimer);
        controller?.abort();
      };
      try {
        const pollUrl = `/update_stream/log?offset=${logByteOffset.value}`;
        const fetchOpts = { headers: { 'X-Update-Read-Token': logToken } };
        if (controller) fetchOpts.signal = controller.signal;
        const logRes = await fetch(pollUrl, fetchOpts);
        if (!isCurrent()) return;
        if (!logRes.ok) {
          if (logRes.status === 403) {
            finishUpdate('pages.failedToObtainUpdateToken', { hasError: true });
            return;
          }
          if (logRes.status === 401) {
            finishUpdate('pages.systemUpdatedBasicAuthProtectionIsActive', { progress: 100 });
            updateLogs.value += pageText('pages.doneSystemUpdatedBasicAuthProtectionIsActiveRefresh');
            scrollToBottom();
            message.success(pageText('pages.systemUpdatedRefreshThePage'), 8);
            return;
          }
          if (typeof consecutivePollFailures !== 'undefined') {
            consecutivePollFailures.value += 1;
            if (consecutivePollFailures.value >= stallThreshold && typeof pollDisconnectStalled !== 'undefined') {
              pollDisconnectStalled.value = true;
            }
          }
          if (updateOfflineNotices.value !== 'network') {
            updateOfflineNotices.value = 'network';
            updateLogs.value += pageText('pages.gatewayRestartingOrServiceTemporarilyUnavailableWaitingForThe');
            scrollToBottom();
          }
          return;
        }

        if (typeof consecutivePollFailures !== 'undefined') consecutivePollFailures.value = 0;
        if (typeof pollDisconnectStalled !== 'undefined') pollDisconnectStalled.value = false;
        updateOfflineNotices.value = '';

        const contentType = logRes.headers.get("content-type") || "";
        if (contentType.includes("application/json")) {
          const data = await logRes.json();
          if (!isCurrent()) return;
          if (data.offset !== undefined && data.offset >= logByteOffset.value) {
            logByteOffset.value = data.offset;
          }
          if (data.chunk) {
            updateLogs.value += data.chunk;
            scrollToBottom();
          }

          if (data.progress && typeof data.progress === 'object') {
            activeLayers.value = data.progress;
          } else {
            activeLayers.value = {};
          }

          if (!updateFinished.value) {
            applyUpdateStageFromPayload(data, updateLogs.value);
          }

          if (data.done) {
            if (typeof updateInProgress !== 'undefined') updateInProgress.value = false;
            finishUpdate('pages.systemUpdateAndDeploymentCompleted', { progress: 100 });
            message.success(pageText('pages.systemUpdatedSelectReloadBelowToRefreshThePage'), 5);
          } else if (data.error) {
            if (typeof updateInProgress !== 'undefined') updateInProgress.value = false;
            finishUpdate('pages.systemUpdateFailed', { hasError: true });
            if (data.error_code === 'rate_limited') {
              message.error(pageText('pages.updateRateLimitedError'), 10);
            } else {
              message.error(pageText('pages.systemUpdateFailedCheckTheLogs'), 8);
            }
          }
        } else {
          const logText = await logRes.text();
          if (!isCurrent()) return;
          updateLogs.value = logText;
          scrollToBottom();
          if (logText.includes('[DONE]')) {
            if (typeof updateInProgress !== 'undefined') updateInProgress.value = false;
            finishUpdate('pages.systemUpdated', { progress: 100 });
            message.success(pageText('pages.systemUpdated'), 5);
          } else if (logText.includes('[ERROR]')) {
            if (typeof updateInProgress !== 'undefined') updateInProgress.value = false;
            finishUpdate('pages.systemUpdateFailed', { hasError: true });
            message.error(pageText('pages.systemUpdateFailedLabel2'), 8);
          }
        }
      } catch (err) {
        if (!isCurrent()) return;
        if (typeof consecutivePollFailures !== 'undefined') {
          consecutivePollFailures.value += 1;
          if (consecutivePollFailures.value >= stallThreshold && typeof pollDisconnectStalled !== 'undefined') {
            pollDisconnectStalled.value = true;
          }
        }
        if (updateOfflineNotices.value !== 'container') {
          updateOfflineNotices.value = 'container';
          updateLogs.value += pageText('pages.networkDisconnectedWaitingForContainersToRecover');
          scrollToBottom();
        }
      } finally {
        session.cancel = null;
        if (abortTimer && typeof clearTimeout === 'function') clearTimeout(abortTimer);
        pollInFlight = false;
      }
    };

    updatePollInterval.value = setInterval(pollOnce, 1200);
    if (isReattach) {
      pollOnce();
    }

  } catch (e) {
    if (!isCurrent()) return;
    message.error(pageText('pages.failedToStartUpdateLabel2'));
    console.error(e);
    updateButtonLoading.value = false;
    stopUpdateTimers();
  }
};

const handleReattachUpdateLogs = () => {
  if (typeof sessionStorage === 'undefined') return;
  let saved = '';
  try {
    saved = sessionStorage.getItem('arl_update_log_token') || '';
  } catch (_) {
    saved = '';
  }
  if (!saved) {
    hasStoredLogToken.value = false;
    return;
  }
  startUpdate(saved);
};

const closeModals = () => {
  updateModalVisible.value = false;
  stopUpdateTimers();
};

// 面板可能延迟挂载于已激活的 KeepAlive 页面 Tab 内，用失活标记区分首次激活与切页重返。
let hasDeactivated = false;
onMounted(() => {
  checkVersion();
  fetchRegistrySourceStatus();
});

onDeactivated(() => {
  stopUpdateTimers();
  hasDeactivated = true;
});

onActivated(() => {
  if (!hasDeactivated) return;
  hasDeactivated = false;
  checkVersion();
  fetchRegistrySourceStatus();
});

watch(pageLocale, () => {
  checkVersion();
});

onUnmounted(() => {
  stopUpdateTimers();
});

defineExpose({
  checkVersion,
  fetchRegistrySourceStatus,
  stopUpdateTimers,
  closeModals
});
</script>

<style scoped>
.update-panel-root { max-width: 1240px; }
.page-dialog-content { max-width: 100%; }
.page-dialog-content :deep(.ant-descriptions-item-label) { width: 150px; min-width: 130px; }
.registry-status-row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.registry-hint-text { margin-top: 6px; font-size: 12px; color: var(--arl-text-secondary); }
.page-sidebar-heading { font-weight: 600; font-size: 15px; color: var(--arl-text-color); }
.page-small-heading { font-weight: 600; font-size: 12px; }
.page-primary-action { border-radius: 6px; padding: 0 32px; font-weight: 600; }
.page-rounded { border-radius: 6px; }

.markdown-release-notes {
  max-height: 380px;
  overflow-y: auto;
  line-height: 1.6;
  font-size: 13px;
  background: var(--arl-bg-subtle);
  padding: 12px 16px;
  border-radius: 6px;
  border: 1px solid var(--arl-border-color);
  word-break: break-word;
}

.markdown-release-notes :deep(h2) {
  margin: 14px 0 8px 0;
  font-weight: 700;
  font-size: 15px;
  color: var(--arl-text-color);
}

.markdown-release-notes :deep(h3) {
  margin: 12px 0 8px 0;
  font-weight: 700;
  font-size: 14px;
  color: var(--arl-text-color);
}

.markdown-release-notes :deep(h4) {
  margin: 10px 0 6px 0;
  font-weight: 600;
  font-size: 13px;
  color: var(--arl-text-color);
}

.markdown-release-notes :deep(h2:first-child),
.markdown-release-notes :deep(h3:first-child),
.markdown-release-notes :deep(h4:first-child) {
  margin-top: 0;
}

.markdown-release-notes :deep(strong) {
  font-weight: 600;
}

.markdown-release-notes :deep(code) {
  background: var(--arl-bg-hover);
  padding: 2px 6px;
  border-radius: 4px;
  font-family: var(--arl-font-mono, monospace);
  font-size: 12px;
}

.markdown-release-notes :deep(a) {
  color: var(--arl-theme-text);
  text-decoration: underline;
}

.markdown-release-notes :deep(hr) {
  border: none;
  border-top: 1px solid var(--arl-border-color);
  margin: 12px 0;
}

.markdown-release-notes :deep(blockquote) {
  margin: 8px 0;
  padding: 4px 10px;
  border-left: 3px solid var(--arl-border-color);
  color: var(--arl-text-secondary);
}

.markdown-release-notes :deep(li.md-ul) {
  margin-left: 18px;
  line-height: 1.8;
  list-style-type: disc;
}

.markdown-release-notes :deep(li.md-ol) {
  margin-left: 18px;
  line-height: 1.8;
  list-style-type: decimal;
}

.markdown-release-notes :deep(.md-gap) {
  height: 6px;
}

.release-notes-placeholder,
.release-notes-empty {
  padding: 12px 16px;
  border-radius: 6px;
  background: var(--arl-bg-subtle);
  border: 1px dashed var(--arl-border-color);
  color: var(--arl-text-secondary);
  font-size: 13px;
  line-height: 1.6;
}

.release-notes-empty-actions {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-top: 8px;
  flex-wrap: wrap;
}

.update-heartbeat-badge {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  background: rgba(82, 196, 26, 0.12);
  color: #52c41a;
  border: 1px solid rgba(82, 196, 26, 0.3);
  padding: 2px 8px;
  border-radius: 12px;
  font-size: 12px;
  font-weight: 500;
}

.heartbeat-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background-color: #52c41a;
  animation: pulse-dot 1.5s infinite ease-in-out;
}

@keyframes pulse-dot {
  0% { transform: scale(0.8); opacity: 0.5; }
  50% { transform: scale(1.3); opacity: 1; }
  100% { transform: scale(0.8); opacity: 0.5; }
}

.update-layer-box {
  margin-bottom: 12px;
  background: var(--arl-theme-soft-bg);
  border: 1px dashed var(--arl-theme-soft-border);
  border-radius: 6px;
  padding: 8px 12px;
}

.update-layer-header {
  display: flex;
  align-items: center;
  gap: 6px;
  color: var(--arl-theme-text);
  margin-bottom: 6px;
}

.update-layer-list {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  max-height: 80px;
  overflow-y: auto;
}

.layer-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  background: var(--arl-bg-white);
  border: 1px solid var(--arl-border-color);
  padding: 2px 8px;
  border-radius: 4px;
  font-size: 11px;
  font-family: monospace;
}

.layer-id {
  font-weight: 600;
  color: var(--arl-theme-text);
}

.layer-status {
  color: var(--arl-text-color);
  opacity: 0.85;
}
</style>
