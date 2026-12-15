import assert from 'node:assert/strict';
import test, { afterEach } from 'node:test';
import { i18n } from '../src/i18n/index.js';
import {
  countExpandedTargetIps, describeTaskFanout, estimateDirectScanWarning, estimateTaskFanout, urlTargetToHost
} from '../src/utils/targetParse.js';

afterEach(() => { i18n.global.locale.value = 'zh-CN'; });

const counts = target => {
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
  }
});

test('IPv4 URL 计入 IP 任务，URL 中的 /24 是路径而不是掩码段', () => {
  assert.deepEqual(counts('http://192.0.2.10:8080/login?next=/'), { ipCount: 1, domainCount: 0, taskCount: 1, total: 1, urlCount: 1 });
  assert.equal(urlTargetToHost('http://192.0.2.0/24'), '192.0.2.0');
});

test('IPv6 URL 去掉方括号，冒号不会截断地址', () => {
  assert.equal(urlTargetToHost('http://[2001:db8::1]:8080/x'), '2001:db8::1');
  assert.equal(urlTargetToHost('https://[2001:db8::1]/'), '2001:db8::1');
});

test('大写 scheme 和主机名统一转小写后与普通域名合并', () => {
  assert.equal(urlTargetToHost('HTTP://WWW.EXAMPLE.COM/Path'), 'www.example.com');
  assert.deepEqual(counts('HTTPS://WWW.Example.COM:8443/A?B=1 www.example.com'),
    { ipCount: 0, domainCount: 1, taskCount: 1, total: 1, urlCount: 1 });
});

test('非 http/https 和格式错误的 URL 不解析，交给后端报无效目标', () => {
  for (const target of ['ftp://www.example.com/pub', 'ws://www.example.com/socket', 'file:///etc/passwd',
    'https:///path', 'http://www.example.com:abc/', 'http://www.example.com:65536/', 'http://[2001:db8::1/']) {
    assert.equal(urlTargetToHost(target), null, target);
  }
  assert.equal(counts('ftp://www.example.com/pub').urlCount, 0);
});

test('超长输入按线性时间解析，输入框预告不会卡顿', () => {
  for (const target of [`http://${'a@'.repeat(50000)}:x`, `http://www.example.com:${'9'.repeat(5000)}/`]) {
    const started = performance.now();
    assert.equal(urlTargetToHost(target), null);
    assert.ok(performance.now() - started < 1000);
  }
});

test('普通目标不受影响', () => {
  for (const target of ['example.com', '192.0.2.1', '192.0.2.0/24', '{fuzz}.example.com']) {
    assert.equal(urlTargetToHost(target), null, target);
  }
  assert.deepEqual(counts('192.0.2.1, 192.0.2.0/24, example.test, example.test, other.test'),
    { ipCount: 2, domainCount: 2, taskCount: 3, total: 4, urlCount: 0 });
});

test('URL 与普通域名、IP 混合时按主机名去重', () => {
  const target = 'example.com, https://example.com/a, HTTP://EXAMPLE.COM:8080/b\n'
    + '192.0.2.0/24 http://192.0.2.1/ 192.0.2.1 https://www.example.com?q=1 www.example.com';
  assert.deepEqual(counts(target), { ipCount: 2, domainCount: 2, taskCount: 3, total: 4, urlCount: 4 });
});

test('预告文案在三种语言下说明 URL 只取主机名，没有 URL 时沿用原文案', () => {
  const target = 'https://a.b.test.com:8090/abc?q=123\nhttp://1.2.3.4:8080/x\nexample.com';
  const expected = {
    'zh-CN': [/合计创建 3 个任务/, /2 个 URL 只提取主机名，端口、路径和查询参数不会保留/],
    'en-US': [/Tasks to create: 3/, /URLs \(2\) are reduced to host names; ports, paths and query strings are not kept/],
    'ru-RU': [/Задач к созданию: 3/, /URL \(2\) сводятся к именам хостов/],
  };
  for (const [locale, patterns] of Object.entries(expected)) {
    i18n.global.locale.value = locale;
    const hint = describeTaskFanout(target);
    assert.equal(hint.taskCount, 3, locale);
    assert.equal(hint.total, 3, locale);
    for (const pattern of patterns) assert.match(hint.text, pattern, locale);
    assert.doesNotMatch(describeTaskFanout('example.com').text, /URL/, locale);
  }
});

test('大网段提醒按 URL 解析后的主机名计数，与裸 IP 一致', () => {
  const allPorts = target => estimateDirectScanWarning({
    target, portScanEnabled: true, portScanType: 'port_all.txt', hostDiscoveryMode: 'skip',
  });
  // URL 形式的 IP 计入提醒，与同样数量的裸 IP 结果相同
  const urls = 'http://192.0.2.1:8080/x\nhttp://192.0.2.2/\nhttps://192.0.2.3:8443/?q=1';
  assert.equal(countExpandedTargetIps(urls), 3);
  assert.deepEqual(allPorts(urls), allPorts('192.0.2.1\n192.0.2.2\n192.0.2.3'));
  assert.equal(allPorts(urls).show, true);
  // URL 与同一个裸 IP 只计一次
  assert.equal(countExpandedTargetIps('http://192.0.2.1/ 192.0.2.1 HTTP://192.0.2.1:8080/x'), 1);
  // 域名形式的 URL 不计入 IP 数
  assert.equal(countExpandedTargetIps('https://www.example.com:8443/a https://my-site.example.com/'), 0);
});
