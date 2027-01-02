import assert from 'node:assert/strict';
import fs from 'node:fs';
import test, { afterEach } from 'node:test';
import vm from 'node:vm';
import { CanceledError } from 'axios';
import { computed, reactive, ref } from 'vue';
import { parse, compileScript } from 'vue/compiler-sfc';
import { DEFAULT_LOCALE, i18n, setLocale } from '../src/i18n/index.js';
import {
  DEFAULT_LOGIN_USERNAME,
  LAST_USERNAME_STORAGE_KEY,
  buildLoginRedirectQuery,
  parseRetryAfterSeconds,
  persistLoginSession,
  readInitialUsername,
  sanitizeRedirectPath,
} from '../src/utils/loginHelpers.js';

const t = (...args) => i18n.global.t(...args);
const originalStorage = Object.getOwnPropertyDescriptor(globalThis, 'localStorage');

function createStorage(initial = {}) {
  const data = new Map(Object.entries(initial));
  return {
    data,
    getItem: key => data.get(key) ?? null,
    setItem: (key, value) => data.set(key, String(value)),
    removeItem: key => data.delete(key),
  };
}

function extractLoginBindings() {
  const source = fs.readFileSync(new URL('../src/views/Login.vue', import.meta.url), 'utf8');
  const { descriptor } = parse(source);
  const { scriptSetupAst } = compileScript(descriptor, { id: 'login-experience-test' });
  const result = {};
  for (const node of scriptSetupAst) {
    if (node.type !== 'VariableDeclaration') continue;
    for (const item of node.declarations) {
      if (item.id.type === 'Identifier' && item.init) {
        result[item.id.name] = descriptor.scriptSetup.content.slice(item.init.start, item.init.end);
      }
    }
  }
  return { result, template: descriptor.template.content, styles: descriptor.styles.map(s => s.content).join('\n') };
}

afterEach(() => {
  i18n.global.locale.value = DEFAULT_LOCALE;
  if (originalStorage) {
    Object.defineProperty(globalThis, 'localStorage', originalStorage);
  } else {
    delete globalThis.localStorage;
  }
});

test('sanitizeRedirectPath 仅允许站内非登录相对路径，拦截开放重定向与循环跳回', () => {
  assert.equal(sanitizeRedirectPath('/taskList/taskDetail?id=42#ports'), '/taskList/taskDetail?id=42#ports');
  assert.equal(sanitizeRedirectPath(['/policyDetail?id=7']), '/policyDetail?id=7');

  for (const unsafe of [
    '',
    null,
    undefined,
    'https://example.com/phish',
    '//example.com/phish',
    '/\\example.com',
    'javascript:alert(1)',
    '/login',
    '/login?redirect=/taskList',
    '/taskList\r\nSet-Cookie: a=b',
  ]) {
    assert.equal(sanitizeRedirectPath(unsafe), '/', `expected fallback for ${String(unsafe)}`);
  }
});

test('buildLoginRedirectQuery 省略首页与仪表盘路径，保留深链与过期标记', () => {
  assert.deepEqual(buildLoginRedirectQuery('/'), {});
  assert.deepEqual(buildLoginRedirectQuery('/dashboard'), {});
  assert.deepEqual(buildLoginRedirectQuery('/dashboard', { expired: true }), { reason: 'expired' });
  assert.deepEqual(
    buildLoginRedirectQuery('/taskList/taskDetail?id=99', { expired: true }),
    { reason: 'expired', redirect: '/taskList/taskDetail?id=99' },
  );
  assert.deepEqual(buildLoginRedirectQuery('https://evil.example/x', { expired: true }), { reason: 'expired' });
});

test('parseRetryAfterSeconds 支持秒数、HTTP 日期与限幅边界', () => {
  assert.equal(parseRetryAfterSeconds({ response: { headers: { 'retry-after': '42' } } }), 42);
  assert.equal(parseRetryAfterSeconds({ response: { headers: { 'Retry-After': '99999' } } }), 3600);
  assert.equal(parseRetryAfterSeconds({ response: { headers: new Map([['retry-after', '15']]) } }), 15);
  const now = Date.UTC(2026, 11, 15, 4, 0, 0);
  const target = new Date(now + 28_000).toUTCString();
  assert.equal(parseRetryAfterSeconds({ response: { headers: { 'Retry-After': target } } }, now + 200), 28);
  assert.equal(parseRetryAfterSeconds({ response: { headers: {} } }), 0);
  assert.equal(parseRetryAfterSeconds({}), 0);
});

test('账号记忆与会话持久化在默认、重登及受限存储下均可靠工作', () => {
  const store = createStorage();
  assert.equal(readInitialUsername(store), DEFAULT_LOGIN_USERNAME);

  persistLoginSession(store, { token: 'tok-1', username: 'secops' });
  assert.equal(store.getItem('token'), 'tok-1');
  assert.equal(store.getItem('userInfo'), '{"username":"secops"}');
  assert.equal(store.getItem(LAST_USERNAME_STORAGE_KEY), 'secops');
  assert.equal(readInitialUsername(store), 'secops');

  const brokenStore = {
    getItem() { throw new Error('blocked'); },
    setItem(key) {
      if (key !== 'token') throw new Error('quota exceeded');
    },
  };
  assert.equal(readInitialUsername(brokenStore), DEFAULT_LOGIN_USERNAME);
  assert.doesNotThrow(() => persistLoginSession(brokenStore, { token: 'tok-2', username: 'ops' }));
});

test('Login.vue 支持深链安全回跳、401 密码回焦、429 倒计时与过期温和提示', async () => {
  const { result, template, styles } = extractLoginBindings();

  // 确认模板包含密码管理器语义，且不再硬编码白字图标覆盖浅色主题
  assert.match(template, /autocomplete="username"/);
  assert.match(template, /autocomplete="current-password"/);
  assert.doesNotMatch(template, /rgba\(255,\s*255,\s*255,\s*0\.45\)/);
  assert.doesNotMatch(styles, /#000000/);

  const store = createStorage();
  const routes = [];
  const focusCalls = [];
  const toastMessages = [];
  let intervalCallback = null;
  let clearedIntervals = 0;

  const route = reactive({ query: { reason: 'expired', redirect: '/taskList?status=running' } });
  const requests = [];
  let nextAction = async () => ({ code: 200, data: { token: 'tok-xyz', username: 'alice' } });

  const context = vm.createContext({
    t,
    computed,
    loading: ref(false),
    retrySeconds: ref(0),
    feedbackState: ref(null),
    capsLockOn: ref(false),
    isDarkMode: ref(false),
    passwordInputRef: ref('pwd-ref'),
    route,
    localStorage: store,
    console,
    parseRetryAfterSeconds,
    persistLoginSession,
    sanitizeRedirectPath,
    setInterval: cb => { intervalCallback = cb; return 101; },
    clearInterval: () => { clearedIntervals += 1; intervalCallback = null; },
    focusInput: (target, selectAll) => focusCalls.push({ target: target.value, selectAll }),
    request: {
      post: async (url, payload) => {
        requests.push({ url, payload });
        return nextAction();
      },
    },
    message: { success: msg => toastMessages.push(msg) },
    router: { push: target => routes.push(target) },
  });

  vm.runInContext('var retryTimer = null;', context);
  for (const name of [
    'clearRetryTimer',
    'startRetryCountdown',
    'safeRedirectTarget',
    'hasCustomRedirect',
    'submitButtonText',
    'feedbackBanner',
    'handleFieldInput',
    'handlePasswordKeyEvent',
    'onFinish',
  ]) {
    vm.runInContext(`globalThis.${name} = ${result[name]}`, context);
  }

  // 1. 过期带合法 redirect 展示温和回跳提示，切换英文实时更新
  assert.equal(context.feedbackBanner.value.type, 'warning');
  assert.equal(context.feedbackBanner.value.message, '当前会话已过期，重新登录后将返回原页面。');
  setLocale('en-US');
  assert.equal(context.feedbackBanner.value.message, 'Your session has expired. Sign in to return to your previous page.');
  setLocale('zh-CN');

  // 2. Caps Lock 事件正确切换提示状态
  context.handlePasswordKeyEvent({ getModifierState: key => key === 'CapsLock' });
  assert.equal(context.capsLockOn.value, true);
  context.handlePasswordKeyEvent({ getModifierState: () => false });
  assert.equal(context.capsLockOn.value, false);

  // 3. 401 展示内联错误、全选密码框且输入时自动清除
  nextAction = async () => ({ code: 401 });
  await context.onFinish({ username: ' alice ', password: 'bad' });
  assert.equal(context.feedbackBanner.value.type, 'error');
  assert.equal(context.feedbackBanner.value.message, '登录失败：账号或密码错误');
  assert.deepEqual(focusCalls, [{ target: 'pwd-ref', selectAll: true }]);
  assert.equal(requests[0].payload.username, 'alice');
  context.handleFieldInput();
  assert.equal(context.feedbackState.value, null);

  // 4. 429 解析 Retry-After 启动倒计时并在冷却期阻止重复提交
  nextAction = async () => {
    const err = new Error('Too Many Requests');
    err.response = { status: 429, headers: { 'Retry-After': '2' } };
    throw err;
  };
  await context.onFinish({ username: 'alice', password: 'bad' });
  assert.equal(context.retrySeconds.value, 2);
  assert.equal(context.submitButtonText.value, '2 秒后可重试');
  assert.equal(context.feedbackBanner.value.message, '登录尝试过多，请 2 秒后重试。');

  // 冷却期输入不提前清除限流倒计时，也不允许发请求
  context.handleFieldInput();
  assert.equal(context.retrySeconds.value, 2);
  await context.onFinish({ username: 'alice', password: 'good' });
  assert.equal(requests.length, 2);

  // 倒计时走完自动解锁
  intervalCallback();
  assert.equal(context.retrySeconds.value, 1);
  intervalCallback();
  assert.equal(context.retrySeconds.value, 0);
  assert.ok(clearedIntervals >= 1);
  assert.equal(context.submitButtonText.value, '登录');

  // 5. 登录成功持久化 token / userInfo / 最近账号并安全回跳至原页面
  nextAction = async () => ({ code: 200, data: { token: 'tok-xyz', username: 'alice' } });
  await context.onFinish({ username: 'alice', password: 'correct-password' });
  assert.equal(store.getItem('token'), 'tok-xyz');
  assert.equal(store.getItem('userInfo'), '{"username":"alice"}');
  assert.equal(store.getItem(LAST_USERNAME_STORAGE_KEY), 'alice');
  assert.deepEqual(routes, ['/taskList?status=running']);
  assert.deepEqual(toastMessages, ['登录成功']);
});

test('request.js 401 跳转保留站内深链并附带 reason=expired，跳过首页与登录页', async () => {
  const source = fs.readFileSync(new URL('../src/utils/request.js', import.meta.url), 'utf8');
  const runCase = async (location) => {
    const hooks = {};
    const callbacks = [];
    const store = createStorage({ token: 'old', userInfo: '{"username":"alice"}' });
    const win = { location: { href: '', ...location } };
    const client = {
      interceptors: {
        request: { use: (ok, fail) => { hooks.request = { ok, fail }; } },
        response: { use: (ok, fail) => { hooks.response = { ok, fail }; } },
      },
    };
    vm.runInNewContext(source.replace(/^import .*;$/gm, '').replace('export default request;', ''), {
      axios: { create: () => client, CanceledError },
      i18n,
      localStorage: store,
      Promise,
      message: { warning: () => {}, error: () => {} },
      setTimeout: cb => callbacks.push(cb),
      window: win,
    });
    await assert.rejects(hooks.response.ok({ data: { code: 401 }, config: { url: '/api/example' } }), CanceledError);
    callbacks[0]();
    return win.location.href;
  };

  assert.equal(
    await runCase({ pathname: '/taskList/taskDetail', search: '?id=88', hash: '#site' }),
    '/login?reason=expired&redirect=%2FtaskList%2FtaskDetail%3Fid%3D88%23site',
  );
  assert.equal(await runCase({ pathname: '/dashboard', search: '', hash: '' }), '/login?reason=expired');
  assert.equal(await runCase({ pathname: '/login', search: '', hash: '' }), '/login?reason=expired');
});

test('跨标签页重登后，401 和并发请求都结束且相同查询能重发', async () => {
  const { createTaskListClient } = await import('../src/utils/taskStatistics.js');
  const store = createStorage({ token: 'old' });
  const timers = [];
  let ok, fail;
  const client = { interceptors: { request: { use() {} }, response: { use(a,b) { ok = a; fail = b; } } } };
  const source = fs.readFileSync(new URL('../src/utils/request.js', import.meta.url), 'utf8');
  const location = { pathname: '/taskList', href: '' };
  vm.runInNewContext(source.replace(/^import .*;$/gm, '').replace('export default request;', ''), {
    axios: { create: () => client, CanceledError }, i18n, localStorage: store,
    message: { warning() {} }, setTimeout: fn => timers.push(fn), window: { location },
  });
  let calls = 0;
  const config = { url: '/api/example', headers: { Token: 'old' } };
  const tasks = createTaskListClient({ get() {
    calls++;
    return ok({ data: { code: calls === 1 ? 401 : 200 }, config });
  } });
  const first = tasks.get('/example');
  const result = Promise.allSettled([first, Promise.resolve().then(() => fail({ response: { status: 401 }, config }))]);
  await new Promise(setImmediate);
  store.setItem('token', 'new');
  timers[0]();
  await new Promise(setImmediate);
  const next = tasks.get('/example');
  assert.notEqual(first, next);
  assert.equal((await next).code, 200);
  assert.ok((await result).every(r => r.status === 'rejected'));
  assert.equal(location.href, '');
});
