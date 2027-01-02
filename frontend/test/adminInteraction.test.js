import assert from 'node:assert/strict';
import fs from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';
import { createMemoryHistory, createRouter } from 'vue-router';
import { parse, compileScript } from 'vue/compiler-sfc';

const read = (file) => fs.readFileSync(new URL('../src/' + file, import.meta.url), 'utf8');
const ref = (value) => ({ value });
const noop = () => {};
function bindings(file) {
  const { descriptor } = parse(read(file));
  const script = compileScript(descriptor, { id: file });
  const entries = {};
  for (const statement of script.scriptSetupAst) {
    if (statement.type !== 'VariableDeclaration') continue;
    for (const { id, init } of statement.declarations)
      if (init) entries[id.name] = descriptor.scriptSetup.content.slice(init.start, init.end);
  }
  return (context, ...names) => {
    for (const name of names) {
      assert.ok(entries[name], name);
      context[name] = vm.runInNewContext(`(${entries[name]})`, context);
    }
  };
}
const layout = bindings('views/Layout.vue');
const settings = bindings('views/SystemSettings.vue');
const update = bindings('components/settings/SystemUpdatePanel.vue');
function fixture() {
  return {
    ref,
    pageText: (key) => key,
    message: { success: noop, error: assert.fail, warning: noop },
    cloneDeep: structuredClone,
    request: {},
    isConfigInitialized: ref(true),
    configLoaded: { security: true, performance: true, general: true },
    runtimePerformance: ref({}),
    queueHealth: ref({}),
    normalizeQueueHealth: () => ({}),
    pendingConvergence: ref(false),
    pendingNodes: ref([]),
    performanceLoading: ref(false),
  };
}
for (const [name, group, key] of [
  ['SecurityPolicy', 'security', 'blackIpsText'],
  ['PerformanceConfig', 'performance', 'celery_heavy_concurrency'],
]) {
  test(name + ' 保存后保留请求期间的编辑及未保存标记', async () => {
    const c = fixture();
    settings(c, 'mergePerformanceTargets', group + 'Form', group + 'Baseline', group + 'SaveLoading', 'fetch' + name, 'save' + name);
    const input = c[group + 'Form'].value;
    const initial = input[key];
    let reply;
    c.request.post = () => new Promise((resolve) => (reply = resolve));
    c.request.get = async () => ({ code: 200, data: {} });
    const saved = c['save' + name]();
    const edit = group === 'security' ? 'new draft' : 3;
    input[key] = edit;
    reply({ code: 200 });
    assert.equal(await saved, true);
    await new Promise(setImmediate);
    assert.equal(c[group + 'Baseline'].value[key], initial);
    assert.equal(c[group + 'Form'].value[key], edit);
  });
}
test('刷新运行状态不重置未保存的表单', async () => {
  const c = fixture();
  settings(c, 'mergePerformanceTargets', 'performanceForm', 'performanceBaseline', 'fetchPerformanceConfig');
  c.performanceForm.value.celery_heavy_concurrency = 4;
  c.request.get = async () => ({
    code: 200,
    data: { celery_heavy_concurrency: 2, runtime_heavy_concurrency: 2 },
  });
  await c.fetchPerformanceConfig({ statusOnly: true });
  assert.equal(c.performanceForm.value.celery_heavy_concurrency, 4);
  assert.equal(c.performanceBaseline.value.celery_heavy_concurrency, 1);
  assert.equal(c.runtimePerformance.value.runtime_heavy_concurrency, 2);
});

test('取消退出保留会话，确认退出清理会话并移除临时参数', async () => {
  const store = new Map([
    ['token', 'fixture'],
    ['userInfo', '{}'],
  ]);
  const c = { localStorage: { getItem: (key) => store.get(key), removeItem: (key) => store.delete(key) } };
  const source = read('router/index.js');
  const routes = vm.runInNewContext(
    source.slice(source.indexOf('const routes'), source.indexOf('const router =')) + '\nroutes',
    c,
  );
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/login', name: 'Login', component: {}, beforeEnter: routes[0].beforeEnter },
      { path: '/settings', name: 'Layout', component: {} },
    ],
  });
  c.router = router;
  layout(c, 'clearSession', 'handleLogout');
  await router.push('/settings');
  const off = router.beforeEach(() => false);
  await c.handleLogout();
  assert.equal(store.size, 2);
  assert.equal(router.currentRoute.value.path, '/settings');
  off();
  await c.handleLogout();
  assert.equal(store.size, 0);
  assert.equal(router.currentRoute.value.fullPath, '/login');
});

test('旧会话的 HTTP 或业务 401 不应清理新会话', async () => {
  let ok, fail;
  const store = new Map([['token', 'new']]);
  const config = { url: '/api/example', headers: { Token: 'old' } };
  const client = {
    interceptors: {
      request: { use: noop },
      response: {
        use: (a, b) => {
          ok = a;
          fail = b;
        },
      },
    },
  };
  vm.runInNewContext(
    read('utils/request.js')
      .replace(/^import .*;$/gm, '')
      .replace('export default request;', ''),
    {
      axios: { create: () => client },
      localStorage: { getItem: (k) => store.get(k), removeItem: (k) => store.delete(k) },
      message: { warning: assert.fail },
    },
  );
  assert.equal(ok({ data: { code: 401 }, config }).code, 401);
  const error = { config, response: { status: 401 } };
  await assert.rejects(fail(error), (e) => e === error);
  assert.equal(store.get('token'), 'new');
});

test('清除背景参数保留查询、hash 和路由历史', () => {
  const source = read('App.vue');
  const code = source.slice(
    source.indexOf('const cleanUrl ='),
    source.indexOf('} catch', source.indexOf('const cleanUrl =')),
  );
  const location = new URL('https://example.test/settings?reset_bg=1&tab=update#/view?reset_bg=1&item=2');
  const state = { position: 5 };
  let result;
  vm.runInNewContext(code, {
    URL,
    document: { title: '' },
    urlParams: location.searchParams,
    hashParams: new URLSearchParams(location.hash.split('?')[1]),
    window: {
      location,
      history: {
        state,
        replaceState: (s, _, url) => {
          assert.equal(s, state);
          result = url;
        },
      },
    },
  });
  assert.equal(result, 'https://example.test/settings?tab=update#/view?item=2');
});

test('背景存储不可用时仍然应用主题并提示', async () => {
  const events = [];
  const c = {
    ...fixture(),
    localStorage: { setItem: noop },
    THEME_PALETTE_VERSION_KEY: 'v',
    CURRENT_THEME_PALETTE_VERSION: '3',
    dbHelper: {
      remove: async () => {
        throw new Error('unavailable');
      },
    },
    hasBgImage: ref(true),
    window: { dispatchEvent: (event) => events.push(event.detail) },
    CustomEvent,
  };
  let warning;
  c.message.warning = (k) => (warning = k);
  layout(c, 'handleThemeChange');
  await c.handleThemeChange({ key: 'blue' });
  assert.deepEqual(events, ['blue', '']);
  assert.equal(warning, 'pages.backgroundCleanupFailed');
});

test('更新请求超时后停止计时、允许关闭并重新检查状态，不自动重试', async () => {
  let timeout,
    checks = 0,
    requests = 0;
  const c = {
    ...fixture(),
    AbortController,
    setTimeout: (fn) => {
      timeout = fn;
      return 1;
    },
    clearTimeout: noop,
    setInterval: () => 1,
    clearInterval: noop,
    fetchRegistrySourceStatus: () => checks++,
    fetch: (_, opts) =>
      new Promise((_, reject) => {
        requests++;
        opts.signal.addEventListener('abort', () => reject(opts.signal.reason));
      }),
  };
  c.request.post = async () => ({ code: 200, data: { token: 'fixture' } });
  for (const key of [
    'updateButtonLoading',
    'updateModalVisible',
    'updateHasError',
    'updateOfflineNotices',
    'updateLogs',
    'updateProgress',
    'updateFinished',
    'logByteOffset',
    'activeLayers',
    'updateElapsedSeconds',
    'currentStageKey',
    'updateTimer',
    'updatePollInterval',
    'pollDisconnectStalled',
    'consecutivePollFailures',
  ])
    c[key] = ref(null);
  update(c, 'updateSession', 'stopUpdateTimers', 'finishUpdate', 'startUpdate');
  const pending = c.startUpdate();
  await new Promise(setImmediate);
  timeout();
  await pending;
  assert.equal(c.updateFinished.value, true);
  assert.equal(c.updateHasError.value, true);
  assert.equal(c.updateTimer.value, null);
  assert.equal(checks, 1);
  assert.equal(requests, 1);
});

test('退出登录分块加载失败时清理原会话，但不清理其他标签页的新会话', async () => {
  for (const refreshed of [false, true]) {
    const store = new Map([['token', 'old'], ['userInfo', '{}']]);
    const urls = [];
    const c = {
      localStorage: { getItem: k => store.get(k), removeItem: k => store.delete(k) },
      window: { location: { replace: url => urls.push(url) } },
      router: { async push() {
        if (refreshed) store.set('token', 'new');
        throw new Error('missing chunk');
      } },
    };
    layout(c, 'clearSession', 'handleLogout');
    await c.handleLogout();
    assert.deepEqual(urls, refreshed ? [] : ['/login']);
    assert.equal(store.size, refreshed ? 2 : 0);
  }
});

test('已撤销的改密会话不再经过可取消的退出导航', async () => {
  const store = new Map([['token', 'old'], ['userInfo', '{}']]);
  const c = {
    passFormRef: ref({ validate: noop, resetFields: noop }), passForm: {},
    isSubmitting: ref(false), showChangePassModal: ref(true), t: k => k,
    message: { success: noop }, request: { post: async () => ({ code: 200 }) },
    localStorage: { getItem: k => store.get(k), removeItem: k => store.delete(k) },
    window: { location: { replace: url => { c.destination = url; } } },
    handleLogout: noop,
  };
  layout(c, 'clearSession', 'handleChangePass');
  await c.handleChangePass();
  assert.equal(store.size, 0);
  assert.equal(c.destination, '/login');
});

test('刷新运行状态合并其他管理员更新的未编辑字段，保留本地草稿', async () => {
  const c = fixture();
  settings(c, 'mergePerformanceTargets', 'performanceForm', 'performanceBaseline', 'fetchPerformanceConfig');
  c.performanceForm.value.celery_light_concurrency = 4;
  c.request.get = async () => ({ code: 200, data: { ...c.performanceBaseline.value, celery_heavy_concurrency: 2 } });
  await c.fetchPerformanceConfig({ statusOnly: true });
  assert.equal(c.performanceForm.value.celery_heavy_concurrency, 2);
  assert.equal(c.performanceBaseline.value.celery_heavy_concurrency, 2);
  assert.equal(c.performanceForm.value.celery_light_concurrency, 4);
  assert.equal(c.performanceBaseline.value.celery_light_concurrency, 1);
});

test('策略和可选并发保存后基线与服务端规范化结果一致', async () => {
  const c = fixture();
  settings(c, 'mergePerformanceTargets', 'performanceForm', 'performanceBaseline', 'performanceSaveLoading', 'fetchPerformanceConfig', 'savePerformanceConfig',
    'securityForm', 'securityBaseline', 'securitySaveLoading', 'saveSecurityPolicy');
  c.request.post = async () => ({ code: 200 });
  c.request.get = async () => ({ code: 200, data: { ...c.performanceBaseline.value, github_concurrency: 3 } });
  c.performanceBaseline.value.github_concurrency = 3;
  c.performanceForm.value.github_concurrency = null;
  c.securityForm.value.blackIpsText = '192.0.2.1\n192.0.2.1\n';
  await c.savePerformanceConfig();
  await c.saveSecurityPolicy();
  await new Promise(setImmediate);
  assert.equal(c.performanceForm.value.github_concurrency, 3);
  assert.equal(c.performanceBaseline.value.github_concurrency, 3);
  assert.equal(c.securityForm.value.blackIpsText, '192.0.2.1');
  assert.equal(c.securityBaseline.value.blackIpsText, '192.0.2.1');
});

test('切换设置页后旧升级的超时和迟到响应不终止新轮询', async () => {
  const c = fixture();
  const store = new Map();
  let timeout, release, count = 0;
  Object.assign(c, {
    AbortController, setInterval: () => 1, clearInterval: noop,
    setTimeout: fn => { timeout = fn; return 1; }, clearTimeout: noop,
    sessionStorage: { setItem: (k, v) => store.set(k, v), removeItem: k => store.delete(k) },
    fetchRegistrySourceStatus: noop,
    fetch: async () => {
      if (++count === 1) await new Promise(resolve => { release = resolve; });
      return { ok: true, json: async () => ({ log_token: 'fresh' }) };
    },
  });
  c.request.post = async () => ({ code: 200, data: { token: 'fixture' } });
  for (const name of ['updateButtonLoading', 'updateModalVisible', 'updateHasError', 'updateOfflineNotices',
    'updateLogs', 'updateProgress', 'updateFinished', 'logByteOffset', 'activeLayers', 'updateElapsedSeconds',
    'currentStageKey', 'updateTimer', 'updatePollInterval']) c[name] = ref(null);
  update(c, 'updateSession', 'stopUpdateTimers', 'finishUpdate', 'startUpdate', 'closeModals');
  const first = c.startUpdate();
  await new Promise(setImmediate);
  const oldTimeout = timeout;
  c.closeModals();
  await c.startUpdate();
  oldTimeout();
  release();
  await first;
  assert.equal(store.get('arl_update_log_token'), 'fresh');
  assert.equal(c.updateFinished.value, false);
  assert.equal(c.updatePollInterval.value, 1);
});

test('并发保存使用 POST 确认的目标值，即使后续状态响应缺失也保留提交后的编辑', async () => {
  const c = fixture();
  settings(c, 'mergePerformanceTargets', 'performanceForm', 'performanceBaseline', 'performanceSaveLoading', 'fetchPerformanceConfig', 'savePerformanceConfig');
  c.performanceForm.value.celery_light_concurrency = 2;
  c.performanceForm.value.github_concurrency = null;
  const confirmed = { ...c.performanceForm.value, github_concurrency: 3 };
  c.request.post = async () => ({ code: 200, data: confirmed });
  c.request.get = async () => ({ code: 200, data: { runtime_heavy_concurrency: 1 } });
  const pending = c.savePerformanceConfig();
  c.performanceForm.value.celery_light_concurrency = 4;
  await pending;
  assert.equal(c.performanceForm.value.github_concurrency, 3);
  assert.equal(c.performanceBaseline.value.github_concurrency, 3);
  assert.equal(c.performanceBaseline.value.celery_light_concurrency, 2);
  assert.equal(c.performanceForm.value.celery_light_concurrency, 4);
});
