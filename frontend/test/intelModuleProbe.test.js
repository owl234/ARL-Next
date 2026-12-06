import assert from 'node:assert/strict';
import fs from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';
import { ref, reactive, computed } from 'vue';
import { parse, compileScript } from 'vue/compiler-sfc';

const plain = (val) => JSON.parse(JSON.stringify(val));

function loadSystemSettingsProbe() {
  const filePath = new URL('../src/views/SystemSettings.vue', import.meta.url);
  const content = fs.readFileSync(filePath, 'utf8');
  const { descriptor } = parse(content);
  const { scriptSetupAst } = compileScript(descriptor, { id: 'SystemSettings.vue' });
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

  const notices = [];
  const context = vm.createContext({
    pageText: (key, params) => `${key}${params ? JSON.stringify(params) : ''}`,
    computed,
    reactive,
    ref,
    console,
    message: {
      success: (msg) => notices.push({ type: 'success', msg }),
      error: (msg) => notices.push({ type: 'error', msg }),
      warning: (msg) => notices.push({ type: 'warning', msg }),
      info: (msg) => notices.push({ type: 'info', msg }),
    },
  });

  const read = (name) => {
    assert.ok(bindings[name], `Missing binding ${name}`);
    return vm.runInContext(`globalThis.${name} = (${bindings[name]})`, context);
  };

  read('hasOwn');
  read('generalForm');
  read('pluginRequiresCredential');
  read('queryPluginEntries');
  read('pluginTotalCount');
  read('pluginEnabledCount');
  read('pluginWithKeyCount');
  read('QUOTA_CONSUMING_PLUGIN_SET');
  read('PLUGIN_BATCH_CONCURRENCY');
  read('isPluginMissingCredential');
  read('enabledQuotaConsumingPlugins');
  read('createEmptySearchEngineCheck');
  read('searchEngineChecks');
  read('mapSearchEngineCheck');
  read('getSearchEngineTooltip');
  read('searchEngineProbeSummary');
  read('verifySearchEngines');
  read('pluginProbeStates');
  read('pluginBatchState');
  read('IDLE_PLUGIN_PROBE');
  read('ensurePluginProbeState');
  read('getPluginProbeState');
  read('isPluginProbing');
  read('getPluginProbeTooltip');
  read('getPluginProbeDetailText');
  read('applyPluginProbeResult');
  read('queryPluginBatchSummary');
  read('verifySingleQueryPlugin');
  read('stopPluginBatchTest');
  read('verifyEnabledQueryPlugins');

  return { context, notices, template: descriptor.template.content };
}

test('搜索引擎模块测试：草稿直测不落库，正确区分免 Cookie 可用与反爬状态', async () => {
  const { context, notices } = loadSystemSettingsProbe();
  const calls = [];
  context.request = {
    async post(url, data) {
      calls.push({ url, data: plain(data) });
      return {
        code: 200,
        data: {
          so: { status: 'ok_anonymous', ok: true, has_cookie: false, latency_ms: 320, message: '免 Cookie 可用' },
          bing: { status: 'anti_bot', ok: false, has_cookie: true, latency_ms: 480, message: '命中人机验证' },
        },
      };
    },
  };

  context.generalForm.value.so_search_cookie = '';
  context.generalForm.value.bing_search_cookie = 'draft_bing_cookie';

  await context.verifySearchEngines();

  // 不应调用 /api/system_config/general 自动保存
  assert.deepEqual(calls, [{
    url: '/api/system_config/test_search_engines',
    data: {
      so_search_cookie: '',
      bing_search_cookie: 'draft_bing_cookie',
    },
  }]);
  assert.equal(context.searchEngineChecks.so.status, 'ok_anonymous');
  assert.equal(context.searchEngineChecks.so.color, 'cyan');
  assert.equal(context.searchEngineChecks.bing.status, 'anti_bot');
  assert.equal(context.searchEngineChecks.bing.color, 'warning');
  assert.equal(context.searchEngineProbeSummary.value.visible, true);
  assert.equal(context.searchEngineProbeSummary.value.color, 'warning');
  assert.equal(notices.at(-1).type, 'warning');
});

test('QUERY_PLUGIN 批量测试：仅测已启用项、跳过未配凭据项、受限并发 <= 4 且草稿优先', async () => {
  const { context } = loadSystemSettingsProbe();
  context.generalForm.value.fofa_url = 'https://fofa.example';
  context.generalForm.value.fofa_key = 'draft_fofa_key';
  context.generalForm.value.query_plugin_config = {
    fofa: { enable: true },
    crtsh: { enable: true },
    anubis: { enable: true },
    wayback: { enable: true },
    alienvault: { enable: true },
    rapiddns: { enable: true },
    zerozone: { enable: true, api_key: 'zz_key_draft' },
    hunter_qax: { enable: true, api_key: '' }, // 已启用但未填凭据 -> 应跳过网络请求
    quake_360: { enable: false, quake_token: 'qk_disabled' }, // 未启用 -> 不参与批量测试
    virustotal: { enable: false, api_key: 'vt_disabled' },
  };

  // Popconfirm 扣额度清单仅应包含「已启用且已填凭据」的 zerozone（不含未填 key 的 hunter_qax 与未启用的 virustotal）
  assert.deepEqual(plain(context.enabledQuotaConsumingPlugins.value), ['zerozone']);

  let inFlight = 0;
  let maxInFlight = 0;
  const calledPlugins = [];
  let fofaPayload = null;

  context.request = {
    async post(url, data) {
      assert.equal(url, '/api/system_config/test_query_plugin');
      inFlight += 1;
      maxInFlight = Math.max(maxInFlight, inFlight);
      calledPlugins.push(data.plugin);
      if (data.plugin === 'fofa') fofaPayload = plain(data);
      await new Promise((resolve) => setTimeout(resolve, 15));
      inFlight -= 1;
      if (data.plugin === 'crtsh') {
        return { code: 200, data: { plugin: 'crtsh', ok: false, status: 'rate_limited', latency_ms: 120, message: '429' } };
      }
      return {
        code: 200,
        data: {
          plugin: data.plugin,
          ok: true,
          status: 'ok',
          latency_ms: 80,
          quota_summary: data.plugin === 'zerozone' ? 'domain 1/250' : '',
          message: 'ok',
        },
      };
    },
  };

  await context.verifyEnabledQueryPlugins();

  assert.ok(maxInFlight <= 4, `Expected max concurrency <= 4, got ${maxInFlight}`);
  assert.equal(maxInFlight, 4);
  assert.equal(calledPlugins.length, 7);
  assert.ok(!calledPlugins.includes('hunter_qax'));
  assert.ok(!calledPlugins.includes('quake_360'));
  assert.deepEqual(fofaPayload, {
    plugin: 'fofa',
    config: { enable: true },
    fofa_url: 'https://fofa.example',
    fofa_key: 'draft_fofa_key',
  });
  assert.equal(context.getPluginProbeState('hunter_qax').status, 'unconfigured');
  assert.equal(context.getPluginProbeState('zerozone').status, 'ok');
  assert.equal(context.getPluginProbeState('crtsh').status, 'rate_limited');
  assert.equal(context.getPluginProbeState('quake_360').status, 'idle');
  assert.equal(context.pluginBatchState.running, false);
  assert.equal(context.pluginBatchState.done, 8);
  assert.equal(context.pluginBatchState.total, 8);
});

test('QUERY_PLUGIN 批量测试支持中途停止，且单卡未配置凭据不发网络请求', async () => {
  const { context, notices } = loadSystemSettingsProbe();
  context.generalForm.value.query_plugin_config = {
    alienvault: { enable: true },
    anubis: { enable: true },
    crtsh: { enable: true },
    wayback: { enable: true },
    rapiddns: { enable: true },
    hackertarget: { enable: true },
    certspotter: { enable: true },
    hunter_qax: { enable: false, api_key: '' },
  };

  let requestCount = 0;
  context.request = {
    async post(url, data) {
      requestCount += 1;
      await new Promise((resolve) => setTimeout(resolve, 25));
      return { code: 200, data: { plugin: data.plugin, ok: true, status: 'ok', latency_ms: 25, message: 'ok' } };
    },
  };

  // 单卡测试未填凭据的 hunter_qax：直接本地标记 unconfigured，不发请求
  await context.verifySingleQueryPlugin('hunter_qax', context.generalForm.value.query_plugin_config.hunter_qax);
  assert.equal(requestCount, 0);
  assert.equal(context.getPluginProbeState('hunter_qax').status, 'unconfigured');

  // 启动批量测试后立即停止，剩余排队项不再发出请求
  const batchPromise = context.verifyEnabledQueryPlugins();
  assert.equal(context.pluginBatchState.running, true);
  context.stopPluginBatchTest();
  await batchPromise;

  assert.equal(context.pluginBatchState.running, false);
  assert.ok(requestCount <= 4, `Stopped batch should not start queued plugins beyond initial wave, got ${requestCount}`);
  assert.ok(notices.some((n) => n.type === 'info' && n.msg.includes('pluginBatchStoppedMsg')));
});
