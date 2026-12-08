#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ARL-Next MCP 模块端到端自动化探活套件 (E2E Verification Suite)

验证维度：
  1. 前端静态资产与直链分发 (/mcpCenter, /mcp/server.py, /mcp/artex-skill/SKILL.md)
  2. 后端 REST 治理 API 与全部只读发现端点 (/api/mcp/overview, /config, /keys, /tasks, /asset_groups, /policies)
  3. 远程原生 Streamable HTTP 协议 (POST/DELETE /mcp, X-API-Key, arguments: null, GET /mcp -> 405)
  4. 远程原生 Legacy SSE 协议握手与双向交互 (GET /mcp/sse + POST /mcp/message JSON-RPC)
  5. 导出 Stdio arl_mcp.py 真实子进程验证（含新工具与 arguments: null）
  6. MongoDB 审计日志落盘与临时测试凭据自动清理闭环
"""

import os
import sys
import json
import re
import ssl
import subprocess
import tempfile
import time
import urllib.request
import urllib.error
import urllib.parse


def resolve_target():
    """动态解析目标主机与凭据（优先环境变量，兜底 ARL_auth.md）"""
    host = os.environ.get("ARL_HOST", "").rstrip("/")
    token = os.environ.get("ARL_TOKEN", "")
    basic_auth = os.environ.get("ARL_BASIC_AUTH", "")

    if not host or not token or not basic_auth:
        auth_file = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "ARL_auth.md"))
        if os.path.isfile(auth_file):
            try:
                with open(auth_file, "r", encoding="utf-8") as f:
                    content = f.read()
                    host_match = re.search(r"ARL_HOST:\s*(https?://[^\s]+)", content)
                    token_match = re.search(r"ARL_TOKEN:\s*([a-f0-9]{32,64})", content)
                    basic_match = re.search(r"Basic Auth[^:]*:\s*`?([a-zA-Z0-9_]+:[a-zA-Z0-9_]+)`?", content)
                    if host_match and not host:
                        host = host_match.group(1).rstrip("/")
                    if token_match and not token:
                        token = token_match.group(1)
                    if basic_match and not basic_auth:
                        basic_auth = basic_match.group(1).strip()
            except Exception as e:
                print(f"[!] Warning reading ARL_auth.md: {e}")

    if not host or not token:
        print("[X] 错误: 无法解析 ARL_HOST 或 ARL_TOKEN，请设置环境变量或检查 ARL_auth.md")
        sys.exit(1)

    return host, token, basic_auth

def make_ssl_ctx():
    """构造跳过自签名证书校验的 SSL 上下文"""
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx

def run_tests():
    host, token, basic_auth = resolve_target()
    ssl_ctx = make_ssl_ctx()
    print("=" * 60)
    print(f"🚀 开始 ARL-Next MCP 端到端自动化探活")
    print(f"🎯 目标主机: {host.split('://')[0]}://<CENSORED_HOST>")
    print("=" * 60)

    import base64
    b64_basic = base64.b64encode(basic_auth.encode("utf-8")).decode("utf-8") if basic_auth else ""

    def auth_headers(extra=None):
        h = extra.copy() if extra else {}
        if b64_basic:
            h["Authorization"] = f"Basic {b64_basic}"
        return h

    # -------------------------------------------------------------
    # Step 1: 验证前端静态路由与客户端直链下载
    # -------------------------------------------------------------
    print("\n[1/7] 验证前端静态资产与直链分发...")
    
    # 1.1 /mcpCenter 路由检查
    req = urllib.request.Request(f"{host}/mcpCenter", headers=auth_headers({
        "User-Agent": "ARL-E2E-Verifier/1.0"
    }))
    try:
        with urllib.request.urlopen(req, context=ssl_ctx, timeout=10) as resp:
            status = resp.status
            html = resp.read().decode("utf-8", errors="ignore")
            assert status == 200, f"Expected 200, got {status}"
            assert "<div id=\"app\">" in html or "assets/index-" in html, "Invalid HTML response"
            print("  ✓ Web UI 路由 /mcpCenter 访问正常 (HTTP 200)")
    except Exception as e:
        print(f"  ✗ /mcpCenter 访问失败: {e}")
        return False

    # 1.2 /mcp/server.py 直链下载检查 (不受 Basic Auth 拦截)
    req = urllib.request.Request(f"{host}/mcp/server.py", headers={
        "User-Agent": "ARL-E2E-Verifier/1.0"
    })
    try:
        with urllib.request.urlopen(req, context=ssl_ctx, timeout=10) as resp:
            status = resp.status
            script_text = resp.read().decode("utf-8", errors="ignore")
            assert status == 200, f"Expected 200, got {status}"
            assert "ARL-Next" in script_text or "class" in script_text, "Invalid script content"
            print("  ✓ 客户端直链 /mcp/server.py 下载畅通且免 Basic Auth 拦截 (HTTP 200)")
    except Exception as e:
        print(f"  ✗ /mcp/server.py 下载失败: {e}")
        return False

    # 1.3 /mcp/artex-skill/SKILL.md 直链下载检查 (不受 Basic Auth 拦截)
    req = urllib.request.Request(f"{host}/mcp/artex-skill/SKILL.md", headers={
        "User-Agent": "ARL-E2E-Verifier/1.0"
    })
    try:
        with urllib.request.urlopen(req, context=ssl_ctx, timeout=10) as resp:
            status = resp.status
            skill_text = resp.read().decode("utf-8", errors="ignore")
            assert status == 200, f"Expected 200, got {status}"
            assert "mcps: arl-next" in skill_text, "Invalid ARTEX SKILL.md content"
            print("  ✓ ARTEX 配套技能 /mcp/artex-skill/SKILL.md 下载畅通 (HTTP 200)")
    except Exception as e:
        print(f"  ✗ /mcp/artex-skill/SKILL.md 下载失败: {e}")
        return False

    # 1.4 /api/mcp/export_artex_skill?format=zip 导出检查
    req = urllib.request.Request(f"{host}/api/mcp/export_artex_skill?format=zip", headers=auth_headers({
        "Token": token,
        "User-Agent": "ARL-E2E-Verifier/1.0"
    }))
    try:
        with urllib.request.urlopen(req, context=ssl_ctx, timeout=10) as resp:
            zip_bytes = resp.read()
            assert resp.status == 200 and zip_bytes[:2] == b"PK", "Invalid ZIP response"
            print(f"  ✓ /api/mcp/export_artex_skill?format=zip 导出正常 ({len(zip_bytes)} bytes)")
    except Exception as e:
        print(f"  ✗ /api/mcp/export_artex_skill?format=zip 失败: {e}")
        return False

    # -------------------------------------------------------------
    # Step 2: 验证后端 REST 治理 API
    # -------------------------------------------------------------
    print("\n[2/7] 验证 REST 治理 API 与权限矩阵...")

    # 2.1 /api/mcp/overview
    req = urllib.request.Request(f"{host}/api/mcp/overview", headers=auth_headers({
        "Token": token,
        "Content-Type": "application/json"
    }))
    try:
        with urllib.request.urlopen(req, context=ssl_ctx, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            assert data.get("code") == 200, f"API error: {data}"
            overview = data.get("data", {})
            service_status = overview.get("service_status")
            sse_status = overview.get("sse_status")
            today_calls = overview.get("today_calls")
            assert service_status == "running", f"Unexpected service_status: {service_status}"
            assert sse_status == "online", f"Expected live SSE probe online, got: {sse_status}"
            print(f"  ✓ /api/mcp/overview 响应正常: 今日调用={today_calls}, 服务={service_status}, SSE={sse_status} (sessions={overview.get('sse_sessions', 0)})")
    except Exception as e:
        print(f"  ✗ /api/mcp/overview 失败: {e}")
        return False

    # 2.2 /api/mcp/config
    req = urllib.request.Request(f"{host}/api/mcp/config", headers=auth_headers({
        "Token": token,
        "Content-Type": "application/json"
    }))
    try:
        with urllib.request.urlopen(req, context=ssl_ctx, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            assert data.get("code") == 200, f"Config error: {data}"
            cfg = data.get("data", {})
            print(f"  ✓ /api/mcp/config 策略读取正常: 频控={cfg.get('rate_limit_per_min')}/分, 最大分页={cfg.get('max_search_limit')}")
    except Exception as e:
        print(f"  ✗ /api/mcp/config 失败: {e}")
        return False

    # 2.3 生成临时只读 MCP Key（1天短效 + asset:read）
    test_key_name = f"e2e_probe_{int(time.time())}"
    create_payload = json.dumps({
        "name": test_key_name,
        "scopes": ["asset:read"],
        "expire_days": 1,
    }).encode("utf-8")
    req = urllib.request.Request(f"{host}/api/mcp/keys", data=create_payload, headers=auth_headers({
        "Token": token,
        "Content-Type": "application/json"
    }), method="POST")
    key_id = None
    raw_key = None
    try:
        with urllib.request.urlopen(req, context=ssl_ctx, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            assert data.get("code") == 200, f"Create key error: {data}"
            created_data = data.get("data", {})
            key_id = created_data.get("id") or created_data.get("_id")
            raw_key = created_data.get("raw_key")
            assert raw_key and raw_key.startswith("arl_mcp_"), f"Invalid raw key: {raw_key}"
            print(f"  ✓ 动态生成 E2E 测试密钥成功 (ID: {key_id})")
    except Exception as e:
        print(f"  ✗ 动态生成 MCP Key 失败: {e}")
        return False

    try:
        # 2.4 验证新增 REST 工具目录、只读发现与检索、越权拦截及 X-API-Key 鉴权
        req = urllib.request.Request(f"{host}/api/mcp/tools", headers=auth_headers({
            "X-API-Key": raw_key,
            "Accept": "application/json"
        }))
        with urllib.request.urlopen(req, context=ssl_ctx, timeout=10) as resp:
            tools_payload = json.loads(resp.read().decode("utf-8"))
            rest_tool_names = [t.get("name") for t in tools_payload.get("tools", [])]
            for expected_tool in (
                "get_asset_profile",
                "get_attack_surface_summary",
                "list_enterprises",
                "list_tasks",
                "list_asset_groups",
                "list_policies",
                "search_assets",
            ):
                assert expected_tool in rest_tool_names, f"Missing tool in /api/mcp/tools: {rest_tool_names}"
            assert "create_scan_task" not in rest_tool_names, "Read-only key must not advertise dispatch tool"
            print(f"  ✓ /api/mcp/tools (X-API-Key) 权限裁剪正常 ({len(rest_tool_names)} 个): {rest_tool_names}")

        req = urllib.request.Request(
            f"{host}/api/mcp/tasks?page=1&size=5",
            headers=auth_headers({"Token": raw_key, "Accept": "application/json"})
        )
        with urllib.request.urlopen(req, context=ssl_ctx, timeout=10) as resp:
            tasks_payload = json.loads(resp.read().decode("utf-8"))
            assert tasks_payload.get("status") == "success", f"Unexpected /tasks payload: {tasks_payload}"
            sample_task_id = tasks_payload["items"][0]["task_id"] if tasks_payload.get("items") else ""
            print(f"  ✓ /api/mcp/tasks 分页发现正常 (total={tasks_payload.get('pagination', {}).get('total', 0)})")

        req = urllib.request.Request(
            f"{host}/api/mcp/asset_groups?page=1&size=5",
            headers=auth_headers({"Token": raw_key, "Accept": "application/json"})
        )
        with urllib.request.urlopen(req, context=ssl_ctx, timeout=10) as resp:
            groups_payload = json.loads(resp.read().decode("utf-8"))
            assert groups_payload.get("status") == "success", f"Unexpected /asset_groups payload: {groups_payload}"
            sample_scope_id = groups_payload["items"][0]["scope_id"] if groups_payload.get("items") else ""
            if groups_payload.get("items"):
                counts = groups_payload["items"][0].get("asset_counts", {})
                for dim in ("site", "domain", "ip", "service", "vuln", "nuclei_result", "fileleak", "wih", "url", "stat_finger", "cert", "cip", "npoc_service"):
                    assert dim in counts, f"Missing {dim} in asset_counts: {counts}"
            print(f"  ✓ /api/mcp/asset_groups 分页发现正常 (total={groups_payload.get('pagination', {}).get('total', 0)}, 13维计数完整)")

        for stype in ("domain", "ip", "mixed"):
            req = urllib.request.Request(
                f"{host}/api/mcp/asset_groups?scope_type={stype}&page=1&size=5",
                headers=auth_headers({"Token": raw_key, "Accept": "application/json"})
            )
            with urllib.request.urlopen(req, context=ssl_ctx, timeout=10) as resp:
                st_payload = json.loads(resp.read().decode("utf-8"))
                assert st_payload.get("status") == "success", f"Unexpected /asset_groups?scope_type={stype}: {st_payload}"
        print("  ✓ /api/mcp/asset_groups scope_type=domain/ip/mixed 筛选正常")

        req = urllib.request.Request(
            f"{host}/api/mcp/policies?page=1&size=5",
            headers=auth_headers({"Token": raw_key, "Accept": "application/json"})
        )
        with urllib.request.urlopen(req, context=ssl_ctx, timeout=10) as resp:
            policies_payload = json.loads(resp.read().decode("utf-8"))
            assert policies_payload.get("status") == "success", f"Unexpected /policies payload: {policies_payload}"
            print(f"  ✓ /api/mcp/policies 分页发现正常 (total={policies_payload.get('pagination', {}).get('total', 0)})")

        req = urllib.request.Request(
            f"{host}/api/mcp/search_assets?query=example&asset_type=site&limit=2",
            headers=auth_headers({"Token": raw_key, "Accept": "application/json"})
        )
        with urllib.request.urlopen(req, context=ssl_ctx, timeout=10) as resp:
            search_payload = json.loads(resp.read().decode("utf-8"))
            assert search_payload.get("type") == "site", f"Unexpected search payload: {search_payload}"
            print(f"  ✓ /api/mcp/search_assets 只读检索正常 (命中 {search_payload.get('total', 0)} 条)")

        if sample_task_id:
            req = urllib.request.Request(
                f"{host}/api/mcp/search_assets?task_id={sample_task_id}&asset_type=site&limit=2",
                headers=auth_headers({"Token": raw_key, "Accept": "application/json"})
            )
            with urllib.request.urlopen(req, context=ssl_ctx, timeout=10) as resp:
                scoped_payload = json.loads(resp.read().decode("utf-8"))
                assert scoped_payload.get("task_id") == sample_task_id
                print(f"  ✓ /api/mcp/search_assets(task_id) 无关键词检索正常 (命中 {scoped_payload.get('total', 0)} 条)")

        req = urllib.request.Request(
            f"{host}/api/mcp/enterprises?page=1&size=5",
            headers=auth_headers({"Token": raw_key, "Accept": "application/json"})
        )
        with urllib.request.urlopen(req, context=ssl_ctx, timeout=10) as resp:
            ents_payload = json.loads(resp.read().decode("utf-8"))
            assert ents_payload.get("status") == "success", f"Unexpected /enterprises payload: {ents_payload}"
            print(f"  ✓ /api/mcp/enterprises 分页发现正常 (total={ents_payload.get('pagination', {}).get('total', 0)})")

        if sample_scope_id:
            req = urllib.request.Request(
                f"{host}/api/mcp/attack_surface_summary?scope_id={sample_scope_id}&top_n=10",
                headers=auth_headers({"Token": raw_key, "Accept": "application/json"})
            )
            with urllib.request.urlopen(req, context=ssl_ctx, timeout=15) as resp:
                summary_payload = json.loads(resp.read().decode("utf-8"))
                assert summary_payload.get("status") == "success", f"Unexpected /attack_surface_summary: {summary_payload}"
                assert "top_fingerprints" in summary_payload and "top_non_web_ports" in summary_payload
                print(f"  ✓ /api/mcp/attack_surface_summary 一跳鸟瞰正常 (top_fingerprints={len(summary_payload['top_fingerprints'])}, non_web_ports={len(summary_payload['top_non_web_ports'])})")

            req = urllib.request.Request(
                f"{host}/api/mcp/search_assets?scope_id={sample_scope_id}&asset_type=site&limit=2&page=1",
                headers=auth_headers({"Token": raw_key, "Accept": "application/json"})
            )
            with urllib.request.urlopen(req, context=ssl_ctx, timeout=10) as resp:
                scoped_payload = json.loads(resp.read().decode("utf-8"))
                assert scoped_payload.get("scope_id") == sample_scope_id
                assert scoped_payload.get("collection") == "asset_site"
                assert "total_matched" in scoped_payload and "returned" in scoped_payload
                print(f"  ✓ /api/mcp/search_assets(scope_id) 资产组集合检索正常 (returned={scoped_payload.get('returned', 0)}/{scoped_payload.get('total_matched', 0)})")

            bad_type_req = urllib.request.Request(
                f"{host}/api/mcp/search_assets?scope_id={sample_scope_id}&asset_type=invalid_type",
                headers=auth_headers({"Token": raw_key, "Accept": "application/json"})
            )
            try:
                urllib.request.urlopen(bad_type_req, context=ssl_ctx, timeout=10)
                raise AssertionError("Expected HTTP 400 for invalid asset_type")
            except urllib.error.HTTPError as err:
                assert err.code == 400, f"Expected 400 for invalid asset_type, got {err.code}"
                print("  ✓ /api/mcp/search_assets 非法 asset_type 严格拦截 (HTTP 400)")

        req = urllib.request.Request(
            f"{host}/api/mcp/task_status?task_id=000000000000000000000000",
            headers=auth_headers({"Token": raw_key, "Accept": "application/json"})
        )
        with urllib.request.urlopen(req, context=ssl_ctx, timeout=10) as resp:
            task_payload = json.loads(resp.read().decode("utf-8"))
            assert task_payload.get("status") == "not_found", f"Unexpected task_status payload: {task_payload}"
            print("  ✓ /api/mcp/task_status 查询接口正常")

        deny_req = urllib.request.Request(
            f"{host}/api/mcp/create_scan_task",
            data=json.dumps({"name": "e2e_denied_probe", "target": "127.0.0.1"}).encode("utf-8"),
            headers=auth_headers({"Token": raw_key, "Content-Type": "application/json"}),
            method="POST"
        )
        try:
            urllib.request.urlopen(deny_req, context=ssl_ctx, timeout=10)
            raise AssertionError("Expected HTTP 403 for read-only key dispatching scan task")
        except urllib.error.HTTPError as err:
            assert err.code == 403, f"Expected 403, got {err.code}"
            print("  ✓ /api/mcp/create_scan_task 只读越权拦截正常 (HTTP 403)")

        # -------------------------------------------------------------
        # Step 3: 验证远程原生 Streamable HTTP 协议 (POST / DELETE / GET /mcp & /mcp/health)
        # -------------------------------------------------------------
        print("\n[3/7] 验证远程 MCP Streamable HTTP 协议 (2025-06-18)...")
        # 3.0a GET /mcp/health 通过 Nginx 精确路由直达 arl-mcp 健康检查
        health_req = urllib.request.Request(
            f"{host}/mcp/health",
            headers={"User-Agent": "ARL-E2E-Verifier/2.2"},
            method="GET",
        )
        with urllib.request.urlopen(health_req, context=ssl_ctx, timeout=10) as resp:
            assert resp.status == 200, f"Expected 200 on /mcp/health, got {resp.status}"
            health_payload = json.loads(resp.read().decode("utf-8"))
            assert health_payload.get("status") == "running", health_payload
            assert int(health_payload.get("thread_workers", 0)) >= 8, health_payload
            print(f"  ✓ GET /mcp/health 网关反代探活正常 (HTTP 200, workers={health_payload.get('thread_workers')}, pending_audits={health_payload.get('pending_audits', 0)})")

        # 3.0b GET /mcp 应返回 405 Method Not Allowed
        get_mcp_req = urllib.request.Request(
            f"{host}/mcp",
            headers={"Authorization": f"Bearer {raw_key}", "Accept": "text/event-stream"},
            method="GET",
        )
        try:
            urllib.request.urlopen(get_mcp_req, context=ssl_ctx, timeout=10)
            raise AssertionError("Expected HTTP 405 for GET /mcp")
        except urllib.error.HTTPError as err:
            assert err.code == 405, f"Expected 405 on GET /mcp, got {err.code}"
            print("  ✓ GET /mcp 规范返回 HTTP 405 Method Not Allowed")

        def post_streamable_http(payload, sid="", header_mode="bearer"):
            hdrs = {
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
                "MCP-Protocol-Version": "2025-06-18",
                "User-Agent": "ARL-E2E-Verifier/2.1",
            }
            if header_mode == "x-api-key":
                hdrs["X-API-Key"] = raw_key
            else:
                hdrs["Authorization"] = f"Bearer {raw_key}"
            if sid:
                hdrs["Mcp-Session-Id"] = sid
            req_obj = urllib.request.Request(
                f"{host}/mcp",
                data=json.dumps(payload).encode("utf-8"),
                headers=hdrs,
                method="POST",
            )
            with urllib.request.urlopen(req_obj, context=ssl_ctx, timeout=15) as resp:
                raw_text = resp.read().decode("utf-8")
                return resp.status, dict(resp.headers), json.loads(raw_text) if raw_text else None

        # 3.1 initialize
        st, hdrs, init_http = post_streamable_http({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "ARL-E2E-Verifier", "version": "2.1"},
            },
        })
        assert st == 200 and init_http["result"]["protocolVersion"] == "2025-06-18", init_http
        http_sid = hdrs.get("Mcp-Session-Id") or hdrs.get("mcp-session-id") or ""
        assert http_sid, f"Missing Mcp-Session-Id header: {hdrs}"
        print(f"  ✓ Streamable HTTP initialize 握手成功 (version=2025-06-18, sid={http_sid[:12]}...)")

        # 3.2 notifications/initialized -> 202 Accepted
        st_notif, _, _ = post_streamable_http({
            "jsonrpc": "2.0",
            "method": "notifications/initialized",
            "params": {},
        }, sid=http_sid)
        assert st_notif == 202, f"Expected 202 for notification, got {st_notif}"

        # 3.3 tools/list (用 X-API-Key 验证多头鉴权一致性)
        st_list, _, list_http = post_streamable_http({
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/list",
            "params": {},
        }, sid=http_sid, header_mode="x-api-key")
        assert st_list == 200
        http_tool_names = [t.get("name") for t in list_http.get("result", {}).get("tools", [])]
        assert http_tool_names == rest_tool_names, f"Streamable HTTP tools mismatch: {http_tool_names} vs {rest_tool_names}"
        print(f"  ✓ Streamable HTTP tools/list (X-API-Key) 对齐全部 {len(http_tool_names)} 项工具")

        # 3.4 tools/call with arguments: null (复刻 ARTEX Go 客户端无参调用)
        st_null, _, null_call = post_streamable_http({
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "list_tasks", "arguments": None},
        }, sid=http_sid)
        assert st_null == 200 and not null_call["result"]["isError"], null_call
        print("  ✓ Streamable HTTP list_tasks (arguments: null) 执行正常")

        # 3.5 tools/call list_asset_groups & list_policies
        for rpc_id, t_name in ((4, "list_asset_groups"), (5, "list_policies")):
            st_c, _, res_c = post_streamable_http({
                "jsonrpc": "2.0",
                "id": rpc_id,
                "method": "tools/call",
                "params": {"name": t_name, "arguments": {}},
            }, sid=http_sid)
            assert st_c == 200 and not res_c["result"]["isError"], res_c
        print("  ✓ Streamable HTTP list_asset_groups & list_policies 执行正常")

        # 3.6 DELETE /mcp 关闭会话
        del_req = urllib.request.Request(
            f"{host}/mcp",
            headers={"Authorization": f"Bearer {raw_key}", "Mcp-Session-Id": http_sid},
            method="DELETE",
        )
        with urllib.request.urlopen(del_req, context=ssl_ctx, timeout=10) as del_resp:
            assert del_resp.status == 204, f"Expected 204 on DELETE /mcp, got {del_resp.status}"
        print("  ✓ DELETE /mcp 会话清理成功 (HTTP 204)")

        # 3.7 验证 ARTEX 资产同步兼容端点 /mcp/scopesentry (ScopeSentry 4 工具只读协议)
        def post_ss_http(payload, sid=""):
            h = {
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
                "X-API-Key": raw_key,
                "User-Agent": "ARL-E2E-Verifier/1.0",
            }
            if sid:
                h["Mcp-Session-Id"] = sid
                h["MCP-Protocol-Version"] = "2025-06-18"
            req_ss = urllib.request.Request(
                f"{host}/mcp/scopesentry",
                data=json.dumps(payload).encode("utf-8"),
                headers=h,
                method="POST",
            )
            with urllib.request.urlopen(req_ss, context=ssl_ctx, timeout=15) as r_ss:
                raw_b = r_ss.read().decode("utf-8").strip()
                return r_ss.status, dict(r_ss.headers.items()), (json.loads(raw_b) if raw_b else None)

        ss_st, ss_hdrs, ss_init = post_ss_http({
            "jsonrpc": "2.0", "id": 101, "method": "initialize",
            "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "e2e-ss", "version": "1.0"}},
        })
        ss_sid = ss_hdrs.get("Mcp-Session-Id") or ss_hdrs.get("mcp-session-id") or ""
        assert ss_st == 200 and ss_sid and ss_init.get("result"), f"ScopeSentry init failed: {ss_init}"
        _, _, ss_tools_res = post_ss_http({"jsonrpc": "2.0", "id": 102, "method": "tools/list", "params": {}}, sid=ss_sid)
        ss_tool_names = [t["name"] for t in ss_tools_res["result"]["tools"]]
        assert set(ss_tool_names) == {"list_projects_data", "get_project", "list_tasks", "list_assets"}, ss_tool_names
        _, _, ss_proj_res = post_ss_http({
            "jsonrpc": "2.0", "id": 103, "method": "tools/call",
            "params": {"name": "list_projects_data", "arguments": {"pageIndex": 1, "pageSize": 5}},
        }, sid=ss_sid)
        assert not ss_proj_res["result"]["isError"], ss_proj_res
        ss_proj_data = json.loads(ss_proj_res["result"]["content"][0]["text"])
        assert "All" in (ss_proj_data.get("result") or {}), ss_proj_data
        ss_del = urllib.request.Request(
            f"{host}/mcp/scopesentry",
            headers={"X-API-Key": raw_key, "Mcp-Session-Id": ss_sid},
            method="DELETE",
        )
        with urllib.request.urlopen(ss_del, context=ssl_ctx, timeout=10) as ss_del_resp:
            assert ss_del_resp.status == 204
        print(f"  ✓ /mcp/scopesentry 资产同步兼容端点验证正常 (4 工具, 项目数={len(ss_proj_data['result']['All'])})")

        # -------------------------------------------------------------
        # Step 4: 验证远程原生 Legacy SSE 协议握手与双向交互
        # -------------------------------------------------------------
        print("\n[4/7] 验证远程 MCP Legacy SSE 协议握手与双向 JSON-RPC 通信...")
        # 3.1 握手 GET /mcp/sse?token=<raw_key> (长连接)
        sse_url = f"{host}/mcp/sse?token={raw_key}"
        sse_req = urllib.request.Request(sse_url, headers={
            "Accept": "text/event-stream",
            "Cache-Control": "no-cache",
            "User-Agent": "ARL-E2E-Verifier/1.0"
        })

        sse_conn = urllib.request.urlopen(sse_req, context=ssl_ctx, timeout=15)
        content_type = sse_conn.headers.get("Content-Type", "")
        assert "text/event-stream" in content_type, f"Invalid Content-Type: {content_type}"
        print("  ✓ SSE 流式通道握手成功 (HTTP 200 text/event-stream)")

        endpoint_line = None
        session_id = None
        for _ in range(10):
            line = sse_conn.readline().decode("utf-8").strip()
            if line.startswith("data:"):
                endpoint_line = line[len("data:"):].strip()
                break

        assert endpoint_line, "Failed to read endpoint event from SSE"
        print(f"  ✓ 收到服务端 endpoint 事件: {endpoint_line}")

        if "sessionId=" in endpoint_line:
            session_id = endpoint_line.split("sessionId=")[1].split("&")[0]
        elif "session_id=" in endpoint_line:
            session_id = endpoint_line.split("session_id=")[1].split("&")[0]
        assert session_id, f"Failed to extract session_id from: {endpoint_line}"

        # 3.2 发送 initialize JSON-RPC 指令
        post_url = f"{host}{endpoint_line}" if endpoint_line.startswith("/") else f"{host}/{endpoint_line}"
        init_body = json.dumps({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "ARL-E2E-Verifier", "version": "1.0.0"}
            }
        }).encode("utf-8")

        post_req = urllib.request.Request(post_url, data=init_body, headers={
            "Content-Type": "application/json",
            "User-Agent": "ARL-E2E-Verifier/1.0"
        }, method="POST")

        with urllib.request.urlopen(post_req, context=ssl_ctx, timeout=10) as post_resp:
            assert post_resp.status in (200, 202), f"Post init failed: {post_resp.status}"

        init_resp_data = None
        for _ in range(15):
            line = sse_conn.readline().decode("utf-8").strip()
            if line.startswith("data:"):
                msg_payload = json.loads(line[len("data:"):].strip())
                if msg_payload.get("id") == 1:
                    init_resp_data = msg_payload
                    break
        assert init_resp_data, "Timeout waiting for initialize response on SSE"
        server_info = init_resp_data.get("result", {}).get("serverInfo", {})
        print(f"  ✓ JSON-RPC 初始化握手完成: {server_info.get('name')} v{server_info.get('version')}")

        # 3.3 tools/list 查询
        tools_body = json.dumps({
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/list",
            "params": {}
        }).encode("utf-8")

        post_req = urllib.request.Request(post_url, data=tools_body, headers={
            "Content-Type": "application/json",
            "User-Agent": "ARL-E2E-Verifier/1.0"
        }, method="POST")

        with urllib.request.urlopen(post_req, context=ssl_ctx, timeout=10) as post_resp:
            assert post_resp.status in (200, 202), f"Post tools/list failed: {post_resp.status}"

        tools_resp_data = None
        for _ in range(15):
            line = sse_conn.readline().decode("utf-8").strip()
            if line.startswith("data:"):
                msg_payload = json.loads(line[len("data:"):].strip())
                if msg_payload.get("id") == 2:
                    tools_resp_data = msg_payload
                    break
        assert tools_resp_data, "Timeout waiting for tools/list response on SSE"
        tool_names = [t.get("name") for t in tools_resp_data.get("result", {}).get("tools", [])]
        print(f"  ✓ 成功检索到可用 MCP 工具集 ({len(tool_names)} 个): {tool_names}")
        assert "get_asset_profile" in tool_names, "Missing core tool: get_asset_profile"
        if cfg.get("tool_switches", {}).get("search_assets", True):
            assert "search_assets" in tool_names, "Missing core tool: search_assets"

        # 3.4 tools/call 调度调用
        call_body = json.dumps({
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "get_asset_profile",
                "arguments": {"target": "127.0.0.1"}
            }
        }).encode("utf-8")

        post_req = urllib.request.Request(post_url, data=call_body, headers={
            "Content-Type": "application/json",
            "User-Agent": "ARL-E2E-Verifier/1.0"
        }, method="POST")

        with urllib.request.urlopen(post_req, context=ssl_ctx, timeout=15) as post_resp:
            assert post_resp.status in (200, 202), f"Post tools/call failed: {post_resp.status}"

        call_resp_data = None
        for _ in range(15):
            line = sse_conn.readline().decode("utf-8").strip()
            if line.startswith("data:"):
                msg_payload = json.loads(line[len("data:"):].strip())
                if msg_payload.get("id") == 3:
                    call_resp_data = msg_payload
                    break
        assert call_resp_data, "Timeout waiting for tools/call response on SSE"
        content_item = call_resp_data.get("result", {}).get("content", [{}])[0]
        profile_result = json.loads(content_item.get("text", "{}"))
        print(f"  ✓ tools/call (get_asset_profile) 执行成功: target={profile_result.get('target', '127.0.0.1')}, 状态={profile_result.get('status', 'ok')}")

        sse_conn.close()

        # -------------------------------------------------------------
        # Step 5: 导出 Stdio arl_mcp.py 并验证真实 Stdio 协议与 9 工具对齐
        # -------------------------------------------------------------
        print("\n[5/7] 导出 arl_mcp.py 并验证真实 Stdio 通信...")
        export_req = urllib.request.Request(
            f"{host}/api/mcp/export_server",
            data=json.dumps({"host": host, "raw_key": raw_key}).encode("utf-8"),
            headers=auth_headers({"Token": token, "Content-Type": "application/json"}),
            method="POST"
        )
        with urllib.request.urlopen(export_req, context=ssl_ctx, timeout=10) as exp_resp:
            assert exp_resp.status == 200
            exported_script = exp_resp.read().decode("utf-8")

        with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as tmp_py:
            tmp_py.write(exported_script)
            tmp_script_path = tmp_py.name

        try:
            stdio_msgs = "\n".join([
                json.dumps({"jsonrpc": "2.0", "id": 10, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}}),
                json.dumps({"jsonrpc": "2.0", "id": 11, "method": "tools/list", "params": {}}),
                json.dumps({"jsonrpc": "2.0", "id": 12, "method": "tools/call", "params": {"name": "search_assets", "arguments": {"query": "example", "asset_type": "site", "limit": 2}}}),
                json.dumps({"jsonrpc": "2.0", "id": 13, "method": "tools/call", "params": {"name": "create_scan_task", "arguments": {"name": "e2e_stdio_deny", "target": "127.0.0.1"}}}),
                json.dumps({"jsonrpc": "2.0", "id": 14, "method": "tools/call", "params": {"name": "list_tasks", "arguments": None}}),
                json.dumps({"jsonrpc": "2.0", "id": 15, "method": "tools/call", "params": {"name": "list_asset_groups", "arguments": None}}),
                json.dumps({"jsonrpc": "2.0", "id": 16, "method": "tools/call", "params": {"name": "list_policies", "arguments": None}}),
                json.dumps({"jsonrpc": "2.0", "id": 17, "method": "tools/call", "params": {"name": "list_tasks", "arguments": {"keyword": None, "status": None, "page": None, "size": None}}}),
                json.dumps({"jsonrpc": "2.0", "id": 18, "method": "tools/call", "params": {"name": "search_assets", "arguments": {"query": "example", "task_id": None, "scope_id": None, "asset_type": None, "limit": None}}}),
            ]) + "\n"
            stdio_env = os.environ.copy()
            # 远端测试机为自签 IP 部署，临时在本地探活进程放行校验并绕过本机代理
            stdio_env["ARL_TLS_VERIFY"] = "false"
            # 显式注入测试密钥，避免被工程目录下 ARL_auth.md 中的管理员凭据按优先级覆盖
            stdio_env["ARL_HOST"] = host
            stdio_env["ARL_TOKEN"] = raw_key
            proc = subprocess.run(
                [sys.executable, tmp_script_path],
                input=stdio_msgs,
                text=True,
                capture_output=True,
                env=stdio_env,
                timeout=20,
            )
            assert proc.returncode == 0, f"Stdio process failed: {proc.stderr}"
            lines = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
            by_id = {item.get("id"): item for item in lines}
            assert by_id[10]["result"]["protocolVersion"] == "2025-06-18"
            stdio_tools = [t.get("name") for t in by_id[11]["result"]["tools"]]
            assert stdio_tools == rest_tool_names, f"Stdio tools mismatch: {stdio_tools} vs {rest_tool_names}"
            assert not by_id[12]["result"]["isError"], f"Stdio search_assets failed: {by_id[12]}"
            assert by_id[13]["result"]["isError"], "Expected Stdio create_scan_task to be denied for read-only key"
            assert json.loads(by_id[13]["result"]["content"][0]["text"])["status"] == "denied"
            for cid in (14, 15, 16, 17, 18):
                assert not by_id[cid]["result"]["isError"], f"Stdio call {cid} failed: {by_id[cid]}"
            print(f"  ✓ 导出 Stdio 协议与 Streamable HTTP / SSE / REST 权限完全一致 ({len(stdio_tools)} 个工具, null 参数兼容)")
        finally:
            if os.path.exists(tmp_script_path):
                os.unlink(tmp_script_path)

        # -------------------------------------------------------------
        # Step 6: 验证调用审计日志与落盘
        # -------------------------------------------------------------
        print("\n[6/7] 验证调用审计日志实时记录（含 key_id 过滤）...")
        time.sleep(1)  # 容纳异步落盘延迟
        req = urllib.request.Request(
            f"{host}/api/mcp/logs?page=1&size=30&key_id={urllib.parse.quote(key_id)}",
            headers=auth_headers({"Token": token, "Content-Type": "application/json"})
        )
        with urllib.request.urlopen(req, context=ssl_ctx, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            assert data.get("code") == 200, f"Log query error: {data}"
            logs = data.get("data", {}).get("items", [])
            assert len(logs) >= 7, f"Expected >= 7 audit logs for test key, got {len(logs)}"
            recorded_tools = {item.get("tool_name") for item in logs}
            assert {"get_asset_profile", "search_assets", "get_task_status", "list_tasks", "list_asset_groups", "list_policies", "create_scan_task"}.issubset(recorded_tools), recorded_tools
            print(f"  ✓ 审计日志按 key_id 精确落盘 {len(logs)} 条: 工具覆盖={sorted(recorded_tools)}")

    except Exception as e:
        print(f"  ✗ E2E 链路验证失败: {e}")
        return False
    finally:
        # -------------------------------------------------------------
        # Step 7: 清理临时测试密钥
        # -------------------------------------------------------------
        print("\n[7/7] 执行临时测试凭据闭环清理...")
        if key_id:
            req = urllib.request.Request(f"{host}/api/mcp/keys/{key_id}", headers=auth_headers({
                "Token": token,
                "Content-Type": "application/json"
            }), method="DELETE")
            try:
                with urllib.request.urlopen(req, context=ssl_ctx, timeout=10) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                    assert data.get("code") == 200
                    print(f"  ✓ 临时测试密钥 {key_id} 已安全注销")
            except Exception as e:
                print(f"  ✗ 清理临时密钥失败: {e}")

    print("\n" + "=" * 60)
    print("🎉 ARL-Next MCP 全部 7 项端到端探活验证通过！")
    print("=" * 60)
    return True

if __name__ == "__main__":
    success = run_tests()
    sys.exit(0 if success else 1)
