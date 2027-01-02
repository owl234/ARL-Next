import assert from 'node:assert/strict';
import test from 'node:test';
import fs from 'node:fs';
import vm from 'node:vm';
import { parse, compileScript } from 'vue/compiler-sfc';
import { applyTaskStatistics, createTaskListClient } from '../src/utils/taskStatistics.js';
import { buildTaskQueryParams } from '../src/utils/taskFilters.js';

const ref = (value) => ({ value });
const noop = () => {};
const tick = () => new Promise(setImmediate);
const cache = new Map();
function setup(file, vars, names) {
  if (!cache.has(file)) {
    const raw = fs.readFileSync(new URL(`../src/${file}.vue`, import.meta.url), 'utf8');
    const { descriptor } = parse(raw);
    const { scriptSetupAst } = compileScript(descriptor, { id: file });
    const map = new Map();
    for (const stmt of scriptSetupAst)
      if (stmt.type === 'VariableDeclaration')
        for (const { id, init } of stmt.declarations)
          if (init) map.set(id.name, descriptor.scriptSetup.content.slice(init.start, init.end));
    cache.set(file, map);
  }
  const notices = [];
  const c = vm.createContext({
    ref,
    console: { error: noop },
    notices,
    pageText: (k) => k,
    taskText: (k) => k,
    assetText: (k) => k,
    message: {
      error: (k) => notices.push(k),
      success: (k) => notices.push(k),
      warning: (k) => notices.push(k),
    },
    ...vars,
  });
  for (const name of names) {
    const init = cache.get(file).get(name);
    assert.ok(init, name);
    c[name] = vm.runInContext(`(${init})`, c);
  }
  return c;
}
for (const tab of ['task', 'enterprise'])
  for (const mode of ['timeout', 'business', 'ok']) {
    test(`${tab}: refresh ${mode}`, async () => {
      const rows = ref([{ _id: 'old' }]);
      const page = { current: 2, pageSize: 10 };
      const c = setup(
        'views/TaskList',
        {
          activeMainTab: ref(tab),
          isRefreshing: ref(false),
          lastRefreshTime: ref(null),
          taskRequestVersion: 0,
          enterpriseRequestVersion: 0,
          taskList: rows,
          enterpriseTaskList: rows,
          enterpriseTaskCache: new Map(),
          enterpriseMetricCounts: {},
          taskMetricCounts: {},
          reconSearchForm: {},
          searchForm: {},
          buildTaskQueryParams,
          applyTaskStatistics,
          loading: ref(false),
          enterpriseLoading: ref(false),
          pagination: page,
          enterprisePagination: page,
          rememberTaskRecords: noop,
          taskSelectionTracker: { rememberRows: noop },
          getTaskRowKey: noop,
          getTaskRowLabel: noop,
          taskListClient: createTaskListClient({
            get: async () => {
              if (mode === 'timeout') throw Error('timeout');
              return { code: mode === 'ok' ? 200 : 500, items: [{ _id: 'new' }], total: 15 };
            },
          }),
        },
        ['fetchTasks', 'fetchEnterpriseTasks', 'handleManualRefresh'],
      );
      await c.handleManualRefresh();
      assert.deepEqual(c.notices, [mode === 'ok' ? 'tasks.taskListRefreshed' : 'tasks.refreshFailed']);
      assert.equal(Boolean(c.lastRefreshTime.value), mode === 'ok');
      assert.equal(c.isRefreshing.value, false);
      if (mode !== 'ok') {
        page.current = 3;
        await (tab === 'task' ? c.fetchTasks : c.fetchEnterpriseTasks)(3, 10, false, false);
        assert.equal(rows.value.length, 0);
      } else assert.equal(rows.value[0]._id, 'new');
    });
  }
for (const failed of [0, 1, 5])
  test(`Dashboard: ${failed} failed requests`, async () => {
    let calls = 0;
    const c = setup(
      'views/Dashboard',
      {
        request: { get: async () => ({ code: ++calls <= failed ? 500 : 200, data: {} }) },
        stats: ref({}),
        logs: ref([]),
        sysInfo: ref({}),
        widgetsData: ref({}),
        renderVulnChart: noop,
        renderTrendChart: noop,
        nextTick: noop,
        lastUpdatedTime: ref('before'),
        isManualRefreshing: ref(false),
      },
      [
        'fetchStats',
        'fetchSysInfo',
        'fetchLogs',
        'fetchWidgetsData',
        'fetchTrendAndRender',
        'stampUpdatedTime',
        'fetchAllData',
        'handleManualRefresh',
      ],
    );
    await c.handleManualRefresh();
    assert.equal(calls, 5);
    assert.equal(c.lastUpdatedTime.value === 'before', failed > 0);
    assert.equal(c.notices.length, failed ? 1 : 0);
  });
test('AssetScope: newest page wins over a slow prior page', async () => {
  const calls = [];
  const c = setup(
    'views/AssetScope',
    {
      request: { get: (_, o) => new Promise((resolve) => calls.push({ resolve, page: o.params.page })) },
      loading: ref(false),
      activeGroupId: ref('all'),
      pagination: { current: 1, pageSize: 10 },
      searchForm: ref({}),
      dataSource: ref([]),
      scopeSelectionTracker: { rememberRows: noop },
      checkAndSchedulePoll: noop,
    },
    ['isFetching', 'currentFetchContextId', 'processScopeItems', 'fetchData', 'handleTableChange'],
  );
  c.handleTableChange(2, 10);
  c.handleTableChange(3, 10);
  assert.deepEqual(
    calls.map((x) => x.page),
    [2, 3],
  );
  for (const item of calls.reverse()) {
    item.resolve({ code: 200, items: [{ page: item.page }], total: 517 });
    await tick();
  }
  assert.equal(c.dataSource.value[0].page, 3);
  assert.equal(c.loading.value, false);
});
const backup = 'components/settings/BackupRestorePanel';
test('restore: zero displayed jobs is not consent to force', async () => {
  let payload;
  const c = setup(
    backup,
    {
      canForceRestore: ref(false), restoreSubmitting: ref(false), forceRequiredFor: ref(''),
      selectedRestoreBackup: ref({ filename: 'fixture' }),
      restoreForceCheck: ref(false),
      backupRunningTasks: ref(0),
      restoreModalVisible: ref(true),
      request: {
        post: async (_, data) => {
          payload = data;
          return { code: 409, data: { require_force: true, running_tasks: 2 } };
        },
      },
    },
    ['handleExecuteRestore'],
  );
  await c.handleExecuteRestore();
  assert.equal(payload.force, false);
  assert.equal(c.backupRunningTasks.value, 2);
  assert.equal(c.restoreModalVisible.value, true);
});
for (const verified of [false, true, undefined])
  test(`restore: verified=${verified}`, async () => {
    const timers = [];
    const c = setup(
      backup,
      {
        setInterval: (cb) => timers.push(cb),
        clearInterval: noop,
        restoreRequiresReload: ref(false),
        scrollBackupTerminal: noop,
        fetchBackupList: noop,
        request: {
          get: async () => ({
            code: 200,
            data: { action: 'restore', status: 'success', result: { verified } },
          }),
        },
      },
      [
        'progressAction',
        'progressStage',
        'progressPercent',
        'progressElapsed',
        'progressLogs',
        'progressFinished',
        'progressHasError',
        'progressArchiveName',
        'backupProgressModalVisible',
        'progressPollTimer',
        'progressElapsedTimer',
        'stopProgressTracking',
        'startProgressTracking',
      ],
    );
    c.startProgressTracking('restore', 'fixture');
    await timers[1]();
    assert.equal(c.progressFinished.value, true);
    assert.equal(
      c.progressStage.value,
      verified ? 'pages.backupRestoreCompleted' : 'pages.restoreNotVerified',
    );
  });
for (const [group, fn, key] of [
  ['security', 'SecurityPolicy', 'blackIpsText'],
  ['performance', 'PerformanceConfig', 'celery_light_concurrency'],
])
  test(`${group}: failed initial load must not write fallback values`, async () => {
    let writes = 0;
    const c = setup(
      'views/SystemSettings',
      {
        configLoaded: { security: false, performance: false },
        isConfigInitialized: ref(false),
        request: {
          get: async () => ({ code: 500 }),
          post: async () => {
            writes++;
            return { code: 200 };
          },
        },
      },
      [
        'cloneDeep',
        'mergePerformanceTargets',
        group + 'Loading',
        group + 'SaveLoading',
        group + 'Baseline',
        group + 'Form',
        'fetch' + fn,
        'save' + fn,
      ],
    );
    await c['fetch' + fn]();
    c.isConfigInitialized.value = true;
    c[group + 'Form'].value[key] = group === 'security' ? '192.0.2.1' : 2;
    await c['save' + fn]();
    assert.equal(writes, 0);
  });

test('general settings: rejected read prevents saving incomplete values', async () => {
  let writes = 0;
  const c = setup(
    'views/SystemSettings',
    {
      configLoaded: { general: false },
      generalForm: ref({}),
      generalBaseline: ref({}),
      generalLoading: ref(false),
      isConfigInitialized: ref(false),
      pendingByGroup: ref({ message_push: { email: {} } }),
      console: { error: noop },
      request: {
        get: async () => ({ code: 200, data: {} }),
        post: async () => {
          writes++;
          return { code: 200 };
        },
      },
    },
    ['cloneDeep', 'captureBaseline', 'fetchGeneralConfig', 'saveGeneralGroup'],
  );
  await c.fetchGeneralConfig();
  assert.equal(await c.saveGeneralGroup('message_push', ref(false)), false);
  assert.equal(writes, 0);
});

test('restore: ignore a late result from a previous poll session', async () => {
  const timers = [];
  let reply;
  const c = setup(
    backup,
    {
      setInterval: (cb) => timers.push(cb),
      clearInterval: noop,
      restoreRequiresReload: ref(false),
      scrollBackupTerminal: noop,
      fetchBackupList: noop,
      request: { get: () => new Promise((resolve) => (reply = resolve)) },
    },
    [
      'progressAction',
      'progressStage',
      'progressPercent',
      'progressElapsed',
      'progressLogs',
      'progressFinished',
      'progressHasError',
      'progressArchiveName',
      'backupProgressModalVisible',
      'progressPollTimer',
      'progressElapsedTimer',
      'stopProgressTracking',
      'startProgressTracking',
    ],
  );
  c.startProgressTracking('restore', 'first');
  const wait = timers[1]();
  c.startProgressTracking('restore', 'second');
  reply({
    code: 200,
    data: { status: 'success', action: 'restore', archive_name: 'first', result: { verified: true } },
  });
  await wait;
  assert.equal(c.progressFinished.value, false);
  assert.equal(c.progressArchiveName.value, 'second');
});

for (const kind of ['unverified', 'force', 'different-id', 'unavailable']) {
  test(`restore: ${kind} terminates tracking without reporting verified success`, async () => {
    const timers = [];
    const c = setup(backup, {
      setInterval: cb => timers.push(cb), clearInterval: noop,
      scrollBackupTerminal: noop, fetchBackupList: noop,
      restoreRequiresReload: ref(false), forceRequiredFor: ref(''), restoreForceCheck: ref(false),
      request: { get: async () => {
        if (kind === 'unavailable') throw new Error('offline');
        return { code: 200, data: {
          operation_id: kind === 'different-id' ? 'other' : 'original',
          action: 'restore', archive_name: 'fixture', require_force: kind === 'force',
          status: kind === 'force' ? 'error' : 'success', result: { verified: kind !== 'unverified' },
        } };
      } },
    }, ['progressAction', 'progressStage', 'progressPercent', 'progressElapsed', 'progressLogs',
      'progressFinished', 'progressHasError', 'progressArchiveName', 'backupProgressModalVisible',
      'progressPollTimer', 'progressElapsedTimer', 'stopProgressTracking', 'startProgressTracking']);
    c.startProgressTracking('restore', 'fixture', false, 'original');
    for (let i = 0; i < 3; i++) await timers[1]();
    assert.equal(c.progressFinished.value, true);
    assert.equal(c.progressPollTimer, null);
    assert.equal(c.progressElapsedTimer, null);
    assert.equal(c.progressHasError.value, true);
    assert.equal(c.forceRequiredFor.value, kind === 'force' ? 'fixture' : '');
    assert.equal(c.restoreRequiresReload.value, kind !== 'force');
  });
}

test('AssetScope: 每页条数变化和翻页共用一个 change 事件', () => {
  const raw = fs.readFileSync(new URL('../src/views/AssetScope.vue', import.meta.url), 'utf8');
  const template = parse(raw).descriptor.template.content;
  const paginator = template.match(/<a-pagination\b[^>]*@change="handleTableChange"[^>]*\/>/);
  assert.ok(paginator);
  assert.doesNotMatch(paginator[0], /@show-size-change|@showSizeChange/);
});

test('队列冲突只允许在同一归档重新确认，不能隐式授权或串到其他归档', async () => {
  const calls = [];
  const c = setup(backup, {
    computed: get => ({ get value() { return get(); } }),
    request: { post: async (_, payload) => { calls.push(payload.force); return { code: 200, data: { operation_id: 'new' } }; } },
    startProgressTracking: (action, name, resume, id) => {
      assert.equal(name, c.selectedRestoreBackup.value.filename);
      assert.equal(id, 'new');
    },
  }, ['backupRunningTasks', 'restoreSubmitting', 'restoreForceCheck', 'restoreModalVisible', 'restoreConfirmInput',
    'selectedRestoreBackup', 'forceRequiredFor', 'canForceRestore', 'openRestoreModal', 'handleExecuteRestore']);
  c.forceRequiredFor.value = 'a';
  c.openRestoreModal({ filename: 'a' });
  assert.equal(c.canForceRestore.value, true);
  assert.equal(c.restoreForceCheck.value, false);
  c.restoreForceCheck.value = true;
  c.openRestoreModal({ filename: 'b' });
  assert.equal(c.canForceRestore.value, false);
  assert.equal(c.restoreForceCheck.value, false);
  c.openRestoreModal({ filename: 'a' });
  c.restoreForceCheck.value = true;
  await Promise.all([c.handleExecuteRestore(), c.handleExecuteRestore()]);
  assert.deepEqual(calls, [true]);
  assert.equal(c.canForceRestore.value, false);
});
