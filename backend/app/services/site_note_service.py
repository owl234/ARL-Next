"""站点时间线笔记核心服务：URL 标准化、CRUD、批量追加、列表富化、筛选与导出格式化。"""
import re
from collections import defaultdict
from datetime import datetime
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple
from urllib.parse import urlsplit

from bson import ObjectId

SITE_NOTE_COLLECTION = "site_note"
MAX_NOTE_LENGTH = 2000
MAX_BATCH_SITES = 500
DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 200
LATEST_NOTE_PREVIEW_LENGTH = 200
EXCEL_CELL_MAX_LENGTH = 30000
MCP_PROFILE_MAX_NOTES = 10
MCP_NOTE_TEXT_MAX_LENGTH = 500
VALID_SOURCE_TYPES = {"asset_site", "site", "chain", "batch"}

_ILLEGAL_XML_RE = re.compile(r"[\000-\010]|[\013-\014]|[\016-\037]")
_DEFAULT_PORTS = {"http": 80, "https": 443}


def _get_db(db_getter: Optional[Callable] = None):
    if callable(db_getter):
        return db_getter
    from app import utils
    return utils.conn_db


def _now_dt() -> datetime:
    return datetime.now().replace(microsecond=0)


def _format_dt(value: Any) -> str:
    if value is None or value == "":
        return ""
    if isinstance(value, datetime):
        dt = value.astimezone().replace(tzinfo=None) if value.tzinfo is not None else value
        return dt.replace(microsecond=0).strftime("%Y-%m-%d %H:%M:%S")
    return str(value)


def normalize_site_key(raw_url: Any) -> str:
    """将站点 URL 标准化为全局共享主键：区分协议、小写主机、去默认端口与根尾斜杠。"""
    if not isinstance(raw_url, str):
        return ""
    text = raw_url.strip()
    if not text:
        return ""

    try:
        parsed = urlsplit(text)
    except ValueError:
        return text.rstrip("/").lower()

    scheme = (parsed.scheme or "").lower()
    if scheme in _DEFAULT_PORTS and parsed.hostname:
        host = parsed.hostname.lower()
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        try:
            port = parsed.port
        except ValueError:
            port = None
        if port is not None and port != _DEFAULT_PORTS[scheme]:
            netloc = f"{host}:{port}"
        else:
            netloc = host

        path = parsed.path or ""
        if path == "/":
            path = ""
        elif path.endswith("/"):
            path = path.rstrip("/")

        query = f"?{parsed.query}" if parsed.query else ""
        return f"{scheme}://{netloc}{path}{query}"

    return text.rstrip("/").lower()


def build_site_lookup_variants(site_key: str, raw_sites: Optional[Iterable[str]] = None) -> List[str]:
    """基于标准化 site_key 与历史原始写法，构造用于命中 site/asset_site 索引的等价 URL 列表。"""
    variants: List[str] = []
    seen = set()

    def _add(val: Any):
        if isinstance(val, str):
            cleaned = val.strip()
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                variants.append(cleaned)

    if site_key:
        _add(site_key)
        try:
            parsed = urlsplit(site_key)
        except ValueError:
            parsed = None

        if parsed and parsed.scheme in _DEFAULT_PORTS and parsed.hostname:
            scheme = parsed.scheme.lower()
            host = parsed.hostname.lower()
            if ":" in host and not host.startswith("["):
                host = f"[{host}]"
            try:
                port = parsed.port
            except ValueError:
                port = None
            path = parsed.path or ""
            query = f"?{parsed.query}" if parsed.query else ""

            if not query:
                _add(f"{site_key}/")

            if port is None:
                default_port = _DEFAULT_PORTS[scheme]
                with_port = f"{scheme}://{host}:{default_port}{path}{query}"
                _add(with_port)
                if not query:
                    _add(f"{with_port}/")

    if raw_sites:
        for raw in raw_sites:
            if not isinstance(raw, str):
                continue
            cleaned = raw.strip()
            if not cleaned:
                continue
            _add(cleaned)
            if "?" not in cleaned:
                if cleaned.endswith("/"):
                    _add(cleaned.rstrip("/"))
                else:
                    _add(f"{cleaned}/")

    return variants


def validate_note_content(raw_content: Any) -> str:
    """校验并清洗笔记正文，统一换行并强制非空及字数上限。"""
    if not isinstance(raw_content, str):
        raise ValueError("笔记内容必须为字符串")
    normalized = raw_content.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not normalized:
        raise ValueError("笔记内容不能为空")
    if len(normalized) > MAX_NOTE_LENGTH:
        raise ValueError(f"笔记内容不能超过 {MAX_NOTE_LENGTH} 个字符")
    return normalized


def parse_has_note_param(raw_val: Any) -> Optional[bool]:
    """严格解析 has_note 查询参数，防止非法值静默退化。"""
    if raw_val is None:
        return None
    if isinstance(raw_val, bool):
        return raw_val
    text = str(raw_val).strip().lower()
    if not text:
        return None
    if text in ("true", "1", "yes"):
        return True
    if text in ("false", "0", "no"):
        return False
    raise ValueError("has_note 参数仅支持 true 或 false")


def resolve_current_actor() -> str:
    """解析当前请求对应的操作账号；未开启认证或非请求上下文时回退为 system。"""
    try:
        from app.utils.user import user_login_header

        info = user_login_header()
        if isinstance(info, dict) and info.get("username"):
            return str(info["username"]).strip() or "system"
    except Exception:
        pass
    return "system"


def resolve_source_context(
    source_type: Any = "",
    scope_id: Any = "",
    task_id: Any = "",
    db_getter: Optional[Callable] = None,
) -> Dict[str, str]:
    """校验并反查笔记写入时的来源上下文（资产组/任务名称由服务端可信补齐）。"""
    db = _get_db(db_getter)
    src = str(source_type or "").strip().lower()
    if src not in VALID_SOURCE_TYPES:
        src = ""

    clean_scope_id = str(scope_id or "").strip()
    scope_name = ""
    if clean_scope_id and ObjectId.is_valid(clean_scope_id):
        try:
            doc = db("asset_scope").find_one({"_id": ObjectId(clean_scope_id)}, {"name": 1})
            if doc and doc.get("name"):
                scope_name = str(doc["name"])
        except Exception:
            scope_name = ""
    else:
        clean_scope_id = ""

    clean_task_id = str(task_id or "").strip()
    task_name = ""
    if clean_task_id and ObjectId.is_valid(clean_task_id):
        try:
            doc = db("task").find_one({"_id": ObjectId(clean_task_id)}, {"name": 1})
            if doc and doc.get("name"):
                task_name = str(doc["name"])
        except Exception:
            task_name = ""
    else:
        clean_task_id = ""

    return {
        "source_type": src,
        "scope_id": clean_scope_id,
        "scope_name": scope_name,
        "task_id": clean_task_id,
        "task_name": task_name,
    }


def _truncate_preview(content: str, limit: int = LATEST_NOTE_PREVIEW_LENGTH) -> str:
    if not content:
        return ""
    if len(content) <= limit:
        return content
    return content[:limit].rstrip() + "..."


def empty_note_summary(site_key: str = "") -> Dict[str, Any]:
    return {
        "site_key": site_key,
        "note_count": 0,
        "latest_note": "",
        "latest_note_at": "",
        "latest_note_by": "",
    }


def serialize_note_doc(doc: Dict[str, Any]) -> Dict[str, Any]:
    created_at = _format_dt(doc.get("created_at"))
    updated_at = _format_dt(doc.get("updated_at")) or created_at
    is_edited = bool(doc.get("is_edited")) or (bool(created_at) and bool(updated_at) and updated_at != created_at)
    return {
        "_id": str(doc.get("_id", "")),
        "site_key": doc.get("site_key") or "",
        "site_raw": doc.get("site_raw") or doc.get("site_key") or "",
        "content": doc.get("content") or "",
        "created_at": created_at,
        "updated_at": updated_at,
        "is_edited": is_edited,
        "created_by": doc.get("created_by") or "system",
        "updated_by": doc.get("updated_by") or doc.get("created_by") or "system",
        "source_type": doc.get("source_type") or "",
        "scope_id": doc.get("scope_id") or "",
        "scope_name": doc.get("scope_name") or "",
        "task_id": doc.get("task_id") or "",
        "task_name": doc.get("task_name") or "",
    }


def _run_aggregate(col, pipeline: List[Dict[str, Any]]):
    try:
        return col.aggregate(pipeline, allowDiskUse=True)
    except TypeError:
        return col.aggregate(pipeline)


def get_site_note_summaries_map(
    site_keys: Iterable[str],
    db_getter: Optional[Callable] = None,
) -> Dict[str, Dict[str, Any]]:
    """单次聚合查询批量获取一组 site_key 的笔记摘要。"""
    clean_keys = list(dict.fromkeys(k for k in site_keys if isinstance(k, str) and k))
    if not clean_keys:
        return {}

    db = _get_db(db_getter)
    pipeline = [
        {"$match": {"site_key": {"$in": clean_keys}}},
        {"$sort": {"created_at": -1, "_id": -1}},
        {
            "$group": {
                "_id": "$site_key",
                "note_count": {"$sum": 1},
                "latest_note": {"$first": "$content"},
                "latest_note_at": {"$first": "$created_at"},
                "latest_note_by": {"$first": "$created_by"},
            }
        },
    ]

    result: Dict[str, Dict[str, Any]] = {}
    for row in _run_aggregate(db(SITE_NOTE_COLLECTION), pipeline):
        key = row.get("_id")
        if not key:
            continue
        raw_latest = str(row.get("latest_note") or "")
        result[key] = {
            "site_key": key,
            "note_count": int(row.get("note_count") or 0),
            "latest_note": _truncate_preview(raw_latest, LATEST_NOTE_PREVIEW_LENGTH),
            "latest_note_at": _format_dt(row.get("latest_note_at")),
            "latest_note_by": str(row.get("latest_note_by") or "system"),
        }
    return result


def get_site_note_summary(site_key: str, db_getter: Optional[Callable] = None) -> Dict[str, Any]:
    if not site_key:
        return empty_note_summary("")
    return get_site_note_summaries_map([site_key], db_getter=db_getter).get(
        site_key, empty_note_summary(site_key)
    )


def get_site_notes_map(
    site_keys: Iterable[str],
    max_per_site: Optional[int] = None,
    db_getter: Optional[Callable] = None,
) -> Dict[str, List[Dict[str, Any]]]:
    """批量拉取多个站点的笔记时间线（按时间倒序）。"""
    clean_keys = list(dict.fromkeys(k for k in site_keys if isinstance(k, str) and k))
    if not clean_keys:
        return {}

    db = _get_db(db_getter)
    grouped: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    cursor = db(SITE_NOTE_COLLECTION).find({"site_key": {"$in": clean_keys}})
    if hasattr(cursor, "sort"):
        docs = cursor.sort([("created_at", -1), ("_id", -1)])
    else:
        docs = sorted(
            list(cursor),
            key=lambda d: (_format_dt(d.get("created_at")), str(d.get("_id", ""))),
            reverse=True,
        )
    for doc in docs:
        key = doc.get("site_key")
        if not key:
            continue
        if max_per_site is not None and len(grouped[key]) >= max_per_site:
            continue
        grouped[key].append(serialize_note_doc(doc))
    return dict(grouped)


def list_site_notes(
    site: str,
    page: int = 1,
    size: int = DEFAULT_PAGE_SIZE,
    db_getter: Optional[Callable] = None,
) -> Dict[str, Any]:
    site_key = normalize_site_key(site)
    if not site_key:
        raise ValueError("site 参数不能为空")

    page = max(1, int(page or 1))
    size = max(1, min(MAX_PAGE_SIZE, int(size or DEFAULT_PAGE_SIZE)))

    db = _get_db(db_getter)
    col = db(SITE_NOTE_COLLECTION)
    query = {"site_key": site_key}
    total = col.count_documents(query)
    cursor = col.find(query).sort([("created_at", -1), ("_id", -1)]).skip((page - 1) * size).limit(size)
    items = [serialize_note_doc(doc) for doc in cursor]
    summary = get_site_note_summary(site_key, db_getter=db_getter)
    return {
        "site_key": site_key,
        "page": page,
        "size": size,
        "total": total,
        "items": items,
        "summary": summary,
    }


def add_site_note(
    site: str,
    content: str,
    source_type: str = "",
    scope_id: str = "",
    task_id: str = "",
    actor: str = "",
    db_getter: Optional[Callable] = None,
) -> Dict[str, Any]:
    site_raw = (site or "").strip() if isinstance(site, str) else ""
    site_key = normalize_site_key(site_raw)
    if not site_key:
        raise ValueError("站点 URL 不能为空")

    clean_content = validate_note_content(content)
    operator = (actor or "").strip() or resolve_current_actor()
    ctx = resolve_source_context(source_type=source_type, scope_id=scope_id, task_id=task_id, db_getter=db_getter)
    now = _now_dt()

    doc = {
        "site_key": site_key,
        "site_raw": site_raw,
        "content": clean_content,
        "created_at": now,
        "updated_at": now,
        "is_edited": False,
        "created_by": operator,
        "updated_by": operator,
        **ctx,
    }

    db = _get_db(db_getter)
    res = db(SITE_NOTE_COLLECTION).insert_one(doc)
    doc["_id"] = res.inserted_id
    summary = get_site_note_summary(site_key, db_getter=db_getter)
    return {
        "item": serialize_note_doc(doc),
        "summary": summary,
    }


def update_site_note(
    note_id: str,
    content: str,
    actor: str = "",
    db_getter: Optional[Callable] = None,
) -> Optional[Dict[str, Any]]:
    raw_id = (note_id or "").strip() if isinstance(note_id, str) else ""
    if not raw_id or not ObjectId.is_valid(raw_id):
        raise ValueError("无效的笔记 _id")

    clean_content = validate_note_content(content)
    operator = (actor or "").strip() or resolve_current_actor()
    now = _now_dt()

    db = _get_db(db_getter)
    col = db(SITE_NOTE_COLLECTION)
    oid = ObjectId(raw_id)
    existing = col.find_one({"_id": oid})
    if not existing:
        return None

    col.update_one(
        {"_id": oid},
        {
            "$set": {
                "content": clean_content,
                "updated_at": now,
                "updated_by": operator,
                "is_edited": True,
            }
        },
    )
    updated_doc = col.find_one({"_id": oid}) or {
        **existing,
        "content": clean_content,
        "updated_at": now,
        "updated_by": operator,
        "is_edited": True,
    }
    site_key = updated_doc.get("site_key") or ""
    summary = get_site_note_summary(site_key, db_getter=db_getter)
    return {
        "item": serialize_note_doc(updated_doc),
        "summary": summary,
    }


def delete_site_note(
    note_id: str,
    db_getter: Optional[Callable] = None,
) -> Optional[Dict[str, Any]]:
    raw_id = (note_id or "").strip() if isinstance(note_id, str) else ""
    if not raw_id or not ObjectId.is_valid(raw_id):
        raise ValueError("无效的笔记 _id")

    db = _get_db(db_getter)
    col = db(SITE_NOTE_COLLECTION)
    oid = ObjectId(raw_id)
    existing = col.find_one({"_id": oid})
    if not existing:
        return None

    col.delete_one({"_id": oid})
    site_key = existing.get("site_key") or ""
    summary = get_site_note_summary(site_key, db_getter=db_getter)
    return {
        "deleted_id": raw_id,
        "site_key": site_key,
        "summary": summary,
    }


def batch_add_site_notes(
    sites: Any,
    content: str,
    source_type: str = "batch",
    scope_id: str = "",
    task_id: str = "",
    actor: str = "",
    db_getter: Optional[Callable] = None,
) -> Dict[str, Any]:
    if not isinstance(sites, list) or not sites:
        raise ValueError("请提供至少一个有效的站点 URL")

    clean_content = validate_note_content(content)

    # 按标准化 site_key 去重，避免同一站点在跨页/多任务选区中被重复写入多条
    dedup_pairs: List[Tuple[str, str]] = []
    seen_keys = set()
    for raw in sites:
        if not isinstance(raw, str):
            continue
        raw_clean = raw.strip()
        key = normalize_site_key(raw_clean)
        if not key or key in seen_keys:
            continue
        seen_keys.add(key)
        dedup_pairs.append((key, raw_clean))

    if not dedup_pairs:
        raise ValueError("请提供至少一个有效的站点 URL")
    if len(dedup_pairs) > MAX_BATCH_SITES:
        raise ValueError(f"单次最多批量为 {MAX_BATCH_SITES} 个站点追加笔记")

    operator = (actor or "").strip() or resolve_current_actor()
    ctx = resolve_source_context(
        source_type=source_type or "batch",
        scope_id=scope_id,
        task_id=task_id,
        db_getter=db_getter,
    )
    if not ctx["source_type"]:
        ctx["source_type"] = "batch"
    now = _now_dt()

    docs = [
        {
            "site_key": key,
            "site_raw": raw_clean,
            "content": clean_content,
            "created_at": now,
            "updated_at": now,
            "is_edited": False,
            "created_by": operator,
            "updated_by": operator,
            **ctx,
        }
        for key, raw_clean in dedup_pairs
    ]

    db = _get_db(db_getter)
    db(SITE_NOTE_COLLECTION).insert_many(docs, ordered=False)
    site_keys = [key for key, _ in dedup_pairs]
    summaries = get_site_note_summaries_map(site_keys, db_getter=db_getter)
    return {
        "count": len(site_keys),
        "site_keys": site_keys,
        "summaries": summaries,
    }


def enrich_site_items_with_notes(
    items: List[Dict[str, Any]],
    include_notes_limit: int = 0,
    db_getter: Optional[Callable] = None,
) -> List[Dict[str, Any]]:
    """为 site / asset_site 列表记录批量补齐笔记摘要（可选附带最近 N 条完整时间线）。"""
    if not items:
        return items

    item_keys: List[Tuple[Dict[str, Any], str]] = []
    unique_keys: List[str] = []
    seen = set()

    for item in items:
        if not isinstance(item, dict):
            continue
        raw_site = item.get("site") or item.get("url") or ""
        key = normalize_site_key(raw_site)
        item_keys.append((item, key))
        if key and key not in seen:
            seen.add(key)
            unique_keys.append(key)

    summary_map = get_site_note_summaries_map(unique_keys, db_getter=db_getter) if unique_keys else {}
    notes_map = (
        get_site_notes_map(unique_keys, max_per_site=include_notes_limit, db_getter=db_getter)
        if (unique_keys and include_notes_limit > 0)
        else {}
    )

    for item, key in item_keys:
        summary = summary_map.get(key) or empty_note_summary(key)
        item["site_key"] = key
        item["note_count"] = summary["note_count"]
        item["latest_note"] = summary["latest_note"]
        item["latest_note_at"] = summary["latest_note_at"]
        item["latest_note_by"] = summary["latest_note_by"]
        if include_notes_limit > 0:
            item["notes"] = notes_map.get(key, [])

    return items


def _collect_matching_site_variants(
    note_query: Dict[str, Any],
    db_getter: Optional[Callable] = None,
) -> List[str]:
    """根据 site_note 过滤条件收集所有命中的标准化及原始站点 URL 变体。"""
    db = _get_db(db_getter)
    raw_by_key: Dict[str, set] = defaultdict(set)
    cursor = db(SITE_NOTE_COLLECTION).find(note_query, {"_id": 0, "site_key": 1, "site_raw": 1})
    for doc in cursor:
        key = doc.get("site_key") or ""
        raw = doc.get("site_raw") or ""
        if not key and raw:
            key = normalize_site_key(raw)
        if not key:
            continue
        raw_by_key[key].add(raw or key)

    if not raw_by_key:
        return []

    candidates: List[str] = []
    seen = set()
    for key, raws in raw_by_key.items():
        for variant in build_site_lookup_variants(key, raws):
            if variant not in seen:
                seen.add(variant)
                candidates.append(variant)
    return candidates


def _merge_site_condition(query: Dict[str, Any], site_cond: Dict[str, Any]) -> Dict[str, Any]:
    """安全将站点笔记条件合并到已有 MongoDB 查询字典，避免覆盖已有 site 筛选条件。"""
    if "site" not in query:
        query["site"] = site_cond
        return query
    existing_site = query.pop("site")
    and_list = query.setdefault("$and", [])
    and_list.append({"site": existing_site})
    and_list.append({"site": site_cond})
    return query


def apply_note_filter_to_site_query(
    query: Dict[str, Any],
    has_note: Any = None,
    note_keyword: Any = None,
    db_getter: Optional[Callable] = None,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """将 has_note 与 note 关键词筛选条件翻译并合并进 site/asset_site MongoDB 查询。"""
    parsed_has_note = parse_has_note_param(has_note)
    keyword = note_keyword.strip() if isinstance(note_keyword, str) else ""

    public_meta: Dict[str, Any] = {}
    if parsed_has_note is not None:
        public_meta["has_note"] = parsed_has_note
    if keyword:
        public_meta["note"] = keyword

    if parsed_has_note is None and not keyword:
        return query, public_meta

    # 互斥条件：要求「无笔记」同时又要求「笔记包含某关键词」→ 必然为空结果
    if parsed_has_note is False and keyword:
        query["_id"] = {"$in": []}
        return query, public_meta

    if keyword:
        note_query = {"content": {"$regex": re.escape(keyword), "$options": "i"}}
        candidates = _collect_matching_site_variants(note_query, db_getter=db_getter)
        if not candidates:
            query["_id"] = {"$in": []}
            return query, public_meta
        _merge_site_condition(query, {"$in": candidates})
        return query, public_meta

    if parsed_has_note is True:
        candidates = _collect_matching_site_variants({}, db_getter=db_getter)
        if not candidates:
            query["_id"] = {"$in": []}
            return query, public_meta
        _merge_site_condition(query, {"$in": candidates})
        return query, public_meta

    # parsed_has_note is False（且无关键词）
    candidates = _collect_matching_site_variants({}, db_getter=db_getter)
    if candidates:
        _merge_site_condition(query, {"$nin": candidates})
    return query, public_meta


def sanitize_echo_query(query: Dict[str, Any], note_filter_meta: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """裁剪响应回显 query 中的大数组 $in/$nin 站点清单，避免 JSON 响应膨胀。"""
    if not note_filter_meta:
        return query
    cleaned = dict(query)

    def _is_large_site_list_clause(clause: Any) -> bool:
        if not isinstance(clause, dict):
            return False
        site_val = clause.get("site")
        if isinstance(site_val, dict):
            for op in ("$in", "$nin"):
                if isinstance(site_val.get(op), list):
                    return True
        return False

    if isinstance(cleaned.get("site"), dict) and any(
        isinstance(cleaned["site"].get(op), list) for op in ("$in", "$nin")
    ):
        cleaned.pop("site", None)

    if isinstance(cleaned.get("$and"), list):
        kept = [c for c in cleaned["$and"] if not _is_large_site_list_clause(c)]
        if kept:
            cleaned["$and"] = kept
        else:
            cleaned.pop("$and", None)

    if isinstance(cleaned.get("_id"), dict) and cleaned["_id"].get("$in") == []:
        cleaned.pop("_id", None)

    cleaned.update(note_filter_meta)
    return cleaned


def format_notes_for_excel(notes: List[Dict[str, Any]], max_length: int = EXCEL_CELL_MAX_LENGTH) -> str:
    """将站点时间线笔记格式化为适合 Excel 单元格展示的多行文本，清理非法控制字符并限长。"""
    if not notes:
        return ""
    lines: List[str] = []
    for entry in notes:
        ts = str(entry.get("created_at") or "")[:16]
        actor = str(entry.get("created_by") or "system")
        body = _ILLEGAL_XML_RE.sub("", str(entry.get("content") or "")).strip()
        if not body:
            continue
        header = f"[{ts} {actor}]" if ts else f"[{actor}]"
        lines.append(f"{header} {body}")
    joined = "\n".join(lines)
    if len(joined) > max_length:
        joined = joined[: max_length - 12].rstrip() + "\n...(已截断)"
    return joined


def format_notes_for_mcp_profile(
    notes: List[Dict[str, Any]],
    max_notes: int = MCP_PROFILE_MAX_NOTES,
    max_text_len: int = MCP_NOTE_TEXT_MAX_LENGTH,
) -> List[Dict[str, Any]]:
    """裁剪单站点笔记列表供 MCP 资产画像只读透出，收敛 Token 体积。"""
    out: List[Dict[str, Any]] = []
    for entry in (notes or [])[:max_notes]:
        content = str(entry.get("content") or "")
        if len(content) > max_text_len:
            content = content[:max_text_len].rstrip() + "..."
        item: Dict[str, Any] = {
            "content": content,
            "created_at": entry.get("created_at") or "",
            "created_by": entry.get("created_by") or "system",
        }
        if entry.get("is_edited"):
            item["updated_at"] = entry.get("updated_at") or ""
        if entry.get("scope_name"):
            item["scope_name"] = entry["scope_name"]
        elif entry.get("task_name"):
            item["task_name"] = entry["task_name"]
        out.append(item)
    return out
