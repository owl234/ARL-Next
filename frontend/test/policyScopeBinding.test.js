import assert from 'node:assert/strict';
import fs from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';
import { ref, reactive, computed, watch } from 'vue';
import { parse, compileScript } from 'vue/compiler-sfc';
import {
  RISK_IMPORT_SITE_LIMIT,
  normalizeScopeArrays,
  normalizeIpScopeToken,
  isIpTargetInScope,
  extractScopeQuickTargets,
  extractRiskDirectScopeEntries,
  findUnsupportedRiskTargets,
  findInvalidTaskUrlTargets,
  getScopeFilterCounts,
  checkTargetsAgainstScope,
  removeOutOfScopeTargets,
  summarizePolicyRiskCapabilities,
  buildPolicyTaskName,
} from '../src/utils/scopeTargetCheck.js';
import { describeBlockedSeedSites, describeTaskFanout, estimateTaskFanout, countExpandedTargetIps, estimateDirectScanWarning } from '../src/utils/targetParse.js';
import { i18n } from '../src/i18n/index.js';

const plain = (value) => JSON.parse(JSON.stringify(value));

test('scopeTargetCheck: 快捷筛选口径、历史 mixed 兼容与巡航可直填范围提取准确', () => {
  const scope = {
    name: '核心资产组',
    domain_array: ['example.com', 'corp.example.org'],
    ip_array: ['192.0.2.0/24', '192.0.2.15'],
    scope_array: ['example.com', 'corp.example.org', '192.0.2.0/24', '192.0.2.15'],
    domain_status: {
      'example.com': { status: 'probed' },
      'corp.example.org': { status: 'unprobed' },
      '192.0.2.0/24': { status: 'scanning' },
      '192.0.2.15': { status: 'unprobed' },
    },
  };

  assert.deepEqual(getScopeFilterCounts(scope), { all: 4, unprobed: 2, domain: 2, ip: 2 });
  assert.deepEqual(extractScopeQuickTargets(scope, 'unprobed'), ['corp.example.org', '192.0.2.15']);

  // 风险巡航可直填范围：仅保留域名与单 IP，自动跳过 CIDR
  const directInfo = extractRiskDirectScopeEntries(scope);
  assert.deepEqual(directInfo.directEntries, ['example.com', 'corp.example.org', '192.0.2.15']);
  assert.deepEqual(directInfo.skippedRanges, ['192.0.2.0/24']);

  // 兼容旧 mixed 与单类型 scope_type
  const mixed = normalizeScopeArrays({ scope_type: 'mixed', scope_array: ['legacy.example.com', '192.0.2.0/24'] });
  assert.deepEqual(mixed.domainArray, ['legacy.example.com']);
  assert.deepEqual(mixed.ipArray, ['192.0.2.0/24']);
});

test('scopeTargetCheck: 资产侦查目标精确校验域名后缀、fuzz 父域、IPv4、CIDR 与短区间', () => {
  const scope = {
    domain_array: ['example.com'],
    ip_array: ['192.0.2.0/24'],
  };

  const res = checkTargetsAgainstScope({
    taskTag: 'task',
    scope,
    target: [
      'api.example.com',
      '{fuzz}.sub.example.com',
      '192.0.2.15',
      '192.0.2.128/25',
      '192.0.2.10-20',
      'evil-example.com',
      '192.0.2.0/23',
      '192.0.3.1',
    ].join('\n'),
  });

  assert.equal(res.hasOutOfScope, true);
  assert.deepEqual(res.validTargets, [
    'api.example.com',
    '{fuzz}.sub.example.com',
    '192.0.2.15',
    '192.0.2.128/25',
    '192.0.2.10-20',
  ]);
  assert.deepEqual(res.outOfScope, ['evil-example.com', '192.0.2.0/23', '192.0.3.1']);

  assert.equal(
    removeOutOfScopeTargets('api.example.com\nevil-example.com\n192.0.2.15\n192.0.3.1', res.outOfScope),
    'api.example.com\n192.0.2.15'
  );
});

test('scopeTargetCheck & targetParse: IPv4 区间规范化、并集覆盖判定与任务扇出计数准确', () => {
  assert.equal(normalizeIpScopeToken('192.0.2.1-15'), '192.0.2.1-192.0.2.15');
  assert.equal(normalizeIpScopeToken('192.0.2.1-192.0.2.15'), '192.0.2.1-192.0.2.15');
  assert.equal(normalizeIpScopeToken('192.0.2.0-192.0.2.15'), '192.0.2.0-192.0.2.15');
  assert.equal(normalizeIpScopeToken('192.0.2.250-192.0.3.5'), '192.0.2.250-192.0.3.5');
  assert.equal(normalizeIpScopeToken('192.0.2.1-192.0.2.1'), '192.0.2.1');
  assert.equal(normalizeIpScopeToken('192.0.2.1/28'), '192.0.2.0/28');
  assert.equal(normalizeIpScopeToken('192.0.2.1/32'), '192.0.2.1');
  assert.equal(normalizeIpScopeToken('192.0.2.15-192.0.2.1'), null);
  assert.equal(normalizeIpScopeToken('192.0.2.1-256'), null);
  assert.equal(normalizeIpScopeToken('192.0.2.01-15'), null);
  assert.equal(normalizeIpScopeToken('example.com'), null);

  // 相邻区间并集覆盖判定
  const adjacentScope = ['192.0.2.1-192.0.2.10', '192.0.2.11-192.0.2.15'];
  assert.equal(isIpTargetInScope('192.0.2.1-192.0.2.15', adjacentScope), true);
  assert.equal(isIpTargetInScope('192.0.2.1-15', adjacentScope), true);
  assert.equal(isIpTargetInScope('192.0.2.8/29', adjacentScope), true);
  assert.equal(isIpTargetInScope('192.0.2.0/28', adjacentScope), false);
  assert.equal(isIpTargetInScope('192.0.2.1-192.0.2.16', adjacentScope), false);

  // 存在空洞时不通过
  const gappedScope = ['192.0.2.1-192.0.2.10', '192.0.2.12-192.0.2.15'];
  assert.equal(isIpTargetInScope('192.0.2.1-192.0.2.15', gappedScope), false);
  assert.equal(isIpTargetInScope('192.0.2.11', gappedScope), false);
  assert.equal(isIpTargetInScope('192.0.2.12', gappedScope), true);

  // 跨 C 段区间范围校验与扇出计数（应归入 IP 任务而非域名任务）
  const fanout = estimateTaskFanout('192.0.2.1-15, 192.0.2.1-192.0.2.15, 192.0.2.250-192.0.3.5, example.com');
  assert.deepEqual(fanout, { ipCount: 2, domainCount: 1, taskCount: 2, total: 3, urlCount: 0, seedCount: 0, blockedSeedCount: 0 });
  assert.equal(countExpandedTargetIps('192.0.2.1-192.0.2.15\n192.0.2.250-192.0.3.5'), 27);

  // 一键移除越界目标：后端返回规范化全写区间或网络 CIDR 时，应准确移除用户输入中的简写与等价写法
  assert.equal(
    removeOutOfScopeTargets(
      '192.0.2.5\n192.0.3.1-15\n192.0.3.1/28\n192.0.3.9-9\napi.example.com',
      ['192.0.3.1-192.0.3.15', '192.0.3.0/28', '192.0.3.9']
    ),
    '192.0.2.5\napi.example.com'
  );
});

test('scopeTargetCheck: 风险巡航按 Origin 兼容带路径站点，并拒绝 CIDR/IP 区间', () => {
  const scope = {
    domain_array: ['example.com'],
    ip_array: ['192.0.2.0/24'],
  };

  const res = checkTargetsAgainstScope({
    taskTag: 'risk_cruising',
    scope,
    knownScopeSites: ['http://203.0.113.10:8080'],
    target: [
      'https://sub.example.com:8443/login?next=/',
      '192.0.2.5:22',
      'http://203.0.113.10:8080/actuator/env',
      'https://evil-example.com/admin',
      '192.0.2.0/24',
      '192.0.2.1-10',
    ].join('\n'),
  });

  assert.deepEqual(res.validTargets, [
    'https://sub.example.com:8443/login?next=/',
    '192.0.2.5:22',
    'http://203.0.113.10:8080/actuator/env',
  ]);
  assert.deepEqual(res.outOfScope, ['https://evil-example.com/admin']);
  assert.deepEqual(res.unsupportedTargets, ['192.0.2.0/24', '192.0.2.1-10']);
  assert.deepEqual(findUnsupportedRiskTargets('https://a.com\n192.0.2.0/24\n10.0.0.1-5'), ['192.0.2.0/24', '10.0.0.1-5']);
});

test('scopeTargetCheck: 风险能力摘要与默认任务名称联动准确', () => {
  const emptyCap = summarizePolicyRiskCapabilities({ policy: { poc_config: [], brute_config: [], site_config: { nuclei_scan: false }, file_leak: false } });
  assert.equal(emptyCap.hasAnyRiskPlugin, false);

  const activeCap = summarizePolicyRiskCapabilities({
    policy: {
      poc_config: [{ plugin_name: 'a', enable: true }, { plugin_name: 'b', enable: false }],
      brute_config: [{ plugin_name: 'ssh', enable: true }],
      site_config: { nuclei_scan: true },
      file_leak: true,
    },
  });
  assert.deepEqual(activeCap, { pocCount: 1, bruteCount: 1, nucleiEnabled: true, fileLeakEnabled: true, hasAnyRiskPlugin: true });

  const t = (key) => i18n.global.t(key);
  assert.equal(buildPolicyTaskName({ taskTag: 'task', policyName: '全量策略', scopeName: '核心业务组', t }), '资产侦查任务-核心业务组-全量策略');
  assert.equal(buildPolicyTaskName({ taskTag: 'risk_cruising', policyName: '高危巡航', scopeName: '', t }), '风险巡航任务-高危巡航');
});

function createPolicyDispatchHarness({ scopes = {}, siteTotals = {}, failNextScope = false, postResponse = { code: 200, data: { items: [{ task_id: 't1' }] } } } = {}) {
  const filePath = new URL('../src/views/Policy.vue', import.meta.url);
  const { descriptor } = parse(fs.readFileSync(filePath, 'utf8'));
  const { scriptSetupAst } = compileScript(descriptor, { id: 'PolicyDispatchTest' });

  const bindings = {};
  for (const node of scriptSetupAst) {
    if (node.type === 'VariableDeclaration') {
      for (const item of node.declarations) {
        if (item.id.type === 'Identifier' && item.init) {
          bindings[item.id.name] = descriptor.scriptSetup.content.slice(item.init.start, item.init.end);
        }
      }
    }
  }

  let shouldFailScope = failNextScope;
  const gets = [];
  const posts = [];
  const warnings = [];
  const infos = [];
  const errors = [];
  const notifications = [];
  const routes = [];

  const context = vm.createContext({
    ref,
    reactive,
    computed,
    watch,
    h: (comp, props, children) => ({ comp, props, children }),
    Button: 'AButton',
    pageText: (...args) => i18n.global.t(...args),
    router: { push: (target) => routes.push(target) },
    RISK_IMPORT_SITE_LIMIT,
    extractScopeQuickTargets,
    extractRiskDirectScopeEntries,
    findUnsupportedRiskTargets,
    findInvalidTaskUrlTargets,
    getScopeFilterCounts,
    checkTargetsAgainstScope,
    removeOutOfScopeTargets,
    summarizePolicyRiskCapabilities,
    buildPolicyTaskName,
    describeBlockedSeedSites,
    describeTaskFanout,
    estimateDirectScanWarning,
    message: {
      warning: (v) => warnings.push(v),
      info: (v) => infos.push(v),
      error: (v) => errors.push(v),
      success: () => {},
    },
    notification: {
      success: (cfg) => notifications.push(cfg),
      close: () => {},
    },
    request: {
      async get(url, config) {
        gets.push({ url, params: plain(config?.params || {}) });
        if (url === '/asset_scope/') {
          if (shouldFailScope) {
            shouldFailScope = false;
            throw new Error('network error');
          }
          const item = scopes[config.params._id];
          return { code: 200, items: item ? [item] : [], total: item ? 1 : 0 };
        }
        if (url === '/asset_site/') {
          const sid = config.params.scope_id;
          const total = siteTotals[sid] ?? 0;
          const items = Array.from({ length: Math.min(total, config.params.size || 1) }, (_, idx) => ({
            site: `https://site${idx + 1}.example.com`,
          }));
          return { code: 200, items, total };
        }
        return { code: 200, items: [], total: 0 };
      },
      async post(url, payload) {
        posts.push({ url, payload: plain(payload) });
        return typeof postResponse === 'function' ? postResponse(payload) : postResponse;
      },
    },
  });

  const order = [
    'dispatchModalVisible', 'dispatchLoading', 'currentPolicy', 'dispatchForm',
    'isNameManuallyEdited', 'isTargetManuallyEdited', 'targetOverwriteDeferred',
    'activeScopeFilter', 'selectedScopeDetail', 'selectedScopeFallbackLabel',
    'scopeDetailLoading', 'scopeDetailError', 'scopeSiteTotal', 'scopeSiteLoading',
    'riskImportLoading', 'importedScopeSites', 'serverOutOfScope', 'scopeLoadSeq',
    'selectedScopeName', 'scopeFilterCounts', 'riskDirectScopeInfo', 'riskCapabilities',
    'isRiskScopeSitesMode', 'unsupportedRiskRanges', 'invalidTaskUrls',
    'clientScopeCheck', 'effectiveOutOfScope', 'fanoutHint', 'directScanWarning',
    'syncAutoTaskName', 'resetScopeBindingState', 'openDispatchModal',
    'applyScopeQuickFilter', 'onTargetInput', 'handleRemoveOutOfScope',
    'handleRemoveUnsupportedRanges', 'handleRemoveInvalidTaskUrls', 'goToEditCurrentPolicy', 'switchToDiscoveryTask',
    'retryLoadSelectedScope', 'onRiskModeChange', 'reloadTargetsFromSelectedScope',
    'onScopeChange', 'onTaskTagChange', 'handleImportScopeSites',
    'handleFillScopeEntriesForRisk', 'openScopeDetailForFilter',
    'showDispatchSuccessNotification', 'submitDispatch',
  ];

  for (const name of order) {
    assert.ok(bindings[name], `Missing binding ${name} in Policy.vue`);
    vm.runInContext(`var ${name} = (${bindings[name]});`, context);
  }

  return { context, gets, posts, warnings, infos, errors, notifications, routes };
}

test('Policy.vue 下发弹窗：状态隔离、CIDR 拦截、重试加载与单请求原子 use_scope_sites 提交', async () => {
  const scopeA = {
    _id: 'scope-a',
    name: '核心业务组',
    domain_array: ['example.com'],
    ip_array: ['192.0.2.0/24'],
    scope_array: ['example.com', '192.0.2.0/24'],
    domain_status: { 'example.com': { status: 'probed' }, '192.0.2.0/24': { status: 'unprobed' } },
  };
  const scopeCidrOnly = {
    _id: 'scope-cidr',
    name: '纯网段组',
    domain_array: [],
    ip_array: ['192.0.2.0/24'],
    scope_array: ['192.0.2.0/24'],
    domain_status: {},
  };

  const h = createPolicyDispatchHarness({
    scopes: { 'scope-a': scopeA, 'scope-cidr': scopeCidrOnly },
    siteTotals: { 'scope-a': 12, 'scope-cidr': 0 },
    failNextScope: true,
  });
  const c = h.context;

  // 1. 打开弹窗 -> 首次选组模拟失败 -> 点击重试加载恢复正常
  c.openDispatchModal({ _id: 'pol-1', name: '标准扫描', policy: { ip_config: { port_scan: true, port_scan_type: 'top100', host_discovery_mode: 'skip' } } });
  c.dispatchForm.related_scope_id = 'scope-a';
  await c.onScopeChange('scope-a', { value: 'scope-a', label: '核心业务组' });
  assert.equal(c.scopeDetailError.value, true);
  await c.retryLoadSelectedScope();
  assert.equal(c.scopeDetailError.value, false);
  assert.equal(c.dispatchForm.target, 'example.com\n192.0.2.0/24');

  // 2. 未手改目标直接切风险巡航 -> 自动进入结果集模式并清空脏 task 目标（切手动不再残留 CIDR！）
  c.dispatchForm.task_tag = 'risk_cruising';
  c.onTaskTagChange('risk_cruising');
  assert.equal(c.isRiskScopeSitesMode.value, true);
  assert.equal(c.dispatchForm.target, '');

  // 3. 结果集模式单请求原子提交：传 use_scope_sites=true，不额外调 /asset_site/save_result_set/
  await c.submitDispatch();
  assert.equal(h.gets.some(g => g.url === '/asset_site/save_result_set/'), false);
  assert.equal(h.posts.length, 1);
  assert.equal(h.posts[0].payload.use_scope_sites, true);
  assert.equal(h.posts[0].payload.related_scope_id, 'scope-a');
  assert.ok(!('result_set_id' in h.posts[0].payload));

  // 4. 风险巡航手动输入 CIDR -> 被前端阻断并可一键移除网段项
  c.openDispatchModal({ _id: 'pol-1', name: '标准扫描', policy: {} });
  c.dispatchForm.task_tag = 'risk_cruising';
  c.dispatchForm.target = 'https://app.example.com\n192.0.2.0/24';
  c.onTargetInput();
  assert.deepEqual(plain(c.unsupportedRiskRanges.value), ['192.0.2.0/24']);
  await c.submitDispatch();
  assert.equal(h.posts.length, 1);
  c.handleRemoveUnsupportedRanges();
  assert.equal(c.dispatchForm.target, 'https://app.example.com');

  // 5. 清除资产组时：未手改的自动带入目标一并清空，已手改目标则保留
  c.openDispatchModal({ _id: 'pol-1', name: '标准扫描', policy: {} });
  c.dispatchForm.related_scope_id = 'scope-a';
  await c.onScopeChange('scope-a', { value: 'scope-a', label: '核心业务组' });
  assert.equal(c.dispatchForm.target, 'example.com\n192.0.2.0/24');
  c.dispatchForm.related_scope_id = undefined;
  await c.onScopeChange(undefined, null);
  assert.equal(c.dispatchForm.target, '');

  // 6. 纯 CIDR 且 0 站点资产组 -> 风险巡航支持一键切换为资产侦查任务
  c.dispatchForm.task_tag = 'risk_cruising';
  c.dispatchForm.related_scope_id = 'scope-cidr';
  await c.onScopeChange('scope-cidr', { value: 'scope-cidr', label: '纯网段组' });
  assert.equal(c.riskDirectScopeInfo.value.directEntries.length, 0);
  assert.deepEqual(plain(c.riskDirectScopeInfo.value.skippedRanges), ['192.0.2.0/24']);
  c.switchToDiscoveryTask();
  assert.equal(c.dispatchForm.task_tag, 'task');
  assert.equal(c.dispatchForm.target, '192.0.2.0/24');

  // 7. 资产侦查支持粘贴 http/https URL：范围内 URL 正常放行，越界 URL 判越界，非法 URL 独立阻断（无论是否绑定资产组）
  c.openDispatchModal({ _id: 'pol-1', name: '标准扫描', policy: {} });
  c.dispatchForm.task_tag = 'task';
  c.dispatchForm.target = 'https://www.example.com:8443/login\nftp://www.example.com/pub\nhttp://www.example.com:0/\nhttp://192.0.2.1-15/login\nhttp://{fuzz}.example.com/a';
  c.onTargetInput();
  assert.deepEqual(plain(c.invalidTaskUrls.value), [
    'ftp://www.example.com/pub',
    'http://www.example.com:0/',
    'http://192.0.2.1-15/login',
    'http://{fuzz}.example.com/a',
  ]);
  const postsBeforeInvalidUrl = h.posts.length;
  await c.submitDispatch();
  assert.equal(h.posts.length, postsBeforeInvalidUrl);
  c.handleRemoveInvalidTaskUrls();
  assert.equal(c.dispatchForm.target, 'https://www.example.com:8443/login');

  // 绑定资产组后，合法范围 URL 不误报越界，越界 URL 精准移除，非法 URL 仍归独立告警而非越界
  c.dispatchForm.related_scope_id = 'scope-a';
  await c.onScopeChange('scope-a', { value: 'scope-a', label: '核心业务组' });
  c.dispatchForm.target = 'https://www.example.com:8443/login\nhttp://192.0.2.10:8080/x\nhttps://evil.org:8443/admin\nftp://www.example.com/pub';
  c.onTargetInput();
  assert.deepEqual(plain(c.invalidTaskUrls.value), ['ftp://www.example.com/pub']);
  assert.deepEqual(plain(c.clientScopeCheck.value.validTargets), [
    'https://www.example.com:8443/login',
    'http://192.0.2.10:8080/x',
  ]);
  assert.deepEqual(plain(c.clientScopeCheck.value.outOfScope), ['https://evil.org:8443/admin']);
  assert.equal(
    removeOutOfScopeTargets(c.dispatchForm.target, ['evil.org']),
    'https://www.example.com:8443/login\nhttp://192.0.2.10:8080/x\nftp://www.example.com/pub'
  );

  // IDN 国际化域名 URL 不应被误判为非法 URL
  assert.deepEqual(findInvalidTaskUrlTargets('https://münchen.de:8443/path\nhttps://中国.cn/index'), []);
});

test('Policy.vue 下发弹窗：预告按所选策略扣除排除端口，下发后提示未加入任务的 URL 站点', async () => {
  const policy = (exclude_ports) => ({ _id: 'pol-1', name: '标准扫描', policy: { ip_config: { port_scan: false, exclude_ports } } });
  const target = 'http://a.example.com:81/x\nhttp://a.example.com:82/y?token=1';
  const h = createPolicyDispatchHarness({ postResponse: { code: 200, data: { items: [
    { options: { seed_sites: ['http://a.example.com:81/x'], blocked_seed_sites: ['http://a.example.com:82/y?token=1'] } },
  ] } } });
  const c = h.context;

  c.openDispatchModal(policy('82'));
  c.dispatchForm.target = target;
  assert.equal(c.fanoutHint.value.text, describeTaskFanout(target, '82').text);
  assert.notEqual(c.fanoutHint.value.text, describeTaskFanout(target).text);
  await c.submitDispatch();
  assert.equal(h.posts.length, 1);
  assert.equal(h.notifications.length, 1);
  assert.deepEqual(h.errors, []);
  assert.equal(h.warnings.length, 1);
  assert.match(h.warnings[0], /1 个.*http:\/\/a\.example\.com:82\/y$/);

  c.openDispatchModal(policy(''));
  c.dispatchForm.target = target;
  assert.equal(c.fanoutHint.value.text, describeTaskFanout(target).text);
});
