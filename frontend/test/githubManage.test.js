import assert from 'node:assert/strict';
import fs from 'node:fs';
import test, { afterEach } from 'node:test';
import vm from 'node:vm';
import { computed, nextTick, reactive, ref, watch } from 'vue';
import { parse, compileScript } from 'vue/compiler-sfc';
import { i18n, setLocale } from '../src/i18n/index.js';
import zh from '../src/i18n/zh-CN.js';
import en from '../src/i18n/en-US.js';
import ru from '../src/i18n/ru-RU.js';
import { formatTaskStatus, formatTaskStatusColor, isGithubStageStatus } from '../src/constants/taskStatus.js';
import {
  applyDorkPreset,
  buildAutoScanName,
  buildGitCloneCmd,
  buildGithubWebSearchUrl,
  extractKeywordTerms,
  extractRepoSlugFromApiUrl,
  GITHUB_CHANNELS,
  GITHUB_CRON_PRESETS,
  GITHUB_DORK_PRESETS,
  GITHUB_INTENT_TEMPLATES,
  GITHUB_SCAN_PRESETS,
  hasExplicitFileOrLangQualifier,
  inferScanPreset,
  parseMultilineList,
  previewTemplateSubqueries,
  tokenizeCodeSnippet,
  validateGithubCodeQuery,
} from '../src/utils/githubHelpers.js';

const pageText = (...args) => i18n.global.t(...args);

afterEach(() => {
  setLocale('zh-CN');
});

function loadGithubManageContext(initial = {}) {
  const file = 'views/GithubManage.vue';
  const { descriptor } = parse(fs.readFileSync(new URL(`../src/${file}`, import.meta.url), 'utf8'));
  const { scriptSetupAst } = compileScript(descriptor, { id: file });
  let source = descriptor.scriptSetup.content;
  for (const node of [...scriptSetupAst].reverse()) {
    if (node.type === 'ImportDeclaration') {
      source = source.slice(0, node.start) + source.slice(node.end);
    }
  }
  const notices = [];
  const modalConfirmCalls = [];
  const context = vm.createContext({
    ref,
    reactive,
    computed,
    watch,
    nextTick,
    console,
    createVNode: (tag, props, children) => ({ tag, props, children }),
    defineOptions: () => {},
    useI18n: () => ({ t: pageText }),
    useRouter: () => ({ push() {} }),
    useRoute: () => ({ query: {} }),
    useGlobalPageSize: () => ref(10),
    onMounted: () => {},
    onActivated: () => {},
    onDeactivated: () => {},
    onUnmounted: () => {},
    TASK_STATUS_LABEL: { running: '进行中', waiting: '排队中', done: '已完成', stop: '已停止', error: '异常失败' },
    formatTaskStatus,
    formatTaskStatusColor,
    isGithubStageStatus,
    copyText: async () => {},
    GITHUB_BUILTIN_BUCKETS: [],
    GITHUB_CHANNELS,
    GITHUB_SCAN_PRESETS,
    GITHUB_DORK_PRESETS,
    GITHUB_INTENT_TEMPLATES,
    GITHUB_CRON_PRESETS,
    REDTEAM_TOOL_PRESETS: [],
    applyDorkPreset,
    buildAutoScanName,
    buildGithubWebSearchUrl,
    hasExplicitFileOrLangQualifier,
    inferScanPreset,
    previewTemplateSubqueries,
    validateGithubCodeQuery,
    parseMultilineList,
    extractRepoSlugFromApiUrl,
    toGithubWebUrl: u => u,
    buildGitCloneCmd,
    ExclamationCircleOutlined: {},
    WarningOutlined: {},
    request: {
      get: async () => ({ code: 200, data: {}, items: [], total: 0 }),
      post: async () => ({ code: 200, data: {} }),
    },
    message: {
      success: msg => notices.push({ type: 'success', msg }),
      warning: msg => notices.push({ type: 'warning', msg }),
      error: msg => notices.push({ type: 'error', msg }),
    },
    Modal: {
      confirm: cfg => modalConfirmCalls.push(cfg),
    },
    ...initial,
  });

  const exposed = vm.runInContext(
    `${source}
    ;({
      mainTab, activeTabDlp, activeTabTi, applyRouteTabQuery,
      formatGithubStatusColor, updateTriageStatus, handleIgnoreRepos,
      handleSchedulerRunNow, toolForm, submitToolModal, toggleToolPrerelease, toolTrackModeLabel, formatAssetBytes,
      hackerForm, submitHackerModal, confirmBatchItems,
      historyFilter, fetchHackersHistory, hackersConfig, saveHackersConfig,
      cveData, cveTotal, cveAllTotal, cvePagination, cveSearchForm, onCveSearch, fetchCveData, cveConfig, saveCveConfig,
      cvePocDrawerVisible, cvePocDrawerRecord, openCvePocDrawer,
      taskForm, taskModalVisible, taskAdvancedOpen, taskAdvancedSummary, openTaskAdd, quickScanShadowRepo, submitTaskModal, handleTaskRestart,
      schedulerForm, schedulerAdvancedOpen, schedulerCronCustom, handleSchedulerCronModeChange, openSchedulerAdd, openSchedulerEdit, submitSchedulerModal,
      applyScanPreset,
      goToGithubTokenConfig, goToNucleiSearch,
      tokenStatus, fetchTokenStatus, tokenPillLabel,
      findingDetailRecord, openFindingDetailDrawer, findingRawContent, fetchFindingRawContent,
      findingExtractedCandidates, selectedExtractedAssets, createReconTaskFromFinding,
      findingsSearchForm, buildFindingsQueryParams,
      findingsData, schedulerData, taskData, findingsSelectedRowKeys
    });`,
    context
  );
  return { exposed, context, notices, modalConfirmCalls, descriptor };
}

test('githubHelpers 准确提取关键字并高亮敏感凭证与内网地址', () => {
  assert.deepEqual(extractKeywordTerms('org:acme "corp.example" password OR secret'), ['corp.example', 'password', 'secret']);

  const snippet = 'const url = "https://10.10.1.5:8080/api";\nconst password = "db_secret_value";\nconst site = "corp.example";';
  const lines = tokenizeCodeSnippet(snippet, '"corp.example"');
  assert.equal(lines.length, 3);
  assert.ok(lines[0].tokens.some(t => t.kind === 'network' && t.text.includes('10.10.1.5:8080')));
  assert.ok(lines[1].tokens.some(t => t.kind === 'secret' && t.text.includes('password')));
  assert.ok(lines[2].tokens.some(t => t.kind === 'keyword' && t.text === 'corp.example'));

  assert.equal(
    applyDorkPreset('acme.com', GITHUB_DORK_PRESETS[0]),
    '"acme.com" password'
  );
  // All 5 Dork presets must pass GitHub REST /search/code syntax validation
  for (const preset of GITHUB_DORK_PRESETS) {
    const filled = applyDorkPreset('acme.com', preset);
    assert.equal(validateGithubCodeQuery(filled).valid, true, `Preset ${preset.id} invalid: ${filled}`);
  }
  assert.equal(validateGithubCodeQuery('"acme.com" (password OR secret)').code, 'parentheses');
  assert.equal(validateGithubCodeQuery('"acme.com" password OR secret').code, 'or_operator');
  assert.equal(validateGithubCodeQuery('/AKIA[0-9A-Z]{16}/ org:acme').code, 'regex');
  assert.equal(validateGithubCodeQuery('content:secret "acme.com"').code, 'unsupported_qualifier');
  assert.equal(validateGithubCodeQuery('is:archived "acme.com"').code, 'unsupported_qualifier');
  assert.equal(validateGithubCodeQuery('a AND b AND c AND d AND e AND f AND g').code, 'too_many_operators');
  assert.equal(validateGithubCodeQuery('org:acme language:python').code, 'missing_term');
  assert.equal(validateGithubCodeQuery('filename:.env').code, 'missing_term');
  assert.equal(validateGithubCodeQuery('org:acme filename:.env').valid, true);
  assert.equal(validateGithubCodeQuery('repo:acme/app extension:tfvars').valid, true);
  assert.equal(validateGithubCodeQuery('"getPassword()" secret').valid, true);
  assert.equal(validateGithubCodeQuery('"/AKIA[0-9A-Z]{16}/" secret').valid, true);
  assert.equal(validateGithubCodeQuery('/etc/passwd corp.example').valid, true);
  assert.equal(validateGithubCodeQuery('https://corp.example.com jdbc:mysql').valid, true);
  assert.equal(
    buildGithubWebSearchUrl('"acme.com" /AKIA[0-9]{16}/'),
    'https://github.com/search?type=code&q=%22acme.com%22%20%2FAKIA%5B0-9%5D%7B16%7D%2F'
  );
  assert.equal(hasExplicitFileOrLangQualifier('"acme.com" filename:.env'), true);
  assert.equal(hasExplicitFileOrLangQualifier('"language:python" secret'), false);
  assert.deepEqual(extractKeywordTerms('org:acme https://corp.example.com jdbc:mysql'), ['https://corp.example.com', 'jdbc:mysql']);

  assert.deepEqual(parseMultilineList('a/b\nhttps://github.com/c/d, a/b'), ['a/b', 'https://github.com/c/d']);
  assert.equal(extractRepoSlugFromApiUrl('https://api.github.com/repos/chaitin/xray'), 'chaitin/xray');
  assert.equal(buildGitCloneCmd('https://api.github.com/repos/chaitin/xray'), 'git clone https://github.com/chaitin/xray.git');
});

test('GitHub 扫描阶段状态遵循三语统一状态口径且保持 port_scan 原颜色契约', () => {
  assert.equal(isGithubStageStatus('search'), true);
  assert.equal(isGithubStageStatus('fetch content-32'), true);
  assert.equal(formatTaskStatus('search'), '进行中 · GitHub 检索');
  assert.equal(formatTaskStatus('fetch content-32'), '进行中 · 拉取匹配内容 (32)');

  setLocale('en-US');
  assert.equal(formatTaskStatus('search'), 'In progress · GitHub search');
  assert.equal(formatTaskStatus('fetch content-32'), 'In progress · Fetching content (32)');

  setLocale('ru-RU');
  assert.equal(formatTaskStatus('search'), 'Выполняется · Поиск GitHub');
  assert.equal(formatTaskStatus('fetch content-32'), 'Выполняется · Загрузка содержимого (32)');
  assert.equal(formatTaskStatusColor('port_scan'), 'default');
});

test('GithubManage 默认落在代码泄露总览并支持深链定位、阶段色标与新增动作', async () => {
  const postCalls = [];
  const pushCalls = [];
  const { exposed, modalConfirmCalls } = loadGithubManageContext({
    useRouter: () => ({ push: target => pushCalls.push(JSON.parse(JSON.stringify(target))) }),
    request: {
      get: async () => ({ code: 200, data: { items: [], total: 0 }, items: [], total: 0 }),
      post: async (url, payload) => {
        postCalls.push({ url, payload: JSON.parse(JSON.stringify(payload)) });
        return { code: 200, data: { msg: 'ok' } };
      },
    },
  });

  assert.equal(exposed.mainTab.value, 'dlp');
  assert.equal(exposed.activeTabDlp.value, 'findings');

  exposed.applyRouteTabQuery('cve_history');
  assert.equal(exposed.mainTab.value, 'ti');
  assert.equal(exposed.activeTabTi.value, 'cve_history');

  exposed.applyRouteTabQuery('scheduler');
  assert.equal(exposed.mainTab.value, 'dlp');
  assert.equal(exposed.activeTabDlp.value, 'scheduler');

  assert.equal(exposed.formatGithubStatusColor('search'), 'processing');
  assert.equal(exposed.formatGithubStatusColor('fetch content-12'), 'processing');
  assert.equal(exposed.formatGithubStatusColor('stop'), 'default');
  assert.equal(exposed.formatGithubStatusColor('error'), 'error');

  await exposed.updateTriageStatus(['h1', 'h1'], 'confirmed', 'verified');
  await exposed.handleIgnoreRepos('add', ['owner/noisy']);
  await exposed.handleSchedulerRunNow(['sched-1']);

  exposed.toolForm.repo_url = 'projectdiscovery/nuclei\nchaitin/xray';
  await exposed.submitToolModal();

  exposed.hackerForm.github_id = 'knownsec\nprojectdiscovery';
  await exposed.submitHackerModal();

  assert.deepEqual(
    postCalls.map(c => c.url),
    [
      '/github_result/triage/',
      '/github_result/ignored_repos/',
      '/github_scheduler/run/',
      '/github_threat/tools_target',
      '/github_threat/hackers_target',
    ]
  );
  assert.deepEqual(postCalls[0].payload, { hash_md5s: ['h1'], triage_status: 'confirmed', note: 'verified' });
  assert.deepEqual(postCalls[3].payload, { repo_urls: ['projectdiscovery/nuclei', 'chaitin/xray'] });
  assert.deepEqual(postCalls[4].payload, { github_ids: ['knownsec', 'projectdiscovery'] });

  exposed.confirmBatchItems({ actionLabel: '删除', items: ['repo-a', 'repo-b'], danger: true, onOk: () => {} });
  assert.equal(modalConfirmCalls.length, 1);
  assert.match(JSON.stringify(modalConfirmCalls[0].content), /repo-a/);
  assert.match(JSON.stringify(modalConfirmCalls[0].content), /repo-b/);

  exposed.goToGithubTokenConfig();
  exposed.goToNucleiSearch('CVE-2026-0001');
  assert.deepEqual(pushCalls, [
    { path: '/systemSettings', query: { tab: 'api_config', focus: 'github_token' } },
    { path: '/pocList', query: { tab: 'nuclei', search: 'CVE-2026-0001' } },
  ]);
});

test('GithubManage 任务/策略提交校验非法语法、透传 use_builtin_rules 并在重跑时兼容旧语法', async () => {
  const postCalls = [];
  const { exposed, notices } = loadGithubManageContext({
    request: {
      get: async () => ({ code: 200, data: { items: [], total: 0 }, items: [], total: 0 }),
      post: async (url, payload) => {
        postCalls.push({ url, payload: JSON.parse(JSON.stringify(payload)) });
        return { code: 200, data: {} };
      },
    },
  });

  // 1. Invalid parentheses blocked before sending HTTP request (in Custom Dork preset)
  exposed.openTaskAdd();
  exposed.applyScanPreset(exposed.taskForm, 'dork');
  exposed.taskForm.name = 'invalid-task';
  exposed.taskForm.keyword = '"acme.com" (password OR secret)';
  await exposed.submitTaskModal();
  assert.equal(postCalls.length, 0);
  assert.ok(notices.some(n => n.type === 'warning' && n.msg.includes('括号')));

  // 2. Valid task sends use_builtin_rules=false and enable_size_sharding=true
  exposed.taskForm.keyword = '"acme.com" password';
  exposed.taskForm.use_builtin_rules = false;
  exposed.taskForm.enable_size_sharding = true;
  await exposed.submitTaskModal();
  assert.equal(postCalls.length, 1);
  assert.deepEqual(postCalls[0], {
    url: '/github_task/',
    payload: {
      name: 'invalid-task',
      keyword: '"acme.com" password',
      use_builtin_rules: false,
      enable_size_sharding: true,
    },
  });

  // 3. Scheduler edit preserves use_builtin_rules & enable_size_sharding and submits update
  exposed.openSchedulerEdit({
    _id: 'sched-9',
    name: 'p1',
    keyword: '"acme.com" jdbc',
    cron: '0 */6 * * *',
    use_builtin_rules: false,
    enable_size_sharding: true,
  });
  assert.equal(exposed.schedulerForm.use_builtin_rules, false);
  assert.equal(exposed.schedulerForm.enable_size_sharding, true);
  await exposed.submitSchedulerModal();
  assert.equal(postCalls[1].url, '/github_scheduler/update/');
  assert.equal(postCalls[1].payload.use_builtin_rules, false);
  assert.equal(postCalls[1].payload.enable_size_sharding, true);

  // 4. Legacy task restart passes skip_syntax_check=true
  await exposed.handleTaskRestart({
    name: 'legacy',
    keyword: '"acme.com" (password OR token)',
    use_builtin_rules: true,
    enable_size_sharding: false,
  });
  assert.deepEqual(postCalls[2], {
    url: '/github_task/',
    payload: {
      name: 'legacy',
      keyword: '"acme.com" (password OR token)',
      use_builtin_rules: true,
      enable_size_sharding: false,
      skip_syntax_check: true,
    },
  });
});

test('GithubManage 支持多 Token 池 Code Search 配额展示与按需拉取完整源码', async () => {
  const getCalls = [];
  const { exposed } = loadGithubManageContext({
    request: {
      get: async (url, cfg) => {
        getCalls.push({ url, params: cfg?.params });
        if (url === '/github_threat/token_status') {
          return {
            code: 200,
            data: {
              status: 'valid',
              msg: 'ok',
              pool_size: 2,
              healthy_count: 2,
              core: { remaining: 9800, limit: 10000 },
              search: { remaining: 58, limit: 60 },
              code_search: { remaining: 19, limit: 20 },
              tokens: [
                { mask: 'ghp_1111****aaaa', status: 'valid', code_search: { remaining: 10, limit: 10 }, core: { remaining: 4900, limit: 5000 } },
                { mask: 'ghp_2222****bbbb', status: 'valid', code_search: { remaining: 9, limit: 10 }, core: { remaining: 4900, limit: 5000 } },
              ],
            },
          };
        }
        if (url === '/github_result/raw_content/') {
          return {
            code: 200,
            data: {
              content: 'DB_HOST=192.0.2.10\nDB_PASS=demo\n',
              size: 32,
              truncated: false,
              commits: [{ sha: 'abcdef1234567', short_sha: 'abcdef1', message: 'add config', author: 'dev', date: '2026-11-26', html_url: 'https://github.com/acme/app/commit/abcdef1' }],
            },
          };
        }
        return { code: 200, data: {}, items: [], total: 0 };
      },
      post: async () => ({ code: 200, data: {} }),
    },
  });

  await exposed.fetchTokenStatus();
  assert.equal(exposed.tokenStatus.pool_size, 2);
  assert.equal(exposed.tokenStatus.code_search.remaining, 19);
  assert.match(exposed.tokenPillLabel.value, /池 2\/2/);
  assert.match(exposed.tokenPillLabel.value, /Code 19\/20/);

  exposed.openFindingDetailDrawer({ hash_md5: 'h-demo', repo_full_name: 'acme/app', path: '.env', human_content: 'DB_HOST=192.0.2.10', keyword: '192.0.2.10' });
  await exposed.fetchFindingRawContent();
  assert.equal(exposed.findingRawContent.loaded, true);
  assert.match(exposed.findingRawContent.content, /DB_PASS=demo/);
  assert.equal(exposed.findingRawContent.commits.length, 1);
  assert.equal(getCalls.some(c => c.url === '/github_result/raw_content/' && c.params?.hash_md5 === 'h-demo'), true);
});

test('GithubManage 支持模板组拆包、风险筛选与泄露资产一键建探测任务', async () => {
  const postCalls = [];
  const { exposed } = loadGithubManageContext({
    request: {
      get: async () => ({ code: 200, data: { items: [], total: 0 }, items: [], total: 0 }),
      post: async (url, payload) => {
        postCalls.push({ url, payload: JSON.parse(JSON.stringify(payload)) });
        return { code: 200, data: {} };
      },
    },
  });

  // 1. Helper: previewTemplateSubqueries
  const preview = previewTemplateSubqueries('acme.example', ['creds', 'cloud_aksk']);
  assert.equal(preview.length, 5);
  assert.equal(preview[0], '"acme.example" password');

  // 2. Template mode + push_min_risk + exclude_keywords
  exposed.openSchedulerAdd();
  exposed.schedulerForm.query_mode = 'template';
  exposed.schedulerForm.target_expr = 'acme.example';
  exposed.schedulerForm.name = 'ACME 主资产-GitHub';
  exposed.schedulerForm.push_min_risk = 'high';
  exposed.schedulerForm.exclude_keywords_text = 'mock/, fixture';
  await exposed.submitSchedulerModal();
  assert.equal(postCalls[0].url, '/github_scheduler/');
  assert.equal(postCalls[0].payload.query_mode, 'template');
  assert.equal(postCalls[0].payload.push_min_risk, 'high');
  assert.deepEqual(postCalls[0].payload.exclude_keywords, ['mock/', 'fixture']);
  assert.equal('scope_id' in postCalls[0].payload, false);

  // 3. Risk filter & sort query params
  exposed.findingsSearchForm.risk_level = 'high';
  exposed.findingsSearchForm.sort_by = 'risk';
  const params = exposed.buildFindingsQueryParams();
  assert.equal(params.risk_level, 'high');
  assert.equal(params.sort_by, 'risk');

  // 4. Reverse flow: create ARL recon task from extracted leaked assets
  exposed.openFindingDetailDrawer({
    hash_md5: 'h-leak-1',
    repo_full_name: 'acme/internal',
    path: '.env',
    human_content: 'HOST=dev.acme.example',
    keyword: 'acme.example',
    extracted_assets: { domains: ['dev.acme.example'], ips: ['192.0.2.44'], urls: [] },
  });
  assert.equal(exposed.findingExtractedCandidates.value.length, 2);
  exposed.selectedExtractedAssets.value = ['dev.acme.example', '192.0.2.44'];
  await exposed.createReconTaskFromFinding();
  assert.equal(postCalls[1].url, '/task/');
  assert.equal(postCalls[1].payload.target, 'dev.acme.example 192.0.2.44');
});

test('GithubManage 支持多通道勾选、非 Code 通道语法放行、通道筛选与影子仓库一键深扫', async () => {
  const postCalls = [];
  const { exposed } = loadGithubManageContext({
    request: {
      get: async () => ({ code: 200, data: { items: [], total: 0 }, items: [], total: 0 }),
      post: async (url, payload) => {
        postCalls.push({ url, payload: JSON.parse(JSON.stringify(payload)) });
        return { code: 200, data: {} };
      },
    },
  });

  assert.deepEqual(GITHUB_CHANNELS.map(c => c.id), ['code', 'commit', 'issue', 'repo', 'gist']);

  // 1. Commit-only task bypasses /search/code qualifier validation (e.g. author-email:)
  exposed.openTaskAdd();
  exposed.applyScanPreset(exposed.taskForm, 'dork');
  exposed.taskForm.name = 'commit-email-pivot';
  exposed.taskForm.channels = ['commit'];
  exposed.taskForm.keyword = 'author-email:@acme.example';
  await exposed.submitTaskModal();
  assert.equal(postCalls.length, 1);
  assert.equal(postCalls[0].url, '/github_task/');
  assert.deepEqual(postCalls[0].payload.channels, ['commit']);

  // 2. Multi-channel scheduler persists selected channels
  exposed.openSchedulerAdd();
  exposed.applyScanPreset(exposed.schedulerForm, 'dork');
  exposed.schedulerForm.name = 'multi-channel-policy';
  exposed.schedulerForm.keyword = '"acme.example"';
  exposed.schedulerForm.cron = '0 */6 * * *';
  exposed.schedulerForm.channels = ['code', 'commit', 'repo'];
  await exposed.submitSchedulerModal();
  assert.equal(postCalls[1].url, '/github_scheduler/');
  assert.deepEqual(postCalls[1].payload.channels, ['code', 'commit', 'repo']);

  // 3. Triage Inbox channel filter
  exposed.findingsSearchForm.channel = 'commit';
  const params = exposed.buildFindingsQueryParams();
  assert.equal(params.channel, 'commit');

  // 4. Shadow repository one-click deep scan pre-fills template task with repo:<slug>
  exposed.quickScanShadowRepo('alice/acme-shadow');
  assert.equal(exposed.taskModalVisible.value, true);
  assert.equal(exposed.taskForm.query_mode, 'template');
  assert.equal(exposed.taskForm.target_expr, 'repo:alice/acme-shadow');
  assert.deepEqual([...exposed.taskForm.channels], ['code']);
  assert.deepEqual([...exposed.taskForm.intent_templates], ['creds', 'cloud_aksk', 'db_dsn', 'sensitive_files']);
});

test('GithubManage 支持 Phase 4 威胁情报雷达（CVE 过滤与 PoC 抽屉、工具预发布切换、研究员多维追踪与事件筛选）', async () => {
  const getCalls = [];
  const postCalls = [];
  const { exposed } = loadGithubManageContext({
    request: {
      get: async (url, cfg) => {
        getCalls.push({ url, params: cfg?.params });
        return { code: 200, data: [], items: [], total: 0 };
      },
      post: async (url, payload) => {
        postCalls.push({ url, payload: JSON.parse(JSON.stringify(payload)) });
        return { code: 200, data: {} };
      },
    },
  });

  // 1. CVE server-side filtering & activity sorting + aggregated PoC drawer + push filter config
  const cveSample = {
    cve_name: 'CVE-2024-88888',
    severity: 'critical',
    asset_matched_tags: ['Nginx'],
    poc_repos: [{ full_name: 'a/b' }, { full_name: 'c/d' }],
    desc: 'Nginx RCE',
  };
  exposed.cvePagination.current = 3;
  exposed.cveSearchForm.severity = 'critical';
  exposed.cveSearchForm.onlyAssetMatched = true;
  exposed.onCveSearch();
  await Promise.resolve();
  assert.equal(exposed.cvePagination.current, 1);
  assert.equal(
    getCalls.some(
      c =>
        c.url === '/github_threat/cve_history' &&
        c.params?.page === 1 &&
        c.params?.sort_by === 'active' &&
        c.params?.severity === 'critical' &&
        c.params?.asset_matched === 'true'
    ),
    true
  );

  exposed.cveData.value = [cveSample];
  exposed.openCvePocDrawer(exposed.cveData.value[0]);
  assert.equal(exposed.cvePocDrawerVisible.value, true);
  assert.equal(exposed.cvePocDrawerRecord.value.poc_repos.length, 2);

  exposed.cveConfig.enabled = true;
  exposed.cveConfig.min_severity = 'high';
  exposed.cveConfig.watch_keywords_text = 'nginx, spring';
  exposed.cveConfig.only_asset_matched = true;
  await exposed.saveCveConfig();
  assert.equal(postCalls[0].url, '/github_threat/cve_config');
  assert.equal(postCalls[0].payload.min_severity, 'high');
  assert.deepEqual(postCalls[0].payload.watch_keywords, ['nginx', 'spring']);
  assert.equal(postCalls[0].payload.only_asset_matched, true);

  // 2. Tools prerelease toggle, add modal prerelease flag, track_mode label & asset bytes formatter
  const toolRec = { repo_url: 'https://api.github.com/repos/acme/rel-tool', include_prerelease: false };
  await exposed.toggleToolPrerelease(toolRec, true);
  assert.equal(toolRec.include_prerelease, true);
  assert.deepEqual(postCalls[1], {
    url: '/github_threat/tools_target/update',
    payload: { repo_url: 'https://api.github.com/repos/acme/rel-tool', include_prerelease: true },
  });
  assert.equal(exposed.toolTrackModeLabel('commit'), 'Commit');
  assert.equal(exposed.formatAssetBytes(2 * 1024 * 1024), '2.0 MB');

  // 3. Researchers tracking dimensions & history event_type filter
  exposed.hackersConfig.track_repos = true;
  exposed.hackersConfig.track_stars = true;
  exposed.hackersConfig.track_gists = true;
  await exposed.saveHackersConfig();
  assert.equal(postCalls[2].url, '/github_threat/hackers_config');
  assert.equal(postCalls[2].payload.track_stars, true);
  assert.equal(postCalls[2].payload.track_gists, true);

  exposed.historyFilter.github_id = 'researcher1';
  exposed.historyFilter.event_type = 'star';
  await exposed.fetchHackersHistory();
  assert.equal(
    getCalls.some(c => c.url === '/github_threat/hackers_history' && c.params?.event_type === 'star' && c.params?.github_id === 'researcher1'),
    true
  );
});

test('GithubManage 场景化极简弹窗支持 3 档一键切换、自动命名、频率快捷选择与高级设置摘要', async () => {
  const getCalls = [];
  const postCalls = [];
  const { exposed, descriptor } = loadGithubManageContext({
    request: {
      get: async (url, cfg) => {
        getCalls.push({ url, params: cfg?.params });
        return { code: 200, data: { items: [], total: 0 }, items: [], total: 0 };
      },
      post: async (url, payload) => {
        postCalls.push({ url, payload: JSON.parse(JSON.stringify(payload)) });
        return { code: 200, data: {} };
      },
    },
  });

  // Template no longer renders asset-scope dropdown
  assert.equal(descriptor.template.content.includes('gh-scope-quick-select'), false);
  assert.equal(descriptor.template.content.includes('githubImportFromScope'), false);

  // 1. Default Quick Creds preset: enter ONLY target_expr, leave name blank -> auto-named submission
  exposed.openTaskAdd();
  assert.equal(exposed.taskForm.scan_preset, 'quick');
  assert.equal(exposed.taskForm.query_mode, 'template');
  assert.equal(exposed.taskAdvancedOpen.value, false);
  assert.match(exposed.taskAdvancedSummary.value, /自动命名/);
  exposed.taskForm.target_expr = 'corp.example';
  await exposed.submitTaskModal();
  assert.equal(postCalls[0].url, '/github_task/');
  assert.equal(postCalls[0].payload.name, 'corp.example-凭据快查');
  assert.equal(postCalls[0].payload.query_mode, 'template');
  assert.deepEqual(postCalls[0].payload.intent_templates, ['creds', 'cloud_aksk', 'sensitive_files']);

  // 2. Switching Quick -> Deep -> Dork carries target smoothly and selects all 5 channels/templates in Deep
  exposed.applyScanPreset(exposed.taskForm, 'deep');
  assert.equal(exposed.taskForm.channels.length, 5);
  assert.equal(exposed.taskForm.intent_templates.length, 5);
  assert.equal(exposed.taskForm.target_expr, 'corp.example');
  exposed.applyScanPreset(exposed.taskForm, 'dork');
  assert.equal(exposed.taskForm.query_mode, 'raw');
  assert.equal(exposed.taskForm.keyword, 'corp.example');

  // 3. Scheduler modal defaults to Quick preset + medium push risk + preset cron; edit infers preset & opens advanced if customized
  exposed.openSchedulerAdd();
  assert.equal(exposed.schedulerForm.scan_preset, 'quick');
  assert.equal(exposed.schedulerForm.push_min_risk, 'medium');
  assert.equal(exposed.schedulerCronCustom.value, false);
  exposed.handleSchedulerCronModeChange('custom');
  assert.equal(exposed.schedulerCronCustom.value, true);
  exposed.schedulerForm.target_expr = 'org:acme';
  await exposed.submitSchedulerModal();
  assert.equal(postCalls[1].url, '/github_scheduler/');
  assert.equal(postCalls[1].payload.name, 'org:acme-凭据快查');

  exposed.openSchedulerEdit({
    _id: 's-edit-1',
    name: '深度策略',
    query_mode: 'template',
    target_expr: 'acme.example',
    channels: ['code', 'commit', 'repo'],
    intent_templates: ['creds'],
    exclude_keywords: ['test/'],
    cron: '15 */8 * * *',
  });
  assert.equal(exposed.schedulerForm.scan_preset, 'deep');
  assert.equal(exposed.schedulerCronCustom.value, true);
  assert.equal(exposed.schedulerAdvancedOpen.value, true);
  assert.equal(getCalls.some(c => c.url === '/asset_scope/'), false);
});

test('GithubManage 与 GithubCodeReader 引用的所有 pages.* 键值在三语语言包中均存在且模板无裸中文', () => {
  for (const rel of ['../src/components/github/GithubCodeReader.vue', '../src/views/GithubManage.vue']) {
    const content = fs.readFileSync(new URL(rel, import.meta.url), 'utf8');
    const { descriptor } = parse(content);
    const templateStr = descriptor.template.content.replace(/<!--[\s\S]*?-->/g, '');
    assert.doesNotMatch(templateStr, /\p{Script=Han}/u, `Bare Chinese found in ${rel}`);
    const matches = [...content.matchAll(/pageText\(['"]([^'"]+)['"]/g)].map(m => m[1]);
    for (const key of matches) {
      const segs = key.split('.');
      for (const bundle of [zh, en, ru]) {
        const val = segs.reduce((acc, k) => acc?.[k], bundle);
        assert.equal(typeof val, 'string', `Missing key ${key} referenced by ${rel}`);
      }
    }
  }
});
