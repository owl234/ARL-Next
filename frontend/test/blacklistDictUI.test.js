import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
import { parse, compileScript } from 'vue/compiler-sfc';
import { ref, computed, reactive, nextTick } from 'vue';

function loadSystemSettings() {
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
  const calls = [];
  const context = vm.createContext({
    pageText: (key, params) => `${key}${params ? JSON.stringify(params) : ''}`,
    computed,
    reactive,
    ref,
    nextTick,
    Blob,
    Set,
    console,
    message: {
      success: (msg) => notices.push({ type: 'success', msg }),
      error: (msg) => notices.push({ type: 'error', msg }),
      warning: (msg) => notices.push({ type: 'warning', msg }),
      info: (msg) => notices.push({ type: 'info', msg }),
    },
    request: {
      post: async (url, payload) => {
        calls.push({ method: 'post', url, payload });
        if (url === '/api/dictionary/test_match') {
          return {
            code: 200,
            data: {
              dict_name: payload.name,
              valid_target: true,
              normalized_target: payload.target,
              matched: payload.target.includes('a.baidu.com'),
              matched_rule: payload.target.includes('a.baidu.com') ? '*.baidu.com' : null,
            },
          };
        }
        return { code: 200, data: { total_submitted: 2, added: 2, deleted: 1 } };
      },
    },
    fetchDictList: () => {},
    fetchBruteDictList: () => {},
    fetchPreview: () => {},
  });

  const read = (name) => {
    assert.ok(bindings[name], `Missing binding ${name}`);
    return vm.runInContext(`globalThis.${name} = (${bindings[name]})`, context);
  };

  return { descriptor, context, notices, calls, read };
}

test('SystemSettings: 黑名单前端防呆校验放行合法通配与注释，拦截图示过宽规则', () => {
  const { read, context } = loadSystemSettings();
  read('BLACKLIST_DICTS');
  read('validateBlacklistDraft');

  const validSite = [
    '# 注释行',
    '*.baidu.com',
    'test-*.example.com:8443',
    'https://*.example.com/admin/*',
    '192.0.2.*',
    'http://192.0.2.1:80',
  ].join('\n');
  assert.equal(context.validateBlacklistDraft('black_asset_site.txt', validSite), '');

  for (const bad of ['*', '*.*', '*.', 'http://*', 'https://*/*', 'ftp://a.example.com', 'a*', 'bad host.com']) {
    const err = context.validateBlacklistDraft('black_asset_site.txt', bad);
    assert.ok(err, `Expected black_asset_site.txt to reject "${bad}"`);
  }

  assert.equal(context.validateBlacklistDraft('blackdomain.txt', '# ok\nexample.com\n*.cdn.example.com\ntest-*.example.com'), '');
  for (const bad of ['*', '*.*', 'a*', 'https://a.example.com', 'a.example.com/path']) {
    const err = context.validateBlacklistDraft('blackdomain.txt', bad);
    assert.ok(err, `Expected blackdomain.txt to reject "${bad}"`);
  }

  assert.equal(context.validateBlacklistDraft('blackhexie.txt', '# ok\nopenvpn\n_udp'), '');
  assert.ok(context.validateBlacklistDraft('blackhexie.txt', '*'));
});

test('SystemSettings: blackdomain.txt 追加通配符不再被子域名字典校验误拦截，且在线匹配测试闭环生效', async () => {
  const { read, context, notices, calls } = loadSystemSettings();
  context.unifiedSelectedType = ref('asset');
  context.unifiedSelectedName = ref('blackdomain.txt');
  context.selectedDict = ref('blackdomain.txt');
  context.submitLoading = ref(false);
  context.deleteLoading = ref(false);
  context.newEntries = ref('# wildcard\n*.cdn.example.com\n');

  read('BLACKLIST_DICTS');
  read('blacklistTestInput');
  read('blacklistTestLoading');
  read('blacklistTestResult');
  read('isSelectedBlacklistDict');
  read('selectedDictUsageHint');
  read('appendTextareaPlaceholder');
  read('blacklistTestPlaceholder');
  read('validateBlacklistDraft');
  read('handleBlacklistTestMatch');
  read('dictApiBase');
  read('handleAppend');

  // 1. blackdomain.txt 追加 *.cdn.example.com 应成功提交，而非被误判为非法子域字符
  const ok = await context.handleAppend();
  assert.equal(ok, true);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, '/api/dictionary/append');

  // 2. domain_2w.txt 依然拦截包含 * 的非法子域爆破词
  context.unifiedSelectedName.value = 'domain_2w.txt';
  context.selectedDict.value = 'domain_2w.txt';
  context.newEntries.value = '*.bad';
  const badOk = await context.handleAppend();
  assert.equal(badOk, false);
  assert.ok(notices.some((n) => n.type === 'error' && n.msg.includes('theSubdomainDictionaryContainsInvalidCharactersSuchAsSpaces')));

  // 3. 切回 black_asset_site.txt 执行在线匹配测试（Dry-Run）
  context.unifiedSelectedName.value = 'black_asset_site.txt';
  context.selectedDict.value = 'black_asset_site.txt';
  assert.equal(context.isSelectedBlacklistDict.value, true);
  assert.ok(context.selectedDictUsageHint.value.includes('blackAssetSiteUsageHint'));

  context.blacklistTestInput.value = 'https://a.baidu.com:8443/login';
  await context.handleBlacklistTestMatch();
  assert.equal(context.blacklistTestResult.value.matched, true);
  assert.equal(context.blacklistTestResult.value.matched_rule, '*.baidu.com');

  // 4. 追加新规则后自动清理旧测试结果，避免误导
  context.newEntries.value = '*.noise.example.com';
  await context.handleAppend();
  assert.equal(context.blacklistTestResult.value, null);
});
