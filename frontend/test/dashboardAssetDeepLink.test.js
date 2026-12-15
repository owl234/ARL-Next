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
  buildAssetSearchScopeParams,
  buildAssetSearchRouteQuery,
  normalizeAssetScopeIds,
  MAX_ASSET_SEARCH_SCOPE_IDS,
} from '../src/utils/assetFilters.js';
import { createTabStateCache } from '../src/utils/useTabStateCache.js';

const plain = (value) => JSON.parse(JSON.stringify(value));
const assetText = (...args) => i18n.global.t(...args);
const pageText = (...args) => i18n.global.t(...args);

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

function loadAssetSearchHarness({ initialRoute = { path: '/asset-search', fullPath: '/asset-search', query: {} }, sessionState = null } = {}) {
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
  const replacedRoutes = [];
  const apiCalls = [];
  const assetMutationVersion = ref(0);

  const sessionStorage = createMemorySessionStorage(
    sessionState ? { ARL_ASSET_SEARCH_TAB_STATE: JSON.stringify(sessionState) } : {}
  );
  const mockWindow = {
    innerHeight: 900,
    sessionStorage,
    addEventListener() {},
    removeEventListener() {},
  };

  const prevWindow = globalThis.window;
  const prevSessionStorage = globalThis.sessionStorage;
  globalThis.window = mockWindow;
  globalThis.sessionStorage = sessionStorage;

  const router = {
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
    window: mockWindow,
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
    deletedScopeIdSet: reactive(new Set()),
    notifyAssetMutated: () => { assetMutationVersion.value += 1; },
    createSelectionLabelTracker: () => ({
      rememberRows() {},
      syncSelection() {},
      getLabels: () => [],
      clear() {},
    }),
    getAssetRecordDisplayLabel: () => '',
    buildSelectionConfirmContent: () => ({}),
    formatGeo: () => '',
    isApiEndpointRecord: () => false,
    isCustomNucleiResult: () => false,
    isHttpUrl: () => false,
    formatRiskPolicyLabel: () => '',
    message: { success() {}, error() {}, warning() {}, loading() {} },
    Modal: { confirm() {} },
    ExclamationCircleOutlined: {},
    request: {
      async get(url, config = {}) {
        apiCalls.push({ url, params: plain(config.params || {}) });
        if (url === '/asset_overview/count') {
          return { code: 200, counts: { site: 10, vuln: 2, nuclei_result: 5 } };
        }
        return { code: 200, items: [{ _id: `item-${apiCalls.length}` }], total: 1 };
      },
      async post() {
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

  // 剥离 import 语句，在受控 vm 中执行完整 script setup 逻辑
  const strippedCode = scriptContent
    .replace(/^import\s+[\s\S]*?from\s+['"][^'"]+['"];?\s*$/gm, '')
    .replace(/^defineOptions\([\s\S]*?\);?\s*$/gm, '');

  vm.runInContext(
    `${strippedCode}
    globalThis.__exposed = {
      activeTab,
      searchForm,
      pagination,
      sortState,
      isAdvancedFilterOpen,
      tabConfig,
      onSearch,
      resetSearch,
      applyDeepLinkFromRoute,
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
    replacedRoutes,
    assetMutationVersion,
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

test('parseAssetSearchDeepLink 正确解析合法深链并拦截幽灵字段与空查询', () => {
  const tabConfig = {
    site: {
      searchFields: [
        { key: 'site' },
        { key: 'finger' },
        { key: 'status', type: 'httpStatus' },
        { key: 'save_date', type: 'dateRange' },
      ],
    },
    service: { searchFields: [{ key: 'service_name' }] },
    vuln: { searchFields: [{ key: 'vul_name' }] },
    nuclei_result: {
      searchFields: [
        {
          key: 'vuln_severity',
          type: 'select',
          options: [
            { value: 'critical' },
            { value: 'high' },
            { value: 'medium' },
            { value: 'low' },
            { value: 'info' },
          ],
        },
        { key: 'template_id' },
      ],
    },
  };

  assert.equal(parseAssetSearchDeepLink({}, tabConfig), null);
  assert.equal(parseAssetSearchDeepLink({ tab: 'unknown_tab' }, tabConfig), null);

  assert.deepEqual(
    parseAssetSearchDeepLink({ tab: 'nuclei_result', vuln_severity: 'HIGH', ghost_key: 'drop' }, tabConfig),
    { tab: 'nuclei_result', filters: { vuln_severity: 'high' }, hasFilters: true }
  );

  assert.deepEqual(
    parseAssetSearchDeepLink({ tab: 'vuln' }, tabConfig),
    { tab: 'vuln', filters: {}, hasFilters: false }
  );

  assert.deepEqual(
    parseAssetSearchDeepLink({ tab: 'npoc_service', service_name: 'http' }, tabConfig),
    { tab: 'service', filters: { service_name: 'http' }, hasFilters: true }
  );

  assert.deepEqual(
    parseAssetSearchDeepLink({ finger: 'Nginx', status: '200,403' }, tabConfig),
    { tab: 'site', filters: { finger: 'Nginx', status: ['200', '403'] }, hasFilters: true }
  );
});

test('AssetSearch 首次挂载与 KeepAlive 复用时均可正确响应低危/中危/高危/严重、ARL 与指纹深链并隔离旧筛选', async () => {
  const harness = loadAssetSearchHarness({
    initialRoute: { path: '/asset-search', fullPath: '/asset-search', query: {} },
    sessionState: {
      activeTab: 'site',
      tabs: {
        site: { searchForm: { title: 'old-site-filter' }, operators: { finger: '精确匹配' }, page: 3, sort: { field: 'save_date', order: 'descend' } },
        nuclei_result: { searchForm: { target: 'stale.example.com', vuln_severity: 'critical' }, operators: {}, page: 4, sort: { field: 'save_date', order: 'ascend' } },
        vuln: { searchForm: { vul_name: 'stale-poc' }, operators: {}, page: 2, sort: { field: '', order: null } },
      },
    },
  });

  try {
    // 1. 首次从侧边栏进入（无 query）：保留 SessionStorage 的 site 缓存状态
    harness.hooks.onMounted.forEach((fn) => fn());
    harness.hooks.onActivated.forEach((fn) => fn());
    await nextTick();

    assert.equal(harness.exposed.activeTab.value, 'site');
    assert.deepEqual(plain(harness.exposed.searchForm.value), { title: 'old-site-filter' });
    assert.equal(harness.exposed.pagination.current, 3);
    const dataCalls1 = harness.apiCalls.filter((c) => c.url !== '/asset_overview/count');
    assert.equal(dataCalls1.length, 1);
    assert.equal(dataCalls1[0].url, '/site/');

    // 2. 离开资产搜索回到仪表盘（KeepAlive 失活），再点击「高危」
    harness.hooks.onDeactivated.forEach((fn) => fn());
    harness.exposed.isAdvancedFilterOpen.value = false;
    harness.apiCalls.length = 0;

    harness.navigate('/asset-search', { tab: 'nuclei_result', vuln_severity: 'high' });
    harness.hooks.onActivated.forEach((fn) => fn());
    await nextTick();

    assert.equal(harness.exposed.activeTab.value, 'nuclei_result');
    assert.deepEqual(plain(harness.exposed.searchForm.value), { vuln_severity: 'high' });
    assert.equal(harness.exposed.pagination.current, 1);
    assert.equal(harness.exposed.sortState.field, '');
    assert.equal(harness.exposed.isAdvancedFilterOpen.value, true);

    const dataCalls2 = harness.apiCalls.filter((c) => c.url !== '/asset_overview/count');
    assert.equal(dataCalls2.length, 1);
    assert.equal(dataCalls2[0].url, '/nuclei_result/');
    assert.deepEqual(dataCalls2[0].params, { page: 1, size: 10, vuln_severity: 'high' });

    // 3. 再次返回仪表盘，依次点击「低危」「中危」「严重」「ARL」「Web 指纹 TOP 5」「站点卡片」
    for (const sev of ['low', 'medium', 'critical']) {
      harness.hooks.onDeactivated.forEach((fn) => fn());
      harness.apiCalls.length = 0;
      harness.navigate('/asset-search', { tab: 'nuclei_result', vuln_severity: sev });
      harness.hooks.onActivated.forEach((fn) => fn());
      await nextTick();

      assert.equal(harness.exposed.activeTab.value, 'nuclei_result');
      assert.deepEqual(plain(harness.exposed.searchForm.value), { vuln_severity: sev });
      assert.equal(harness.exposed.pagination.current, 1);
      const calls = harness.apiCalls.filter((c) => c.url !== '/asset_overview/count');
      assert.equal(calls.length, 1);
      assert.deepEqual(calls[0].params, { page: 1, size: 10, vuln_severity: sev });
    }

    // 4. 点击 ARL（?tab=vuln）：清空 vuln 页签残留的 vul_name='stale-poc' 与页码 2
    harness.hooks.onDeactivated.forEach((fn) => fn());
    harness.apiCalls.length = 0;
    harness.navigate('/asset-search', { tab: 'vuln' });
    harness.hooks.onActivated.forEach((fn) => fn());
    await nextTick();

    assert.equal(harness.exposed.activeTab.value, 'vuln');
    assert.deepEqual(plain(harness.exposed.searchForm.value), {});
    assert.equal(harness.exposed.pagination.current, 1);
    const arlCalls = harness.apiCalls.filter((c) => c.url !== '/asset_overview/count');
    assert.equal(arlCalls.length, 1);
    assert.equal(arlCalls[0].url, '/vuln/');
    assert.deepEqual(arlCalls[0].params, { page: 1, size: 10 });

    // 5. 点击 Web 指纹 TOP 5（?tab=site&finger=Nginx）：清空 site 的旧 title 并复位 finger 操作符为默认模糊匹配
    harness.hooks.onDeactivated.forEach((fn) => fn());
    harness.apiCalls.length = 0;
    harness.navigate('/asset-search', { tab: 'site', finger: 'Nginx' });
    harness.hooks.onActivated.forEach((fn) => fn());
    await nextTick();

    assert.equal(harness.exposed.activeTab.value, 'site');
    assert.deepEqual(plain(harness.exposed.searchForm.value), { finger: 'Nginx' });
    const fingerField = harness.exposed.tabConfig.site.searchFields.find((f) => f.key === 'finger');
    assert.equal(fingerField.operator, '模糊匹配');
    const fingerCalls = harness.apiCalls.filter((c) => c.url !== '/asset_overview/count');
    assert.equal(fingerCalls.length, 1);
    assert.equal(fingerCalls[0].url, '/site/');
    assert.deepEqual(fingerCalls[0].params, { page: 1, size: 10, finger: 'Nginx' });

    // 6. 手动点击「重置」后清理 URL 残留 query，随后从侧边栏无参返回应保留重置后的干净态
    harness.apiCalls.length = 0;
    harness.exposed.resetSearch();
    await nextTick();
    assert.deepEqual(plain(harness.route.query), {});

    harness.hooks.onDeactivated.forEach((fn) => fn());
    harness.apiCalls.length = 0;
    harness.navigate('/asset-search', {});
    harness.hooks.onActivated.forEach((fn) => fn());
    await nextTick();

    assert.equal(harness.exposed.activeTab.value, 'site');
    assert.deepEqual(plain(harness.exposed.searchForm.value), {});
    assert.equal(harness.apiCalls.filter((c) => c.url !== '/asset_overview/count').length, 0);
  } finally {
    harness.cleanup();
  }
});

test('AssetSearch 处于激活态时响应同路由 query 变更，且离开再重进相同深链仍重新查询', async () => {
  const harness = loadAssetSearchHarness({
    initialRoute: {
      path: '/asset-search',
      fullPath: '/asset-search?tab=nuclei_result&vuln_severity=high',
      query: { tab: 'nuclei_result', vuln_severity: 'high' },
    },
  });

  try {
    harness.hooks.onMounted.forEach((fn) => fn());
    harness.hooks.onActivated.forEach((fn) => fn());
    await nextTick();

    assert.equal(harness.exposed.activeTab.value, 'nuclei_result');
    assert.deepEqual(plain(harness.exposed.searchForm.value), { vuln_severity: 'high' });
    assert.equal(harness.apiCalls.filter((c) => c.url !== '/asset_overview/count').length, 1);

    // 激活态下直接变更路由 query（例如浏览器前进/后退）
    harness.apiCalls.length = 0;
    harness.navigate('/asset-search', { tab: 'nuclei_result', vuln_severity: 'low' });
    await nextTick();

    assert.deepEqual(plain(harness.exposed.searchForm.value), { vuln_severity: 'low' });
    const backCalls = harness.apiCalls.filter((c) => c.url !== '/asset_overview/count');
    assert.equal(backCalls.length, 1);
    assert.deepEqual(backCalls[0].params, { page: 1, size: 10, vuln_severity: 'low' });

    // 离开再重新以相同 query 激活，应重新刷新数据
    harness.hooks.onDeactivated.forEach((fn) => fn());
    harness.apiCalls.length = 0;
    harness.navigate('/asset-search', { tab: 'nuclei_result', vuln_severity: 'low' });
    harness.hooks.onActivated.forEach((fn) => fn());
    await nextTick();

    const revisitCalls = harness.apiCalls.filter((c) => c.url !== '/asset_overview/count');
    assert.equal(revisitCalls.length, 1);
    assert.deepEqual(revisitCalls[0].params, { page: 1, size: 10, vuln_severity: 'low' });
  } finally {
    harness.cleanup();
  }
});

test('Dashboard 漏洞分布环形图支持点击扇区与右侧图例直接跳转且不隐藏扇区，站点卡片显式携带 tab=site', () => {
  const source = fs.readFileSync(new URL('../src/views/Dashboard.vue', import.meta.url), 'utf8');
  const { descriptor } = parse(source);
  const { scriptSetupAst } = compileScript(descriptor, { id: 'Dashboard.vue' });
  const bindings = {};
  for (const node of scriptSetupAst) {
    if (node.type !== 'VariableDeclaration') continue;
    for (const item of node.declarations) {
      if (item.id.type === 'Identifier' && item.init) {
        bindings[item.id.name] = descriptor.scriptSetup.content.slice(item.init.start, item.init.end);
      }
    }
  }

  // 模板校验：站点卡片与 Top 指纹入口显式携带 scope_mode: 'managed' 与 tab: 'site'
  assert.doesNotMatch(descriptor.template.content, /router\.push\(['"]\/asset-search['"]\)/);
  assert.match(descriptor.template.content, /path:\s*'\/asset-search',\s*query:\s*\{\s*scope_mode:\s*'managed',\s*tab:\s*'site'\s*\}/);
  assert.match(descriptor.template.content, /path:\s*'\/asset-search',\s*query:\s*\{\s*scope_mode:\s*'managed',\s*tab:\s*'site',\s*finger:\s*item\.name\s*\}/);

  const handlers = {};
  const pushed = [];
  const actions = [];
  const context = vm.createContext({
    pageText,
    ref,
    vulnChartRef: ref({}),
    stats: ref({
      vuln: { nuclei_critical: 0, nuclei_high: 2, nuclei_medium: 1, nuclei_low: 3, arl_total: 4 },
    }),
    vulnEngineMode: ref('all'),
    isDarkMode: ref(false),
    router: { push: (target) => pushed.push(plain(target)) },
    myVulnChart: {
      setOption() {},
      off(event) { delete handlers[event]; },
      on(event, fn) { handlers[event] = fn; },
      dispatchAction(action) {
        actions.push(plain(action));
        // 模拟 ECharts 恢复选中后同步触发第二次 legendselectchanged（selected[name] === true）
        if (action.type === 'legendSelect' && handlers.legendselectchanged) {
          handlers.legendselectchanged({ name: action.name, selected: { [action.name]: true } });
        }
      },
    },
  });

  vm.runInContext(`globalThis.renderVulnChart = ${bindings.renderVulnChart}`, context);
  context.renderVulnChart();

  assert.equal(typeof handlers.click, 'function');
  assert.equal(typeof handlers.legendselectchanged, 'function');

  // 1. 点击饼图扇区
  const arlLabel = pageText('pages.arlBuiltIn');
  handlers.click({ name: '高危' });
  handlers.click({ name: arlLabel });

  // 2. 点击右侧图例（含计数为 0 的「严重」）
  handlers.legendselectchanged({ name: '严重', selected: { 严重: false } });
  handlers.legendselectchanged({ name: '低危', selected: { 低危: false } });
  handlers.legendselectchanged({ name: arlLabel, selected: { [arlLabel]: false } });

  assert.deepEqual(actions, [
    { type: 'legendSelect', name: '严重' },
    { type: 'legendSelect', name: '低危' },
    { type: 'legendSelect', name: arlLabel },
  ]);

  assert.deepEqual(pushed, [
    { path: '/asset-search', query: { tab: 'nuclei_result', vuln_severity: 'high' } },
    { path: '/asset-search', query: { tab: 'vuln' } },
    { path: '/asset-search', query: { tab: 'nuclei_result', vuln_severity: 'critical' } },
    { path: '/asset-search', query: { tab: 'nuclei_result', vuln_severity: 'low' } },
    { path: '/asset-search', query: { tab: 'vuln' } },
  ]);
});
