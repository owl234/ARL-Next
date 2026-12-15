<template>
  <a-select
    :value="normalizedValue"
    :mode="mode || undefined"
    :size="size"
    :max-tag-count="isMultiple ? maxTagCount : undefined"
    :options="options"
    :loading="state.loading"
    :filter-option="false"
    :placeholder="placeholder || taskText('tasks.selectAnAssetGroupOrSearchByName')"
    show-search
    allow-clear
    @change="onChange"
    @search="onSearch"
    @dropdownVisibleChange="onOpen"
    @popupScroll="onScroll"
  >
    <template #notFoundContent>
      <span class="asset-scope-empty">{{ state.loading ? taskText('tasks.loadingAssetGroups') : taskText('tasks.noAssetGroupsFound') }}</span>
    </template>
  </a-select>
</template>

<script setup>
import { useI18n } from 'vue-i18n';

import { computed, reactive, ref, watch, onUnmounted } from 'vue';
import { message } from 'ant-design-vue';
import request from '../utils/request';
import { createAssetScopeLoader } from '../utils/taskAssetGroups';

const { t: taskText } = useI18n({ useScope: 'global' });

const props = defineProps({
  value: { type: [String, Array], default: undefined },
  mode: { type: String, default: undefined },
  size: { type: String, default: undefined },
  maxTagCount: { type: [Number, String], default: 'responsive' },
  placeholder: { type: String, default: '' },
});
const emit = defineEmits(['update:value', 'change']);

const isMultiple = computed(() => props.mode === 'multiple' || props.mode === 'tags');
const normalizedValue = computed(() => {
  if (isMultiple.value) {
    return Array.isArray(props.value) ? props.value.filter(Boolean) : (props.value ? [props.value] : []);
  }
  return Array.isArray(props.value) ? props.value[0] : (props.value || undefined);
});

const selectedOption = ref(null);
const selectedOptionMap = ref(new Map());
const state = reactive({ search: '', page: 1, options: [], loading: false, hasMore: true });
const loader = createAssetScopeLoader(request, state, error => message.error(taskText('tasks.failedToLoadAssetGroupsReason', { reason: error.message })));

const options = computed(() => {
  if (typeof isMultiple !== 'undefined' && isMultiple.value) {
    const merged = new Map();
    for (const [val, opt] of selectedOptionMap.value.entries()) {
      merged.set(val, opt);
    }
    for (const item of state.options) {
      merged.set(item.value, item);
    }
    return [...merged.values()];
  }
  return selectedOption.value && !state.options.some(item => item.value === selectedOption.value.value)
    ? [selectedOption.value, ...state.options]
    : state.options;
});

let searchTimer;
let resolveSeq = 0;

const onSearch = value => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => loader.load(true, value), 250);
};
const onOpen = open => {
  if (open) {
    clearTimeout(searchTimer);
    loader.load(true, '');
  }
};
const onScroll = event => {
  const element = event.target;
  if (element.scrollTop + element.clientHeight >= element.scrollHeight - 24) loader.load();
};
const onChange = value => {
  if (typeof isMultiple !== 'undefined' && isMultiple.value) {
    const ids = Array.isArray(value) ? [...new Set(value.filter(Boolean))] : [];
    const nextMap = new Map();
    const resolvedOpts = [];
    for (const id of ids) {
      const opt = state.options.find(item => item.value === id)
        || selectedOptionMap.value.get(id)
        || { value: id, label: id };
      nextMap.set(id, opt);
      resolvedOpts.push(opt);
    }
    selectedOptionMap.value = nextMap;
    emit('update:value', ids);
    emit('change', ids, resolvedOpts);
    return;
  }
  selectedOption.value = state.options.find(item => item.value === value) || null;
  emit('update:value', value || undefined);
  emit('change', value || undefined, selectedOption.value);
};

watch(normalizedValue, async values => {
  if (!isMultiple.value) {
    const value = values;
    if (!value) { selectedOption.value = null; return; }
    if (selectedOption.value?.value === value) return;
    const existing = state.options.find(item => item.value === value);
    if (existing) { selectedOption.value = existing; return; }
    try {
      const response = await request.get('/asset_scope/', { params: { _id: value, size: 1 } });
      if (normalizedValue.value !== value) return;
      const item = response.items?.[0];
      selectedOption.value = { value, label: item?.name || value };
    } catch (error) {
      if (normalizedValue.value === value) selectedOption.value = { value, label: value };
    }
    return;
  }

  const idList = Array.isArray(values) ? values : [];
  if (!idList.length) {
    selectedOptionMap.value = new Map();
    return;
  }

  const seq = ++resolveSeq;
  const nextMap = new Map();
  const missing = [];
  for (const id of idList) {
    const existing = state.options.find(item => item.value === id) || selectedOptionMap.value.get(id);
    if (existing) {
      nextMap.set(id, existing);
    } else {
      nextMap.set(id, { value: id, label: id });
      missing.push(id);
    }
  }
  selectedOptionMap.value = nextMap;

  if (!missing.length) return;
  await Promise.all(missing.map(async id => {
    try {
      const response = await request.get('/asset_scope/', { params: { _id: id, size: 1 } });
      if (seq !== resolveSeq) return;
      const item = response.items?.[0];
      if (item?.name) {
        const updated = new Map(selectedOptionMap.value);
        if (updated.has(id)) {
          updated.set(id, { value: id, label: item.name });
          selectedOptionMap.value = updated;
        }
      }
    } catch {
      // 保留 id 占位文案，不阻断选择态
    }
  }));
}, { immediate: true });

onUnmounted(() => { clearTimeout(searchTimer); loader.dispose(); });
</script>

<style scoped>
.asset-scope-empty {
  color: var(--arl-text-secondary);
}
</style>
