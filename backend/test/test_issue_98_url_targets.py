"""Issue #98：资产侦查目标支持粘贴 URL，只取主机名，之后照常走 IP 和域名检查。

离线运行：用 AST 单独加载 app/helpers/task.py 的目标解析函数，避免启动整个应用；
域名和 IP 判定使用 app/utils 下的原实现，安全策略和系统黑名单为 fixture。
"""
import ast
import copy
import logging
from pathlib import Path
import re
import sys
import time
import types
import unittest
from unittest.mock import patch

import tld

ROOT = Path(__file__).resolve().parents[1]

BLACK_IPS = ['198.51.100.0/24']
FORBIDDEN_DOMAINS = ['gov.cn']
SYSTEM_BLACK_DOMAINS = ['blocked.example.com']


def load_nodes(path, env, names):
    tree = ast.parse((ROOT / path).read_text())
    nodes = [copy.deepcopy(n) for n in tree.body if getattr(n, 'name', None) in names or
             isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id in names for t in n.targets)]
    found = {getattr(n, 'name', None) for n in nodes} | {t.id for n in nodes if isinstance(n, ast.Assign) for t in n.targets}
    missing = set(names) - found
    assert not missing, '{} 中没有找到 {}'.format(path, sorted(missing))
    exec(compile(ast.fix_missing_locations(ast.Module(body=nodes, type_ignores=[])), str(path), 'exec'), env)


def module(name):
    result = types.ModuleType(name)
    result.__path__ = []
    result.__package__ = name.rpartition('.')[0]
    return result


class UrlTargetFixture(unittest.TestCase):
    def setUp(self):
        names = ['app', 'app.utils', 'app.utils.security_policy']
        modules = {name: module(name) for name in names}
        patcher = patch.dict(sys.modules, modules)
        patcher.start()
        self.addCleanup(patcher.stop)

        logger = logging.getLogger('url_target_fixture')
        logger.addHandler(logging.NullHandler())
        logger.propagate = False
        utils = modules['app.utils']
        utils.get_logger = lambda: logger
        modules['app'].utils = utils
        modules['app.utils.security_policy'].get_security_policy = lambda: (BLACK_IPS, FORBIDDEN_DOMAINS)

        parse_env = dict(get_tld=tld.get_tld)
        load_nodes('app/utils/__init__.py', parse_env, ['domain_parsed'])
        utils.domain_parsed = parse_env['domain_parsed']

        domain_env = dict(__name__='app.utils.domain', __package__='app.utils', re=re, tld=tld,
                          blackdomain_list=SYSTEM_BLACK_DOMAINS, blackhexie_list=[])
        load_nodes('app/utils/domain.py', domain_env,
                   ['is_valid_domain', 'is_valid_fuzz_domain', 'extract_fuzz_parent_domain',
                    'check_domain_black', 'is_forbidden_domain'])
        ip_env = dict(__name__='app.utils.ip', __package__='app.utils', re=re)
        load_nodes('app/utils/ip.py', ip_env,
                   ['_parse_ip_spec', 'normalize_ip_target', 'is_vaild_ip_target', 'not_in_black_ips'])

        utils.domain = types.SimpleNamespace(is_forbidden_domain=domain_env['is_forbidden_domain'])
        for name in ('is_valid_domain', 'is_valid_fuzz_domain', 'extract_fuzz_parent_domain', 'check_domain_black'):
            setattr(utils, name, domain_env[name])
        utils.is_vaild_ip_target = ip_env['is_vaild_ip_target']
        utils.normalize_ip_target = ip_env['normalize_ip_target']
        utils.not_in_black_ips = ip_env['not_in_black_ips']

        task_env = dict(utils=utils, re=re)
        load_nodes('app/helpers/task.py', task_env,
                   ['target2list', 'URL_TARGET_SCHEMES', 'url_target_to_host', 'get_ip_domain_list'])
        self.target2list = task_env['target2list']
        self.to_host = task_env['url_target_to_host']
        self.parse = task_env['get_ip_domain_list']

    def assertTargets(self, target, ips, domains):
        ip_list, domain_list = self.parse(target)
        self.assertEqual(ip_list, set(ips))
        self.assertEqual(domain_list, set(domains))

    def assertRejected(self, target, message):
        with self.assertRaises(Exception) as ctx:
            self.parse(target)
        self.assertIn(message, str(ctx.exception))
        return str(ctx.exception)


class UrlTargetParsingTests(UrlTargetFixture):
    def test_issue_example_with_ip_url_and_plain_domain(self):
        self.assertTargets('https://a.b.test.com:8090/abc?q=123\nhttp://1.2.3.4:8080/x\nexample.com',
                           ips=['1.2.3.4'], domains=['a.b.test.com', 'example.com'])

    def test_port_path_query_fragment_and_userinfo_are_dropped(self):
        cases = [
            'https://www.example.com:8443',
            'https://www.example.com:8443/',
            'https://www.example.com/admin/login.php',
            'https://www.example.com?q=1&page=2',
            'https://www.example.com/#/dashboard',
            'https://user:pass@www.example.com:8443/a/b?q=1#frag',
            'http://www.example.com:/empty-port',
        ]
        for target in cases:
            with self.subTest(target=target):
                self.assertEqual(self.to_host(target), 'www.example.com')
                self.assertTargets(target, ips=[], domains=['www.example.com'])

    def test_ipv4_url_goes_to_ip_list(self):
        self.assertTargets('http://192.0.2.10:8080/login?next=/', ips=['192.0.2.10'], domains=[])
        self.assertTargets('http://192.0.2.0/24', ips=['192.0.2.0'], domains=[])

    def test_ipv6_url_brackets_are_removed_and_existing_rule_applies(self):
        self.assertEqual(self.to_host('http://[2001:db8::1]:8080/x'), '2001:db8::1')
        self.assertEqual(self.to_host('https://[2001:db8::1]/'), '2001:db8::1')
        from_url = self.assertRejected('http://[2001:db8::1]:8080/x', '无效的目标')
        direct = self.assertRejected('2001:db8::1', '无效的目标')
        self.assertEqual(from_url, direct)

    def test_uppercase_scheme_and_host(self):
        self.assertEqual(self.to_host('HTTP://WWW.EXAMPLE.COM/Path'), 'www.example.com')
        self.assertTargets('HTTPS://WWW.Example.COM:8443/A?B=1', ips=[], domains=['www.example.com'])

    def test_idn_domain_urls_are_accepted(self):
        self.assertTargets('https://münchen.de:8443/path\nhttps://中国.cn/index',
                           ips=[], domains=['münchen.de', '中国.cn'])

    def test_other_schemes_are_invalid_targets(self):
        for target in ('ftp://www.example.com/pub', 'ws://www.example.com/socket', 'file:///etc/passwd',
                       'javascript://www.example.com/%0aalert(1)', 'gopher://192.0.2.1:70/'):
            with self.subTest(target=target):
                message = self.assertRejected(target, '无效的目标')
                self.assertIn('仅支持 http 和 https', message)
                self.assertIn(target, message)

    def test_malformed_urls_and_port_zero_are_invalid_targets(self):
        for target in ('https:///path', 'http://', 'http://www.example.com:0/', 'http://www.example.com:000/',
                       'http://www.example.com:abc/', 'http://www.example.com:65536/',
                       'http://www.example.com:80:90/', 'http://[2001:db8::1/', 'http://www.exa[mple.com/'):
            with self.subTest(target=target):
                message = self.assertRejected(target, '无效的目标')
                self.assertIn(target, message)

    def test_ip_range_and_fuzz_host_in_url_are_rejected(self):
        for target in ('http://192.0.2.1-15/login', 'http://192.0.2.1-192.0.2.15/', 'http://{fuzz}.example.com/a'):
            with self.subTest(target=target):
                self.assertRejected(target, '无效的目标')
        self.assertRejected('http://{fuzz}.gov.cn/a', '包含在禁止域名内')

    def test_blacklisted_ip_in_url_is_rejected(self):
        self.assertRejected('http://198.51.100.7:8080/admin', '198.51.100.7 在黑名单IP中')

    def test_forbidden_domain_in_url_is_rejected(self):
        self.assertRejected('https://www.example.gov.cn:8443/index', 'www.example.gov.cn 包含在禁止域名内')

    def test_system_blacklist_domain_in_url_is_rejected(self):
        for target in ('https://blocked.example.com/login', 'http://api.blocked.example.com:8080/'):
            with self.subTest(target=target):
                self.assertRejected(target, '包含在系统黑名单中')

    def test_one_bad_url_rejects_whole_batch(self):
        self.assertRejected('example.com\nhttps://www.example.com/\nhttp://198.51.100.7/', '在黑名单IP中')

    def test_mixed_with_plain_targets_and_deduplicated(self):
        target = ('example.com, https://example.com/a, HTTP://EXAMPLE.COM:8080/b\n'
                  '192.0.2.0/24 http://192.0.2.1/ 192.0.2.1 192.0.2.1-192.0.2.1 https://www.example.com?q=1 www.example.com')
        self.assertTargets(target, ips=['192.0.2.0/24', '192.0.2.1'], domains=['example.com', 'www.example.com'])

    def test_plain_targets_are_unchanged(self):
        for target in ('example.com', '192.0.2.1', '192.0.2.0/24', '192.0.2.1-20', '{fuzz}.example.com'):
            with self.subTest(target=target):
                self.assertEqual(self.to_host(target), target)

    def test_long_inputs_are_parsed_in_linear_time(self):
        for target in ('http://' + 'a@' * 50000 + ':x', 'http://www.example.com:' + '9' * 5000 + '/'):
            started = time.perf_counter()
            with self.assertRaises(Exception) as ctx:
                self.to_host(target)
            self.assertIs(type(ctx.exception), Exception)
            self.assertLess(time.perf_counter() - started, 1)

    def test_target2list_keeps_full_urls_for_risk_cruising_and_site_adding(self):
        self.assertEqual(self.target2list('https://a.example.com:8443/x?q=1'), ['https://a.example.com:8443/x?q=1'])


if __name__ == '__main__':
    unittest.main()
