"""策略任务下发与资产组绑定闭环的离线单元测试。

覆盖：
1. POST /api/task/policy/ 对资产侦查 (task) 与风险巡航 (risk_cruising) 的资产组绑定、越界严格拦截与结构化 out_of_scope 返回
2. 风险巡航结果集模式归属校验（asset_site/save_result_set 落库 scope_id + 跨组拦截 + 历史无 scope_id 结果集逐项校验）
3. 域名资产组已沉淀 IP 站点在手动风险巡航下的精准放行与外部越界目标拦截
4. 风险巡航完成自动同步状态机（含 result_set 被消费删除后的产出目标复检与零产出归属核验）及 POST /api/task/sync/ 手动重试
"""
import ast
import copy
from contextlib import contextmanager
from datetime import datetime
import functools
import importlib.util
import logging
from pathlib import Path
import re
import string
import sys
import types
import unittest
from unittest.mock import patch
from urllib.parse import unquote, urlsplit

import bson
from bson import ObjectId
from flask import Flask, request
from flask_restx import Api, Namespace, Resource, fields, reqparse
import mongomock
import tld
from urllib3.util.url import parse_url

ROOT = Path(__file__).resolve().parents[1]


def load_nodes(path, env, names):
    tree = ast.parse((ROOT / path).read_text())
    nodes = [
        copy.deepcopy(n)
        for n in tree.body
        if getattr(n, 'name', None) in names
        or isinstance(n, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id in names for t in n.targets)
    ]
    exec(compile(ast.fix_missing_locations(ast.Module(body=nodes, type_ignores=[])), str(path), 'exec'), env)


def make_module(name):
    result = types.ModuleType(name)
    result.__path__ = []
    result.__package__ = name.rpartition('.')[0]
    return result


class FakeQueue:
    def __init__(self):
        self.calls = []
        self.worker = None
        self.error = None

    def apply_async(self, **kwargs):
        self.calls.append(copy.deepcopy(kwargs))
        if self.error:
            raise self.error
        if self.worker:
            self.worker(kwargs['kwargs']['options']['data'])
        return 'queue-policy-fixture-id'


class PolicyScopeBindingTests(unittest.TestCase):
    def setUp(self):
        self.db = mongomock.MongoClient().arl
        self.queue = FakeQueue()
        self.pushes = []
        self.logger = logging.getLogger('policy_scope_binding_fixture')
        self.logger.addHandler(logging.NullHandler())
        self.logger.propagate = False

        names = [
            'app', 'app.utils', 'app.utils.security_policy', 'app.helpers', 'app.helpers.task',
            'app.helpers.scope', 'app.helpers.policy', 'app.services', 'app.services.service_fusion',
            'app.services.syncAsset', 'app.services.task_scope_sync', 'app.celerytask', 'app.modules',
            'app.utils.monitor_diff',
        ]
        modules = {name: make_module(name) for name in names}
        self.patch = patch.dict(sys.modules, modules)
        self.patch.start()
        self.addCleanup(self.patch.stop)

        self.utils = modules['app.utils']
        self.utils.conn_db = self.db.__getitem__
        self.utils.get_logger = lambda: self.logger
        self.utils.curr_date = lambda: '2026-12-27 17:00:00'
        self.utils.curr_date_obj = lambda: datetime(2026, 12, 27, 17, 0, 0)
        self.utils.to_datetime_obj = lambda val, fallback_oid=None: val if isinstance(val, datetime) else datetime(2026, 12, 27, 17, 0, 0)
        self.utils.truncate_string = lambda value: value[:200]
        self.utils.message_push = lambda **kwargs: self.pushes.append(kwargs)
        self.utils.build_ret = lambda error, data: dict(error if isinstance(error, dict) else {'code': 400, 'message': error}, data=data)
        self.utils.url = types.SimpleNamespace(cut_filename=lambda x: str(x).strip().rstrip('/'))

        modules['app'].utils = self.utils
        modules['app'].services = modules['app.services']
        modules['app'].celerytask = modules['app.celerytask']
        modules['app.celerytask'].arl_task = self.queue
        modules['app.utils.monitor_diff'].log_monitor_diff_summary = lambda task_id: None
        modules['app.utils.security_policy'].get_security_policy = lambda: (['198.51.100.0/24'], ['gov.cn'])

        sf_spec = importlib.util.spec_from_file_location('app.services.service_fusion', ROOT / 'app/services/service_fusion.py')
        sf_mod = importlib.util.module_from_spec(sf_spec)
        sf_spec.loader.exec_module(sf_mod)
        sys.modules['app.services.service_fusion'] = sf_mod
        modules['app.services'].service_fusion = sf_mod

        ip_spec = importlib.util.spec_from_file_location('fixture_ipy_policy', ROOT / 'app/utils/IPy.py')
        ipy = importlib.util.module_from_spec(ip_spec)
        ip_spec.loader.exec_module(ipy)

        domain_env = dict(__name__='app.utils.domain', __package__='app.utils', re=re, tld=tld, blackdomain_list=['blocked.example.com'], blackhexie_list=[])
        ip_env = dict(__name__='app.utils.ip', __package__='app.utils', re=re, IP=ipy.IP)
        load_nodes('app/utils/domain.py', domain_env, [
            'is_valid_domain', 'is_valid_fuzz_domain', 'extract_fuzz_parent_domain',
            'is_in_scope', 'is_in_scopes', 'check_domain_black', 'is_forbidden_domain'
        ])
        load_nodes('app/utils/ip.py', ip_env, [
            '_parse_ip_spec', 'parse_ip_interval', 'normalize_ip_target', 'is_vaild_ip_target', 'ip_in_scope', 'not_in_black_ips'
        ])

        parse_env = dict(get_tld=tld.get_tld)
        load_nodes('app/utils/__init__.py', parse_env, ['domain_parsed', 'get_fld'])
        self.utils.domain_parsed = parse_env['domain_parsed']
        self.utils.get_fld = parse_env['get_fld']
        self.utils.domain = types.SimpleNamespace(is_forbidden_domain=domain_env['is_forbidden_domain'])
        for fn in ['is_valid_domain', 'is_valid_fuzz_domain', 'extract_fuzz_parent_domain', 'is_in_scopes', 'check_domain_black']:
            setattr(self.utils, fn, domain_env[fn])
        self.utils.is_vaild_ip_target = ip_env['is_vaild_ip_target']
        self.utils.normalize_ip_target = ip_env['normalize_ip_target']
        self.utils.parse_ip_interval = ip_env['parse_ip_interval']
        self.utils.not_in_black_ips = ip_env['not_in_black_ips']
        self.utils.is_black_asset_site = lambda site: False

        constants = modules['app.modules'].__dict__
        load_nodes('app/modules/__init__.py', constants, [
            'TaskStatus', 'TaskTag', 'TaskType', 'SchedulerStatus',
            'TaskSyncStatus', 'ScopeValidationError', 'CeleryAction', 'CeleryRoutingKey'
        ])
        constants = {k: v for k, v in constants.items() if not k.startswith('__')}
        self.constants = constants

        task_env = modules['app.helpers.task'].__dict__
        task_env.update(constants, utils=self.utils, bson=bson, re=re, string=string, unquote=unquote, urlsplit=urlsplit, parse_url=parse_url, logger=self.logger)
        load_nodes('app/helpers/task.py', task_env, [
            'target2list', 'URL_TARGET_SCHEMES', 'url_target_to_host', 'URL_DEFAULT_PORTS', 'URL_UNRESERVED_CHARS',
            'MAX_SEED_SITES', 'MAX_SEED_SITE_LENGTH', 'MAX_SEED_SOURCE_LENGTH', 'url_to_seed_site', 'url_to_seed_source',
            'collect_seed_sites', 'seed_display_site', 'hide_seed_query', 'hide_target_query', 'filter_seed_sites', 'is_black_seed_site', 'split_seed_sites', 'bind_seed_sites',
            'get_ip_domain_list', 'build_task_data',
            'submit_task', 'submit_task_task', 'submit_risk_cruising', 'get_task_data', 'restart_task'
        ])

        scope_env = modules['app.helpers.scope'].__dict__
        scope_env.update(constants, bson=bson, utils=self.utils, ip_in_scope=ip_env['ip_in_scope'], is_in_scopes=domain_env['is_in_scopes'])
        load_nodes('app/helpers/scope.py', scope_env, [
            '_extract_scope_arrays', 'check_target_in_scope', '_is_ip_range_or_cidr',
            '_extract_risk_origin_and_host',
            'validate_risk_cruising_targets_format_and_security',
            '_is_risk_target_in_scope_arrays', 'check_risk_cruising_targets_in_scope',
            'validate_risk_cruising_scope', 'validate_task_scope',
            '_collect_risk_task_produced_targets', 'validate_task_doc_scope',
            'get_scope_by_scope_id', 'update_scope_domain_status'
        ])

        policy_env = modules['app.helpers.policy'].__dict__
        policy_env.update(constants, bson=bson, utils=self.utils)
        load_nodes('app/helpers/policy.py', policy_env, ['normalize_site_capture', 'get_options_by_policy_id'])

        sync_env = modules['app.services.syncAsset'].__dict__
        sync_env.update(copy=copy, re=re, ObjectId=ObjectId, utils=self.utils, conn=self.db.__getitem__, logger=self.logger)
        load_nodes('app/services/syncAsset.py', sync_env, ['SyncAsset', 'sync_asset'])
        modules['app.services'].sync_asset = sync_env['sync_asset']

        guarded_env = modules['app.services.task_scope_sync'].__dict__
        guarded_env.update(constants, ObjectId=ObjectId, utils=self.utils, validate_task_doc_scope=scope_env['validate_task_doc_scope'])
        load_nodes('app/services/task_scope_sync.py', guarded_env, ['sync_task_to_scope'])
        self.sync_task_to_scope = guarded_env['sync_task_to_scope']

        common_env = dict(utils=self.utils, services=modules['app.services'], ObjectId=ObjectId, logger=self.logger, contextmanager=contextmanager)
        load_nodes('app/services/commonTask.py', common_env, ['CommonTask'])
        self.common_cls = common_env['CommonTask']

        load_nodes('app/celerytask.py', modules['app.celerytask'].__dict__, ['domain_task_sync'])
        self.run_sync_worker = modules['app.celerytask'].domain_task_sync

        # 构建最小 Flask API 路由（TaskByPolicy + SyncTask + ARLSaveResultSet._persist_asset_site_result_set）
        self.app = Flask(__name__)
        api = Api(self.app, prefix='/api')
        route_env = dict(Resource=Resource, reqparse=reqparse, fields=fields)
        load_nodes('app/routes/__init__.py', route_env, ['ARLResource'])
        auth_env = dict(functools=functools, Config=types.SimpleNamespace(AUTH=True), user_login_header=lambda: request.headers.get('Token') == 'fixture-token')
        load_nodes('app/utils/user.py', auth_env, ['auth'])

        errors = types.SimpleNamespace(
            Success={'code': 200, 'message': 'success'},
            Error={'code': 500, 'message': 'error'},
            PolicyIDNotFound={'code': 404, 'message': 'policy not found'},
            NotFoundScopeID={'code': 405, 'message': 'scope not found'},
            TaskTargetIsEmpty={'code': 406, 'message': 'target is empty'},
            TaskTargetNotInScope={'code': 407, 'message': 'target not in scope'},
            ResultSetIDNotFound={'code': 408, 'message': 'result set not found'},
            ResultSetIsEmpty={'code': 409, 'message': 'result set empty'},
            NotFoundTask={'code': 410, 'message': 'task not found'},
            TaskIsRunning={'code': 411, 'message': 'task running'},
            TaskSyncDealing={'code': 412, 'message': 'sync dealing'},
            QueryResultIsEmpty={'code': 413, 'message': 'query empty'},
        )
        self.errors = errors
        route_env.update(
            ns=Namespace('task'),
            auth=auth_env['auth'],
            utils=self.utils,
            ObjectId=ObjectId,
            conn=self.db.__getitem__,
            celerytask=types.SimpleNamespace(arl_task=self.queue),
            logger=self.logger,
            ErrorMsg=errors,
            get_options_by_policy_id=policy_env['get_options_by_policy_id'],
            get_scope_by_scope_id=scope_env['get_scope_by_scope_id'],
            check_target_in_scope=scope_env['check_target_in_scope'],
            check_risk_cruising_targets_in_scope=scope_env['check_risk_cruising_targets_in_scope'],
            validate_risk_cruising_targets_format_and_security=scope_env['validate_risk_cruising_targets_format_and_security'],
            target2list=task_env['target2list'],
            hide_seed_query=task_env['hide_seed_query'],
            submit_task_task=task_env['submit_task_task'],
            submit_risk_cruising=task_env['submit_risk_cruising'],
            **constants,
        )
        load_nodes('app/routes/task.py', route_env, ['sync_task_fields', 'task_by_policy_fields'])
        tree = ast.parse((ROOT / 'app/routes/task.py').read_text())
        for cls in tree.body:
            if isinstance(cls, ast.ClassDef) and cls.name in ('TaskByPolicy', 'SyncTask'):
                cls_cp = copy.deepcopy(cls)
                exec(compile(ast.fix_missing_locations(ast.Module(body=[cls_cp], type_ignores=[])), 'app/routes/task.py', 'exec'), route_env)
        api.add_namespace(route_env['ns'])
        self.client = self.app.test_client()
        self.headers = {'Token': 'fixture-token'}

        # 加载 assetSite.py 中的 _persist_asset_site_result_set 辅助验证
        as_env = dict(utils=self.utils, ErrorMsg=errors)
        as_tree = ast.parse((ROOT / 'app/routes/assetSite.py').read_text())
        for cls in as_tree.body:
            if isinstance(cls, ast.ClassDef) and cls.name == 'ARLSaveResultSet':
                for item in cls.body:
                    if isinstance(item, ast.FunctionDef) and item.name == '_persist_asset_site_result_set':
                        fn_cp = copy.deepcopy(item)
                        fn_cp.decorator_list = []
                        exec(compile(ast.fix_missing_locations(ast.Module(body=[fn_cp], type_ignores=[])), 'app/routes/assetSite.py', 'exec'), as_env)
        self.persist_result_set = as_env['_persist_asset_site_result_set']

        # 预置策略与两个资产组
        self.policy_id = str(self.db.policy.insert_one({
            'name': '全量策略',
            'policy': {
                'domain_config': {'domain_brute': False},
                'ip_config': {'port_scan': False},
                'site_config': {'site_identify': True, 'nuclei_scan': True},
                'poc_config': [{'plugin_name': 'demo_poc', 'enable': True}],
                'brute_config': [],
                'file_leak': False,
            },
        }).inserted_id)

        self.scope_a_id = str(self.db.asset_scope.insert_one({
            'name': '核心业务组',
            'domain_array': ['example.com'],
            'ip_array': ['192.0.2.0/24'],
            'scope_array': ['example.com', '192.0.2.0/24'],
        }).inserted_id)

        self.scope_b_id = str(self.db.asset_scope.insert_one({
            'name': '边缘测试组',
            'domain_array': ['other.org'],
            'ip_array': ['198.51.100.0/24'],
            'scope_array': ['other.org', '198.51.100.0/24'],
        }).inserted_id)

    def post_policy(self, payload):
        return self.client.post('/api/task/policy/', json=payload, headers=self.headers).get_json()

    def post_sync(self, payload):
        return self.client.post('/api/task/sync/', json=payload, headers=self.headers).get_json()

    def test_task_policy_dispatch_validates_scope_and_returns_structured_out_of_scope(self):
        # 合法目标（含 {fuzz} 子域与 CIDR 内 IP）顺利下发
        ok = self.post_policy({
            'policy_id': self.policy_id,
            'name': '资产侦查任务-核心业务组-全量策略',
            'task_tag': 'task',
            'target': 'api.example.com\n{fuzz}.sub.example.com\n192.0.2.10',
            'related_scope_id': self.scope_a_id,
        })
        self.assertEqual(ok['code'], 200)
        self.assertEqual(len(ok['data']['items']), 3)
        for item in ok['data']['items']:
            stored = self.db.task.find_one({'_id': ObjectId(item['task_id'])})
            self.assertEqual(stored['options']['related_scope_id'], self.scope_a_id)
            self.assertEqual(stored['related_scope_name'], '核心业务组')
            self.assertEqual(stored['sync_status'], 'default')

        # 越界目标：严格拦截，返回业务码 TaskTargetNotInScope 与完整 out_of_scope 清单
        before_count = self.db.task.count_documents({})
        rejected = self.post_policy({
            'policy_id': self.policy_id,
            'name': '越界侦查',
            'task_tag': 'task',
            'target': 'api.example.com\nevil-example.com\n192.0.3.1',
            'related_scope_id': self.scope_a_id,
        })
        self.assertEqual(rejected['code'], self.errors.TaskTargetNotInScope['code'])
        self.assertEqual(set(rejected['data']['out_of_scope']), {'evil-example.com', '192.0.3.1'})
        self.assertEqual(self.db.task.count_documents({}), before_count)

    def test_risk_cruising_manual_targets_validate_origin_asset_ip_cidr_and_blacklist(self):
        # 模拟域名资产组已沉淀的 IP 站点与 IP 记录
        self.db.asset_site.insert_one({
            'scope_id': self.scope_a_id,
            'site': 'http://203.0.113.10:8080',
        })
        self.db.asset_ip.insert_one({
            'scope_id': self.scope_a_id,
            'ip': '203.0.113.20',
        })

        # 合法目标：URL、host:port、带子路径的已沉淀 IP 站点、asset_ip 里的 IP:端口 全部放行
        ok = self.post_policy({
            'policy_id': self.policy_id,
            'name': '风险巡航任务-核心业务组-全量策略',
            'task_tag': 'risk_cruising',
            'target': 'https://sub.example.com:8443/admin\n192.0.2.5:22\nhttp://203.0.113.10:8080/actuator/env\n203.0.113.20:22',
            'related_scope_id': self.scope_a_id,
        })
        self.assertEqual(ok['code'], 200)
        task_id = ok['data']['items'][0]['task_id']
        stored = self.db.task.find_one({'_id': ObjectId(task_id)})
        self.assertEqual(stored['related_scope_name'], '核心业务组')
        self.assertEqual(stored['sync_status'], 'default')
        self.assertEqual(stored['options']['related_scope_id'], self.scope_a_id)

        # CIDR 网段与 IP 区间（无论是否绑定资产组）必须被明确拒绝，杜绝假阴性空扫
        for related in (self.scope_a_id, ''):
            cidr_rejected = self.post_policy({
                'policy_id': self.policy_id,
                'name': '网段巡航拒绝',
                'task_tag': 'risk_cruising',
                'target': '192.0.2.0/24\n192.0.2.1-10',
                'related_scope_id': related,
            })
            self.assertEqual(cidr_rejected['code'], 400)
            self.assertEqual(set(cidr_rejected['data']['invalid_targets']), {'192.0.2.0/24', '192.0.2.1-10'})

        # 黑名单 IP / 禁止域 / 黑名单域名均被拦截
        for blocked_target in ('http://198.51.100.1:8080/login', 'https://a.gov.cn', 'https://blocked.example.com/a'):
            blk = self.post_policy({
                'policy_id': self.policy_id,
                'name': '黑名单巡航拦截',
                'task_tag': 'risk_cruising',
                'target': blocked_target,
            })
            self.assertEqual(blk['code'], 400)

        # 越界 URL / 伪装域名 / 未沉淀 IP 全部拦截并返回结构化 out_of_scope
        rejected = self.post_policy({
            'policy_id': self.policy_id,
            'name': '越界巡航',
            'task_tag': 'risk_cruising',
            'target': 'https://evil-example.com/login\nhttp://203.0.113.99:8080',
            'related_scope_id': self.scope_a_id,
        })
        self.assertEqual(rejected['code'], self.errors.TaskTargetNotInScope['code'])
        self.assertEqual(
            set(rejected['data']['out_of_scope']),
            {'https://evil-example.com/login', 'http://203.0.113.99:8080'},
        )

    def test_risk_cruising_atomic_use_scope_sites_and_rollback_on_dispatch_error(self):
        self.db.asset_site.insert_many([
            {'scope_id': self.scope_a_id, 'site': 'https://app.example.com/'},
            {'scope_id': self.scope_a_id, 'site': 'http://203.0.113.10:8080'},
        ])

        # 0 站点资产组 -> 返回 ResultSetIsEmpty 且不泄漏结果集
        empty_res = self.post_policy({
            'policy_id': self.policy_id,
            'name': '空站点巡航',
            'task_tag': 'risk_cruising',
            'target': '',
            'related_scope_id': self.scope_b_id,
            'use_scope_sites': True,
        })
        self.assertEqual(empty_res['code'], self.errors.ResultSetIsEmpty['code'])
        self.assertEqual(self.db.result_set.count_documents({}), 0)

        # 派发异常 -> 自动回滚删除刚创建的 result_set，零孤儿泄漏
        self.queue.error = RuntimeError('broker offline')
        failed_res = self.post_policy({
            'policy_id': self.policy_id,
            'name': '失败回滚巡航',
            'task_tag': 'risk_cruising',
            'target': '',
            'related_scope_id': self.scope_a_id,
            'use_scope_sites': True,
        })
        self.assertEqual(failed_res['code'], self.errors.Error['code'])
        self.assertEqual(self.db.result_set.count_documents({}), 0)
        self.queue.error = None

        # 正常单请求原子打包并下发
        ok = self.post_policy({
            'policy_id': self.policy_id,
            'name': '原子巡航',
            'task_tag': 'risk_cruising',
            'target': '',
            'related_scope_id': self.scope_a_id,
            'use_scope_sites': True,
        })
        self.assertEqual(ok['code'], 200)
        task_id = ok['data']['items'][0]['task_id']
        stored = self.db.task.find_one({'_id': ObjectId(task_id)})
        self.assertEqual(stored['result_set_scope_id'], self.scope_a_id)
        self.assertEqual(stored['related_scope_name'], '核心业务组')
        rs_doc = self.db.result_set.find_one({'_id': ObjectId(stored['result_set_id'])})
        self.assertEqual(rs_doc['scope_id'], self.scope_a_id)
        self.assertEqual(rs_doc['total'], 2)

    def test_risk_cruising_result_set_same_scope_sync_tolerates_path_vulns_and_redirects(self):
        self.db.asset_site.insert_one({'scope_id': self.scope_a_id, 'site': 'http://203.0.113.10:8080'})
        rs_a = self.persist_result_set(['https://app.example.com', 'http://203.0.113.10:8080'], scope_id=self.scope_a_id)
        self.assertEqual(rs_a['code'], 200)
        rs_a_id = rs_a['data']['result_set_id']

        # 跨组提交结果集 -> 严格拦截
        cross = self.post_policy({
            'policy_id': self.policy_id,
            'name': '跨组巡航',
            'task_tag': 'risk_cruising',
            'target': '',
            'result_set_id': rs_a_id,
            'related_scope_id': self.scope_b_id,
        })
        self.assertEqual(cross['code'], self.errors.TaskTargetNotInScope['code'])

        # 非法 ObjectId result_set_id -> 返回 ResultSetIDNotFound 而非 500
        bad_rs = self.post_policy({
            'policy_id': self.policy_id,
            'name': '非法结果集',
            'task_tag': 'risk_cruising',
            'target': '',
            'result_set_id': 'not-an-object-id',
            'related_scope_id': self.scope_a_id,
        })
        self.assertEqual(bad_rs['code'], self.errors.ResultSetIDNotFound['code'])

        ok = self.post_policy({
            'policy_id': self.policy_id,
            'name': '风险巡航-核心业务组',
            'task_tag': 'risk_cruising',
            'target': '',
            'result_set_id': rs_a_id,
            'related_scope_id': self.scope_a_id,
        })
        self.assertEqual(ok['code'], 200)
        task_id = ok['data']['items'][0]['task_id']
        stored = self.db.task.find_one({'_id': ObjectId(task_id)})

        # 模拟执行期消费删除 result_set，并产出带路径的 IP 站点漏洞与 301 跳转第三方 URL
        self.db.result_set.delete_one({'_id': ObjectId(rs_a_id)})
        self.db.vuln.insert_one({
            'task_id': task_id,
            'target': 'http://203.0.113.10:8080/actuator/env',
            'plugin_name': 'demo_poc',
        })
        self.db.site.insert_one({
            'task_id': task_id,
            'site': 'https://sso.thirdparty-cdn.net/login',
        })
        self.db.task.update_one({'_id': ObjectId(task_id)}, {'$set': {'status': 'done'}})

        # 同组自动同步不应被带路径漏洞或 301 跳转误杀
        common = self.common_cls(task_id)
        common.options = stored['options']
        common.sync_asset(push_flag=True)
        synced_task = self.db.task.find_one({'_id': ObjectId(task_id)})
        self.assertEqual(synced_task['sync_status'], 'default')
        self.assertEqual(synced_task['synced_scope_id'], self.scope_a_id)
        self.assertEqual(self.db.asset_vuln.count_documents({'scope_id': self.scope_a_id}), 1)

        # 跨组手动同步至资产组 B -> 仍对产出目标严格校验并拦截
        cross_sync = self.post_sync({'task_id': task_id, 'scope_id': self.scope_b_id})
        self.assertEqual(cross_sync['code'], self.errors.TaskTargetNotInScope['code'])

        # 若资产组 A 已被删除 -> 同组同步必须失败并提示资产组不存在
        self.db.asset_scope.delete_one({'_id': ObjectId(self.scope_a_id)})
        self.assertFalse(self.sync_task_to_scope(task_id, self.scope_a_id))
        failed_task = self.db.task.find_one({'_id': ObjectId(task_id)})
        self.assertEqual(failed_task['sync_status'], 'error')
        self.assertIn('不存在', failed_task['sync_error'])

    def test_legacy_mixed_scope_without_split_arrays_still_validates(self):
        mixed_id = str(self.db.asset_scope.insert_one({
            'name': '历史混合组',
            'scope_type': 'mixed',
            'scope_array': ['legacy.example.com', '192.0.2.0/24'],
        }).inserted_id)
        ok = self.post_policy({
            'policy_id': self.policy_id,
            'name': '混合组侦查',
            'task_tag': 'task',
            'target': 'sub.legacy.example.com\n192.0.2.9',
            'related_scope_id': mixed_id,
        })
        self.assertEqual(ok['code'], 200)

    def test_risk_cruising_manual_sync_endpoint_supports_retry_and_blocks_cross_scope(self):
        ok = self.post_policy({
            'policy_id': self.policy_id,
            'name': '手动同步风险巡航',
            'task_tag': 'risk_cruising',
            'target': 'https://portal.example.com',
            'related_scope_id': self.scope_a_id,
        })
        self.assertEqual(ok['code'], 200)
        task_id = ok['data']['items'][0]['task_id']
        self.db.vuln.insert_one({'task_id': task_id, 'target': 'https://portal.example.com', 'plugin_name': 'demo_poc'})
        self.db.task.update_one({'_id': ObjectId(task_id)}, {'$set': {'status': 'done', 'sync_status': 'error', 'sync_error': 'network hiccup'}})

        # 试图手动同步到不匹配的资产组 B -> 拒绝
        wrong_sync = self.post_sync({'task_id': task_id, 'scope_id': self.scope_b_id})
        self.assertEqual(wrong_sync['code'], self.errors.TaskTargetNotInScope['code'])

        # 重试同步到原资产组 A -> 派发成功并清掉 sync_error
        self.queue.worker = self.run_sync_worker
        retry_sync = self.post_sync({'task_id': task_id, 'scope_id': self.scope_a_id})
        self.assertEqual(retry_sync['code'], 200)
        final_task = self.db.task.find_one({'_id': ObjectId(task_id)})
        self.assertEqual(final_task['sync_status'], 'default')
        self.assertEqual(final_task['synced_scope_id'], self.scope_a_id)
        self.assertNotIn('sync_error', final_task)
        self.assertEqual(self.db.asset_vuln.count_documents({'scope_id': self.scope_a_id}), 1)


if __name__ == '__main__':
    unittest.main()
