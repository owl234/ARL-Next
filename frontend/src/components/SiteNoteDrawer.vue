<template>
  <a-drawer
    :open="open"
    :title="null"
    :closable="false"
    :width="drawerWidth"
    :zIndex="zIndex"
    placement="right"
    destroyOnClose
    rootClassName="site-note-drawer-root"
    :bodyStyle="{ padding: 0, display: 'flex', flexDirection: 'column', height: '100%', overflow: 'hidden' }"
    @close="handleClose"
  >
    <!-- 顶部吸顶头：站点上下文与计数 -->
    <div class="note-drawer-header">
      <div class="note-header-top">
        <div class="note-header-title-wrap">
          <div class="note-header-badge">
            <file-text-outlined />
          </div>
          <div class="note-header-titles">
            <div class="note-header-title-row">
              <span class="note-header-main">{{ assetText('assets.siteNoteDrawerTitle') }}</span>
              <a-tag color="blue" class="note-total-tag">
                {{ assetText('assets.noteTotalRecords', { count: total }) }}
              </a-tag>
            </div>
            <div class="note-site-row">
              <a
                v-if="site"
                :href="site"
                target="_blank"
                rel="noopener noreferrer"
                class="note-site-link"
                :title="site"
              >{{ site }}</a>
              <a-tooltip :title="assetText('assets.copyWebsite')">
                <a-button type="text" size="small" class="note-copy-btn" :disabled="!site" @click="handleCopySite">
                  <template #icon><copy-outlined /></template>
                </a-button>
              </a-tooltip>
              <a-tag
                v-if="status"
                :color="Number(status) === 200 ? 'success' : (Number(status) >= 400 ? 'error' : 'default')"
                class="note-status-tag"
              >
                HTTP {{ status }}
              </a-tag>
            </div>
            <div v-if="siteTitle" class="note-site-subtitle" :title="siteTitle">{{ siteTitle }}</div>
          </div>
        </div>
        <a-button type="text" size="small" class="note-close-btn" @click="handleClose">
          <template #icon><close-outlined /></template>
        </a-button>
      </div>

      <!-- 快捷追加输入区 -->
      <div class="note-composer">
        <a-textarea
          ref="composerInputRef"
          v-model:value="newNoteContent"
          :auto-size="{ minRows: 3, maxRows: 6 }"
          :maxlength="2000"
          show-count
          :placeholder="assetText('assets.noteInputPlaceholder')"
          @keydown="handleComposerKeydown"
        />
        <div class="note-composer-actions">
          <span class="note-composer-hint">Ctrl / ⌘ + Enter</span>
          <a-button
            type="primary"
            size="small"
            :loading="submitting"
            :disabled="!newNoteContent.trim() || !site"
            @click="handleAddNote"
          >
            <template #icon><plus-outlined /></template>
            {{ assetText('assets.appendNoteAction') }}
          </a-button>
        </div>
      </div>
    </div>

    <!-- 时间线主体滚动区 -->
    <div class="note-timeline-body">
      <div v-if="loading && notes.length === 0" class="note-skeleton-list">
        <a-skeleton active :paragraph="{ rows: 2 }" />
        <a-skeleton active :paragraph="{ rows: 2 }" />
      </div>

      <div v-else-if="loadError" class="note-error-box">
        <a-result status="warning" :title="loadError">
          <template #extra>
            <a-button size="small" type="primary" @click="fetchNotes(1, false)">
              {{ assetText('assets.noteRetryAction') }}
            </a-button>
          </template>
        </a-result>
      </div>

      <div v-else-if="notes.length === 0" class="note-empty-wrap">
        <ArlEmpty compact :description="assetText('assets.noteEmptyTimeline')" />
      </div>

      <div v-else class="note-timeline-list">
        <div v-for="item in notes" :key="item._id" class="note-entry-card">
          <div class="note-entry-header">
            <div class="note-entry-meta">
              <span class="note-entry-author">{{ item.created_by || 'system' }}</span>
              <span class="note-entry-dot">·</span>
              <span class="note-entry-time">{{ item.created_at }}</span>
              <span v-if="item.is_edited" class="note-entry-edited">
                ({{ assetText('assets.noteEditedAt', { time: item.updated_at }) }})
              </span>
              <a-tag v-if="formatSourceLabel(item)" class="note-source-tag">
                {{ formatSourceLabel(item) }}
              </a-tag>
            </div>
            <div v-if="editingId !== item._id" class="note-entry-ops">
              <a-button type="text" size="small" class="note-op-btn" @click="startEdit(item)">
                <template #icon><edit-outlined /></template>
                {{ assetText('assets.noteEditAction') }}
              </a-button>
              <a-popconfirm
                :title="assetText('assets.noteDeleteConfirm')"
                :ok-text="assetText('assets.confirm')"
                :cancel-text="assetText('tasks.cancel')"
                ok-type="danger"
                @confirm="handleDeleteNote(item)"
              >
                <a-button
                  type="text"
                  danger
                  size="small"
                  class="note-op-btn"
                  :loading="deletingId === item._id"
                >
                  <template #icon><delete-outlined /></template>
                  {{ assetText('assets.noteDeleteAction') }}
                </a-button>
              </a-popconfirm>
            </div>
          </div>

          <div v-if="editingId === item._id" class="note-edit-box">
            <a-textarea
              v-model:value="editingContent"
              :auto-size="{ minRows: 3, maxRows: 8 }"
              :maxlength="2000"
              show-count
              @keydown="e => handleEditKeydown(e, item)"
            />
            <div class="note-edit-actions">
              <a-button size="small" :disabled="savingEdit" @click="cancelEdit">
                {{ assetText('assets.cancel') }}
              </a-button>
              <a-button
                type="primary"
                size="small"
                :loading="savingEdit"
                :disabled="!editingContent.trim()"
                @click="handleSaveEdit(item)"
              >
                {{ assetText('assets.noteSaveAction') }}
              </a-button>
            </div>
          </div>

          <div v-else class="note-entry-content">{{ item.content }}</div>
        </div>

        <div v-if="notes.length < total" class="note-load-more">
          <a-button size="small" :loading="loadingMore" @click="loadMoreNotes">
            {{ assetText('assets.noteLoadMore') }} ({{ notes.length }}/{{ total }})
          </a-button>
        </div>
      </div>
    </div>
  </a-drawer>
</template>

<script setup>
import { computed, nextTick, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { message } from 'ant-design-vue';
import {
  CloseOutlined,
  CopyOutlined,
  DeleteOutlined,
  EditOutlined,
  FileTextOutlined,
  PlusOutlined,
} from '@ant-design/icons-vue';
import request from '../utils/request';
import { copyText } from '../utils/clipboard';
import { normalizeSiteKey } from '../utils/siteNotes';
import ArlEmpty from './ArlEmpty.vue';

const { t: assetText } = useI18n({ useScope: 'global' });

const props = defineProps({
  open: {
    type: Boolean,
    default: false,
  },
  site: {
    type: String,
    default: '',
  },
  siteTitle: {
    type: String,
    default: '',
  },
  status: {
    type: [Number, String],
    default: '',
  },
  sourceType: {
    type: String,
    default: '',
  },
  scopeId: {
    type: String,
    default: '',
  },
  taskId: {
    type: String,
    default: '',
  },
  zIndex: {
    type: Number,
    default: 1000,
  },
});

const emit = defineEmits(['update:open', 'updated']);

const drawerWidth = computed(() => (window.innerWidth > 640 ? '520px' : '92vw'));

const loading = ref(false);
const loadingMore = ref(false);
const loadError = ref('');
const notes = ref([]);
const total = ref(0);
const currentPage = ref(1);
const pageSize = 50;

const composerInputRef = ref(null);
const newNoteContent = ref('');
const submitting = ref(false);

const editingId = ref('');
const editingContent = ref('');
const savingEdit = ref(false);
const deletingId = ref('');

let activeRequestSeq = 0;

const resetState = () => {
  notes.value = [];
  total.value = 0;
  currentPage.value = 1;
  loadError.value = '';
  newNoteContent.value = '';
  editingId.value = '';
  editingContent.value = '';
};

const fetchNotes = async (page = 1, append = false) => {
  const targetSite = (props.site || '').trim();
  if (!targetSite) {
    resetState();
    return;
  }
  const reqSeq = ++activeRequestSeq;
  if (append) {
    loadingMore.value = true;
  } else {
    loading.value = true;
    loadError.value = '';
  }

  try {
    const res = await request.get('/site_note/', {
      params: { site: targetSite, page, size: pageSize },
    });
    if (reqSeq !== activeRequestSeq) return;
    if (res?.code === 200) {
      const incoming = Array.isArray(res.items) ? res.items : [];
      notes.value = append ? [...notes.value, ...incoming] : incoming;
      total.value = Number(res.total || 0);
      currentPage.value = page;
      if (!append && res.summary) {
        emit('updated', {
          siteKey: res.site_key || normalizeSiteKey(targetSite),
          summary: res.summary,
        });
      }
    } else {
      loadError.value = res?.message || assetText('assets.noteLoadFailed');
    }
  } catch (err) {
    if (reqSeq !== activeRequestSeq) return;
    loadError.value = err?.response?.data?.message || assetText('assets.noteLoadFailed');
  } finally {
    if (reqSeq === activeRequestSeq) {
      loading.value = false;
      loadingMore.value = false;
    }
  }
};

watch(
  () => [props.open, props.site],
  ([isOpen, siteVal]) => {
    if (isOpen && siteVal) {
      resetState();
      fetchNotes(1, false);
      nextTick(() => {
        composerInputRef.value?.focus?.();
      });
    } else if (!isOpen) {
      activeRequestSeq += 1;
      editingId.value = '';
      editingContent.value = '';
    }
  },
  { immediate: true }
);

const loadMoreNotes = () => {
  if (loadingMore.value || notes.value.length >= total.value) return;
  fetchNotes(currentPage.value + 1, true);
};

const handleAddNote = async () => {
  const content = newNoteContent.value.trim();
  if (!content) {
    message.warning(assetText('assets.noteEmptyWarning'));
    return;
  }
  if (!props.site) {
    message.warning(assetText('assets.noteNoValidSite'));
    return;
  }
  submitting.value = true;
  try {
    const payload = {
      site: props.site,
      content,
    };
    if (props.sourceType) payload.source_type = props.sourceType;
    if (props.scopeId) payload.scope_id = props.scopeId;
    if (props.taskId) payload.task_id = props.taskId;

    const res = await request.post('/site_note/', payload);
    if (res?.code === 200) {
      const created = res.data?.item;
      const summary = res.data?.summary;
      if (created) {
        notes.value = [created, ...notes.value];
        total.value += 1;
      }
      newNoteContent.value = '';
      message.success(assetText('assets.noteAddedSuccess'));
      if (summary) {
        emit('updated', {
          siteKey: summary.site_key || normalizeSiteKey(props.site),
          summary,
        });
      }
    } else {
      message.error(res?.message || assetText('assets.noteSaveFailed'));
    }
  } catch (err) {
    message.error(err?.response?.data?.message || assetText('assets.noteSaveFailed'));
  } finally {
    submitting.value = false;
  }
};

const startEdit = (item) => {
  editingId.value = item._id;
  editingContent.value = item.content || '';
};

const cancelEdit = () => {
  editingId.value = '';
  editingContent.value = '';
};

const handleSaveEdit = async (item) => {
  const content = editingContent.value.trim();
  if (!content) {
    message.warning(assetText('assets.noteEmptyWarning'));
    return;
  }
  savingEdit.value = true;
  try {
    const res = await request.post('/site_note/update/', {
      _id: item._id,
      content,
    });
    if (res?.code === 200) {
      const updatedItem = res.data?.item;
      const summary = res.data?.summary;
      if (updatedItem) {
        const idx = notes.value.findIndex(n => n._id === item._id);
        if (idx >= 0) {
          notes.value.splice(idx, 1, updatedItem);
        }
      }
      cancelEdit();
      message.success(assetText('assets.noteUpdatedSuccess'));
      if (summary) {
        emit('updated', {
          siteKey: summary.site_key || normalizeSiteKey(props.site),
          summary,
        });
      }
    } else {
      message.error(res?.message || assetText('assets.noteSaveFailed'));
    }
  } catch (err) {
    message.error(err?.response?.data?.message || assetText('assets.noteSaveFailed'));
  } finally {
    savingEdit.value = false;
  }
};

const handleDeleteNote = async (item) => {
  deletingId.value = item._id;
  try {
    const res = await request.post('/site_note/delete/', { _id: item._id });
    if (res?.code === 200) {
      notes.value = notes.value.filter(n => n._id !== item._id);
      total.value = Math.max(0, total.value - 1);
      if (editingId.value === item._id) {
        cancelEdit();
      }
      message.success(assetText('assets.noteDeletedSuccess'));
      const summary = res.data?.summary;
      if (summary) {
        emit('updated', {
          siteKey: summary.site_key || normalizeSiteKey(props.site),
          summary,
        });
      }
    } else {
      message.error(res?.message || assetText('assets.noteDeleteFailed'));
    }
  } catch (err) {
    message.error(err?.response?.data?.message || assetText('assets.noteDeleteFailed'));
  } finally {
    deletingId.value = '';
  }
};

const handleComposerKeydown = (e) => {
  if ((e.ctrlKey || e.metaKey) && e.key === 'Enter' && !submitting.value && newNoteContent.value.trim()) {
    e.preventDefault();
    handleAddNote();
  }
};

const handleEditKeydown = (e, item) => {
  if ((e.ctrlKey || e.metaKey) && e.key === 'Enter' && !savingEdit.value && editingContent.value.trim()) {
    e.preventDefault();
    handleSaveEdit(item);
  }
};

const formatSourceLabel = (item) => {
  if (item.scope_name) {
    return assetText('assets.noteSourceScope', { name: item.scope_name });
  }
  if (item.task_name) {
    return assetText('assets.noteSourceTask', { name: item.task_name });
  }
  if (item.source_type === 'batch') {
    return assetText('assets.noteSourceBatch');
  }
  if (item.source_type === 'chain') {
    return assetText('assets.noteSourceChain');
  }
  return '';
};

const handleCopySite = async () => {
  if (!props.site) return;
  const ok = await copyText(props.site);
  if (ok) message.success(assetText('assets.copiedValue', { value: props.site }));
};

const handleClose = () => {
  emit('update:open', false);
};
</script>

<style scoped>
.note-drawer-header {
  flex-shrink: 0;
  padding: 16px 20px 14px;
  border-bottom: 1px solid var(--arl-border-color);
  background: var(--arl-bg-card);
}

.note-header-top {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 14px;
}

.note-header-title-wrap {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  min-width: 0;
  flex: 1;
}

.note-header-badge {
  width: 32px;
  height: 32px;
  border-radius: 8px;
  background: color-mix(in srgb, var(--arl-theme-color) 12%, transparent);
  color: var(--arl-theme-text, var(--arl-theme-color));
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 16px;
  flex-shrink: 0;
}

.note-header-titles {
  min-width: 0;
  flex: 1;
}

.note-header-title-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.note-header-main {
  font-size: 15px;
  font-weight: 600;
  color: var(--arl-text-color);
}

.note-total-tag {
  margin: 0;
  font-size: 11px;
}

.note-site-row {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-top: 4px;
  flex-wrap: wrap;
}

.note-site-link {
  font-size: 13px;
  font-weight: 500;
  word-break: break-all;
}

.note-copy-btn {
  padding: 0 4px;
  height: 20px;
  color: var(--arl-text-secondary);
}

.note-status-tag {
  margin: 0;
  font-size: 11px;
  line-height: 18px;
}

.note-site-subtitle {
  margin-top: 2px;
  font-size: 12px;
  color: var(--arl-text-secondary);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.note-close-btn {
  color: var(--arl-text-secondary);
  flex-shrink: 0;
}

.note-composer {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.note-composer-actions {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.note-composer-hint {
  font-size: 11px;
  color: var(--arl-text-secondary);
}

.note-timeline-body {
  flex: 1;
  overflow-y: auto;
  padding: 16px 20px 24px;
  background: var(--arl-bg-layout);
}

.note-skeleton-list {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.note-empty-wrap,
.note-error-box {
  padding: 28px 0;
}

.note-timeline-list {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.note-entry-card {
  padding: 12px 14px;
  border-radius: 8px;
  border: 1px solid var(--arl-border-color);
  background: var(--arl-bg-card);
}

.note-entry-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 8px;
  flex-wrap: wrap;
}

.note-entry-meta {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  font-size: 12px;
  color: var(--arl-text-secondary);
}

.note-entry-author {
  font-weight: 600;
  color: var(--arl-text-color);
}

.note-entry-dot {
  opacity: 0.6;
}

.note-entry-edited {
  font-size: 11px;
  color: var(--arl-text-secondary);
}

.note-source-tag {
  margin: 0;
  font-size: 11px;
  line-height: 18px;
  max-width: 180px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.note-entry-ops {
  display: flex;
  align-items: center;
  gap: 2px;
}

.note-op-btn {
  padding: 0 6px;
  font-size: 12px;
}

.note-entry-content {
  font-size: 13px;
  line-height: 1.6;
  color: var(--arl-text-color);
  white-space: pre-wrap;
  word-break: break-word;
}

.note-edit-box {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.note-edit-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}

.note-load-more {
  display: flex;
  justify-content: center;
  padding-top: 6px;
}
</style>
