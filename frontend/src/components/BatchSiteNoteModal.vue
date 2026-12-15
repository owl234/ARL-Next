<template>
  <a-modal
    :open="open"
    :title="assetText('assets.batchNoteModalTitle')"
    :confirmLoading="submitting"
    :okButtonProps="{ disabled: !canSubmit }"
    :okText="assetText('assets.appendNoteAction')"
    :cancelText="assetText('assets.cancel')"
    width="560px"
    wrapClassName="arl-theme-modal"
    rootClassName="arl-theme-modal"
    destroyOnClose
    @ok="handleSubmit"
    @cancel="handleClose"
  >
    <div class="batch-note-body">
      <div class="batch-note-summary">
        {{ assetText('assets.batchNoteTargetSummary', { selected: selectedCount || deduplicatedSites.length, count: deduplicatedSites.length }) }}
      </div>

      <a-alert
        v-if="exceedsLimit"
        type="warning"
        show-icon
        :message="assetText('assets.batchNoteLimitNotice')"
        class="batch-note-alert"
      />

      <!-- 显式列出待操作站点清单，避免跨页多选导致误操作 -->
      <div class="batch-site-list">
        <div v-for="(entry, idx) in deduplicatedSites" :key="entry.key" class="batch-site-item">
          <span class="batch-site-index">{{ idx + 1 }}.</span>
          <span class="batch-site-url">{{ entry.site }}</span>
        </div>
      </div>

      <a-textarea
        v-model:value="noteContent"
        :auto-size="{ minRows: 4, maxRows: 8 }"
        :maxlength="2000"
        show-count
        :placeholder="assetText('assets.noteInputPlaceholder')"
        @keydown="handleKeydown"
      />
    </div>
  </a-modal>
</template>

<script setup>
import { computed, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { message } from 'ant-design-vue';
import request from '../utils/request';
import { deduplicateSiteUrls } from '../utils/siteNotes';

const MAX_BATCH_SITES = 500;

const { t: assetText } = useI18n({ useScope: 'global' });

const props = defineProps({
  open: {
    type: Boolean,
    default: false,
  },
  sites: {
    type: Array,
    default: () => [],
  },
  selectedCount: {
    type: Number,
    default: 0,
  },
  sourceType: {
    type: String,
    default: 'batch',
  },
  scopeId: {
    type: String,
    default: '',
  },
  taskId: {
    type: String,
    default: '',
  },
});

const emit = defineEmits(['update:open', 'submitted']);

const noteContent = ref('');
const submitting = ref(false);

const deduplicatedSites = computed(() => deduplicateSiteUrls(props.sites));
const exceedsLimit = computed(() => deduplicatedSites.value.length > MAX_BATCH_SITES);
const canSubmit = computed(() => (
  deduplicatedSites.value.length > 0 &&
  !exceedsLimit.value &&
  Boolean(noteContent.value.trim()) &&
  !submitting.value
));

watch(
  () => props.open,
  (isOpen) => {
    if (isOpen) {
      noteContent.value = '';
    }
  }
);

const handleSubmit = async () => {
  if (!deduplicatedSites.value.length) {
    message.warning(assetText('assets.noteNoValidSite'));
    return;
  }
  if (exceedsLimit.value) {
    message.warning(assetText('assets.batchNoteLimitNotice'));
    return;
  }
  const content = noteContent.value.trim();
  if (!content) {
    message.warning(assetText('assets.noteEmptyWarning'));
    return;
  }

  submitting.value = true;
  try {
    const payload = {
      sites: deduplicatedSites.value.map(item => item.site),
      content,
      source_type: props.sourceType || 'batch',
    };
    if (props.scopeId) payload.scope_id = props.scopeId;
    if (props.taskId) payload.task_id = props.taskId;

    const res = await request.post('/site_note/batch_add/', payload);
    if (res?.code === 200) {
      const count = Number(res.data?.count || deduplicatedSites.value.length);
      message.success(assetText('assets.batchNoteSuccess', { count }));
      emit('submitted', {
        count,
        siteKeys: res.data?.site_keys || [],
        summaries: res.data?.summaries || {},
      });
      emit('update:open', false);
    } else {
      message.error(res?.message || assetText('assets.noteSaveFailed'));
    }
  } catch (err) {
    message.error(err?.response?.data?.message || assetText('assets.noteSaveFailed'));
  } finally {
    submitting.value = false;
  }
};

const handleKeydown = (e) => {
  if ((e.ctrlKey || e.metaKey) && e.key === 'Enter' && canSubmit.value) {
    e.preventDefault();
    handleSubmit();
  }
};

const handleClose = () => {
  if (!submitting.value) {
    emit('update:open', false);
  }
};
</script>

<style scoped>
.batch-note-body {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding-top: 4px;
}

.batch-note-summary {
  font-size: 13px;
  color: var(--arl-text-color);
}

.batch-note-alert {
  margin-bottom: 0;
}

.batch-site-list {
  max-height: 156px;
  overflow-y: auto;
  border: 1px solid var(--arl-border-color);
  border-radius: 6px;
  background: var(--arl-bg-light);
  padding: 6px 10px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.batch-site-item {
  display: flex;
  align-items: baseline;
  gap: 6px;
  font-size: 12px;
  line-height: 1.5;
  color: var(--arl-text-color);
}

.batch-site-index {
  color: var(--arl-text-secondary);
  flex-shrink: 0;
  min-width: 22px;
}

.batch-site-url {
  word-break: break-all;
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
}
</style>
