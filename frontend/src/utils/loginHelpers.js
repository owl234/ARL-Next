export const LAST_USERNAME_STORAGE_KEY = 'arl_last_username';
export const DEFAULT_LOGIN_USERNAME = 'admin';

const CONTROL_CHAR_PATTERN = /[\u0000-\u001f\u007f]/;
const DEFAULT_LANDING_PATHS = new Set(['/', '/dashboard']);
const MIN_RETRY_AFTER_SECONDS = 1;
const MAX_RETRY_AFTER_SECONDS = 3600;

/**
 * 校验并规范化登录后回跳路径，仅放行单斜杠开头的站内非登录相对路径，规避开放重定向与循环跳转。
 */
export function sanitizeRedirectPath(rawPath, fallback = '/') {
  const candidate = Array.isArray(rawPath) ? rawPath[0] : rawPath;
  if (typeof candidate !== 'string') {
    return fallback;
  }

  const trimmed = candidate.trim();
  if (
    !trimmed ||
    !trimmed.startsWith('/') ||
    trimmed.startsWith('//') ||
    trimmed.includes('\\') ||
    CONTROL_CHAR_PATTERN.test(trimmed)
  ) {
    return fallback;
  }

  try {
    const parsed = new URL(trimmed, 'http://arl.local');
    if (parsed.origin !== 'http://arl.local') {
      return fallback;
    }
    if (parsed.pathname === '/login' || parsed.pathname.startsWith('/login/')) {
      return fallback;
    }
    return `${parsed.pathname}${parsed.search}${parsed.hash}`;
  } catch {
    return fallback;
  }
}

/**
 * 构建跳转登录页所需的 query 参数（省略首页与默认仪表盘路径，保持 URL 整洁）。
 */
export function buildLoginRedirectQuery(rawPath, { expired = false } = {}) {
  const query = {};
  if (expired) {
    query.reason = 'expired';
  }
  const safePath = sanitizeRedirectPath(rawPath, '');
  if (safePath && !DEFAULT_LANDING_PATHS.has(safePath)) {
    query.redirect = safePath;
  }
  return query;
}

/**
 * 解析 429 限流响应中的 Retry-After 响应头（兼容纯秒数与 HTTP Date 格式）。
 */
export function parseRetryAfterSeconds(error, nowMs = Date.now()) {
  const headers = error?.response?.headers;
  if (!headers) {
    return 0;
  }

  let raw = null;
  if (typeof headers.get === 'function') {
    raw = headers.get('retry-after');
  } else {
    for (const [key, value] of Object.entries(headers)) {
      if (key.toLowerCase() === 'retry-after') {
        raw = value;
        break;
      }
    }
  }

  if (raw === null || raw === undefined) {
    return 0;
  }

  const text = String(raw).trim();
  if (!text) {
    return 0;
  }

  if (/^\d+(\.\d+)?$/.test(text)) {
    const seconds = Math.ceil(Number(text));
    if (!Number.isFinite(seconds) || seconds <= 0) {
      return 0;
    }
    return Math.min(MAX_RETRY_AFTER_SECONDS, Math.max(MIN_RETRY_AFTER_SECONDS, seconds));
  }

  const targetMs = Date.parse(text);
  if (!Number.isNaN(targetMs)) {
    const delta = Math.ceil((targetMs - nowMs) / 1000);
    if (delta > 0) {
      return Math.min(MAX_RETRY_AFTER_SECONDS, Math.max(MIN_RETRY_AFTER_SECONDS, delta));
    }
  }

  return 0;
}

/**
 * 读取登录页初始用户名：优先上次成功登录的用户名，首次访问回退至默认账号。
 */
export function readInitialUsername(storage = globalThis.localStorage) {
  try {
    const saved = storage?.getItem?.(LAST_USERNAME_STORAGE_KEY);
    if (typeof saved === 'string' && saved.trim()) {
      return saved.trim();
    }
  } catch {
    // 浏览器禁用存储时静默回退
  }
  return DEFAULT_LOGIN_USERNAME;
}

/**
 * 持久化登录态、当前用户信息（供顶栏展示与个性化菜单排序使用）以及最近登录账号。
 */
export function persistLoginSession(storage, { token, username }) {
  if (!storage || typeof storage.setItem !== 'function') {
    return;
  }

  if (token) {
    storage.setItem('token', token);
  }

  const normalizedUsername = typeof username === 'string' ? username.trim() : '';
  if (normalizedUsername) {
    try {
      storage.setItem('userInfo', JSON.stringify({ username: normalizedUsername }));
      storage.setItem(LAST_USERNAME_STORAGE_KEY, normalizedUsername);
    } catch {
      // 存储配额或权限异常不阻断登录主流程
    }
  }
}
