import { i18n } from '../i18n/index.js';
import {
  parseIpInterval,
  normalizeIpScopeToken,
  urlTargetToHost,
  extractValidTaskUrlHost,
  urlTargetToSeedSite,
} from './scopeTargetCheck.js';

export { urlTargetToHost, extractValidTaskUrlHost };

const taskText = (key, params) => i18n.global.t(key, params);

/**
 * 任务目标解析工具（与后端 app/helpers/task.py 的 target2list / get_ip_domain_list 保持一致）
 *
 * 后端下发规则：
 *   - 所有目标按「逗号或任意空白符」切分、去空、规整 IP/CIDR/区间并去重；
 *   - 同一批目标中，所有 IP / IP 区间 / CIDR 段会被合并为【1 个】任务；
 *   - 其余每个域名【各自建立 1 个独立任务】。
 * 因此「探测目标」文本框的输入行数与实际创建的任务数并非一一对应，
 * 本模块用于在提交前向用户如实预告将创建的任务数量与构成。
 */

/**
 * 将原始目标字符串切分为去重后的目标列表（等价 IP 区间/CIDR 规整去重）。
 * @param {string} target 用户输入的原始目标
 * @returns {string[]} 清洗后的目标列表
 */
export function splitTargets(target) {
  if (!target || typeof target !== 'string') return [];
  const parts = target.trim().toLowerCase().split(/[,\s]+/).filter(Boolean);
  const seen = new Set();
  const result = [];
  for (const part of parts) {
    const normIp = normalizeIpScopeToken(part);
    const key = normIp || part;
    if (!seen.has(key)) {
      seen.add(key);
      result.push(key);
    }
  }
  return result;
}

/**
 * 预估该目标串将创建的任务数量与构成，不发起任何请求。
 * @param {string} target 用户输入的原始目标
 * @returns {{ipCount: number, domainCount: number, taskCount: number, total: number}}
 *   ipCount: 归并进同一个任务的 IP / IP 区间 / CIDR 目标数
 *   domainCount: 将各自建任务的域名数
 *   taskCount: 实际将创建的任务总数（IP 段非空时 +1）
 *   total: 去重后的目标总数
 */
export function estimateTaskFanout(target, excludePorts) {
  const hosts = new Set();
  let urlCount = 0;

  splitTargets(target).forEach((item) => {
    if (item.includes('://')) {
      const urlHost = extractValidTaskUrlHost(item);
      if (urlHost) {
        urlCount += 1;
        hosts.add(urlHost);
      }
      return;
    }
    hosts.add(item);
  });

  let ipCount = 0;
  let domainCount = 0;

  hosts.forEach((item) => {
    // 对齐后端分流顺序：先判 IP / CIDR / IPv4 区间，其余归入域名筐
    if (parseIpInterval(item) !== null) {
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
    urlCount,
    ...countSeedSites(target, excludePorts)
  };
}

function countSeedSites(target, excludePorts) {
  const items = String(target || '').split(/[,\s]+/).filter((item) => item.includes('://'));
  const sites = [...new Set(items.map(urlTargetToSeedSite).filter(Boolean))];
  const ranges = String(excludePorts || '').split(',').filter(Boolean).map((part) => part.split('-').map(Number));
  const blockedSeedCount = sites.filter((site) => {
    const [, scheme, explicitPort] = site.match(/^(https?):\/\/[^/:]+(?::(\d+))?/);
    const port = Number(explicitPort || (scheme === 'https' ? 443 : 80));
    return ranges.some(([start, end = start]) => start <= port && port <= end);
  }).length;
  return { seedCount: sites.length - blockedSeedCount, blockedSeedCount };
}

export function describeSeedSites(key, sources) {
  if (!Array.isArray(sources) || sources.length === 0) return '';
  const sites = sources.slice(0, 5).map((source) => urlTargetToSeedSite(source) || source).join(taskText('tasks.listSeparator'));
  return taskText(key, { count: sources.length, sites: sources.length > 5 ? `${sites} …` : sites });
}

export function describeBlockedSeedSites(tasks) {
  const sources = (Array.isArray(tasks) ? tasks : []).flatMap((task) => task?.options?.blocked_seed_sites || []);
  return describeSeedSites('tasks.blockedSeedSites', sources);
}

/**
 * 生成面向用户的目标构成说明，用于提交前预告。
 * @param {string} target 用户输入的原始目标
 * @returns {{taskCount: number, total: number, text: string}} text 为可直接展示的说明文案
 */
export function describeTaskFanout(target, excludePorts) {
  const { ipCount, domainCount, taskCount, total, urlCount, seedCount, blockedSeedCount } = estimateTaskFanout(target, excludePorts);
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
  let text = urlCount > 0
    ? taskText('tasks.fanoutSummaryWithUrls', { ...params, urls: urlCount, seeds: seedCount })
    : taskText('tasks.fanoutSummary', params);
  if (blockedSeedCount > 0) {
    text += taskText('tasks.fanoutBlockedSeeds', { count: blockedSeedCount });
  }

  return { taskCount, total, text };
}

const ALL_PORT_SCAN_TYPES = new Set(['all', 'port_all', 'port_all.txt']);
const WIDE_PORT_SCAN_TYPES = new Set([
  'top100', 'port_top100', 'port_top100.txt',
  'top1000', 'port_top1000', 'port_top1000.txt',
  'test'
]);

function countSingleExpandedIps(token) {
  const interval = parseIpInterval(token);
  if (!interval) return 0;
  return interval.end - interval.start + 1;
}

/**
 * 估算原始目标串中已知 IPv4 / CIDR / IP 区间展开后的地址总数（域名解析数提交前未知，不计入）。
 * @param {string} target 用户输入的目标串
 * @returns {number} 展开后的 IPv4 数量
 */
export function countExpandedTargetIps(target) {
  const hosts = new Set();
  for (const token of splitTargets(target)) {
    if (token.includes('://')) {
      const urlHost = extractValidTaskUrlHost(token);
      if (urlHost) hosts.add(urlHost);
    } else {
      hosts.add(token);
    }
  }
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
