import assert from 'node:assert/strict';
import fs from 'node:fs';
import test, { afterEach } from 'node:test';
import vm from 'node:vm';
import { computed, ref } from 'vue';
import { parse, compileScript } from 'vue/compiler-sfc';
import { i18n } from '../src/i18n/index.js';

const pageText = (...args) => i18n.global.t(...args);

afterEach(() => {
  i18n.global.locale.value = 'zh-CN';
});

function loadUpdatePanel(initial = {}) {
  const raw = fs.readFileSync(new URL('../src/components/settings/SystemUpdatePanel.vue', import.meta.url), 'utf8');
  const { descriptor } = parse(raw);
  const { scriptSetupAst } = compileScript(descriptor, { id: 'SystemUpdatePanel.vue' });
  const bindings = {};
  for (const node of scriptSetupAst) {
    if (node.type !== 'VariableDeclaration') continue;
    for (const item of node.declarations) {
      if (item.id.type === 'Identifier' && item.init) {
        bindings[item.id.name] = descriptor.scriptSetup.content.slice(item.init.start, item.init.end);
      }
    }
  }
  const context = vm.createContext({
    pageText,
    pageLocale: i18n.global.locale,
    computed,
    ref,
    console,
    ...initial,
  });
  return {
    descriptor,
    context,
    read(name) {
      assert.ok(bindings[name], `missing binding: ${name}`);
      return vm.runInContext(`globalThis.${name} = (${bindings[name]})`, context);
    },
  };
}

test('SystemUpdatePanel: checkVersion 传递语言与强制刷新参数并丢弃过期竞态响应', async () => {
  i18n.global.locale.value = 'en-US';
  const calls = [];
  let resolveSlow;
  const slowPromise = new Promise((resolve) => { resolveSlow = resolve; });

  const page = loadUpdatePanel({
    localVersion: ref(''),
    remoteVersion: ref(''),
    releaseNotes: ref(''),
    releaseHtmlUrl: ref('https://github.com/owl234/ARL-Next/releases'),
    hasNewVersion: ref(false),
    isOffline: ref(false),
    checkingVersion: ref(false),
    checkVersionSeq: ref(0),
    request: {
      get(url, config) {
        calls.push({ url, params: { ...(config?.params || {}) } });
        if (calls.length === 1) return slowPromise;
        return Promise.resolve({
          code: 200,
          data: {
            local_version: 'v1.4.6',
            remote_version: 'v1.4.6',
            has_new_version: false,
            is_offline: true,
            release_notes: '### 🚀 New Features\n- Latest English notes',
            html_url: 'https://github.com/owl234/ARL-Next/releases/tag/v1.4.6',
          },
        });
      },
    },
  });

  const checkVersion = page.read('checkVersion');
  const firstReq = checkVersion(false);
  // 语言切换发起第二次非强制请求，序号应覆盖第一次慢请求
  i18n.global.locale.value = 'ru-RU';
  await checkVersion(false);

  resolveSlow({
    code: 200,
    data: {
      local_version: 'v1.4.5',
      remote_version: 'v1.4.6',
      has_new_version: true,
      is_offline: false,
      release_notes: 'stale notes should be ignored',
    },
  });
  await firstReq;

  assert.equal(calls[0].url, '/api/system_config/check_update');
  assert.deepEqual(calls[0].params, { lang: 'en-US' });
  assert.deepEqual(calls[1].params, { lang: 'ru-RU' });
  assert.equal(page.context.localVersion.value, 'v1.4.6');
  assert.equal(page.context.isOffline.value, true);
  assert.match(page.context.releaseNotes.value, /Latest English notes/);
  assert.doesNotMatch(page.context.releaseNotes.value, /stale notes/);

  await checkVersion(true);
  assert.deepEqual(calls[2].params, { lang: 'ru-RU', refresh: 1 });
});

test('SystemUpdatePanel: renderedReleaseNotes 支持分割线、链接、代码块并防御 XSS', () => {
  const releaseNotes = ref([
    '### 🚀 新增功能',
    '- **全链路画像**：支持 `https://example.com/in-code` 保留代码块',
    '- 英文日志：[CHANGELOG_en.md](./CHANGELOG_en.md)',
    '- 恶意链接：[bad](javascript:alert(1)) <script>alert(1)</script>',
    '',
    '---',
    '',
    '> 引用提示文本',
    '',
    '1. 有序条目',
    '',
    '**Full Changelog**: https://github.com/owl234/ARL-Next/compare/v1.4.5...v1.4.6',
  ].join('\n'));

  const page = loadUpdatePanel({ releaseNotes });
  const rendered = page.read('renderedReleaseNotes').value;

  assert.match(rendered, /<h4>🚀 新增功能<\/h4>/);
  assert.match(rendered, /<hr\/>/);
  assert.match(rendered, /<blockquote>引用提示文本<\/blockquote>/);
  assert.match(rendered, /<code>https:\/\/example\.com\/in-code<\/code>/);
  assert.doesNotMatch(rendered, /href="https:\/\/example\.com\/in-code"/);
  assert.match(rendered, /href="https:\/\/github\.com\/owl234\/ARL-Next\/blob\/main\/CHANGELOG_en\.md"/);
  assert.match(rendered, /href="https:\/\/github\.com\/owl234\/ARL-Next\/compare\/v1\.4\.5\.\.\.v1\.4\.6"/);
  assert.match(rendered, /<li class="md-ol">有序条目<\/li>/);
  assert.doesNotMatch(rendered, /<script>/);
  assert.doesNotMatch(rendered, /href="javascript:/);
});

test('SystemUpdatePanel: 模板始终展示更新日志行，无空框且含刷新与离线兜底', () => {
  const { descriptor } = loadUpdatePanel();
  const tpl = descriptor.template.content;

  assert.doesNotMatch(tpl, /v-if="hasNewVersion"\s+:label="pageText\('pages\.releaseNotes'\)"/);
  assert.match(tpl, /:label="pageText\('pages\.releaseNotes'\)"/);
  assert.doesNotMatch(tpl, /markdown-release-notes\s+hide-scrollbar/);
  assert.match(tpl, /v-else-if="renderedReleaseNotes"/);
  assert.match(tpl, /class="release-notes-empty"/);
  assert.match(tpl, /pages\.releaseNotesLoadFailedHint/);
  assert.match(tpl, /pages\.noLocalReleaseNotesFound/);
  assert.match(tpl, /pages\.unableToReachGithubCheckNetwork/);
  assert.match(tpl, /pages\.checkForUpdates/);
  assert.match(tpl, /pages\.imageRegistryAndUpdater/);
  assert.match(tpl, /pages\.pinnedTagBlocksOnlineUpdate/);
});

test('SystemUpdatePanel: 镜像源状态拉取、受控切换与版本锁定防呆拦截', async () => {
  const notices = [];
  const fetchCalls = [];
  const tokenCalls = [];

  const page = loadUpdatePanel({
    updaterOnline: ref(false),
    sourceStatusLoading: ref(false),
    switchingSource: ref(false),
    registrySource: ref('aliyun'),
    imageRegistry: ref(''),
    imageTag: ref('latest'),
    isPinnedTag: ref(false),
    updateInProgress: ref(false),
    hasNewVersion: ref(true),
    forceUpdateMode: ref(true),
    message: {
      success: (...a) => notices.push({ type: 'success', a }),
      error: (...a) => notices.push({ type: 'error', a }),
    },
    request: {
      async post(url, payload) {
        tokenCalls.push({ url, payload });
        return { code: 200, data: { token: `tok_${payload.purpose}` } };
      },
    },
    async fetch(url, opts) {
      fetchCalls.push({ url, opts });
      if (url === '/update_stream/source_status') {
        return {
          ok: true,
          async json() {
            return {
              status: 'ok',
              updater_online: true,
              registry_source: 'aliyun',
              image_registry: 'crpi.example/ns',
              image_tag: 'v1.4.6',
              is_pinned_tag: true,
              update_in_progress: false,
            };
          },
        };
      }
      if (url === '/update_stream/set_source') {
        return {
          ok: true,
          async json() {
            return {
              status: 'ok',
              updater_online: true,
              registry_source: 'dockerhub',
              image_registry: 'docker.io/owl234',
              image_tag: 'latest',
              is_pinned_tag: false,
              update_in_progress: false,
            };
          },
        };
      }
      throw new Error(`unexpected url ${url}`);
    },
  });

  const fetchRegistrySourceStatus = page.read('fetchRegistrySourceStatus');
  const handleSwitchRegistrySource = page.read('handleSwitchRegistrySource');
  const isUpdateButtonDisabled = page.read('isUpdateButtonDisabled');

  await fetchRegistrySourceStatus();
  assert.equal(page.context.updaterOnline.value, true);
  assert.equal(page.context.registrySource.value, 'aliyun');
  assert.equal(page.context.isPinnedTag.value, true);
  // 即使 hasNewVersion=true 且 forceUpdateMode=true，锁定标签仍必须禁用更新按钮
  assert.equal(isUpdateButtonDisabled.value, true);

  await handleSwitchRegistrySource('dockerhub');
  assert.equal(page.context.registrySource.value, 'dockerhub');
  assert.equal(page.context.isPinnedTag.value, false);
  assert.equal(isUpdateButtonDisabled.value, false);
  assert.equal(tokenCalls[0].payload.purpose, 'status');
  assert.equal(tokenCalls[1].payload.purpose, 'control');
  assert.equal(fetchCalls[1].url, '/update_stream/set_source');
  assert.equal(notices.some((n) => n.type === 'success'), true);
});

test('SystemUpdatePanel: 结构化阶段映射与中性/历史日志文案均正确推进进度，三语无阿里云硬编码', () => {
  const currentStageKey = ref('pages.preparingTheUpdateEnvironment');
  const updateProgress = ref(10);
  const page = loadUpdatePanel({ currentStageKey, updateProgress });
  const applyUpdateStageFromPayload = page.read('applyUpdateStageFromPayload');

  applyUpdateStageFromPayload({ stage: 'pull_images' }, '');
  assert.equal(currentStageKey.value, 'pages.stage23PullingTheLatestImagesFromThe');
  assert.equal(updateProgress.value, 55);

  applyUpdateStageFromPayload({}, '🐳 [2/3] 正在拉取最新微服务镜像 (源: docker.io/owl234)');
  assert.equal(updateProgress.value, 60);

  applyUpdateStageFromPayload({}, '✅ 后端服务已完全就绪');
  assert.equal(currentStageKey.value, 'pages.stage33BackendServicesAndDatabaseAreReady');
  assert.equal(updateProgress.value, 95);

  for (const loc of ['zh-CN', 'en-US', 'ru-RU']) {
    i18n.global.locale.value = loc;
    const text = pageText('pages.stage23PullingTheLatestImagesFromThe');
    assert.doesNotMatch(text, /阿里云|Alibaba Cloud/i);
  }
});

test('SystemUpdatePanel: 跨国高延迟轮询具备并发防重入保护，不重复拼接相同字节偏移日志', async () => {
  const timers = new Map();
  let seq = 0;
  let logFetchCount = 0;
  let releaseFirstPoll;
  const firstPollGate = new Promise((resolve) => { releaseFirstPoll = resolve; });

  const page = loadUpdatePanel({
    ...Object.fromEntries(['updateModalVisible', 'updateButtonLoading', 'updateHasError', 'updateFinished', 'updateInProgress', 'isPinnedTag'].map((k) => [k, ref(false)])),
    updateLogs: ref(''),
    updateProgress: ref(0),
    updateOfflineNotices: ref(''),
    logByteOffset: ref(0),
    activeLayers: ref({}),
    updateElapsedSeconds: ref(0),
    updateTimer: ref(null),
    updatePollInterval: ref(null),
    imageTag: ref('latest'),
    scrollToBottom() {},
    message: { success() {}, error() {} },
    setInterval(fn, ms) { const id = ++seq; timers.set(id, { fn, ms }); return id; },
    clearInterval(id) { timers.delete(id); },
    request: { async post() { return { code: 200, data: { token: 'ctrl-tok' } }; } },
    async fetch(url) {
      if (url === '/update_stream/trigger') {
        return { ok: true, async json() { return { log_token: 'read-tok' }; } };
      }
      logFetchCount += 1;
      if (logFetchCount === 1) {
        await firstPollGate;
      }
      return {
        ok: true,
        headers: { get: () => 'application/json' },
        async json() { return { chunk: 'line-once\n', offset: 10, stage: 'pull_images' }; },
      };
    },
  });

  for (const name of ['currentStageKey', 'currentStageTitle', 'applyUpdateStageFromPayload', 'updateSession', 'stopUpdateTimers', 'finishUpdate']) {
    page.read(name);
  }
  await page.read('startUpdate')();
  const poll = [...timers.values()].find((t) => t.ms === 1200).fn;

  // 并发触发两次轮询：第二次在第一次未返回前应被直接短路丢弃
  const p1 = poll();
  const p2 = poll();
  assert.equal(logFetchCount, 1);
  releaseFirstPoll();
  await Promise.all([p1, p2]);

  assert.equal(logFetchCount, 1);
  assert.equal((page.context.updateLogs.value.match(/line-once/g) || []).length, 1);
  assert.equal(page.context.logByteOffset.value, 10);
});

test('SystemUpdatePanel: 结构化阶段严格单调递增，snapshot 不再误跳 45% 或出现 2/3->1/3 错序', () => {
  const currentStageKey = ref('pages.preparingTheUpdateEnvironment');
  const updateProgress = ref(10);
  const page = loadUpdatePanel({ currentStageKey, updateProgress });
  const applyUpdateStageFromPayload = page.read('applyUpdateStageFromPayload');

  const steps = [
    { stage: 'snapshot', log: '正在为当前运行版本创建稳定备份快照', expectProgress: 15, expectStagePrefix: '阶段 1/3' },
    { stage: 'pull_core', log: '正在拉取核心镜像', expectProgress: 30, expectStagePrefix: '阶段 1/3' },
    { stage: 'pull_images', log: '正在预拉取全量微服务镜像', expectProgress: 55, expectStagePrefix: '阶段 2/3' },
    { stage: 'extract_files', log: '核心镜像拉取完成', expectProgress: 70, expectStagePrefix: '阶段 2/3' },
    { stage: 'deploy', log: '基础架构同步完毕', expectProgress: 80, expectStagePrefix: '阶段 3/3' },
    { stage: 'deploy', log: '后端服务已完全就绪', expectProgress: 95, expectStagePrefix: '阶段 3/3' },
  ];

  let combinedLog = '';
  for (const s of steps) {
    combinedLog += s.log + '\n';
    applyUpdateStageFromPayload({ stage: s.stage }, combinedLog);
    assert.equal(updateProgress.value, s.expectProgress);
    assert.ok(
      pageText(currentStageKey.value).startsWith(s.expectStagePrefix),
      `stage ${s.stage} expected ${s.expectStagePrefix}, got ${pageText(currentStageKey.value)}`
    );
  }
});

test('SystemUpdatePanel: 区分旧版 updater(404) 与离线(502)，支持 sessionStorage 重连与失联超阈值解锁关闭', async () => {
  const store = new Map();
  const mockSessionStorage = {
    getItem: (k) => store.get(k) ?? null,
    setItem: (k, v) => store.set(k, String(v)),
    removeItem: (k) => store.delete(k),
  };
  const timers = new Map();
  let seq = 0;
  let sourceStatusCode = 404;
  let pollMode = '502';

  const page = loadUpdatePanel({
    ...Object.fromEntries([
      'updaterOnline', 'updaterLegacy', 'sourceStatusLoading', 'isPinnedTag', 'updateInProgress',
      'hasStoredLogToken', 'updateModalVisible', 'updateButtonLoading', 'updateHasError',
      'updateFinished', 'pollDisconnectStalled',
    ].map((k) => [k, ref(false)])),
    updaterOfflineReason: ref(''),
    registrySource: ref('aliyun'),
    imageRegistry: ref(''),
    imageTag: ref('latest'),
    consecutivePollFailures: ref(0),
    POLL_STALL_THRESHOLD: 3,
    updateLogs: ref(''),
    updateProgress: ref(0),
    updateOfflineNotices: ref(''),
    logByteOffset: ref(0),
    activeLayers: ref({}),
    updateElapsedSeconds: ref(0),
    updateTimer: ref(null),
    updatePollInterval: ref(null),
    sessionStorage: mockSessionStorage,
    scrollToBottom() {},
    message: { success() {}, error() {} },
    setInterval(fn, ms) { const id = ++seq; timers.set(id, { fn, ms }); return id; },
    clearInterval(id) { timers.delete(id); },
    request: { async post() { return { code: 200, data: { token: 'tok-ok' } }; } },
    async fetch(url) {
      if (url === '/update_stream/source_status') {
        if (sourceStatusCode === 200) {
          return {
            ok: true,
            status: 200,
            async json() {
              return { status: 'ok', updater_online: true, registry_source: 'aliyun', update_in_progress: true };
            },
          };
        }
        return { ok: false, status: sourceStatusCode, async json() { return {}; } };
      }
      if (url === '/update_stream/trigger') {
        return { ok: true, status: 200, async json() { return { log_token: 'saved-read-token' }; } };
      }
      if (url.startsWith('/update_stream/log')) {
        if (pollMode === '502') {
          return { ok: false, status: 502 };
        }
        return {
          ok: true,
          status: 200,
          headers: { get: () => 'application/json' },
          async json() { return { offset: 20, chunk: '[DONE] ok\n', done: true }; },
        };
      }
      throw new Error(`unexpected url ${url}`);
    },
  });

  for (const name of ['currentStageKey', 'currentStageTitle', 'applyUpdateStageFromPayload', 'updateSession', 'stopUpdateTimers', 'finishUpdate', 'fetchRegistrySourceStatus', 'startUpdate', 'handleReattachUpdateLogs']) {
    page.read(name);
  }

  // 1. 404 -> legacy updater online
  await page.context.fetchRegistrySourceStatus();
  assert.equal(page.context.updaterLegacy.value, true);
  assert.equal(page.context.updaterOnline.value, false);
  assert.equal(page.context.updaterOfflineReason.value, '');

  // 2. 502 -> truly offline with HTTP 502 reason
  sourceStatusCode = 502;
  await page.context.fetchRegistrySourceStatus();
  assert.equal(page.context.updaterLegacy.value, false);
  assert.equal(page.context.updaterOfflineReason.value, 'HTTP 502');

  // 3. Trigger saves log_token to sessionStorage; 3 consecutive 502 polls unlock modal close
  await page.context.startUpdate();
  assert.equal(store.get('arl_update_log_token'), 'saved-read-token');
  const poll = [...timers.values()].find((t) => t.ms === 1200).fn;
  await poll();
  await poll();
  assert.equal(page.context.pollDisconnectStalled.value, false);
  await poll();
  assert.equal(page.context.pollDisconnectStalled.value, true);

  // 4. Reattach after refresh when update_in_progress=true & saved token exists
  page.context.stopUpdateTimers();
  page.context.updateModalVisible.value = false;
  sourceStatusCode = 200;
  await page.context.fetchRegistrySourceStatus();
  assert.equal(page.context.updateInProgress.value, true);
  assert.equal(page.context.hasStoredLogToken.value, true);

  pollMode = 'done';
  page.context.handleReattachUpdateLogs();
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(page.context.updateFinished.value, true);
  assert.equal(store.has('arl_update_log_token'), false);
});
