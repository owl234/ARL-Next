#coding: utf-8
"""
ARL-Next 原生异步 MCP 服务 (支持 Streamable HTTP 2025-06-18 与 Legacy SSE 2024-11-05 规范)
- 异步高并发：基于 Python asyncio 标准库原生实现 HTTP/1.1 Streamable HTTP 与 SSE 长连接，不占用 Web 线程池
- 协议完整性：支持 POST/DELETE /mcp (Streamable HTTP) 及 GET /sse + POST /message (Legacy SSE)
- 多通道鉴权：支持 Header (Authorization: Bearer / Token / X-API-Key) 与 URL Query (?token= / ?api_key=)
- 渐进式工具集：发现和执行共用全局工具开关与 Key Scope；环境变量仅提供未配置时的默认值
"""

import asyncio
from concurrent.futures import ThreadPoolExecutor
import functools
import hmac
import json
import logging
import math
import os
import secrets
import signal
import sys
import time
import urllib.parse
from datetime import date, datetime
from bson import ObjectId
from typing import Dict, Optional, Tuple

try:
    from app import utils
    from app.config import Config
    from app.mcp_asset import (
        MCP_SEARCH_DEFAULT_LIMIT,
        build_asset_profile,
        build_enterprise_profile,
        build_mcp_tool_definitions,
        create_mcp_scan_task,
        get_mcp_attack_surface_summary,
        get_mcp_task_status,
        list_mcp_asset_groups,
        list_mcp_enterprises,
        list_mcp_policies,
        list_mcp_tasks,
        search_mcp_assets,
        stop_mcp_scan_task,
    )
except ImportError:
    # 允许作为单脚本在不同路径下启动加载
    sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
    from app import utils
    from app.config import Config
    from app.mcp_asset import (
        MCP_SEARCH_DEFAULT_LIMIT,
        build_asset_profile,
        build_enterprise_profile,
        build_mcp_tool_definitions,
        create_mcp_scan_task,
        get_mcp_attack_surface_summary,
        get_mcp_task_status,
        list_mcp_asset_groups,
        list_mcp_enterprises,
        list_mcp_policies,
        list_mcp_tasks,
        search_mcp_assets,
        stop_mcp_scan_task,
    )

from app.mcp_scopesentry import (
    SCOPESENTRY_COMPAT_TOOL_NAMES,
    SCOPESENTRY_TOOL_DEFINITIONS,
    SCOPESENTRY_TOOL_SWITCH_MAP,
    dispatch_scopesentry_tool,
)
from app.mcp_security import (
    MCPRequestError, authenticate_mcp_token, authorize_tool,
    consume_mcp_quota, load_mcp_policy, record_mcp_audit,
)

logger = logging.getLogger("arl_mcp")
if not logger.handlers:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter("[%(asctime)s] [%(levelname)s] [arl-mcp] %(message)s"))
    logger.addHandler(handler)
logger.setLevel(logging.INFO)

PROTOCOL_VERSION = "2024-11-05"
STREAMABLE_HTTP_PROTOCOL_VERSION = "2025-06-18"
SUPPORTED_PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
HTTP_SESSION_IDLE_TTL = 1800
SERVER_NAME = "arl-next-remote"
SERVER_VERSION = "2.2.0"
MAX_SESSIONS = 256
MAX_PENDING_RPC = 64
MAX_SESSION_RPC = 16
MAX_PENDING_AUDITS = 256
MAX_MESSAGE_BYTES = 16 * 1024 * 1024
REPLY_QUEUE_TIMEOUT = 5.0
DEFAULT_THREAD_WORKERS = 24


def json_value(value):
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, ObjectId):
        return str(value)
    raise TypeError(f'Unsupported MCP result type: {type(value).__name__}')


class MCPSession:
    """管理单客户端 MCP 会话（兼容 SSE 长连接与 Streamable HTTP 会话）"""
    def __init__(self, session_id: str, auth_user: dict, credential=None, transport: str = "sse", flavor: str = "standard"):
        self.session_id = session_id
        self.auth_user = auth_user
        self.credential = auth_user.get('token', '') if credential is None else credential
        self.transport = transport
        self.flavor = flavor
        self.protocol_version = STREAMABLE_HTTP_PROTOCOL_VERSION if transport == "http" else PROTOCOL_VERSION
        self.queue: asyncio.Queue = asyncio.Queue(maxsize=100)
        self.created_at = time.time()
        self.last_active = time.time()
        self.is_closed = False
        self._closed_event: asyncio.Event = asyncio.Event()
        self.pending: set[asyncio.Task] = set()
        self.pending_count = 0

    def touch(self):
        self.last_active = time.time()

    def close(self):
        self.is_closed = True
        self._closed_event.set()


class MCPServer:
    """标准库原生异步 MCP 服务器（同时支持 Streamable HTTP 与 Legacy SSE）"""
    def __init__(self, host: str = "0.0.0.0", port: int = 5005):
        self.host = host
        self.port = port
        self.sessions: Dict[str, MCPSession] = {}
        self.http_sessions: Dict[str, MCPSession] = {}
        self.server: Optional[asyncio.AbstractServer] = None
        self.pending: set[asyncio.Task] = set()
        self._inflight_http_tasks: set[asyncio.Task] = set()
        self.pending_count = 0
        self._audit_tasks: set[asyncio.Task] = set()
        self._dispatch_enabled = os.environ.get("ARL_MCP_ENABLE_DISPATCH", "").strip().lower() in ("true", "1", "yes")
        self._async_audit_enabled = os.environ.get("ARL_MCP_ASYNC_AUDIT", "true").strip().lower() not in ("false", "0", "no", "off")
        try:
            raw_workers = int(os.environ.get("ARL_MCP_THREAD_WORKERS", str(DEFAULT_THREAD_WORKERS)))
        except ValueError:
            raw_workers = DEFAULT_THREAD_WORKERS
        self._thread_workers = min(64, max(8, raw_workers))
        self._executor: Optional[ThreadPoolExecutor] = None

    def _get_executor(self) -> ThreadPoolExecutor:
        if self._executor is None:
            self._executor = ThreadPoolExecutor(
                max_workers=self._thread_workers,
                thread_name_prefix="arl-mcp-io",
            )
        return self._executor

    async def _run_blocking(self, func, *args, **kwargs):
        """在专用有界线程池中执行同步 MongoDB / 业务逻辑，避免默认小线程池在高并发下饥饿。"""
        loop = asyncio.get_running_loop()
        call = functools.partial(func, *args, **kwargs) if kwargs else functools.partial(func, *args)
        return await loop.run_in_executor(self._get_executor(), call)

    def close_executor(self):
        if self._executor is not None:
            self._executor.shutdown(wait=False)
            self._executor = None

    async def flush_audit_logs(self):
        """等待所有在途异步审计日志落盘完成（优雅停机与单测使用）。"""
        while True:
            pending = [t for t in list(self._audit_tasks) if not t.done()]
            if not pending:
                break
            await asyncio.gather(*pending, return_exceptions=True)

    def _prune_http_sessions(self):
        """惰性清理已关闭或空闲超时的 Streamable HTTP 会话，避免长期连接堆积耗尽配额。"""
        now = time.time()
        expired = [
            sid for sid, sess in self.http_sessions.items()
            if sess.is_closed or (now - sess.last_active) > HTTP_SESSION_IDLE_TTL
        ]
        for sid in expired:
            sess = self.http_sessions.pop(sid, None)
            if sess:
                sess.close()

    @staticmethod
    def _authorize_scopesentry_tool(user_info: dict, name, policy: dict):
        if not isinstance(name, str) or name not in SCOPESENTRY_COMPAT_TOOL_NAMES:
            raise MCPRequestError(f"Tool '{name}' not found", 404)
        if "asset:read" not in user_info.get("scopes", ["asset:read"]):
            raise MCPRequestError("Permission denied: key lacks 'asset:read' scope", 403)
        mapped_switch = SCOPESENTRY_TOOL_SWITCH_MAP.get(name)
        if not mapped_switch or not policy["tool_switches"].get(mapped_switch):
            raise MCPRequestError(f"Tool '{name}' is currently disabled in system settings", 403)

    def get_supported_tools(self, user_info=None, *, flavor: str = "standard") -> list:
        user_info = user_info or {'scopes': ['asset:read', 'task:dispatch']}
        policy = load_mcp_policy(self._dispatch_enabled)
        if flavor == "scopesentry":
            tools = []
            for tool in SCOPESENTRY_TOOL_DEFINITIONS:
                try:
                    self._authorize_scopesentry_tool(user_info, tool['name'], policy)
                except MCPRequestError:
                    continue
                tools.append(tool)
            return tools
        tools = []
        for tool in build_mcp_tool_definitions(policy['max_search_limit']):
            try:
                authorize_tool(user_info, tool['name'], policy)
            except MCPRequestError:
                continue
            tools.append(tool)
        return tools

    def authenticate_token(self, token: str) -> Optional[dict]:
        return authenticate_mcp_token(token, config=Config)

    @staticmethod
    def _opt_str(mapping: dict, key: str, default: str = "") -> str:
        val = mapping.get(key)
        if val is None:
            return default
        return str(val).strip()

    @classmethod
    def _extract_audit_meta(cls, raw_tool_name, args, *, flavor: str = "standard") -> Tuple[str, str]:
        """统一生成审计 tool_name（含 scopesentry: 前缀）与 target，避免 200/403/429 分支漂移。"""
        safe_args = args if isinstance(args, dict) else {}
        name_str = raw_tool_name if isinstance(raw_tool_name, str) else ""
        if flavor == "scopesentry":
            audit_tool_name = f"scopesentry:{name_str}" if name_str else "scopesentry:unknown"
            flt = safe_args.get("filter") if isinstance(safe_args.get("filter"), dict) else {}
            flt_target = ""
            for fk in ("project", "task"):
                fv = flt.get(fk)
                if isinstance(fv, list) and fv:
                    first = next((str(item).strip() for item in fv if item is not None and str(item).strip()), "")
                    if first:
                        flt_target = first
                        break
                elif isinstance(fv, str) and fv.strip():
                    flt_target = fv.strip()
                    break
            target = (
                cls._opt_str(safe_args, "id")
                or flt_target
                or cls._opt_str(safe_args, "search")
                or cls._opt_str(safe_args, "asset_type")
            )
            return audit_tool_name, target
        target = (
            cls._opt_str(safe_args, "target")
            or cls._opt_str(safe_args, "query")
            or cls._opt_str(safe_args, "task_id")
            or cls._opt_str(safe_args, "scope_id")
            or cls._opt_str(safe_args, "group_id")
            or (",".join(str(x).strip() for x in safe_args.get("scope_ids") if str(x).strip()) if isinstance(safe_args.get("scope_ids"), list) else cls._opt_str(safe_args, "scope_ids"))
            or cls._opt_str(safe_args, "keyword")
            or cls._opt_str(safe_args, "finger")
            or cls._opt_str(safe_args, "service_name")
            or cls._opt_str(safe_args, "record_type")
            or cls._opt_str(safe_args, "port")
            or cls._opt_str(safe_args, "name")
        )
        return name_str, target

    def _extract_token_from_request(self, headers: dict, query_params: dict) -> str:
        """优先提取 Header（非 Basic Authorization > Token > X-API-Key），兜底提取 Query 参数"""
        def _strip_bearer(raw: str) -> str:
            val = (raw or "").strip()
            if val.lower().startswith("bearer "):
                return val[7:].strip()
            return val

        # 1. 优先从 Header 提取（跳过 Basic 认证头，避免反代网关的 Basic Auth 遮蔽 Token 或 ?token=）
        explicit_token = _strip_bearer(headers.get("token", ""))
        auth_header = (headers.get("authorization", "") or "").strip()
        api_key_header = _strip_bearer(headers.get("x-api-key", ""))
        if auth_header and not auth_header.lower().startswith("basic "):
            token_val = _strip_bearer(auth_header)
            if token_val:
                return token_val
        if explicit_token:
            return explicit_token
        if api_key_header:
            return api_key_header

        # 2. 兜底从 URL Query 提取 (供 EventSource 或浏览器 Agent 使用)
        q_token = query_params.get("token", "") or query_params.get("api_key", "")
        if isinstance(q_token, list) and q_token:
            return q_token[0].strip()
        elif isinstance(q_token, str):
            return q_token.strip()

        return ""

    async def _read_http_body(self, reader: asyncio.StreamReader, headers: dict) -> Tuple[Optional[bytes], Optional[str]]:
        """读取 HTTP 请求体，同时兼容标准 Content-Length 与 Transfer-Encoding: chunked 分块传输。"""
        transfer_encoding = (headers.get("transfer-encoding", "") or "").lower()
        if "chunked" in transfer_encoding:
            chunks = bytearray()
            while True:
                try:
                    size_line = await asyncio.wait_for(reader.readline(), timeout=30)
                except asyncio.TimeoutError:
                    return None, "Incomplete MCP message"
                if not size_line:
                    return None, "Incomplete MCP message"
                size_token = size_line.decode("ascii", errors="replace").split(";", 1)[0].strip()
                try:
                    chunk_size = int(size_token, 16)
                except ValueError:
                    return None, "Invalid chunked encoding"
                if chunk_size < 0:
                    return None, "Invalid chunked encoding"
                if chunk_size == 0:
                    # 消费可选 trailer headers 直至空行
                    while True:
                        try:
                            trailer = await asyncio.wait_for(reader.readline(), timeout=10)
                        except asyncio.TimeoutError:
                            break
                        if not trailer or trailer in (b"\r\n", b"\n"):
                            break
                    break
                if len(chunks) + chunk_size > MAX_MESSAGE_BYTES:
                    return None, "Invalid MCP message size"
                try:
                    chunk_data = await asyncio.wait_for(reader.readexactly(chunk_size), timeout=30)
                    crlf = await asyncio.wait_for(reader.readline(), timeout=10)
                except (asyncio.TimeoutError, asyncio.IncompleteReadError):
                    return None, "Incomplete MCP message"
                if crlf not in (b"\r\n", b"\n"):
                    return None, "Invalid chunked encoding"
                chunks.extend(chunk_data)
            if not chunks:
                return None, "Invalid MCP message size"
            return bytes(chunks), None

        try:
            content_len = int(headers.get("content-length", 0))
        except ValueError:
            return None, "Invalid Content-Length"
        if content_len <= 0 or content_len > MAX_MESSAGE_BYTES:
            return None, "Invalid MCP message size"
        try:
            body_bytes = await asyncio.wait_for(reader.readexactly(content_len), timeout=30)
        except (asyncio.TimeoutError, asyncio.IncompleteReadError):
            return None, "Incomplete MCP message"
        return body_bytes, None

    @staticmethod
    def _normalize_jsonrpc_request(req_json) -> Tuple[Optional[dict], bool]:
        """校验并规范化 JSON-RPC 请求，容忍 Go/ARTEX 客户端在无参调用时发送 null 的 params/arguments。"""
        if not isinstance(req_json, dict):
            return None, False
        raw_method = req_json.get("method")
        if isinstance(raw_method, str):
            req_json["method"] = raw_method.strip()
        raw_params = req_json.get("params")
        if raw_params is None:
            req_json["params"] = {}
        elif not isinstance(raw_params, dict):
            return None, False
        if req_json.get("method") == "tools/call":
            raw_args = req_json["params"].get("arguments")
            if raw_args is None:
                req_json["params"]["arguments"] = {}
            elif not isinstance(raw_args, dict):
                return None, False
        return req_json, True

    async def _record_audit_log(self, user_info, tool_name, target, args, result, is_err, duration_ms):
        await self._run_blocking(record_mcp_audit, user_info, tool_name, target, args, result, is_err, duration_ms)

    async def _schedule_audit_log(self, user_info, tool_name, target, args, result, is_err, duration_ms):
        """服务监听态默认异步落盘审计日志（不阻塞响应返回）；单测直调或队列满时退化为同步等待。"""
        if self._async_audit_enabled and self.server is not None and len(self._audit_tasks) < MAX_PENDING_AUDITS:
            task = asyncio.create_task(
                self._record_audit_log(user_info, tool_name, target, args, result, is_err, duration_ms)
            )
            self._audit_tasks.add(task)
            task.add_done_callback(self._audit_tasks.discard)
            return
        await self._record_audit_log(user_info, tool_name, target, args, result, is_err, duration_ms)

    async def handle_tool_call(self, name: str, args: dict, user_info: dict, *, quota_checked=False, policy=None) -> Tuple[dict, bool]:
        """异步执行指定 Tool 并返回 (结果对象, is_error)，并记录审计日志"""
        start_time = time.time()
        args = args if isinstance(args, dict) else {}
        audit_tool_name, target = self._extract_audit_meta(name, args, flavor="standard")
        result, is_err = {}, False
        audit_call = True

        try:
            if policy is None:
                policy = await self._run_blocking(load_mcp_policy, self._dispatch_enabled)
            if not quota_checked:
                await self._run_blocking(consume_mcp_quota, user_info, policy)
            authorize_tool(user_info, name, policy)
            max_search_limit = policy['max_search_limit']

            # 3. 具体工具分流执行
            if name == "get_asset_profile":
                target_param = self._opt_str(args, "target")
                task_id = self._opt_str(args, "task_id")
                scope_id = self._opt_str(args, "scope_id")
                if not target_param:
                    result, is_err = {"status": "error", "message": "Missing required parameter: target"}, True
                    return result, is_err
                # 在专用线程池中执行同步的 MongoDB 聚合查询，不阻塞主事件循环
                if scope_id:
                    profile = await self._run_blocking(build_asset_profile, target_param, task_id, scope_id)
                else:
                    profile = await self._run_blocking(build_asset_profile, target_param, task_id)
                is_err = isinstance(profile, dict) and (
                    profile.get("status") in ("auth_error", "error") or profile.get("code") == 400
                )
                result = profile
                return result, is_err

            elif name == "get_enterprise_profile":
                target_param = self._opt_str(args, "target")
                category = self._opt_str(args, "category", "all") or "all"
                task_id = self._opt_str(args, "task_id")
                page = args.get("page", 1)
                size = args.get("size", 20)
                if not target_param and not task_id:
                    result, is_err = {"status": "error", "message": "Missing required parameter: target"}, True
                    return result, is_err
                profile = await self._run_blocking(build_enterprise_profile, target_param, category, page, size, task_id)
                is_err = isinstance(profile, dict) and profile.get("status") in ("auth_error", "error")
                result = profile
                return result, is_err

            elif name == "search_assets":
                result, is_err = await self._run_blocking(
                    search_mcp_assets,
                    self._opt_str(args, "query"),
                    self._opt_str(args, "asset_type", "site") or "site",
                    args.get("limit", MCP_SEARCH_DEFAULT_LIMIT),
                    max_search_limit,
                    self._opt_str(args, "task_id"),
                    self._opt_str(args, "scope_id"),
                    args.get("page", 1),
                    self._opt_str(args, "finger"),
                    args.get("status_code"),
                    args.get("port"),
                    self._opt_str(args, "service_name"),
                    self._opt_str(args, "record_type"),
                    args.get("scope_ids"),
                    self._opt_str(args, "group_id"),
                )
                return result, is_err

            elif name == "get_task_status":
                result, is_err = await self._run_blocking(get_mcp_task_status, self._opt_str(args, "task_id"))
                return result, is_err

            elif name == "list_tasks":
                result, is_err = await self._run_blocking(
                    list_mcp_tasks,
                    self._opt_str(args, "keyword"),
                    self._opt_str(args, "status", "all") or "all",
                    args.get("page", 1),
                    args.get("size", 20),
                )
                return result, is_err

            elif name == "list_asset_groups":
                result, is_err = await self._run_blocking(
                    list_mcp_asset_groups,
                    self._opt_str(args, "keyword"),
                    self._opt_str(args, "scope_type", "all") or "all",
                    args.get("page", 1),
                    args.get("size", 20),
                )
                return result, is_err

            elif name == "list_policies":
                result, is_err = await self._run_blocking(
                    list_mcp_policies,
                    self._opt_str(args, "keyword"),
                    args.get("page", 1),
                    args.get("size", 20),
                )
                return result, is_err

            elif name == "get_attack_surface_summary":
                result, is_err = await self._run_blocking(
                    get_mcp_attack_surface_summary,
                    self._opt_str(args, "scope_id"),
                    self._opt_str(args, "task_id"),
                    args.get("top_n", 15),
                    args.get("scope_ids"),
                    self._opt_str(args, "group_id"),
                )
                return result, is_err

            elif name == "list_enterprises":
                result, is_err = await self._run_blocking(
                    list_mcp_enterprises,
                    self._opt_str(args, "keyword"),
                    self._opt_str(args, "status", "all") or "all",
                    args.get("page", 1),
                    args.get("size", 20),
                )
                return result, is_err

            elif name == "create_scan_task":
                result, is_err = await self._run_blocking(
                    create_mcp_scan_task,
                    self._opt_str(args, "name"),
                    self._opt_str(args, "target"),
                    self._opt_str(args, "policy_id"),
                    self._opt_str(args, "scope_id"),
                    args.get("force", False),
                )
                return result, is_err

            elif name == "stop_scan_task":
                result, is_err = await self._run_blocking(stop_mcp_scan_task, self._opt_str(args, "task_id"))
                return result, is_err

            result, is_err = {"status": "error", "message": f"Tool '{name}' not found"}, True
            return result, is_err
        except MCPRequestError as e:
            audit_call = e.audit
            result, is_err = {"status": "denied", "message": str(e), "code": e.status}, True
            return result, is_err
        except Exception as e:
            logger.error(f"Error handling tool call {name}: {e}", exc_info=True)
            result, is_err = {"status": "error", "message": str(e)}, True
            return result, is_err
        finally:
            duration_ms = int((time.time() - start_time) * 1000)
            if audit_call:
                await self._schedule_audit_log(user_info, audit_tool_name, target, args, result, is_err, duration_ms)

    async def handle_scopesentry_tool_call(
        self, name: str, args: dict, user_info: dict, *, quota_checked=False, policy=None
    ) -> Tuple[dict, bool]:
        """执行 ScopeSentry 兼容只读资产同步工具，并复用统一权限校验、限流配额与审计日志。"""
        start_time = time.time()
        args = args if isinstance(args, dict) else {}
        audit_tool_name, target = self._extract_audit_meta(name, args, flavor="scopesentry")
        result, is_err = {}, False
        audit_call = True
        try:
            if policy is None:
                policy = await self._run_blocking(load_mcp_policy, self._dispatch_enabled)
            if not quota_checked:
                await self._run_blocking(consume_mcp_quota, user_info, policy)
            self._authorize_scopesentry_tool(user_info, name, policy)
            result, is_err = await self._run_blocking(dispatch_scopesentry_tool, name, args)
            return result, is_err
        except MCPRequestError as e:
            audit_call = e.audit
            result, is_err = {"status": "denied", "message": str(e), "code": e.status}, True
            return result, is_err
        except Exception as e:
            logger.error(f"Error handling ScopeSentry compat tool {name}: {e}", exc_info=True)
            result, is_err = {"status": "error", "message": str(e)}, True
            return result, is_err
        finally:
            duration_ms = int((time.time() - start_time) * 1000)
            if audit_call:
                await self._schedule_audit_log(user_info, audit_tool_name, target, args, result, is_err, duration_ms)

    async def handle_jsonrpc(self, req: dict, session: MCPSession, *, quota_checked=False, user_info=None, policy=None) -> Optional[dict]:
        """处理遵循 JSON-RPC 2.0 规范的 MCP 核心协议报文"""
        user_info = session.auth_user if user_info is None else user_info
        req_id = req.get("id")
        method = req.get("method", "")
        raw_params = req.get("params")
        params = raw_params if isinstance(raw_params, dict) else {}

        # 1. 协议初始化握手（按客户端传入版本协商）
        if method == "initialize":
            client_version = str(params.get("protocolVersion") or "").strip()
            if client_version in SUPPORTED_PROTOCOL_VERSIONS:
                negotiated_version = client_version
            else:
                negotiated_version = (
                    STREAMABLE_HTTP_PROTOCOL_VERSION
                    if getattr(session, "transport", "sse") == "http"
                    else PROTOCOL_VERSION
                )
            session.protocol_version = negotiated_version
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": negotiated_version,
                    "capabilities": {
                        "tools": {
                            "listChanged": False
                        }
                    },
                    "serverInfo": {
                        "name": SERVER_NAME,
                        "version": SERVER_VERSION
                    }
                }
            }

        # 2. 客户端通知 (无返回值)
        if method in ("notifications/initialized", "initialized"):
            return None

        # 3. 探活心跳
        if method == "ping":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {}
            }

        # 4. 列出可用工具集
        if method == "tools/list":
            sess_flavor = getattr(session, "flavor", "standard")
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "tools": await self._run_blocking(self.get_supported_tools, user_info, flavor=sess_flavor)
                }
            }

        # 5. 调用工具
        if method == "tools/call":
            tool_name = params.get("name", "")
            raw_args = params.get("arguments")
            tool_args = raw_args if isinstance(raw_args, dict) else {}
            sess_flavor = getattr(session, "flavor", "standard")
            if sess_flavor == "scopesentry":
                profile_data, is_err = await self.handle_scopesentry_tool_call(
                    tool_name, tool_args, user_info, quota_checked=quota_checked, policy=policy
                )
            else:
                profile_data, is_err = await self.handle_tool_call(
                    tool_name, tool_args, user_info, quota_checked=quota_checked, policy=policy
                )
            compact_json_str = json.dumps(profile_data, ensure_ascii=False, separators=(",", ":"), default=json_value)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [
                        {
                            "type": "text",
                            "text": compact_json_str
                        }
                    ],
                    "isError": is_err
                }
            }

        # 未知方法
        if req_id is not None:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {
                    "code": -32601,
                    "message": f"Method '{method}' not recognized"
                }
            }
        return None

    async def _http_error(self, writer, status, message, retry_after=None, extra_headers=None):
        reasons = {
            400: 'Bad Request',
            401: 'Unauthorized',
            403: 'Forbidden',
            404: 'Not Found',
            405: 'Method Not Allowed',
            429: 'Too Many Requests',
            503: 'Service Unavailable',
        }
        body = json.dumps({'code': status, 'message': message}, ensure_ascii=False).encode('utf-8')
        extra = ''.join(f'{k}: {v}\r\n' for k, v in (extra_headers or {}).items())
        retry = f'Retry-After: {retry_after}\r\n' if retry_after is not None else ''
        writer.write((f'HTTP/1.1 {status} {reasons.get(status, "Error")}\r\n'
                      f'Content-Type: application/json; charset=utf-8\r\n'
                      f'Content-Length: {len(body)}\r\n{retry}{extra}Connection: close\r\n\r\n').encode('utf-8') + body)
        await writer.drain()
        writer.close()
        await writer.wait_closed()

    async def _http_json(self, writer, status: int, payload: dict, extra_headers: Optional[dict] = None):
        reasons = {200: 'OK', 400: 'Bad Request', 404: 'Not Found', 500: 'Internal Server Error'}
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=json_value).encode('utf-8')
        extra = ''.join(f'{k}: {v}\r\n' for k, v in (extra_headers or {}).items())
        writer.write((f'HTTP/1.1 {status} {reasons.get(status, "OK")}\r\n'
                      f'Content-Type: application/json; charset=utf-8\r\n'
                      f'Content-Length: {len(body)}\r\n{extra}Connection: close\r\n\r\n').encode('utf-8') + body)
        await writer.drain()
        writer.close()
        await writer.wait_closed()

    async def _http_empty(self, writer, status: int, reason: str, extra_headers: Optional[dict] = None, body: bytes = b""):
        extra = ''.join(f'{k}: {v}\r\n' for k, v in (extra_headers or {}).items())
        if status == 204:
            header = f'HTTP/1.1 204 {reason}\r\n{extra}Connection: close\r\n\r\n'.encode('utf-8')
            writer.write(header)
        else:
            ctype = 'Content-Type: text/plain; charset=utf-8\r\n' if body else ''
            header = (f'HTTP/1.1 {status} {reason}\r\n{ctype}'
                      f'Content-Length: {len(body)}\r\n{extra}Connection: close\r\n\r\n').encode('utf-8')
            writer.write(header + body)
        await writer.drain()
        writer.close()
        await writer.wait_closed()

    async def handle_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        """处理 HTTP/1.1 原生长连接与请求路由"""
        peer_name = writer.get_extra_info("peername")
        reserved_session = None
        tracked_http_task = None
        try:
            try:
                raw_line = await asyncio.wait_for(reader.readline(), timeout=30)
            except asyncio.TimeoutError:
                writer.close()
                await writer.wait_closed()
                return
            except ValueError:
                await self._http_error(writer, 400, "Request line too long")
                return
            if not raw_line:
                writer.close()
                await writer.wait_closed()
                return

            line = raw_line.decode("utf-8", errors="replace").strip()
            parts = line.split(" ")
            if len(parts) < 3:
                writer.write(b"HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
                await writer.drain()
                writer.close()
                await writer.wait_closed()
                return

            method, path_raw, _ = parts[0], parts[1], parts[2]

            # 解析 Headers（设置超时与条目上限以防止慢速连接或头部泛洪）
            headers = {}
            header_count = 0
            while True:
                try:
                    h_line = await asyncio.wait_for(reader.readline(), timeout=30)
                except asyncio.TimeoutError:
                    writer.close()
                    await writer.wait_closed()
                    return
                except ValueError:
                    await self._http_error(writer, 400, "Header line too long")
                    return
                if not h_line or h_line == b"\r\n" or h_line == b"\n":
                    break
                header_count += 1
                if header_count > 128:
                    await self._http_error(writer, 400, "Too many HTTP headers")
                    return
                h_str = h_line.decode("utf-8", errors="replace").strip()
                if ":" in h_str:
                    k, v = h_str.split(":", 1)
                    headers[k.strip().lower()] = v.strip()

            parsed_url = urllib.parse.urlparse(path_raw)
            path = parsed_url.path
            query_params = urllib.parse.parse_qs(parsed_url.query)

            if method == "GET" and path in ("/health", "/mcp/health"):
                self._prune_http_sessions()
                health_body = json.dumps({
                    "status": "running",
                    "server": SERVER_NAME,
                    "version": SERVER_VERSION,
                    "sessions": len(self.sessions),
                    "http_sessions": len(self.http_sessions),
                    "thread_workers": self._thread_workers,
                    "pending_rpc": self.pending_count,
                    "pending_audits": len(self._audit_tasks),
                    "transports": ["streamable-http", "sse"],
                }, ensure_ascii=False).encode("utf-8")
                writer.write(
                    f"HTTP/1.1 200 OK\r\n"
                    f"Content-Type: application/json; charset=utf-8\r\n"
                    f"Content-Length: {len(health_body)}\r\n"
                    f"Connection: close\r\n\r\n".encode("utf-8") + health_body
                )
                await writer.drain()
                writer.close()
                await writer.wait_closed()
                return

            token = self._extract_token_from_request(headers, query_params)
            sid = (query_params.get('sessionid') or query_params.get('sessionId')
                   or [headers.get('x-session-id', '')])[0]
            session = self.sessions.get(sid)
            if method == 'POST' and path in ('/message', '/mcp/message'):
                if not session or session.is_closed:
                    # Preserve session-expiry responses for authenticated
                    # clients so they can reconnect without replacing keys.
                    credential_user = await self._run_blocking(self.authenticate_token, token) if token else None
                    await self._http_error(writer, 404 if credential_user else 401, 'Invalid or expired MCP session')
                    return
                # A session is bound to its handshake credential. Never fall back
                # from an explicitly wrong token to a cached privileged identity.
                if token and not hmac.compare_digest(token.encode(), session.credential.encode()):
                    await self._http_error(writer, 401, 'Credential does not match MCP session')
                    return
                auth_user = await self._run_blocking(self.authenticate_token, session.credential)
                if not auth_user:
                    session.close()
                else:
                    session.auth_user = auth_user
            else:
                auth_user = await self._run_blocking(self.authenticate_token, token)

            if not auth_user:
                err_resp = json.dumps({"error": "Unauthorized", "message": "Invalid or missing token / session"}, ensure_ascii=False)
                writer.write(
                    f"HTTP/1.1 401 Unauthorized\r\n"
                    f"Content-Type: application/json; charset=utf-8\r\n"
                    f"Content-Length: {len(err_resp.encode('utf-8'))}\r\n"
                    f"Connection: close\r\n\r\n{err_resp}".encode("utf-8")
                )
                await writer.drain()
                writer.close()
                await writer.wait_closed()
                return

            # 优先采信由 Nginx 网关权威注入的 X-Real-IP，规避客户端伪造 X-Forwarded-For 首段污染审计日志
            client_ip = headers.get("x-real-ip", "").strip()
            if not client_ip:
                xff_parts = [p.strip() for p in headers.get("x-forwarded-for", "").split(",") if p.strip()]
                client_ip = xff_parts[-1] if xff_parts else ""
            if not client_ip:
                client_ip = peer_name[0] if peer_name and isinstance(peer_name, tuple) else ""
            auth_user["client_ip"] = client_ip

            # ==================== 路由 0: Streamable HTTP (/mcp, /http, /mcp/http, /mcp/scopesentry) ====================
            if path in ("/mcp", "/http", "/mcp/http", "/mcp/scopesentry", "/scopesentry"):
                req_flavor = "scopesentry" if path in ("/mcp/scopesentry", "/scopesentry") else "standard"
                self._prune_http_sessions()
                if method == "GET":
                    await self._http_error(
                        writer,
                        405,
                        "GET is not supported on Streamable HTTP endpoint; use POST or DELETE",
                        extra_headers={"Allow": "POST, DELETE"},
                    )
                    return

                if method == "DELETE":
                    incoming_sid = (headers.get("mcp-session-id", "") or "").strip()
                    if incoming_sid and incoming_sid in self.http_sessions:
                        http_sess = self.http_sessions[incoming_sid]
                        if (http_sess.credential and token
                                and not hmac.compare_digest(token.encode(), http_sess.credential.encode())):
                            await self._http_error(writer, 401, "Credential does not match MCP session")
                            return
                        http_sess.close()
                        self.http_sessions.pop(incoming_sid, None)
                    await self._http_empty(writer, 204, "No Content")
                    return

                if method == "POST":
                    body_bytes, read_err = await self._read_http_body(reader, headers)
                    if read_err:
                        await self._http_error(writer, 400, read_err)
                        return
                    try:
                        req_json = json.loads(body_bytes.decode("utf-8"))
                    except Exception:
                        await self._http_json(
                            writer,
                            400,
                            {"jsonrpc": "2.0", "error": {"code": -32700, "message": "Parse error"}},
                        )
                        return

                    req_json, valid_rpc = self._normalize_jsonrpc_request(req_json)
                    if not valid_rpc:
                        await self._http_error(writer, 400, "Invalid JSON-RPC request")
                        return

                    raw_method = req_json.get("method")
                    if not isinstance(raw_method, str) or not raw_method.strip():
                        await self._http_error(writer, 400, "Invalid JSON-RPC request")
                        return
                    rpc_method = raw_method.strip()
                    req_json["method"] = rpc_method

                    raw_id = req_json.get("id")
                    has_id = "id" in req_json and raw_id is not None
                    if has_id:
                        if (
                            isinstance(raw_id, bool)
                            or not isinstance(raw_id, (str, int, float))
                            or (isinstance(raw_id, float) and not math.isfinite(raw_id))
                        ):
                            await self._http_error(writer, 400, "Invalid JSON-RPC request")
                            return

                    incoming_sid = (headers.get("mcp-session-id", "") or "").strip()
                    is_notification = not has_id
                    # 仅允许 notifications/<event> 按 JSON-RPC 通知返回 202；
                    # initialize / tools/list / tools/call 等请求缺 id 或 id: null 一律拒收 400，防止绕过并发上限或泄露会话
                    is_valid_notification_method = (
                        rpc_method.startswith("notifications/")
                        and len(rpc_method) > len("notifications/")
                    )
                    if is_notification and not is_valid_notification_method:
                        await self._http_error(writer, 400, "Invalid JSON-RPC request")
                        return

                    if not is_notification and self.pending_count >= MAX_PENDING_RPC:
                        await self._http_error(writer, 429, "MCP requests are still processing", 1)
                        return

                    if rpc_method == "initialize":
                        if len(self.sessions) + len(self.http_sessions) >= MAX_SESSIONS:
                            await self._http_error(writer, 503, "MCP session capacity reached", 1)
                            return
                        new_sid = secrets.token_urlsafe(24)
                        http_session = MCPSession(new_sid, auth_user, credential=token, transport="http", flavor=req_flavor)
                        self.http_sessions[new_sid] = http_session
                    elif incoming_sid:
                        http_session = self.http_sessions.get(incoming_sid)
                        if not http_session or http_session.is_closed or getattr(http_session, "flavor", "standard") != req_flavor:
                            await self._http_error(writer, 404, "Invalid or expired MCP session")
                            return
                        if (http_session.credential and token
                                and not hmac.compare_digest(token.encode(), http_session.credential.encode())):
                            await self._http_error(writer, 401, "Credential does not match MCP session")
                            return
                        http_session.auth_user = auth_user
                        http_session.touch()
                    else:
                        # 兼容无状态单次 Streamable HTTP 调用
                        http_session = MCPSession("", auth_user, credential=token, transport="http", flavor=req_flavor)

                    req_proto = (headers.get("mcp-protocol-version", "") or "").strip()
                    if req_proto in SUPPORTED_PROTOCOL_VERSIONS and rpc_method != "initialize":
                        http_session.protocol_version = req_proto

                    # JSON-RPC 通知报文（仅 notifications/* 且无有效 id）直接返回 202 Accepted，不进入阻塞线程池
                    if is_notification:
                        resp_headers = {"MCP-Protocol-Version": http_session.protocol_version}
                        if http_session.session_id:
                            resp_headers["Mcp-Session-Id"] = http_session.session_id
                        await self._http_empty(writer, 202, "Accepted", extra_headers=resp_headers)
                        return

                    if self.pending_count >= MAX_PENDING_RPC or http_session.pending_count >= MAX_SESSION_RPC:
                        await self._http_error(writer, 429, "MCP requests are still processing", 1)
                        return

                    self.pending_count += 1
                    http_session.pending_count += 1
                    reserved_session = http_session
                    curr_task = asyncio.current_task()
                    if curr_task is not None:
                        self._inflight_http_tasks.add(curr_task)
                        tracked_http_task = curr_task
                    quota_checked = False
                    policy = None
                    if rpc_method == "tools/call":
                        raw_tool_name = req_json.get("params", {}).get("name", "")
                        try:
                            policy = await self._run_blocking(load_mcp_policy, self._dispatch_enabled)
                            await self._run_blocking(consume_mcp_quota, auth_user, policy)
                            quota_checked = True
                        except MCPRequestError as error:
                            arguments = req_json.get("params", {}).get("arguments", {})
                            audit_tool_name, target = self._extract_audit_meta(
                                raw_tool_name, arguments, flavor=req_flavor
                            )
                            if error.audit:
                                await self._schedule_audit_log(
                                    auth_user, audit_tool_name, target, arguments,
                                    {"status": "denied", "message": str(error)}, True, 0
                                )
                            await self._http_error(writer, error.status, str(error), error.retry_after)
                            return

                    http_session.touch()
                    try:
                        res = await self.handle_jsonrpc(
                            req_json, http_session, quota_checked=quota_checked, user_info=auth_user, policy=policy
                        )
                    except MCPRequestError as error:
                        await self._http_error(writer, error.status, str(error), error.retry_after)
                        return
                    resp_headers = {"MCP-Protocol-Version": http_session.protocol_version}
                    if http_session.session_id:
                        resp_headers["Mcp-Session-Id"] = http_session.session_id
                    if res is None:
                        await self._http_empty(writer, 202, "Accepted", extra_headers=resp_headers)
                    else:
                        await self._http_json(writer, 200, res, extra_headers=resp_headers)
                    return

                await self._http_error(
                    writer,
                    405,
                    f"Method {method} not allowed",
                    extra_headers={"Allow": "POST, DELETE"},
                )
                return

            # ==================== 路由 1: GET /sse 或 /mcp/sse (建立 SSE 长连接) ====================
            if method == "GET" and path in ("/sse", "/mcp/sse"):
                self._prune_http_sessions()
                if len(self.sessions) + len(self.http_sessions) >= MAX_SESSIONS:
                    await self._http_error(writer, 503, 'MCP session capacity reached', 1)
                    return
                session_id = secrets.token_urlsafe(24)
                sse_session = MCPSession(session_id, auth_user, credential=token)
                self.sessions[session_id] = sse_session
                logger.info(f"SSE Client connected: session={session_id}, user={auth_user.get('username')}, peer={peer_name}")

                # 构造响应头 (严格按照 SSE 规范要求设置长连接与防缓冲)
                header_resp = (
                    "HTTP/1.1 200 OK\r\n"
                    "Content-Type: text/event-stream; charset=utf-8\r\n"
                    "Cache-Control: no-cache, no-transform\r\n"
                    "Connection: keep-alive\r\n"
                    "X-Accel-Buffering: no\r\n"
                    "\r\n"
                )
                writer.write(header_resp.encode("utf-8"))
                await writer.drain()

                # 推送初始化 endpoint 事件（告知 Agent 后续上行消息的 URL）
                # 兼容反代路径与直连路径
                endpoint_url = f"/mcp/message?sessionId={session_id}"
                endpoint_event = f"event: endpoint\r\ndata: {endpoint_url}\r\n\r\n"
                writer.write(endpoint_event.encode("utf-8"))
                await writer.drain()

                # 事件循环：并发分发队列事件与即时断开探测
                async def _send_events():
                    while not sse_session.is_closed:
                        try:
                            event_data = await asyncio.wait_for(sse_session.queue.get(), timeout=15.0)
                            msg_str = json.dumps(event_data, ensure_ascii=False)
                            sse_block = f"event: message\r\ndata: {msg_str}\r\n\r\n"
                            writer.write(sse_block.encode("utf-8"))
                            await writer.drain()
                        except asyncio.TimeoutError:
                            if sse_session.is_closed:
                                break
                            if not await self._run_blocking(self.authenticate_token, sse_session.credential):
                                sse_session.close()
                                break
                            writer.write(b": keepalive\r\n\r\n")
                            await writer.drain()

                async def _watch_disconnect():
                    try:
                        while not sse_session.is_closed:
                            data = await reader.read(1024)
                            if not data:
                                break
                    except Exception:
                        pass
                    finally:
                        sse_session.close()

                send_task = asyncio.create_task(_send_events())
                watch_task = asyncio.create_task(_watch_disconnect())
                close_task = asyncio.create_task(sse_session._closed_event.wait())
                try:
                    await asyncio.wait(
                        [send_task, watch_task, close_task],
                        return_when=asyncio.FIRST_COMPLETED
                    )
                except Exception:
                    pass
                finally:
                    sse_session.close()
                    send_task.cancel()
                    watch_task.cancel()
                    close_task.cancel()
                    await asyncio.gather(send_task, watch_task, close_task, return_exceptions=True)
                    self.sessions.pop(session_id, None)
                    logger.info(f"SSE Client disconnected: session={session_id}")
                    try:
                        writer.close()
                        await writer.wait_closed()
                    except Exception:
                        pass
                return

            # ==================== 路由 2: POST /message 或 /mcp/message (上行消息处理) ====================
            elif method == "POST" and path in ("/message", "/mcp/message"):
                sid = ""
                if "sessionid" in query_params:
                    sid = query_params["sessionid"][0]
                elif "sessionId" in query_params:
                    sid = query_params["sessionId"][0]
                elif "x-session-id" in headers:
                    sid = headers["x-session-id"]

                session = self.sessions.get(sid)
                if not session or session.is_closed:
                    err_resp = json.dumps({"error": "SessionNotFound", "message": f"Session '{sid}' expired or not found"}, ensure_ascii=False)
                    writer.write(
                        f"HTTP/1.1 404 Not Found\r\n"
                        f"Content-Type: application/json; charset=utf-8\r\n"
                        f"Content-Length: {len(err_resp.encode('utf-8'))}\r\n"
                        f"Connection: close\r\n\r\n{err_resp}".encode("utf-8")
                    )
                    await writer.drain()
                    writer.close()
                    await writer.wait_closed()
                    return

                # 读取 Body（兼容 Content-Length 与 Transfer-Encoding: chunked）
                body_bytes, read_err = await self._read_http_body(reader, headers)
                if read_err:
                    await self._http_error(writer, 400, read_err)
                    return
                try:
                    req_json = json.loads(body_bytes.decode("utf-8"))
                except Exception:
                    await self._http_json(
                        writer,
                        400,
                        {"jsonrpc": "2.0", "error": {"code": -32700, "message": "Parse error"}},
                    )
                    return

                req_json, valid_rpc = self._normalize_jsonrpc_request(req_json)
                if not valid_rpc:
                    await self._http_error(writer, 400, 'Invalid JSON-RPC request')
                    return
                if self.pending_count >= MAX_PENDING_RPC or session.pending_count >= MAX_SESSION_RPC:
                    await self._http_error(writer, 429, 'MCP requests are still processing', 1)
                    return
                # Reserve synchronously before quota/database awaits; otherwise
                # concurrent posts can all observe spare capacity at once.
                self.pending_count += 1
                session.pending_count += 1
                reserved_session = session
                quota_checked = False
                policy = None
                if req_json.get('method') == 'tools/call':
                    raw_tool_name = req_json.get('params', {}).get('name', '')
                    sess_flavor = getattr(session, 'flavor', 'standard')
                    try:
                        policy = await self._run_blocking(load_mcp_policy, self._dispatch_enabled)
                        await self._run_blocking(consume_mcp_quota, auth_user, policy)
                        if sess_flavor == 'scopesentry':
                            self._authorize_scopesentry_tool(auth_user, raw_tool_name, policy)
                        else:
                            authorize_tool(auth_user, raw_tool_name, policy)
                        quota_checked = True
                    except MCPRequestError as error:
                        arguments = req_json.get('params', {}).get('arguments', {})
                        audit_tool_name, target = self._extract_audit_meta(
                            raw_tool_name, arguments, flavor=sess_flavor
                        )
                        if error.audit:
                            await self._schedule_audit_log(auth_user, audit_tool_name, target, arguments,
                                {'status': 'denied', 'message': str(error)}, True, 0)
                        await self._http_error(writer, error.status, str(error), error.retry_after)
                        return

                session.touch()
                # 异步处理 JSON-RPC 逻辑并将结果推入该 session 的下行队列
                async def _dispatch_rpc():
                    try:
                        res = await self.handle_jsonrpc(req_json, session, quota_checked=quota_checked, user_info=auth_user, policy=policy)
                    except MCPRequestError as error:
                        res = {'jsonrpc': '2.0', 'id': req_json.get('id'),
                               'error': {'code': -32000, 'message': str(error), 'data': {'status': error.status}}}
                    except Exception:
                        logger.exception('MCP request processing failed')
                        res = {'jsonrpc': '2.0', 'id': req_json.get('id'),
                               'error': {'code': -32603, 'message': 'MCP request processing failed'}}
                    if res is not None and not session.is_closed:
                        try:
                            await asyncio.wait_for(session.queue.put(res), timeout=REPLY_QUEUE_TIMEOUT)
                        except asyncio.TimeoutError:
                            session.close()

                # Keep running work counted after disconnect: to_thread work
                # cannot be stopped by cancelling its asyncio waiter.
                pending = asyncio.create_task(_dispatch_rpc())
                self.pending.add(pending)
                session.pending.add(pending)
                def finished(task):
                    self.pending.discard(task)
                    session.pending.discard(task)
                    self.pending_count -= 1
                    session.pending_count -= 1
                pending.add_done_callback(finished)
                reserved_session = None
                # 立即向客户端返回 202 Accepted 确认投递，显式声明 Connection: close 规避 Go net/http 连接池复用 EOF
                await self._http_empty(writer, 202, "Accepted", body=b"Accepted")
                return

            # 未识别路由
            await self._http_empty(writer, 404, "Not Found")

        except Exception as ex:
            logger.error(f"Error handling request from {peer_name}: {ex}", exc_info=True)
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                pass
        finally:
            if tracked_http_task is not None:
                self._inflight_http_tasks.discard(tracked_http_task)
            if reserved_session is not None:
                self.pending_count -= 1
                reserved_session.pending_count -= 1

    async def start(self):
        """启动异步监听"""
        self._get_executor()
        self.server = await asyncio.start_server(self.handle_client, self.host, self.port)
        addr = self.server.sockets[0].getsockname()
        logger.info(
            f"ARL-Next Native MCP Server started on {addr[0]}:{addr[1]} "
            f"(thread_workers={self._thread_workers}, async_audit={self._async_audit_enabled})"
        )
        logger.info(f"Supported tools: {[t['name'] for t in self.get_supported_tools()]}")
        stop_event = asyncio.Event()
        loop = asyncio.get_running_loop()
        registered_signals = []

        def _request_shutdown(sig_name: str):
            if not stop_event.is_set():
                logger.info(f"Received {sig_name}, shutting down MCP server gracefully...")
                stop_event.set()

        for sig in (signal.SIGTERM, signal.SIGINT):
            try:
                loop.add_signal_handler(sig, _request_shutdown, sig.name)
                registered_signals.append(sig)
            except (NotImplementedError, RuntimeError, ValueError):
                pass

        # asyncio.start_server 默认 start_serving=True；避免取消 serve_forever() 在 Python 3.12+ 中
        # 触发无超时的 server.wait_closed()，防止活跃 SSE/空闲 TCP 连接在 SIGTERM 时死锁阻塞审计落盘。
        try:
            await stop_event.wait()
        finally:
            for sig in registered_signals:
                try:
                    loop.remove_signal_handler(sig)
                except (NotImplementedError, RuntimeError, ValueError):
                    pass
            if self.server is not None:
                self.server.close()
            for sess in list(self.sessions.values()):
                sess.close()
            for sess in list(self.http_sessions.values()):
                sess.close()
            inflight_tasks = list(self.pending | self._inflight_http_tasks)
            if inflight_tasks:
                try:
                    await asyncio.wait_for(
                        asyncio.gather(*inflight_tasks, return_exceptions=True),
                        timeout=4.0,
                    )
                except asyncio.TimeoutError:
                    remaining = len(self.pending | self._inflight_http_tasks)
                    logger.warning(f"Timed out waiting for {remaining} pending RPC task(s)")
            try:
                await asyncio.wait_for(self.flush_audit_logs(), timeout=4.0)
            except asyncio.TimeoutError:
                logger.warning(f"Timed out flushing {len(self._audit_tasks)} pending audit log(s)")
            if self.server is not None:
                close_clients = getattr(self.server, "close_clients", None)
                if callable(close_clients):
                    close_clients()
                try:
                    await asyncio.wait_for(self.server.wait_closed(), timeout=1.5)
                except asyncio.TimeoutError:
                    abort_clients = getattr(self.server, "abort_clients", None)
                    if callable(abort_clients):
                        abort_clients()
                self.server = None
            self.close_executor()


def main():
    import argparse
    parser = argparse.ArgumentParser(description="ARL-Next Native Asynchronous MCP SSE Server")
    parser.add_argument("--host", default="0.0.0.0", help="Host to bind (default: 0.0.0.0)")
    parser.add_argument("--port", type=int, default=5005, help="Port to bind (default: 5005)")
    args = parser.parse_args()

    server = MCPServer(host=args.host, port=args.port)
    try:
        asyncio.run(server.start())
    except KeyboardInterrupt:
        logger.info("Server terminated by user.")


if __name__ == "__main__":
    main()
