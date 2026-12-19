import { i18n } from '../i18n/index.js';

const taskText = (key, params) => i18n.global.t(key, params);

/**
 * 任务目标解析工具（与后端 app/helpers/task.py 的 target2list / get_ip_domain_list 保持一致）
 *
 * 后端下发规则：
 *   - 所有目标按「逗号或任意空白符」切分、去空、去重；
 *   - http / https URL 只保留主机名，端口、路径、查询参数和片段都会去掉；
 *   - 同一批目标中，所有 IP / IP 掩码段会被合并为【1 个】任务；
 *   - 其余每个域名【各自建立 1 个独立任务】。
 * 因此「探测目标」文本框的输入行数与实际创建的任务数并非一一对应，
 * 本模块用于在提交前向用户如实预告将创建的任务数量与构成。
 */

// IPv4 及 CIDR 掩码段（与后端 is_vaild_ip_target 的判定范围对齐）
const IP_OR_CIDR_RE = /^(?:\d{1,3}\.){3}\d{1,3}(?:\/\d{1,2})?$/;

const URL_TARGET_SCHEMES = ['http', 'https'];

/**
 * 将原始目标字符串切分为去重后的目标列表。
 * @param {string} target 用户输入的原始目标
 * @returns {string[]} 清洗后的目标列表
 */
export function splitTargets(target) {
  if (!target || typeof target !== 'string') return [];
  const parts = target.trim().toLowerCase().split(/[,\s]+/).filter(Boolean);
  return Array.from(new Set(parts));
}

/**
 * 把 http / https URL 还原为主机名（IPv6 去掉方括号），规则与后端 url_target_to_host 相同：
 * scheme://[用户信息@]主机[:端口][/路径][?查询][#片段]，只用线性的字符串切分，输入很长时也不会卡顿。
 * 不是 URL 或 URL 无效时返回 null，由后端在提交时给出具体错误。
 * @param {string} item 单个已转小写的目标
 * @returns {string|null} 主机名
 */
export function urlTargetToHost(item) {
  const sep = item.indexOf('://');
  if (sep < 0 || !URL_TARGET_SCHEMES.includes(item.slice(0, sep).toLowerCase())) return null;

  // 主机部分到第一个 / ? # 为止，其中最后一个 @ 之前是用户信息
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

  if (!/^[0-9]*$/.test(port) || Number(port) > 65535) return null;
  return host.toLowerCase() || null;
}

/**
 * 预估该目标串将创建的任务数量与构成，不发起任何请求。
 * @param {string} target 用户输入的原始目标
 * @returns {{ipCount: number, domainCount: number, taskCount: number, total: number, urlCount: number}}
 *   ipCount: 归并进同一个任务的 IP / CIDR 目标数
 *   domainCount: 将各自建任务的域名数
 *   taskCount: 实际将创建的任务总数（IP 段非空时 +1）
 *   total: URL 还原为主机名并去重后的目标总数
 *   urlCount: 被还原为主机名的 URL 数
 */
export function estimateTaskFanout(target) {
  const hosts = new Set();
  let urlCount = 0;

  splitTargets(target).forEach((item) => {
    const host = urlTargetToHost(item);
    if (host) urlCount += 1;
    hosts.add(host || item);
  });

  let ipCount = 0;
  let domainCount = 0;
  hosts.forEach((item) => {
    // 对齐后端分流顺序：先判 IP / CIDR，其余归入域名筐
    if (IP_OR_CIDR_RE.test(item)) {
      ipCount += 1;
    } else {
      domainCount += 1;
    }
  });

  return {
    ipCount,
    domainCount,
    taskCount: (ipCount > 0 ? 1 : 0) + domainCount,
    total: hosts.size,
    urlCount
  };
}

/**
 * 生成面向用户的目标构成说明，用于提交前预告。
 * @param {string} target 用户输入的原始目标
 * @returns {{taskCount: number, total: number, text: string}} text 为可直接展示的说明文案
 */
export function describeTaskFanout(target) {
  const { ipCount, domainCount, taskCount, total, urlCount } = estimateTaskFanout(target);
  if (total === 0) {
    return { taskCount: 0, total: 0, text: '' };
  }

  const segments = [];
  if (ipCount > 0) {
    segments.push(taskText('tasks.fanoutIp', { count: ipCount }));
  }
  if (domainCount > 0) {
    segments.push(taskText('tasks.fanoutDomain', { count: domainCount }));
  }

  const params = { total, segments: segments.join(taskText('tasks.listSeparator')), count: taskCount };
  // 粘贴了 URL 时说明只取主机名，避免用户以为端口和路径会被扫描
  const text = urlCount > 0
    ? taskText('tasks.fanoutSummaryWithUrls', { ...params, urls: urlCount })
    : taskText('tasks.fanoutSummary', params);

  return { taskCount, total, text };
}

const IPV4_RE = /^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/;
const SHORT_IPV4_RANGE_RE = /^(\d{1,3}\.\d{1,3}\.\d{1,3}\.)(\d{1,3})-(\d{1,3})$/;
const ALL_PORT_SCAN_TYPES = new Set(['all', 'port_all', 'port_all.txt']);
const WIDE_PORT_SCAN_TYPES = new Set([
  'top100', 'port_top100', 'port_top100.txt',
  'top1000', 'port_top1000', 'port_top1000.txt',
  'test'
]);

function parseIpv4ToInt(token) {
  const match = IPV4_RE.exec(token);
  if (!match) return null;
  let value = 0;
  for (let i = 1; i <= 4; i += 1) {
    const octet = Number(match[i]);
    if (!Number.isInteger(octet) || octet < 0 || octet > 255) return null;
    value = ((value << 8) | octet) >>> 0;
  }
  return value;
}

function countSingleExpandedIps(token) {
  if (!token) return 0;
  if (parseIpv4ToInt(token) !== null) return 1;

  if (token.includes('/')) {
    const parts = token.split('/');
    if (parts.length === 2 && /^\d{1,2}$/.test(parts[1]) && parseIpv4ToInt(parts[0]) !== null) {
      const prefix = Number(parts[1]);
      if (prefix >= 0 && prefix <= 32) {
        return Math.pow(2, 32 - prefix);
      }
    }
    return 0;
  }

  const shortMatch = SHORT_IPV4_RANGE_RE.exec(token);
  if (shortMatch) {
    const [, prefix, startStr, endStr] = shortMatch;
    const start = Number(startStr);
    const end = Number(endStr);
    if (parseIpv4ToInt(`${prefix}${startStr}`) !== null && end >= start && end <= 255) {
      return end - start + 1;
    }
    return 0;
  }

  if (token.includes('-')) {
    const parts = token.split('-');
    if (parts.length === 2) {
      const startInt = parseIpv4ToInt(parts[0].trim());
      const endInt = parseIpv4ToInt(parts[1].trim());
      if (startInt !== null && endInt !== null && endInt >= startInt) {
        return endInt - startInt + 1;
      }
    }
  }

  return 0;
}

/**
 * 估算原始目标串中已知 IPv4 / CIDR / IP 区间展开后的地址总数（域名解析数提交前未知，不计入）。
 * @param {string} target 用户输入的目标串
 * @returns {number} 展开后的 IPv4 数量
 */
export function countExpandedTargetIps(target) {
  // 粘贴的 URL 与后端一致，按解析后的主机名计数，同一主机只计一次
  const hosts = new Set(splitTargets(target).map((token) => urlTargetToHost(token) || token));
  return Array.from(hosts).reduce((sum, token) => sum + countSingleExpandedIps(token), 0);
}

/**
 * 在启用端口扫描且使用默认直扫（-Pn）时，对较大规模 IP 搭配宽端口/全端口输出非阻塞耗时提醒。
 */
export function estimateDirectScanWarning({ target, portScanEnabled, portScanType, hostDiscoveryMode }) {
  const empty = { show: false, ipCount: 0, scope: '', text: '' };
  if (!portScanEnabled || (hostDiscoveryMode || 'skip') !== 'skip') {
    return empty;
  }
  const normalizedType = String(portScanType || '').trim().toLowerCase();
  let threshold = null;
  let scope = '';
  if (ALL_PORT_SCAN_TYPES.has(normalizedType)) {
    threshold = 2;
    scope = 'all';
  } else if (WIDE_PORT_SCAN_TYPES.has(normalizedType)) {
    threshold = 16;
    scope = 'wide';
  } else {
    return empty;
  }

  const ipCount = countExpandedTargetIps(target);
  if (ipCount <= threshold) {
    return empty;
  }
  return {
    show: true,
    ipCount,
    scope,
    text: taskText('tasks.hostDiscoveryLargeDirectWarning', { count: ipCount.toLocaleString() })
  };
}
