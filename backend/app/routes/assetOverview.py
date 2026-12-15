from concurrent.futures import as_completed
from flask_restx import Namespace, fields
from app.utils import get_logger, auth, conn_db as conn
from app.services.asset_cascade_service import get_shared_executor
from app.helpers.asset_scope_filter import (
    AssetGroupIdField,
    AssetScopeIdsField,
    ScopeFilterError,
    VALID_SCOPE_MODES,
    resolve_asset_scope_filter,
)
from . import ARLResource, get_arl_parser

ns = Namespace('asset_overview', description="资产维度总览计数")

logger = get_logger()

# 资产维度 → 集合映射（底层共 13 个资产集合）。
# 供前端「资产搜索」与「资产组详情」12 个维度页签渲染数量徽标，其中 service 与 npoc_service 合并归入「服务」页签。
OVERVIEW_COLLECTIONS = [
    ("site", "site"),
    ("domain", "domain"),
    ("ip", "ip"),
    ("cert", "cert"),
    ("service", "service"),
    ("fileleak", "fileleak"),
    ("url", "url"),
    ("vuln", "vuln"),
    ("npoc_service", "npoc_service"),
    ("cip", "cip"),
    ("stat_finger", "stat_finger"),
    ("nuclei_result", "nuclei_result"),
    ("wih", "wih"),
]

overview_count_fields = {
    "scope_mode": fields.String(required=False, description="可选模式：all(全库，默认) | managed(全部已纳管资产组) | group(按集团) | scope(指定资产组)"),
    "scope_id": fields.String(required=False, description="可选单资产组 ID；传入时统计该资产组 13 张 asset_* 表计数"),
    "scope_ids": AssetScopeIdsField(required=False, description="可选多资产组 ID（逗号分隔，最多 100 个）"),
    "group_id": AssetGroupIdField(required=False, description="可选集团 ID（24 位 ObjectId 或 unassigned）"),
}


def _count_collection(name, scope_id=None, *, use_asset_collections=False, scope_condition=None):
    """
    统计单个资产集合的总量。

    各集合的「总量」口径与其列表接口保持一致，避免徽标数字与点进去的结果数不符：
      - 全局模式（无 scope 条件且 use_asset_collections=False）：
        - cip：列表页累计的是去重后的 C 段数，故此处按 cidr_ip 去重计数；
        - stat_finger：列表页按指纹名分组展示，故此处统计去重后的指纹名数量；
        - service：列表页按 (ip, port_id) 跨任务去重归并；
        - 其余集合：直接统计文档数。
      - 资产组台账模式（含 scope_id/scope_ids/group_id 或 scope_mode=managed）：
        - asset_stat_finger：按条件匹配后按指纹名分组去重计数；
        - 其余 12 张 asset_* 集合：无条件时 estimated_document_count，有条件时精确 count_documents。
    """
    try:
        effective_asset = bool(use_asset_collections or scope_id or scope_condition is not None)
        if effective_asset:
            col = conn(f"asset_{name}")
            match_q = {}
            if scope_condition is not None:
                match_q["scope_id"] = scope_condition
            elif scope_id:
                match_q["scope_id"] = scope_id

            if name == "stat_finger":
                pipeline = []
                if match_q:
                    pipeline.append({"$match": match_q})
                pipeline.append({"$group": {"_id": "$name"}})
                return len(list(col.aggregate(pipeline)))

            if not match_q:
                try:
                    return col.estimated_document_count()
                except Exception:
                    return col.count_documents({})
            return col.count_documents(match_q)

        col = conn(name)
        if name == "cip":
            return len(col.distinct("cidr_ip"))
        if name == "stat_finger":
            pipeline = [{"$group": {"_id": "$name"}}]
            return len(list(col.aggregate(pipeline)))
        if name == "service":
            pipeline = [
                {
                    "$group": {
                        "_id": {
                            "ip": {"$ifNull": ["$ip", "$_id"]},
                            "port_id": {"$ifNull": ["$port_id", 0]},
                        }
                    }
                },
                {"$group": {"_id": None, "total": {"$sum": 1}}},
            ]
            agg_res = list(col.aggregate(pipeline))
            return agg_res[0]["total"] if agg_res else 0
        return col.estimated_document_count()
    except Exception as e:
        logger.error(f"Failed to count collection {name} (scope_id={scope_id}, use_asset={use_asset_collections}): {e}")
        return None


@ns.route('/count')
class AssetOverviewCount(ARLResource):
    parser = get_arl_parser(overview_count_fields, location='args')

    @auth
    @ns.expect(parser)
    def get(self):
        """
        资产维度总览计数

        一次性并发返回 13 个资产集合的计数（支持 scope_mode / scope_id / scope_ids / group_id）：
        - 默认（all 且无范围参数）：供「资产搜索」全库页渲染页签数量徽标；
        - scope_mode=managed：统计全部已纳管资产组（13 张 asset_* 表全量）；
        - 传 scope_id / scope_ids / group_id：统计对应资产组或集团下属资产组的 13 张 asset_* 表计数；
        计数失败的维度以 null 返回，前端应视为「未知」而非 0。
        """
        args = self.parser.parse_args()
        scope_mode = (args.get("scope_mode") or "").strip().lower()
        scope_id = (args.get("scope_id") or "").strip() or None
        scope_ids = args.get("scope_ids")
        group_id = (args.get("group_id") or "").strip() or None

        if scope_mode and scope_mode not in VALID_SCOPE_MODES:
            return {"code": 400, "message": f"无效的 scope_mode: {scope_mode}"}, 400

        try:
            resolved = resolve_asset_scope_filter(
                scope_id=scope_id,
                scope_ids=scope_ids,
                group_id=group_id,
                db_getter=conn,
            )
        except ScopeFilterError as e:
            return {"code": 400, "message": str(e)}, 400

        if scope_mode in ("all", "managed") and resolved["has_scope_filter"]:
            return {"code": 400, "message": f"scope_mode={scope_mode} 不能与 scope_id/scope_ids/group_id 同时指定"}, 400
        if scope_mode == "group" and not group_id:
            return {"code": 400, "message": "scope_mode=group 时必须提供 group_id"}, 400
        if scope_mode == "scope" and not (scope_id or scope_ids):
            return {"code": 400, "message": "scope_mode=scope 时必须提供 scope_id 或 scope_ids"}, 400

        # 空集团短路：直接返回全 0，绝不回退全表
        if resolved["is_empty"]:
            return {
                "code": 200,
                "message": "success",
                "counts": {key: 0 for key, _ in OVERVIEW_COLLECTIONS},
            }

        use_asset = bool(scope_mode == "managed" or resolved["has_scope_filter"])
        scope_condition = resolved["mongo_condition"] if resolved["has_scope_filter"] else None

        counts = {}
        executor = get_shared_executor()
        future_map = {
            executor.submit(
                _count_collection,
                collection,
                scope_id,
                use_asset_collections=use_asset,
                scope_condition=scope_condition,
            ): key
            for key, collection in OVERVIEW_COLLECTIONS
        }
        for fut in as_completed(future_map):
            key = future_map[fut]
            try:
                counts[key] = fut.result()
            except Exception as e:
                logger.error(f"Concurrent count failed for {key} (scope_id={scope_id}, mode={scope_mode}): {e}")
                counts[key] = None

        return {
            "code": 200,
            "message": "success",
            "counts": counts
        }
