<template>
  <div class="site-note-cell" @click.stop="emit('open', record)">
    <template v-if="noteCount > 0">
      <a-tooltip placement="topLeft" :overlayStyle="{ maxWidth: '380px' }">
        <template #title>
          <div class="site-note-tooltip-body">{{ latestNote }}</div>
        </template>
        <div class="site-note-preview-box" role="button" tabindex="0" @keydown.enter.prevent="emit('open', record)">
          <div class="site-note-meta-row">
            <span class="site-note-count-pill">
              <file-text-outlined class="site-note-icon" />
              <span>{{ assetText('assets.noteCountBadge', { count: noteCount }) }}</span>
            </span>
            <span v-if="shortTime" class="site-note-time">{{ shortTime }}</span>
          </div>
          <div class="site-note-snippet">{{ latestNote }}</div>
        </div>
      </a-tooltip>
    </template>
    <button
      v-else
      type="button"
      class="site-note-add-trigger"
      @click.stop="emit('open', record)"
    >
      <edit-outlined class="site-note-add-icon" />
      <span>{{ assetText('assets.addSiteNote') }}</span>
    </button>
  </div>
</template>

<script setup>
import { computed } from 'vue';
import { useI18n } from 'vue-i18n';
import { EditOutlined, FileTextOutlined } from '@ant-design/icons-vue';
import { formatNoteShortTime } from '../utils/siteNotes';

const { t: assetText } = useI18n({ useScope: 'global' });

const props = defineProps({
  record: {
    type: Object,
    required: true,
  },
});

const emit = defineEmits(['open']);

const noteCount = computed(() => Number(props.record?.note_count || 0));
const latestNote = computed(() => String(props.record?.latest_note || '').trim());
const shortTime = computed(() => formatNoteShortTime(props.record?.latest_note_at));
</script>

<style scoped>
.site-note-cell {
  width: 100%;
  max-width: 210px;
}

.site-note-preview-box {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 5px 8px;
  border-radius: 6px;
  border: 1px solid var(--arl-border-color);
  background: var(--arl-bg-light);
  cursor: pointer;
  transition: border-color 0.2s ease, background-color 0.2s ease;
  max-height: 68px;
  overflow: hidden;
}

.site-note-preview-box:hover {
  border-color: var(--arl-theme-color);
  background: color-mix(in srgb, var(--arl-theme-color) 6%, var(--arl-bg-card));
}

.site-note-meta-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  line-height: 1;
}

.site-note-count-pill {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 11px;
  font-weight: 600;
  color: var(--arl-theme-text, var(--arl-theme-color));
}

.site-note-icon {
  font-size: 11px;
}

.site-note-time {
  font-size: 11px;
  color: var(--arl-text-secondary);
  white-space: nowrap;
}

.site-note-snippet {
  font-size: 12px;
  line-height: 1.4;
  color: var(--arl-text-color);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  word-break: break-word;
}

.site-note-add-trigger {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 3px 8px;
  font-size: 12px;
  line-height: 1.4;
  color: var(--arl-text-secondary);
  background: transparent;
  border: 1px dashed var(--arl-border-color);
  border-radius: 4px;
  cursor: pointer;
  transition: color 0.2s ease, border-color 0.2s ease, background-color 0.2s ease;
}

.site-note-add-trigger:hover {
  color: var(--arl-theme-text, var(--arl-theme-color));
  border-color: var(--arl-theme-color);
  background: color-mix(in srgb, var(--arl-theme-color) 6%, transparent);
}

.site-note-add-icon {
  font-size: 11px;
}

.site-note-tooltip-body {
  white-space: pre-wrap;
  word-break: break-word;
  max-height: 240px;
  overflow-y: auto;
}
</style>
