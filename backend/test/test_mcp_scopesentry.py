import asyncio
import hashlib
import json
from bson import ObjectId

from security_support import app_env as _app_env
from security_support import load_source

app_env = _app_env


def create_key(env, *, scopes=None, suffix='a'):
    token = 'arl_mcp_' + suffix * 32
    key_id = env.db.mcp_key.insert_one({
        'name': f'fixture_{suffix}', 'key_hash': hashlib.sha256(token.encode()).hexdigest(),
        'status': 'active', 'scopes': scopes if scopes is not None else ['asset:read'],
        'expire_at': None,
    }).inserted_id
    return token, key_id


def _make_mcp(app_env):
    module = load_source(app_env.monkeypatch, 'app.mcp_server', 'app/mcp_server.py')
    server = module.MCPServer()
    return module, server


async def _http_call(server, method, path, headers, body=b''):
    raw_headers = ''.join(f'{k}: {v}\r\n' for k, v in headers.items())
    req = f'{method} {path} HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: {len(body)}\r\n{raw_headers}\r\n'.encode() + body
    reader = asyncio.StreamReader()
    reader.feed_data(req)
    reader.feed_eof()

    class _Writer:
        def __init__(self):
            self.buf = bytearray()
            self.closed = False

        def get_extra_info(self, name, default=None):
            return ('127.0.0.1', 54321) if name == 'peername' else default

        def write(self, data):
            self.buf.extend(data)

        async def drain(self):
            pass

        def close(self):
            self.closed = True

        async def wait_closed(self):
            pass

    writer = _Writer()
    await server.handle_client(reader, writer)
    raw = bytes(writer.buf)
    head, _, resp_body = raw.partition(b'\r\n\r\n')
    head_lines = head.decode('utf-8', errors='replace').split('\r\n')
    status = int(head_lines[0].split()[1])
    resp_headers = {}
    for line in head_lines[1:]:
        if ':' in line:
            k, v = line.split(':', 1)
            resp_headers[k.strip().lower()] = v.strip()
    return status, resp_headers, resp_body


def test_scopesentry_compat_endpoint_full_sync_and_isolation(app_env):
    module, server = _make_mcp(app_env)
    ro_token, _ = create_key(app_env, scopes=['asset:read'], suffix='a')
    dispatch_only_token, _ = create_key(app_env, scopes=['task:dispatch'], suffix='b')

    sid = ObjectId('6700000000000000000000a1')
    sid_str = str(sid)
    icp_tid = ObjectId('6700000000000000000000b1')
    scan_tid1 = ObjectId('6700000000000000000000c1')
    scan_tid2 = ObjectId('6700000000000000000000c2')

    app_env.db.asset_scope.insert_one({
        '_id': sid,
        'name': 'Demo Corp',
        'scope_type': 'mixed',
        'group_name': 'CoreGroup',
        'scope_array': ['demo.example', '192.0.2.0/24'],
    })
    app_env.db.asset_domain.insert_many([
        {'scope_id': sid_str, 'domain': 'api.demo.example', 'type': 'A', 'record': ['192.0.2.10'], 'ips': ['192.0.2.10']},
        {'scope_id': sid_str, 'domain': 'portal.demo.example', 'type': 'CNAME', 'record': ['cdn.demo.example'], 'ips': ['192.0.2.11']},
    ])
    app_env.db.asset_site.insert_one({
        'scope_id': sid_str, 'site': 'https://api.demo.example:8443', 'hostname': 'api.demo.example',
        'ip': '192.0.2.10', 'status': 200, 'title': 'Demo API',
        'finger': [{'name': 'Nginx'}, {'name': 'Spring Boot'}], 'favicon': {'hash': 123456},
    })
    app_env.db.asset_service.insert_many([
        {'scope_id': sid_str, 'ip': '192.0.2.10', 'port_id': 80, 'service_name': 'http', 'product': 'nginx'},
        {'scope_id': sid_str, 'ip': '192.0.2.10', 'port_id': 22, 'service_name': 'ssh', 'product': 'OpenSSH', 'version': '8.9'},
    ])
    app_env.db.asset_npoc_service.insert_one({
        'scope_id': sid_str, 'host': '192.0.2.10', 'port': 6379, 'scheme': 'redis',
    })
    app_env.db.icp_task.insert_one({
        '_id': icp_tid, 'name': 'Demo Corp', 'synced_scope_id': sid_str, 'status': 'done',
    })
    app_env.db.icp_asset.insert_many([
        {'task_id': str(icp_tid), 'query_type': 'app', 'name': 'Demo Mobile', 'classes': '工具', 'brief': 'Mobile app'},
        {'task_id': str(icp_tid), 'query_type': 'mapp', 'serviceName': 'Demo Mini', 'serviceFilingNumber': '京ICP备000001号-1X'},
        {'task_id': str(icp_tid), 'query_type': 'invest', 'name': 'Ignored Sub Corp'},
    ])
    # Two tasks with identical names to verify automatic disambiguation
    app_env.db.task.insert_many([
        {'_id': scan_tid1, 'name': 'Dup Scan', 'target': 'a.example', 'status': 'done', 'start_time': '2026-01-01 00:00:00', 'end_time': '2026-01-01 00:10:00'},
        {'_id': scan_tid2, 'name': 'Dup Scan', 'target': 'b.example', 'status': 'running', 'start_time': '2026-01-02 00:00:00', 'end_time': ''},
    ])
    app_env.db.domain.insert_one({'task_id': str(scan_tid1), 'domain': 't1.example', 'type': 'A', 'record': ['192.0.2.50'], 'ips': ['192.0.2.50']})

    async def scenario():
        headers = {'X-API-Key': ro_token, 'Content-Type': 'application/json'}
        # 1. Initialize on /mcp/scopesentry
        st, hdrs, raw = await _http_call(server, 'POST', '/mcp/scopesentry', headers, json.dumps({
            'jsonrpc': '2.0', 'id': 1, 'method': 'initialize',
            'params': {'protocolVersion': '2025-06-18', 'capabilities': {}},
        }).encode())
        assert st == 200
        ss_sid = hdrs['mcp-session-id']

        # 2. Session flavor isolation: ScopeSentry session MUST NOT work on /mcp
        st_iso, _, _ = await _http_call(server, 'POST', '/mcp', {**headers, 'Mcp-Session-Id': ss_sid}, json.dumps({
            'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list', 'params': {},
        }).encode())
        assert st_iso == 404

        # 3. tools/list returns exact 4 ScopeSentry compat tools (standard /mcp stays 9 read tools)
        st_tl, _, raw_tl = await _http_call(server, 'POST', '/mcp/scopesentry', {**headers, 'Mcp-Session-Id': ss_sid}, json.dumps({
            'jsonrpc': '2.0', 'id': 3, 'method': 'tools/list', 'params': {},
        }).encode())
        assert st_tl == 200
        tools = [t['name'] for t in json.loads(raw_tl)['result']['tools']]
        assert set(tools) == {'list_projects_data', 'get_project', 'list_tasks', 'list_assets'}

        # 4. list_projects_data & get_project
        _, _, raw_p = await _http_call(server, 'POST', '/mcp/scopesentry', {**headers, 'Mcp-Session-Id': ss_sid}, json.dumps({
            'jsonrpc': '2.0', 'id': 4, 'method': 'tools/call',
            'params': {'name': 'list_projects_data', 'arguments': {'pageIndex': 1, 'pageSize': 50}},
        }).encode())
        proj_body = json.loads(json.loads(raw_p)['result']['content'][0]['text'])
        assert len(proj_body['result']['All']) == 1
        assert proj_body['result']['All'][0]['id'] == sid_str
        assert proj_body['result']['All'][0]['AssetCount'] == 5  # 1 site + 2 domains + 2 services

        _, _, raw_gp = await _http_call(server, 'POST', '/mcp/scopesentry', {**headers, 'Mcp-Session-Id': ss_sid}, json.dumps({
            'jsonrpc': '2.0', 'id': 5, 'method': 'tools/call',
            'params': {'name': 'get_project', 'arguments': {'id': sid_str}},
        }).encode())
        gp_body = json.loads(json.loads(raw_gp)['result']['content'][0]['text'])
        assert gp_body['name'] == 'Demo Corp'
        assert 'demo.example' in gp_body['target'] and '192.0.2.0/24' in gp_body['target']

        # 5. list_assets across subdomain, asset (site + non-HTTP service + npoc_service, skipping bare http service), and app
        for rpc_id, atype in ((6, 'subdomain'), (7, 'asset'), (8, 'app')):
            _, _, raw_a = await _http_call(server, 'POST', '/mcp/scopesentry', {**headers, 'Mcp-Session-Id': ss_sid}, json.dumps({
                'jsonrpc': '2.0', 'id': rpc_id, 'method': 'tools/call',
                'params': {'name': 'list_assets', 'arguments': {'asset_type': atype, 'pageIndex': 1, 'pageSize': 100, 'filter': {'project': [sid_str]}}},
            }).encode())
            res = json.loads(raw_a)['result']
            assert not res['isError'], res
            items = json.loads(res['content'][0]['text'])['list']
            if atype == 'subdomain':
                assert len(items) == 2 and {i['host'] for i in items} == {'api.demo.example', 'portal.demo.example'}
            elif atype == 'asset':
                # Expect 1 HTTP site + 1 ssh service + 1 redis npoc_service (bare http service skipped!)
                assert len(items) == 3, items
                http_items = [i for i in items if i['url']]
                other_items = [i for i in items if not i['url']]
                assert len(http_items) == 1 and http_items[0]['status'] == 200 and http_items[0]['icon'] == '123456'
                assert http_items[0]['products'] == ['Nginx', 'Spring Boot']
                assert len(other_items) == 2
                assert {o['port'] for o in other_items} == {'22', '6379'}
            elif atype == 'app':
                assert len(items) == 2 and {i['name'] for i in items} == {'Demo Mobile', 'Demo Mini'}

        # 6. list_tasks duplicate name disambiguation + task-scoped asset sync
        _, _, raw_t = await _http_call(server, 'POST', '/mcp/scopesentry', {**headers, 'Mcp-Session-Id': ss_sid}, json.dumps({
            'jsonrpc': '2.0', 'id': 9, 'method': 'tools/call',
            'params': {'name': 'list_tasks', 'arguments': {'pageIndex': 1, 'pageSize': 10}},
        }).encode())
        t_list = json.loads(json.loads(raw_t)['result']['content'][0]['text'])['list']
        assert len(t_list) == 2 and all('[' in t['name'] for t in t_list)
        t1_name = next(t['name'] for t in t_list if t['id'] == str(scan_tid1))
        _, _, raw_ta = await _http_call(server, 'POST', '/mcp/scopesentry', {**headers, 'Mcp-Session-Id': ss_sid}, json.dumps({
            'jsonrpc': '2.0', 'id': 10, 'method': 'tools/call',
            'params': {'name': 'list_assets', 'arguments': {'asset_type': 'subdomain', 'pageIndex': 1, 'pageSize': 10, 'filter': {'task': [t1_name]}}},
        }).encode())
        ta_items = json.loads(json.loads(raw_ta)['result']['content'][0]['text'])['list']
        assert len(ta_items) == 1 and ta_items[0]['host'] == 't1.example'

        # 7. Permission enforcement: dispatch-only key without asset:read gets denied & 0 tools
        no_read_hdrs = {'X-API-Key': dispatch_only_token, 'Content-Type': 'application/json'}
        _, _, raw_nr = await _http_call(server, 'POST', '/mcp/scopesentry', no_read_hdrs, json.dumps({
            'jsonrpc': '2.0', 'id': 11, 'method': 'tools/call',
            'params': {'name': 'list_projects_data', 'arguments': {}},
        }).encode())
        assert json.loads(raw_nr)['result']['isError'] is True

        # 8. DELETE closes session
        st_del, _, _ = await _http_call(server, 'DELETE', '/mcp/scopesentry', {**headers, 'Mcp-Session-Id': ss_sid})
        assert st_del == 204
        await server.flush_audit_logs()

    asyncio.run(scenario())
    server.close_executor()

    # 9. Audit logs recorded with scopesentry:* prefix
    logged_tools = {doc['tool_name'] for doc in app_env.db.mcp_log.find({})}
    assert 'scopesentry:list_projects_data' in logged_tools
    assert 'scopesentry:list_assets' in logged_tools
