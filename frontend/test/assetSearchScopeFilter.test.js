import assert from 'node:assert/strict';
import fs from 'node:fs';
import test, { afterEach } from 'node:test';
import vm from 'node:vm';
import { parse, compileScript } from 'vue/compiler-sfc';
import { computed, nextTick, reactive, ref, watch } from 'vue';
import { i18n } from '../src/i18n/index.js';
import {
  buildAssetFilterParams,
  buildAssetSortOrder,
  extractTableSortState,
  formatAssetFilterOperator,
  parseAssetSearchDeepLink,
  parseAssetSearchScopeFromQuery,
  buildAssetSearchScopeParams,
  buildAssetSearchRouteQuery,
  normalizeAssetScopeIds,
  MAX_ASSET_SEARCH_SCOPE_IDS,
} from '../src/utils/assetFilters.js';
import { createTabStateCache } from '../src/utils/useTabStateCache.js';
import { extractAuditPivot } from '../src/utils/mcpCredentials.js';

const plain = (value) => JSON.parse(JSON.stringify(value));
const assetText = (...args) => i18n.global.t(...args);

const SCOPE_A = '603c65316591e73dd717d101';
const SCOPE_B = '603c65316591e73dd717d102';
const GROUP_1 = '603c65316591e73dd717d201';

afterEach(() => {
  i18n.global.locale.value = 'zh-CN';
});

function createMemorySessionStorage(initial = {}) {
  const store = new Map(Object.entries(initial));
  return {
    getItem: (k) => (store.has(k) ? store.get(k) : null),
    setItem: (k, v) => { store.set(k, String(v)); },
    removeItem: (k) => { store.delete(k); },
  };
}

function loadAssetSearchVm({ initialRoute = { path: '/asset-search', fullPath: '/asset-search', query: {} } } = {}) {
  const source = fs.readFileSync(new URL('../src/views/AssetSearch.vue', import.meta.url), 'utf8');
  const { descriptor } = parse(source);
  const scriptContent = descriptor.scriptSetup.content;

  const hooks = { onMounted: [], onActivated: [], onDeactivated: [], onUnmounted: [] };
  const stops = [];
  const route = reactive({
    path: initialRoute.path ?? '/asset-search',
    fullPath: initialRoute.fullPath ?? '/asset-search',
    query: { ...(initialRoute.query || {}) },
  });
  const pushedRoutes = [];
  const replacedRoutes = [];
  const apiCalls = [];
  const postCalls = [];
  const modalConfigs = [];
  const notices = [];
  const assetMutationVersion = ref(0);
  const deletedScopeIdSet = reactive(new Set());

  const sessionStorage = createMemorySessionStorage();
  const mockWindow = {
    innerHeight: 900,
    sessionStorage,
    URL: { createObjectURL: () => 'blob:mock', revokeObjectURL() {} },
    addEventListener() {},
    removeEventListener() {},
  };

  const prevWindow = globalThis.window;
  const prevSessionStorage = globalThis.sessionStorage;
  globalThis.window = mockWindow;
  globalThis.sessionStorage = sessionStorage;

  const router = {
    push(loc) {
      pushedRoutes.push(plain(loc));
      return Promise.resolve();
    },
    replace(loc) {
      replacedRoutes.push(plain(loc));
      if (loc && typeof loc === 'object') {
        route.path = loc.path || route.path;
        route.query = { ...(loc.query || {}) };
        const qs = new URLSearchParams(route.query).toString();
        route.fullPath = qs ? `${route.path}?${qs}` : route.path;
      }
      return Promise.resolve();
    },
  };

  const context = vm.createContext({
    ref,
    reactive,
    computed,
    nextTick,
    console,
    Blob,
    window: mockWindow,
    document: { createElement: () => ({ click() {} }), body: { appendChild() {}, removeChild() {} } },
    sessionStorage,
    createVNode: () => ({}),
    defineOptions: () => {},
    useI18n: () => ({ t: assetText, locale: i18n.global.locale }),
    useRoute: () => route,
    useRouter: () => router,
    useSticky: () => ({ stickyConfig: {}, actionBarHeight: ref(180) }),
    useGlobalPageSize: (size) => ref(size),
    buildAssetFilterParams,
    buildAssetSortOrder,
    extractTableSortState,
    formatAssetFilterOperator,
    parseAssetSearchDeepLink,
    buildAssetSearchScopeParams,
    buildAssetSearchRouteQuery,
    normalizeAssetScopeIds,
    MAX_ASSET_SEARCH_SCOPE_IDS,
    createTabStateCache,
    assetMutationVersion,
    deletedScopeIdSet,
    notifyAssetMutated: () => { assetMutationVersion.value += 1; },
    createSelectionLabelTracker: () => {
      const map = new Map();
      return {
        rememberRows(rows, getKey, getLabel) {
          for (const r of rows || []) map.set(String(getKey(r)), getLabel(r));
        },
        syncSelection(keys, selRows, allRows, getKey, getLabel) {
          for (const r of [...(allRows || []), ...(selRows || [])]) map.set(String(getKey(r)), getLabel(r));
        },
        getLabels: (keys) => (keys || []).map(k => map.get(String(k)) || String(k)),
        clear() { map.clear(); },
      };
    },
    getAssetRecordDisplayLabel: (_tab, row) => row?.site || row?.domain || row?.name || row?._id || '',
    buildSelectionConfirmContent: (opts) => opts,
    formatGeo: () => '',
    isApiEndpointRecord: () => false,
    isCustomNucleiResult: () => false,
    isHttpUrl: () => false,
    formatRiskPolicyLabel: (item) => item?.name || '',
    message: {
      success(v) { notices.push({ type: 'success', v }); },
      error(v) { notices.push({ type: 'error', v }); },
      warning(v) { notices.push({ type: 'warning', v }); },
      loading(v) { notices.push({ type: 'loading', v }); },
    },
    Modal: { confirm(cfg) { modalConfigs.push(cfg); } },
    ExclamationCircleOutlined: {},
    request: {
      async get(url, config = {}) {
        apiCalls.push({ url, params: plain(config.params || {}) });
        if (url === '/asset_overview/count') {
          return { code: 200, counts: { site: 3, domain: 2, service: 1, stat_finger: 1 } };
        }
        if (url === '/asset_group/') {
          return { code: 200, items: [{ _id: GROUP_1, name: '核心业务集团', scope_count: 2 }] };
        }
        if (url === '/policy/') {
          return { code: 200, items: [{ _id: 'pol-1', name: '默认巡航策略' }] };
        }
        if (url.includes('save_result_set')) {
          return { code: 200, data: { result_set_id: 'rs-1', result_total: 2 } };
        }
        if (url.includes('/export/')) {
          return 'https://a.example.test\n';
        }
        return {
          code: 200,
          items: [
            { _id: '603c65316591e73dd717d901', site: 'https://a.example.test', scope_id: SCOPE_A, scope_name: '生产组 A' },
            { _id: '603c65316591e73dd717d902', site: 'https://b.example.test', scope_id: SCOPE_B, scope_name: '测试组 B' },
          ],
          total: 2,
        };
      },
      async post(url, payload = {}) {
        postCalls.push({ url, payload: plain(payload) });
        if (url.includes('save_result_set')) {
          return { code: 200, data: { result_set_id: 'rs-post', result_total: 1 } };
        }
        return { code: 200 };
      },
    },
    watch: (sourceOrFn, cb, opts) => {
      const stop = watch(sourceOrFn, cb, opts);
      stops.push(stop);
      return stop;
    },
    onMounted: (fn) => hooks.onMounted.push(fn),
    onActivated: (fn) => hooks.onActivated.push(fn),
    onDeactivated: (fn) => hooks.onDeactivated.push(fn),
    onUnmounted: (fn) => hooks.onUnmounted.push(fn),
  });

  const strippedCode = scriptContent
    .replace(/^import\s+[\s\S]*?from\s+['"][^'"]+['"];?\s*$/gm, '')
    .replace(/^defineOptions\([\s\S]*?\);?\s*$/gm, '');

  vm.runInContext(
    `${strippedCode}
    globalThis.__exposed = {
      activeTab,
      searchForm,
      pagination,
      scopeMode,
      selectedGroupId,
      selectedScopeIds,
      scopeResolution,
      isScopedMode,
      isMultiScope,
      isMultiScopeStatFinger,
      activeSearchFields,
      tableColumns,
      fingerModalColumns,
      dataSource,
      selectedRowKeys,
      riskForm,
      chainDrawerOpen,
      chainDrawerScopeId,
      chainDrawerTarget,
      handleScopeModeChange,
      handleOrgGroupChange,
      handleScopeIdsChange,
      resetToAllScope,
      onSelectChange,
      handleBatchDelete,
      handleExport,
      openRiskModal,
      submitRiskTask,
      openFingerModal,
      openChainDrawer,
      goToAssetGroupDetail,
      getHttpStatusColor,
      getNucleiSeverityMeta,
    };`,
    context
  );

  const navigate = (path, query = {}) => {
    const qs = new URLSearchParams(query).toString();
    route.path = path;
    route.query = { ...query };
    route.fullPath = qs ? `${path}?${qs}` : path;
  };

  return {
    exposed: context.__exposed,
    route,
    hooks,
    apiCalls,
    postCalls,
    pushedRoutes,
    replacedRoutes,
    modalConfigs,
    notices,
    deletedScopeIdSet,
    navigate,
    cleanup() {
      stops.forEach((s) => s());
      if (prevWindow === undefined) delete globalThis.window;
      else globalThis.window = prevWindow;
      if (prevSessionStorage === undefined) delete globalThis.sessionStorage;
      else globalThis.sessionStorage = prevSessionStorage;
    },
  };
}

test('范围参数解析、规范化与深链构造覆盖四档语义与非法输入防护', () => {
  assert.deepEqual(normalizeAssetScopeIds(`${SCOPE_A}, invalid, ${SCOPE_B}, ${SCOPE_A}`), [SCOPE_A, SCOPE_B]);
  assert.deepEqual(parseAssetSearchScopeFromQuery({}), { scopeMode: 'all', groupId: '', scopeIds: [], hasScopeParams: false });
  assert.deepEqual(parseAssetSearchScopeFromQuery({ scope_mode: 'managed' }), { scopeMode: 'managed', groupId: '', scopeIds: [], hasScopeParams: true });
  assert.deepEqual(parseAssetSearchScopeFromQuery({ group_id: 'unassigned' }), { scopeMode: 'group', groupId: 'unassigned', scopeIds: [], hasScopeParams: true });
  assert.deepEqual(parseAssetSearchScopeFromQuery({ scope_id: `${SCOPE_A},${SCOPE_B}` }), { scopeMode: 'scope', groupId: '', scopeIds: [SCOPE_A, SCOPE_B], hasScopeParams: true });

  assert.deepEqual(buildAssetSearchScopeParams({ scopeMode: 'managed' }).overviewParams, { scope_mode: 'managed' });
  assert.equal(buildAssetSearchScopeParams({ scopeMode: 'group', groupId: '' }).ready, false);
  assert.deepEqual(buildAssetSearchScopeParams({ scopeMode: 'group', groupId: GROUP_1 }).queryParams, { group_id: GROUP_1 });
  assert.deepEqual(buildAssetSearchScopeParams({ scopeMode: 'scope', scopeIds: [SCOPE_A] }), {
    scopeMode: 'scope', isScoped: true, ready: true, isMultiScope: false, singleScopeId: SCOPE_A,
    queryParams: { scope_id: SCOPE_A }, overviewParams: { scope_mode: 'scope', scope_id: SCOPE_A },
  });
  assert.deepEqual(buildAssetSearchScopeParams({ scopeMode: 'scope', scopeIds: [SCOPE_A, SCOPE_B] }).queryParams, {
    scope_ids: `${SCOPE_A},${SCOPE_B}`,
  });

  assert.deepEqual(buildAssetSearchRouteQuery({ scopeMode: 'all' }), {});
  assert.deepEqual(buildAssetSearchRouteQuery({ scopeMode: 'managed' }), { scope_mode: 'managed' });
  assert.deepEqual(buildAssetSearchRouteQuery({ scopeMode: 'group', groupId: GROUP_1 }), { scope_mode: 'group', group_id: GROUP_1 });
  assert.deepEqual(buildAssetSearchRouteQuery({ scopeMode: 'scope', scopeIds: [SCOPE_A, SCOPE_B] }), { scope_mode: 'scope', scope_id: `${SCOPE_A},${SCOPE_B}` });

  const deep = parseAssetSearchDeepLink({ scope_mode: 'managed', tab: 'site', finger: 'Nginx' }, { site: { searchFields: [{ key: 'finger' }] } });
  assert.deepEqual(deep, {
    tab: 'site',
    filters: { finger: 'Nginx' },
    hasFilters: true,
    scope: { scopeMode: 'managed', groupId: '', scopeIds: [] },
  });
});

test('AssetSearch 四档范围切换保留筛选条件、同步 URL、隔离删除与联动画像/导出/巡航', async () => {
  const h = loadAssetSearchVm({
    initialRoute: { path: '/asset-search', fullPath: '/asset-search?scope_mode=managed&tab=site&finger=Nginx', query: { scope_mode: 'managed', tab: 'site', finger: 'Nginx' } },
  });
  try {
    h.hooks.onMounted.forEach(fn => fn());
    h.hooks.onActivated.forEach(fn => fn());
    await nextTick();
    await new Promise(r => setImmediate(r));

    // 1. 仪表盘「全部已纳管」深链进入：走 /asset_site/ 与 /asset_overview/count?scope_mode=managed，显示所属资产组列与 update_date 筛选
    assert.equal(h.exposed.scopeMode.value, 'managed');
    assert.equal(h.exposed.isScopedMode.value, true);
    assert.equal(h.exposed.isMultiScope.value, true);
    assert.equal(h.exposed.activeSearchFields.value.some(f => f.key === 'update_date'), true);
    assert.equal(h.exposed.tableColumns.value.some(c => c.key === 'scope_name'), true);
    assert.equal(h.exposed.tableColumns.value.find(c => c.key === 'save_date').title, '发现 / 更新时间');
    assert.ok(h.apiCalls.some(c => c.url === '/asset_site/' && c.params.finger === 'Nginx'));
    assert.ok(h.apiCalls.some(c => c.url === '/asset_overview/count' && c.params.scope_mode === 'managed'));

    // 2. 切换至「按集团」（未选具体集团时阻断列表/计数请求）且保留已填 finger='Nginx'
    h.apiCalls.length = 0;
    h.exposed.handleScopeModeChange('group');
    await nextTick();
    assert.equal(h.exposed.searchForm.value.finger, 'Nginx');
    assert.equal(h.exposed.scopeResolution.value.ready, false);
    assert.equal(h.apiCalls.filter(c => c.url !== '/asset_group/').length, 0);

    // 3. 选中具体集团：URL 同步，查询 /asset_site/?group_id=...，确认清单附带所属资产组，删除不传 source_type='global'
    h.apiCalls.length = 0;
    h.exposed.handleOrgGroupChange(GROUP_1);
    await nextTick();
    await new Promise(r => setImmediate(r));
    assert.deepEqual(plain(h.route.query), { scope_mode: 'group', group_id: GROUP_1 });
    assert.ok(h.apiCalls.some(c => c.url === '/asset_site/' && c.params.group_id === GROUP_1 && c.params.finger === 'Nginx'));
    assert.ok(h.apiCalls.some(c => c.url === '/asset_overview/count' && c.params.scope_mode === 'group' && c.params.group_id === GROUP_1));

    // 多组模式下批量删除走 /asset_site/delete/ 且不含 source_type='global'
    h.exposed.onSelectChange(['603c65316591e73dd717d901', '603c65316591e73dd717d902'], h.exposed.dataSource.value);
    h.exposed.handleBatchDelete();
    assert.equal(h.modalConfigs.length, 1);
    assert.equal(h.modalConfigs[0].content.alertType, 'warning');
    assert.ok(h.modalConfigs[0].content.items[0].includes('生产组 A'));
    await h.modalConfigs[0].onOk();
    assert.equal(h.postCalls[0].url, '/asset_site/delete/');
    assert.equal('source_type' in h.postCalls[0].payload, false);
    assert.equal('scope_id' in h.postCalls[0].payload, false);

    // 4. 切换至「指定资产组」单选：隐藏冗余所属资产组列，风险巡航透传 related_scope_id，指纹弹窗走 /asset_site/
    h.apiCalls.length = 0;
    h.postCalls.length = 0;
    h.exposed.handleScopeModeChange('scope');
    h.exposed.handleScopeIdsChange([SCOPE_A]);
    await nextTick();
    await new Promise(r => setImmediate(r));
    assert.equal(h.exposed.isMultiScope.value, false);
    assert.equal(h.exposed.tableColumns.value.some(c => c.key === 'scope_name'), false);
    assert.deepEqual(plain(h.route.query), { scope_mode: 'scope', scope_id: SCOPE_A });

    await h.exposed.openFingerModal('Nginx');
    assert.ok(h.apiCalls.some(c => c.url === '/asset_site/' && c.params.scope_id === SCOPE_A && c.params.finger === 'Nginx'));

    await h.exposed.handleExport();
    assert.ok(h.apiCalls.some(c => c.url === '/asset_site/export/' && c.params.scope_id === SCOPE_A));

    await h.exposed.openRiskModal();
    h.exposed.riskForm.policy_id = 'pol-1';
    h.exposed.riskForm.name = '单组巡航';
    await h.exposed.submitRiskTask();
    const policyCall = h.postCalls.find(c => c.url === '/task/policy/');
    assert.equal(policyCall.payload.related_scope_id, SCOPE_A);

    // 画像抽屉按行 scope_id 打开
    h.exposed.openChainDrawer('a.example.test', SCOPE_A);
    assert.equal(h.exposed.chainDrawerOpen.value, true);
    assert.equal(h.exposed.chainDrawerScopeId.value, SCOPE_A);

    // 5. 多选资产组 + stat_finger 禁用批量删除
    h.exposed.handleScopeIdsChange([SCOPE_A, SCOPE_B]);
    h.exposed.activeTab.value = 'stat_finger';
    await nextTick();
    assert.equal(h.exposed.isMultiScopeStatFinger.value, true);
    assert.equal(h.exposed.tableColumns.value.some(c => c.key === 'scope_name'), false);

    // 6. HTTP 状态码与 Nuclei 严重级别 Fluent 2 语义标签映射校验
    assert.equal(h.exposed.getHttpStatusColor(200), 'green');
    assert.equal(h.exposed.getHttpStatusColor('302'), 'blue');
    assert.equal(h.exposed.getHttpStatusColor(403), 'orange');
    assert.equal(h.exposed.getHttpStatusColor(502), 'red');
    assert.equal(h.exposed.getHttpStatusColor(''), 'default');

    assert.deepEqual(plain(h.exposed.getNucleiSeverityMeta('critical')), { color: 'red', cls: 'asset-severity-critical', label: '严重' });
    assert.deepEqual(plain(h.exposed.getNucleiSeverityMeta('HIGH')), { color: '', cls: 'asset-severity-high', label: '高危' });
    assert.deepEqual(plain(h.exposed.getNucleiSeverityMeta('medium')), { color: 'gold', cls: '', label: '中危' });
    assert.deepEqual(plain(h.exposed.getNucleiSeverityMeta('low')), { color: 'blue', cls: '', label: '低危' });
    assert.deepEqual(plain(h.exposed.getNucleiSeverityMeta('info')), { color: 'default', cls: '', label: '信息' });

    // 7. KeepAlive 激活时自动剔除已删除资产组；从侧边栏无参返回复位回全库
    h.hooks.onDeactivated.forEach(fn => fn());
    h.deletedScopeIdSet.add(SCOPE_B);
    h.hooks.onActivated.forEach(fn => fn());
    await nextTick();
    assert.deepEqual(plain(h.exposed.selectedScopeIds.value), [SCOPE_A]);

    h.hooks.onDeactivated.forEach(fn => fn());
    h.navigate('/asset-search', {});
    h.hooks.onActivated.forEach(fn => fn());
    await nextTick();
    assert.equal(h.exposed.scopeMode.value, 'all');
  } finally {
    h.cleanup();
  }
});

test('AssetScope 集团快捷入口、GroupAssetsDetail Nuclei 严重级别筛选与 MCP 审计跨组链接均已对齐', () => {
  const scopeSrc = fs.readFileSync(new URL('../src/views/AssetScope.vue', import.meta.url), 'utf8');
  assert.match(scopeSrc, /goToGroupAssetSearch/);
  assert.match(scopeSrc, /scope_mode:\s*'group'/);

  const detailSrc = fs.readFileSync(new URL('../src/views/GroupAssetsDetail.vue', import.meta.url), 'utf8');
  const { descriptor } = parse(detailSrc);
  const { scriptSetupAst } = compileScript(descriptor, { id: 'GroupAssetsDetail.vue' });
  let tabConfigSrc = '';
  for (const node of scriptSetupAst) {
    if (node.type === 'VariableDeclaration') {
      for (const decl of node.declarations) {
        if (decl.id.name === 'tabConfig') tabConfigSrc = descriptor.scriptSetup.content.slice(decl.init.start, decl.init.end);
      }
    }
  }
  const ctx = vm.createContext({ reactive: v => v, assetText });
  vm.runInContext(`globalThis.tabConfig = ${tabConfigSrc}`, ctx);
  assert.ok(ctx.tabConfig.nuclei_result.searchFields.some(f => f.key === 'vuln_severity' && f.type === 'select'));

  const groupLink = extractAuditPivot({
    tool_name: 'search_assets',
    params_summary: JSON.stringify({ asset_type: 'vuln', group_id: GROUP_1 }),
  });
  assert.deepEqual(groupLink.assetRoute, {
    path: '/asset-search',
    query: { scope_mode: 'group', group_id: GROUP_1, tab: 'vuln' },
  });

  const multiScopeLink = extractAuditPivot({
    tool_name: 'get_attack_surface_summary',
    params_summary: JSON.stringify({ scope_ids: `${SCOPE_A},${SCOPE_B}` }),
  });
  assert.deepEqual(multiScopeLink.assetRoute, {
    path: '/asset-search',
    query: { scope_mode: 'scope', scope_id: `${SCOPE_A},${SCOPE_B}` },
  });
});
