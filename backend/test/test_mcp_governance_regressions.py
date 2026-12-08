"""MCP regressions using real handlers, an in-memory DB and no scan traffic."""

import ast
import asyncio
import hashlib
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, Mock

import pytest
from security_support import app_env as _app_env
from security_support import load_source, make_client

app_env = _app_env


@pytest.fixture
def mcp(app_env):
    module = load_source(app_env.monkeypatch, 'app.mcp_server', 'app/mcp_server.py')
    server = module.MCPServer()
    server._record_audit_log = AsyncMock()
    return module, server


def create_key(env, *, scopes=None, expires=None, suffix='a'):
    token = 'arl_mcp_' + suffix * 32
    key_id = env.db.mcp_key.insert_one({
        'name': 'fixture', 'key_hash': hashlib.sha256(token.encode()).hexdigest(),
        'status': 'active', 'scopes': scopes if scopes is not None else ['asset:read'],
        'expire_at': expires,
    }).inserted_id
    return token, key_id


class MemoryWriter:
    def __init__(self):
        self.output = bytearray()
    def get_extra_info(self, name):
        return ('127.0.0.1', 12345)
    def write(self, data):
        self.output.extend(data)
    async def drain(self):
        pass
    def close(self):
        pass
    async def wait_closed(self):
        pass


async def post_message(server, session_id, token=None, method='tools/call'):
    body = json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': {
        'name': 'get_asset_profile', 'arguments': {'target': 'example.test'}}}).encode()
    header = f'Token: {token}\r\n' if token is not None else ''
    reader = asyncio.StreamReader()
    reader.feed_data((f'POST /mcp/message?sessionId={session_id} HTTP/1.1\r\n'
                     f'Host: fixture\r\n{header}Content-Length: {len(body)}\r\n\r\n').encode() + body)
    reader.feed_eof()
    writer = MemoryWriter()
    await server.handle_client(reader, writer)
    return bytes(writer.output)


@pytest.mark.parametrize('change', ['revoke', 'delete', 'expire'])
@pytest.mark.parametrize('include_token', [False, True])
def test_existing_sessions_recheck_credentials(app_env, mcp, change, include_token):
    module, server = mcp
    token, key_id = create_key(app_env)
    session = module.MCPSession('fixture', server.authenticate_token(token))
    server.sessions['fixture'] = session
    if change == 'delete':
        app_env.db.mcp_key.delete_one({'_id': key_id})
    else:
        values = {'status': 'revoked'} if change == 'revoke' else {'expire_at': datetime.now(UTC) - timedelta(seconds=1)}
        app_env.db.mcp_key.update_one({'_id': key_id}, {'$set': values})
    profile = Mock(side_effect=AssertionError('Revoked credentials must not read assets'))
    app_env.monkeypatch.setattr(module, 'build_asset_profile', profile)
    response = asyncio.run(post_message(server, 'fixture', token if include_token else None))
    assert b'401 Unauthorized' in response
    assert session.is_closed
    profile.assert_not_called()


def test_explicit_other_credential_cannot_borrow_session(app_env, mcp):
    module, server = mcp
    token, _ = create_key(app_env)
    other, _ = create_key(app_env, suffix='b')
    session = module.MCPSession('fixture', server.authenticate_token(token))
    server.sessions['fixture'] = session
    response = asyncio.run(post_message(server, 'fixture', other))
    assert b'401 Unauthorized' in response
    assert not session.is_closed


def test_naive_utc_expiry_is_independent_of_container_timezone(app_env, mcp):
    _, server = mcp
    token, key_id = create_key(app_env, expires=datetime.now(UTC) + timedelta(hours=1))
    assert app_env.db.mcp_key.find_one({'_id': key_id})['expire_at'].tzinfo is None
    original = os.environ.get('TZ')
    try:
        for zone in ('Asia/Shanghai', 'UTC', 'America/Los_Angeles'):
            os.environ['TZ'] = zone
            time.tzset()
            assert server.authenticate_token(token)
        app_env.db.mcp_key.update_one({'_id': key_id}, {'$set': {'expire_at': datetime.now(UTC) - timedelta(seconds=1)}})
        assert server.authenticate_token(token) is None
    finally:
        if original is None:
            os.environ.pop('TZ', None)
        else:
            os.environ['TZ'] = original
        time.tzset()


def test_discovery_and_execution_share_policy_and_scopes(app_env, mcp):
    _, server = mcp
    server._dispatch_enabled = False
    app_env.db.mcp_config.insert_one({'_id': 'global', 'tool_switches': {
        'create_scan_task': True, 'stop_scan_task': True, 'search_assets': False}})
    readonly = {'scopes': ['asset:read']}
    operator = {'scopes': ['asset:read', 'task:dispatch']}
    assert {t['name'] for t in server.get_supported_tools(readonly)} == {
        'get_asset_profile', 'get_enterprise_profile', 'get_task_status',
        'list_tasks', 'list_asset_groups', 'list_policies',
        'get_attack_surface_summary', 'list_enterprises',
    }
    assert {t['name'] for t in server.get_supported_tools(operator)} == {
        'get_asset_profile', 'get_enterprise_profile', 'get_task_status',
        'list_tasks', 'list_asset_groups', 'list_policies',
        'get_attack_surface_summary', 'list_enterprises',
        'create_scan_task', 'stop_scan_task',
    }
    result, error = asyncio.run(server.handle_tool_call('search_assets', {'query': 'fixture'}, operator))
    assert error and result['code'] == 403
    app_env.db.mcp_config.update_one({'_id': 'global'}, {'$set': {'tool_switches.create_scan_task': False}})
    assert 'create_scan_task' not in {t['name'] for t in server.get_supported_tools(operator)}


def test_stdio_key_is_readonly_and_can_be_revoked(app_env, mcp):
    route = load_source(app_env.monkeypatch, 'app.routes.mcp', 'app/routes/mcp.py')
    token, key_id = create_key(app_env)
    profile = Mock(return_value={'target': 'example.test'})
    app_env.monkeypatch.setattr(route, 'build_asset_profile', profile)
    client = make_client(app_env, route.ns)
    headers = {'Token': token}
    assert client.get('/api/mcp/asset_profile?target=example.test', headers=headers).status_code == 200
    assert client.get('/api/mcp/keys', headers=headers).status_code == 401
    assert client.get('/protected', headers=headers).status_code == 401
    app_env.db.mcp_key.update_one({'_id': key_id}, {'$set': {'status': 'revoked'}})
    assert client.get('/api/mcp/asset_profile?target=example.test', headers=headers).status_code == 401
    assert profile.call_count == 1


def test_stdio_enforces_tool_switch_and_read_scope(app_env, mcp):
    route = load_source(app_env.monkeypatch, 'app.routes.mcp', 'app/routes/mcp.py')
    token, key_id = create_key(app_env, scopes=['task:dispatch'])
    client = make_client(app_env, route.ns)
    assert client.get('/api/mcp/asset_profile?target=example.test', headers={'Token': token}).status_code == 403
    app_env.db.mcp_key.update_one({'_id': key_id}, {'$set': {'scopes': ['asset:read']}})
    app_env.db.mcp_config.insert_one({'_id': 'global', 'tool_switches': {'get_asset_profile': False}})
    assert client.get('/api/mcp/asset_profile?target=example.test', headers={'Token': token}).status_code == 403


def test_quota_shared_by_sse_and_stdio_returns_http_429(app_env, mcp):
    module, server = mcp
    security = __import__('app.mcp_security', fromlist=['consume_mcp_quota'])
    app_env.monkeypatch.setattr(security.time, 'time', lambda: 1200.0)
    app_env.db.mcp_config.insert_one({'_id': 'global', 'rate_limit_per_min': 10})
    token, _ = create_key(app_env)
    user = server.authenticate_token(token)
    server.sessions['fixture'] = module.MCPSession('fixture', user)
    app_env.monkeypatch.setattr(module, 'build_asset_profile', Mock(return_value={'target': 'fixture'}))
    route = load_source(app_env.monkeypatch, 'app.routes.mcp', 'app/routes/mcp.py')
    app_env.monkeypatch.setattr(route, 'build_asset_profile', Mock(return_value={'target': 'fixture'}))
    client = make_client(app_env, route.ns)

    async def call_sse():
        for _ in range(5):
            assert b'202 Accepted' in await post_message(server, 'fixture')
            result = await asyncio.wait_for(server.sessions['fixture'].queue.get(), 2)
            assert not result['result']['isError']
    asyncio.run(call_sse())
    for _ in range(5):
        assert client.get('/api/mcp/asset_profile?target=fixture', headers={'Token': token}).status_code == 200
    response = asyncio.run(post_message(server, 'fixture'))
    assert b'429 Too Many Requests' in response and b'Retry-After:' in response
    response = client.get('/api/mcp/asset_profile?target=fixture', headers={'Token': token})
    assert response.status_code == 429 and response.headers['Retry-After'] == '60'
    assert module.build_asset_profile.call_count == 5
    app_env.monkeypatch.setattr(security.time, 'time', lambda: 1260.0)
    assert client.get('/api/mcp/asset_profile?target=fixture', headers={'Token': token}).status_code == 200


def test_quota_atomic_across_workers_and_keys(app_env, mcp):
    security = __import__('app.mcp_security', fromlist=['consume_mcp_quota'])
    app_env.monkeypatch.setattr(security.time, 'time', lambda: 1200.0)
    policy = {'rate_limit_per_min': 10}
    def consume(_):
        try:
            security.consume_mcp_quota({'token': 'fixture-one'}, policy)
            return True
        except security.MCPRequestError as error:
            assert error.status == 429
            return False
    with ThreadPoolExecutor(max_workers=8) as pool:
        assert sum(pool.map(consume, range(40))) == 10
    security.consume_mcp_quota({'token': 'fixture-two'}, policy)


def test_export_uses_complete_dedicated_key_in_post_body(app_env, mcp):
    route = load_source(app_env.monkeypatch, 'app.routes.mcp', 'app/routes/mcp.py')
    token, _ = create_key(app_env)
    client = make_client(app_env, route.ns)
    headers = {'Token': 'fixture-api-key'}
    response = client.post('/api/mcp/export_server', headers=headers,
                           json={'host': 'https://example.test', 'raw_key': token})
    assert response.status_code == 200
    tree = ast.parse(response.get_data(as_text=True))
    constants = {n.targets[0].id: n.value.value for n in tree.body
                 if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name) and isinstance(n.value, ast.Constant)}
    assert constants['DEFAULT_TOKEN'] == token
    assert client.post('/api/mcp/export_server', headers=headers, json={'raw_key': token[:12] + '...'}).status_code == 400
    assert client.get('/api/mcp/export_server', headers=headers, query_string={'raw_key': token}).status_code == 400


def test_unavailable_quota_store_rejects_before_tool_execution(app_env, mcp):
    module, server = mcp
    token, _ = create_key(app_env)
    server.sessions['fixture'] = module.MCPSession('fixture', server.authenticate_token(token))
    broken = Mock()
    broken.find_one_and_update.side_effect = RuntimeError('fixture unavailable')
    app_env.monkeypatch.setattr(app_env.utils, 'conn_db',
        lambda name: broken if name == 'mcp_rate_limit' else app_env.db[name])
    profile = Mock()
    app_env.monkeypatch.setattr(module, 'build_asset_profile', profile)
    assert b'503 Service Unavailable' in asyncio.run(post_message(server, 'fixture'))
    profile.assert_not_called()


def test_stdio_audits_usage_without_recording_credentials(app_env, mcp):
    route = load_source(app_env.monkeypatch, 'app.routes.mcp', 'app/routes/mcp.py')
    token, key_id = create_key(app_env)
    app_env.monkeypatch.setattr(route, 'build_asset_profile', Mock(return_value={'target': 'example.test'}))
    response = make_client(app_env, route.ns).get('/api/mcp/asset_profile?target=example.test', headers={'Token': token})
    assert response.status_code == 200
    entry = app_env.db.mcp_log.find_one()
    assert entry['key_id'] == str(key_id) and entry['status'] == 'success'
    assert token not in repr(entry)
    assert app_env.db.mcp_key.find_one({'_id': key_id})['last_used_at']


def test_sse_health_endpoint_and_overview_probe(app_env, mcp):
    _, server = mcp
    async def scenario():
        reader = asyncio.StreamReader()
        reader.feed_data(b'GET /health HTTP/1.1\r\nHost: fixture\r\n\r\n')
        reader.feed_eof()
        writer = MemoryWriter()
        await server.handle_client(reader, writer)
        return bytes(writer.output).decode('utf-8')
    raw = asyncio.run(scenario())
    assert '200 OK' in raw
    payload = json.loads(raw.split('\r\n\r\n', 1)[1])
    assert payload['status'] == 'running'
    assert payload['sessions'] == 0

    route = load_source(app_env.monkeypatch, 'app.routes.mcp', 'app/routes/mcp.py')
    app_env.monkeypatch.setattr(route, '_probe_sse_service', lambda: {'sse_status': 'online', 'sse_sessions': 2, 'http_sessions': 3})
    client = make_client(app_env, route.ns)
    ov = client.get('/api/mcp/overview', headers={'Token': 'fixture-api-key'}).get_json()['data']
    assert ov['service_status'] == 'running'
    assert ov['sse_status'] == 'online'
    assert ov['sse_sessions'] == 2
    assert ov['http_sessions'] == 3


def test_stdio_rest_endpoints_enforce_policy_and_scopes(app_env, mcp):
    route = load_source(app_env.monkeypatch, 'app.routes.mcp', 'app/routes/mcp.py')
    ro_token, _ = create_key(app_env, scopes=['asset:read'])
    exp_token, _ = create_key(app_env, suffix='e', expires=datetime.now(UTC) - timedelta(hours=1))
    assert exp_token
    app_env.db.site.insert_one({'site': 'https://target.example', 'title': 'Portal'})
    app_env.db.mcp_config.insert_one({'_id': 'global', 'tool_switches': {
        'get_asset_profile': True, 'get_enterprise_profile': True,
        'search_assets': True, 'get_task_status': True,
        'create_scan_task': True, 'stop_scan_task': False,
    }})

    client = make_client(app_env, route.ns)
    tools_res = client.get('/api/mcp/tools', headers={'Token': ro_token})
    assert tools_res.status_code == 200
    assert {t['name'] for t in tools_res.get_json()['tools']} == {
        'get_asset_profile', 'get_enterprise_profile', 'search_assets', 'get_task_status',
        'list_tasks', 'list_asset_groups', 'list_policies',
        'get_attack_surface_summary', 'list_enterprises',
    }

    search_res = client.get('/api/mcp/search_assets?query=target.example&asset_type=site', headers={'Token': ro_token})
    assert search_res.status_code == 200
    assert search_res.get_json()['total'] == 1

    denied_res = client.post('/api/mcp/create_scan_task', headers={'Token': ro_token},
                             json={'name': 'test', 'target': 'example.com'})
    assert denied_res.status_code == 403

    keys_res = client.get('/api/mcp/keys?status=expired', headers={'Token': 'fixture-api-key'})
    assert keys_res.status_code == 200
    items = keys_res.get_json()['data']['items']
    assert len(items) == 1 and items[0]['is_expired'] is True


def test_max_search_limit_range_and_dynamic_tool_schema(app_env, mcp):
    _, server = mcp
    route = load_source(app_env.monkeypatch, 'app.routes.mcp', 'app/routes/mcp.py')
    asset_mod = __import__('app.mcp_asset', fromlist=['TOOL_SEARCH_ASSETS'])
    ro_token, _ = create_key(app_env, scopes=['asset:read'])
    client = make_client(app_env, route.ns)
    admin_headers = {'Token': 'fixture-api-key'}

    # Accept up to 1000 and reject out-of-range values
    assert client.post('/api/mcp/config', headers=admin_headers, json={'max_search_limit': 1000}).status_code == 200
    assert client.get('/api/mcp/config', headers=admin_headers).get_json()['data']['max_search_limit'] == 1000
    for bad in (0, 1001, True, '500'):
        assert client.post('/api/mcp/config', headers=admin_headers, json={'max_search_limit': bad}).status_code == 400

    # Both SSE tools/list and REST /api/mcp/tools reflect live max_search_limit without mutating static definition
    sse_search = next(t for t in server.get_supported_tools({'scopes': ['asset:read']}) if t['name'] == 'search_assets')
    rest_search = next(
        t for t in client.get('/api/mcp/tools', headers={'Token': ro_token}).get_json()['tools']
        if t['name'] == 'search_assets'
    )
    for schema in (sse_search, rest_search):
        limit_prop = schema['inputSchema']['properties']['limit']
        assert limit_prop['minimum'] == 1
        assert limit_prop['maximum'] == 1000
        assert limit_prop['default'] == 10
        assert '1-1000' in limit_prop['description']

    # When max_search_limit < 10, schema default clamps to maximum to stay valid JSON Schema
    assert client.post('/api/mcp/config', headers=admin_headers, json={'max_search_limit': 5}).status_code == 200
    low_search = next(
        t for t in client.get('/api/mcp/tools', headers={'Token': ro_token}).get_json()['tools']
        if t['name'] == 'search_assets'
    )
    assert low_search['inputSchema']['properties']['limit']['maximum'] == 5
    assert low_search['inputSchema']['properties']['limit']['default'] == 5
    assert asset_mod.TOOL_SEARCH_ASSETS['inputSchema']['properties']['limit']['maximum'] == 50


def test_search_assets_high_limit_truncation_and_site_headers_projection(app_env, mcp):
    route = load_source(app_env.monkeypatch, 'app.routes.mcp', 'app/routes/mcp.py')
    ro_token, _ = create_key(app_env, scopes=['asset:read'])
    client = make_client(app_env, route.ns)
    admin_headers = {'Token': 'fixture-api-key'}

    app_env.db.site.insert_many([
        {
            'site': f'https://batch-{i}.example.test',
            'title': f'Batch Portal {i}',
            'headers': 'HTTP/1.1 200 OK\r\nServer: nginx\r\nSet-Cookie: secret=1',
            'header': 'legacy-header',
            'body': '<html>large body</html>',
            'favicon': {'hash': 12345, 'data': 'base64-blob'},
        }
        for i in range(250)
    ])

    assert client.post('/api/mcp/config', headers=admin_headers, json={'max_search_limit': 220}).status_code == 200
    clamped = client.get(
        '/api/mcp/search_assets?query=batch-&asset_type=site&limit=300',
        headers={'Token': ro_token},
    )
    assert clamped.status_code == 200
    body = clamped.get_json()
    assert body['total'] == 220
    assert len(body['items']) == 220
    assert body['limit'] == 220
    assert body['max_search_limit'] == 220
    assert body['truncated'] is True
    sample = body['items'][0]
    assert 'headers' not in sample and 'header' not in sample and 'body' not in sample
    assert 'data' not in sample.get('favicon', {})
    assert sample.get('favicon', {}).get('hash') == 12345
    last_log = app_env.db.mcp_log.find_one(sort=[('_id', -1)])
    assert last_log['summary'] == '命中 220 / 250 条记录（已截断）'

    assert client.post('/api/mcp/config', headers=admin_headers, json={'max_search_limit': 500}).status_code == 200
    full = client.get(
        '/api/mcp/search_assets?query=batch-&asset_type=site&limit=250',
        headers={'Token': ro_token},
    )
    assert full.status_code == 200
    full_body = full.get_json()
    assert full_body['total'] == 250
    assert full_body['returned'] == 250
    assert full_body['total_matched'] == 250
    assert full_body['page'] == 1
    assert full_body['has_more'] is False
    assert full_body['limit'] == 250
    assert full_body['max_search_limit'] == 500
    assert full_body['truncated'] is False
    last_log = app_env.db.mcp_log.find_one(sort=[('_id', -1)])
    assert last_log['summary'] == '命中 250 条记录'

    empty = client.get(
        '/api/mcp/search_assets?query=no-such-asset&asset_type=site',
        headers={'Token': ro_token},
    )
    assert empty.status_code == 200
    empty_body = empty.get_json()
    assert empty_body == {
        'items': [],
        'total': 0,
        'returned': 0,
        'total_matched': 0,
        'type': 'site',
        'page': 1,
        'limit': 10,
        'max_search_limit': 500,
        'has_more': False,
        'truncated': False,
    }


def test_new_discovery_tools_scoped_search_x_api_key_and_skill_export(app_env, mcp):
    """验证 list_tasks / list_asset_groups / list_policies / search_assets(task_id & scope_id) / X-API-Key / ARTEX Skill 导出"""
    import zipfile
    import io as pyio
    from bson import ObjectId

    route = load_source(app_env.monkeypatch, 'app.routes.mcp', 'app/routes/mcp.py')
    ro_token, _ = create_key(app_env, scopes=['asset:read'])
    client = make_client(app_env, route.ns)

    t1_id = ObjectId('670000000000000000000011')
    t2_id = ObjectId('670000000000000000000012')
    t3_id = ObjectId('670000000000000000000013')
    s1_id = ObjectId('670000000000000000000021')
    p1_id = ObjectId('670000000000000000000031')

    app_env.db.task.insert_many([
        {'_id': t1_id, 'name': 'Alpha Recon', 'target': 'alpha.example', 'status': 'done', 'task_tag': 'task', 'statistic': {'site_cnt': 3}},
        {'_id': t2_id, 'name': 'Beta Scan', 'target': 'beta.example', 'status': 'fetch_site', 'task_tag': 'task', 'statistic': {}},
        {'_id': t3_id, 'name': 'Gamma Err', 'target': 'gamma.example', 'status': 'error', 'task_tag': 'task', 'statistic': {}},
    ])
    app_env.db.asset_scope.insert_many([
        {
            '_id': s1_id, 'name': 'Core Group', 'scope_type': 'domain',
            'enterprise_name': 'Example Corp', 'scope_array': ['alpha.example', 'beta.example'],
        },
        {
            '_id': ObjectId('670000000000000000000022'), 'name': 'Modern Mixed Group', 'scope_type': 'mixed',
            'domain_array': ['mixed.example'], 'ip_array': ['192.0.2.10'],
            'scope_array': ['mixed.example', '192.0.2.10'],
        },
    ])
    app_env.db.site.insert_one({'task_id': str(t1_id), 'site': 'https://t1.alpha.example', 'title': 'T1 Portal'})
    app_env.db.asset_site.insert_one({'scope_id': str(s1_id), 'site': 'https://s1.alpha.example', 'title': 'Scope Portal'})
    app_env.db.asset_domain.insert_one({'scope_id': str(s1_id), 'domain': 's1.alpha.example'})
    app_env.db.asset_nuclei_result.insert_one({'scope_id': str(s1_id), 'vuln_name': 'CVE-2025-0001'})
    app_env.db.policy.insert_one({
        '_id': p1_id, 'name': 'Fast Scan', 'desc': 'Top100 + Nuclei', 'is_default': True,
        'policy': {
            'domain_config': {'domain_brute': True},
            'ip_config': {'port_scan': True, 'port_scan_type': 'top100', 'service_detection': True},
            'site_config': {'site_identify': True, 'nuclei_scan': True},
            'file_leak': True,
            'poc_config': [{'plugin_name': 'p1', 'enable': True}, {'plugin_name': 'p2', 'enable': False}],
        },
    })

    x_headers = {'X-API-Key': ro_token}

    # 1. list_tasks with aggregate status filters + unified Chinese status labels
    tasks_all = client.get('/api/mcp/tasks', headers=x_headers).get_json()
    assert tasks_all['status'] == 'success' and tasks_all['pagination']['total'] == 3
    by_tid = {item['task_id']: item for item in tasks_all['items']}
    assert by_tid[str(t1_id)]['status_label'] == '已完成'
    assert by_tid[str(t2_id)]['status_label'] == '进行中 · fetch_site'
    assert by_tid[str(t3_id)]['status_label'] == '异常失败'

    tasks_active = client.get('/api/mcp/tasks?status=active', headers=x_headers).get_json()
    assert [i['task_id'] for i in tasks_active['items']] == [str(t2_id)]

    tasks_abnormal = client.get('/api/mcp/tasks?status=abnormal', headers=x_headers).get_json()
    assert [i['task_id'] for i in tasks_abnormal['items']] == [str(t3_id)]

    # 2. list_asset_groups with exact asset counts (including nuclei_result) and mixed scope_type support
    groups = client.get('/api/mcp/asset_groups?keyword=Core', headers=x_headers).get_json()
    assert groups['status'] == 'success' and groups['pagination']['total'] == 1
    g_item = groups['items'][0]
    assert g_item['scope_id'] == str(s1_id)
    assert g_item['asset_counts'] == {
        'site': 1,
        'domain': 1,
        'ip': 0,
        'service': 0,
        'vuln': 0,
        'nuclei_result': 1,
        'fileleak': 0,
        'wih': 0,
        'url': 0,
        'stat_finger': 0,
        'cert': 0,
        'cip': 0,
        'npoc_service': 0,
    }

    domain_groups = client.get('/api/mcp/asset_groups?scope_type=domain', headers=x_headers).get_json()
    assert domain_groups['status'] == 'success' and domain_groups['pagination']['total'] == 2
    ip_groups = client.get('/api/mcp/asset_groups?scope_type=ip', headers=x_headers).get_json()
    assert ip_groups['status'] == 'success' and ip_groups['pagination']['total'] == 1
    assert ip_groups['items'][0]['name'] == 'Modern Mixed Group'
    mixed_groups = client.get('/api/mcp/asset_groups?scope_type=mixed', headers=x_headers).get_json()
    assert mixed_groups['status'] == 'success' and mixed_groups['pagination']['total'] == 1
    assert mixed_groups['items'][0]['scope_type'] == 'mixed'

    # get_task_status includes unified status_label
    t2_status = client.get(f'/api/mcp/task_status?task_id={t2_id}', headers=x_headers).get_json()
    assert t2_status['status_label'] == '进行中 · fetch_site'

    # 3. list_policies with compact summary
    policies = client.get('/api/mcp/policies', headers=x_headers).get_json()
    assert policies['status'] == 'success' and policies['pagination']['total'] == 1
    p_item = policies['items'][0]
    assert p_item['policy_id'] == str(p1_id) and p_item['is_default'] is True
    assert p_item['summary']['port_scan_type'] == 'top100'
    assert p_item['summary']['poc_count'] == 1

    # 4. search_assets by task_id / scope_id without query + mutual exclusion & empty rejection
    task_search = client.get(f'/api/mcp/search_assets?task_id={t1_id}&asset_type=site', headers=x_headers)
    assert task_search.status_code == 200
    ts_body = task_search.get_json()
    assert ts_body['total'] == 1 and ts_body['collection'] == 'site' and ts_body['task_id'] == str(t1_id)

    scope_search = client.get(f'/api/mcp/search_assets?scope_id={s1_id}&asset_type=site', headers=x_headers)
    assert scope_search.status_code == 200
    ss_body = scope_search.get_json()
    assert ss_body['total'] == 1 and ss_body['collection'] == 'asset_site' and ss_body['scope_id'] == str(s1_id)

    assert client.get('/api/mcp/search_assets?asset_type=site', headers=x_headers).status_code == 400
    assert client.get(f'/api/mcp/search_assets?task_id={t1_id}&scope_id={s1_id}', headers=x_headers).status_code == 400
    _, bool_err = route.search_mcp_assets(query='x', limit=True)
    assert bool_err is True
    _, page_bool_err = route.list_mcp_tasks(page=True)
    assert page_bool_err is True

    # 5. export_artex_skill (md + zip)
    admin_headers = {'Token': 'fixture-api-key'}
    md_resp = client.get('/api/mcp/export_artex_skill', headers=admin_headers)
    assert md_resp.status_code == 200 and 'mcps: arl-next' in md_resp.get_data(as_text=True)
    zip_resp = client.get('/api/mcp/export_artex_skill?format=zip', headers=admin_headers)
    assert zip_resp.status_code == 200
    with zipfile.ZipFile(pyio.BytesIO(zip_resp.data), 'r') as zf:
        assert 'arl-next-mcp/SKILL.md' in zf.namelist()


def test_streamable_http_enforces_revocation_session_isolation_and_quota(app_env, mcp):
    """验证 Streamable HTTP 凭据吊销 401、跨凭据隔离 401、工具越权 denied 审计与分钟配额 429"""
    module, server = mcp
    server._record_audit_log = module.MCPServer._record_audit_log.__get__(server)
    security = __import__('app.mcp_security', fromlist=['consume_mcp_quota'])
    app_env.monkeypatch.setattr(security.time, 'time', lambda: 2400.0)
    app_env.db.mcp_config.insert_one({'_id': 'global', 'rate_limit_per_min': 10})
    token_a, key_a_id = create_key(app_env, scopes=['asset:read'], suffix='c')
    token_b, _ = create_key(app_env, scopes=['asset:read'], suffix='d')

    async def send_http(method, path, token=None, sid=None, payload=None):
        body = json.dumps(payload).encode() if payload is not None else b''
        hdrs = f'Host: fixture\r\n'
        if token is not None:
            hdrs += f'Authorization: Bearer {token}\r\n'
        if sid:
            hdrs += f'Mcp-Session-Id: {sid}\r\n'
        if payload is not None:
            hdrs += f'Content-Type: application/json\r\nContent-Length: {len(body)}\r\n'
        reader = asyncio.StreamReader()
        reader.feed_data(f'{method} {path} HTTP/1.1\r\n{hdrs}\r\n'.encode() + body)
        reader.feed_eof()
        writer = MemoryWriter()
        await server.handle_client(reader, writer)
        return bytes(writer.output)

    init_raw = asyncio.run(send_http('POST', '/mcp', token=token_a, payload={
        'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {'protocolVersion': '2025-06-18'}
    }))
    assert b'200 OK' in init_raw
    sid = next(line.split(':', 1)[1].strip() for line in init_raw.split(b'\r\n\r\n', 1)[0].decode().splitlines()
               if line.lower().startswith('mcp-session-id:'))

    # Another key cannot reuse token_a's session
    cross_raw = asyncio.run(send_http('POST', '/mcp', token=token_b, sid=sid, payload={
        'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list', 'params': {}
    }))
    assert b'401 Unauthorized' in cross_raw

    # Calling write tool with read-only key returns JSON-RPC isError denied + deterministically audits
    denied_raw = asyncio.run(send_http('POST', '/mcp', token=token_a, sid=sid, payload={
        'jsonrpc': '2.0', 'id': 3, 'method': 'tools/call',
        'params': {'name': 'create_scan_task', 'arguments': {'name': 'x', 'target': 'example.com'}}
    }))
    assert b'200 OK' in denied_raw
    denied_rpc = json.loads(denied_raw.split(b'\r\n\r\n', 1)[1].decode())
    assert denied_rpc['result']['isError'] is True
    assert json.loads(denied_rpc['result']['content'][0]['text'])['status'] == 'denied'
    denied_logs = list(app_env.db.mcp_log.find({'tool_name': 'create_scan_task', 'status': 'denied'}))
    assert len(denied_logs) == 1 and denied_logs[0]['target'] == 'example.com'

    # Revoking key immediately rejects further calls on the session with 401
    app_env.db.mcp_key.update_one({'_id': key_a_id}, {'$set': {'status': 'revoked'}})
    revoked_raw = asyncio.run(send_http('POST', '/mcp', token=token_a, sid=sid, payload={
        'jsonrpc': '2.0', 'id': 4, 'method': 'tools/list', 'params': {}
    }))
    assert b'401 Unauthorized' in revoked_raw


def test_p0_p1_attack_surface_summary_enterprises_10_type_search_and_cdn_isolation(app_env, mcp):
    """验证 P0+P1：10类资产条件检索与翻页/精简、严格400校验、攻击面一跳鸟瞰、全量企业列表与CDN同IP旁站隔离"""
    from bson import ObjectId

    route = load_source(app_env.monkeypatch, 'app.routes.mcp', 'app/routes/mcp.py')
    ro_token, _ = create_key(app_env, scopes=['asset:read'])
    client = make_client(app_env, route.ns)
    headers = {'X-API-Key': ro_token}

    sid = ObjectId('670000000000000000000091')
    tid = ObjectId('670000000000000000000092')
    app_env.db.asset_scope.insert_one({
        '_id': sid,
        'name': 'Demo Corp',
        'scope_type': 'domain',
        'enterprise_name': 'Demo Corp Ltd',
        'scope_array': ['demo.example'],
    })
    app_env.db.task.insert_one({
        '_id': tid,
        'name': 'Demo Task',
        'target': 'demo.example',
        'status': 'done',
    })

    # Insert 55 sites (heavy fields + fingerprints + mixed statuses) to test pagination, finger filter, and <15KB compaction
    app_env.db.asset_site.insert_many([
        {
            'scope_id': str(sid),
            'site': f'https://app-{i}.demo.example',
            'hostname': f'app-{i}.demo.example',
            'ip': '192.0.2.50',
            'title': f'Demo Portal {i}',
            'status': 200 if i % 2 == 0 else 403,
            'http_server': 'Tengine' if i < 15 else 'nginx',
            'finger': [{'name': 'apollo-adminservice', 'confidence': 100, 'icon': 'base64'}] if i < 12 else [{'name': 'Tengine'}],
            'headers': 'HTTP/1.1 200 OK\r\n' + 'X-Pad: ' + ('A' * 800),
            'body': '<html>' + ('B' * 2000) + '</html>',
            'screenshot': '/screenshots/big.jpg',
            'simhash': '1234567890abcdef',
            'update_diff': {'old': 'x', 'new': 'y'},
            'favicon': {'hash': 9988, 'data': 'C' * 1000},
        }
        for i in range(55)
    ])
    app_env.db.asset_domain.insert_many([
        {'scope_id': str(sid), 'domain': 'api.demo.example', 'type': 'A', 'record': ['192.0.2.50'], 'ips': ['192.0.2.50']},
        {'scope_id': str(sid), 'domain': 'cdn.demo.example', 'type': 'CNAME', 'record': ['edge.cdn.example'], 'ips': ['192.0.2.50']},
    ])
    app_env.db.asset_ip.insert_one({
        'scope_id': str(sid),
        'ip': '192.0.2.50',
        'domain': ['api.demo.example'],
        'port_info': [
            {'port_id': 443, 'service_name': 'https', 'product': 'nginx', 'version': '1.24'},
            {'port_id': 5601, 'service_name': 'kibana', 'product': 'Kibana', 'version': '7.10'},
            {'port_id': 22, 'service_name': 'ssh', 'product': 'OpenSSH', 'version': '8.9'},
        ],
    })
    app_env.db.asset_service.insert_many([
        {'scope_id': str(sid), 'ip': '192.0.2.50', 'port_id': 5601, 'service_name': 'kibana', 'product': 'Kibana', 'version': '7.10', 'target': '192.0.2.50:5601'},
        {'scope_id': str(sid), 'ip': '192.0.2.51', 'port_id': 22, 'service_name': 'ssh', 'product': 'OpenSSH', 'version': '8.9', 'target': '192.0.2.51:22'},
        {'scope_id': str(sid), 'ip': '192.0.2.52', 'port_id': 443, 'service_name': 'https', 'product': 'nginx', 'target': '192.0.2.52:443'},
    ])
    app_env.db.asset_vuln.insert_one({
        'scope_id': str(sid), 'vul_name': 'Grafana Path Traversal', 'severity': 'high',
        'target': 'https://app-0.demo.example', 'plugin_name': 'grafana_lfi',
    })
    app_env.db.asset_nuclei_result.insert_one({
        'scope_id': str(sid), 'vuln_name': 'Exposed Actuator', 'vuln_severity': 'medium',
        'template_id': 'springboot-actuator', 'target': 'https://app-1.demo.example',
    })
    app_env.db.asset_fileleak.insert_one({
        'scope_id': str(sid), 'url': 'https://app-0.demo.example/.env', 'site': 'https://app-0.demo.example',
        'status_code': 200, 'title': 'env', 'content_length': 420,
    })
    app_env.db.asset_wih.insert_many([
        {'scope_id': str(sid), 'record_type': 'password', 'content': 'db_pass=***', 'site': 'https://app-0.demo.example', 'source': 'main.js'},
        {'scope_id': str(sid), 'record_type': 'domain', 'content': 'static.demo.example', 'site': 'https://app-0.demo.example', 'source': 'main.js'},
    ])
    app_env.db.asset_url.insert_one({
        'scope_id': str(sid), 'url': 'https://app-0.demo.example/api/v1/users', 'site': 'https://app-0.demo.example',
        'status_code': 200, 'title': 'users', 'source': 'katana',
    })
    app_env.db.asset_cert.insert_one({
        'scope_id': str(sid), 'ip': '192.0.2.50', 'port': 443,
        'cert': {
            'subject_dn': 'CN=*.demo.example',
            'issuer_dn': 'CN=Demo CA',
            'validity': {'start': '2026-01-01', 'end': '2027-01-01'},
            'extensions': {'subjectAltName': 'DNS:*.demo.example'},
        },
    })
    app_env.db.asset_npoc_service.insert_one({
        'scope_id': str(sid), 'scheme': 'mysql', 'host': '192.0.2.55', 'port': '3306', 'target': 'mysql://192.0.2.55:3306',
    })
    app_env.db.asset_stat_finger.insert_many([
        {'scope_id': str(sid), 'name': 'Tengine', 'cnt': 43},
        {'scope_id': str(sid), 'name': 'apollo-adminservice', 'cnt': 12},
    ])
    app_env.db.asset_cip.insert_one({
        'scope_id': str(sid), 'cidr_ip': '192.0.2.0/24', 'ip_count': 4, 'domain_count': 2,
    })
    app_env.db.icp_task.insert_many([
        {'_id': ObjectId('6700000000000000000000a1'), 'name': 'Demo Corp Recon', 'company_name': 'Demo Corp Ltd', 'status': 'done', 'synced_scope_id': str(sid), 'synced_scope_name': 'Demo Corp'},
        {'_id': ObjectId('6700000000000000000000a2'), 'name': 'Standalone Corp Recon', 'company_name': 'Standalone Corp', 'status': 'done'},
        {'_id': ObjectId('6700000000000000000000a3'), 'name': 'Deleted Scope Corp', 'company_name': 'Deleted Scope Corp', 'status': 'done', 'synced_scope_id': '6700000000000000000000ff', 'synced_scope_name': 'Gone Scope'},
    ])

    # 1. Invalid asset_type MUST return 400 (no silent fallback to site)
    bad_type = client.get(f'/api/mcp/search_assets?scope_id={sid}&asset_type=other_service', headers=headers)
    assert bad_type.status_code == 400
    assert 'Unsupported asset_type' in bad_type.get_json()['message']

    # 2. Compact 50-site payload (<15KB) + pagination (page=2) + total_matched
    p1 = client.get(f'/api/mcp/search_assets?scope_id={sid}&asset_type=site&limit=50&page=1', headers=headers)
    assert p1.status_code == 200
    raw_bytes = len(p1.data)
    assert raw_bytes < 15000, f'Expected compact 50-site payload <15KB, got {raw_bytes}'
    p1_body = p1.get_json()
    assert p1_body['returned'] == 50 and p1_body['total'] == 50 and p1_body['total_matched'] == 55 and p1_body['has_more'] is True
    sample_site = p1_body['items'][0]
    assert 'screenshot' not in sample_site and 'simhash' not in sample_site and 'headers' not in sample_site and 'finger' not in sample_site
    assert isinstance(sample_site.get('fingerprints'), list)

    p2 = client.get(f'/api/mcp/search_assets?scope_id={sid}&asset_type=site&limit=50&page=2', headers=headers)
    p2_body = p2.get_json()
    assert p2_body['returned'] == 5 and p2_body['total_matched'] == 55 and p2_body['page'] == 2 and p2_body['has_more'] is False

    # 3. Structured filters across all 10 asset types
    finger_res = client.get(f'/api/mcp/search_assets?scope_id={sid}&asset_type=site&finger=apollo-adminservice&status_code=200', headers=headers).get_json()
    assert finger_res['total_matched'] == 6 and all('apollo-adminservice' in it['fingerprints'] and it['status'] == 200 for it in finger_res['items'])

    svc_res = client.get(f'/api/mcp/search_assets?scope_id={sid}&asset_type=service&port=5601', headers=headers).get_json()
    assert svc_res['total_matched'] == 1 and svc_res['items'][0]['service_name'] == 'kibana'

    ip_res = client.get(f'/api/mcp/search_assets?scope_id={sid}&asset_type=ip&port=22&service_name=ssh', headers=headers).get_json()
    assert ip_res['total_matched'] == 1 and ip_res['items'][0]['ports'][0]['port'] == 22

    vuln_res = client.get(f'/api/mcp/search_assets?scope_id={sid}&asset_type=vuln&limit=10', headers=headers).get_json()
    assert vuln_res['total_matched'] == 2
    assert {it['source'] for it in vuln_res['items']} == {'poc', 'nuclei'}
    assert vuln_res['collection'] == 'asset_vuln+asset_nuclei_result'

    fl_res = client.get(f'/api/mcp/search_assets?scope_id={sid}&asset_type=fileleak&status_code=200', headers=headers).get_json()
    assert fl_res['total_matched'] == 1 and fl_res['items'][0]['url'].endswith('/.env')

    wih_res = client.get(f'/api/mcp/search_assets?scope_id={sid}&asset_type=wih&record_type=password', headers=headers).get_json()
    assert wih_res['total_matched'] == 1 and wih_res['items'][0]['record_type'] == 'password'

    url_res = client.get(f'/api/mcp/search_assets?scope_id={sid}&asset_type=url&query=/api/v1', headers=headers).get_json()
    assert url_res['total_matched'] == 1

    cert_res = client.get(f'/api/mcp/search_assets?scope_id={sid}&asset_type=cert&port=443', headers=headers).get_json()
    assert cert_res['total_matched'] == 1 and '*.demo.example' in cert_res['items'][0]['subject_dn']

    npoc_res = client.get(f'/api/mcp/search_assets?scope_id={sid}&asset_type=npoc_service&port=3306&service_name=mysql', headers=headers).get_json()
    assert npoc_res['total_matched'] == 1 and npoc_res['items'][0]['port'] == '3306'

    dom_res = client.get(f'/api/mcp/search_assets?scope_id={sid}&asset_type=domain&record_type=CNAME', headers=headers).get_json()
    assert dom_res['total_matched'] == 1 and dom_res['items'][0]['domain'] == 'cdn.demo.example'

    # 4. get_attack_surface_summary
    summary = client.get(f'/api/mcp/attack_surface_summary?scope_id={sid}&top_n=10', headers=headers).get_json()
    assert summary['status'] == 'success'
    assert summary['asset_counts']['site'] == 55 and summary['asset_counts']['fileleak'] == 1 and summary['asset_counts']['wih'] == 2
    assert summary['top_fingerprints'][0] == {'name': 'Tengine', 'count': 43}
    assert {p['port'] for p in summary['top_non_web_ports']} == {5601, 22}
    assert 443 not in {p['port'] for p in summary['top_non_web_ports']}
    assert summary['wih_sensitive'] == [{'record_type': 'password', 'count': 1}]
    assert summary['top_c_segments'][0]['cidr_ip'] == '192.0.2.0/24'
    assert summary['npoc_service_protocols'] == [{'scheme': 'mysql', 'count': 1}]
    assert len(summary['vuln_highlights']) == 2
    assert client.get(f'/api/mcp/attack_surface_summary?scope_id={sid}&task_id={tid}', headers=headers).status_code == 400

    # 5. list_enterprises (includes Standalone Corp & Deleted Scope Corp with stale synced_scope_id)
    ents = client.get('/api/mcp/enterprises', headers=headers).get_json()
    assert ents['status'] == 'success' and ents['pagination']['total'] == 3
    by_name = {it['company_name']: it for it in ents['items']}
    assert by_name['Demo Corp Ltd']['has_asset_group'] is True and by_name['Demo Corp Ltd']['synced_scope_id'] == str(sid)
    assert by_name['Standalone Corp']['has_asset_group'] is False
    assert by_name['Deleted Scope Corp']['has_asset_group'] is False and 'synced_scope_id' not in by_name['Deleted Scope Corp']

    # 6. get_asset_profile CDN sibling isolation + asset_cert fallback + site IP fallback
    prof = client.get('/api/mcp/asset_profile?target=app-0.demo.example', headers=headers).get_json()
    assert isinstance(prof.get('web'), dict) and prof['web']['url'] == 'https://app-0.demo.example'
    assert prof.get('resolved_ips') == ['192.0.2.50']
    assert len(prof.get('same_ip_sites', [])) == 10
    assert prof.get('_meta_same_ip_sites_total', 0) >= 29
    assert isinstance(prof.get('cert'), dict) and '*.demo.example' in prof['cert']['subject']

    # 7. Case-insensitive finger resolution via asset_stat_finger exact-match acceleration
    ci_finger = client.get(f'/api/mcp/search_assets?scope_id={sid}&asset_type=site&finger=tengine&status_code=200', headers=headers).get_json()
    assert ci_finger['total_matched'] == 22


def test_p1_hardening_summary_cache_policy_cache_async_audit_and_skill_mapping(app_env, mcp):
    """验证 P1/P0 加固：鸟瞰短期缓存、策略缓存与保存失效、非阻塞异步审计队列 flush、以及 SKILL.md 精确类型约束"""
    from bson import ObjectId

    module, server = mcp
    route = load_source(app_env.monkeypatch, 'app.routes.mcp', 'app/routes/mcp.py')
    asset_mod = __import__('app.mcp_asset', fromlist=['clear_mcp_summary_cache'])
    sec_mod = __import__('app.mcp_security', fromlist=['load_mcp_policy', 'invalidate_mcp_policy_cache'])
    ro_token, _ = create_key(app_env, scopes=['asset:read'])
    client = make_client(app_env, route.ns)
    admin_headers = {'Token': 'fixture-api-key'}
    ro_headers = {'X-API-Key': ro_token}

    # 1. Summary TTL cache hit & explicit clear
    sid = ObjectId('670000000000000000000099')
    app_env.db.asset_scope.insert_one({'_id': sid, 'name': 'CacheScope', 'scope_type': 'domain', 'scope_array': ['c.example']})
    app_env.db.asset_site.insert_one({'scope_id': str(sid), 'site': 'https://c1.example', 'status': 200})
    asset_mod.clear_mcp_summary_cache()
    app_env.monkeypatch.setenv('ARL_MCP_SUMMARY_CACHE_TTL', '30')

    s1 = client.get(f'/api/mcp/attack_surface_summary?scope_id={sid}', headers=ro_headers).get_json()
    assert s1['asset_counts']['site'] == 1
    app_env.db.asset_site.insert_one({'scope_id': str(sid), 'site': 'https://c2.example', 'status': 200})
    # Within TTL returns cached count=1
    s2 = client.get(f'/api/mcp/attack_surface_summary?scope_id={sid}', headers=ro_headers).get_json()
    assert s2['asset_counts']['site'] == 1
    # After clear returns fresh count=2
    asset_mod.clear_mcp_summary_cache()
    s3 = client.get(f'/api/mcp/attack_surface_summary?scope_id={sid}', headers=ro_headers).get_json()
    assert s3['asset_counts']['site'] == 2

    # 2. Policy TTL cache + immediate invalidation on POST /api/mcp/config
    sec_mod.invalidate_mcp_policy_cache()
    app_env.monkeypatch.setenv('ARL_MCP_POLICY_CACHE_TTL', '30')
    p_before = sec_mod.load_mcp_policy(False)
    assert p_before['rate_limit_per_min'] == 120
    assert client.post('/api/mcp/config', headers=admin_headers, json={'rate_limit_per_min': 300}).status_code == 200
    p_after = sec_mod.load_mcp_policy(False)
    assert p_after['rate_limit_per_min'] == 300

    # 3. Dedicated thread pool & non-blocking async audit + flush
    assert server._thread_workers >= 8
    server._record_audit_log = module.MCPServer._record_audit_log.__get__(server)
    server.server = object()  # simulate active listening server
    server._async_audit_enabled = True
    async def run_async_audit():
        await server.handle_tool_call('list_asset_groups', {}, {'scopes': ['asset:read'], 'token': ro_token, 'key_id': 'k1', 'key_name': 'k1'})
        await server.flush_audit_logs()
    asyncio.run(run_async_audit())
    server.close_executor()
    assert app_env.db.mcp_log.count_documents({'tool_name': 'list_asset_groups'}) >= 1

    # 4. SKILL.md P0 insert_assets exact type & anti-url-misclassification contract
    skill_md = client.get('/api/mcp/export_artex_skill', headers=admin_headers).get_data(as_text=True)
    assert 'root_domain' in skill_md and 'subdomain' in skill_md and '严禁传入 `url` 字段' in skill_md
    assert '禁止重复调用 `get_attack_surface_summary`' in skill_md
    assert 'scope_id="<scope_id>"' in skill_md


def test_asset_profile_scope_id_isolation_and_short_cache(app_env, mcp):
    import sys
    module, server = mcp
    route = load_source(app_env.monkeypatch, 'app.routes.mcp', 'app/routes/mcp.py')
    asset_mod = sys.modules['app.mcp_asset']
    asset_mod.clear_mcp_profile_cache()

    sid_a = '6700000000000000000000a1'
    sid_b = '6700000000000000000000b2'
    tid = '6700000000000000000000c3'

    # Global task-level doc should NOT bleed into scoped asset_* query
    app_env.db.site.insert_one({
        'task_id': tid, 'site': 'https://api.scope.example', 'hostname': 'api.scope.example',
        'ip': '192.0.2.99', 'status': 500, 'title': 'Global Task Title',
    })
    app_env.db.wih.insert_one({
        'task_id': tid, 'site': 'https://api.scope.example', 'record_type': 'token', 'content': 'global-leak',
    })
    # Scope A & Scope B distinct docs for same target
    app_env.db.asset_domain.insert_one({'scope_id': sid_a, 'domain': 'api.scope.example', 'ips': ['192.0.2.10']})
    app_env.db.asset_site.insert_many([
        {'scope_id': sid_a, 'site': 'https://api.scope.example', 'hostname': 'api.scope.example',
         'ip': '192.0.2.10', 'status': 200, 'title': 'Scope A Portal', 'finger': [{'name': 'Nginx'}]},
        {'scope_id': sid_b, 'site': 'https://api.scope.example', 'hostname': 'api.scope.example',
         'ip': '192.0.2.20', 'status': 403, 'title': 'Scope B Portal', 'finger': [{'name': 'Apache'}]},
    ])
    app_env.db.asset_ip.insert_one({
        'scope_id': sid_a, 'ip': '192.0.2.10',
        'port_info': [{'port_id': 443, 'service_name': 'https', 'product': 'nginx', 'version': '1.24'}],
    })
    app_env.db.asset_wih.insert_one({
        'scope_id': sid_a, 'site': 'https://api.scope.example', 'record_type': 'api_path', 'content': '/v1/admin',
    })
    app_env.db.asset_fileleak.insert_one({
        'scope_id': sid_a, 'site': 'https://api.scope.example',
        'url': 'https://api.scope.example/.env', 'status_code': 200, 'title': 'env',
    })

    ro_token, _ = create_key(app_env, scopes=['asset:read'])
    client = make_client(app_env, route.ns)
    ro_headers = {'Token': ro_token}

    # 1. Scoped query reads ONLY Scope A asset_* docs (ignores global task & Scope B)
    r_a = client.get(f'/api/mcp/asset_profile?target=api.scope.example&scope_id={sid_a}', headers=ro_headers)
    assert r_a.status_code == 200
    body_a = r_a.get_json()
    assert body_a['web']['title'] == 'Scope A Portal'
    assert body_a['resolved_ips'] == ['192.0.2.10']
    assert any(lk.get('content') == '/v1/admin' for lk in body_a.get('leaks', []))
    assert any(lk.get('url') == 'https://api.scope.example/.env' for lk in body_a.get('leaks', []))
    assert not any(lk.get('content') == 'global-leak' for lk in body_a.get('leaks', []))

    # 2. Scope B is isolated from Scope A cache & data
    r_b = client.get(f'/api/mcp/asset_profile?target=api.scope.example&scope_id={sid_b}', headers=ro_headers)
    assert r_b.status_code == 200
    assert r_b.get_json()['web']['title'] == 'Scope B Portal'

    # 3. Short-term 30s cache returns cached snapshot until cleared
    app_env.monkeypatch.setenv('ARL_MCP_PROFILE_CACHE_TTL', '30')
    app_env.db.asset_site.update_one({'scope_id': sid_a}, {'$set': {'title': 'Updated Title'}})
    cached_a = asset_mod.build_asset_profile('api.scope.example', '', sid_a)
    assert cached_a['web']['title'] == 'Scope A Portal'
    asset_mod.clear_mcp_profile_cache()
    fresh_a = asset_mod.build_asset_profile('api.scope.example', '', sid_a)
    assert fresh_a['web']['title'] == 'Updated Title'

    # 4. Validation: scope_id + task_id mutual exclusion & invalid scope_id rejected (REST + MCP)
    bad_both = client.get(
        f'/api/mcp/asset_profile?target=api.scope.example&task_id={tid}&scope_id={sid_a}',
        headers=ro_headers,
    )
    assert bad_both.status_code == 400
    bad_sid = client.get('/api/mcp/asset_profile?target=api.scope.example&scope_id=not-an-oid', headers=ro_headers)
    assert bad_sid.status_code == 400

    res_mcp, is_err_mcp = asyncio.run(server.handle_tool_call(
        'get_asset_profile',
        {'target': 'api.scope.example', 'scope_id': sid_a},
        {'scopes': ['asset:read'], 'token': ro_token, 'key_id': 'k1', 'key_name': 'k1'},
    ))
    assert not is_err_mcp and res_mcp['web']['title'] == 'Updated Title'

    _, is_err_conflict = asyncio.run(server.handle_tool_call(
        'get_asset_profile',
        {'target': 'api.scope.example', 'task_id': tid, 'scope_id': sid_a},
        {'scopes': ['asset:read'], 'token': ro_token, 'key_id': 'k1', 'key_name': 'k1'},
    ))
    assert is_err_conflict
    server.close_executor()


def test_streamable_http_rejects_idless_requests_and_returns_503_on_tools_list(app_env, mcp):
    """P1-3 & P2-2: 仅 notifications/* 允许缺 id 返回 202；其余请求缺 id/null 返回 400 且不建会话/不执行工具；tools/list 策略异常返回 503。"""
    module, server = mcp
    ro_token, _ = create_key(app_env, scopes=['asset:read'], suffix='n')
    profile_mock = Mock(return_value={'target': 'example.test'})
    app_env.monkeypatch.setattr(module, 'build_asset_profile', profile_mock)

    async def send_http(path, payload, sid=None):
        body = json.dumps(payload).encode()
        sid_hdr = f'Mcp-Session-Id: {sid}\r\n' if sid else ''
        raw_req = (
            f'POST {path} HTTP/1.1\r\nHost: fixture\r\nAuthorization: Bearer {ro_token}\r\n'
            f'{sid_hdr}Content-Type: application/json\r\nContent-Length: {len(body)}\r\n\r\n'
        ).encode() + body
        reader = asyncio.StreamReader()
        reader.feed_data(raw_req)
        reader.feed_eof()
        writer = MemoryWriter()
        await server.handle_client(reader, writer)
        return bytes(writer.output)

    async def scenario():
        # 1. initialize / tools/list / tools/call / ping 缺 id 或 id=null 一律 400
        for bad_payload in (
            {'jsonrpc': '2.0', 'method': 'initialize', 'params': {'protocolVersion': '2025-06-18'}},
            {'jsonrpc': '2.0', 'id': None, 'method': 'initialize', 'params': {'protocolVersion': '2025-06-18'}},
            {'jsonrpc': '2.0', 'method': 'tools/list', 'params': {}},
            {'jsonrpc': '2.0', 'id': None, 'method': 'tools/list', 'params': {}},
            {'jsonrpc': '2.0', 'method': 'tools/call', 'params': {'name': 'get_asset_profile', 'arguments': {'target': 'example.test'}}},
            {'jsonrpc': '2.0', 'id': None, 'method': 'tools/call', 'params': {'name': 'get_asset_profile', 'arguments': {'target': 'example.test'}}},
            {'jsonrpc': '2.0', 'method': 'ping', 'params': {}},
            {'jsonrpc': '2.0', 'id': True, 'method': 'ping', 'params': {}},
            {'jsonrpc': '2.0', 'id': 1, 'method': ''},
            {'jsonrpc': '2.0', 'method': 'notifications/', 'params': {}},
            # 前后空格的 method 必须在 arguments 校验前 strip，防止绕过 400 与触发 429 审计崩溃
            {'jsonrpc': '2.0', 'id': 1, 'method': ' tools/call ', 'params': {'name': 'get_asset_profile', 'arguments': 'not-a-dict'}},
        ):
            resp = await send_http('/mcp', bad_payload)
            assert b'400 Bad Request' in resp, (bad_payload, resp)
        assert len(server.http_sessions) == 0
        profile_mock.assert_not_called()

        # 2. id=0 与 id="" 是合法 JSON-RPC 2.0 请求 ID，应正常放行
        zero_resp = await send_http('/mcp', {'jsonrpc': '2.0', 'id': 0, 'method': 'ping', 'params': {}})
        assert b'200 OK' in zero_resp and json.loads(zero_resp.split(b'\r\n\r\n', 1)[1])['id'] == 0

        # 3. notifications/* 无 id / id: null 返回 202 Accepted
        notif_resp = await send_http('/mcp', {'jsonrpc': '2.0', 'method': 'notifications/initialized', 'params': {}})
        assert b'202 Accepted' in notif_resp
        notif_null = await send_http('/mcp', {'jsonrpc': '2.0', 'id': None, 'method': 'notifications/cancelled', 'params': {}})
        assert b'202 Accepted' in notif_null

        # 4. tools/list 遭遇 MCPRequestError(503) 返回 HTTP 503 而非静默断开 TCP
        broken_cfg = Mock()
        broken_cfg.find_one.side_effect = RuntimeError('mongo unavailable')
        app_env.monkeypatch.setattr(
            app_env.utils, 'conn_db',
            lambda name: broken_cfg if name == 'mcp_config' else app_env.db[name],
        )
        for ep in ('/mcp', '/mcp/scopesentry'):
            resp_503 = await send_http(ep, {'jsonrpc': '2.0', 'id': 7, 'method': 'tools/list', 'params': {}})
            assert b'503 Service Unavailable' in resp_503, (ep, resp_503)

    asyncio.run(scenario())
    server.close_executor()


def test_sse_429_audit_extracts_structured_target_and_graceful_sigterm_flushes_audit(app_env, mcp):
    """P1-4 (SSE target) & P2-1 (start_mcp_prod.sh exec + SIGTERM flush_audit_logs)."""
    import pathlib
    import signal
    import sys

    module, server = mcp
    server._record_audit_log = module.MCPServer._record_audit_log.__get__(server)
    security = sys.modules['app.mcp_security']
    app_env.monkeypatch.setattr(security.time, 'time', lambda: 4800.0)
    app_env.db.mcp_config.insert_one({'_id': 'global', 'rate_limit_per_min': 10})
    token, _ = create_key(app_env, scopes=['asset:read'], suffix='t')
    user = server.authenticate_token(token)
    server.sessions['sse-fix'] = module.MCPSession('sse-fix', user)

    async def post_structured():
        body = json.dumps({
            'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call',
            'params': {'name': 'search_assets', 'arguments': {'asset_type': 'site', 'finger': 'SpringBoot'}},
        }).encode()
        reader = asyncio.StreamReader()
        reader.feed_data((
            f'POST /mcp/message?sessionId=sse-fix HTTP/1.1\r\nHost: fixture\r\n'
            f'Token: {token}\r\nContent-Length: {len(body)}\r\n\r\n'
        ).encode() + body)
        reader.feed_eof()
        writer = MemoryWriter()
        await server.handle_client(reader, writer)
        return bytes(writer.output)

    async def scenario_sse_429():
        for _ in range(10):
            assert b'202 Accepted' in await post_structured()
        await asyncio.gather(*list(server.pending), return_exceptions=True)
        resp_429 = await post_structured()
        assert b'429 Too Many Requests' in resp_429
        await server.flush_audit_logs()

    asyncio.run(scenario_sse_429())
    rate_log = app_env.db.mcp_log.find_one({'status': 'denied', 'error_message': {'$regex': 'rate limit'}})
    assert rate_log is not None and rate_log['target'] == 'SpringBoot'

    # start_mcp_prod.sh 必须使用 exec 使 Python 成为 PID 1
    start_script = (pathlib.Path(__file__).resolve().parents[1] / 'start_mcp_prod.sh').read_text(encoding='utf-8')
    assert 'exec python3 -m app.mcp_server' in start_script

    # SIGTERM 优雅停机：即使存在活跃 SSE 长连接、空闲 TCP 连接与在途 Streamable HTTP RPC，也不得死锁且须落盘审计日志
    srv2 = module.MCPServer(host='127.0.0.1', port=0)
    flushed = []
    http_started = asyncio.Event()

    async def slow_audit():
        await asyncio.sleep(0.05)
        flushed.append('done')

    async def scenario_sigterm():
        loop_ref = asyncio.get_running_loop()

        def slow_profile(target, task_id='', scope_id=''):
            loop_ref.call_soon_threadsafe(http_started.set)
            time.sleep(0.12)
            return {'status': 'ok', 'target': target}

        app_env.monkeypatch.setattr(module, 'build_asset_profile', slow_profile)
        run_task = asyncio.create_task(srv2.start())
        while srv2.server is None:
            await asyncio.sleep(0.01)
        port = srv2.server.sockets[0].getsockname()[1]

        # 1) 活跃 SSE 长连接
        sse_r, sse_w = await asyncio.open_connection('127.0.0.1', port)
        sse_w.write(f'GET /mcp/sse HTTP/1.1\r\nHost: 127.0.0.1\r\nAuthorization: Bearer {token}\r\n\r\n'.encode())
        await sse_w.drain()
        endpoint_chunk = await asyncio.wait_for(sse_r.read(1024), timeout=2.0)
        assert b'event: endpoint' in endpoint_chunk

        # 2) 空闲未发请求的 TCP 连接
        idle_r, idle_w = await asyncio.open_connection('127.0.0.1', port)

        # 3) 在途 Streamable HTTP tools/call（须完成响应并将审计落盘）
        call_body = json.dumps({
            'jsonrpc': '2.0', 'id': 42, 'method': 'tools/call',
            'params': {'name': 'get_asset_profile', 'arguments': {'target': 'inflight.example'}},
        }).encode()
        http_r, http_w = await asyncio.open_connection('127.0.0.1', port)
        http_w.write((
            f'POST /mcp HTTP/1.1\r\nHost: 127.0.0.1\r\nAuthorization: Bearer {token}\r\n'
            f'Content-Type: application/json\r\nContent-Length: {len(call_body)}\r\n\r\n'
        ).encode() + call_body)
        await http_w.drain()
        await asyncio.wait_for(http_started.wait(), timeout=2.0)

        audit_t = asyncio.create_task(slow_audit())
        srv2._audit_tasks.add(audit_t)
        audit_t.add_done_callback(srv2._audit_tasks.discard)

        os.kill(os.getpid(), signal.SIGTERM)
        await asyncio.wait_for(run_task, timeout=3.0)
        http_resp = await asyncio.wait_for(http_r.read(), timeout=2.0)
        assert b'200 OK' in http_resp and b'inflight.example' in http_resp
        for w in (sse_w, idle_w, http_w):
            w.close()

    # 切到下一分钟桶，确保在途 HTTP tools/call 不受前面 429 用例限流
    app_env.monkeypatch.setattr(security.time, 'time', lambda: 4900.0)
    asyncio.run(scenario_sigterm())
    assert flushed == ['done']
    assert app_env.db.mcp_log.find_one({'tool_name': 'get_asset_profile', 'target': 'inflight.example'}) is not None

    # record_mcp_audit 收到非 dict args 时也不应抛异常丢日志
    security.record_mcp_audit(user, 'scopesentry:list_assets', 'x', 'raw-non-dict', {'status': 'denied', 'message': 'rate limit'}, True, 0)
    assert app_env.db.mcp_log.find_one({'tool_name': 'scopesentry:list_assets', 'target': 'x', 'status': 'denied'}) is not None
    server.close_executor()


def test_mcp_asset_boundary_guards_pagination_unicode_and_task_id(app_env, mcp):
    """P2-5: page/skip 上限、exact_total 短路、vuln 无 count 内存防护、Unicode ² 不 500、build_asset_profile 非法 task_id 400。"""
    import sys

    route = load_source(app_env.monkeypatch, 'app.routes.mcp', 'app/routes/mcp.py')
    asset_mod = sys.modules['app.mcp_asset']
    ro_token, _ = create_key(app_env, scopes=['asset:read'], suffix='b')
    client = make_client(app_env, route.ns)
    headers = {'Token': ro_token}

    app_env.db.site.insert_one({'site': 'https://boundary.example', 'title': 'x² portal'})

    # 1. Unicode ² 满足 str.isdigit() 但 int('²') 抛 ValueError；修复后返回 200 而非 500
    uni_res = client.get('/api/mcp/search_assets?query=%C2%B2&asset_type=site', headers=headers)
    assert uni_res.status_code == 200
    assert uni_res.get_json()['total_matched'] == 1

    # 2. build_asset_profile 非法 task_id 返回 400（与 scope_id 一致）
    bad_tid = client.get('/api/mcp/asset_profile?target=boundary.example&task_id=not-a-valid-oid', headers=headers)
    assert bad_tid.status_code == 400
    assert 'task_id' in bad_tid.get_json()['message']
    bad_tid_direct = asset_mod.build_asset_profile('boundary.example', task_id='z' * 24)
    assert bad_tid_direct['code'] == 400 and bad_tid_direct['status'] == 'error'

    # 3. page/skip 上限钳位，防止超过 32 位整数，且 exact_total 已知且 skip >= exact_total 时短路不执行 find()
    find_spy = Mock(side_effect=AssertionError('find() must be skipped when skip >= exact_total'))
    counting_stub = type('StubColl', (), {
        'count_documents': lambda self, q: 5,
        'find': find_spy,
    })()
    app_env.monkeypatch.setattr(
        app_env.utils, 'conn_db',
        lambda name: counting_stub if name == 'site' else app_env.db[name],
    )
    res_hi, err_hi = asset_mod.search_mcp_assets(query='boundary', asset_type='site', limit=1000, max_search_limit=1000, page=10**20)
    assert not err_hi
    assert res_hi['items'] == [] and res_hi['total_matched'] == 5 and res_hi['has_more'] is False
    assert (res_hi['page'] - 1) * res_hi['limit'] <= asset_mod.MCP_MAX_SKIP
    find_spy.assert_not_called()

    # 4. _parse_pagination 同样钳位在 MCP_MAX_PAGE / MCP_MAX_SKIP 内
    bp, bs, perr = asset_mod._parse_pagination(10**20, 50, max_size=50)
    assert perr is None and bp <= asset_mod.MCP_MAX_PAGE and (bp - 1) * bs <= asset_mod.MCP_MAX_SKIP

    # 5. vuln 集合无 count_documents 能力且 skip > MCP_VULN_FALLBACK_MAX_SCAN 时返回错误避免内存暴涨
    no_count_stub = type('NoCountColl', (), {'find': Mock(side_effect=AssertionError('must reject huge uncounted skip'))})()
    app_env.monkeypatch.setattr(
        app_env.utils, 'conn_db',
        lambda name: no_count_stub if name in ('vuln', 'nuclei_result') else app_env.db[name],
    )
    res_vuln, err_vuln = asset_mod.search_mcp_assets(query='cve', asset_type='vuln', limit=100, max_search_limit=1000, page=500)
    assert err_vuln is True and 'Pagination offset' in res_vuln['message']

    # 6. 到达 max_page 钳位上限时 has_more=False（防止调用方死循环翻页），truncated=True 如实标记截断
    class _HugeCursor:
        def sort(self, *a, **kw): return self
        def skip(self, n): return self
        def limit(self, n): return [{'site': 'https://cap.example'}]

    huge_stub = type('HugeColl', (), {
        'count_documents': lambda self, q: 500_000,
        'find': lambda self, q, p=None: _HugeCursor(),
    })()
    app_env.monkeypatch.setattr(
        app_env.utils, 'conn_db',
        lambda name: huge_stub if name == 'site' else app_env.db[name],
    )
    res_cap, err_cap = asset_mod.search_mcp_assets(query='cap', asset_type='site', limit=20, max_search_limit=1000, page=10_000)
    assert not err_cap
    assert res_cap['page'] == asset_mod.MCP_MAX_PAGE
    assert res_cap['has_more'] is False and res_cap['truncated'] is True

    # 7. build_enterprise_profile 保留 2_147_483_647 兼容页码，但 skip >= total 时短路不调 find().skip()
    icp_tid = str(app_env.db.icp_task.insert_one({'name': 'cap-ent', 'status': 'done'}).inserted_id)
    icp_find_spy = Mock(side_effect=AssertionError('icp_asset.find() must be skipped when skip >= total'))
    icp_stub = type('IcpStub', (), {'count_documents': lambda self, q: 0, 'find': icp_find_spy})()
    app_env.monkeypatch.setattr(
        app_env.utils, 'conn_db',
        lambda name: icp_stub if name == 'icp_asset' else app_env.db[name],
    )
    ent_res = asset_mod.build_enterprise_profile('', 'web', 10**50, 100, icp_tid)
    assert ent_res['pagination']['page'] == 2_147_483_647 and ent_res.get('items', []) == []
    icp_find_spy.assert_not_called()
