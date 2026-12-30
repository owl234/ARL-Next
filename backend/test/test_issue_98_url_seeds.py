"""Issue #98 第二阶段：目标 URL 的端口和路径作为站点种子，任务做到站点这一步时直接探测。

离线运行：提交、重启、计划任务和 MCP 用 test_task_scope 的 fixture（AST 加载原实现，数据库为 mongomock）；
执行阶段的核对加载真实的 CommonTask、IP 和域名判定，DNS 解析和 HTTP 探测为 fixture。
"""
import copy
import re
import sys
import time
import types
import unittest
from unittest.mock import MagicMock, patch
from urllib.parse import urlsplit

from bson import ObjectId
import pytest

import test_task_scope
from security_support import load_source
from test_mcp_dispatch_regressions import call, dispatch  # noqa: F401
from test_task_scope import load_nodes, module

A_SEED = 'https://www.example.com:8443/admin'
B_SEED = 'http://api.example.com/v1'
IP_SEED = 'http://192.0.2.1:8080/x'


class SeedFixture(test_task_scope.ScopeFixture):
    def setUp(self):
        super().setUp()
        self.env = sys.modules['app.helpers.task'].__dict__
        self.to_seed = self.env['url_to_seed_site']
        self.collect = self.env['collect_seed_sites']

    def seeds_by_target(self):
        return {doc['target']: doc['options'].get('seed_sites') for doc in self.db.task.find()}


class SeedConversionTests(SeedFixture):
    def test_non_default_port_or_path_is_kept(self):
        cases = {
            'https://a.b.test.com:8090/abc?q=123': 'https://a.b.test.com:8090/abc',
            'http://1.2.3.4:8080/x': 'http://1.2.3.4:8080/x',
            'https://www.example.com:8443': 'https://www.example.com:8443',
            'https://www.example.com:8443/': 'https://www.example.com:8443',
            'https://www.example.com:443/Admin/': 'https://www.example.com/Admin/',
            'http://www.example.com:443': 'http://www.example.com:443',
            'http://www.example.com:08080/x': 'http://www.example.com:8080/x',
            'HTTPS://WWW.Example.COM:8443/CaseSensitive': 'https://www.example.com:8443/CaseSensitive',
            'https://user:pass@www.example.com:8443/a?token=1#frag': 'https://www.example.com:8443/a',
            'http://192.0.2.0/24': 'http://192.0.2.0/24',
        }
        for item, expected in cases.items():
            with self.subTest(item=item):
                self.assertEqual(self.to_seed(item), expected)
                self.assertEqual(self.to_seed(expected), expected)

    def test_default_port_with_root_path_has_no_seed(self):
        for item in ('https://www.example.com', 'https://www.example.com/', 'https://www.example.com:443/',
                     'http://www.example.com:80', 'http://www.example.com:/', 'http://www.example.com/?q=1',
                     'https://www.example.com/#/login', 'http://www.example.com/./', 'http://www.example.com/a/..'):
            with self.subTest(item=item):
                self.assertEqual(self.to_seed(item), '')

    def test_path_is_normalized_so_path_rules_cannot_be_bypassed(self):
        cases = {
            'http://www.example.com/x/../admin': 'http://www.example.com/admin',
            'http://www.example.com/x/%2e%2e/%61dmin': 'http://www.example.com/admin',
            'http://www.example.com/%2E/admin': 'http://www.example.com/admin',
            'http://www.example.com/a%2fb': 'http://www.example.com/a%2Fb',
            'http://www.example.com/a\\b': 'http://www.example.com/a%5Cb',
        }
        for item, expected in cases.items():
            with self.subTest(item=item):
                self.assertEqual(self.to_seed(item), expected)
                self.assertEqual(self.to_seed(expected), expected)

    def test_non_url_and_unsupported_hosts_have_no_seed(self):
        for item in ('', 'www.example.com', 'www.example.com:8443/a', '192.0.2.1', '192.0.2.0/24', '192.0.2.1-15',
                     '{fuzz}.example.com', 'http://192.0.2.1-15:8080/x', 'http://{fuzz}.example.com:8080/x',
                     'http://[2001:db8::1]:8080/x', 'http://localhost:8080/x'):
            with self.subTest(item=item):
                self.assertEqual(self.to_seed(item), '')

    def test_other_schemes_and_invalid_ports_are_errors(self):
        for item in ('ftp://www.example.com:2121/pub', 'file:///etc/passwd', 'gopher://192.0.2.1:70/x',
                     'http://www.example.com:0/x', 'http://www.example.com:65536/x', 'http://www.example.com:abc/x'):
            with self.subTest(item=item), self.assertRaises(Exception):
                self.to_seed(item)

    def test_seed_host_is_always_the_task_target_host(self):
        for item in ('https://www.example.com:8443@evil.org/x', 'https://evil.org\\@www.example.com/x',
                     'https://evil.org#@www.example.com/x', 'https://evil.org?@www.example.com:8443/x',
                     'https://www.example.com:8443/https://evil.org/x'):
            with self.subTest(item=item):
                seed = self.to_seed(item)
                host = self.env['url_target_to_host'](item)
                if seed:
                    self.assertEqual(urlsplit(seed).hostname, host)
                    self.assertEqual(self.env['url_target_to_host'](seed), host)

    def test_overlong_address_is_only_used_as_host(self):
        base = 'https://www.example.com/'
        limit = self.env['MAX_SEED_SITE_LENGTH']
        self.assertEqual(len(self.to_seed(base + 'a' * (limit - len(base)))), limit)
        self.assertEqual(self.to_seed(base + 'a' * (limit - len(base) + 1)), '')

    def test_collect_deduplicates_after_normalization_and_keeps_order(self):
        target = ('https://www.example.com:8443/b?x=1, https://www.example.com:8443/a\nHTTPS://WWW.example.com:8443/b#top\t'
                  'https://www.example.com:8443/B www.example.com')
        self.assertEqual(self.collect(target), ['https://www.example.com:8443/b', 'https://www.example.com:8443/a',
                                                'https://www.example.com:8443/B'])
        self.assertEqual(self.collect(''), [])
        self.assertEqual(self.collect(None), [])

    def test_over_limit_is_rejected_as_a_whole(self):
        limit = self.env['MAX_SEED_SITES']
        urls = ['http://www.example.com/{}'.format(i) for i in range(limit + 1)]
        self.assertEqual(len(self.collect('\n'.join(urls[:limit] + urls[:5]))), limit)
        with self.assertRaises(Exception) as ctx:
            self.submit('\n'.join(urls), 'fixture', {})
        self.assertIn('共 {} 条'.format(limit + 1), str(ctx.exception))
        self.assertEqual(self.db.task.count_documents({}), 0)
        self.assertEqual(self.queue.calls, [])


class SeedSubmissionTests(SeedFixture):
    def test_tasks_without_seed_are_identical_to_before(self):
        for index, target in enumerate(('www.example.com', '192.0.2.1 192.0.2.0/28', 'https://www.example.com/',
                                        'http://192.0.2.1:80/?q=1', 'https://www.example.com:443')):
            with self.subTest(target=target):
                self.db.task.delete_many({})
                self.queue.calls.clear()
                options = {'port_scan': True, 'n': index}
                before = copy.deepcopy(options)
                self.submit(target, 'fixture', options)
                self.assertEqual(options, before)
                self.assertEqual(self.db.task.count_documents({'options.seed_sites': {'$exists': True}}), 0)
                self.assertNotIn('seed_sites', str(self.queue.calls))

    def test_each_task_only_gets_seeds_of_its_own_hosts(self):
        self.submit('\n'.join([A_SEED + '?q=1', B_SEED, IP_SEED, 'http://192.0.2.2:9000', 'other.example.com',
                               '192.0.2.16/28']), 'fixture', {'related_scope_id': str(self.scope_id)})
        by_target = self.seeds_by_target()
        ip_target = next(target for target in by_target if '192.0.2.1' in target.split())
        self.assertEqual(set(ip_target.split()), {'192.0.2.1', '192.0.2.2', '192.0.2.16/28'})
        self.assertEqual(by_target.pop(ip_target), [IP_SEED, 'http://192.0.2.2:9000'])
        self.assertEqual(by_target, {'www.example.com': [A_SEED], 'api.example.com': [B_SEED],
                                     'other.example.com': None})
        queued = {item['kwargs']['options']['data']['target']: item['kwargs']['options']['data']['options'].get('seed_sites')
                  for item in self.queue.calls}
        self.assertEqual(queued['www.example.com'], [A_SEED])
        self.assertEqual(queued['other.example.com'], None)

    def test_seed_sites_from_caller_or_policy_options_are_dropped(self):
        forged = {'seed_sites': ['http://203.0.113.9:8080/x', 'https://www.example.com:9999/forged']}
        self.submit('www.example.com', 'fixture', dict(forged))
        self.submit(B_SEED, 'fixture', dict(forged))
        self.assertEqual(self.seeds_by_target(), {'www.example.com': None, 'api.example.com': [B_SEED]})

    def test_batch_is_rejected_before_dispatch(self):
        cases = {
            'http://198.51.100.7:8080/x': None,
            'https://www.gov.cn:8443/x': None,
            'https://blocked.example.com:8443/x': None,
            'https://outside.org:8443/x': str(self.scope_id),
            'http://203.0.113.9:8080/x': str(self.scope_id),
            'http://192.0.2.1-15:8080/x': None,
            'http://{fuzz}.example.com:8080/x': None,
            'ftp://www.example.com:2121/x': None,
        }
        for target, scope_id in cases.items():
            with self.subTest(target=target):
                options = {'related_scope_id': scope_id} if scope_id else {}
                with self.assertRaises(Exception):
                    self.submit(A_SEED + '\n' + target, 'fixture', options)
                self.assertEqual(self.db.task.count_documents({}), 0)
                self.assertEqual(self.queue.calls, [])

    def test_restart_keeps_valid_seeds(self):
        task = self.submit(A_SEED, 'fixture', {'related_scope_id': str(self.scope_id)})[0]
        restarted = self.restart(task['task_id'])
        self.assertEqual(restarted['options']['seed_sites'], [A_SEED])
        self.assertEqual(self.stored(restarted)['options']['seed_sites'], [A_SEED])

    def test_restart_of_task_without_seed_field_is_unchanged(self):
        task = self.create()[0]
        before = self.stored(task)['options']
        restarted = self.restart(task['task_id'])
        self.assertEqual(self.stored(restarted)['options'], before)
        self.assertNotIn('seed_sites', before)

    def test_restart_drops_tampered_seeds(self):
        task = self.submit(A_SEED, 'fixture', {})[0]
        for value, expected in (
            ([A_SEED, 'http://203.0.113.9:8080/x', 'https://api.example.com:8443/x', 'ftp://www.example.com/x',
              'https://www.example.com:8443/x/../y', 'www.example.com', None, {'a': 1}], [A_SEED]),
            ('https://www.example.com:8443/admin', None),
            ({'0': A_SEED}, None),
            (['http://203.0.113.9:8080/x'], None),
        ):
            with self.subTest(value=value):
                self.db.task.update_one({'_id': ObjectId(task['task_id'])}, {'$set': {'options.seed_sites': value}})
                restarted = self.restart(task['task_id'])
                self.assertEqual(self.stored(restarted)['options'].get('seed_sites'), expected)

    def test_restart_rechecks_current_policy(self):
        task = self.submit(A_SEED, 'fixture', {})[0]
        self.queue.calls.clear()
        with patch.object(sys.modules['app.utils.security_policy'], 'get_security_policy',
                          lambda: ([], ['example.com'])):
            with self.assertRaises(Exception):
                self.restart(task['task_id'])
        self.assertEqual(self.queue.calls, [])


class SeedScheduleTests(SeedFixture):
    def setUp(self):
        super().setUp()
        errors = types.SimpleNamespace(Success={'code': 200}, Error={'code': 500}, TaskTargetIsEmpty={'code': 400},
                                       TaskScheduleTypeInvalid={'code': 400}, TaskTagInvalid={'code': 400},
                                       DateInvalid={'code': 400}, FutureDateInvalid={'code': 400},
                                       PolicyIDNotFound={'code': 404})
        self.utils.time = types.SimpleNamespace(date2time=lambda value: 4102444800)
        helper = module('app.helpers.task_schedule')
        ns = MagicMock()
        ns.route.return_value = ns.expect.return_value = lambda obj: obj
        env = dict(utils=self.utils, ErrorMsg=errors, TaskTag=self.constants['TaskTag'], ns=ns, auth=lambda func: func,
                   TaskScheduleStatus=types.SimpleNamespace(SCHEDULED='scheduled'), ARLResource=object,
                   get_arl_parser=MagicMock(), base_search_fields={}, add_task_schedule_fields={},
                   task=sys.modules['app.helpers.task'], task_schedule=helper, time=time,
                   ObjectId=ObjectId, logger=self.logger)
        load_nodes('app/routes/task_schedule.py', env, ['ARLTaskScheduleResult'])
        self.route = env['ARLTaskScheduleResult']()
        helper.find_policy = lambda *args, **kwargs: {'name': 'fixture'}
        self.helper = helper

    def add_schedule(self, target):
        policy_id = self.db.policy.insert_one({'name': 'fixture', 'policy': {}}).inserted_id
        self.route.parse_args = lambda model: {
            'schedule_type': 'future_scan', 'target': target, 'name': 'fixture', 'cron': '',
            'start_date': '2100-01-01 00:00:00', 'policy_id': str(policy_id), 'task_tag': 'task'}
        result = self.route.post()
        return result, self.db.task_schedule.find_one()

    def test_schedule_keeps_seed_and_every_run_parses_target_again(self):
        result, item = self.add_schedule('{}?q=1\nwww.example.com\n{}'.format(A_SEED, IP_SEED))
        self.assertEqual(result['code'], 200)
        self.assertEqual(item['target'], '192.0.2.1 www.example.com {} {}'.format(A_SEED, IP_SEED))
        self.submit(item['target'], 'fixture', {})
        self.assertEqual(self.seeds_by_target(), {'www.example.com': [A_SEED], '192.0.2.1': [IP_SEED]})

        with patch.object(sys.modules['app.utils.security_policy'], 'get_security_policy',
                          lambda: (['192.0.2.1'], [])):
            with self.assertRaises(Exception):
                self.submit(item['target'], 'fixture', {})

    def test_schedule_without_seed_stores_same_target_as_before(self):
        _, item = self.add_schedule('https://www.example.com/\nb.example.com 192.0.2.1')
        self.assertEqual(item['target'], '192.0.2.1 b.example.com www.example.com')

    def test_schedule_rejects_blacklisted_url(self):
        result, item = self.add_schedule(A_SEED + '\nhttp://198.51.100.7:8080/x')
        self.assertEqual(result['code'], 500)
        self.assertIsNone(item)


@pytest.fixture
def mcp(monkeypatch, request):
    app = module('app')
    app.utils = module('app.utils')
    with monkeypatch.context() as patched:
        patched.setitem(sys.modules, 'app', app)
        patched.setitem(sys.modules, 'app.utils', app.utils)
        scope_filter = load_source(patched, 'app.helpers.asset_scope_filter', 'app/helpers/asset_scope_filter.py')
    monkeypatch.setitem(sys.modules, 'app.helpers.asset_scope_filter', scope_filter)
    return request.getfixturevalue('dispatch')


def mcp_create(fixture, target):
    return call(fixture, 'create_scan_task', {'name': 'fixture', 'target': target})


def last_seeds(fixture):
    return fixture.queue.calls[-1]['kwargs']['options']['data']['options'].get('seed_sites')


def test_mcp_dispatch_carries_seed(mcp):
    result, error = mcp_create(mcp, A_SEED + '?q=1')
    assert not error and result['status'] == 'success'
    assert last_seeds(mcp) == [A_SEED]


def test_mcp_out_of_scope_url_is_rejected(mcp):
    for target in ('https://outside.org:8443/x', 'http://198.51.100.7:8080/x', 'http://{fuzz}.example.com:8080/x'):
        result, error = mcp_create(mcp, A_SEED + '\n' + target)
        assert error, result
    assert mcp.queue.calls == []


def test_mcp_dedup_requires_the_same_seeds(mcp):
    assert not mcp_create(mcp, 'www.example.com')[1]
    seeded, error = mcp_create(mcp, A_SEED)
    assert not error and seeded['status'] == 'success'
    assert last_seeds(mcp) == [A_SEED]

    for target in (A_SEED, A_SEED + '?q=2', 'www.example.com'):
        result, _ = mcp_create(mcp, target)
        assert result['status'] == 'duplicate', target
    assert len(mcp.queue.calls) == 2

    more, error = mcp_create(mcp, A_SEED + '\nhttps://www.example.com:9443/b')
    assert not error and more['status'] == 'success'
    assert last_seeds(mcp) == [A_SEED, 'https://www.example.com:9443/b']


def test_mcp_partial_dedup_keeps_seed_of_fresh_target(mcp):
    assert not mcp_create(mcp, 'www.example.com')[1]
    result, error = mcp_create(mcp, 'www.example.com\n' + B_SEED)
    assert not error and result['skipped_targets'] == ['www.example.com']
    assert len(mcp.queue.calls) == 2
    assert last_seeds(mcp) == [B_SEED]


class SeedRuntimeTests(SeedFixture):
    """执行阶段的统一核对：不管任务从哪个入口来，都要经过 merge_seed_sites。"""

    def setUp(self):
        super().setUp()
        port_env = {'re': re}
        load_nodes('app/services/portScan.py', port_env, ['_parse_single_port_token', '_parse_port_intervals'])
        port_module = module('app.services.portScan')
        port_module._parse_port_intervals = port_env['_parse_port_intervals']
        patcher = patch.dict(sys.modules, {'app.services.portScan': port_module})
        patcher.start()
        self.addCleanup(patcher.stop)

        self.utils.is_forbidden_domain = self.domain_env['is_forbidden_domain']
        self.dns = {'www.example.com': ['192.0.2.10']}
        self.utils.get_ip = MagicMock(side_effect=lambda host: self.dns.get(host, []))
        self.probe = MagicMock(side_effect=lambda urls: {url: {'status': 200} for url in urls})
        sys.modules['app.services'].check_http = self.probe
        self.common_cls.merge_seed_sites.__globals__['urlsplit'] = urlsplit

    def merge(self, seeds, hosts=('www.example.com',), sites=(), **options):
        task = self.common_cls.__new__(self.common_cls)
        task.options = dict(options, seed_sites=seeds)
        task.site_list = list(sites)
        task.merge_seed_sites(list(hosts))
        return task.site_list

    def test_seed_is_probed_and_added(self):
        self.assertEqual(self.merge([A_SEED], sites=['https://www.example.com']), ['https://www.example.com', A_SEED])
        self.probe.assert_called_once_with([A_SEED])
        self.assertEqual(self.merge([IP_SEED], hosts=['192.0.2.1', '192.0.2.16/28']), [IP_SEED])

    def test_without_seed_nothing_is_requested(self):
        for options in ({}, None, {'seed_sites': []}, {'seed_sites': None}):
            task = self.common_cls.__new__(self.common_cls)
            task.options = options
            task.site_list = ['https://www.example.com']
            task.merge_seed_sites(['www.example.com'])
            self.assertEqual(task.site_list, ['https://www.example.com'])
        self.probe.assert_not_called()
        self.utils.get_ip.assert_not_called()

    def test_host_outside_task_target_is_never_requested(self):
        seeds = ['http://203.0.113.9:8080/x', 'https://api.example.com:8443/x', 'https://sub.www.example.com:8443/x',
                 'ftp://www.example.com:21/x', 'https://www.example.com:8443@evil.org/x', 'http://192.0.2.17:8080/x']
        self.assertEqual(self.merge(seeds, hosts=['www.example.com', '192.0.2.16/28']), [])
        self.probe.assert_not_called()

    def test_blacklisted_host_is_never_requested(self):
        self.dns.update({'www.gov.cn': ['192.0.2.10'], 'blocked.example.com': ['192.0.2.10']})
        for host in ('198.51.100.7', 'www.gov.cn', 'blocked.example.com'):
            with self.subTest(host=host):
                self.assertEqual(self.merge(['http://{}:8080/x'.format(host)], hosts=[host]), [])
        self.probe.assert_not_called()

    def test_domain_resolving_to_blacklisted_or_no_ip_is_never_requested(self):
        for ips in (['198.51.100.7'], ['192.0.2.10', '198.51.100.7'], []):
            with self.subTest(ips=ips):
                self.dns['www.example.com'] = ips
                self.assertEqual(self.merge([A_SEED]), [])
        self.probe.assert_not_called()

    def test_excluded_ports_apply_when_port_scan_is_on(self):
        seeds = [A_SEED, 'https://www.example.com/login', 'http://www.example.com:9001']
        self.assertEqual(self.merge(seeds, port_scan=True, exclude_ports='8443,9000-9010'),
                         ['https://www.example.com/login'])
        self.assertEqual(self.merge(seeds, port_scan=True, exclude_ports='443'), [A_SEED, 'http://www.example.com:9001'])
        self.assertEqual(self.merge(seeds, port_scan=False, exclude_ports='8443'), seeds)

    def test_dead_and_existing_sites_are_not_added(self):
        self.assertEqual(self.merge([A_SEED], sites=[A_SEED]), [A_SEED])
        self.probe.assert_not_called()
        self.probe.side_effect = lambda urls: {}
        self.assertEqual(self.merge([A_SEED]), [])

    def test_each_host_is_resolved_once(self):
        seeds = ['https://www.example.com:8443/{}'.format(i) for i in range(20)]
        self.assertEqual(self.merge(seeds), seeds)
        self.utils.get_ip.assert_called_once_with('www.example.com')


class SeedTaskWiringTests(unittest.TestCase):
    """用真实的 DomainTask、IPTask、FetchSite 确认种子进入站点步骤，且站点黑名单照常生效。"""

    def setUp(self):
        import app.services
        import app.tasks.domain
        import app.tasks.ip
        from app import utils
        self.domain_module = app.tasks.domain
        self.ip_module = app.tasks.ip
        self.probe = self.start(patch.object(app.services, 'check_http',
                                             side_effect=lambda urls: {url: {'status': 200} for url in urls}))
        self.start(patch('app.utils.security_policy.get_security_policy', lambda: (['198.51.100.0/24'], ['gov.cn'])))
        self.get_ip = self.start(patch.object(utils, 'get_ip', return_value=['192.0.2.10']))

    def start(self, patcher):
        self.addCleanup(patcher.stop)
        return patcher.start()

    def run_domain(self, options):
        with patch('app.tasks.domain.get_scan_ports', return_value='80,443'):
            task = self.domain_module.DomainTask('www.example.com', task_id='650000000000000000000098', options=options)
        task.base_update_task = MagicMock()
        task.update_task_field = MagicMock()
        task.find_site = lambda: task.site_list.append('https://www.example.com')
        with patch.object(self.domain_module, 'WebSiteFetch') as fetch:
            task.start_site_fetch()
        return fetch.call_args.kwargs['sites']

    def run_ip(self, target, options):
        task = self.ip_module.IPTask(ip_target=target, task_id='650000000000000000000098', options=options)
        task.base_update_task = MagicMock()
        for name in ('insert_finger_stat', 'insert_cip_stat', 'insert_task_stat', 'sync_asset',
                     'dispatch_completion_notifications'):
            setattr(task, name, MagicMock())
        with patch.object(self.ip_module, 'WebSiteFetch') as fetch:
            task._run_phases()
        return fetch.call_args.kwargs['sites']

    def test_domain_task_passes_seed_to_site_steps(self):
        self.assertEqual(self.run_domain({'seed_sites': [A_SEED, B_SEED, IP_SEED]}), ['https://www.example.com', A_SEED])
        self.assertEqual(self.run_domain({}), ['https://www.example.com'])

    def test_domain_task_skips_seed_when_dns_points_to_blacklisted_ip(self):
        self.get_ip.return_value = ['198.51.100.7']
        self.assertEqual(self.run_domain({'seed_sites': [A_SEED]}), ['https://www.example.com'])
        self.probe.assert_not_called()

    def test_ip_task_passes_seed_to_site_steps(self):
        options = {'port_scan': False, 'seed_sites': [IP_SEED, A_SEED, 'http://192.0.2.20:8080/x']}
        self.assertEqual(self.run_ip('192.0.2.1 192.0.2.16/28', options), [IP_SEED])
        self.assertEqual(self.run_ip('192.0.2.1', {'port_scan': False}), [])

    def test_site_blacklist_blocks_seed_before_any_request(self):
        from app import utils
        from app.helpers.task import url_to_seed_site
        from app.services.checkHTTP import CheckHTTP
        from app.utils.blacklist import match_black_asset_site
        seed = url_to_seed_site('https://www.example.com:8443/x/%2e%2e/%61dmin/login')
        self.assertEqual(seed, 'https://www.example.com:8443/admin/login')
        with patch.object(utils, 'is_black_asset_site', lambda site: bool(match_black_asset_site(site, ['www.example.com/admin/*']))), \
                patch.object(utils, 'http_req') as request:
            self.assertEqual(CheckHTTP([seed], 1).run(), {})
            request.assert_not_called()
