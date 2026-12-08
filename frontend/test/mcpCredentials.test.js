import assert from 'node:assert/strict';
import fs from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';
import os from 'node:os';
import path from 'node:path';
import { spawnSync } from 'node:child_process';
import { computed, reactive, ref } from 'vue';
import { parse, compileScript } from 'vue/compiler-sfc';
import {
  isCompleteMcpKey,
  resolveMcpCredential,
  createStdioServerConfig,
  buildClientConfigSnippet,
  evaluateToolAccess,
  summarizeToolCapabilities,
  extractAuditPivot,
} from '../src/utils/mcpCredentials.js';

const key = `arl_mcp_${'a'.repeat(32)}`;
const { descriptor } = parse(fs.readFileSync(new URL('../src/views/McpCenter.vue', import.meta.url), 'utf8'));
const { scriptSetupAst } = compileScript(descriptor, { id: 'McpCenter' });
const bindings = {};
for (const node of scriptSetupAst) {
  if (node.type !== 'VariableDeclaration') continue;
  for (const item of node.declarations) {
    if (item.id.type === 'Identifier' && item.init) {
      bindings[item.id.name] = descriptor.scriptSetup.content.slice(item.init.start, item.init.end);
    }
  }
}

function setup() {
  const requests = [];
  const notices = [];
  const context = vm.createContext({
    computed, resolveMcpCredential, createStdioServerConfig,
    selectedKeyId: ref('fixture'), keySecrets: reactive({}), mcpMode: ref('sse'),
    activeKeyOptions: ref([{ id: 'fixture', key_prefix: key.slice(0, 12) + '...' }]),
    localStorage: { getItem: () => 'fixture-session', setItem: () => assert.fail('Do not persist keys') },
    window: { location: { protocol: 'https:', host: 'example.test' } },
    message: { warning: value => notices.push(value), error: () => {}, success: () => {} },
    pageText: value => value, copyText: async value => requests.push({ copied: value }),
    isDownloadingScript: ref(false),
    fetch: async (url, options) => { requests.push({ url, options }); return { ok: false }; },
    newKeyForm: reactive({ name: 'fixture' }), isCreatingKey: ref(false),
    createKeyModalVisible: ref(true), createdKeyPlaintext: ref(''), keySuccessModalVisible: ref(false),
    request: { post: async () => ({ data: { code: 200, data: { id: 'fixture', raw_key: key } } }) },
    fetchKeys: async () => {},
  });
  for (const name of ['currentTokenValue', 'configSnippet', 'handleCopySnippet', 'handleDownloadScript', 'handleCreateKeySubmit']) {
    vm.runInContext(`globalThis.${name} = ${bindings[name]}`, context);
  }
  return { context, requests, notices };
}

test('masked keys and absent plaintext never become authentication credentials', () => {
  assert.equal(isCompleteMcpKey(key), true);
  assert.equal(isCompleteMcpKey(key.slice(0, 12) + '...'), false);
  assert.equal(resolveMcpCredential('fixture', 'session', {}), '');
  assert.equal(resolveMcpCredential('fixture', 'session', { fixture: key }), key);
  assert.equal(resolveMcpCredential('current_session', 'session', {}), 'session');
});

test('newly created plaintext is used by the generated SSE configuration', async () => {
  const { context } = setup();
  await context.handleCreateKeySubmit();
  assert.equal(context.currentTokenValue.value, key);
  const config = JSON.parse(context.configSnippet.value);
  assert.equal(config.mcpServers['arl-next'].headers.Authorization, `Bearer ${key}`);
});

test('existing keys require plaintext before copy or download', async () => {
  const { context, requests, notices } = setup();
  await context.handleCopySnippet();
  await context.handleDownloadScript();
  assert.equal(requests.length, 0);
  assert.equal(notices.length, 2);
  context.keySecrets.fixture = key;
  await context.handleCopySnippet();
  assert.equal(JSON.parse(requests[0].copied).mcpServers['arl-next'].headers.Authorization, `Bearer ${key}`);
});

test('script export sends the full dedicated key in the POST body only', async () => {
  const { context, requests } = setup();
  context.keySecrets.fixture = key;
  await context.handleDownloadScript();
  const { url, options } = requests[0];
  assert.equal(url, '/api/mcp/export_server');
  assert.equal(options.method, 'POST');
  assert.equal(options.headers.Token, 'fixture-session');
  assert.equal(JSON.parse(options.body).raw_key, key);
  assert.equal(url.includes(key), false);
});

test('session script export preserves account credential behavior', async () => {
  const { context, requests } = setup();
  context.selectedKeyId.value = 'current_session';
  await context.handleDownloadScript();
  assert.equal(Object.hasOwn(JSON.parse(requests[0].options.body), 'raw_key'), false);
  assert.equal(requests[0].options.headers.Token, 'fixture-session');
});


test('Stdio starts without shell expansion, including a home path with spaces', () => {
  const directory = fs.mkdtempSync(path.join(os.homedir(), '.arl-stdio-test-'));
  try {
    const script = path.join(directory, 'fixture script.py');
    fs.writeFileSync(script, "print('stdio-fixture-ready')\n");
    const config = createStdioServerConfig(`~/${path.basename(directory)}/fixture script.py`);
    const result = spawnSync(config.command, config.args, { encoding: 'utf8', timeout: 5000 });
    assert.equal(result.status, 0, result.stderr);
    assert.equal(result.stdout.trim(), 'stdio-fixture-ready');
  } finally {
    fs.rmSync(directory, { recursive: true });
  }
});

test('buildClientConfigSnippet generates client-tailored SSE, Claude Code CLI, and custom Stdio snippets', () => {
  const cliSse = buildClientConfigSnippet({
    client: 'claude_code',
    mode: 'sse',
    host: 'https://arl.example.test:5173',
    token: key,
  });
  assert.match(cliSse, /^claude mcp add -s user --transport sse arl-next /);
  assert.ok(cliSse.includes(`Bearer ${key}`));

  const cliStdio = buildClientConfigSnippet({
    client: 'claude_code',
    mode: 'stdio',
    scriptPath: '~/tools/arl_mcp.py',
    pythonBin: 'python',
  });
  assert.match(cliStdio, /^claude mcp add -s user arl-next -- python -c /);
  assert.ok(cliStdio.includes('~/tools/arl_mcp.py'));

  const cliHttp = buildClientConfigSnippet({
    client: 'claude_code',
    mode: 'http',
    host: 'https://arl.example.test:5173',
    token: key,
  });
  assert.match(cliHttp, /^claude mcp add -s user --transport http arl-next /);
  assert.ok(cliHttp.includes('https://arl.example.test:5173/mcp'));
  assert.ok(cliHttp.includes(`Bearer ${key}`));

  const artexHttp = buildClientConfigSnippet({
    client: 'artex',
    mode: 'http',
    host: 'https://arl.example.test:5173/',
    token: key,
  });
  assert.ok(artexHttp.includes('传输方式 (transport): http'));
  assert.ok(artexHttp.includes('远程 URL (url): https://arl.example.test:5173/mcp'));
  assert.ok(artexHttp.includes(`Authorization=Bearer ${key}`));
  // Ensure no comment line carries '=' that would poison ARTEX parseEnv()
  for (const line of artexHttp.split('\n')) {
    if (line.trim().startsWith('#')) assert.equal(line.includes('='), false, line);
  }

  const artexStdio = buildClientConfigSnippet({
    client: 'artex',
    mode: 'stdio',
    host: 'https://arl.example.test:5173',
    token: key,
    scriptPath: '/opt/tools/arl_mcp.py',
  });
  assert.ok(artexStdio.includes('传输方式 (transport): stdio'));
  assert.ok(artexStdio.includes('参数 (args，路径请勿含空格): /opt/tools/arl_mcp.py'));
  assert.equal(artexStdio.includes('-c '), false);
  assert.equal(artexStdio.includes('ARL_CA_BUNDLE=/绝对路径/arl.crt'), false);
  for (const line of artexStdio.split('\n')) {
    if (line.trim().startsWith('#')) assert.equal(line.includes('='), false, line);
  }

  const artexStdioSpaces = buildClientConfigSnippet({
    client: 'artex',
    mode: 'stdio',
    host: 'https://arl.example.test:5173',
    token: key,
    scriptPath: '/Users/me/My Scripts/arl_mcp.py',
  });
  assert.ok(artexStdioSpaces.includes('不含空格'));

  const sdkEnv = buildClientConfigSnippet({
    client: 'sdk_env',
    host: 'https://arl.example.test:5173/',
    token: key,
  });
  assert.ok(sdkEnv.includes('ARL_HOST=https://arl.example.test:5173'));
  assert.ok(sdkEnv.includes(`ARL_TOKEN=${key}`));
  assert.ok(sdkEnv.includes('MCP_HTTP_URL=https://arl.example.test:5173/mcp'));
});

test('evaluateToolAccess computes effective availability across global switches and key scopes', () => {
  const switches = {
    get_asset_profile: true,
    get_attack_surface_summary: true,
    get_enterprise_profile: true,
    list_enterprises: true,
    search_assets: false,
    get_task_status: true,
    list_tasks: true,
    list_asset_groups: true,
    list_policies: true,
    create_scan_task: true,
    stop_scan_task: false,
  };
  const roMatrix = Object.fromEntries(
    evaluateToolAccess({ toolSwitches: switches, keyScopes: ['asset:read'], isSessionToken: false })
      .map(item => [item.name, item])
  );
  assert.equal(roMatrix.get_asset_profile.allowed, true);
  assert.equal(roMatrix.get_attack_surface_summary.allowed, true);
  assert.equal(roMatrix.list_enterprises.allowed, true);
  assert.equal(roMatrix.list_tasks.allowed, true);
  assert.equal(roMatrix.list_asset_groups.allowed, true);
  assert.equal(roMatrix.list_policies.allowed, true);
  assert.equal(roMatrix.search_assets.reason, 'policy_disabled');
  assert.equal(roMatrix.create_scan_task.reason, 'missing_scope');
  assert.equal(roMatrix.stop_scan_task.reason, 'policy_disabled');

  const dispatchMatrix = Object.fromEntries(
    evaluateToolAccess({ toolSwitches: switches, keyScopes: ['asset:read', 'task:dispatch'], isSessionToken: false })
      .map(item => [item.name, item])
  );
  assert.equal(dispatchMatrix.create_scan_task.allowed, true);
  assert.equal(dispatchMatrix.stop_scan_task.allowed, false);

  const roSummary = summarizeToolCapabilities(Object.values(roMatrix));
  assert.equal(roSummary.readAllowed, 8);
  assert.equal(roSummary.readTotal, 9);
  assert.equal(roSummary.writeAllowed, 0);
  assert.equal(roSummary.writeTotal, 2);
  assert.equal(roSummary.hasMissingScope, true);
  assert.deepEqual(roSummary.missingScopes, ['task:dispatch']);
  assert.equal(roSummary.hasPolicyDisabled, true);
});

test('extractAuditPivot extracts task_id and asset search routes for one-click drilldown', () => {
  const tid = '670000000000000000000001';
  const sid = '670000000000000000000021';
  const createPivot = extractAuditPivot({
    tool_name: 'create_scan_task',
    target: 'example.com',
    summary: `新任务 ID: ${tid}`,
  });
  assert.deepEqual(createPivot.taskRoute, { path: '/taskList/taskDetail', query: { task_id: tid } });

  const ipPivot = extractAuditPivot({
    tool_name: 'get_asset_profile',
    target: '192.0.2.10',
  });
  assert.deepEqual(ipPivot.assetRoute, { path: '/asset-search', query: { tab: 'ip', ip: '192.0.2.10' } });

  const searchVulnPivot = extractAuditPivot({
    tool_name: 'search_assets',
    target: 'shiro',
    params_summary: '{"query": "shiro", "asset_type": "vuln"}',
  });
  assert.deepEqual(searchVulnPivot.assetRoute, { path: '/asset-search', query: { tab: 'vuln', vul_name: 'shiro' } });

  const scopeSearchPivot = extractAuditPivot({
    tool_name: 'search_assets',
    target: sid,
    params_summary: JSON.stringify({ scope_id: sid, asset_type: 'site' }),
  });
  assert.equal(scopeSearchPivot.taskRoute, null);
  assert.deepEqual(scopeSearchPivot.assetRoute, { path: '/groupAssetsManagement/groupAssetsDetail', query: { scope_id: sid, view: 'asm' } });

  const truncatedScopePivot = extractAuditPivot({
    tool_name: 'search_assets',
    target: 'long-query',
    params_summary: `{"scope_id": "${sid}", "query": "${'a'.repeat(180)}...`,
  });
  assert.equal(truncatedScopePivot.taskRoute, null);
  assert.deepEqual(truncatedScopePivot.assetRoute, { path: '/groupAssetsManagement/groupAssetsDetail', query: { scope_id: sid, view: 'asm' } });

  const listTasksPivot = extractAuditPivot({
    tool_name: 'list_tasks',
    target: 'alpha',
  });
  assert.deepEqual(listTasksPivot.assetRoute, { path: '/taskList', query: { tab: 'task', target: 'alpha' } });

  const listGroupsPivot = extractAuditPivot({
    tool_name: 'list_asset_groups',
    target: 'Core',
  });
  assert.deepEqual(listGroupsPivot.assetRoute, { path: '/group', query: { name: 'Core' } });

  const summaryPivot = extractAuditPivot({
    tool_name: 'get_attack_surface_summary',
    target: sid,
    params_summary: JSON.stringify({ scope_id: sid, top_n: 15 }),
  });
  assert.deepEqual(summaryPivot.assetRoute, { path: '/groupAssetsManagement/groupAssetsDetail', query: { scope_id: sid, view: 'asm' } });

  const enterprisesPivot = extractAuditPivot({
    tool_name: 'list_enterprises',
    target: 'Demo',
  });
  assert.deepEqual(enterprisesPivot.assetRoute, { path: '/taskList', query: { tab: 'icp', target: 'Demo' } });

  const serviceSearchPivot = extractAuditPivot({
    tool_name: 'search_assets',
    target: 'kibana',
    params_summary: JSON.stringify({ query: 'kibana', asset_type: 'service' }),
  });
  assert.deepEqual(serviceSearchPivot.assetRoute, { path: '/asset-search', query: { tab: 'service', service_name: 'kibana' } });

  // P2-4: policy_id on failed create_scan_task MUST NOT be mistaken for taskId
  const pid = '670000000000000000000099';
  const failedCreatePivot = extractAuditPivot({
    tool_name: 'create_scan_task',
    target: 'example.com',
    summary: '',
    params_summary: JSON.stringify({ name: 'test', target: 'example.com', policy_id: pid }),
  });
  assert.equal(failedCreatePivot.taskId, '');
  assert.equal(failedCreatePivot.taskRoute, null);

  // P2-4: scopesentry:get_project & scopesentry:list_assets(filter.project) map to scope_id, NOT taskId
  const ssProjectPivot = extractAuditPivot({
    tool_name: 'scopesentry:get_project',
    target: sid,
    summary: `同步项目元数据: ${sid}`,
    params_summary: JSON.stringify({ id: sid }),
  });
  assert.equal(ssProjectPivot.taskId, '');
  assert.equal(ssProjectPivot.taskRoute, null);
  assert.deepEqual(ssProjectPivot.assetRoute, { path: '/groupAssetsManagement/groupAssetsDetail', query: { scope_id: sid, view: 'asm' } });

  const ssAssetsScopePivot = extractAuditPivot({
    tool_name: 'scopesentry:list_assets',
    target: sid,
    params_summary: JSON.stringify({ asset_type: 'asset', filter: { project: [sid] } }),
  });
  assert.equal(ssAssetsScopePivot.taskId, '');
  assert.equal(ssAssetsScopePivot.taskRoute, null);
  assert.deepEqual(ssAssetsScopePivot.assetRoute, { path: '/groupAssetsManagement/groupAssetsDetail', query: { scope_id: sid, view: 'asm' } });

  const ssAssetsTaskPivot = extractAuditPivot({
    tool_name: 'scopesentry:list_assets',
    target: `Dup Scan [${tid}]`,
    params_summary: JSON.stringify({ asset_type: 'subdomain', filter: { task: [`Dup Scan [${tid}]`] } }),
  });
  assert.equal(ssAssetsTaskPivot.taskId, tid);
  assert.deepEqual(ssAssetsTaskPivot.taskRoute, { path: '/taskList/taskDetail', query: { task_id: tid } });

  // P2-4: get_asset_profile with scope_id navigates to asset group ASM view (without fake taskId)
  const scopedProfilePivot = extractAuditPivot({
    tool_name: 'get_asset_profile',
    target: 'api.example.com',
    params_summary: JSON.stringify({ target: 'api.example.com', scope_id: sid }),
  });
  assert.equal(scopedProfilePivot.taskRoute, null);
  assert.deepEqual(scopedProfilePivot.assetRoute, { path: '/groupAssetsManagement/groupAssetsDetail', query: { scope_id: sid, view: 'asm' } });

  // P2-4: npoc_service navigates to unified service tab with service_name + sources=npoc (consistent with AssetSearch.vue)
  const npocSearchPivot = extractAuditPivot({
    tool_name: 'search_assets',
    target: 'redis',
    params_summary: JSON.stringify({ query: 'redis', asset_type: 'npoc_service' }),
  });
  assert.deepEqual(npocSearchPivot.assetRoute, {
    path: '/asset-search',
    query: { tab: 'service', service_name: 'redis', sources: 'npoc' },
  });

  // P2-4: valid (untruncated) JSON params_summary must NOT trigger raw regex match inside arbitrary string values
  const embeddedLiteralPivot = extractAuditPivot({
    tool_name: 'search_assets',
    target: 'literal-search',
    params_summary: JSON.stringify({
      query: `"scope_id":"${sid}" "task_id":"${tid}"`,
      asset_type: 'site',
    }),
  });
  assert.equal(embeddedLiteralPivot.taskId, '');
  assert.equal(embeddedLiteralPivot.taskRoute, null);
  assert.deepEqual(embeddedLiteralPivot.assetRoute, {
    path: '/asset-search',
    query: { tab: 'site', site: 'literal-search' },
  });
});
