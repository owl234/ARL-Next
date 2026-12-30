/**
 * 策略任务下发与资产组绑定的前端纯逻辑工具模块：
 * - 解析资产组范围项并提供快捷筛选（全部 / 仅未探测 / 仅域名 / 仅 IP）
 * - 本地预检普通侦查目标与风险巡航目标是否落在资产组范围内（与后端 scope.py 口径一致）
 * - 风险巡航 CIDR/IP 区间识别与可直填范围筛选、策略风险能力摘要、任务默认名称联动
 */

const IPV4_OCTET_RE = /^(?:0|[1-9]\d{0,2})$/;
const IPV4_PREFIX_RE = /^(?:0|[1-9]\d?)$/;
const IPV4_RE = /^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/;
const SHORT_IPV4_RANGE_RE = /^(\d{1,3}\.\d{1,3}\.\d{1,3}\.)(\d{1,3})-(\d{1,3})$/;
const CIDR_RE = /^\d+\.\d+\.\d+\.\d+\/\d+$/;
const ANY_IP_RANGE_RE = /^\d+\.\d+\.\d+\.\d+-(?:\d+|\d+\.\d+\.\d+\.\d+)$/;
const DOMAIN_LABEL_RE = /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/i;
const URL_TARGET_SCHEMES = ['http', 'https'];
const URL_DEFAULT_PORTS = { http: '80', https: '443' };
const MAX_SEED_SITE_LENGTH = 200;
const MAX_SEED_SOURCE_LENGTH = 2000;

export const RISK_IMPORT_SITE_LIMIT = 200;

/**
 * 从 http/https URL 中线性提取小写主机名（去掉用户信息、端口、路径、查询和片段，IPv6 去掉方括号）。
 * 非 URL、非 http/https、端口非法（含 :0 或 >65535）或格式错误时返回 null；保留 RFC 3986 空端口写法。
 * @param {string} item
 * @returns {string|null}
 */
export function urlTargetToHost(item) {
  if (!item || typeof item !== 'string') return null;
  const sep = item.indexOf('://');
  if (sep < 0 || !URL_TARGET_SCHEMES.includes(item.slice(0, sep).toLowerCase())) return null;

  const rest = item.slice(sep + 3);
  const end = rest.search(/[/?#]/);
  const authority = end < 0 ? rest : rest.slice(0, end);
  const hostPort = authority.slice(authority.lastIndexOf('@') + 1);

  let host;
  let port;
  if (hostPort.startsWith('[')) {
    const close = hostPort.indexOf(']');
    const after = close < 0 ? '' : hostPort.slice(close + 1);
    if (close < 0 || (after && !after.startsWith(':'))) return null;
    host = hostPort.slice(1, close);
    port = after.slice(1);
  } else {
    const colon = hostPort.indexOf(':');
    host = colon < 0 ? hostPort : hostPort.slice(0, colon);
    port = colon < 0 ? '' : hostPort.slice(colon + 1);
    if (/[[\]]/.test(host)) return null;
  }

  if (port) {
    if (!/^[0-9]+$/.test(port)) return null;
    const portDigits = port.replace(/^0+/, '');
    if (!portDigits || portDigits.length > 5 || Number(portDigits) > 65535) return null;
  }

  return host.toLowerCase() || null;
}

/**
 * 校验资产侦查 URL 目标并返回合法主机名（仅允许单 IPv4 或标准域名，拒绝 IPv4 区间、{fuzz} 模板与 IPv6）。
 * 非 URL 或非法 URL 返回 null。
 * @param {string} raw
 * @returns {string|null}
 */
export function extractValidTaskUrlHost(raw) {
  const token = String(raw || '').trim();
  if (!token || !token.includes('://')) return null;
  const host = urlTargetToHost(token);
  if (!host) return null;
  if (parseIpv4ToInt(host) !== null) return host;
  if (parseIpInterval(host) !== null || ANY_IP_RANGE_RE.test(host)) return null;
  if (!isValidDomainSyntax(host)) return null;
  const lastLabel = host.split('.').pop();
  if (!lastLabel || /^\d+$/.test(lastLabel)) return null;
  return host;
}

export function urlTargetToSeedSite(raw) {
  const token = String(raw || '').trim();
  const host = extractValidTaskUrlHost(token);
  if (!host) return null;

  const sep = token.indexOf('://');
  const scheme = token.slice(0, sep).toLowerCase();
  const rest = token.slice(sep + 3);
  const authority = rest.split(/[/?#]/, 1)[0];
  const hostPort = authority.slice(authority.lastIndexOf('@') + 1);
  const portDigits = (hostPort.split(':')[1] || '').replace(/^0+/, '');
  const port = !portDigits || portDigits === URL_DEFAULT_PORTS[scheme] ? '' : `:${portDigits}`;

  const rawPath = rest.slice(authority.length).split(/[?#]/, 1)[0]
    .replace(/%[0-9a-f]{2}/gi, (code) => code.toUpperCase());
  const escapedPath = /%(?![0-9a-f]{2})/i.test(rawPath) ? rawPath.replace(/%/g, '%25') : rawPath;
  const decodedPath = escapedPath
    .replace(/[\\|^[\]]/g, encodeURIComponent)
    .replace(/%[0-9A-F]{2}/g, (code) => {
      const char = String.fromCharCode(parseInt(code.slice(1), 16));
      return /[A-Za-z0-9._~-]/.test(char) ? char : code;
    });
  const { pathname } = new URL(`http://host${decodedPath}`);
  const path = pathname === '/' ? '' : pathname;

  if (!port && !path) return null;
  const source = `${scheme}://${hostPort}${rest.slice(authority.length).split('#', 1)[0]}`;
  if (source.length > MAX_SEED_SOURCE_LENGTH) return null;
  const site = `${scheme}://${host}${port}${path}`;
  return site.length <= MAX_SEED_SITE_LENGTH ? site : null;
}

/**
 * 检测资产侦查目标串中非法的 URL 条目（非 http/https、端口 0/超范围、畸形 URL，
 * 或主机位为 IPv6 / IPv4 区间 / {fuzz} 模板等）。
 * @param {string} target
 * @returns {string[]}
 */
export function findInvalidTaskUrlTargets(target) {
  return splitRawTargets(target).filter((item) => item.includes('://') && !extractValidTaskUrlHost(item));
}

/**
 * 按逗号或任意空白切分目标并去重（保留原始大小写便于 URL 路径无损展示，按规范化值去重）。
 * @param {string} target
 * @returns {string[]}
 */
export function splitRawTargets(target) {
  if (!target || typeof target !== 'string') return [];
  const rawParts = target.trim().split(/[,\s]+/).filter(Boolean);
  const seen = new Set();
  const result = [];
  for (const part of rawParts) {
    const key = part.toLowerCase();
    if (!seen.has(key)) {
      seen.add(key);
      result.push(part);
    }
  }
  return result;
}

function isValidDomainSyntax(domain) {
  if (!domain || typeof domain !== 'string') return false;
  if (/\s/.test(domain) || domain.includes('..') || domain.startsWith('.') || domain.endsWith('.') || !domain.includes('.')) return false;
  if (domain.length > 253) return false;
  let asciiDomain = domain;
  if (/[^\x00-\x7f]/.test(domain)) {
    try {
      const parsed = new URL(`http://${domain}`);
      if (parsed.pathname !== '/' || parsed.search || parsed.hash || parsed.port) return false;
      asciiDomain = parsed.hostname;
    } catch {
      return false;
    }
  }
  if (!asciiDomain || asciiDomain.length > 253 || !asciiDomain.includes('.')) return false;
  return asciiDomain.split('.').every((label) => DOMAIN_LABEL_RE.test(label));
}

/**
 * 统一解析资产组对象的范围数组与探测状态（兼容历史 scope_type/scope_array 及 mixed 结构）。
 * @param {object|null|undefined} scope
 */
export function normalizeScopeArrays(scope) {
  if (!scope || typeof scope !== 'object') {
    return { scopeArray: [], domainArray: [], ipArray: [], domainStatus: {} };
  }
  const st = scope.scope_type || 'domain';
  const rawScopeArr = Array.isArray(scope.scope_array) ? scope.scope_array : [];

  let domainArray;
  let ipArray;
  if (!Array.isArray(scope.domain_array) && !Array.isArray(scope.ip_array) && st !== 'domain' && st !== 'ip') {
    domainArray = [];
    ipArray = [];
    for (const item of rawScopeArr) {
      const val = String(item || '').trim();
      if (!val) continue;
      if (parseIpInterval(val) !== null) ipArray.push(val);
      else if (isValidDomainSyntax(val.toLowerCase())) domainArray.push(val);
      else ipArray.push(val);
    }
  } else {
    domainArray = Array.isArray(scope.domain_array)
      ? scope.domain_array
      : (st === 'domain' ? rawScopeArr : []);
    ipArray = Array.isArray(scope.ip_array)
      ? scope.ip_array
      : (st === 'ip' ? rawScopeArr : []);
  }

  const dedup = (arr) => {
    const seen = new Set();
    const out = [];
    for (const item of arr || []) {
      const val = String(item || '').trim();
      if (val && !seen.has(val.toLowerCase())) {
        seen.add(val.toLowerCase());
        out.push(val);
      }
    }
    return out;
  };

  const cleanDomains = dedup(domainArray);
  const cleanIps = dedup(ipArray);
  const cleanScope = rawScopeArr.length > 0 ? dedup(rawScopeArr) : dedup([...cleanDomains, ...cleanIps]);
  const domainStatus = scope.domain_status && typeof scope.domain_status === 'object' ? scope.domain_status : {};

  return {
    scopeArray: cleanScope,
    domainArray: cleanDomains,
    ipArray: cleanIps,
    domainStatus,
  };
}

/**
 * 按快捷筛选口径提取资产组范围项，口径与后端 domain_stat 保持一致。
 * @param {object|null|undefined} scope
 * @param {'all'|'unprobed'|'domain'|'ip'} filter
 * @returns {string[]}
 */
export function extractScopeQuickTargets(scope, filter = 'all') {
  const { scopeArray, domainArray, ipArray, domainStatus } = normalizeScopeArrays(scope);
  if (filter === 'domain') return [...domainArray];
  if (filter === 'ip') return [...ipArray];
  if (filter === 'unprobed') {
    return scopeArray.filter((item) => {
      const meta = domainStatus[item];
      const st = meta && typeof meta === 'object' ? (meta.status || 'unprobed') : 'unprobed';
      return st === 'unprobed';
    });
  }
  return [...scopeArray];
}

/**
 * 计算快捷筛选按钮数量，与实际填充项列表严格同源。
 * @param {object|null|undefined} scope
 */
export function getScopeFilterCounts(scope) {
  return {
    all: extractScopeQuickTargets(scope, 'all').length,
    unprobed: extractScopeQuickTargets(scope, 'unprobed').length,
    domain: extractScopeQuickTargets(scope, 'domain').length,
    ip: extractScopeQuickTargets(scope, 'ip').length,
  };
}

export function parseIpv4ToInt(token) {
  if (!token || typeof token !== 'string') return null;
  const match = IPV4_RE.exec(token.trim());
  if (!match) return null;
  let value = 0;
  for (let i = 1; i <= 4; i += 1) {
    const part = match[i];
    if (!IPV4_OCTET_RE.test(part)) return null;
    const octet = Number(part);
    if (!Number.isInteger(octet) || octet < 0 || octet > 255) return null;
    value = ((value << 8) | octet) >>> 0;
  }
  return value;
}

export function intToIpv4(value) {
  const n = value >>> 0;
  return `${(n >>> 24) & 255}.${(n >>> 16) & 255}.${(n >>> 8) & 255}.${n & 255}`;
}

/**
 * 识别不可被 RiskCruising 直接扫描的 CIDR 网段或 IP 区间（不含协议前缀）。
 */
export function isIpRangeOrCidr(raw) {
  const token = String(raw || '').trim();
  if (!token || token.includes('://')) return false;
  return CIDR_RE.test(token) || ANY_IP_RANGE_RE.test(token);
}

/**
 * 从资产组范围项中筛出可直接用于风险巡航的域名与单 IP，并分离需先侦查的 CIDR/IP 区间。
 */
export function extractRiskDirectScopeEntries(scope) {
  const { scopeArray } = normalizeScopeArrays(scope);
  const directEntries = [];
  const skippedRanges = [];
  for (const item of scopeArray) {
    if (isIpRangeOrCidr(item)) skippedRanges.push(item);
    else directEntries.push(item);
  }
  return { directEntries, skippedRanges };
}

/**
 * 检测风险巡航目标串中的 CIDR 网段与 IP 区间（无论是否绑定资产组均可预检）。
 */
export function findUnsupportedRiskTargets(target) {
  return splitRawTargets(target).filter((item) => isIpRangeOrCidr(item));
}

/**
 * 解析单个 IPv4 / CIDR / 短范围 / 全范围 为无符号闭区间 [start, end]。
 * @param {string} raw
 * @returns {{start: number, end: number}|null}
 */
export function parseIpInterval(raw) {
  if (!raw || typeof raw !== 'string') return null;
  const token = raw.trim();
  if (!token || /\s/.test(token)) return null;

  const single = parseIpv4ToInt(token);
  if (single !== null) {
    return { start: single, end: single };
  }

  if (token.includes('/')) {
    const parts = token.split('/');
    if (parts.length !== 2 || !IPV4_PREFIX_RE.test(parts[1])) return null;
    const base = parseIpv4ToInt(parts[0]);
    const prefix = Number(parts[1]);
    if (base === null || prefix < 0 || prefix > 32) return null;
    const mask = prefix === 0 ? 0 : (0xffffffff << (32 - prefix)) >>> 0;
    const start = (base & mask) >>> 0;
    const end = (start | (~mask >>> 0)) >>> 0;
    return { start, end };
  }

  const shortMatch = SHORT_IPV4_RANGE_RE.exec(token);
  if (shortMatch) {
    const [, prefix, startStr, endStr] = shortMatch;
    if (!IPV4_OCTET_RE.test(endStr)) return null;
    const start = parseIpv4ToInt(`${prefix}${startStr}`);
    const end = parseIpv4ToInt(`${prefix}${endStr}`);
    if (start !== null && end !== null && end >= start) {
      return { start, end };
    }
    return null;
  }

  if (token.includes('-')) {
    const parts = token.split('-');
    if (parts.length === 2) {
      const start = parseIpv4ToInt(parts[0]);
      const end = parseIpv4ToInt(parts[1]);
      if (start !== null && end !== null && end >= start) {
        return { start, end };
      }
    }
  }

  return null;
}

/**
 * 将 IPv4 / CIDR / 短范围 / 全范围 规范化为与后端 normalize_ip_target 一致的标准存储字符串：
 * - 单 IP（含 /32 及起止相同的区间）→ 192.168.0.1
 * - 显式 CIDR → 网络地址/掩码（192.168.0.1/28 -> 192.168.0.0/28）
 * - IPv4 区间（start < end）→ 全写 起始IP-结束IP（192.168.0.1-15 -> 192.168.0.1-192.168.0.15）
 * 非 IPv4 目标返回 null。
 * @param {string} raw
 * @returns {string|null}
 */
export function normalizeIpScopeToken(raw) {
  if (!raw || typeof raw !== 'string') return null;
  const token = raw.trim();
  if (!token || /\s/.test(token)) return null;

  const single = parseIpv4ToInt(token);
  if (single !== null) {
    return intToIpv4(single);
  }

  if (token.includes('/')) {
    const parts = token.split('/');
    if (parts.length !== 2 || !IPV4_PREFIX_RE.test(parts[1])) return null;
    const base = parseIpv4ToInt(parts[0]);
    const prefix = Number(parts[1]);
    if (base === null || prefix < 0 || prefix > 32) return null;
    const mask = prefix === 0 ? 0 : (0xffffffff << (32 - prefix)) >>> 0;
    const start = (base & mask) >>> 0;
    return prefix === 32 ? intToIpv4(start) : `${intToIpv4(start)}/${prefix}`;
  }

  const interval = parseIpInterval(token);
  if (!interval) return null;
  if (interval.start === interval.end) {
    return intToIpv4(interval.start);
  }
  return `${intToIpv4(interval.start)}-${intToIpv4(interval.end)}`;
}

/**
 * 基于闭区间并集覆盖判定目标（单 IP / CIDR / IPv4 区间）是否完整落入资产组 ipArray 覆盖范围内。
 */
export function isIpTargetInScope(target, ipArray) {
  const interval = parseIpInterval(target);
  if (!interval) return false;

  const intervals = [];
  for (const scopeEntry of ipArray || []) {
    const scopeInterval = parseIpInterval(scopeEntry);
    if (scopeInterval) {
      intervals.push([scopeInterval.start, scopeInterval.end]);
    }
  }
  if (intervals.length === 0) return false;

  intervals.sort((a, b) => (a[0] - b[0]) || (a[1] - b[1]));
  const merged = [intervals[0]];
  for (let i = 1; i < intervals.length; i += 1) {
    const [s, e] = intervals[i];
    const prev = merged[merged.length - 1];
    if (s <= prev[1] + 1) {
      if (e > prev[1]) prev[1] = e;
    } else {
      merged.push([s, e]);
    }
  }

  return merged.some(([mStart, mEnd]) => interval.start >= mStart && interval.end <= mEnd);
}

function extractFuzzParentDomain(domain) {
  const norm = String(domain || '').trim().toLowerCase().replace(/\.+$/, '');
  const labels = norm.split('.');
  let lastFuzzIdx = -1;
  labels.forEach((label, idx) => {
    if (label.includes('{fuzz}')) lastFuzzIdx = idx;
  });
  if (lastFuzzIdx === -1) return '';
  return labels.slice(lastFuzzIdx + 1).join('.');
}

export function isDomainInScope(domain, domainArray) {
  if (!domain || typeof domain !== 'string') return false;
  let candidate = domain.trim().toLowerCase().replace(/\.+$/, '');
  if (!candidate) return false;

  if (candidate.includes('{fuzz}')) {
    candidate = extractFuzzParentDomain(candidate);
  }
  if (!isValidDomainSyntax(candidate)) return false;

  for (const rawScope of domainArray || []) {
    const scopeDomain = String(rawScope || '').trim().toLowerCase().replace(/\.+$/, '');
    if (!scopeDomain) continue;
    if (candidate === scopeDomain || candidate.endsWith(`.${scopeDomain}`)) {
      return true;
    }
  }
  return false;
}

/**
 * 提取 URL/host:port 的归一化 Origin 集合（用于与资产组已导入站点按 Origin 匹配，兼容路径如 /admin）。
 */
export function extractSiteOrigins(raw) {
  const token = String(raw || '').trim();
  if (!token || isIpRangeOrCidr(token)) return [];
  const hasScheme = token.includes('://');
  try {
    const parsed = new URL(hasScheme ? token : `http://${token}`);
    const host = (parsed.hostname || '').replace(/^\[|\]$/g, '').trim().toLowerCase().replace(/\.+$/, '');
    if (!host) return [];
    const hostFmt = host.includes(':') ? `[${host}]` : host;
    const port = parsed.port ? Number(parsed.port) : null;
    const schemes = hasScheme ? [parsed.protocol.replace(/:$/, '').toLowerCase()] : ['http', 'https'];
    const origins = [];
    for (const sch of schemes) {
      if (sch !== 'http' && sch !== 'https') continue;
      const defPort = sch === 'https' ? 443 : 80;
      if (!port || port === defPort) {
        origins.push(`${sch}://${hostFmt}`);
      } else {
        origins.push(`${sch}://${hostFmt}:${port}`);
      }
    }
    return origins;
  } catch {
    return [];
  }
}

/**
 * 解析风险巡航单条目标，识别 CIDR/区间（不支持）或 URL/host:port 中的主机名/单 IP。
 */
export function extractRiskTargetKind(rawToken) {
  const token = String(rawToken || '').trim();
  if (!token) return { kind: 'invalid', value: '' };

  if (isIpRangeOrCidr(token)) {
    return { kind: 'unsupported_range', value: token };
  }

  if (!token.includes('://') && parseIpv4ToInt(token) !== null) {
    return { kind: 'ip_target', value: token };
  }

  try {
    const candidate = token.includes('://') ? token : `http://${token}`;
    const parsed = new URL(candidate);
    const host = (parsed.hostname || '').replace(/^\[|\]$/g, '').trim().toLowerCase().replace(/\.+$/, '');
    if (!host) return { kind: 'invalid', value: token };
    if (parseIpv4ToInt(host) !== null) {
      return { kind: 'ip_target', value: host };
    }
    return { kind: 'domain', value: host };
  } catch {
    return { kind: 'invalid', value: token };
  }
}

/**
 * 对当前输入目标执行前端实时资产组边界预检（后端仍做权威兜底）。
 * @param {object} params
 * @param {string} params.target
 * @param {'task'|'risk_cruising'} params.taskTag
 * @param {object|null|undefined} params.scope
 * @param {string[]|Set<string>} [params.knownScopeSites] 已从该资产组导入的已知站点列表
 */
export function checkTargetsAgainstScope({ target, taskTag = 'task', scope, knownScopeSites = [] }) {
  const tokens = splitRawTargets(target);
  if (!scope || tokens.length === 0) {
    return {
      total: tokens.length,
      validTargets: tokens,
      outOfScope: [],
      unsupportedTargets: [],
      hasOutOfScope: false,
    };
  }

  const { domainArray, ipArray } = normalizeScopeArrays(scope);
  const knownOrigins = new Set();
  for (const s of knownScopeSites || []) {
    for (const origin of extractSiteOrigins(s)) {
      knownOrigins.add(origin);
    }
  }

  const validTargets = [];
  const outOfScope = [];
  const unsupportedTargets = [];

  for (const raw of tokens) {
    if (taskTag === 'risk_cruising') {
      const parsed = extractRiskTargetKind(raw);
      if (parsed.kind === 'unsupported_range') {
        unsupportedTargets.push(raw);
        continue;
      }
      let matched = false;
      if (parsed.kind === 'ip_target') {
        matched = isIpTargetInScope(parsed.value, ipArray);
      } else if (parsed.kind === 'domain') {
        matched = isDomainInScope(parsed.value, domainArray);
      }
      if (!matched && knownOrigins.size > 0) {
        const origins = extractSiteOrigins(raw);
        if (origins.some((o) => knownOrigins.has(o))) {
          matched = true;
        }
      }
      if (matched) validTargets.push(raw);
      else outOfScope.push(raw);
    } else {
      if (raw.includes('://')) {
        const urlHost = extractValidTaskUrlHost(raw);
        if (!urlHost) {
          unsupportedTargets.push(raw);
          continue;
        }
        const matched = parseIpv4ToInt(urlHost) !== null
          ? isIpTargetInScope(urlHost, ipArray)
          : isDomainInScope(urlHost, domainArray);
        if (matched) validTargets.push(raw);
        else outOfScope.push(raw);
      } else {
        const lower = raw.toLowerCase();
        const matched = parseIpInterval(lower) !== null
          ? isIpTargetInScope(lower, ipArray)
          : isDomainInScope(lower, domainArray);
        if (matched) validTargets.push(raw);
        else outOfScope.push(raw);
      }
    }
  }

  return {
    total: tokens.length,
    validTargets,
    outOfScope,
    unsupportedTargets,
    hasOutOfScope: outOfScope.length > 0,
  };
}

/**
 * 从当前目标文本中移除指定条目，保持其余目标整洁分行展示。
 * @param {string} target
 * @param {string[]} dropList
 * @returns {string}
 */
export function removeOutOfScopeTargets(target, dropList) {
  const dropSet = new Set();
  for (const raw of dropList || []) {
    const lower = String(raw || '').trim().toLowerCase();
    if (!lower) continue;
    dropSet.add(lower);
    const norm = normalizeIpScopeToken(lower);
    if (norm) dropSet.add(norm);
  }
  if (dropSet.size === 0) return target || '';
  return splitRawTargets(target)
    .filter((item) => {
      const lower = item.toLowerCase();
      if (dropSet.has(lower)) return false;
      const norm = normalizeIpScopeToken(lower);
      if (norm && dropSet.has(norm)) return false;
      const urlHost = extractValidTaskUrlHost(item);
      if (urlHost && dropSet.has(urlHost)) return false;
      return true;
    })
    .join('\n');
}

/**
 * 汇总策略已启用的风险巡航检测能力（PoC / 弱口令 / Nuclei / 文件泄露）。
 */
export function summarizePolicyRiskCapabilities(policyRecord) {
  const p = policyRecord?.policy || {};
  const pocCount = Array.isArray(p.poc_config) ? p.poc_config.filter((x) => x && x.enable).length : 0;
  const bruteCount = Array.isArray(p.brute_config) ? p.brute_config.filter((x) => x && x.enable).length : 0;
  const nucleiEnabled = Boolean(p.site_config?.nuclei_scan);
  const fileLeakEnabled = Boolean(p.file_leak || p.site_config?.file_leak);
  return {
    pocCount,
    bruteCount,
    nucleiEnabled,
    fileLeakEnabled,
    hasAnyRiskPlugin: pocCount > 0 || bruteCount > 0 || nucleiEnabled || fileLeakEnabled,
  };
}

/**
 * 拼装策略下发默认任务名：未选组为「类型-策略名」，选组后为「类型-资产组名-策略名」。
 */
export function buildPolicyTaskName({ taskTag, policyName, scopeName, t }) {
  const prefix = taskTag === 'risk_cruising'
    ? (t ? t('tasks.riskScanningTask') : '风险巡航任务')
    : (t ? t('tasks.assetDiscoveryTasks') : '资产侦查任务');
  const pName = String(policyName || '').trim();
  const sName = String(scopeName || '').trim();
  if (sName && pName) return `${prefix}-${sName}-${pName}`;
  if (pName) return `${prefix}-${pName}`;
  if (sName) return `${prefix}-${sName}`;
  return prefix;
}
