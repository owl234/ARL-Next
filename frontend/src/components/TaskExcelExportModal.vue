<template>
  <a-modal
    :open="open"
    :title="taskText('tasks.excelExportModalTitle')"
    width="640px"
    centered
    wrapClassName="arl-theme-modal excel-export-modal-wrap"
    rootClassName="arl-theme-modal"
    :confirmLoading="exporting"
    :okText="taskText('tasks.excelExportConfirmBtn')"
    :cancelText="taskText('tasks.cancel')"
    :okButtonProps="{ disabled: isConfirmDisabled }"
    :maskClosable="!exporting"
    :closable="!exporting"
    @ok="handleConfirmExport"
    @cancel="handleCancel"
  >
    <div class="excel-export-modal-body">
      <!-- 1. 超出任务数上限拦截提示 -->
      <a-alert
        v-if="isOverTaskLimit"
        type="error"
        show-icon
        class="export-alert"
        :message="taskText('tasks.excelExportTooManyTasks', { max: MAX_EXCEL_EXPORT_TASKS, count: tasks.length })"
      />

      <!-- 2. 进行中/排队中任务快照提示 -->
      <a-alert
        v-if="activeTaskCount > 0"
        type="warning"
        show-icon
        class="export-alert"
        :message="taskText('tasks.excelExportActiveTasksNotice', { count: activeTaskCount })"
      />

      <!-- 3. 待导出任务复核卡片（单/多任务自适应，支持跨页复核与展开收起） -->
      <div class="export-card">
        <div class="export-card-header">
          <div class="export-card-heading">
            <span class="export-card-title">{{ taskText('tasks.excelExportTaskListHeading') }}</span>
            <span class="export-count-pill">{{ tasks.length }}</span>
          </div>
          <span class="export-format-meta">{{ taskText('tasks.excelExportWorkbookFormatHint') }}</span>
        </div>

        <div v-if="crossPageCount > 0" class="export-cross-page-bar">
          <a-tag color="warning" class="export-cross-page-tag">
            {{ taskText('tasks.includesCountSelectionsRetainedFromOtherPages', { count: crossPageCount }) }}
          </a-tag>
        </div>

        <!-- 单任务紧凑条带 -->
        <div v-if="tasks.length === 1" class="export-single-task-row">
          <span class="export-task-label">{{ tasks[0].label }}</span>
          <a-tag
            v-if="tasks[0].status && isActiveTaskStatus(tasks[0].status)"
            color="processing"
            class="export-task-status-tag"
          >
            {{ formatTaskStatus(tasks[0].status) }}
          </a-tag>
        </div>

        <!-- 多任务首行对齐可滚动清单 -->
        <div v-else-if="tasks.length > 1" class="export-task-list-shell">
          <div class="export-task-items">
            <div v-for="(item, idx) in visibleTasks" :key="item.id || idx" class="export-task-item">
              <span class="export-task-idx">{{ idx + 1 }}.</span>
              <span class="export-task-label">{{ item.label }}</span>
              <a-tag
                v-if="item.status && isActiveTaskStatus(item.status)"
                color="processing"
                class="export-task-status-tag"
              >
                {{ formatTaskStatus(item.status) }}
              </a-tag>
            </div>
          </div>
          <div v-if="hasOverflowTasks" class="export-list-toggle">
            <a-button
              type="link"
              size="small"
              class="export-toggle-btn"
              @click="tasksExpanded = !tasksExpanded"
            >
              {{ tasksExpanded ? taskText('assets.collapseList') : taskText('assets.expandAllCount', { count: tasks.length }) }}
            </a-button>
          </div>
        </div>

        <!-- 空任务兜底提示 -->
        <div v-else class="export-empty-hint">
          {{ taskText('tasks.selectTasksToExportFirst') }}
        </div>
      </div>

      <!-- 4. 工作表维度选择卡片（3 列等宽可勾选轻卡片网格） -->
      <div class="export-card">
        <div class="export-card-header">
          <div class="export-card-heading">
            <span class="export-card-title">{{ taskText('tasks.excelExportSheetsLabel') }}</span>
            <span class="export-count-pill" :class="{ 'is-empty': isNoSheetsSelected }">
              {{ selectedSheets.length }} / {{ ALL_EXCEL_SHEETS.length }}
            </span>
          </div>
          <div class="export-quick-actions">
            <a-button
              type="link"
              size="small"
              class="export-quick-btn"
              :disabled="exporting || isAllSheetsSelected"
              @click="selectAllSheets"
            >
              {{ taskText('tasks.excelExportSelectAll') }}
            </a-button>
            <span class="export-action-sep" aria-hidden="true"></span>
            <a-button
              type="link"
              size="small"
              class="export-quick-btn"
              :disabled="exporting || isDefaultSheetsSelected"
              @click="resetDefaultSheets"
            >
              {{ taskText('tasks.excelExportResetDefault') }}
            </a-button>
            <span class="export-action-sep" aria-hidden="true"></span>
            <a-button
              type="link"
              size="small"
              class="export-quick-btn"
              :disabled="exporting || isNoSheetsSelected"
              @click="clearSheets"
            >
              {{ taskText('tasks.excelExportClearSheets') }}
            </a-button>
          </div>
        </div>

        <div class="sheet-group">
          <div class="sheet-group-header">
            <span class="sheet-group-label">{{ taskText('tasks.excelExportCoreGroupTitle') }}</span>
            <span class="sheet-group-count">{{ selectedCoreCount }} / {{ defaultSheetOptions.length }}</span>
          </div>
          <div class="sheet-grid">
            <a-checkbox
              v-for="item in defaultSheetOptions"
              :key="item.key"
              class="sheet-option-tile"
              :class="{ 'is-selected': selectedSheetSet.has(item.key), 'is-disabled': exporting }"
              :checked="selectedSheetSet.has(item.key)"
              :disabled="exporting"
              @change="(e) => toggleSheet(item.key, e.target.checked)"
            >
              <span class="sheet-option-label" :title="taskText(item.i18nKey)">
                {{ taskText(item.i18nKey) }}
              </span>
            </a-checkbox>
          </div>
        </div>

        <div class="sheet-group-divider"></div>

        <div class="sheet-group">
          <div class="sheet-group-header">
            <span class="sheet-group-label">{{ taskText('tasks.excelExportExtendedGroupTitle') }}</span>
            <span class="sheet-group-count">{{ selectedExtendedCount }} / {{ extendedSheetOptions.length }}</span>
          </div>
          <div class="sheet-grid">
            <a-checkbox
              v-for="item in extendedSheetOptions"
              :key="item.key"
              class="sheet-option-tile"
              :class="{ 'is-selected': selectedSheetSet.has(item.key), 'is-disabled': exporting }"
              :checked="selectedSheetSet.has(item.key)"
              :disabled="exporting"
              @change="(e) => toggleSheet(item.key, e.target.checked)"
            >
              <span class="sheet-option-label" :title="taskText(item.i18nKey)">
                {{ taskText(item.i18nKey) }}
              </span>
            </a-checkbox>
          </div>
        </div>

        <div class="export-hint-caption">
          {{ taskText('tasks.excelExportEmptyAndCapHint', { maxRows: MAX_EXCEL_ROWS_PER_SHEET }) }}
        </div>
      </div>

      <!-- 5. 跨任务资产去重开关卡片（左说明右开关） -->
      <div class="export-card export-dedup-card">
        <div class="export-dedup-content">
          <div class="export-dedup-title">{{ taskText('tasks.excelExportDeduplicateLabel') }}</div>
          <div class="export-dedup-hint">{{ taskText('tasks.excelExportDeduplicateHint') }}</div>
        </div>
        <a-switch
          v-model:checked="deduplicate"
          :disabled="exporting"
          class="export-dedup-switch"
        />
      </div>
    </div>
  </a-modal>
</template>

<script setup>
import { ref, computed, watch } from 'vue';
import { message } from 'ant-design-vue';
import { useI18n } from 'vue-i18n';
import request from '../utils/request';
import { formatTaskStatus } from '../constants/taskStatus';
import {
  ALL_EXCEL_SHEETS,
  DEFAULT_EXCEL_SHEETS,
  EXCEL_SHEET_OPTIONS,
  MAX_EXCEL_EXPORT_TASKS,
  MAX_EXCEL_ROWS_PER_SHEET,
  SHEET_I18N_KEY_MAP,
  buildExcelExportPayload,
  extractBlobErrorMessage,
  isActiveTaskStatus,
  parseExportResponseHeaders,
  parseFilenameFromContentDisposition,
} from '../utils/taskExcelExport';

const props = defineProps({
  open: { type: Boolean, default: false },
  tasks: { type: Array, default: () => [] },
  crossPageCount: { type: Number, default: 0 },
});

const emit = defineEmits(['update:open', 'exported']);

const { t: taskText } = useI18n({ useScope: 'global' });

const PREVIEW_LIMIT = 10;
const exporting = ref(false);
const tasksExpanded = ref(false);
const selectedSheets = ref([...DEFAULT_EXCEL_SHEETS]);
const deduplicate = ref(true);

const defaultSheetOptions = EXCEL_SHEET_OPTIONS.filter((item) => item.group === 'default');
const extendedSheetOptions = EXCEL_SHEET_OPTIONS.filter((item) => item.group === 'extended');

const selectedSheetSet = computed(() => new Set(selectedSheets.value));
const selectedCoreCount = computed(() => (
  defaultSheetOptions.filter((item) => selectedSheetSet.value.has(item.key)).length
));
const selectedExtendedCount = computed(() => (
  extendedSheetOptions.filter((item) => selectedSheetSet.value.has(item.key)).length
));
const isAllSheetsSelected = computed(() => selectedSheets.value.length === ALL_EXCEL_SHEETS.length);
const isNoSheetsSelected = computed(() => selectedSheets.value.length === 0);
const isDefaultSheetsSelected = computed(() => (
  selectedSheets.value.length === DEFAULT_EXCEL_SHEETS.length
  && DEFAULT_EXCEL_SHEETS.every((key) => selectedSheetSet.value.has(key))
));

const isOverTaskLimit = computed(() => props.tasks.length > MAX_EXCEL_EXPORT_TASKS);
const activeTaskCount = computed(() => props.tasks.filter((item) => isActiveTaskStatus(item?.status)).length);
const hasOverflowTasks = computed(() => props.tasks.length > PREVIEW_LIMIT);
const visibleTasks = computed(() => (
  tasksExpanded.value || !hasOverflowTasks.value
    ? props.tasks
    : props.tasks.slice(0, PREVIEW_LIMIT)
));
const isConfirmDisabled = computed(() => (
  exporting.value
  || props.tasks.length === 0
  || isOverTaskLimit.value
  || selectedSheets.value.length === 0
));

watch(() => props.open, (isOpen) => {
  if (isOpen) {
    tasksExpanded.value = false;
  }
});

const toggleSheet = (key, checked) => {
  const next = new Set(selectedSheets.value);
  if (checked) {
    next.add(key);
  } else {
    next.delete(key);
  }
  selectedSheets.value = ALL_EXCEL_SHEETS.filter((sheetKey) => next.has(sheetKey));
};

const selectAllSheets = () => {
  selectedSheets.value = [...ALL_EXCEL_SHEETS];
};

const resetDefaultSheets = () => {
  selectedSheets.value = [...DEFAULT_EXCEL_SHEETS];
};

const clearSheets = () => {
  selectedSheets.value = [];
};

const handleCancel = () => {
  if (exporting.value) return;
  emit('update:open', false);
};

const handleConfirmExport = async () => {
  if (exporting.value) return;
  if (props.tasks.length === 0) {
    message.warning(taskText('tasks.selectTasksToExportFirst'));
    return;
  }
  if (isOverTaskLimit.value) {
    message.error(taskText('tasks.excelExportTooManyTasks', { max: MAX_EXCEL_EXPORT_TASKS, count: props.tasks.length }));
    return;
  }
  if (selectedSheets.value.length === 0) {
    message.warning(taskText('tasks.excelExportSelectAtLeastOneSheet'));
    return;
  }

  const payload = buildExcelExportPayload({
    taskIds: props.tasks.map((item) => item.id),
    sheets: selectedSheets.value,
    deduplicate: deduplicate.value,
  });

  exporting.value = true;
  const loadingKey = 'batch_excel_export';
  message.loading({ content: taskText('tasks.generatingExcelExport'), key: loadingKey, duration: 0 });

  try {
    const response = await request.post('/export/batch/', payload, {
      responseType: 'blob',
      returnFullResponse: true,
      timeout: 300000,
    });

    const headers = response?.headers || {};
    const rawBlob = response?.data instanceof Blob
      ? response.data
      : new Blob([response?.data || response], {
          type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        });

    const contentType = String(headers['content-type'] || rawBlob.type || '').toLowerCase();
    if (contentType.includes('application/json')) {
      const errMsg = await extractBlobErrorMessage(rawBlob, taskText('tasks.unknownError'));
      message.error({
        content: taskText('tasks.excelExportFailedWithReason', { reason: errMsg }),
        key: loadingKey,
        duration: 4,
      });
      return;
    }

    const fallbackName = props.tasks.length === 1
      ? `ARL_Task_${props.tasks[0].id}_Export.xlsx`
      : `ARL_Batch_Export_${props.tasks.length}_Tasks.xlsx`;
    const filename = parseFilenameFromContentDisposition(headers['content-disposition'], fallbackName);

    const downloadUrl = window.URL.createObjectURL(rawBlob);
    const link = document.createElement('a');
    link.href = downloadUrl;
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    window.URL.revokeObjectURL(downloadUrl);

    const meta = parseExportResponseHeaders(headers);
    if (meta.truncated && meta.truncatedSheets.length > 0) {
      const localizedSheets = meta.truncatedSheets
        .map((key) => (SHEET_I18N_KEY_MAP[key] ? taskText(SHEET_I18N_KEY_MAP[key]) : key))
        .join('、');
      message.warning({
        content: taskText('tasks.excelExportTruncatedWarning', {
          maxRows: MAX_EXCEL_ROWS_PER_SHEET,
          sheets: localizedSheets,
        }),
        key: loadingKey,
        duration: 6,
      });
    } else {
      message.success({
        content: taskText('tasks.excelExportCompleted'),
        key: loadingKey,
        duration: 2,
      });
    }

    emit('exported', { payload, meta, filename });
    emit('update:open', false);
  } catch (error) {
    const reason = await extractBlobErrorMessage(error, taskText('tasks.exportFailedCheckTheConsole'));
    message.error({
      content: taskText('tasks.excelExportFailedWithReason', { reason }),
      key: loadingKey,
      duration: 4,
    });
  } finally {
    exporting.value = false;
  }
};
</script>

<style scoped>
.excel-export-modal-body {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding-top: 2px;
  max-height: calc(100vh - 180px);
  overflow-y: auto;
}

.excel-export-modal-body :deep(.export-alert) {
  border-radius: 8px;
}

.export-card {
  background: var(--arl-bg-light);
  border: 1px solid var(--arl-border-color);
  border-radius: 8px;
  padding: 10px 14px;
}

.export-card-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 8px;
}

.export-card-heading {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.export-card-title {
  font-size: 13px;
  font-weight: 600;
  color: var(--arl-text-color);
  line-height: 1.4;
}

.export-count-pill {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  padding: 0 7px;
  height: 20px;
  border-radius: 10px;
  font-family: var(--arl-font-mono);
  font-size: 11px;
  font-weight: 600;
  color: var(--arl-theme-color);
  background: var(--arl-theme-soft-bg);
  border: 1px solid var(--arl-theme-soft-border);
  line-height: 1;
}

.export-count-pill.is-empty {
  color: var(--arl-text-secondary);
  background: var(--arl-bg-hover);
  border-color: var(--arl-border-color);
}

.export-format-meta {
  font-size: 12px;
  color: var(--arl-text-secondary);
  line-height: 1.4;
}

.export-cross-page-bar {
  margin-bottom: 8px;
}

.export-cross-page-bar :deep(.export-cross-page-tag) {
  margin: 0;
  white-space: normal;
  line-height: 1.5;
  padding: 2px 8px;
}

.export-single-task-row {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 10px;
  border-radius: 6px;
  background: var(--arl-bg-card);
  border: 1px solid var(--arl-border-color);
}

.export-task-list-shell {
  border-radius: 6px;
  background: var(--arl-bg-card);
  border: 1px solid var(--arl-border-color);
  overflow: hidden;
}

.export-task-items {
  max-height: 136px;
  overflow-y: auto;
  padding: 4px 0;
}

.export-task-item {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 5px 10px;
  transition: background-color 0.15s ease;
}

.export-task-item:hover {
  background: var(--arl-bg-hover);
}

.export-task-idx {
  min-width: 22px;
  text-align: right;
  color: var(--arl-text-secondary);
  font-family: var(--arl-font-mono);
  font-size: 12px;
  line-height: 1.55;
  flex-shrink: 0;
}

.export-task-label {
  flex: 1;
  min-width: 0;
  color: var(--arl-text-color);
  font-family: var(--arl-font-mono);
  font-size: 12px;
  line-height: 1.55;
  word-break: break-word;
  overflow-wrap: anywhere;
}

.export-card :deep(.export-task-status-tag) {
  margin: 1px 0 0;
  font-size: 11px;
  line-height: 16px;
  padding: 0 6px;
  flex-shrink: 0;
}

.export-list-toggle {
  padding: 4px 10px;
  border-top: 1px dashed var(--arl-border-color);
  display: flex;
  justify-content: center;
}

.export-list-toggle :deep(.export-toggle-btn) {
  padding: 0 4px;
  height: auto;
  font-size: 12px;
}

.export-empty-hint {
  font-size: 12px;
  color: var(--arl-text-secondary);
  padding: 6px 2px;
}

.export-quick-actions {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.export-quick-actions :deep(.export-quick-btn) {
  padding: 0 4px;
  height: 22px;
  line-height: 22px;
  font-size: 12px;
}

.export-action-sep {
  width: 1px;
  height: 11px;
  background: var(--arl-border-color);
  flex-shrink: 0;
}

.sheet-group-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 8px;
}

.sheet-group-label {
  font-size: 12px;
  font-weight: 500;
  color: var(--arl-text-secondary);
  line-height: 1.4;
}

.sheet-group-count {
  font-family: var(--arl-font-mono);
  font-size: 11px;
  color: var(--arl-text-secondary);
  flex-shrink: 0;
}

.sheet-group-divider {
  border-top: 1px dashed var(--arl-border-color);
  margin: 12px 0 10px;
}

.sheet-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
}

.sheet-grid :deep(.sheet-option-tile) {
  display: flex;
  align-items: center;
  width: 100%;
  min-width: 0;
  margin: 0;
  padding: 7px 10px;
  border-radius: 6px;
  border: 1px solid var(--arl-border-color);
  background: var(--arl-bg-card);
  box-sizing: border-box;
  user-select: none;
  transition: border-color 0.2s ease, background-color 0.2s ease;
}

.sheet-grid :deep(.sheet-option-tile::after) {
  display: none;
}

.sheet-grid :deep(.sheet-option-tile:not(.is-disabled):hover) {
  border-color: var(--arl-theme-soft-border);
}

.sheet-grid :deep(.sheet-option-tile.is-selected) {
  background: var(--arl-theme-soft-bg);
  border-color: var(--arl-theme-soft-border);
}

.sheet-grid :deep(.sheet-option-tile .ant-checkbox) {
  top: 0;
  flex-shrink: 0;
}

.sheet-grid :deep(.sheet-option-tile .ant-checkbox + span) {
  flex: 1;
  min-width: 0;
  padding-inline-start: 8px;
  padding-inline-end: 0;
  display: flex;
  align-items: center;
}

.sheet-option-label {
  display: block;
  width: 100%;
  font-size: 13px;
  line-height: 1.4;
  color: var(--arl-text-color);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.sheet-grid :deep(.sheet-option-tile.is-selected .sheet-option-label) {
  font-weight: 500;
}

.export-hint-caption {
  margin-top: 12px;
  padding-top: 10px;
  border-top: 1px solid var(--arl-border-color);
  font-size: 12px;
  color: var(--arl-text-secondary);
  line-height: 1.55;
}

.export-dedup-card {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
}

.export-dedup-content {
  flex: 1;
  min-width: 0;
}

.export-dedup-title {
  font-size: 13px;
  font-weight: 600;
  color: var(--arl-text-color);
  line-height: 1.45;
}

.export-dedup-hint {
  margin-top: 4px;
  font-size: 12px;
  color: var(--arl-text-secondary);
  line-height: 1.55;
}

.export-dedup-card :deep(.export-dedup-switch) {
  flex-shrink: 0;
}

@media (max-width: 560px) {
  .sheet-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>

<style>
body.dark-mode .excel-export-modal-wrap .export-single-task-row,
body.dark-mode .excel-export-modal-wrap .export-task-list-shell,
body.dark-mode .excel-export-modal-wrap .sheet-grid .sheet-option-tile:not(.is-selected) {
  background: var(--arl-bg-subcard);
}
</style>
