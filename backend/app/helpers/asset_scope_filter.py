"""资产组 / 集团多作用域查询解析与结果归属补齐公共工具。

供 13 张 asset_* 路由、/api/asset_overview/count 与 MCP 资产查询/鸟瞰共用，
确保跨资产组与按集团筛选的参数校验、空集团短路与 scope_name 补齐口径唯一。
"""

import re
from bson import ObjectId
from flask import has_request_context, request
from flask_restx import fields

from app import utils

MAX_SCOPE_IDS = 100
UNASSIGNED_GROUP_ID = "unassigned"
VALID_SCOPE_MODES = ("all", "managed", "group", "scope")


class ScopeFilterError(ValueError):
    """资产组/集团作用域参数非法或互斥错误（对应 HTTP 400）。"""


def is_valid_object_id_str(value) -> bool:
    return isinstance(value, str) and len(value) == 24 and ObjectId.is_valid(value)


def parse_scope_ids_param(raw_value, *, max_items: int = MAX_SCOPE_IDS) -> list[str]:
    """解析逗号/空白分隔字符串或列表形式的多个 24 位资产组 scope_id。"""
    if raw_value is None:
        return []
    if isinstance(raw_value, (list, tuple)):
        raw_tokens = []
        for item in raw_value:
            if item is None:
                continue
            if not isinstance(item, str):
                raise ScopeFilterError("scope_ids 中的每一项必须是 24 位资产组 ID")
            raw_tokens.extend(re.split(r"[\s,]+", item.strip()))
    elif isinstance(raw_value, str):
        stripped = raw_value.strip()
        if not stripped:
            return []
        if len(stripped) > 4000:
            raise ScopeFilterError(f"单次最多支持选择 {max_items} 个资产组")
        raw_tokens = re.split(r"[\s,]+", stripped)
    else:
        raise ScopeFilterError("scope_ids 必须是逗号分隔的 24 位资产组 ID 字符串或列表")

    cleaned = []
    seen = set()
    for token in raw_tokens:
        tok = token.strip()
        if not tok:
            continue
        if not is_valid_object_id_str(tok):
            raise ScopeFilterError(f"无效的资产组 ID: {tok}")
        if tok not in seen:
            seen.add(tok)
            cleaned.append(tok)

    if not cleaned:
        raise ScopeFilterError("请提供至少一个有效的 24 位资产组 ID")
    if len(cleaned) > max_items:
        raise ScopeFilterError(f"单次最多支持选择 {max_items} 个资产组")
    return cleaned


def parse_group_id_param(raw_value) -> str:
    """校验集团 ID：允许 24 位 ObjectId 或保留值 'unassigned'（未归属集团）。"""
    if raw_value is None:
        return ""
    if not isinstance(raw_value, str):
        raise ScopeFilterError("无效的集团 ID")
    gid = raw_value.strip()
    if not gid:
        return ""
    if gid == UNASSIGNED_GROUP_ID or is_valid_object_id_str(gid):
        return gid
    raise ScopeFilterError(f"无效的集团 ID: {gid}")


class AssetScopeIdsField(fields.String):
    """Flask-RESTX 参数字段：解析逗号分隔的多个 24 位资产组 ID。"""

    def format(self, value, name=None, op=None):
        if name and has_request_context() and len(request.args.getlist(name)) > 1:
            raise ValueError("请用一个逗号分隔参数提交多个资产组 ID")
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        return parse_scope_ids_param(value)


class AssetGroupIdField(fields.String):
    """Flask-RESTX 参数字段：校验 24 位集团 ID 或 unassigned。"""

    def format(self, value, name=None, op=None):
        if name and has_request_context() and len(request.args.getlist(name)) > 1:
            raise ValueError("group_id 不支持重复传参")
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        return parse_group_id_param(value)


ASSET_SCOPE_EXTRA_SEARCH_FIELDS = {
    "scope_ids": AssetScopeIdsField(required=False, description="多资产组 ID（逗号分隔，最多 100 个）"),
    "group_id": AssetGroupIdField(required=False, description="集团 ID（24 位 ObjectId 或 unassigned）"),
}


def resolve_group_scope_ids(group_id: str, db_getter=None) -> list[str]:
    """按集团 ID（含 unassigned）查询下属资产组 ID 列表。"""
    gid = parse_group_id_param(group_id)
    if not gid:
        return []
    conn_fn = db_getter or utils.conn_db
    if gid == UNASSIGNED_GROUP_ID:
        scope_q = {
            "$or": [
                {"group_id": {"$in": [None, ""]}},
                {"group_id": {"$exists": False}},
            ]
        }
    else:
        scope_q = {"group_id": gid}

    docs = conn_fn("asset_scope").find(scope_q, {"_id": 1})
    result = []
    seen = set()
    for doc in docs:
        sid = str(doc.get("_id") or "").strip()
        if sid and sid not in seen:
            seen.add(sid)
            result.append(sid)
    return result


def resolve_asset_scope_filter(
    *,
    scope_id=None,
    scope_ids=None,
    group_id=None,
    task_id=None,
    strict_single_scope_id: bool = False,
    allow_task_id: bool = True,
    db_getter=None,
) -> dict:
    """
    统一解析资产组 / 集团筛选条件并校验互斥约束。

    返回字典结构：
      - has_scope_filter: bool（是否指定了任一 scope_id / scope_ids / group_id）
      - filter_kind: None | "scope_id" | "scope_ids" | "group_id"
      - scope_ids: list[str]（解析后的目标 scope_id 列表；空集团为 []）
      - is_empty: bool（显式传入了集团但该集团下无任何资产组）
      - mongo_condition: None | str | {"$in": list[str]}（可直接写入 query["scope_id"]）
      - group_id: str
    """
    sid = str(scope_id).strip() if scope_id is not None and str(scope_id).strip() else ""
    parsed_sids = parse_scope_ids_param(scope_ids) if scope_ids not in (None, "", []) else []
    gid = parse_group_id_param(group_id) if group_id not in (None, "") else ""
    tid = str(task_id).strip() if task_id is not None and str(task_id).strip() else ""

    provided_count = sum(1 for flag in (bool(sid), bool(parsed_sids), bool(gid)) if flag)
    if provided_count > 1:
        raise ScopeFilterError("scope_id、scope_ids 与 group_id 互斥，不能同时指定")

    if not allow_task_id and tid and provided_count > 0:
        raise ScopeFilterError("task_id 不能与 scope_id、scope_ids 或 group_id 同时指定")

    if sid:
        if strict_single_scope_id and not is_valid_object_id_str(sid):
            raise ScopeFilterError("Invalid 24-character scope_id")
        return {
            "has_scope_filter": True,
            "filter_kind": "scope_id",
            "scope_ids": [sid],
            "is_empty": False,
            "mongo_condition": sid,
            "group_id": "",
        }

    if parsed_sids:
        cond = parsed_sids[0] if len(parsed_sids) == 1 else {"$in": parsed_sids}
        return {
            "has_scope_filter": True,
            "filter_kind": "scope_ids",
            "scope_ids": parsed_sids,
            "is_empty": False,
            "mongo_condition": cond,
            "group_id": "",
        }

    if gid:
        resolved = resolve_group_scope_ids(gid, db_getter=db_getter)
        if not resolved:
            return {
                "has_scope_filter": True,
                "filter_kind": "group_id",
                "scope_ids": [],
                "is_empty": True,
                "mongo_condition": {"$in": []},
                "group_id": gid,
            }
        cond = resolved[0] if len(resolved) == 1 else {"$in": resolved}
        return {
            "has_scope_filter": True,
            "filter_kind": "group_id",
            "scope_ids": resolved,
            "is_empty": False,
            "mongo_condition": cond,
            "group_id": gid,
        }

    return {
        "has_scope_filter": False,
        "filter_kind": None,
        "scope_ids": [],
        "is_empty": False,
        "mongo_condition": None,
        "group_id": "",
    }


def enrich_items_with_scope_meta(items: list, db_getter=None) -> list:
    """为单页 asset_* 返回记录批量补齐 scope_name（与可选 group_name），单次 $in 查询无 N+1。"""
    if not items or not isinstance(items, list):
        return items

    unique_oids = []
    seen_sids = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        if item.get("scope_name"):
            continue
        sid = item.get("scope_id")
        if isinstance(sid, str):
            sid = sid.strip()
        elif isinstance(sid, ObjectId):
            sid = str(sid)
        else:
            continue
        if sid and sid not in seen_sids and is_valid_object_id_str(sid):
            seen_sids.add(sid)
            unique_oids.append(ObjectId(sid))

    if not unique_oids:
        return items

    conn_fn = db_getter or utils.conn_db
    scope_meta = {}
    try:
        cursor = conn_fn("asset_scope").find(
            {"_id": {"$in": unique_oids}},
            {"name": 1, "group_id": 1, "group_name": 1},
        )
        for doc in cursor:
            if not isinstance(doc, dict):
                continue
            sid = str(doc.get("_id") or "")
            if sid:
                scope_meta[sid] = {
                    "name": doc.get("name") or "",
                    "group_id": doc.get("group_id") or "",
                    "group_name": doc.get("group_name") or "",
                }
    except Exception:
        return items

    if not scope_meta:
        return items

    missing_group_oids = []
    seen_gids = set()
    for meta in scope_meta.values():
        gid = str(meta.get("group_id") or "").strip()
        if gid and not meta.get("group_name") and gid not in seen_gids and is_valid_object_id_str(gid):
            seen_gids.add(gid)
            missing_group_oids.append(ObjectId(gid))

    if missing_group_oids:
        try:
            group_names = {}
            for gdoc in conn_fn("asset_group").find({"_id": {"$in": missing_group_oids}}, {"name": 1}):
                if isinstance(gdoc, dict) and gdoc.get("_id"):
                    group_names[str(gdoc["_id"])] = gdoc.get("name") or ""
            for meta in scope_meta.values():
                gid = str(meta.get("group_id") or "").strip()
                if gid and not meta.get("group_name") and group_names.get(gid):
                    meta["group_name"] = group_names[gid]
        except Exception:
            pass

    for item in items:
        if not isinstance(item, dict):
            continue
        sid = str(item.get("scope_id") or "").strip()
        meta = scope_meta.get(sid)
        if not meta:
            continue
        if meta["name"] and not item.get("scope_name"):
            item["scope_name"] = meta["name"]
        if meta["group_name"] and not item.get("group_name"):
            item["group_name"] = meta["group_name"]
        if meta["group_id"] and not item.get("group_id"):
            item["group_id"] = meta["group_id"]

    return items
