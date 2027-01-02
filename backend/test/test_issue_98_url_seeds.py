"""Issue #98 第二阶段：目标 URL 的端口和路径作为站点种子，任务做到站点这一步时直接探测。

离线运行：提交、重启、计划任务和 MCP 用 test_task_scope 的 fixture（AST 加载原实现，数据库为 mongomock）；
执行阶段的核对加载真实的 CommonTask、IP 和域名判定，DNS 解析和 HTTP 探测为 fixture。
"""
import copy
import importlib.util
import itertools
import random
import re
import sys
import time
import types
import unittest
from unittest.mock import MagicMock, patch
from urllib.parse import urlsplit

from bson import ObjectId
from flask import Flask
import mongomock
import pytest
import requests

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
        self.to_source = self.env['url_to_seed_source']
        self.collect = self.env['collect_seed_sites']

        self.site_rules = []
        config = types.ModuleType('app.config')
        config.Config = types.SimpleNamespace()
        spec = importlib.util.spec_from_file_location('fixture_blacklist', test_task_scope.ROOT / 'app/utils/blacklist.py')
        blacklist = importlib.util.module_from_spec(spec)
        port_env = {'re': re}
        load_nodes('app/services/portScan.py', port_env, ['_parse_single_port_token', '_parse_port_intervals'])
        port_module = module('app.services.portScan')
        port_module._parse_port_intervals = port_env['_parse_port_intervals']
        patcher = patch.dict(sys.modules, {'app.config': config, 'fixture_blacklist': blacklist,
                                           'app.services.portScan': port_module})
        patcher.start()
        self.addCleanup(patcher.stop)
        spec.loader.exec_module(blacklist)
        self.utils.is_black_asset_site = lambda site: blacklist.match_black_asset_site(site, self.site_rules) is not None

    def add_site_blocks(self, url):
        """现有添加站点入口的核对结果：target2list 转小写，AddAssetSiteTask 去掉末尾斜杠，再核对站点黑名单。"""
        return self.utils.is_black_asset_site(self.env['target2list'](url)[0].strip('/'))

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

    def test_source_keeps_path_and_query_but_not_userinfo_and_fragment(self):
        cases = {
            'HTTPS://user:pass@WWW.Example.com:8443/a/../B%2f?Token=1#frag': 'https://www.example.com:8443/a/../B%2f?Token=1',
            'http://www.example.com/后台': 'http://www.example.com/后台',
            'https://www.example.com:443/api/{id}': 'https://www.example.com:443/api/{id}',
            'https://www.example.com:8443?q=1': 'https://www.example.com:8443?q=1',
            'https://www.example.com/?q=1': '',
            'www.example.com': '',
        }
        for item, expected in cases.items():
            with self.subTest(item=item):
                self.assertEqual(self.to_source(item), expected)
                if expected:
                    self.assertEqual(self.to_source(expected), expected)
                    self.assertEqual(self.to_seed(expected), self.to_seed(item))

    def test_overlong_source_is_only_used_as_host(self):
        base = 'https://www.example.com/a?q='
        limit = self.env['MAX_SEED_SOURCE_LENGTH']
        self.assertEqual(len(self.to_source(base + 'x' * (limit - len(base)))), limit)
        self.assertEqual(self.to_source(base + 'x' * (limit - len(base) + 1)), '')

    def test_collect_keeps_order_and_only_drops_repeated_addresses(self):
        target = ('https://www.example.com:8443/b?x=1, https://www.example.com:8443/a\nHTTPS://WWW.example.com:8443/b#top\t'
                  'https://www.example.com:8443/B www.example.com https://u:p@www.example.com:8443/b?x=1#top')
        self.assertEqual(self.collect(target), ['https://www.example.com:8443/b?x=1', 'https://www.example.com:8443/a',
                                                'https://www.example.com:8443/b', 'https://www.example.com:8443/B'])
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
        with self.assertRaises(Exception):
            self.collect('\n'.join('http://www.example.com/a?id={}'.format(i) for i in range(limit + 1)))

    def test_display_address_has_no_query(self):
        show = self.env['seed_display_site']
        for source, expected in (
            ('https://www.example.com:8443/a/../B%2f?Token=1', 'https://www.example.com:8443/B%2F'),
            ('http://www.example.com/?token=1', 'http://www.example.com/'),
            ('http://www.example.com/{}?token=1'.format('a' * 300), 'http://www.example.com/' + 'a' * 300),
            ('ftp://www.example.com/x#token', 'ftp://www.example.com/x'),
            (None, 'None'), ({'a': 1}, "{'a': 1}"),
        ):
            with self.subTest(source=source):
                self.assertEqual(show(source), expected)

    def test_display_data_does_not_change_the_original(self):
        hide = self.env['hide_seed_query']
        for task in ({}, {'options': None}, {'options': {'port_scan': True}}, {'options': {'seed_sites': 'x'}}):
            self.assertIs(hide(task), task)
        task = {'name': 'fixture', 'options': {'n': 1, 'seed_sites': [A_SEED + '?a=1', A_SEED + '?b=1', B_SEED],
                                               'blocked_seed_sites': [IP_SEED + '?a=1']}}
        before = copy.deepcopy(task)
        self.assertEqual(hide(task), {'name': 'fixture', 'options': {'n': 1, 'seed_sites': [A_SEED, B_SEED],
                                                                     'blocked_seed_sites': [IP_SEED]}})
        self.assertEqual(task, before)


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
        self.assertEqual(by_target, {'www.example.com': [A_SEED + '?q=1'], 'api.example.com': [B_SEED],
                                     'other.example.com': None})
        queued = {item['kwargs']['options']['data']['target']: item['kwargs']['options']['data']['options'].get('seed_sites')
                  for item in self.queue.calls}
        self.assertEqual(queued['www.example.com'], [A_SEED + '?q=1'])
        self.assertEqual(queued['other.example.com'], None)

    def test_seed_sites_from_caller_or_policy_options_are_dropped(self):
        forged = {'seed_sites': ['http://203.0.113.9:8080/x', 'https://www.example.com:9999/forged'],
                  'blocked_seed_sites': ['https://www.example.com:9999/forged']}
        self.submit('www.example.com', 'fixture', dict(forged))
        self.submit(B_SEED, 'fixture', dict(forged))
        self.assertEqual(self.seeds_by_target(), {'www.example.com': None, 'api.example.com': [B_SEED]})
        self.assertEqual(self.db.task.count_documents({'options.blocked_seed_sites': {'$exists': True}}), 0)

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
              'https://www.example.com:8443', 'www.example.com', None, {'a': 1}], [A_SEED, 'https://www.example.com:8443']),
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
        return result, self.db.task_schedule.find_one({}, sort=[('_id', -1)])

    def test_schedule_keeps_seed_and_every_run_parses_target_again(self):
        result, item = self.add_schedule('{}?q=1\nwww.example.com\n{}'.format(A_SEED, IP_SEED))
        self.assertEqual(result['code'], 200)
        self.assertEqual(item['target'], '192.0.2.1 www.example.com {}?q=1 {}'.format(A_SEED, IP_SEED))
        self.submit(item['target'], 'fixture', {})
        self.assertEqual(self.seeds_by_target(), {'www.example.com': [A_SEED + '?q=1'], '192.0.2.1': [IP_SEED]})

        with patch.object(sys.modules['app.utils.security_policy'], 'get_security_policy',
                          lambda: (['192.0.2.1'], [])):
            with self.assertRaises(Exception):
                self.submit(item['target'], 'fixture', {})

    def test_schedule_without_seed_stores_same_target_as_before(self):
        _, item = self.add_schedule('https://www.example.com/\nb.example.com 192.0.2.1')
        self.assertEqual(item['target'], '192.0.2.1 b.example.com www.example.com')

    def test_schedule_responses_and_logs_have_no_query(self):
        shown = '192.0.2.1 www.example.com {} {}'.format(A_SEED, IP_SEED)
        result, item = self.add_schedule('{0}?token=1 {0}?token=2 {1}'.format(A_SEED, IP_SEED))
        self.assertEqual(result['data']['target'], shown)
        self.assertEqual(item['target'], '192.0.2.1 www.example.com {0}?token=1 {0}?token=2 {1}'.format(A_SEED, IP_SEED))

        risk = {'task_tag': 'risk_cruising', 'target': 'http://www.example.com/a?id=1'}
        self.route.parser = MagicMock()
        self.route.build_data = lambda args, collection: {'items': [dict(item), dict(risk), {'task_tag': 'task'}]}
        self.assertEqual([row.get('target') for row in self.route.get()['items']], [shown, risk['target'], None])

        env = {'utils': self.utils, 'logger': MagicMock(), 'time': time, 'TaskTag': self.constants['TaskTag'],
               'TaskScheduleStatus': types.SimpleNamespace(SCHEDULED='scheduled'), 'run_future_scan': MagicMock(),
               'run_recurrent_scan': MagicMock(), 'CronTab': lambda cron: types.SimpleNamespace(next=lambda default_utc: 1),
               '__package__': 'app.helpers'}
        load_nodes('app/helpers/task_schedule.py', env, ['task_scheduler'])
        self.db.task_schedule.update_one({'_id': item['_id']}, {'$set': {'start_time': 1}})
        self.db.task_schedule.insert_one({**item, '_id': ObjectId(), 'schedule_type': 'recurrent_scan', 'cron': '* * * * *'})
        self.db.task_schedule.insert_one({**item, **risk, '_id': ObjectId(), 'start_time': 1})
        env['task_scheduler']()
        env['logger'].exception.assert_not_called()
        logged = [call_args.args[0].rsplit(' ', 1)[0] for call_args in env['logger'].info.call_args_list]
        self.assertEqual(logged, ['run_future_scan ' + shown, 'run_recurrent_scan ' + shown, 'run_future_scan ' + risk['target']])
        self.assertEqual(env['run_future_scan'].call_args_list[0].args[0]['target'], item['target'])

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
    assert last_seeds(mcp) == [A_SEED + '?q=1']
    assert 'skipped_seed_sites' not in result and 'blocked_seed_sites' not in result


def test_mcp_out_of_scope_url_is_rejected(mcp):
    for target in ('https://outside.org:8443/x', 'http://198.51.100.7:8080/x', 'http://{fuzz}.example.com:8080/x'):
        result, error = mcp_create(mcp, A_SEED + '\n' + target)
        assert error, result
    assert mcp.queue.calls == []


def test_mcp_dedup_ignores_path_and_reports_unprobed_seed(mcp):
    first, _ = mcp_create(mcp, 'http://www.example.com:8080/1')
    assert first['status'] == 'success'

    for target in ('http://www.example.com:8080/2?token=1', 'www.example.com\nhttp://www.example.com:8080/2'):
        result, error = mcp_create(mcp, target)
        assert not error and result['status'] == 'duplicate' and result['task_id'] == first['task_id']
        assert result['skipped_seed_sites'] == ['http://www.example.com:8080/2']
        hint = result['message'].partition('skipped_seed_sites')[2]
        assert 'force=true' in hint and 'will still not be probed' in hint

    for target in ('http://www.example.com:8080/1?x=1', 'www.example.com'):
        result, _ = mcp_create(mcp, target)
        assert result['status'] == 'duplicate' and 'skipped_seed_sites' not in result
    assert len(mcp.queue.calls) == mcp.db.task.count_documents({}) == 1

    forced, error = call(mcp, 'create_scan_task', {'name': 'fixture', 'target': 'http://www.example.com:8080/2', 'force': True})
    assert not error and forced['status'] == 'success' and 'skipped_seed_sites' not in forced
    assert last_seeds(mcp) == ['http://www.example.com:8080/2']
    assert len(mcp.queue.calls) == mcp.db.task.count_documents({}) == 2


def test_mcp_partial_dedup_keeps_seed_of_fresh_target(mcp):
    assert not mcp_create(mcp, 'www.example.com')[1]
    result, error = mcp_create(mcp, A_SEED + '\n' + B_SEED)
    assert not error and result['skipped_targets'] == ['www.example.com']
    assert result['skipped_seed_sites'] == [A_SEED]
    assert 'force=true' in result['message']
    assert len(mcp.queue.calls) == 2
    assert last_seeds(mcp) == [B_SEED]


def test_mcp_reports_seed_blocked_by_site_blacklist_or_excluded_port(mcp):
    mcp.utils.is_black_asset_site = lambda site: site.endswith('/admin')
    mcp.db.policy.update_one({}, {'$set': {'policy.ip_config': {'exclude_ports': '9000'}}})
    port_env = {'re': re}
    load_nodes('app/services/portScan.py', port_env, ['_parse_single_port_token', '_parse_port_intervals'])
    port_module = module('app.services.portScan')
    port_module._parse_port_intervals = port_env['_parse_port_intervals']
    with patch.dict(sys.modules, {'app.services.portScan': port_module}):
        target = '\n'.join([A_SEED + '?q=1', A_SEED + '?q=2', 'http://www.example.com:9000/x', B_SEED])
        result, error = mcp_create(mcp, target)
        assert not error and len(result['task_ids']) == 2
        assert result['blocked_seed_sites'] == [A_SEED, 'http://www.example.com:9000/x']
        seeds = {doc['target']: doc['options'].get('seed_sites') for doc in mcp.db.task.find()}
        assert seeds == {'www.example.com': None, 'api.example.com': [B_SEED]}

        again, _ = mcp_create(mcp, target)
        assert again['status'] == 'duplicate'
        assert again['skipped_seed_sites'] == [A_SEED, 'http://www.example.com:9000/x']
        forced, _ = call(mcp, 'create_scan_task', {'name': 'fixture', 'target': target, 'force': True})
        assert forced['blocked_seed_sites'] == [A_SEED, 'http://www.example.com:9000/x']


class SeedSiteBlacklistTests(SeedFixture):
    """现有添加站点入口会拦的地址，种子在每个环节都要拦：提交、重启、计划任务每次执行和执行阶段。"""

    CASES = [
        ('www.example.com/后台', 'http://www.example.com:8080/后台'),
        ('www.example.com/后台/', 'http://www.example.com:8080/后台/login'),
        ('www.example.com/%e5%90%8e%e5%8f%b0/', 'http://www.example.com:8080/%e5%90%8e%e5%8f%b0/login'),
        ('www.example.com/api/{id}', 'http://www.example.com:8080/api/{id}'),
        ('www.example.com/a|b', 'http://www.example.com:8080/a|b'),
        ('www.example.com/a[1]', 'http://www.example.com:8080/a[1]'),
        ('www.example.com/a%2fb', 'http://www.example.com:8080/a%2fb'),
        ('www.example.com/%61dmin', 'http://www.example.com:8080/%61dmin'),
        ('www.example.com/x/../y', 'http://www.example.com:8080/x/../y'),
        ('www.example.com/a?id=1', 'http://www.example.com:8080/a?id=1&x=2'),
        ('www.example.com/*logout*', 'http://www.example.com:8080/index.php?action=logout'),
        ('www.example.com/admin', 'http://www.example.com:8080/Admin'),
        ('www.example.com/a*b', 'http://www.example.com:8080/axb/'),
        ('www.example.com/admin', 'http://user:pass@www.example.com:8080/admin#top'),
        ('www.example.com:8080', 'http://www.example.com:08080/x'),
        ('http://*.example.com', 'http://www.example.com:8080/x'),
    ]

    def setUp(self):
        super().setUp()
        self.utils.is_forbidden_domain = self.domain_env['is_forbidden_domain']
        self.utils.get_ip = lambda host: ['192.0.2.10']
        self.probe = MagicMock(side_effect=lambda urls: {url: {'status': 200} for url in urls})
        sys.modules['app.services'].check_http = self.probe
        self.common_cls.merge_seed_sites.__globals__.update(urlsplit=urlsplit, requests=requests)

    def execute(self, options):
        task = self.common_cls.__new__(self.common_cls)
        task.options = options
        task.site_list = []
        task.merge_seed_sites(['www.example.com'])
        return task.site_list

    def test_rule_and_target_written_the_same_way_are_blocked_at_every_stage(self):
        for rule, url in self.CASES:
            with self.subTest(rule=rule, url=url):
                self.site_rules = []
                self.db.task.delete_many({})
                self.probe.reset_mock()
                task = self.submit(url, 'fixture', {})[0]
                schedule_target = ' '.join(['www.example.com'] + self.collect(url))
                self.assertEqual(len(self.execute(task['options'])), 1)
                self.probe.reset_mock()

                self.site_rules = [rule]
                self.assertTrue(self.add_site_blocks(url))
                self.assertEqual(self.execute(task['options']), [])
                self.probe.assert_not_called()
                for blocked in (self.submit(url, 'fixture', {})[0], self.submit(schedule_target, 'fixture', {})[0],
                                self.restart(task['task_id'])):
                    stored = self.stored(blocked)['options']
                    self.assertNotIn('seed_sites', stored)
                    self.assertEqual(stored['blocked_seed_sites'], self.collect(url))

    def test_rule_with_uppercase_path_or_trailing_slash_is_blocked(self):
        for rule, path in [('www.example.com/API/{id}', '/API/{id}'), ('www.example.com/{a}/', '/{A}/')]:
            with self.subTest(rule=rule, path=path):
                self.site_rules = [rule]
                source = 'http://www.example.com:8080' + path
                options = self.submit(source, 'fixture', {})[0]['options']
                self.assertEqual(options, {'blocked_seed_sites': [source]})
                self.assertEqual(self.execute({'seed_sites': [source]}), [])

    def test_encoded_path_cannot_bypass_a_plain_rule(self):
        self.site_rules = ['www.example.com/admin']
        for path in ('/x/../admin', '/x/%2e%2e/%61dmin', '/%61dmin/login'):
            with self.subTest(path=path):
                options = self.submit('http://www.example.com:8080' + path, 'fixture', {})[0]['options']
                self.assertNotIn('seed_sites', options)
                self.assertEqual(self.execute({'seed_sites': options['blocked_seed_sites']}), [])

    def test_addresses_sharing_a_probe_address_are_checked_together_in_any_order(self):
        rule, other = 'www.example.com/a?id=1', 'http://www.example.com:8080/b'
        urls = ['http://www.example.com:8080/a?x=2', 'http://www.example.com:8080/a?id=1', 'http://www.example.com:8080/%61']
        for order in itertools.permutations(urls):
            with self.subTest(order=order):
                target = '\n'.join(order + (other,))
                self.site_rules = []
                self.db.task.delete_many({})
                task = self.submit(target, 'fixture', {})[0]
                self.assertEqual(task['options'], {'seed_sites': list(order) + [other]})
                self.assertEqual(self.execute(task['options']), ['http://www.example.com:8080/a', other])

                self.site_rules = [rule]
                schedule_target = ' '.join(['www.example.com'] + self.collect(target))
                self.assertEqual(self.execute(task['options']), [other])
                for checked in (self.submit(target, 'fixture', {})[0], self.submit(schedule_target, 'fixture', {})[0],
                                self.restart(task['task_id'])):
                    self.assertEqual(self.stored(checked)['options'], {'seed_sites': [other], 'blocked_seed_sites': list(order)})

    def test_seed_beyond_the_limit_still_blocks_its_probe_address(self):
        limit = self.env['MAX_SEED_SITES']
        self.site_rules = ['www.example.com/0?id=1']
        sources = ['http://www.example.com:8080/{}'.format(i) for i in range(limit + 5)] + ['http://www.example.com:8080/0?id=1']
        self.assertEqual(self.execute({'seed_sites': sources}), sources[1:limit])

    def test_address_with_whitespace_is_blocked(self):
        self.site_rules = ['www.example.com/后台']
        task = self.submit('www.example.com', 'fixture', {})[0]
        for suffix in ('?a b', '?a\tb', '?a\u3000b', ' ', '/x y'):
            for path in ('/后台', '/ok'):
                source = 'http://www.example.com:8080' + path + suffix
                with self.subTest(source=source):
                    self.assertEqual(self.execute({'seed_sites': [source, A_SEED]}), [A_SEED])
                    self.db.task.update_one({'_id': ObjectId(task['task_id'])}, {'$set': {'options.seed_sites': [source, A_SEED]}})
                    options = self.stored(self.restart(task['task_id']))['options']
                    self.assertEqual(options, {'seed_sites': [A_SEED], 'blocked_seed_sites': [source]})

    def test_logs_have_no_query(self):
        self.site_rules = ['www.example.com/b']
        logger = self.common_cls.merge_seed_sites.__globals__['logger']
        source = 'http://www.example.com:8080/{}?token=1'
        with patch.object(logger, 'info') as info, patch.object(logger, 'warning') as warning:
            self.utils.get_ip = lambda host: ['192.0.2.10'] if host == 'www.example.com' else []
            self.execute({'seed_sites': [source.format('a'), source.format('b'), 'ftp://www.example.com/x?token=1']})
            self.utils.is_black_asset_site = MagicMock(side_effect=ValueError('fixture'))
            self.execute({'seed_sites': [source.format('a')]})
        logged = [call_args.args[0] for call_args in info.call_args_list + warning.call_args_list]
        self.assertNotIn('token', ' '.join(logged))
        for message in ('skip seed site http://www.example.com:8080/b', 'skip invalid seed site ftp://www.example.com/x',
                        'check seed site http://www.example.com:8080/a error: fixture'):
            self.assertIn(message, logged)

    def test_random_addresses_blocked_by_add_site_are_also_blocked_as_seed(self):
        rng = random.Random(98)
        parts = ['/', '/a', '/Admin', '/后台', '/%e5%90%8e', '/{id}', '|', '[1]', '%2f', '%2E%2e', '%61', '/..', '/.',
                 '\\', ';x', '%', '//', '?id=1', '?a=/', '&b=2', '#t', '.php', '~']
        checked = 0
        for _ in range(4000):
            path = '/' + ''.join(rng.choice(parts) for _ in range(rng.randint(0, 4)))
            url = 'http://www.example.com:8080' + path
            rule = 'www.example.com' + (path if rng.random() < .4 else path[:rng.randint(1, len(path))] + rng.choice(['', '*', '/']))
            self.site_rules = [rule]
            if self.add_site_blocks(url):
                checked += 1
                for source in self.collect(url):
                    self.assertTrue(self.env['is_black_seed_site'](source), (rule, url))
        self.assertGreater(checked, 1000)

    def test_other_addresses_are_not_affected(self):
        self.site_rules = ['www.example.com/admin', 'www.example.com/a?id=1', 'api.example.com']
        for url in ('http://www.example.com:8080/administrator', 'http://www.example.com:8080/a?id=2', A_SEED + 'x'):
            with self.subTest(url=url):
                self.assertFalse(self.add_site_blocks(url))
                self.assertEqual(self.submit(url, 'fixture', {})[0]['options']['seed_sites'], [url])

    def test_restart_restores_seed_after_rule_is_removed(self):
        self.site_rules = ['www.example.com/admin']
        task = self.submit(A_SEED, 'fixture', {})[0]
        self.assertEqual(task['options']['blocked_seed_sites'], [A_SEED])
        self.site_rules = []
        options = self.stored(self.restart(task['task_id']))['options']
        self.assertEqual(options['seed_sites'], [A_SEED])
        self.assertNotIn('blocked_seed_sites', options)

    def test_check_error_is_treated_as_blocked(self):
        self.utils.is_black_asset_site = MagicMock(side_effect=ValueError('fixture'))
        options = self.submit(A_SEED, 'fixture', {})[0]['options']
        self.assertEqual(options['blocked_seed_sites'], [A_SEED])
        self.assertEqual(self.execute({'seed_sites': [A_SEED]}), [])


class SeedExcludedPortTests(SeedFixture):
    def test_seed_on_excluded_port_does_not_enter_the_task(self):
        target = '\n'.join([A_SEED, 'https://www.example.com/login', 'http://www.example.com:9001', 'http://www.example.com:9011'])
        for port_scan in (True, False):
            with self.subTest(port_scan=port_scan):
                options = self.submit(target, 'fixture', {'port_scan': port_scan, 'exclude_ports': '443,8443,9000-9010'})[0]['options']
                self.assertEqual(options['seed_sites'], ['http://www.example.com:9011'])
                self.assertEqual(options['blocked_seed_sites'],
                                 [A_SEED, 'https://www.example.com/login', 'http://www.example.com:9001'])

    def test_restart_keeps_blocked_list_visible(self):
        task = self.submit(A_SEED + '\nhttp://www.example.com:9011', 'fixture', {'exclude_ports': '8443'})[0]
        before = self.stored(task)['options']
        self.assertEqual(self.stored(self.restart(task['task_id']))['options'], before)


class SeedRuntimeTests(SeedFixture):
    """执行阶段的统一核对：不管任务从哪个入口来，都要经过 merge_seed_sites。"""

    def setUp(self):
        super().setUp()
        self.utils.is_forbidden_domain = self.domain_env['is_forbidden_domain']
        self.dns = {'www.example.com': ['192.0.2.10']}
        self.utils.get_ip = MagicMock(side_effect=lambda host: self.dns.get(host, []))
        self.probe = MagicMock(side_effect=lambda urls: {url: {'status': 200} for url in urls})
        sys.modules['app.services'].check_http = self.probe
        self.common_cls.merge_seed_sites.__globals__.update(urlsplit=urlsplit, requests=requests)

    def merge(self, seeds, hosts=('www.example.com',), sites=(), **options):
        task = self.common_cls.__new__(self.common_cls)
        task.options = dict(options, seed_sites=seeds)
        task.site_list = list(sites)
        task.merge_seed_sites(list(hosts))
        return task.site_list

    def test_seed_is_probed_and_added(self):
        self.assertEqual(self.merge([A_SEED + '?q=1'], sites=['https://www.example.com']), ['https://www.example.com', A_SEED])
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

    def test_domain_is_resolved_by_the_name_requests_connects_to(self):
        for host, connect_host in (('faß.de', 'xn--fa-hia.de'), ('münchen.de', 'xn--mnchen-3ya.de'), ('σς.example.com', 'xn--3xab.example.com')):
            with self.subTest(host=host):
                seed = 'http://{}:8080/x'.format(host)
                self.assertEqual(urlsplit(requests.Request('GET', seed).prepare().url).hostname, connect_host)
                self.utils.get_ip.reset_mock()
                self.dns[connect_host] = ['192.0.2.10']
                self.assertEqual(self.merge([seed], hosts=[host]), [seed])
                self.utils.get_ip.assert_called_once_with(connect_host)

                self.probe.reset_mock()
                self.dns[connect_host] = ['198.51.100.7']
                self.assertEqual(self.merge([seed], hosts=[host]), [])
                self.probe.assert_not_called()

    def test_name_that_requests_cannot_connect_to_is_never_requested(self):
        for host in ('☃.example.com', 'www。gov.cn'):
            with self.subTest(host=host):
                self.assertEqual(self.merge(['http://{}:8080/x'.format(host)], hosts=[host]), [])
        self.utils.get_ip.assert_not_called()
        self.probe.assert_not_called()

    def test_forbidden_domain_is_checked_by_the_connected_name(self):
        self.dns['xn--fa-hia.de'] = ['192.0.2.10']
        with patch.object(sys.modules['app.utils.security_policy'], 'get_security_policy', lambda: ([], ['xn--fa-hia.de'])):
            self.assertEqual(self.merge(['http://faß.de:8080/x'], hosts=['faß.de']), [])
        self.probe.assert_not_called()

    def test_excluded_ports_apply_whether_port_scan_is_on_or_off(self):
        seeds = [A_SEED, 'https://www.example.com/login', 'http://www.example.com:9001']
        self.assertEqual(self.merge(seeds, port_scan=True, exclude_ports='8443,9000-9010'),
                         ['https://www.example.com/login'])
        self.assertEqual(self.merge(seeds, port_scan=True, exclude_ports='443'), [A_SEED, 'http://www.example.com:9001'])
        self.assertEqual(self.merge(seeds, port_scan=False, exclude_ports='8443'), seeds[1:])
        self.assertEqual(self.merge(seeds, port_scan=True, exclude_ports=''), seeds)

    def test_dead_and_existing_sites_are_not_added(self):
        self.assertEqual(self.merge([A_SEED], sites=[A_SEED]), [A_SEED])
        self.probe.assert_not_called()
        self.probe.side_effect = lambda urls: {}
        self.assertEqual(self.merge([A_SEED]), [])

    def test_each_host_is_resolved_once(self):
        seeds = ['https://www.example.com:8443/{}'.format(i) for i in range(20)]
        self.assertEqual(self.merge(seeds), seeds)
        self.utils.get_ip.assert_called_once_with('www.example.com')


class RealTaskFixture(unittest.TestCase):
    """加载真实的任务类和站点黑名单实现，DNS 解析和 HTTP 探测为 fixture。"""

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
        self.set_site_rules()

    def start(self, patcher):
        self.addCleanup(patcher.stop)
        return patcher.start()

    def set_site_rules(self, *rules):
        from app import utils
        from app.utils.blacklist import match_black_asset_site
        self.start(patch.object(utils, 'is_black_asset_site', lambda site: match_black_asset_site(site, rules) is not None))


class SeedTaskWiringTests(RealTaskFixture):
    """用真实的 DomainTask、IPTask 确认种子进入站点步骤，且站点黑名单照常生效。"""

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
        self.set_site_rules('www.example.com/后台/')
        options = {'seed_sites': ['https://www.example.com:8443/后台/login', A_SEED]}
        self.assertEqual(self.run_domain(options), ['https://www.example.com', A_SEED])
        self.probe.assert_called_once_with([A_SEED])


class SeedResponseTests(RealTaskFixture):
    """接口返回和 Webhook 只显示探测地址，数据库和队列消息保留输入时的写法。"""

    SOURCES = ['http://example.com:8080/a?token=1', 'http://example.com:8080/a?token=2']
    BLOCKED = ['http://example.com:9000/b?token=1']
    SHOWN = {'seed_sites': ['http://example.com:8080/a'], 'blocked_seed_sites': ['http://example.com:9000/b']}

    def setUp(self):
        super().setUp()
        import app.celerytask
        import app.routes
        import app.routes.task
        from app import utils
        from app.config import Config
        self.start(patch.object(Config, 'AUTH', False))
        self.routes = app.routes.task
        self.db = mongomock.MongoClient().arl
        self.start(patch.object(utils, 'conn_db', self.db.__getitem__))
        self.start(patch.object(app.routes, 'conn', self.db.__getitem__))
        self.queue = self.start(patch.object(app.celerytask.arl_task, 'apply_async', return_value='fixture-celery-id'))
        self.policy_id = str(self.db.policy.insert_one({'name': 'fixture', 'policy': {
            'ip_config': {'exclude_ports': '9000'}, 'domain_config': {}, 'site_config': {}}}).inserted_id)

    def dispatch(self):
        resource = self.routes.TaskByPolicy()
        with patch.object(resource, 'parse_args', return_value={
                'name': 'fixture', 'policy_id': self.policy_id, 'target': '\n'.join(self.SOURCES + self.BLOCKED),
                'task_tag': 'task', 'result_set_id': None}):
            return resource.post()

    def assertShown(self, item):
        self.assertEqual({name: item['options'][name] for name in self.SHOWN}, self.SHOWN)
        self.assertNotIn('token', str(item))

    def test_policy_dispatch_and_task_list(self):
        self.assertShown(self.dispatch()['data']['items'][0])
        stored = self.db.task.find_one()['options']
        queued = self.queue.call_args.kwargs['kwargs']['options']['data']['options']
        for options in (stored, queued):
            self.assertEqual((options['seed_sites'], options['blocked_seed_sites']), (self.SOURCES, self.BLOCKED))

        with Flask(__name__).test_request_context('/'):
            data = self.routes.ARLTask().get()
        self.assertEqual(data['total'], 1)
        self.assertShown(data['items'][0])
        self.assertEqual(self.db.task.find_one()['options'], stored)

    def test_new_task(self):
        resource = self.routes.ARLTask()
        with patch.object(resource, 'parse_args', return_value={
                'name': 'fixture', 'target': '\n'.join(self.SOURCES + self.BLOCKED), 'exclude_ports': '9000'}):
            result = resource.post()
        self.assertEqual(result['code'], 200)
        self.assertShown(result['items'][0])
        self.assertEqual(self.db.task.find_one()['options']['seed_sites'], self.SOURCES)

    def test_webhook(self):
        from app.services.webhook import NucleiVulnWebHook
        self.dispatch()
        hook = NucleiVulnWebHook(str(self.db.task.find_one()['_id']), '', '', '')
        self.assertShown(hook.build_data()['task_data'])


class SeedScopeTaskTests(RealTaskFixture):
    """资产组监控、一次性扫描、资产组任务重启和 FOFA 会把策略里的 seed_sites 原样带进任务参数，执行时必须过滤。"""

    FORGED = ['http://203.0.113.9:8080/x', 'http://sub.example.com:8080/x', 'http://198.51.100.7:8080/x',
              'http://example.com:9000/x', 'http://192.0.2.1:9000/x',
              'http://example.com:8080/后台', 'http://192.0.2.1:8080/后台',
              'http://example.com:8080/后台/x?a b', 'http://192.0.2.1:8080/后台/x?a b',
              'http://example.com:8080/ok?q=1', 'http://192.0.2.1:8080/ok?q=1']
    DOMAIN_OK = ['http://example.com:8080/ok']
    IP_OK = ['http://192.0.2.1:8080/ok']

    def setUp(self):
        super().setUp()
        import app.celerytask
        import app.helpers.scope
        import app.routes.taskFofa
        import app.tasks.scheduler as scheduler
        from app import utils
        self.celerytask = app.celerytask
        self.fofa = app.routes.taskFofa
        self.db = mongomock.MongoClient().arl
        for target, name in ((utils, 'conn_db'), (scheduler, 'conn'), (self.fofa, 'conn_db')):
            self.start(patch.object(target, name, self.db.__getitem__))
        self.start(patch('time.sleep'))
        for target, name in ((scheduler, 'sync_asset'), (scheduler, 'update_scheduler_run'), (scheduler, 'webhook'),
                             (app.helpers.scope, 'update_scope_domain_status')):
            self.start(patch.object(target, name))
        for cls, names in (
            (scheduler.DomainExecutor, ('domain_fetch', 'set_wildcard_ip_set', 'set_domain_info_list', 'start_ip_fetch',
                                        'find_site', 'process_wih_domains', 'insert_finger_stat', 'insert_cip_stat',
                                        'insert_task_stat')),
            (self.ip_module.IPTask, ('find_site', 'insert_finger_stat', 'insert_cip_stat', 'insert_task_stat',
                                     'sync_asset', 'dispatch_completion_notifications')),
        ):
            for name in names:
                self.start(patch.object(cls, name))
        self.site_steps = [self.start(patch.object(target, 'WebSiteFetch')) for target in (self.domain_module, self.ip_module)]
        self.queue = self.start(patch.object(app.celerytask.arl_task, 'apply_async', return_value='fixture-celery-id'))
        self.set_site_rules('example.com/后台', '192.0.2.1/后台')

        self.scope_id = str(self.db.asset_scope.insert_one({
            'name': 'fixture', 'scope_type': 'domain', 'scope_array': ['example.com', '192.0.2.1'],
            'domain_array': ['example.com'], 'ip_array': ['192.0.2.1']}).inserted_id)
        self.policy_id = str(self.db.policy.insert_one({'name': 'fixture', 'policy': {
            'ip_config': {'port_scan': False, 'exclude_ports': '9000', 'seed_sites': self.FORGED},
            'domain_config': {}, 'site_config': {}}}).inserted_id)
        self.scheduler_id = str(self.db.scheduler.insert_one({'status': 'running'}).inserted_id)

    def queued(self):
        data = self.queue.call_args.kwargs['kwargs']['options']['data']
        self.assertEqual((data.get('monitor_options') or data['options'])['seed_sites'], self.FORGED)
        return copy.deepcopy(data)

    def assertOnlyProbed(self, handler, data, expected):
        for ips, allowed in ((['192.0.2.10'], expected), (['198.51.100.7'], self.IP_OK if expected == self.IP_OK else [])):
            with self.subTest(ips=ips):
                self.get_ip.return_value = ips
                self.probe.reset_mock()
                for step in self.site_steps:
                    step.reset_mock()
                handler(copy.deepcopy(data))
                self.assertEqual([url for item in self.probe.call_args_list for url in item.args[0]], allowed)
                calls = [item for step in self.site_steps for item in step.call_args_list]
                self.assertEqual([item.kwargs['sites'] for item in calls], [allowed])

    def monitor_data(self, target):
        from app.helpers import get_options_by_policy_id
        options = get_options_by_policy_id(self.policy_id, 'task')
        self.assertEqual(options['seed_sites'], self.FORGED)
        return {'domain': target, 'scope_id': self.scope_id, 'scheduler_id': self.scheduler_id, 'monitor_options': options,
                'name': 'fixture'}

    def test_periodic_monitor(self):
        self.assertOnlyProbed(self.celerytask.domain_exec, self.monitor_data('example.com'), self.DOMAIN_OK)
        self.assertOnlyProbed(self.celerytask.ip_exec, self.monitor_data('192.0.2.1'), self.IP_OK)

    def test_one_time_scan_and_restart_of_scope_task(self):
        from app.helpers.scope import trigger_scope_domain_scan
        from app.helpers.task import restart_task
        trigger_scope_domain_scan(self.scope_id, ['example.com'], self.policy_id)
        data = self.queued()
        self.assertOnlyProbed(self.celerytask.oneshot_domain_exec, data, self.DOMAIN_OK)

        self.db.task.update_one({'_id': ObjectId(data['task_id'])}, {'$set': {'status': 'done', 'options.seed_sites': self.FORGED}})
        restart_task(data['task_id'])
        restarted = self.queued()
        self.assertNotEqual(restarted['task_id'], data['task_id'])
        self.assertOnlyProbed(self.celerytask.oneshot_domain_exec, restarted, self.DOMAIN_OK)

    def test_one_time_ip_scan(self):
        data = self.monitor_data('192.0.2.1')
        data.pop('scheduler_id')
        self.assertOnlyProbed(self.celerytask.oneshot_ip_exec, data, self.IP_OK)

    def test_fofa_task(self):
        self.fofa.submit_fofa_task({'name': 'fixture', 'target': 'Fofa ip 1', 'task_tag': 'task', 'status': 'waiting', 'type': 'fofa',
                                    'options': self.fofa.policy_2_task_options(self.policy_id), 'fofa_ip': ['192.0.2.1']})
        self.assertOnlyProbed(self.celerytask.fofa_task, self.queued(), self.IP_OK)
