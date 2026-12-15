import { i18n } from '../i18n/index.js';

const taskText = (key, params) => i18n.global.t(key, params);

// 兼容历史单值、路由参数和缓存中的数组；保留无效值以便明确报错。
export function normalizeHttpStatuses(value) {
  if (value == null || value === '') return [];
  const values = Array.isArray(value) ? value : [value];
  return [...new Set(values.flatMap(item => String(item).split(','))
    .map(item => item.trim()))];
}

// 列表、导出和结果集共用参数转换，避免筛选条件不一致。
export function buildAssetFilterParams(form, searchFields = []) {
  const params = {};
  for (const field of searchFields) {
    const value = form[field.key];
    if (value == null || value === '') continue;
    if (field.type === 'httpStatus') {
      const codes = normalizeHttpStatuses(value);
      if (!codes.length) continue;
      if (codes.length > 500 || codes.some(code => !/^[1-5][0-9]{2}$/.test(code))) {
        throw new Error(taskText('tasks.invalidHttpStatus'));
      }
      params[`${field.key}__in`] = codes.sort().join(',');
    } else if (field.type === 'dateRange' && Array.isArray(value)) {
      if (value.length !== 2 || !value[0] || !value[1]) continue;
      params[`${field.key}__dgt`] = value[0].startOf('day').format('YYYY-MM-DD HH:mm:ss');
      params[`${field.key}__dlt`] = value[1].endOf('day').format('YYYY-MM-DD HH:mm:ss');
    } else {
      const suffix = field.hasOperatorSelect ? {
        '大于': '__gt', '小于': '__lt', '不等于': '__neq',
        '不包含': '__not', '精确匹配': '__eq'
      }[field.operator] || '' : '';
      params[field.key + suffix] = value;
    }
  }
  return params;
}

const OPERATOR_LABEL_KEYS = {
  等于: 'tasks.operatorEquals',
  大于: 'tasks.operatorGreaterThan',
  小于: 'tasks.operatorLessThan',
  不等于: 'tasks.operatorNotEqual',
  不包含: 'tasks.operatorNotContains',
  模糊匹配: 'tasks.operatorContains',
  精确匹配: 'tasks.operatorExactMatch',
};

// 运算符仍使用历史缓存和请求参数所需的原值，仅翻译展示名称。
export function formatAssetFilterOperator(operator) {
  return OPERATOR_LABEL_KEYS[operator] ? taskText(OPERATOR_LABEL_KEYS[operator]) : operator;
}

// 统一将 Ant Design Vue 表头排序态转换为后端 ARLResource 的 order 查询参数。
export function buildAssetSortOrder(sortState) {
  const field = sortState?.field;
  const order = sortState?.order;
  if (!field || (order !== 'ascend' && order !== 'descend')) {
    return '';
  }
  return order === 'descend' ? `-${field}` : `+${field}`;
}

export function extractTableSortState(sorter, fallbackField = 'save_date') {
  const active = Array.isArray(sorter) ? sorter[0] : sorter;
  const order = active?.order === 'ascend' || active?.order === 'descend' ? active.order : null;
  if (!order) {
    return { field: '', order: null };
  }
  const field = active?.columnKey || active?.field || fallbackField;
  return { field: String(field), order };
}

function firstQueryScalar(value) {
  if (Array.isArray(value)) {
    for (const item of value) {
      if (item != null && String(item).trim() !== '') return String(item);
    }
    return '';
  }
  return value == null ? '' : String(value);
}

export const VALID_ASSET_SCOPE_MODES = ['all', 'managed', 'group', 'scope'];
export const MAX_ASSET_SEARCH_SCOPE_IDS = 100;
const OBJECT_ID_24_RE = /^[a-fA-F0-9]{24}$/;

export function isValidAssetObjectId(value) {
  return typeof value === 'string' && OBJECT_ID_24_RE.test(value.trim());
}

export function normalizeAssetScopeIds(raw) {
  if (raw == null || raw === '') return [];
  const rawList = Array.isArray(raw) ? raw : [raw];
  const out = [];
  const seen = new Set();
  for (const entry of rawList) {
    if (entry == null) continue;
    for (const token of String(entry).split(/[\s,]+/)) {
      const trimmed = token.trim();
      if (!trimmed || !OBJECT_ID_24_RE.test(trimmed) || seen.has(trimmed)) continue;
      seen.add(trimmed);
      out.push(trimmed);
      if (out.length >= MAX_ASSET_SEARCH_SCOPE_IDS) return out;
    }
  }
  return out;
}

/**
 * 从路由 query 中解析资产搜索的数据范围上下文（全库 / 全部已纳管 / 按集团 / 指定资产组）。
 */
export function parseAssetSearchScopeFromQuery(query = {}) {
  if (!query || typeof query !== 'object') {
    return { scopeMode: 'all', groupId: '', scopeIds: [], hasScopeParams: false };
  }
  const rawMode = firstQueryScalar(query.scope_mode).trim().toLowerCase();
  const rawGroupId = firstQueryScalar(query.group_id).trim();
  const validGroupId = (rawGroupId === 'unassigned' || OBJECT_ID_24_RE.test(rawGroupId)) ? rawGroupId : '';
  const rawScopeIds = normalizeAssetScopeIds(
    query.scope_id !== undefined && query.scope_id !== '' ? query.scope_id : query.scope_ids
  );

  if (rawMode === 'managed') {
    return { scopeMode: 'managed', groupId: '', scopeIds: [], hasScopeParams: true };
  }
  if (rawMode === 'group' || (!rawMode && validGroupId)) {
    return {
      scopeMode: 'group',
      groupId: validGroupId,
      scopeIds: [],
      hasScopeParams: Boolean(validGroupId || rawMode === 'group'),
    };
  }
  if (rawMode === 'scope' || (!rawMode && rawScopeIds.length > 0)) {
    return {
      scopeMode: 'scope',
      groupId: '',
      scopeIds: rawScopeIds,
      hasScopeParams: Boolean(rawScopeIds.length > 0 || rawMode === 'scope'),
    };
  }
  if (rawMode === 'all') {
    return { scopeMode: 'all', groupId: '', scopeIds: [], hasScopeParams: true };
  }
  return { scopeMode: 'all', groupId: '', scopeIds: [], hasScopeParams: false };
}

/**
 * 将前端四档数据范围翻译为后端 API 请求参数与视图派生标志。
 */
export function buildAssetSearchScopeParams({ scopeMode = 'all', groupId = '', scopeIds = [] } = {}) {
  const mode = VALID_ASSET_SCOPE_MODES.includes(scopeMode) ? scopeMode : 'all';
  if (mode === 'all') {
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
  if (mode === 'managed') {
    return {
      scopeMode: 'managed',
      isScoped: true,
      ready: true,
      isMultiScope: true,
      singleScopeId: '',
      queryParams: {},
      overviewParams: { scope_mode: 'managed' },
    };
  }
  if (mode === 'group') {
    const gid = typeof groupId === 'string' ? groupId.trim() : '';
    const validGid = gid === 'unassigned' || OBJECT_ID_24_RE.test(gid) ? gid : '';
    if (!validGid) {
      return {
        scopeMode: 'group',
        isScoped: true,
        ready: false,
        isMultiScope: true,
        singleScopeId: '',
        queryParams: {},
        overviewParams: {},
      };
    }
    return {
      scopeMode: 'group',
      isScoped: true,
      ready: true,
      isMultiScope: true,
      singleScopeId: '',
      queryParams: { group_id: validGid },
      overviewParams: { scope_mode: 'group', group_id: validGid },
    };
  }
  const normalizedIds = normalizeAssetScopeIds(scopeIds);
  if (!normalizedIds.length) {
    return {
      scopeMode: 'scope',
      isScoped: true,
      ready: false,
      isMultiScope: false,
      singleScopeId: '',
      queryParams: {},
      overviewParams: {},
    };
  }
  if (normalizedIds.length === 1) {
    return {
      scopeMode: 'scope',
      isScoped: true,
      ready: true,
      isMultiScope: false,
      singleScopeId: normalizedIds[0],
      queryParams: { scope_id: normalizedIds[0] },
      overviewParams: { scope_mode: 'scope', scope_id: normalizedIds[0] },
    };
  }
  const joined = normalizedIds.join(',');
  return {
    scopeMode: 'scope',
    isScoped: true,
    ready: true,
    isMultiScope: true,
    singleScopeId: '',
    queryParams: { scope_ids: joined },
    overviewParams: { scope_mode: 'scope', scope_ids: joined },
  };
}

/**
 * 将当前资产搜索范围序列化为最小 URL query（全库模式返回空对象以保持默认路径干净）。
 */
export function buildAssetSearchRouteQuery({ scopeMode = 'all', groupId = '', scopeIds = [] } = {}) {
  const mode = VALID_ASSET_SCOPE_MODES.includes(scopeMode) ? scopeMode : 'all';
  if (mode === 'all') return {};
  if (mode === 'managed') return { scope_mode: 'managed' };
  if (mode === 'group') {
    const gid = typeof groupId === 'string' ? groupId.trim() : '';
    return gid ? { scope_mode: 'group', group_id: gid } : { scope_mode: 'group' };
  }
  const normalizedIds = normalizeAssetScopeIds(scopeIds);
  return normalizedIds.length
    ? { scope_mode: 'scope', scope_id: normalizedIds.join(',') }
    : { scope_mode: 'scope' };
}

/**
 * 解析跳转到「资产搜索」的外部深链 query。
 * - 显式携带合法 tab（含旧别名 npoc_service -> service）、合法站点筛选字段或数据范围参数时返回结构化目标；
 * - 无 query（例如侧边栏直接点击「资产搜索」）或不包含合法参数时返回 null，交由组件保留既有缓存态。
 */
export function parseAssetSearchDeepLink(query, tabConfig = {}) {
  if (!query || typeof query !== 'object') return null;
  const keys = Object.keys(query);
  if (keys.length === 0) return null;

  const scopeInfo = parseAssetSearchScopeFromQuery(query);
  const scopeKeys = new Set(['scope_mode', 'group_id', 'scope_id', 'scope_ids']);

  let rawTab = firstQueryScalar(query.tab).trim();
  if (rawTab === 'npoc_service') {
    rawTab = 'service';
  }

  let targetTab = '';
  if (rawTab && Object.prototype.hasOwnProperty.call(tabConfig, rawTab)) {
    targetTab = rawTab;
  } else if (!rawTab && Object.prototype.hasOwnProperty.call(tabConfig, 'site')) {
    const siteFieldKeys = new Set((tabConfig.site?.searchFields || []).map(f => f?.key).filter(Boolean));
    const hasSiteFilter = keys.some(k => k !== 'tab' && !scopeKeys.has(k) && siteFieldKeys.has(k) && firstQueryScalar(query[k]).trim() !== '');
    if (hasSiteFilter) {
      targetTab = 'site';
    }
  }

  if (!targetTab && !scopeInfo.hasScopeParams) return null;

  const effectiveTabKey = targetTab || (Object.prototype.hasOwnProperty.call(tabConfig, 'site') ? 'site' : '');
  const searchFields = effectiveTabKey ? (tabConfig[effectiveTabKey]?.searchFields || []) : [];
  const fieldMap = new Map(searchFields.filter(f => f && f.key).map(f => [f.key, f]));
  const filters = {};

  for (const key of keys) {
    if (key === 'tab' || scopeKeys.has(key) || !fieldMap.has(key)) continue;
    const field = fieldMap.get(key);
    const rawVal = query[key];
    if (rawVal == null || rawVal === '') continue;

    if (field.type === 'httpStatus') {
      const codes = normalizeHttpStatuses(rawVal);
      if (codes.length > 0) {
        filters[key] = codes;
      }
      continue;
    }

    if (field.type === 'dateRange') {
      continue;
    }

    const scalar = firstQueryScalar(rawVal).trim();
    if (!scalar) continue;

    if (field.type === 'select' && Array.isArray(field.options) && field.options.length > 0) {
      const matched = field.options.find(opt => {
        const optVal = String(opt?.value ?? '');
        return optVal === scalar || optVal.toLowerCase() === scalar.toLowerCase();
      });
      filters[key] = matched ? matched.value : scalar;
    } else {
      filters[key] = scalar;
    }
  }

  const result = {
    tab: targetTab,
    filters,
    hasFilters: Object.keys(filters).length > 0,
  };
  if (scopeInfo.hasScopeParams) {
    result.scope = {
      scopeMode: scopeInfo.scopeMode,
      groupId: scopeInfo.groupId,
      scopeIds: scopeInfo.scopeIds,
    };
  }
  return result;
}
