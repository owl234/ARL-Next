import assert from 'node:assert/strict';
import test, { afterEach } from 'node:test';
import { i18n } from '../src/i18n/index.js';
import {
  countExpandedTargetIps,
  describeBlockedSeedSites,
  describeSeedSites,
  describeTaskFanout,
  estimateDirectScanWarning,
  estimateTaskFanout,
  extractValidTaskUrlHost,
  urlTargetToHost,
} from '../src/utils/targetParse.js';
import { urlTargetToSeedSite } from '../src/utils/scopeTargetCheck.js';

afterEach(() => { i18n.global.locale.value = 'zh-CN'; });

const counts = (target) => {
  const { ipCount, domainCount, taskCount, total, urlCount } = estimateTaskFanout(target);
  return { ipCount, domainCount, taskCount, total, urlCount };
};

test('issue #98 验收样例：2 个域名任务加 1 个 IP 任务，与后端结果一致', () => {
  const target = 'https://a.b.test.com:8090/abc?q=123\nhttp://1.2.3.4:8080/x\nexample.com';
  assert.deepEqual(counts(target), { ipCount: 1, domainCount: 2, taskCount: 3, total: 3, urlCount: 2 });
});

test('URL 只保留主机名，去掉用户信息、端口、路径、查询参数和片段', () => {
  for (const target of [
    'https://www.example.com:8443',
    'https://www.example.com/admin/login.php',
    'https://www.example.com?q=1&page=2',
    'https://www.example.com/#/dashboard',
    'https://user:pass@www.example.com:8443/a/b?q=1#frag',
    'http://www.example.com:/empty-port',
  ]) {
    assert.equal(urlTargetToHost(target), 'www.example.com', target);
    assert.equal(extractValidTaskUrlHost(target), 'www.example.com', target);
  }
});

test('IPv4 URL 计入 IP 任务，URL 中的 /24 是路径而不是掩码段', () => {
  assert.deepEqual(counts('http://192.0.2.10:8080/login?next=/'), { ipCount: 1, domainCount: 0, taskCount: 1, total: 1, urlCount: 1 });
  assert.equal(urlTargetToHost('http://192.0.2.0/24'), '192.0.2.0');
  assert.equal(extractValidTaskUrlHost('http://192.0.2.0/24'), '192.0.2.0');
});

test('IPv6 URL 去掉方括号，冒号不会截断地址；但任务 URL 主机校验拒绝 IPv6', () => {
  assert.equal(urlTargetToHost('http://[2001:db8::1]:8080/x'), '2001:db8::1');
  assert.equal(urlTargetToHost('https://[2001:db8::1]/'), '2001:db8::1');
  assert.equal(extractValidTaskUrlHost('http://[2001:db8::1]:8080/x'), null);
});

test('大写 scheme 和主机名统一转小写后与普通域名合并', () => {
  assert.equal(urlTargetToHost('HTTP://WWW.EXAMPLE.COM/Path'), 'www.example.com');
  assert.deepEqual(counts('HTTPS://WWW.Example.COM:8443/A?B=1 www.example.com'),
    { ipCount: 0, domainCount: 1, taskCount: 1, total: 1, urlCount: 1 });
});

test('非 http/https、端口 0、畸形 URL 以及主机位为 IP 区间或 fuzz 模板均不作为有效任务 URL', () => {
  for (const target of [
    'ftp://www.example.com/pub',
    'ws://www.example.com/socket',
    'file:///etc/passwd',
    'https:///path',
    'http://www.example.com:0/',
    'http://www.example.com:000/',
    'http://www.example.com:abc/',
    'http://www.example.com:65536/',
    'http://[2001:db8::1/',
  ]) {
    assert.equal(urlTargetToHost(target), null, target);
    assert.equal(extractValidTaskUrlHost(target), null, target);
  }
  for (const target of [
    'http://192.0.2.1-15/login',
    'http://192.0.2.1-192.0.2.15/',
    'http://{fuzz}.example.com/a',
  ]) {
    assert.equal(extractValidTaskUrlHost(target), null, target);
    assert.deepEqual(counts(target), { ipCount: 0, domainCount: 0, taskCount: 0, total: 0, urlCount: 0 }, target);
    assert.equal(describeTaskFanout(target).text, '', target);
    assert.equal(countExpandedTargetIps(target), 0, target);
  }
  assert.deepEqual(counts('ftp://www.example.com/pub'), { ipCount: 0, domainCount: 0, taskCount: 0, total: 0, urlCount: 0 });
  assert.equal(describeTaskFanout('ftp://www.example.com/pub').text, '');
});

test('IDN 国际化域名 URL 与后端 IDNA 口径对齐，正常提取并计数', () => {
  assert.equal(extractValidTaskUrlHost('https://münchen.de:8443/path'), 'münchen.de');
  assert.equal(extractValidTaskUrlHost('https://中国.cn/index'), '中国.cn');
  assert.deepEqual(counts('https://münchen.de:8443/path\nhttps://中国.cn/index'),
    { ipCount: 0, domainCount: 2, taskCount: 2, total: 2, urlCount: 2 });
});

test('超长输入按线性时间解析，输入框预告不会卡顿', () => {
  for (const target of [`http://${'a@'.repeat(50000)}:x`, `http://www.example.com:${'9'.repeat(5000)}/`]) {
    const started = performance.now();
    assert.equal(urlTargetToHost(target), null);
    assert.ok(performance.now() - started < 1000);
  }
});

test('普通目标不受影响', () => {
  for (const target of ['example.com', '192.0.2.1', '192.0.2.0/24', '192.0.2.1-15', '{fuzz}.example.com']) {
    assert.equal(urlTargetToHost(target), null, target);
  }
  assert.deepEqual(counts('192.0.2.1, 192.0.2.0/24, example.test, example.test, other.test'),
    { ipCount: 2, domainCount: 2, taskCount: 3, total: 4, urlCount: 0 });
});

test('URL 与普通域名、IP、IPv4 单点区间混合时按主机名去重', () => {
  const target = 'example.com, https://example.com/a, HTTP://EXAMPLE.COM:8080/b\n'
    + '192.0.2.0/24 http://192.0.2.1/ 192.0.2.1 192.0.2.1-192.0.2.1 https://www.example.com?q=1 www.example.com';
  assert.deepEqual(counts(target), { ipCount: 2, domainCount: 2, taskCount: 3, total: 4, urlCount: 4 });
});

test('预告文案在三种语言下消除同主机多条 URL 去重后的口径歧义，没有 URL 时沿用原文案', () => {
  const target = 'https://a.b.test.com:8090/abc?q=123\nhttps://a.b.test.com:8443/login';
  const expected = {
    'zh-CN': [/共识别 1 个去重目标/, /合计创建 1 个任务/, /输入包含 2 条 URL，已提取主机名并去重；其中 2 个带非缺省端口或路径的地址会直接作为站点探测，探测时不带查询参数/],
    'en-US': [/Unique targets: 1/, /Tasks to create: 1/, /2 input URL\(s\) were reduced to host names and deduplicated; 2 address\(es\) with a non-default port or a path will be probed directly as sites\. Query strings are not sent/],
    'ru-RU': [/Уникальных целей: 1/, /Задач к созданию: 1/, /Из 2 входных URL извлечены имена хостов с дедупликацией; адресов с нестандартным портом или путём, которые будут проверены напрямую как сайты: 2\. Параметры запроса не отправляются/],
  };
  for (const [locale, patterns] of Object.entries(expected)) {
    i18n.global.locale.value = locale;
    const hint = describeTaskFanout(target);
    assert.equal(hint.taskCount, 1, locale);
    assert.equal(hint.total, 1, locale);
    for (const pattern of patterns) assert.match(hint.text, pattern, locale);
    assert.doesNotMatch(describeTaskFanout('example.com').text, /URL/, locale);
  }
});

test('URL 的非缺省端口和路径转换为站点种子，写法与后端一致', () => {
  const cases = {
    'https://a.b.test.com:8090/abc?q=123': 'https://a.b.test.com:8090/abc',
    'http://1.2.3.4:8080/x': 'http://1.2.3.4:8080/x',
    'https://www.example.com:8443/': 'https://www.example.com:8443',
    'https://www.example.com:443/Admin/': 'https://www.example.com/Admin/',
    'http://www.example.com:443': 'http://www.example.com:443',
    'http://www.example.com:08080/x': 'http://www.example.com:8080/x',
    'HTTPS://user:pass@WWW.Example.COM:8443/CaseSensitive#frag': 'https://www.example.com:8443/CaseSensitive',
    'http://www.example.com/x/%2e%2e/%61dmin': 'http://www.example.com/admin',
    'http://www.example.com/a%2fb|[c]^': 'http://www.example.com/a%2Fb%7C%5Bc%5D%5E',
    'http://www.example.com/a\\b': 'http://www.example.com/a%5Cb',
    'http://www.example.com/100%/%61': 'http://www.example.com/100%25/%2561',
    'http://www.example.com/中': 'http://www.example.com/%E4%B8%AD',
    'http://192.0.2.0/24': 'http://192.0.2.0/24',
  };
  for (const [target, expected] of Object.entries(cases)) {
    assert.equal(urlTargetToSeedSite(target), expected, target);
    assert.equal(urlTargetToSeedSite(expected), expected, expected);
  }
  for (const target of [
    'https://www.example.com', 'https://www.example.com:443/', 'http://www.example.com:80/?q=1', 'https://www.example.com/#/login',
    'www.example.com', '192.0.2.0/24', '192.0.2.1-15', '{fuzz}.example.com', 'http://192.0.2.1-15:8080/x',
    'http://{fuzz}.example.com:8080/x', 'http://[2001:db8::1]:8080/x', 'ftp://www.example.com:2121/x',
    `https://www.example.com/${'a'.repeat(200)}`, `https://www.example.com/a?${'b'.repeat(2000)}`, '', null,
  ]) {
    assert.equal(urlTargetToSeedSite(target), null, String(target));
  }
});

test('种子数量按归一化后的地址去重，路径区分大小写，缺省端口加根路径不计入', () => {
  const seeds = (target) => estimateTaskFanout(target).seedCount;
  assert.equal(seeds('https://www.example.com:8443/a?x=1\nHTTPS://WWW.example.com:8443/a#top, https://www.example.com:8443/A'), 2);
  assert.equal(seeds('https://www.example.com/ http://192.0.2.1:80 example.com 192.0.2.0/24'), 0);
  assert.equal(seeds(''), 0);
});

test('端口在策略排除端口中的地址不计入直接探测的数量，并在预告里单独说明', () => {
  const target = 'https://www.example.com:8443/a\nhttp://www.example.com:8080/b\nhttps://www.example.com/c http://192.0.2.1:9001/';
  const seeds = (excludePorts) => {
    const { seedCount, blockedSeedCount } = estimateTaskFanout(target, excludePorts);
    return [seedCount, blockedSeedCount];
  };
  for (const [excludePorts, expected] of [
    [undefined, [4, 0]], ['', [4, 0]], ['22', [4, 0]], ['8443', [3, 1]], ['443', [3, 1]],
    ['8000-8100,8443', [2, 2]], ['1-65535', [0, 4]],
  ]) {
    assert.deepEqual(seeds(excludePorts), expected, String(excludePorts));
  }

  const notes = {
    'zh-CN': /另有 2 个地址的端口在策略的排除端口中，不会探测/,
    'en-US': /2 more address\(es\) use a port excluded by the policy and will not be probed/,
    'ru-RU': /Адресов с портом, исключённым политикой, которые не будут проверены: 2/,
  };
  for (const [locale, pattern] of Object.entries(notes)) {
    i18n.global.locale.value = locale;
    assert.match(describeTaskFanout(target, '8000-8100,8443').text, pattern, locale);
    assert.doesNotMatch(describeTaskFanout(target, '22').text, pattern, locale);
    assert.equal(describeTaskFanout(target, '').text, describeTaskFanout(target).text, locale);
    assert.equal(describeTaskFanout('example.com', '80').text, describeTaskFanout('example.com').text, locale);
  }
});

test('创建任务后汇总未加入任务的种子，展示时不带查询参数，最多列出 5 个', () => {
  const tasks = [
    { options: { seed_sites: ['http://a.example.com:81/x'], blocked_seed_sites: ['https://a.example.com:8443/a?token=1'] } },
    { options: {} },
    { options: { blocked_seed_sites: ['http://192.0.2.1:8080/b'] } },
  ];
  for (const [locale, count] of [['zh-CN', /2 个/], ['en-US', /\(2,/], ['ru-RU', /\(2,/]]) {
    i18n.global.locale.value = locale;
    const text = describeBlockedSeedSites(tasks);
    assert.match(text, count, locale);
    assert.ok(text.includes('https://a.example.com:8443/a') && text.includes('http://192.0.2.1:8080/b'), locale);
    assert.doesNotMatch(text, /token|a\.example\.com:81/, locale);
  }
  for (const empty of [undefined, null, [], [{}], [{ options: { seed_sites: ['http://a.example.com:81/x'] } }]]) {
    assert.equal(describeBlockedSeedSites(empty), '');
  }

  const many = Array.from({ length: 6 }, (_, index) => `http://a.example.com:81/${index}?q=1`);
  const text = describeSeedSites('tasks.seedSitesFromUrls', many);
  assert.ok(text.includes('http://a.example.com:81/4 …') && !text.includes('http://a.example.com:81/5'));
  assert.equal(describeSeedSites('tasks.seedSitesFromUrls', undefined), '');
});

test('大网段提醒按 URL 解析后的主机名计数，与裸 IP 一致', () => {
  const allPorts = (target) => estimateDirectScanWarning({
    target, portScanEnabled: true, portScanType: 'port_all.txt', hostDiscoveryMode: 'skip',
  });
  const urls = 'http://192.0.2.1:8080/x\nhttp://192.0.2.2/\nhttps://192.0.2.3:8443/?q=1';
  assert.equal(countExpandedTargetIps(urls), 3);
  assert.deepEqual(allPorts(urls), allPorts('192.0.2.1\n192.0.2.2\n192.0.2.3'));
  assert.equal(allPorts(urls).show, true);
  assert.equal(countExpandedTargetIps('http://192.0.2.1/ 192.0.2.1 192.0.2.1-192.0.2.1 HTTP://192.0.2.1:8080/x'), 1);
  assert.equal(countExpandedTargetIps('https://www.example.com:8443/a https://my-site.example.com/'), 0);
});
