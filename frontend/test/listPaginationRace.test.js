import fs from 'node:fs';
import vm from 'node:vm';
import test from 'node:test';
import assert from 'node:assert/strict';
import { fileURLToPath } from 'node:url';
import { createTabStateCache } from '../src/utils/useTabStateCache.js';
const base = fileURLToPath(new URL('..', import.meta.url));
const ref = (value) => ({ value }),
  tick = () => new Promise(setImmediate),
  row = (p, total = 40) => ({
    code: 200,
    total,
    items: Array.from({ length: 10 }, (_, i) => ({ page: p, i })),
  });
function harness(name) {
  const src = fs.readFileSync(base + '/src/views/' + name + '.vue', 'utf8');
  const fn = (k) => {
    const i = src.indexOf('const ' + k + ' = ');
    assert(i > 0);
    return src.slice(i, src.indexOf('\n};', i) + 3);
  };
  const i = src.indexOf('watch(activeTab, (newVal, oldVal) =>');
  assert(i > 0);
  const watch = src.slice(i, src.indexOf('\n});', i) + 4);
  const pending = [],
    errors = [],
    tabConfig = { site: { searchFields: [] }, other: { searchFields: [] } },
    activeTab = ref('site');
  const tabCache = createTabStateCache({ tabConfig, getStorageKey: () => null });
  const c = {
    tabConfig,
    tabCache,
    activeTab,
    effectiveTab: activeTab,
    watch: (_, cb) => (c.change = cb),
    isHydrating: ref(false),
    suppressTabWatchTarget: null,
    isScopeSwitching: ref(false),
    syncScopeRouteQuery() {},
    columns: ref([]),
    clearSelection() {},
    sortState: {},
    searchForm: ref({}),
    scope_id: ref('fixture'),
    pagination: { current: 1, pageSize: 10, total: 40 },
    loading: ref(false),
    dataSource: ref(row(1).items),
    asmCounts: {},
    buildAssetFilterParams: () => ({}),
    selectionTracker: { rememberRows() {} },
    getAssetRowKey() {},
    rememberSiteSelectionUrls() {},
    message: { error: (k) => errors.push(k) },
    assetText: (k) => k,
    request: {
      get: (_, opts) =>
        new Promise((resolve, reject) => pending.push({ resolve, reject, page: opts.params.page })),
    },
    lastFetchedPage: 1,
    lastFetchedSize: 10,
    fetchReqSeq: 0,
  };
  vm.runInNewContext(
    [fn('fetchData'), fn('handleTableChange'), watch, 'this.load=fetchData;this.page=handleTableChange'].join(
      '\n',
    ),
    c,
    { timeout: 1000 },
  );
  return Object.assign(c, {
    pending,
    errors,
    switchTo(tab) {
      const prev = activeTab.value;
      activeTab.value = tab;
      c.change(tab, prev);
    },
  });
}
for (const name of ['GroupAssetsDetail', 'AssetSearch']) {
  const check = (title, cb) => test(name + ' ' + title, async () => cb(harness(name)));
  check('normal page', async (c) => {
    c.page(2, 10);
    assert.equal(c.pending[0].page, 2);
    c.pending[0].resolve(row(2));
    await tick();
    assert.equal(c.dataSource.value[0].page, 2);
    assert.equal(c.errors.length, 0);
  });
  check('empty success clears rows', async (c) => {
    const done = c.load();
    c.pending[0].resolve({ code: 200, total: 0, items: [] });
    await done;
    assert.equal(c.dataSource.value.length, 0);
    assert.equal(c.pagination.total, 0);
  });
  check('newest page wins', async (c) => {
    c.page(2, 10);
    c.page(3, 10);
    c.pending[1].resolve(row(3));
    await tick();
    c.pending[0].resolve(row(2));
    await tick();
    assert.equal(c.dataSource.value[0].page, c.pagination.current);
  });
  check('pending newest request keeps spinner', async (c) => {
    c.page(2, 10);
    c.page(3, 10);
    c.pending[0].resolve(row(2));
    await tick();
    assert.equal(c.loading.value, true);
  });
  check('failed page is not silently shown as previous page', async (c) => {
    const first = c.load();
    c.pending.shift().resolve(row(1));
    await first;
    c.page(2, 10);
    c.pending[0].resolve({ code: 500, message: 'fixture' });
    await tick();
    assert.equal(c.errors.length, 1);
    assert.equal(c.dataSource.value.length, 0);
    assert.equal(c.pagination.total, 40);
    assert.equal(c.pagination.failed, true);
    c.page(2, 10);
    assert.equal(c.pending.length, 2);
  });
  check('cached tab after interrupted page change', async (c) => {
    const first = c.load();
    c.pending[0].resolve(row(1));
    await first;
    c.tabCache.updateMemoryCache('other', row(1).items, 40, 10);
    c.page(2, 10);
    c.switchTo('other');
    c.pending[1].resolve(row(2));
    await tick();
    c.switchTo('site');
    assert.equal(c.pending.length, 3);
    assert.equal(c.pending[2].page, 2);
    c.pending[2].resolve(row(2));
    await tick();
    assert.equal(c.dataSource.value[0].page, 2);
  });
  check('cached tab releases spinner after old response', async (c) => {
    c.tabCache.updateMemoryCache('other', row(1).items, 40, 10);
    c.page(2, 10);
    c.switchTo('other');
    c.pending[0].resolve(row(2));
    await tick();
    assert.equal(c.loading.value, false);
  });
  check('interrupted same-page refresh drops stale slice', async (c) => {
    const first = c.load();
    c.pending[0].resolve(row(1));
    await first;
    c.tabCache.updateMemoryCache('other', row(1).items, 40, 10);
    const refresh = c.load();
    c.switchTo('other');
    c.pending[1].resolve(row(1));
    await refresh;
    c.switchTo('site');
    assert.equal(c.pending.length, 3);
    c.pending[2].resolve(row(1, 12));
    await tick();
    assert.equal(c.pagination.total, 12);
  });
  check('stale error cannot erase newer rows', async (c) => {
    c.page(2, 10);
    c.page(3, 10);
    c.pending[1].resolve(row(3));
    await tick();
    c.pending[0].reject(new Error('late failure'));
    await tick();
    assert.equal(c.dataSource.value[0].page, 3);
    assert.equal(c.errors.length, 0);
  });
}
