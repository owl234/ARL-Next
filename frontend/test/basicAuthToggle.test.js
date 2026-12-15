import assert from 'node:assert/strict';
import fs from 'node:fs';
import test, { afterEach } from 'node:test';
import vm from 'node:vm';
import { reactive, ref } from 'vue';
import { parse, compileScript } from 'vue/compiler-sfc';
import { i18n } from '../src/i18n/index.js';

const pageText = (...args) => i18n.global.t(...args);

afterEach(() => {
  i18n.global.locale.value = 'zh-CN';
});

function loadLayoutAuthHandlers(initial = {}) {
  const raw = fs.readFileSync(new URL('../src/views/Layout.vue', import.meta.url), 'utf8');
  const { descriptor } = parse(raw);
  const { scriptSetupAst } = compileScript(descriptor, { id: 'Layout.vue' });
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
    reactive,
    ref,
    AbortController,
    setTimeout,
    clearTimeout,
    console,
    ...initial,
  });
  return {
    context,
    read(name) {
      assert.ok(bindings[name], `missing binding: ${name}`);
      return vm.runInContext(`globalThis.${name} = (${bindings[name]})`, context);
    },
  };
}

test('Layout: toggle_auth 返回 500 JSON 错误时透传具体原因且不误关弹窗', async () => {
  const errors = [];
  const successes = [];
  const isBasicAuthLoading = ref(false);
  const isBasicAuthEnabled = ref(false);
  const showBasicAuthModal = ref(true);
  const basicAuthForm = reactive({ username: 'admin', password: 'secret' });
  const basicAuthFormRef = ref({ validate: async () => true });

  const layout = loadLayoutAuthHandlers({
    isBasicAuthLoading,
    isBasicAuthEnabled,
    showBasicAuthModal,
    basicAuthForm,
    basicAuthFormRef,
    request: {
      post: async () => ({ code: 200, data: { token: 'tok_123456' } }),
    },
    fetch: async () => ({
      ok: false,
      status: 500,
      json: async () => ({
        status: 'error',
        message: '前端容器内 nginx(uid 101) 用户无法读取 /etc/nginx/.htpasswd (Permission denied)',
      }),
    }),
    message: {
      error: (msg) => errors.push(msg),
      success: (msg) => successes.push(msg),
    },
  });

  layout.read('executeToggleBasicAuth');
  const handleConfirmEnableBasicAuth = layout.read('handleConfirmEnableBasicAuth');

  await handleConfirmEnableBasicAuth();

  assert.equal(isBasicAuthEnabled.value, false);
  assert.equal(showBasicAuthModal.value, true);
  assert.equal(isBasicAuthLoading.value, false);
  assert.equal(successes.length, 0);
  assert.equal(errors.length, 1);
  assert.match(errors[0], /切换失败:/);
  assert.match(errors[0], /Permission denied/);
});

test('Layout: toggle_auth 返回非 JSON 502 错误时降级展示通用网关故障提示', async () => {
  const errors = [];
  const isBasicAuthLoading = ref(false);
  const isBasicAuthEnabled = ref(false);

  const layout = loadLayoutAuthHandlers({
    isBasicAuthLoading,
    isBasicAuthEnabled,
    request: {
      post: async () => ({ code: 200, data: { token: 'tok_123456' } }),
    },
    fetch: async () => ({
      ok: false,
      status: 502,
      json: async () => {
        throw new SyntaxError('Unexpected token < in JSON');
      },
    }),
    message: {
      error: (msg) => errors.push(msg),
      success: () => {},
    },
  });

  const executeToggleBasicAuth = layout.read('executeToggleBasicAuth');
  const ok = await executeToggleBasicAuth(true, 'admin', 'secret');

  assert.equal(ok, false);
  assert.equal(isBasicAuthEnabled.value, false);
  assert.equal(errors.length, 1);
  assert.equal(
    errors[0],
    pageText('pages.gatewayConfigurationRequestFailedCheckTheUpdateServiceStatus'),
  );
});

test('Layout: toggle_auth 返回 200 ok 时更新状态并关闭配置弹窗', async () => {
  const errors = [];
  const successes = [];
  const isBasicAuthLoading = ref(false);
  const isBasicAuthEnabled = ref(false);
  const showBasicAuthModal = ref(true);
  const basicAuthForm = reactive({ username: 'secops', password: 'secret' });
  const basicAuthFormRef = ref({ validate: async () => true });

  const layout = loadLayoutAuthHandlers({
    isBasicAuthLoading,
    isBasicAuthEnabled,
    showBasicAuthModal,
    basicAuthForm,
    basicAuthFormRef,
    request: {
      post: async () => ({ code: 200, data: { token: 'tok_123456' } }),
    },
    fetch: async () => ({
      ok: true,
      status: 200,
      json: async () => ({ status: 'ok', enabled: true }),
    }),
    message: {
      error: (msg) => errors.push(msg),
      success: (msg) => successes.push(msg),
    },
  });

  layout.read('executeToggleBasicAuth');
  const handleConfirmEnableBasicAuth = layout.read('handleConfirmEnableBasicAuth');

  await handleConfirmEnableBasicAuth();

  assert.equal(isBasicAuthEnabled.value, true);
  assert.equal(showBasicAuthModal.value, false);
  assert.equal(errors.length, 0);
  assert.equal(successes.length, 1);
});
