# coding: utf-8
"""
ScopeSentry 兼容 MCP 协议适配层（专供 ARTEX「功能 → 资产同步」原生直连）
==========================================================================
挂载于独立端点 `/mcp/scopesentry`，实现 ARTEX `sync_scopesentry.go` 依赖的 4 项只读工具：
- `list_projects_data`: 映射 ARL-Next 资产组 (`asset_scope`)
- `get_project`: 返回资产组名称与纳管范围 (`scope_array`) 供 ARTEX 创建公司与范围归属
- `list_tasks`: 映射 ARL-Next 扫描任务 (`task`)
- `list_assets`: 按 `subdomain` / `asset`（HTTP 站点 + 非 HTTP 网络服务）/ `app`（关联企业 APP/小程序）分页导出

设计原则：
- 严格只读（校验 `asset:read` 权限，共享全局频控与审计日志）
- 与标准 11 工具 `/mcp` 端点物理隔离，不污染常规 Agent 工具集
- 按 `count_documents` + `skip/limit` 精准切片，大资产组（35K+ 站点）分页仍保持低延迟与低内存
"""

import re
from urllib.parse import urlparse

from bson import ObjectId

from app import utils
from app.mcp_asset import _safe_count

SCOPESENTRY_COMPAT_TOOL_NAMES = frozenset((
    "list_projects_data",
    "get_project",
    "list_tasks",
    "list_assets",
))

SCOPESENTRY_TOOL_DEFINITIONS = [
    {
        "name": "list_projects_data",
        "description": "分页列出 ARL-Next 资产组（映射为 ScopeSentry 项目列表），用于 ARTEX 资产同步按项目维度拉取。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "pageIndex": {"type": "integer", "minimum": 1, "default": 1},
                "pageSize": {"type": "integer", "minimum": 1, "maximum": 500, "default": 50},
                "search": {"type": "string", "default": ""},
            },
            "required": [],
        },
    },
    {
        "name": "get_project",
        "description": "获取指定 ARL-Next 资产组名称及换行分隔的目标范围列表，供 ARTEX 自动创建公司与归属范围。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {"type": "string", "description": "24 位 ARL-Next 资产组 ID (scope_id)"},
            },
            "required": ["id"],
        },
    },
    {
        "name": "list_tasks",
        "description": "分页列出 ARL-Next 扫描任务，用于 ARTEX 资产同步按任务维度拉取。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "pageIndex": {"type": "integer", "minimum": 1, "default": 1},
                "pageSize": {"type": "integer", "minimum": 1, "maximum": 500, "default": 50},
                "search": {"type": "string", "default": ""},
            },
            "required": [],
        },
    },
    {
        "name": "list_assets",
        "description": "按资产类型（subdomain / asset / app）及项目或任务过滤条件分页返回标准化资产记录。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "asset_type": {
                    "type": "string",
                    "enum": ["subdomain", "asset", "app"],
                    "default": "asset",
                },
                "pageIndex": {"type": "integer", "minimum": 1, "default": 1},
                "pageSize": {"type": "integer", "minimum": 1, "maximum": 500, "default": 100},
                "filter": {"type": "object"},
            },
            "required": ["asset_type"],
        },
    },
]

_HTTP_SERVICE_NAMES = frozenset(("http", "https", "HTTP", "HTTPS", "http-proxy", "ssl/http", "https-alt"))
_APP_QUERY_TYPES = ("app", "mapp", "wechat", "kapp")
_TASK_SUFFIX_RE = re.compile(r"\[([0-9a-fA-F]{24})\]\s*$")


def _bound_int(value, default: int, lower: int, upper: int) -> int:
    if isinstance(value, bool) or value in (None, ""):
        return default
    try:
        parsed = int(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return max(lower, min(upper, parsed))


def _str_list(value) -> list[str]:
    if isinstance(value, list):
        return [str(v).strip() for v in value if v is not None and str(v).strip()]
    if isinstance(value, str) and value.strip():
        return [value.strip()]
    return []


def _extract_scope_entries(scope_doc: dict) -> list[str]:
    entries = []
    seen = set()
    for field in ("scope_array", "domain_array", "ip_array"):
        vals = scope_doc.get(field)
        if isinstance(vals, list):
            for v in vals:
                s = str(v).strip()
                if s and s not in seen:
                    seen.add(s)
                    entries.append(s)
    if not entries and isinstance(scope_doc.get("scope"), str):
        for part in re.split(r"[\s,]+", scope_doc["scope"]):
            s = part.strip()
            if s and s not in seen:
                seen.add(s)
                entries.append(s)
    return entries


def _resolve_linked_icp_task_ids(scope_ids: list[str]) -> list[str]:
    if not scope_ids:
        return []
    tids = []
    seen = set()
    try:
        for doc in utils.conn_db("icp_task").find({"synced_scope_id": {"$in": scope_ids}}, {"_id": 1}):
            tid = str(doc.get("_id", ""))
            if tid and tid not in seen:
                seen.add(tid)
                tids.append(tid)
    except Exception:
        pass
    try:
        oids = [ObjectId(s) for s in scope_ids if ObjectId.is_valid(s)]
        if oids:
            for doc in utils.conn_db("asset_scope").find({"_id": {"$in": oids}}, {"synced_icp_task_id": 1}):
                tid = str(doc.get("synced_icp_task_id") or "").strip()
                if tid and tid not in seen:
                    seen.add(tid)
                    tids.append(tid)
    except Exception:
        pass
    return tids


def ss_list_projects_data(page_index: int = 1, page_size: int = 50, search: str = "") -> tuple[dict, bool]:
    page = _bound_int(page_index, 1, 1, 10000)
    size = _bound_int(page_size, 50, 1, 500)
    kw = str(search or "").strip()

    query = {}
    if kw:
        escaped = re.escape(kw)
        query = {
            "$or": [
                {"name": {"$regex": escaped, "$options": "i"}},
                {"group_name": {"$regex": escaped, "$options": "i"}},
                {"enterprise_name": {"$regex": escaped, "$options": "i"}},
                {"scope": {"$regex": escaped, "$options": "i"}},
            ]
        }

    skip = (page - 1) * size
    docs = list(utils.conn_db("asset_scope").find(query).sort("_id", -1).skip(skip).limit(size))

    projects = []
    tag_counts: dict[str, int] = {}
    for doc in docs:
        sid = str(doc.get("_id", ""))
        name = str(doc.get("name") or sid).strip()
        tag = str(doc.get("group_name") or doc.get("scope_type") or "").strip()
        site_cnt = int(_safe_count(utils.conn_db("asset_site"), {"scope_id": sid}, 0) or 0)
        dom_cnt = int(_safe_count(utils.conn_db("asset_domain"), {"scope_id": sid}, 0) or 0)
        svc_cnt = int(_safe_count(utils.conn_db("asset_service"), {"scope_id": sid}, 0) or 0)
        asset_count = site_cnt + dom_cnt + svc_cnt
        projects.append({
            "id": sid,
            "name": name,
            "logo": "",
            "AssetCount": asset_count,
            "tag": tag,
        })
        if tag:
            tag_counts[tag] = tag_counts.get(tag, 0) + 1

    return {"result": {"All": projects}, "tag": tag_counts}, False


def ss_get_project(project_id: str) -> tuple[dict, bool]:
    sid = str(project_id or "").strip()
    if not sid or len(sid) != 24 or not ObjectId.is_valid(sid):
        return {"status": "error", "message": "Invalid 24-character project id (scope_id)"}, True
    doc = utils.conn_db("asset_scope").find_one({"_id": ObjectId(sid)})
    if not doc:
        return {"status": "error", "message": f"Asset group {sid} not found"}, True
    name = str(doc.get("name") or doc.get("enterprise_name") or sid).strip()
    entries = _extract_scope_entries(doc)
    return {
        "id": sid,
        "name": name,
        "target": "\n".join(entries),
    }, False


def ss_list_tasks(page_index: int = 1, page_size: int = 50, search: str = "") -> tuple[dict, bool]:
    page = _bound_int(page_index, 1, 1, 10000)
    size = _bound_int(page_size, 50, 1, 500)
    kw = str(search or "").strip()

    query = {}
    if kw:
        escaped = re.escape(kw)
        query = {
            "$or": [
                {"name": {"$regex": escaped, "$options": "i"}},
                {"target": {"$regex": escaped, "$options": "i"}},
            ]
        }

    skip = (page - 1) * size
    proj = {"name": 1, "target": 1, "status": 1, "start_time": 1, "end_time": 1}
    docs = list(utils.conn_db("task").find(query, proj).sort("_id", -1).skip(skip).limit(size))

    # 若同页存在重名任务，则自动追加 [24位ID] 防止 ARTEX 按任务名回查时冲突
    name_counts: dict[str, int] = {}
    for doc in docs:
        raw_name = str(doc.get("name") or "").strip()
        name_counts[raw_name] = name_counts.get(raw_name, 0) + 1

    items = []
    for doc in docs:
        tid = str(doc.get("_id", ""))
        raw_name = str(doc.get("name") or tid).strip()
        display_name = f"{raw_name} [{tid}]" if name_counts.get(raw_name, 0) > 1 else raw_name
        status = str(doc.get("status") or "").strip().lower()
        progress = 100 if status == "done" else (0 if status in ("waiting", "error", "stop") else 50)
        items.append({
            "id": tid,
            "name": display_name,
            "progress": progress,
            "creatTime": str(doc.get("start_time") or ""),
            "endTime": str(doc.get("end_time") or ""),
        })

    return {"list": items}, False


def _resolve_task_ids_from_filter(raw_tasks: list[str]) -> list[str]:
    task_ids = []
    seen = set()
    task_coll = utils.conn_db("task")
    for raw in raw_tasks:
        token = str(raw or "").strip()
        if not token:
            continue
        # 1. 直接 24 位 ObjectId
        if len(token) == 24 and ObjectId.is_valid(token):
            if token not in seen:
                seen.add(token)
                task_ids.append(token)
            continue
        # 2. 带 [24位ID] 消歧后缀
        m = _TASK_SUFFIX_RE.search(token)
        if m and ObjectId.is_valid(m.group(1)):
            tid = m.group(1)
            if tid not in seen:
                seen.add(tid)
                task_ids.append(tid)
            continue
        # 3. 精确名称匹配最新任务
        doc = task_coll.find_one({"name": token}, {"_id": 1}, sort=[("_id", -1)])
        if doc and doc.get("_id"):
            tid = str(doc["_id"])
            if tid not in seen:
                seen.add(tid)
                task_ids.append(tid)
    return task_ids


def _format_subdomain(doc: dict) -> dict | None:
    host = str(doc.get("domain") or "").strip()
    if not host:
        return None
    record_vals = _str_list(doc.get("record")) or _str_list(doc.get("record_value"))
    ips = _str_list(doc.get("ips"))
    return {
        "host": host,
        "type": str(doc.get("type") or "").strip(),
        "value": record_vals,
        "ip": ips,
    }


def _format_site_as_asset(doc: dict) -> dict | None:
    url = str(doc.get("site") or "").strip()
    if not url:
        return None
    hostname = str(doc.get("hostname") or "").strip()
    port_str = ""
    try:
        parsed = urlparse(url)
        if not hostname and parsed.hostname:
            hostname = parsed.hostname
        if parsed.port:
            port_str = str(parsed.port)
        elif parsed.scheme == "https":
            port_str = "443"
        elif parsed.scheme == "http":
            port_str = "80"
    except Exception:
        pass

    products = []
    seen_fp = set()
    raw_finger = doc.get("finger")
    if isinstance(raw_finger, list):
        for f in raw_finger:
            fname = str(f.get("name") or "").strip() if isinstance(f, dict) else str(f or "").strip()
            if fname and fname not in seen_fp:
                seen_fp.add(fname)
                products.append(fname)

    status_val = doc.get("status")
    status_int = None
    if status_val is not None and not isinstance(status_val, bool):
        try:
            status_int = int(status_val)
        except (TypeError, ValueError):
            status_int = None

    fav = doc.get("favicon")
    icon = ""
    if isinstance(fav, dict) and fav.get("hash") is not None:
        icon = str(fav.get("hash"))

    item = {
        "domain": hostname,
        "ip": str(doc.get("ip") or "").strip(),
        "port": port_str,
        "service": "http",
        "url": url,
        "title": str(doc.get("title") or "").strip(),
        "products": products,
        "icon": icon,
    }
    if status_int is not None:
        item["status"] = status_int
    return item


def _format_service_as_asset(doc: dict) -> dict | None:
    srv_name = str(doc.get("service_name") or "").strip()
    if srv_name.lower() in _HTTP_SERVICE_NAMES:
        return None
    srv_info = doc.get("service_info")
    first_info = srv_info[0] if isinstance(srv_info, list) and srv_info and isinstance(srv_info[0], dict) else (
        srv_info if isinstance(srv_info, dict) else {}
    )
    ip = str(doc.get("ip") or first_info.get("ip") or "").strip()
    port = doc.get("port_id") or first_info.get("port_id") or doc.get("port")
    if not ip or port in (None, ""):
        return None
    product = str(doc.get("product") or first_info.get("product") or "").strip()
    version = str(doc.get("version") or first_info.get("version") or "").strip()
    service_label = srv_name or "unknown"
    if product:
        detail = f"{product} {version}".strip()
        if detail.lower() != service_label.lower():
            service_label = f"{service_label} ({detail})"
    return {
        "domain": "",
        "ip": ip,
        "port": str(port),
        "service": service_label,
        "url": "",
        "products": [product] if product else [],
    }


def _format_npoc_service_as_asset(doc: dict) -> dict | None:
    scheme = str(doc.get("scheme") or "").strip()
    if not scheme or scheme.lower() in _HTTP_SERVICE_NAMES:
        return None
    host = str(doc.get("host") or "").strip()
    port = doc.get("port")
    if not host or port in (None, ""):
        return None
    return {
        "domain": "",
        "ip": host,
        "port": str(port),
        "service": scheme,
        "url": "",
        "products": [],
    }


def _format_icp_app(doc: dict) -> dict | None:
    qt = str(doc.get("query_type") or "").strip().lower()
    if qt == "app":
        name = str(doc.get("name") or doc.get("filterName") or "").strip()
        category = str(doc.get("classes") or doc.get("type") or "APP").strip()
        description = str(doc.get("brief") or "").strip()[:300]
        icp = str(doc.get("serviceLicence") or doc.get("mainLicence") or "").strip()
    elif qt == "mapp":
        name = str(doc.get("serviceName") or doc.get("name") or "").strip()
        category = "微信小程序"
        description = ""
        icp = str(doc.get("serviceFilingNumber") or doc.get("serviceLicence") or "").strip()
    elif qt == "wechat":
        name = str(doc.get("title") or doc.get("publicNum") or "").strip()
        category = "微信公众号"
        description = str(doc.get("recommend") or "").strip()[:300]
        icp = ""
    elif qt == "kapp":
        name = str(doc.get("serviceName") or doc.get("name") or "").strip()
        category = str(doc.get("contentTypeName") or "快应用").strip()
        description = str(doc.get("companyName") or doc.get("unitName") or "").strip()[:300]
        icp = str(doc.get("serviceLicence") or doc.get("mainLicence") or "").strip()
    else:
        return None
    if not name:
        return None
    return {
        "name": name,
        "category": category,
        "description": description,
        "icp": icp,
    }


def _slice_across_sources(sources: list[tuple], skip: int, limit: int) -> list[dict]:
    """在多个有序集合上执行无全表加载的精确偏移分页切片。
    每项 source 为 (collection, query, projection, formatter)。"""
    results: list[dict] = []
    remaining_skip = max(0, skip)
    remaining_limit = max(0, limit)
    for coll, query, proj, formatter in sources:
        if remaining_limit <= 0:
            break
        total = int(_safe_count(coll, query, 0) or 0)
        if total <= 0:
            continue
        if remaining_skip >= total:
            remaining_skip -= total
            continue
        cursor = coll.find(query, proj) if proj else coll.find(query)
        rows = list(cursor.sort("_id", -1).skip(remaining_skip).limit(remaining_limit))
        remaining_skip = 0
        for row in rows:
            item = formatter(row)
            if item is not None:
                results.append(item)
        remaining_limit -= len(rows)
    return results


def ss_list_assets(
    asset_type: str = "asset",
    page_index: int = 1,
    page_size: int = 100,
    filter_obj: dict | None = None,
) -> tuple[dict, bool]:
    atype = str(asset_type or "asset").strip().lower()
    if atype not in ("subdomain", "asset", "app"):
        return {"status": "error", "message": f"Unsupported asset_type: {atype}"}, True

    page = _bound_int(page_index, 1, 1, 10000)
    size = _bound_int(page_size, 100, 1, 500)
    skip = (page - 1) * size
    flt = filter_obj if isinstance(filter_obj, dict) else {}

    raw_projects = _str_list(flt.get("project"))
    raw_tasks = _str_list(flt.get("task"))

    # 判断作用域：project -> asset_* (scope_id)；task -> 任务级集合 (task_id)
    if raw_projects:
        scope_ids = [s for s in raw_projects if len(s) == 24 and ObjectId.is_valid(s)]
        if not scope_ids:
            return {"list": []}, False
        base_filter = {"scope_id": scope_ids[0]} if len(scope_ids) == 1 else {"scope_id": {"$in": scope_ids}}
        prefix = "asset_"
        icp_task_ids = _resolve_linked_icp_task_ids(scope_ids)
    elif raw_tasks:
        task_ids = _resolve_task_ids_from_filter(raw_tasks)
        if not task_ids:
            return {"list": []}, False
        base_filter = {"task_id": task_ids[0]} if len(task_ids) == 1 else {"task_id": {"$in": task_ids}}
        prefix = ""
        icp_task_ids = []
    else:
        base_filter = {}
        prefix = "asset_"
        icp_task_ids = []

    if atype == "subdomain":
        dom_query = {**base_filter, "domain": {"$nin": ["", None]}}
        dom_proj = {"domain": 1, "type": 1, "record": 1, "record_value": 1, "ips": 1}
        items = _slice_across_sources(
            [(utils.conn_db(f"{prefix}domain"), dom_query, dom_proj, _format_subdomain)],
            skip,
            size,
        )
        return {"list": items}, False

    if atype == "asset":
        site_query = {**base_filter, "site": {"$nin": ["", None]}}
        site_proj = {"site": 1, "hostname": 1, "ip": 1, "title": 1, "status": 1, "finger": 1, "favicon.hash": 1}
        svc_query = {**base_filter, "service_name": {"$nin": list(_HTTP_SERVICE_NAMES)}}
        svc_proj = {"ip": 1, "port_id": 1, "port": 1, "service_name": 1, "product": 1, "version": 1, "service_info": 1}
        npoc_query = {
            **base_filter,
            "scheme": {"$nin": list(_HTTP_SERVICE_NAMES) + ["", None]},
            "host": {"$nin": ["", None]},
        }
        npoc_proj = {"host": 1, "port": 1, "scheme": 1}
        items = _slice_across_sources(
            [
                (utils.conn_db(f"{prefix}site"), site_query, site_proj, _format_site_as_asset),
                (utils.conn_db(f"{prefix}service"), svc_query, svc_proj, _format_service_as_asset),
                (utils.conn_db(f"{prefix}npoc_service"), npoc_query, npoc_proj, _format_npoc_service_as_asset),
            ],
            skip,
            size,
        )
        return {"list": items}, False

    # atype == "app"
    if not icp_task_ids:
        return {"list": []}, False
    app_query = {
        "task_id": icp_task_ids[0] if len(icp_task_ids) == 1 else {"$in": icp_task_ids},
        "query_type": {"$in": list(_APP_QUERY_TYPES)},
    }
    items = _slice_across_sources(
        [(utils.conn_db("icp_asset"), app_query, None, _format_icp_app)],
        skip,
        size,
    )
    return {"list": items}, False


def dispatch_scopesentry_tool(name: str, args: dict | None) -> tuple[dict, bool]:
    """分发 ScopeSentry 兼容只读 MCP 工具调用。"""
    params = args if isinstance(args, dict) else {}
    if name == "list_projects_data":
        return ss_list_projects_data(
            params.get("pageIndex", 1),
            params.get("pageSize", 50),
            params.get("search", ""),
        )
    if name == "get_project":
        return ss_get_project(params.get("id", ""))
    if name == "list_tasks":
        return ss_list_tasks(
            params.get("pageIndex", 1),
            params.get("pageSize", 50),
            params.get("search", ""),
        )
    if name == "list_assets":
        return ss_list_assets(
            params.get("asset_type", "asset"),
            params.get("pageIndex", 1),
            params.get("pageSize", 100),
            params.get("filter"),
        )
    return {"status": "error", "message": f"ScopeSentry compat tool '{name}' not found"}, True
