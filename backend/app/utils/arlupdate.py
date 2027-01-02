import sys
import threading
from . import conn_db


def update_task_tag():
    """更新task任务tag信息"""
    table = "task"
    items = conn_db(table).find({})
    for item in items:
        task_tag = item.get("task_tag")
        query = {"_id": item["_id"]}
        if not task_tag:
            item["task_tag"] = "task"
            conn_db(table).find_one_and_replace(query, item)


def create_index():
    import logging
    index_map = {
        "cert": ["task_id", "ip", "save_date"],
        "domain": ["task_id", "domain", "ips", "save_date"],
        "fileleak": ["task_id", "site", "url", "save_date"],
        "ip": ["task_id", "ip", "domain", "save_date"],
        "npoc_service": ["task_id", "host", "target", "save_date"],
        "site": ["task_id", "status", "title", "hostname", "site", "ip", "http_server", "tag", "is_catch_all", "save_date"],
        "service": ["task_id", "service_name", "ip", "port_id", "sources", "service_info.ip", "save_date"],
        "url": ["task_id", "site", "url", "save_date"],
        "task": ["status", "start_time"],
        "icp_task": ["status", "start_time", "end_time", "synced_scope_id"],
        "vuln": ["task_id", "save_date", "target", "vuln_url"],
        "nuclei_result": ["task_id", "vuln_severity", "template_source", "save_date", "target", "vuln_url"],
        "cip": ["cidr_ip", "save_date"],
        "stat_finger": ["name", "save_date"],
        "asset_ip": "scope_id",
        "asset_site": ["scope_id", "tag", "is_catch_all", "task_id", "screenshot"],
        "asset_domain": ["scope_id", "domain"],
        "github_result": ["github_task_id", "hash_md5", "repo_full_name", "triage_status", "risk_level", "channel"],
        "github_monitor_result": ["github_scheduler_id", "hash_md5", "repo_full_name", "triage_status", "risk_level", "channel"],
        "github_hash": [[("github_scheduler_id", 1), ("hash_md5", 1)]],
        "github_hackers_history": "insert_time",
        "github_cve_history": "insert_time",
        "wih": ["task_id", "record_type", "fnv_hash", "site", "content", "save_date"],
        "asset_cert": ["scope_id", "ip"],
        "asset_service": ["scope_id", "service_name", "ip", "port_id", "sources"],
        "asset_fileleak": "scope_id",
        "asset_url": "scope_id",
        "asset_vuln": ["scope_id", "vul_name"],
        "asset_npoc_service": "scope_id",
        "asset_cip": "scope_id",
        "asset_nuclei_result": ["scope_id", "template_source"],
        "asset_stat_finger": "scope_id",
        "asset_wih": ["scope_id", "record_type", "fnv_hash"],
        "dict_upload_task": "task_id",
        "asset_scope": ["group_id", "updating_icp_task_id"],
        "asset_group": "sort_order",
        "nuclei_template": ["name", "severity", "tags", "enable", "updated_at"],
        "nuclei_blacklist": ["severity", "created_at"],
    }
    for table in index_map:
        if isinstance(index_map[table], list):
            for index in index_map[table]:
                try:
                    conn_db(table).create_index(index, background=True)
                except Exception as ie:
                    logging.getLogger().warning(f"Failed to create normal index {index} on {table}: {ie}")
        else:
            try:
                conn_db(table).create_index(index_map[table], background=True)
            except Exception as ie:
                logging.getLogger().warning(f"Failed to create normal index {index_map[table]} on {table}: {ie}")

    # task 显式关联资产组/监控计划稀疏索引（sparse=True 节省 1GB WiredTiger 缓存）
    for sparse_field in ("scope_id", "sync_scope_id", "synced_scope_id", "options.scope_id", "options.related_scope_id", "options.scheduler_id"):
        try:
            conn_db("task").create_index(sparse_field, sparse=True, background=True)
        except Exception as ie:
            logging.getLogger().warning(f"Failed to create sparse index {sparse_field} on task: {ie}")

    # Scheduler 核心轮询复合索引
    try:
        conn_db('scheduler').create_index([("status", 1), ("next_run_time", 1)], background=True)
        conn_db('scheduler').create_index("scope_id", background=True)
    except Exception as se:
        logging.getLogger().warning(f"Failed to create scheduler indexes: {se}")

    # icp_asset 核心多维查询与排序复合索引（缓解 COLLSCAN 与 32MB 内存排序限制）
    # 逐个兜底：索引属增益型优化，任一构建异常都不得阻断后续增量迁移步骤
    for icp_keys in ([("task_id", 1), ("query_type", 1), ("updateRecordTime", -1)],
                     [("task_id", 1), ("query_type", 1), ("examineDate", -1)]):
        try:
            conn_db('icp_asset').create_index(icp_keys, background=True)
        except Exception as ex:
            logging.getLogger().warning(f"Failed to create icp_asset index {icp_keys}: {ex}")

    # 全链路资产画像 (subdomain_chain / MCP) 与资产组高频查询/级联删除复合索引
    # 注：asset_wih 已存在唯一索引 (scope_id, site, fnv_hash) 覆盖 (scope_id, site)，不重复建冗余索引；
    #     cip / asset_cip 已由宿主表重算，不建 ip_list / domain_list 高内存多键数组索引。
    compound_indexes = {
        "asset_domain": [
            [("scope_id", 1), ("ips", 1)],
            [("scope_id", 1), ("save_date", -1)],
        ],
        "asset_site": [
            [("scope_id", 1), ("hostname", 1)],
            [("scope_id", 1), ("site", 1)],
            [("scope_id", 1), ("ip", 1)],
            [("scope_id", 1), ("status", 1)],
            [("scope_id", 1), ("finger.name", 1), ("status", 1)],
            [("scope_id", 1), ("save_date", -1)],
        ],
        "asset_ip": [
            [("scope_id", 1), ("ip", 1)],
            [("scope_id", 1), ("domain", 1)],
            [("scope_id", 1), ("save_date", -1)],
        ],
        "asset_cert": [
            [("scope_id", 1), ("ip", 1), ("cert.fingerprint.sha256", 1)],
            [("scope_id", 1), ("save_date", -1)],
        ],
        "asset_service": [
            [("scope_id", 1), ("service_info.ip", 1)],
            [("scope_id", 1), ("service_name", 1)],
            [("scope_id", 1), ("port_id", 1)],
            [("scope_id", 1), ("save_date", -1)],
        ],
        "service": [
            [("task_id", 1), ("service_name", 1)],
            [("ip", 1), ("port_id", 1)],
        ],
        "asset_npoc_service": [
            [("scope_id", 1), ("host", 1), ("port", 1)],
            [("scope_id", 1), ("target", 1)],
            [("scope_id", 1), ("scheme", 1)],
            [("scope_id", 1), ("save_date", -1)],
        ],
        "asset_fileleak": [
            [("scope_id", 1), ("url", 1)],
            [("scope_id", 1), ("site", 1)],
            [("scope_id", 1), ("status_code", 1)],
            [("scope_id", 1), ("save_date", -1)],
        ],
        "asset_url": [
            [("scope_id", 1), ("url", 1)],
            [("scope_id", 1), ("site", 1)],
            [("scope_id", 1), ("save_date", -1)],
        ],
        "asset_vuln": [
            [("scope_id", 1), ("target", 1), ("vul_name", 1)],
            [("scope_id", 1), ("save_date", -1)],
        ],
        "asset_nuclei_result": [
            [("scope_id", 1), ("target", 1), ("template_id", 1)],
            [("scope_id", 1), ("vuln_url", 1)],
            [("scope_id", 1), ("save_date", -1)],
        ],
        "asset_stat_finger": [
            [("scope_id", 1), ("name", 1)],
            [("scope_id", 1), ("cnt", -1)],
            [("scope_id", 1), ("save_date", -1)],
        ],
        "asset_wih": [
            [("scope_id", 1), ("content", 1)],
            [("scope_id", 1), ("record_type", 1)],
            [("scope_id", 1), ("save_date", -1)],
        ],
        "asset_cip": [
            [("scope_id", 1), ("cidr_ip", 1)],
            [("scope_id", 1), ("ip_count", -1)],
            [("scope_id", 1), ("save_date", -1)],
        ],
        "github_cve_history": [
            [("cve_name", 1)],
            [("severity", 1), ("insert_time", -1)],
            [("last_pushed_at", -1), ("pushed_at", -1), ("insert_time", -1)],
            [("poc_count", -1), ("last_pushed_at", -1), ("insert_time", -1)],
        ],
        "github_hackers_history": [
            [("owner", 1), ("event_type", 1), ("insert_time", -1)],
            [("full_name", 1), ("event_type", 1)],
        ],
        "site_note": [
            [("site_key", 1), ("created_at", -1), ("_id", -1)],
            [("created_at", -1)],
        ],
    }
    for col_name, idx_list in compound_indexes.items():
        for idx_keys in idx_list:
            try:
                conn_db(col_name).create_index(idx_keys, background=True)
            except Exception as ex:
                logging.getLogger().warning(f"Failed to create compound index {idx_keys} on {col_name}: {ex}")

    # 回收已被 3 字段复合索引最左前缀覆盖的旧 2 字段冗余索引，释放 WiredTiger 缓存
    superseded_indexes = [
        ("asset_vuln", "scope_id_1_target_1", "scope_id_1_target_1_vul_name_1"),
        ("asset_nuclei_result", "scope_id_1_target_1", "scope_id_1_target_1_template_id_1"),
        ("asset_npoc_service", "scope_id_1_host_1", "scope_id_1_host_1_port_1"),
    ]
    for col_name, old_idx, new_idx in superseded_indexes:
        try:
            existing = conn_db(col_name).index_information()
            if old_idx in existing and new_idx in existing:
                conn_db(col_name).drop_index(old_idx)
                logging.getLogger().info(f"Dropped superseded index {old_idx} on {col_name} (covered by {new_idx}).")
        except Exception as ex:
            logging.getLogger().warning(f"Failed to drop superseded index {old_idx} on {col_name}: {ex}")

    # 在建立 (task_id, ip, port_id) / (scope_id, ip, port_id) 联合唯一索引前，
    # 先移除旧版 (task_id, service_name) 唯一索引并将存量聚合 service / npoc_service 展开归并为单端点文档，避免 ip:null 误去重
    unified_service_ready = False
    try:
        unified_service_ready = bool(migrate_unified_service_assets())
    except Exception as ex:
        logging.getLogger().error(f"Failed to run migrate_unified_service_assets before unique index creation: {ex}", exc_info=True)
        unified_service_ready = False

    # 兜底：创建联合唯一索引，规避高并发下的重复写入冲突
    unique_indexes = {
        "site": [("task_id", 1), ("site", 1)],
        "domain": [("task_id", 1), ("domain", 1)],
        "ip": [("task_id", 1), ("ip", 1)],
        "cert": [("task_id", 1), ("ip", 1), ("port", 1)],
        "url": [("task_id", 1), ("url", 1)],
        "fileleak": [("task_id", 1), ("site", 1), ("url", 1)],
        "npoc_service": [("task_id", 1), ("target", 1)],
        "vuln": [("task_id", 1), ("vuln_url", 1), ("plugin_name", 1)],
        "nuclei_result": [("task_id", 1), ("template_id", 1), ("host", 1)],
        "stat_finger": [("task_id", 1), ("name", 1)],
        "cip": [("task_id", 1), ("cidr_ip", 1)],
        "wih": [("task_id", 1), ("site", 1), ("fnv_hash", 1)],
        "asset_wih": [("scope_id", 1), ("site", 1), ("fnv_hash", 1)],
        "poc": [("plugin_name", 1)],
        "fingerprint": [("name", 1)],
        "fingerprint_deleted": [("name", 1)],
        "asset_group": [("name", 1)],
        "nuclei_template": [("template_id", 1)],
        "nuclei_blacklist": [("template_id", 1)],
        "github_triage": [("hash_md5", 1)],
        "github_ignored_repo": [("repo_full_name", 1)],
    }
    if unified_service_ready:
        unique_indexes["service"] = [("task_id", 1), ("ip", 1), ("port_id", 1)]
        unique_indexes["asset_service"] = [("scope_id", 1), ("ip", 1), ("port_id", 1)]
    else:
        logging.getLogger().error(
            "Skipping unique index creation for service/asset_service because migrate_unified_service_assets did not complete; preserving legacy documents."
        )

    def _deduplicate_and_create_unique(col, keys, drop_idx=None):
        import logging
        # 🛡️【无损兼容】在去重前，为存量数据自动平滑生成新标准 Hash 补齐，避免 null 误聚合
        if col in ["wih", "asset_wih"]:
            try:
                from app.services.wih.fnv1a import fnv1a_64
                cursor = conn_db(col).find(
                    {"$or": [{"fnv_hash": {"$exists": False}}, {"fnv_hash": None}, {"fnv_hash": ""}]},
                    batch_size=500
                )
                for doc in cursor:
                    content = doc.get("content", "")
                    new_hash = fnv1a_64(content) if content else f"fallback_{doc['_id']}"
                    conn_db(col).update_one({"_id": doc["_id"]}, {"$set": {"fnv_hash": new_hash}})
            except Exception as inner_ex:
                logging.getLogger().error(f"Failed to migrate missing fnv_hash for {col}: {inner_ex}")

        try:
            group_id = {k[0]: f"${k[0]}" for k in keys}
            pipeline = [
                {"$group": {"_id": group_id, "dups": {"$push": "$_id"}, "count": {"$sum": 1}}},
                {"$match": {"count": {"$gt": 1}}}
            ]
            for doc in conn_db(col).aggregate(pipeline, allowDiskUse=True):
                if col == 'asset_group':
                    # Names alone are not sufficient to merge referenced group IDs.
                    logging.getLogger().error('Duplicate asset group names; resolve manually before indexing')
                    return
                dups = doc['dups'][1:]
                if dups:
                    conn_db(col).delete_many({"_id": {"$in": dups}})

            if drop_idx:
                try:
                    conn_db(col).drop_index(drop_idx)
                except Exception as drop_e:
                    logging.getLogger().warning(f"Failed to drop old index {drop_idx} on {col}: {drop_e}")
            else:
                # 兜底：若未指定 drop_idx，清理同字段的旧非唯一索引
                try:
                    target_keys = [(k, int(d)) for k, d in keys]
                    for name, info in conn_db(col).index_information().items():
                        if [(k, int(d)) for k, d in info.get("key", [])] == target_keys and not info.get("unique", False):
                            conn_db(col).drop_index(name)
                except Exception:
                    pass

            conn_db(col).create_index(keys, unique=True, background=True)
            logging.getLogger().info(f"Successfully deduplicated and created unique index on {col}")
        except Exception as de:
            logging.getLogger().error(f"Failed to deduplicate or create unique index on {col}: {de}")

    for col, keys in unique_indexes.items():
        try:
            # 🛡️【平滑演进】主动探测：若存量库已存在同字段非唯一索引（如老版 poc.plugin_name），先去重并平滑置换为唯一索引
            target_keys = [(k, int(d)) for k, d in keys]
            existing_indexes = conn_db(col).index_information()
            conflict_idx_name = None
            for idx_name, info in existing_indexes.items():
                if [(k, int(d)) for k, d in info.get("key", [])] == target_keys and not info.get("unique", False):
                    conflict_idx_name = idx_name
                    break

            if conflict_idx_name:
                import logging
                logging.getLogger().info(f"Detected legacy non-unique index {conflict_idx_name} on {col}, upgrading to unique...")
                _deduplicate_and_create_unique(col, keys, drop_idx=conflict_idx_name)
            else:
                conn_db(col).create_index(keys, unique=True, background=True)
        except Exception as e:
            import logging
            err_msg = str(e).lower()
            if "e11000" in err_msg or "duplicate key error" in err_msg or "different options" in err_msg or "conflict" in err_msg:
                logging.getLogger().warning(f"Index conflict or duplicate key on {col} ({e}), attempting to deduplicate and migrate...")
                _deduplicate_and_create_unique(col, keys)
            else:
                logging.getLogger().warning(f"Failed to create unique index on {col}: {e}")

    # 专门处理特殊的系统日志与临时任务索引
    def _create_syslog_indexes():
        import time
        import logging
        max_retries = 30
        retries = 0
        while retries < max_retries:
            try:
                # 2592000 秒 = 30天
                conn_db('syslog').create_index([("create_time", 1)], expireAfterSeconds=2592000, background=True)
                # 为 task_id 建立索引，防止前端查看任务日志时触发全表扫描（COLLSCAN）拖垮系统
                conn_db('syslog').create_index([("task_id", 1)], background=True)

                # MCP 审计日志 TTL (30天自动清理) 与复合索引
                try:
                    conn_db('mcp_log').create_index([("created_at", 1)], expireAfterSeconds=2592000, background=True)
                    conn_db('mcp_log').create_index([("created_at", -1), ("tool_name", 1)], background=True)
                    conn_db('mcp_log').create_index([("key_id", 1)], background=True)
                    conn_db('mcp_key').create_index([("key_hash", 1)], unique=True, background=True)
                    conn_db('mcp_key').create_index([("status", 1)], background=True)
                    conn_db('mcp_key').create_index([("created_at", -1)], background=True)
                    conn_db('mcp_rate_limit').create_index('expire_at', expireAfterSeconds=0, background=True)
                except Exception as mcp_ex:
                    logging.getLogger().warning(f"Failed to create mcp indexes: {mcp_ex}")

                # 安全清理历史残留的失效 create_time_1 索引（整型时间戳无法触发 MongoDB 原生 TTL 监控）
                try:
                    existing_indexes = conn_db('dict_upload_task').index_information()
                    if "create_time_1" in existing_indexes:
                        conn_db('dict_upload_task').drop_index("create_time_1")
                        logging.getLogger().info("Dropped legacy invalid TTL index create_time_1 on dict_upload_task.")
                except Exception as ex:
                    logging.getLogger().warning(f"Failed to check/drop legacy index create_time_1 on dict_upload_task: {ex}")

                # 兼容历史记录：旧版本 create_time 是 Unix 整数，先转换为
                # BSON Date 类型的绝对过期时间，再建立 TTL=0 索引。
                conn_db('dict_upload_task').update_many(
                    {
                        "expire_at": {"$exists": False},
                        "create_time": {"$type": ["int", "long", "double", "decimal"]}
                    },
                    [
                        {"$set": {
                            "expire_at": {
                                "$dateAdd": {
                                    "startDate": {"$toDate": {"$multiply": ["$create_time", 1000]}},
                                    "unit": "day",
                                    "amount": 7
                                }
                            }
                        }}
                    ]
                )
                conn_db('dict_upload_task').create_index(
                    [("expire_at", 1)], expireAfterSeconds=0, background=True
                )
                logging.getLogger().info("Syslog & dict upload indexes created successfully.")
                return
            except Exception as e:
                retries += 1
                wait_time = min(2 ** retries, 300)
                logging.getLogger().warning(f"Failed to create syslog indexes (Attempt {retries}/{max_retries}): {e}. Retrying in {wait_time}s...")
                time.sleep(wait_time)
        logging.getLogger().error("CRITICAL: Failed to create syslog indexes after maximum retries. Please check MongoDB status!")

    threading.Thread(target=_create_syslog_indexes, daemon=True).start()


def migrate_asset_scope_domain_status():
    """
    后台静默补齐存量 asset_scope 资产组的 domain_status 探测状态与覆盖度
    规避前端访问存量资产组时的计算延迟
    """
    def _worker():
        import logging
        logger = logging.getLogger()
        try:
            scopes = list(conn_db("asset_scope").find({"domain_status": {"$exists": False}}))
            if not scopes:
                return
            logger.info(f"Start migrating domain_status for {len(scopes)} asset scopes...")
            from app.helpers.scope import get_scope_domain_stat
            for sc in scopes:
                try:
                    get_scope_domain_stat(sc, auto_persist=True)
                except Exception as ex:
                    logger.warning(f"Error migrating scope {sc.get('_id')}: {ex}")
            logger.info("Successfully finished migrating asset scope domain_status.")
        except Exception as e:
            logger.error(f"migrate_asset_scope_domain_status error: {e}")

    threading.Thread(target=_worker, daemon=True).start()


def cleanup_asset_scope_dead_fields():
    """
    🧹【平滑演进】下线资产黑名单功能后，清理存量 asset_scope 文档中的死字段 black_scope / black_scope_array
    该字段自引入起仅存储、从未被扫描/监控链路读取，$unset 无任何行为影响；重复执行幂等
    """
    import logging
    logger = logging.getLogger()
    try:
        result = conn_db('asset_scope').update_many(
            {"$or": [{"black_scope": {"$exists": True}}, {"black_scope_array": {"$exists": True}}]},
            {"$unset": {"black_scope": "", "black_scope_array": ""}}
        )
        if result.modified_count:
            logger.info(f"Cleaned up dead black_scope fields from {result.modified_count} asset_scope documents.")
    except Exception as e:
        logger.error(f"Failed to cleanup asset_scope dead black_scope fields: {e}")


def migrate_asset_site_pending_test_tag():
    """
    全量为存量资产组站点幂等补齐 '待测试' 标签（单次迁移，后续重启不再复活已删除标签）
    使用原生 $addToSet 原子批量更新，毫秒级完成且保留所有既有自定义标签
    """
    import logging
    import time
    logger = logging.getLogger()
    sys_db = conn_db("system_config")

    # 🛡️【迁移哨兵】：若存量迁移已完成，直接跳过，防止系统重启时复活用户已测试并手动移除的标签
    migration_record = sys_db.find_one({"_id": "migration_asset_site_pending_test_tag"})
    if migration_record and migration_record.get("status") == "completed":
        return

    try:
        # 🛡️【扁平化自愈】：若存在历史嵌套数组 tag（如 [['入口'], '待测试']），原子展平并去重
        try:
            conn_db("asset_site").update_many(
                {"tag.0": {"$type": 4}},
                [{
                    "$set": {
                        "tag": {
                            "$reduce": {
                                "input": "$tag",
                                "initialValue": [],
                                "in": {
                                    "$setUnion": [
                                        "$$value",
                                        {"$cond": [{"$isArray": "$$this"}, "$$this", ["$$this"]]}
                                    ]
                                }
                            }
                        }
                    }
                }]
            )
        except Exception as e:
            logger.warning(f"Flattening nested tags failed: {e}")

        # 🛡️【类型防御】若 tag 本身为纯字符串（非数组），转为单元素数组
        try:
            conn_db("asset_site").update_many(
                {"$expr": {"$eq": [{"$type": "$tag"}, "string"]}},
                [{"$set": {"tag": ["$tag"]}}]
            )
        except Exception as e:
            logger.warning(f"Pipeline update for string tags failed, falling back to cursor update: {e}")
            cursor = conn_db("asset_site").find({"$expr": {"$eq": [{"$type": "$tag"}, "string"]}}, {"_id": 1, "tag": 1}, batch_size=500)
            from pymongo import UpdateOne
            bulk_ops = []
            for doc in cursor:
                val = doc.get("tag")
                tag_list = [val] if val else []
                bulk_ops.append(UpdateOne({"_id": doc["_id"]}, {"$set": {"tag": tag_list}}))
                if len(bulk_ops) >= 500:
                    conn_db("asset_site").bulk_write(bulk_ops, ordered=False)
                    bulk_ops = []
            if bulk_ops:
                conn_db("asset_site").bulk_write(bulk_ops, ordered=False)

        query = {"$or": [{"tag": {"$exists": False}}, {"tag": {"$ne": "待测试"}}]}
        res = conn_db("asset_site").update_many(query, {"$addToSet": {"tag": "待测试"}})
        modified_count = res.modified_count if res else 0
        if modified_count:
            logger.info(f"migrate_asset_site_pending_test_tag: successfully updated {modified_count} asset sites with '待测试' tag.")

        # 标记全量迁移完成
        sys_db.update_one(
            {"_id": "migration_asset_site_pending_test_tag"},
            {"$set": {"status": "completed", "completed_at": time.time(), "modified_count": modified_count}},
            upsert=True
        )
    except Exception as e:
        logger.error(f"migrate_asset_site_pending_test_tag error: {e}")


def heal_historical_invalid_sites():
    """
    🛡️【第一性原理：历史存量无效站点情报自愈与防误杀迁移】
    扫描存量被误打上 '无效' 标签的资产组站点：
    1. 若已有指纹（如 Volcengine-DCDN、Spring 等），直接剔除 '无效'；
    2. 若关联 asset_fileleak 存在 200 敏感端点（/pods, /metrics, /healthz 等）、
       或关联 asset_vuln 存在漏洞、或 asset_cert 存在 k8s 证书：
       自动反哺指纹并剔除 '无效'，补齐 '待测试' 标签。
    单次幂等迁移，通过 sentinel 记录完成态，不影响系统后续运行。
    """
    import logging
    import time
    from urllib.parse import urlparse
    from pymongo import UpdateOne
    logger = logging.getLogger()
    sys_db = conn_db("system_config")

    sentinel_id = "migration_heal_invalid_sites_v1"
    record = sys_db.find_one({"_id": sentinel_id})
    if record and record.get("status") == "completed":
        return

    try:
        coll = conn_db("asset_site")
        cursor = coll.find({"tag": "无效"}, batch_size=200)
        bulk_ops = []
        healed_count = 0

        fileleak_coll = conn_db("asset_fileleak")
        vuln_coll = conn_db("asset_vuln")
        cert_coll = conn_db("asset_cert")

        for doc in cursor:
            site_url = doc.get("site") or ""
            scope_id = doc.get("scope_id")
            ip = doc.get("ip") or ""

            try:
                parsed = urlparse(site_url)
                site_port = parsed.port or (443 if parsed.scheme == "https" else 80)
            except Exception:
                site_port = 80

            existing_fingers = doc.get("finger") or []
            if not isinstance(existing_fingers, list):
                existing_fingers = []

            current_names = set()
            for f in existing_fingers:
                if isinstance(f, dict) and f.get("name"):
                    current_names.add(f["name"])
                elif isinstance(f, str):
                    current_names.add(f)

            # 1. 检查 asset_fileleak
            if site_url:
                query_leak = {"site": site_url, "status_code": {"$in": [200, 301, 302]}}
                if scope_id:
                    query_leak["scope_id"] = scope_id
                leaks = list(fileleak_coll.find(query_leak))
                for lk in leaks:
                    u = lk.get("url", "")
                    st = lk.get("status_code")
                    if st == 200:
                        if u.endswith("/pods") or "/pods?" in u:
                            current_names.add("Kubernetes-Kubelet")
                        elif u.endswith("/healthz") or "/healthz?" in u:
                            if site_port == 10256:
                                current_names.add("Kubernetes-Kube-Proxy")
                            elif site_port in (10255, 10250):
                                current_names.add("Kubernetes-Kubelet")
                            elif site_port == 9091:
                                current_names.add("Milvus")
                            elif site_port == 8093:
                                current_names.add("Kubernetes-Edge")
                        elif u.endswith("/metrics") or "/metrics?" in u:
                            current_names.add("Prometheus-Metrics")
                        elif u.endswith("/readyz") or "/readyz?" in u or u.endswith("/livez") or "/livez?" in u:
                            current_names.add("Kubernetes-Probe")
                        elif "/actuator" in u:
                            current_names.add("Spring-Boot-Actuator")
                        elif "/swagger" in u or "/api-docs" in u or "/openapi.json" in u:
                            current_names.add("Swagger-UI")
                        elif "/api/v1/credential/users" in u or "/api/v1/collections" in u:
                            current_names.add("Milvus")
                    elif st in (301, 302):
                        if u.endswith("/pms") or "/pms/" in u:
                            current_names.add("HP-System-Management")

            # 2. 检查 asset_vuln
            if site_url:
                query_vuln = {"$or": [{"target": site_url}, {"vuln_url": site_url}]}
                if scope_id:
                    query_vuln["scope_id"] = scope_id
                vulns = list(vuln_coll.find(query_vuln))
                for v in vulns:
                    app_name = v.get("app_name") or v.get("plugin_name") or "Vulnerability"
                    current_names.add(f"Vuln:{app_name}")

            # 3. 检查 asset_cert
            if ip:
                query_cert = {"ip": ip, "port": site_port}
                if scope_id:
                    query_cert["scope_id"] = scope_id
                certs = list(cert_coll.find(query_cert))
                for c in certs:
                    cert_dict = c.get("cert") or {}
                    subject_dn = (cert_dict.get("subject_dn") or "").lower()
                    issuer_dn = (cert_dict.get("issuer_dn") or "").lower()
                    if "konnectivity" in subject_dn or "konnectivity" in issuer_dn:
                        current_names.add("Kubernetes-Konnectivity")
                    elif "kubernetes" in subject_dn or "k8s" in subject_dn or "kubernetes" in issuer_dn:
                        current_names.add("Kubernetes")

            # 若具备任何指纹（原有或新反哺），或者命中以上任何事实：必须移除 "无效"
            if current_names:
                raw_tags = doc.get("tag") or []
                if isinstance(raw_tags, str):
                    raw_tags = [raw_tags]
                elif not isinstance(raw_tags, list):
                    raw_tags = []

                clean_tags = [t for t in raw_tags if t != "无效"]
                if "待测试" not in clean_tags:
                    clean_tags.append("待测试")

                updated_finger_list = []
                seen = set()
                for f in existing_fingers:
                    name = f.get("name") if isinstance(f, dict) else f
                    if name and name not in seen:
                        updated_finger_list.append(f if isinstance(f, dict) else {
                            "icon": "default.png", "name": name, "confidence": "100", "version": "", "website": "", "categories": []
                        })
                        seen.add(name)
                for name in sorted(current_names):
                    if name not in seen:
                        updated_finger_list.append({
                            "icon": "default.png", "name": name, "confidence": "100", "version": "", "website": "", "categories": []
                        })
                        seen.add(name)

                bulk_ops.append(UpdateOne(
                    {"_id": doc["_id"]},
                    {"$set": {"finger": updated_finger_list, "tag": clean_tags}}
                ))
                healed_count += 1

                if len(bulk_ops) >= 200:
                    coll.bulk_write(bulk_ops, ordered=False)
                    bulk_ops = []

        if bulk_ops:
            coll.bulk_write(bulk_ops, ordered=False)

        sys_db.update_one(
            {"_id": sentinel_id},
            {"$set": {"status": "completed", "completed_at": time.time(), "healed_count": healed_count}},
            upsert=True
        )
        if healed_count:
            logger.info(f"heal_historical_invalid_sites: successfully healed {healed_count} invalid sites.")
    except Exception as e:
        logger.error(f"heal_historical_invalid_sites error: {e}", exc_info=True)


def ensure_builtin_dicts():
    """确保核心内置字典文件存在与平滑增量演进（防止升级后因持久化数据卷隔离缺失新增的内置字典）"""
    import os
    import re
    import logging
    from app.config import Config
    dict_dir = os.path.join(Config.basedir if hasattr(Config, 'basedir') else os.path.dirname(os.path.dirname(__file__)), 'dicts')
    top300_path = os.path.join(dict_dir, 'domain_top300.txt')
    if not os.path.exists(top300_path):
        try:
            from app.tasks.domain import _load_recursive_dict
            words = _load_recursive_dict()
            with open(top300_path, 'w', encoding='utf-8') as f:
                f.write('\n'.join(words) + '\n')
            logging.getLogger().info("Successfully auto-seeded missing domain_top300.txt into dicts volume.")
        except Exception as e:
            logging.getLogger().warning(f"Failed to auto-seed domain_top300.txt: {e}")

    alive_path = os.path.join(dict_dir, 'port_alive.txt')
    target_new_ports = [
        '8000', '8001', '8888', '9000', '7001', '6443',
        '2375', '6379', '5432', '9200', '27017', '1521'
    ]
    try:
        from app.modules import DEFAULT_ALIVE_PORTS, sanitize_ports
        default_tokens = [p for p in DEFAULT_ALIVE_PORTS.split(',') if p]

        def _parse_port_range(token: str):
            if '-' in token:
                parts = token.split('-')
                return int(parts[0]), int(parts[1])
            elif token.isdigit():
                val = int(token)
                return val, val
            return None, None

        def _is_port_covered(port_val: int, tokens_list):
            for t in tokens_list:
                s, e = _parse_port_range(t)
                if s is not None and e is not None and s <= port_val <= e:
                    return True
            return False

        if not os.path.exists(alive_path):
            with open(alive_path, 'w', encoding='utf-8') as f:
                f.write('\n'.join(default_tokens) + '\n')
            logging.getLogger().info("Successfully auto-seeded missing port_alive.txt into dicts volume.")
        else:
            with open(alive_path, 'r', encoding='utf-8', errors='ignore') as f:
                raw_lines = f.readlines()

            # 使用 sanitize_ports 进行标准清洗，解析出所有离散/范围 token
            sanitized_str = sanitize_ports(raw_lines)
            if not sanitized_str:
                # 存量文件为空或全为非法/注释行，自动回退写入全量 47 基准端口
                with open(alive_path, 'w', encoding='utf-8') as f:
                    f.write('\n'.join(default_tokens) + '\n')
                logging.getLogger().info("Re-seeded empty or invalid port_alive.txt with full baseline probe ports.")
            else:
                current_tokens = [tok for tok in sanitized_str.split(',') if tok]

                # 1. 过滤 843（含单独 843 以及刚好为 843-843 的情况）
                filtered_tokens = []
                for tok in current_tokens:
                    s, e = _parse_port_range(tok)
                    if s == 843 and e == 843:
                        continue
                    filtered_tokens.append(tok)

                # 2. 补齐缺失的 12 个新基准端口（若已在某个 range 内覆盖则不重复添加）
                changed = len(filtered_tokens) != len(current_tokens)
                for np in target_new_ports:
                    np_int = int(np)
                    if not _is_port_covered(np_int, filtered_tokens):
                        filtered_tokens.append(np)
                        changed = True

                # 3. 排序：按 (start_port, end_port) 数值升序排序
                def _sort_key(tok: str):
                    s, e = _parse_port_range(tok)
                    return (s if s is not None else 999999, e if e is not None else 999999)

                filtered_tokens.sort(key=_sort_key)

                # 4. 检查是否与原文件内容（逐行规范化对比）存在差异，有变化才写回
                existing_clean_lines = [l.strip() for l in raw_lines if l.strip()]
                if changed or existing_clean_lines != filtered_tokens:
                    with open(alive_path, 'w', encoding='utf-8') as f:
                        f.write('\n'.join(filtered_tokens) + '\n')
                    logging.getLogger().info("Successfully updated port_alive.txt with modern baseline probe ports.")
    except Exception as e:
        logging.getLogger().warning(f"Failed to auto-seed/update port_alive.txt: {e}")

    ensure_dnsserver_dict(dict_dir=dict_dir)


DEFAULT_DNS_SERVERS = (
    "223.5.5.5",
    "223.6.6.6",
    "119.29.29.29",
    "114.114.114.114",
    "114.114.115.115",
    "180.76.76.76",
    "1.2.4.8",
    "210.2.4.8",
    "8.8.8.8",
    "8.8.4.4",
    "1.1.1.1",
    "1.0.0.1",
    "9.9.9.9",
    "208.67.222.222",
    "208.67.220.220",
)

DEAD_DNS_SERVERS_V1 = frozenset({
    "182.254.116.116",
    "182.254.118.118",
    "117.85.70.226",
})


def ensure_dnsserver_dict(dict_dir=None):
    """
    确保内置上游 DNS 列表存在，并对存量持久化卷 arl_app_dicts 中的 dnsserver.txt
    执行一次性幂等清理：仅剔除已知失效公共 DNS IP，保留用户自定义条目与注释；
    通过 system_config 哨兵保证后续用户手工修改不被覆盖，且严禁将文件写空。
    """
    import os
    import time
    import logging
    from app.config import Config

    logger = logging.getLogger()
    if dict_dir is None:
        dict_dir = os.path.join(
            Config.basedir if hasattr(Config, "basedir") else os.path.dirname(os.path.dirname(__file__)),
            "dicts",
        )
    dnsserver_path = os.path.join(dict_dir, "dnsserver.txt")

    def _write_lines_atomic(path, lines):
        content = "\n".join(lines) + "\n"
        tmp_path = f"{path}.tmp.{os.getpid()}"
        try:
            with open(tmp_path, "w", encoding="utf-8") as f:
                f.write(content)
            os.replace(tmp_path, path)
        except OSError:
            try:
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)
            except OSError:
                pass
            with open(path, "w", encoding="utf-8") as f:
                f.write(content)

    try:
        if not os.path.exists(dnsserver_path):
            os.makedirs(dict_dir, exist_ok=True)
            _write_lines_atomic(dnsserver_path, DEFAULT_DNS_SERVERS)
            logger.info("Successfully auto-seeded missing dnsserver.txt into dicts volume.")
            return {"action": "seeded", "removed": []}

        sentinel_id = "migration_prune_dead_dnsservers_v1"
        sys_db = conn_db("system_config")
        record = sys_db.find_one({"_id": sentinel_id})
        if record and record.get("status") == "completed":
            return {"action": "skipped", "removed": []}

        with open(dnsserver_path, "r", encoding="utf-8", errors="ignore") as f:
            raw_lines = f.read().splitlines()

        kept_lines = []
        removed = []
        for line in raw_lines:
            stripped = line.strip()
            if stripped and not stripped.startswith("#") and stripped in DEAD_DNS_SERVERS_V1:
                removed.append(stripped)
                continue
            kept_lines.append(line)

        remaining_servers = [
            line.strip()
            for line in kept_lines
            if line.strip() and not line.strip().startswith("#")
        ]

        seeded_fallback = False
        if not remaining_servers:
            _write_lines_atomic(dnsserver_path, DEFAULT_DNS_SERVERS)
            seeded_fallback = True
            logger.info("Re-seeded empty/all-dead dnsserver.txt with clean baseline DNS servers.")
        elif removed:
            _write_lines_atomic(dnsserver_path, kept_lines)
            logger.info(
                "Pruned %d dead DNS server(s) from persisted dnsserver.txt: %s",
                len(removed),
                ", ".join(sorted(set(removed))),
            )

        sys_db.update_one(
            {"_id": sentinel_id},
            {
                "$set": {
                    "status": "completed",
                    "completed_at": time.time(),
                    "removed": sorted(set(removed)),
                    "seeded_fallback": seeded_fallback,
                }
            },
            upsert=True,
        )
        return {
            "action": "fallback_seeded" if seeded_fallback else ("pruned" if removed else "noop"),
            "removed": sorted(set(removed)),
        }
    except Exception as e:
        logger.warning(f"Failed to auto-seed/update dnsserver.txt: {e}")
        return {"action": "error", "removed": []}


# 内置 ReDoS / 坏语法指纹平滑修复映射：rule_name -> (旧版待修复规则集合, 安全新规则)
# 仅在存量库中 human_rule 仍精确命中旧值且未在删除黑名单时原地替换，绝不覆盖用户手动定制
REDOS_REMEDIATION_RULES = {
    "Aniview Ad Server": (
        ('body="(?!.*player).*aniview\\.com/"',),
        'body="aniview.com/" && body!="player.aniview.com/"',
    ),
    "Adobe Experience Manager Franklin": (
        ('body=".+/scripts/aem\\.js" || body="hlx.RUM_MANUAL_ENHANCE" || body=".+/scripts/lib-franklin\\.js"',),
        'body="/scripts/aem.js" || body="hlx.RUM_MANUAL_ENHANCE" || body="/scripts/lib-franklin.js"',
    ),
    "Onsen UI": (
        ('body="(/.*onsen.*min\\.js|.*angular-onsenui\\.min\\.js)"',),
        'body="angular-onsenui.min.js" || (body="onsen" && body~="/[^\\"\'<>\\s]{0,160}onsen[^\\"\'<>\\s]{0,80}min\\.js")',
    ),
    "Mangeznotez": (
        ('body="\\w+.mangeznotez\\.\\w+(?:.*\\?ver=([\\d.]+))?" || body="www\\.mangeznotez\\.\\w+"',),
        'body~="\\w\\.mangeznotez\\.\\w"',
    ),
    "Hit-Mall": (
        ('body="/(?:[\\w\\-/]+)?hitmall\\.js(?:\\?.*)?"',),
        'body="/hitmall.js" || (body="hitmall.js" && body~="/[^\\"\'<>\\s]{0,160}hitmall\\.js")',
    ),
    "MindBody": (
        ('body="\\w+\\.healcode\\.com" || body="HealcodeWidget"',),
        'body~="\\w\\.healcode\\.com" || body="HealcodeWidget"',
    ),
    "Navidium Shipping Protection": (
        ('body=".*/navidium-extension-checker\\.js" || body="nvdShop"',),
        'body="/navidium-extension-checker.js" || body="nvdShop"',
    ),
    "TwicPics": (
        ('header="server: twicpics/\\d+\\.\\d+\\.\\d+" || body=".+\\.twic\\.pics"',),
        'header~="server: twicpics/\\d+\\.\\d+\\.\\d+" || body~="[^\\r\\n]\\.twic\\.pics"',
    ),
    "Human Presence": (
        ('body="/.*\\.humanpresence\\.(?:io|app)/"',),
        'body=".humanpresence.io/" || body=".humanpresence.app/"',
    ),
    "Dynatrace RUM": (
        ('body="/ruxitagentjs_(?:.+)_(?:.+)\\.js"',),
        'body~="/ruxitagentjs_[^\\"\'<>\\s_]{1,64}_[^\\"\'<>\\s]{1,64}\\.js"',
    ),
    "PubTech": (
        ('body="pubtech-cmp-v(.+?)(?:-esm)?\\.js;version:\\1" || body="__pub_tech_cmp_config"',),
        'body~="pubtech-cmp-v[^\\"\'<>\\s]{1,32}(?:-esm)?\\.js" || body="__pub_tech_cmp_config"',
    ),
    "Intersection Observer": (
        ('body="/assets/(?:.+)?intersection-observer\\.[\\d\\w\\.]+\\.js" || body="cdn\\.jsdelivr\\.net/npm/intersection-observer@([\\d\\.]+)"',),
        'body~="/assets/[^\\"\'<>\\s]{0,160}intersection-observer\\.[\\d\\w\\.]{1,32}\\.js" || body~="cdn\\.jsdelivr\\.net/npm/intersection-observer@[\\d\\.]{1,32}"',
    ),
    "GLPI": (
        ('body="-1474875778" || body="//.*glpi.+common\\.min\\.js\\?v=(\\d+\\.\\d+\\.\\d+)" || body="glpi:csrf_token" || body="glpiUnsavedFormChanges"',),
        'body="-1474875778" || (body="common.min.js" && body~="//[^\\"\'<>\\s]{0,160}glpi[^\\"\'<>\\s]{1,120}common\\.min\\.js\\?v=\\d+\\.\\d+\\.\\d+") || body="glpi:csrf_token" || body="glpiUnsavedFormChanges"',
    ),
    "MoinMoin": (
        ('header="moin_session=" || body="moin(?:_static(\\d)(\\d)(\\d)|.+)/common/js/common\\.js" || body="show_switch2gui"',),
        'header="moin_session=" || body~="moin(?:_static\\d{3}|[^\\"\'<>\\s]{1,80})/common/js/common\\.js" || body="show_switch2gui"',
    ),
    "Oracle Recommendations On Demand": (
        ('body="atgsvcs.+atgsvcs\\.js"',),
        'body~="atgsvcs[^\\"\'<>\\s]{1,160}atgsvcs\\.js"',
    ),
    "Drupal Multisite": (
        ('body="/sites/(?!(?:default|all)/).*/(?:files|themes|modules)/"',),
        'body~="/sites/(?!(?:default|all)/)[^\\"\'<>\\s/]{1,120}/(?:files|themes|modules)/"',
    ),
    "Pulse CMS": (
        ('body="/pulsecms/.*?/tracker\\.php"',),
        'body~="/pulsecms/[^\\"\'<>\\s]{0,120}/tracker\\.php"',
    ),
    "Highstock": (
        ('body="<svg[>]*><desc>created with highstock ([\\d.]*)" || body="highstock[.-]?([\\d\\.]*\\d).*\\.js"',),
        'body~="<svg[^>]{0,120}><desc>created with highstock [\\d.]{0,32}" || body~="highstock[.-]?[\\d\\.]{0,32}\\d[^\\"\'<>\\s]{0,64}\\.js"',
    ),
    "TanStack": (
        ('body="/static/.*npm\\.tanstack.*\\.js"',),
        'body~="/static/[^\\"\'<>\\s]{0,160}npm\\.tanstack[^\\"\'<>\\s]{0,80}\\.js"',
    ),
    "Awtomic": (
        ('body="cdn/shop/.*awtomic.*\\.js\\?v=\\d+"',),
        'body~="cdn/shop/[^\\"\'<>\\s]{0,160}awtomic[^\\"\'<>\\s]{0,80}\\.js\\?v=\\d+"',
    ),
    "FOCUS WebWall": (
        ('body="/focus_webwall/.*?/focus-webwall\\.js"',),
        'body~="/focus_webwall/[^\\"\'<>\\s]{0,120}/focus-webwall\\.js"',
    ),
    "SAP Commerce Cloud": (
        ('header="_hybris=" || body="<[>]+/(?:sys_master|hybr|_ui/(?:.*responsive/)?(?:desktop|common(?:/images|/img|/css|ico)?))/" || body="<script[>].*hybris.*.js" || body="ACC.config.commonResourcePath" || body="ACC.config.rootPath" || body="ACC.config.themeResourcePath" || body="getProductAttrFromHybris" || body="getProductAvailabilityHybris" || body="hybrisId" || body="passLgDataToHybris" || body="smartedit"',),
        'header="_hybris=" || body~="/(?:sys_master|hybr|_ui/(?:[^\\"\'<>\\s]{0,80}responsive/)?(?:desktop|common(?:/images|/img|/css|ico)?))/" || body~="<script[^>]{0,200}hybris[^\\"\'<>\\s]{0,120}\\.js" || body="ACC.config.commonResourcePath" || body="ACC.config.rootPath" || body="ACC.config.themeResourcePath" || body="getProductAttrFromHybris" || body="getProductAvailabilityHybris" || body="hybrisId" || body="passLgDataToHybris" || body="smartedit"',
    ),
    "Datastar": (
        ('body="https?://(?:[/]+/.*)?datastar\\.js(?:\\?.*)?"',),
        'body~="https?://[^\\"\'<>\\s]{0,200}datastar\\.js"',
    ),
    "Bloomreach": (
        ('body="<[>]+/binaries/(?:[/]+/)*content/gallery/"',),
        'body~="/binaries/(?:[^\\"\'<>\\s/]{1,64}/){0,6}content/gallery/"',
    ),
    "AngularJS": (
        ('body="<(?:div|html)[>]+ng-app=" || body="<ng-app" || body="(?!angular\\.io)\\bangular.{0,32}\\.js" || body="/([\\d.]+(?:-?rc[.\\d]*)*)/angular(?:\\.min)?\\.js" || body="angular[.-]([\\d.]*\\d)[/]*\\.js" || body="angular" || body="angular.version.full"',),
        'body~="<(?:div|html)[^>]{1,120}ng-app=" || body="<ng-app" || body~="(?!angular\\.io)\\bangular[^\\"\'<>\\s]{0,32}\\.js" || body~="/[\\d.]{1,24}(?:-?rc[.\\d]{0,16})?/angular(?:\\.min)?\\.js" || body~="angular[.-][\\d\\.]{0,24}\\d[^\\"\'<>\\s]{0,32}\\.js" || body="angular" || body="angular.version.full"',
    ),
    "Leaflet": (
        ('body="leaflet.{0,32}\\.js(?!.+shopify)" || body="L.DistanceGrid" || body="L.PosAnimation" || body="L.version"',),
        'body~="leaflet[^\\"\'<>\\s]{0,32}\\.js(?!.{0,200}shopify)" || body="L.DistanceGrid" || body="L.PosAnimation" || body="L.version"',
    ),
}


def fingerprint_info_update():
    """
    增量平滑同步内置 webapp.json 指纹到 MongoDB fingerprint 集合
    确保存量升级的老用户自动获得新增与加固的指纹，同时完全保留用户在 UI 中添加的自定义指纹
    """
    import os
    import json
    import logging
    from app.config import Config
    from app.services.fingerprint_cache import (
        finger_db_cache,
        is_fingerprint_initialized,
        mark_fingerprint_initialized,
        bump_fingerprint_cache_version,
    )
    from pymongo import UpdateOne
    from app.utils import curr_date_obj

    logger = logging.getLogger()
    webapp_file = Config.web_app_rule
    if not os.path.exists(webapp_file):
        return

    try:
        with open(webapp_file, 'r', encoding='utf-8') as f:
            web_app_rules = json.load(f)
    except Exception as e:
        logger.error(f"Failed to load webapp.json in fingerprint_info_update: {e}")
        return

    db = conn_db('fingerprint')
    try:
        db.create_index("name", unique=True, background=True)
    except Exception:
        pass

    has_fingerprints = db.find_one({}, {"_id": 1}) is not None
    has_deleted = conn_db('fingerprint_deleted').find_one({}, {"_id": 1}) is not None

    # 1. 若表完全为空：仅首次初始化且无删除记录时执行全量灌入；用户主动删空后不再复活
    if not has_fingerprints:
        if is_fingerprint_initialized() or has_deleted:
            mark_fingerprint_initialized()
            logger.info("Fingerprint collection is empty by user deletion; skipping auto-seed.")
            return
        finger_db_cache._auto_seed_if_empty()
        bump_fingerprint_cache_version()
        return

    # 存量非空库升级时补齐初始化标记，确保后续被删空也不再重灌
    mark_fingerprint_initialized()

    # 2. 存量环境执行增量自动补齐与核心系统指纹加固
    try:
        # 清理已废弃/合并的存量冗余规则（如 etcd-io 归并至 etcd）
        del_res = db.delete_one({"name": "etcd-io"})

        # 用户在 UI 主动删除的内置指纹黑名单：删除后不因增量同步自动复活
        # （由 /fingerprint/delete/ 写入，重新添加/全量重灌时清除）
        deleted_names = set(conn_db('fingerprint_deleted').distinct('name'))

        # 核心加固指纹白名单：代码加固更新后强制同步最新规则
        # 键名必须与 webapp.json 实际键名严格一致（如 Consul by HashiCorp / alibaba-nacos），
        # 并尊重用户删除标记，避免强制复活已删除的核心指纹
        core_system_rules = [
            "etcd", "Kubelet", "Consul by HashiCorp", "alibaba-nacos", "Kubernetes",
            "Nginx", "Byte-nginx", "ByteDance-TLB"
        ]
        updated_core_rules = {}
        for rule_name in core_system_rules:
            if (rule_name in web_app_rules and rule_name not in deleted_names
                    and web_app_rules[rule_name].get("fofa_rule")):
                updated_core_rules[rule_name] = web_app_rules[rule_name]["fofa_rule"]

        existing_names = set(db.distinct('name'))
        # 增量补齐缺失的内置指纹（排除已删除黑名单与待加固核心规则，确保 bulk_write 中每条规则指令严格唯一）
        missing_rules = {
            name: detail for name, detail in web_app_rules.items()
            if name not in existing_names and name not in deleted_names
            and name not in updated_core_rules and detail.get("fofa_rule")
        }

        operations = []
        now_date = curr_date_obj()

        # 增量补齐缺失的内置指纹
        for name, detail in missing_rules.items():
            operations.append(UpdateOne(
                {"name": name},
                {"$setOnInsert": {"name": name, "human_rule": detail["fofa_rule"], "update_date": now_date}},
                upsert=True
            ))

        # 平滑同步核心加固指纹
        for name, rule_str in updated_core_rules.items():
            operations.append(UpdateOne(
                {"name": name},
                {"$set": {"human_rule": rule_str, "update_date": now_date}},
                upsert=True
            ))

        # 存量高危 ReDoS / 坏语法内置规则平滑替换（仅命中旧内置值且未删除时原地更新，保留用户自定义）
        remediated_count = 0
        remediation_candidates = [
            name for name in REDOS_REMEDIATION_RULES
            if name not in deleted_names and name not in updated_core_rules and name in existing_names
        ]
        if remediation_candidates:
            existing_docs = db.find(
                {"name": {"$in": remediation_candidates}},
                {"name": 1, "human_rule": 1}
            )
            for doc in existing_docs:
                rname = doc.get("name")
                cur_rule = doc.get("human_rule")
                if rname not in REDOS_REMEDIATION_RULES:
                    continue
                legacy_rules, fallback_new = REDOS_REMEDIATION_RULES[rname]
                target_new = (
                    web_app_rules.get(rname, {}).get("fofa_rule")
                    or fallback_new
                )
                if cur_rule in legacy_rules and target_new and cur_rule != target_new:
                    operations.append(UpdateOne(
                        {"name": rname, "human_rule": cur_rule},
                        {"$set": {"human_rule": target_new, "update_date": now_date}},
                        upsert=False
                    ))
                    remediated_count += 1

        if operations:
            db.bulk_write(operations, ordered=False)
            logger.info(
                f"Smoothly synced {len(operations)} fingerprint rules "
                f"(new: {len(missing_rules)}, remediated: {remediated_count}) to MongoDB."
            )

        if operations or getattr(del_res, "deleted_count", 0) > 0:
            bump_fingerprint_cache_version()
            finger_db_cache.update_cache(force=True)
    except Exception as e:
        logger.error(f"Failed to smoothly sync fingerprints: {e}")


def cleanup_zombie_tasks():
    """
    [DEPRECATED / 防御注解] 僵尸任务收敛逻辑已解耦并移交调度器守护进程 (backend/app/scheduler.py)。
    严禁在 Web Worker 或 arl_update 数据迁移初始化流水线中执行，以杜绝 Web 服务多 Worker 启动/轮转时误杀运行中的扫描任务。
    为保持向后静态引用兼容，保留本函数声明为空操作（防御性跳过并记录告警）。
    """
    import logging
    logger = logging.getLogger()
    logger.warning(
        "[DEPRECATED] arlupdate.cleanup_zombie_tasks is deprecated and disabled in Web context. "
        "Zombie task lifecycle cleanup is exclusively handled by app.scheduler.cleanup_zombie_tasks."
    )
    return


def migrate_asset_cip_merge():
    """
    🛡️【第一性原理：资产组 C 段存量聚合与并集自愈】
    修复历史版本中跨任务资产同步时 ReplaceOne 覆盖导致的 C 段 IP/域名丢失问题。
    从 asset_ip 溯源，按 (scope_id, c_segment) 聚合完整的 IP 集合与关联域名集合，并补全回 asset_cip。
    """
    import logging
    from app import utils
    logger = logging.getLogger()
    try:
        pipeline = [
            {"$match": {"c_segment": {"$exists": True, "$ne": ""}, "scope_id": {"$exists": True, "$ne": ""}}},
            {
                "$group": {
                    "_id": {
                        "scope_id": "$scope_id",
                        "cidr_ip": "$c_segment"
                    },
                    "all_ips": {"$addToSet": "$ip"},
                    "all_domains": {"$push": "$domain"}
                }
            }
        ]

        cursor = conn_db('asset_ip').aggregate(pipeline, allowDiskUse=True)
        updated_count = 0
        for doc in cursor:
            group = doc.get("_id", {})
            scope_id = group.get("scope_id")
            cidr_ip = group.get("cidr_ip")
            if not scope_id or not cidr_ip:
                continue

            all_ips = [ip for ip in doc.get("all_ips", []) if ip]

            domain_set = set()
            for dom_entry in doc.get("all_domains", []):
                if isinstance(dom_entry, list):
                    for d in dom_entry:
                        if d and isinstance(d, str):
                            domain_set.add(d.strip())
                elif isinstance(dom_entry, str) and dom_entry.strip():
                    domain_set.add(dom_entry.strip())

            existing_cip = conn_db('asset_cip').find_one({"scope_id": scope_id, "cidr_ip": cidr_ip})
            if existing_cip:
                curr_ips = existing_cip.get("ip_list") or []
                curr_domains = existing_cip.get("domain_list") or []

                merged_ips = list(dict.fromkeys(curr_ips + all_ips))
                merged_domains = list(dict.fromkeys(curr_domains + list(domain_set)))

                if set(merged_ips) != set(curr_ips) or set(merged_domains) != set(curr_domains):
                    conn_db('asset_cip').update_one(
                        {"_id": existing_cip["_id"]},
                        {
                            "$set": {
                                "ip_list": merged_ips,
                                "ip_count": len(merged_ips),
                                "domain_list": merged_domains,
                                "domain_count": len(merged_domains),
                                "update_date": utils.curr_date_obj()
                            }
                        }
                    )
                    updated_count += 1
            else:
                now = utils.curr_date_obj()
                new_cip = {
                    "scope_id": scope_id,
                    "cidr_ip": cidr_ip,
                    "ip_list": all_ips,
                    "ip_count": len(all_ips),
                    "domain_list": list(domain_set),
                    "domain_count": len(domain_set),
                    "save_date": now,
                    "update_date": now
                }
                conn_db('asset_cip').insert_one(new_cip)
                updated_count += 1

        if updated_count > 0:
            logger.info(f"Successfully migrated/repaired {updated_count} asset_cip records.")
    except Exception as e:
        logger.error(f"migrate_asset_cip_merge failed: {e}", exc_info=True)


def migrate_geo_ip_data():
    """
    🛡️【第一性原理：全量存量 IP 资产高精度 Geo 数据后台异步平滑自愈】
    基于 ip2region + GeoLite2 双轨高精引擎，在后台异步守护线程中执行。
    增加 system_config 全局状态位幂等控制，彻底杜绝服务每次重启时的重复无意义扫描。
    增加 no_cursor_timeout 防中断保护，采用 bulk_write 批量写入（每批 1000 条），
    彻底杜绝主启动流程超时（60s 锁抢占）与阻塞。
    """
    import logging
    import time
    import threading
    from pymongo import UpdateOne
    from .ip import get_ip_city, get_ip_asn

    logger = logging.getLogger()
    sys_coll = conn_db('system_config')
    mig_record = sys_coll.find_one({"_id": "geo_ip2region_migrated_v1"})
    if mig_record and mig_record.get("status") == "completed":
        return

    def _worker():
        try:
            sys_coll.update_one(
                {"_id": "geo_ip2region_migrated_v1"},
                {"$set": {"status": "processing", "start_time": time.time()}},
                upsert=True
            )
            missing_geo_query = {
                "ip_type": "PUBLIC",
                "$or": [
                    {"geo_city.city": None},
                    {"geo_city.city": "null"},
                    {"geo_city": {}},
                    {"geo_city": {"$exists": False}}
                ]
            }

            total_migrated = 0
            for coll_name in ("ip", "asset_ip"):
                cursor = None
                try:
                    coll = conn_db(coll_name)
                    total_need = coll.count_documents(missing_geo_query)
                    if total_need == 0:
                        continue

                    logger.info(f"Start background migrating geo data for {total_need} documents in '{coll_name}'...")
                    cursor = coll.find(missing_geo_query, {"_id": 1, "ip": 1}, no_cursor_timeout=True)
                    operations = []
                    migrated_count = 0

                    for doc in cursor:
                        curr_ip = doc.get("ip")
                        if not curr_ip:
                            continue

                        new_geo = get_ip_city(curr_ip)
                        new_asn = get_ip_asn(curr_ip)

                        update_fields = {}
                        if new_geo:
                            update_fields["geo_city"] = new_geo
                        if new_asn:
                            update_fields["geo_asn"] = new_asn
                            if new_asn.get("organization"):
                                update_fields["as_organization"] = new_asn["organization"]
                            if new_asn.get("number"):
                                update_fields["asn"] = new_asn["number"]

                        if update_fields:
                            operations.append(UpdateOne({"_id": doc["_id"]}, {"$set": update_fields}))

                        if len(operations) >= 1000:
                            coll.bulk_write(operations, ordered=False)
                            migrated_count += len(operations)
                            operations = []

                    if operations:
                        coll.bulk_write(operations, ordered=False)
                        migrated_count += len(operations)

                    total_migrated += migrated_count
                    logger.info(f"Successfully migrated geo data for {migrated_count} documents in '{coll_name}'.")
                except Exception as e:
                    logger.error(f"migrate_geo_ip_data failed for collection '{coll_name}': {e}", exc_info=True)
                finally:
                    if cursor is not None:
                        try:
                            cursor.close()
                        except Exception:
                            pass

            sys_coll.update_one(
                {"_id": "geo_ip2region_migrated_v1"},
                {"$set": {"status": "completed", "completed_at": time.time(), "total_migrated": total_migrated}},
                upsert=True
            )
            logger.info("migrate_geo_ip_data fully completed and marked in system_config.")
        except Exception as e:
            logger.error(f"migrate_geo_ip_data background worker error: {e}", exc_info=True)

    t = threading.Thread(target=_worker, name="arl-geo-migration", daemon=True)
    t.start()


def heal_polluted_site_fingers():
    """
    🛡️【第一性原理：存量站点指纹雪崩异常数据平滑重估自愈】
    针对历史早期缺陷（如正则入参反转）导致指纹数组膨胀（> 30个）的脏数据，
    基于持久化的 headers、title、favicon 及加固后的指纹引擎在后台异步平滑自愈清洗。
    自动剔除上千条虚假 Body 正则指纹，保留合法的 Server/Title/Favicon 组件特征。
    """
    import logging
    import time
    import threading
    from pymongo import UpdateOne
    from app.services.fetchSite import finger_identify
    from app.services import finger_db_cache

    logger = logging.getLogger()
    sys_coll = conn_db('system_config')
    mig_record = sys_coll.find_one({"_id": "finger_heal_migrated_v1"})
    if mig_record and mig_record.get("status") == "completed":
        return

    def _worker():
        try:
            sys_coll.update_one(
                {"_id": "finger_heal_migrated_v1"},
                {"$set": {"status": "processing", "start_time": time.time()}},
                upsert=True
            )
            # 确保规则库缓存为最新
            finger_db_cache.update_cache()

            polluted_query = {
                "$expr": {"$gt": [{"$size": {"$ifNull": ["$finger", []]}}, 30]}
            }

            total_healed = 0
            for coll_name in ("asset_site", "site"):
                coll = conn_db(coll_name)
                total_need = coll.count_documents(polluted_query)
                if total_need == 0:
                    continue

                logger.info(f"Start background healing {total_need} polluted finger records in '{coll_name}'...")
                cursor = coll.find(polluted_query, {
                    "_id": 1, "site": 1, "headers": 1, "title": 1, "favicon": 1, "finger": 1
                }, batch_size=200, no_cursor_timeout=True)

                operations = []
                healed_count = 0

                try:
                    for doc in cursor:
                        headers = doc.get("headers") or ""
                        title = doc.get("title") or ""
                        favicon_hash = str(doc.get("favicon", {}).get("hash", 0)) if isinstance(doc.get("favicon"), dict) else "0"

                        try:
                            matched_names = finger_identify(content=b"", header=headers, title=title, favicon_hash=favicon_hash)
                        except Exception as e:
                            logger.warning(f"Failed to re-identify finger for {doc.get('site')}: {e}")
                            matched_names = []

                        cleaned_fingers = []
                        for name in set(matched_names):
                            cleaned_fingers.append({
                                "icon": "default.png",
                                "name": name,
                                "confidence": "80",
                                "version": "",
                                "website": "https://www.riskivy.com",
                                "categories": []
                            })

                        operations.append(UpdateOne(
                            {"_id": doc["_id"]},
                            {"$set": {"finger": cleaned_fingers}}
                        ))

                        if len(operations) >= 200:
                            coll.bulk_write(operations, ordered=False)
                            healed_count += len(operations)
                            operations = []

                    if operations:
                        coll.bulk_write(operations, ordered=False)
                        healed_count += len(operations)
                finally:
                    if cursor is not None:
                        try:
                            cursor.close()
                        except Exception:
                            pass

                total_healed += healed_count
                logger.info(f"Successfully healed {healed_count} polluted records in '{coll_name}'.")

            sys_coll.update_one(
                {"_id": "finger_heal_migrated_v1"},
                {"$set": {"status": "completed", "completed_at": time.time(), "total_healed": total_healed}},
                upsert=True
            )
            logger.info("heal_polluted_site_fingers fully completed and marked in system_config.")
        except Exception as e:
            logger.error(f"heal_polluted_site_fingers background worker error: {e}", exc_info=True)

    t = threading.Thread(target=_worker, name="arl-finger-heal", daemon=True)
    t.start()


def backfill_icp_task_synced_scopes():
    """
    自动对齐并自愈历史存量已同步 ICP 任务：
    若历史任务存在同名 asset_scope，自动补齐 synced_scope_id 与 synced_scope_name，
    并补全 asset_scope.domain_status 中对应域名的 task_id 与 task_name 溯源信息。
    """
    try:
        icp_task_col = conn_db('icp_task')
        scope_col = conn_db('asset_scope')

        tasks = list(icp_task_col.find({
            "$or": [
                {"synced_scope_id": {"$in": [None, ""]}},
                {"synced_scope_id": {"$exists": False}}
            ]
        }))
        if not tasks:
            return

        scopes = list(scope_col.find({}, {"_id": 1, "name": 1, "group_name": 1, "domain_status": 1}))
        scope_by_name = {s["name"].strip(): s for s in scopes if s.get("name")}

        for task in tasks:
            task_name = (task.get("name") or "").strip()
            matched_scope = scope_by_name.get(task_name)
            if matched_scope:
                scope_id_str = str(matched_scope["_id"])
                scope_name = matched_scope.get("name", "")
                group_name = matched_scope.get("group_name", "")

                # 回写 icp_task 关联
                icp_task_col.update_one(
                    {"_id": task["_id"]},
                    {"$set": {
                        "synced_scope_id": scope_id_str,
                        "synced_scope_name": scope_name,
                        "synced_group_name": group_name
                    }}
                )

                # 补全 matched_scope 中遗漏 task_id 的 icp 域名溯源信息
                domain_status = matched_scope.get("domain_status", {})
                updated_ds = False
                if isinstance(domain_status, dict):
                    for d, meta in domain_status.items():
                        if isinstance(meta, dict) and meta.get("sync_source") == "icp" and not meta.get("task_id"):
                            meta["task_id"] = str(task["_id"])
                            meta["task_name"] = task_name
                            updated_ds = True
                if updated_ds:
                    scope_col.update_one(
                        {"_id": matched_scope["_id"]},
                        {"$set": {"domain_status": domain_status}}
                    )
    except Exception as e:
        import logging
        logging.getLogger().error(f"backfill_icp_task_synced_scopes failed: {e}")


def migrate_asset_group_sort_order():
    """
    平滑补齐 asset_group 存量数据的 sort_order 字段，确保向下兼容与排序稳定性
    """
    try:
        col = conn_db('asset_group')
        missing_docs = list(col.find({'sort_order': {'$exists': False}}).sort('_id', 1))
        if missing_docs:
            max_doc = col.find_one({'sort_order': {'$exists': True}}, sort=[('sort_order', -1)])
            current_max = (max_doc.get('sort_order', -1) if max_doc else -1) + 1
            for idx, doc in enumerate(missing_docs):
                col.update_one({'_id': doc['_id']}, {'$set': {'sort_order': current_max + idx}})
    except Exception as e:
        import logging
        logging.getLogger().error(f"migrate_asset_group_sort_order failed: {e}")


def migrate_performance_config_schema():
    """
    ⚙️【并发配置结构平滑演进】

    存量 performance 文档在新增 github_concurrency 之前写入，缺该字段。
    读取侧已用默认值兜底（get_performance_config），此处仅做持久化补齐，
    使前端能读到明确值、且运维在库中可直接看到完整配置。

    注意：只补缺失字段，绝不覆盖用户已保存的并发值——原 github 队列在
    start_worker_prod.sh 中硬编码为 2，升级后默认值为 1，若直接覆盖会
    静默改变线上行为。历史值无法从库中还原（从未持久化），故按新默认值
    补齐，并由系统设置页显式呈现供用户按需回调。
    """
    try:
        from app.utils.performance_config import DEFAULT_CONCURRENCY
        db = conn_db('system_config')
        doc = db.find_one({"_id": "performance"})
        if not doc:
            # 从未配置过的全新部署：留空即可，读取侧会回退到默认值，
            # 避免在启动阶段写入可能过时的快照。
            return

        missing = {k: v for k, v in DEFAULT_CONCURRENCY.items() if k not in doc}
        if missing:
            db.update_one({"_id": "performance"}, {"$set": missing})
            import logging
            logging.getLogger().info(
                f"migrate_performance_config_schema backfilled: {sorted(missing)}"
            )
    except Exception as e:
        import logging
        logging.getLogger().error(f"migrate_performance_config_schema failed: {e}")


def normalize_threat_radar_configs():
    """
    🛡️【威胁情报雷达配置平滑兼容与初始化】
    确保 cve_radar_config、tools_radar_config、hackers_radar_config
    存在默认字段，平滑重置服务重启时未清理的残留 is_running 标记。
    """
    try:
        db = conn_db('system_config')
        radar_ids = ["cve_radar_config", "tools_radar_config", "hackers_radar_config"]
        for rid in radar_ids:
            db.update_one(
                {"_id": rid},
                {
                    "$setOnInsert": {"enabled": False, "interval": 6, "last_run_time": 0},
                    "$set": {"is_running": False}
                },
                upsert=True
            )
    except Exception as e:
        import logging
        logging.getLogger().error(f"normalize_threat_radar_configs failed: {e}")


def backfill_cve_last_pushed_at():
    """
    为存量 github_cve_history 文档平滑补齐统一的秒级 `last_pushed_at` 排序字段
    （格式 `YYYY-MM-DD HH:MM:SS`），保障按最近 PoC 活跃度排序时新旧记录语义一致。
    """
    import logging
    from pymongo import UpdateOne
    from app.tasks.github_threat_monitor import normalize_cve_push_timestamp

    log = logging.getLogger()
    try:
        col = conn_db("github_cve_history")
        missing_query = {"$or": [{"last_pushed_at": {"$exists": False}}, {"last_pushed_at": ""}, {"last_pushed_at": None}]}
        cursor = col.find(missing_query, {"pushed_at": 1, "insert_time": 1, "poc_repos": 1})
        bulk_ops = []
        updated = 0
        for doc in cursor:
            insert_time = doc.get("insert_time") or ""
            candidates = [normalize_cve_push_timestamp(doc.get("pushed_at"), fallback=insert_time)]
            for poc in doc.get("poc_repos") or []:
                if isinstance(poc, dict):
                    candidates.append(
                        normalize_cve_push_timestamp(poc.get("pushed_at_time") or poc.get("pushed_at"), fallback="")
                    )
            resolved = max(candidates) if candidates else ""
            if not resolved:
                resolved = normalize_cve_push_timestamp(insert_time)
            if not resolved:
                continue
            bulk_ops.append(UpdateOne({"_id": doc["_id"]}, {"$set": {"last_pushed_at": resolved}}))
            if len(bulk_ops) >= 500:
                res = col.bulk_write(bulk_ops, ordered=False)
                updated += int(getattr(res, "modified_count", 0) or 0)
                bulk_ops.clear()
        if bulk_ops:
            res = col.bulk_write(bulk_ops, ordered=False)
            updated += int(getattr(res, "modified_count", 0) or 0)
        if updated > 0:
            log.info("backfill_cve_last_pushed_at completed (updated=%s).", updated)
    except Exception as e:
        log.error(f"backfill_cve_last_pushed_at failed: {e}")


def update_policy_schema():
    """
    🛡️【策略配置架构平滑演进与死字段清理】
    1. 物理清理 scope_config 死字段，规避存量脏数据
    2. 为存量策略平滑补齐 site_config.site_capture 默认值（True），与历史默认截图行为保持兼容
    3. 双向对齐服务识别：统一同步 ip_config.service_detection 与 npoc_service_detection
    """
    try:
        col = conn_db("policy")
        res_unset = col.update_many(
            {"policy.scope_config": {"$exists": True}},
            {"$unset": {
                "policy.scope_config": ""
            }}
        )

        # 🛡️【平滑兼容】为存量策略补齐 site_capture=True，避免升级后既有策略静默失去截图；
        # 仅匹配 policy 为对象且 site_config 缺失或为对象的文档，规避脏数据 null 父节点引发 WriteError 中断后续迁移
        res_site_capture = col.update_many(
            {
                "policy": {"$type": "object"},
                "$and": [
                    {"$or": [
                        {"policy.site_config": {"$exists": False}},
                        {"policy.site_config": {"$type": "object"}},
                    ]},
                    {"$or": [
                        {"policy.site_config.site_capture": {"$exists": False}},
                        {"policy.site_config.site_capture": None},
                    ]},
                ],
            },
            {"$set": {"policy.site_config.site_capture": True}}
        )

        res_svc1 = col.update_many(
            {"policy.npoc_service_detection": True, "policy.ip_config.service_detection": {"$ne": True}},
            {"$set": {"policy.ip_config.service_detection": True}}
        )
        res_svc2 = col.update_many(
            {"policy.ip_config.service_detection": True, "policy.npoc_service_detection": {"$ne": True}},
            {"$set": {"policy.npoc_service_detection": True}}
        )

        # 🛡️【平滑兼容】为存量策略补充 nuclei_config 默认值，规避取值报错与配置丢失
        res_nuclei = col.update_many(
            {"policy.site_config.nuclei_config": {"$exists": False}},
            {"$set": {
                "policy.site_config.nuclei_config": {
                    "include_community": True,
                    "severity": ["critical", "high", "medium", "low"],
                    "exclude_blacklist": True,
                    "custom_template_mode": "all_enabled",
                    "selected_custom_templates": [],
                    "selected_tags": []
                }
            }}
        )
        res_nuclei_comm = col.update_many(
            {
                "policy.site_config.nuclei_config": {"$exists": True},
                "policy.site_config.nuclei_config.include_community": {"$exists": False},
            },
            {"$set": {"policy.site_config.nuclei_config.include_community": True}}
        )

        if res_unset.modified_count or res_site_capture.modified_count or res_svc1.modified_count or res_svc2.modified_count or res_nuclei.modified_count or res_nuclei_comm.modified_count:
            import logging
            logging.getLogger().info(
                f"update_policy_schema synced: dead_fields={res_unset.modified_count}, "
                f"site_capture={res_site_capture.modified_count}, "
                f"npoc_to_svc={res_svc1.modified_count}, svc_to_npoc={res_svc2.modified_count}, "
                f"nuclei_config={res_nuclei.modified_count}, include_community={res_nuclei_comm.modified_count}"
            )
    except Exception as e:
        import logging
        logging.getLogger().error(f"update_policy_schema failed: {e}")


def heal_stale_updating_icp_tasks():
    """
    🛡️【平滑演进与死锁自愈】
    检查并自愈 asset_scope 中的 updating_icp_task_id：
    1. 若对应的 icp_task 状态已为 done，自动平滑晋升为 synced_icp_task_id；
    2. 若对应的 icp_task 状态为 error/stop 或任务不存在，自动清理 updating_icp_task_id 避免状态残留。
    """
    try:
        import bson
        scope_col = conn_db('asset_scope')
        task_col = conn_db('icp_task')
        scopes = list(scope_col.find({"updating_icp_task_id": {"$exists": True, "$ne": ""}}))
        for s in scopes:
            up_id = s.get("updating_icp_task_id")
            if not up_id:
                continue
            try:
                t = task_col.find_one({"_id": bson.ObjectId(up_id)})
            except Exception:
                t = None
            if not t or t.get("status") == "stop":
                scope_col.update_one({"_id": s["_id"]}, {"$unset": {"updating_icp_task_id": ""}})
            elif t.get("status") == "error":
                scope_col.update_one(
                    {"_id": s["_id"]},
                    {
                        "$set": {
                            "last_update_error": t.get("error_msg") or "后台测绘任务执行失败",
                            "last_update_error_task_id": str(t.get("_id") or up_id),
                            "last_update_error_time": t.get("end_time") or ""
                        },
                        "$unset": {"updating_icp_task_id": ""}
                    }
                )
            elif t.get("status") == "done":
                scope_col.update_one(
                    {"_id": s["_id"]},
                    {
                        "$set": {"synced_icp_task_id": str(t["_id"])},
                        "$unset": {
                            "updating_icp_task_id": "",
                            "last_update_error": "",
                            "last_update_error_task_id": "",
                            "last_update_error_time": ""
                        }
                    }
                )
    except Exception as e:
        import logging
        logging.getLogger().error(f"heal_stale_updating_icp_tasks failed: {e}")


def migrate_icp_auto_group_intent():
    """
    平滑兼容存量企业测绘任务：补齐自动纳管建组意图字段。

    背景：自动建组原先由前端浏览器页面轮询驱动，现已下沉至后端调度器
    (app/scheduler.py 的 icp_auto_group_scheduler)。存量任务缺少 auto_group 等字段，
    若不补齐，升级前已下发且仍在排队/运行的任务完成后将不会被自动建组。

    此处仅对「非终态」任务补齐 auto_group=True（保持与旧行为一致：向导默认开启自动建组），
    已完成/失败/停止的历史任务不做补写，避免升级后批量触发历史建组。
    """
    try:
        icp_task_col = conn_db('icp_task')
        # 仅补齐仍可能完成的在途任务（waiting / running），且尚未声明过该字段
        result = icp_task_col.update_many(
            {
                "status": {"$in": ["waiting", "running"]},
                "auto_group": {"$exists": False}
            },
            {"$set": {
                "auto_group": True,
                "auto_group_scan": False,
                "auto_group_task_type": "oneshot",
                "auto_group_policy_id": "",
                "auto_group_interval_hours": 24,
                "group_id": ""
            }}
        )
        if result.modified_count:
            import logging
            logging.getLogger().info(
                f"migrate_icp_auto_group_intent: backfilled {result.modified_count} in-flight icp tasks"
            )
    except Exception as e:
        import logging
        logging.getLogger().error(f"migrate_icp_auto_group_intent failed: {e}")


def migrate_user_sessions():
    """Give legacy sessions a bounded grace period; never expire user documents."""
    from datetime import datetime, timedelta, timezone
    conn_db('user').update_many(
        {'token': {'$type': 'string', '$ne': ''}, 'token_expire_at': {'$exists': False}},
        {'$set': {'token_expire_at': datetime.now(timezone.utc) + timedelta(hours=24)}},
    )
    conn_db('user').create_index('token', background=True)
    conn_db('auth_attempts').create_index('expire_at', expireAfterSeconds=0, background=True)
    conn_db('download_ticket').create_index('expire_at', expireAfterSeconds=0, background=True)


def ensure_mcp_governance_schema():
    """初始化并平滑补齐 MCP 服务治理默认配置与工具开关"""
    try:
        from datetime import datetime
        from app.mcp_asset import MCP_MAX_SEARCH_LIMIT_DEFAULT
        cfg_col = conn_db('mcp_config')
        cfg_col.update_one(
            {"_id": "global"},
            {"$setOnInsert": {
                "tool_switches": {
                    "get_asset_profile": True,
                    "get_enterprise_profile": True,
                    "search_assets": True,
                    "get_task_status": True,
                    "create_scan_task": False,
                    "stop_scan_task": False
                },
                "max_search_limit": MCP_MAX_SEARCH_LIMIT_DEFAULT,
                "rate_limit_per_min": 120,
                "updated_at": datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            }},
            upsert=True
        )
    except Exception as e:
        import logging
        logging.getLogger().warning(f"ensure_mcp_governance_schema failed: {e}")


def ensure_packet_lease_schema():
    """初始化高发包阶段有限并发槽位配置、索引并回收过期残留租约"""
    import time
    import logging
    log = logging.getLogger()
    try:
        cfg_col = conn_db("system_config")
        if hasattr(cfg_col, "update_one"):
            cfg_col.update_one(
                {"_id": "packet_lease"},
                {"$setOnInsert": {"max_slots": 1}},
                upsert=True,
            )
    except Exception as e:
        log.warning(f"ensure_packet_lease_schema system_config init failed: {e}")

    try:
        lease_col = conn_db("packet_phase_lease")
        if hasattr(lease_col, "update_many"):
            now = time.time()
            lease_col.update_many(
                {"state": "busy", "expires_at": {"$lt": now}},
                {
                    "$set": {
                        "state": "free",
                        "owner_id": "",
                        "task_id": "",
                        "phase": "",
                        "expires_at": 0.0,
                    }
                },
            )
        if hasattr(lease_col, "create_index"):
            lease_col.create_index([("state", 1), ("expires_at", 1)], background=True)
    except Exception as e:
        log.warning(f"ensure_packet_lease_schema lease_col failed: {e}")


def ensure_proxy_config_schema():
    """初始化并平滑迁移系统代理配置（兼容旧版 general_config.proxy_url）。"""
    from app.services.proxy_service import ensure_proxy_config_schema as _ensure_proxy
    _ensure_proxy()


def migrate_query_plugin_defaults():
    """平滑演进：为存量 general_config.query_plugin_config 无损补齐新增内置插件默认结构（如 zerozone）"""
    import logging
    import time
    log = logging.getLogger()
    sys_db = conn_db("system_config")
    migration_id = "migration_query_plugin_zerozone"
    record = sys_db.find_one({"_id": migration_id})
    if record and record.get("status") == "completed":
        return

    try:
        from app.config import DEFAULT_BUILTIN_QUERY_PLUGINS, clear_system_config_cache, bump_system_config_version

        general = sys_db.find_one({"_id": "general_config"})
        updated = False
        if general and isinstance(general.get("query_plugin_config"), dict):
            plugin_cfg = general["query_plugin_config"]
            set_ops = {}
            for plugin_name, defaults in DEFAULT_BUILTIN_QUERY_PLUGINS.items():
                existing = plugin_cfg.get(plugin_name)
                if not isinstance(existing, dict):
                    set_ops[f"query_plugin_config.{plugin_name}"] = dict(defaults)
                else:
                    for key, default_val in defaults.items():
                        if key not in existing:
                            set_ops[f"query_plugin_config.{plugin_name}.{key}"] = default_val
            if set_ops:
                sys_db.update_one({"_id": "general_config"}, {"$set": set_ops})
                updated = True

        if updated:
            clear_system_config_cache()
            bump_system_config_version()

        sys_db.update_one(
            {"_id": migration_id},
            {"$set": {"status": "completed", "completed_at": int(time.time())}},
            upsert=True,
        )
        log.info("migrate_query_plugin_defaults completed (updated=%s).", updated)
    except Exception as e:
        log.error(f"migrate_query_plugin_defaults error: {e}")


def migrate_query_plugin_alienvault_key():
    """平滑演进：为存量 general_config.query_plugin_config.alienvault 幂等补齐 api_key 字段（不覆盖用户开关）"""
    import logging
    import time
    log = logging.getLogger()
    sys_db = conn_db("system_config")
    migration_id = "migration_query_plugin_alienvault_key"
    record = sys_db.find_one({"_id": migration_id})
    if record and record.get("status") == "completed":
        return

    try:
        from app.config import clear_system_config_cache, bump_system_config_version

        general = sys_db.find_one({"_id": "general_config"})
        updated = False
        if general and isinstance(general.get("query_plugin_config"), dict):
            av_cfg = general["query_plugin_config"].get("alienvault")
            if not isinstance(av_cfg, dict):
                sys_db.update_one(
                    {"_id": "general_config"},
                    {"$set": {"query_plugin_config.alienvault": {"api_key": "", "enable": False}}},
                )
                updated = True
            elif "api_key" not in av_cfg:
                sys_db.update_one(
                    {"_id": "general_config"},
                    {"$set": {"query_plugin_config.alienvault.api_key": ""}},
                )
                updated = True

        if updated:
            clear_system_config_cache()
            bump_system_config_version()

        sys_db.update_one(
            {"_id": migration_id},
            {"$set": {"status": "completed", "completed_at": int(time.time())}},
            upsert=True,
        )
        log.info("migrate_query_plugin_alienvault_key completed (updated=%s).", updated)
    except Exception as e:
        log.error(f"migrate_query_plugin_alienvault_key error: {e}")


def migrate_nuclei_push_options():
    """平滑演进：为存量 general_config 补齐 nuclei_vuln 订阅事件与严重等级白名单（单次迁移，保留后续手动关闭）"""
    import logging
    import time
    log = logging.getLogger()
    sys_db = conn_db("system_config")
    migration_id = "migration_nuclei_vuln_push"
    record = sys_db.find_one({"_id": migration_id})
    if record and record.get("status") == "completed":
        return

    try:
        general = sys_db.find_one({"_id": "general_config"})
        updated = False
        if general:
            update_ops = {}
            push_opts = general.get("push_options")
            if isinstance(push_opts, list) and "nuclei_vuln" not in push_opts:
                update_ops["$addToSet"] = {"push_options": "nuclei_vuln"}
            if "nuclei_push_severities" not in general:
                update_ops["$set"] = {"nuclei_push_severities": ["critical", "high", "medium", "low"]}
            if update_ops:
                sys_db.update_one({"_id": "general_config"}, update_ops)
                updated = True

        if updated:
            from app.config import clear_system_config_cache, bump_system_config_version
            clear_system_config_cache()
            bump_system_config_version()

        sys_db.update_one(
            {"_id": migration_id},
            {"$set": {"status": "completed", "completed_at": int(time.time())}},
            upsert=True,
        )
        log.info("migrate_nuclei_push_options completed (updated=%s).", updated)
    except Exception as e:
        log.error(f"migrate_nuclei_push_options error: {e}")


def migrate_osint_dual_track_and_egress_config():
    """平滑演进：为存量配置补齐 OSINT 探活间隔/最大封禁等待上限默认值与 osint_egress_alert 告警订阅（单次迁移，保留后续手动关闭）"""
    import logging
    import time
    log = logging.getLogger()
    sys_db = conn_db("system_config")
    migration_id = "migration_osint_dual_track_egress"
    record = sys_db.find_one({"_id": migration_id})
    if record and record.get("status") == "completed":
        return

    try:
        updated = False
        proxy_doc = sys_db.find_one({"_id": "proxy_config"})
        if isinstance(proxy_doc, dict):
            osint_pol = (proxy_doc.get("policies") or {}).get("osint")
            if isinstance(osint_pol, dict):
                patch_set = {}
                if "probe_interval_sec" not in osint_pol:
                    patch_set["policies.osint.probe_interval_sec"] = 600
                if "max_block_wait_sec" not in osint_pol:
                    patch_set["policies.osint.max_block_wait_sec"] = 86400
                if patch_set:
                    sys_db.update_one({"_id": "proxy_config"}, {"$set": patch_set})
                    updated = True

        general = sys_db.find_one({"_id": "general_config"})
        if isinstance(general, dict):
            push_opts = general.get("push_options")
            if isinstance(push_opts, list) and "osint_egress_alert" not in push_opts:
                sys_db.update_one(
                    {"_id": "general_config"},
                    {"$addToSet": {"push_options": "osint_egress_alert"}},
                )
                updated = True

        try:
            conn_db("icp_task").create_index("parent_task_id")
        except Exception as idx_err:
            log.warning(f"migrate_osint_dual_track_and_egress_config index warning: {idx_err}")

        if updated:
            from app.config import clear_system_config_cache, bump_system_config_version
            from app.services.proxy_service import clear_proxy_local_cache
            clear_proxy_local_cache()
            clear_system_config_cache()
            bump_system_config_version()

        sys_db.update_one(
            {"_id": migration_id},
            {"$set": {"status": "completed", "completed_at": int(time.time())}},
            upsert=True,
        )
        log.info("migrate_osint_dual_track_and_egress_config completed (updated=%s).", updated)
    except Exception as e:
        log.error(f"migrate_osint_dual_track_and_egress_config error: {e}")


def migrate_nuclei_result_template_source():
    """
    平滑补齐存量 nuclei_result / asset_nuclei_result 文档的 template_source 字段：
    - 已有 template_url 的归为 community；
    - 缺失 template_url 且 template_id 存在于 nuclei_template 表的归为 custom；
    - 其余归为 community。
    """
    import logging
    log = logging.getLogger()
    try:
        custom_ids = [
            d.get("template_id")
            for d in conn_db("nuclei_template").find({}, {"template_id": 1})
            if d.get("template_id")
        ]
        missing_cond = {
            "$or": [
                {"template_source": {"$exists": False}},
                {"template_source": None},
                {"template_source": ""},
            ]
        }
        total_custom = 0
        total_comm = 0
        for coll_name in ("nuclei_result", "asset_nuclei_result"):
            coll = conn_db(coll_name)
            if custom_ids:
                r_custom = coll.update_many(
                    {
                        "$and": [
                            missing_cond,
                            {"template_id": {"$in": custom_ids}},
                            {"$or": [{"template_url": {"$exists": False}}, {"template_url": ""}, {"template_url": None}]},
                        ]
                    },
                    {"$set": {"template_source": "custom"}},
                )
                total_custom += r_custom.modified_count
            r_comm = coll.update_many(missing_cond, {"$set": {"template_source": "community"}})
            total_comm += r_comm.modified_count

        if total_custom or total_comm:
            log.info(
                "migrate_nuclei_result_template_source backfilled: custom=%s, community=%s",
                total_custom,
                total_comm,
            )
    except Exception as e:
        log.error(f"migrate_nuclei_result_template_source error: {e}")


def migrate_host_discovery_auto_to_skip():
    """
    将存量活跃配置中的旧主机存活探测模式 auto 幂等迁移为 skip（-Pn 直扫）：
    - policy.policy.ip_config.host_discovery_mode
    - scheduler.options.host_discovery_mode
    - scheduler.monitor_options.host_discovery_mode
    不改写历史 task 文档中的 options.host_discovery_mode，保留审计原值。
    """
    import logging
    log = logging.getLogger()
    try:
        policy_res = conn_db("policy").update_many(
            {"policy.ip_config.host_discovery_mode": "auto"},
            {"$set": {"policy.ip_config.host_discovery_mode": "skip"}},
        )
        scheduler_col = conn_db("scheduler")
        sched_opt_res = scheduler_col.update_many(
            {"options.host_discovery_mode": "auto"},
            {"$set": {"options.host_discovery_mode": "skip"}},
        )
        sched_mon_res = scheduler_col.update_many(
            {"monitor_options.host_discovery_mode": "auto"},
            {"$set": {"monitor_options.host_discovery_mode": "skip"}},
        )
        total = policy_res.modified_count + sched_opt_res.modified_count + sched_mon_res.modified_count
        if total:
            log.info(
                "migrate_host_discovery_auto_to_skip migrated: policy=%s, scheduler.options=%s, scheduler.monitor_options=%s",
                policy_res.modified_count,
                sched_opt_res.modified_count,
                sched_mon_res.modified_count,
            )
    except Exception as e:
        log.error(f"migrate_host_discovery_auto_to_skip error: {e}")


def migrate_heal_cascade_and_derived_assets(run_in_thread=True):
    """
    一次性幂等存量库自愈迁移（带 system_config 原子领取哨兵，防多 Worker 启动并发重复执行）：
      1. 清理 13 张 asset_* 与 scheduler 中 scope_id 已不存在于 asset_scope 的历史孤儿记录
      2. 基于存活宿主表重算所有存量资产组的 asset_cip / asset_stat_finger / asset_service
      3. 基于存活 ip 宿主表修复存量任务 cip 丢失的 domain_list
      4. 递增跨进程缓存版本号并写入 completed 哨兵
    """
    import logging
    import time

    sentinel_id = "migration_cascade_heal_v1"
    stale_timeout = 1800  # 30 分钟超时重入保护

    def _run_heal():
        log = logging.getLogger()
        cfg_col = conn_db("system_config")
        now = time.time()

        # 初始化哨兵文档（幂等）
        try:
            cfg_col.update_one(
                {"_id": sentinel_id},
                {"$setOnInsert": {"status": "pending", "updated_at": 0}},
                upsert=True,
            )
            claimed = cfg_col.find_one_and_update(
                {
                    "_id": sentinel_id,
                    "$or": [
                        {"status": {"$in": ["pending", "failed"]}},
                        {"status": "running", "updated_at": {"$lt": now - stale_timeout}},
                    ],
                },
                {"$set": {"status": "running", "updated_at": now}},
            )
        except Exception as claim_err:
            log.warning(f"Failed to claim {sentinel_id}: {claim_err}")
            return

        if not claimed:
            return

        try:
            from app.services.asset_cascade_service import (
                ASSET_COLLECTIONS,
                bump_asset_cache_versions,
                rebuild_scope_derived_collections,
                rebuild_task_derived_collections,
            )

            from bson import ObjectId
            live_scope_ids = {str(d["_id"]) for d in conn_db("asset_scope").find({}, {"_id": 1})}

            # 1. 清理历史孤儿 asset_* 与 scheduler 记录
            orphan_cleaned = 0
            for col_name in list(ASSET_COLLECTIONS) + ["scheduler"]:
                try:
                    col = conn_db(col_name)
                    distinct_sids = [str(s) for s in col.distinct("scope_id") if s]
                    orphan_sids = [s for s in distinct_sids if s not in live_scope_ids]
                    for i in range(0, len(orphan_sids), 500):
                        chunk = orphan_sids[i:i + 500]
                        # A scope may have been created since live_scope_ids was read.
                        candidates = [sid for sid in chunk if ObjectId.is_valid(sid)]
                        keys = candidates + [ObjectId(sid) for sid in candidates]
                        parents = conn_db("asset_scope").find({"_id": {"$in": keys}}, {"_id": 1})
                        present = {str(doc["_id"]).lower() for doc in parents}
                        missing = [sid for sid in candidates if sid.lower() not in present]
                        if not missing:
                            continue
                        res = col.delete_many({"scope_id": {"$in": missing}})
                        orphan_cleaned += getattr(res, "deleted_count", 0)
                except Exception as col_err:
                    raise RuntimeError(f"Cascade heal orphan cleanup failed on {col_name}") from col_err

            # 2. 基于存活宿主表重算所有存量资产组的三大派生表
            if live_scope_ids:
                rebuild_scope_derived_collections(list(live_scope_ids))

            # 3. 修复存量任务 cip 丢失 domain_list 的记录（历史 gen_cip_map have_domain_flag Bug 残留）
            try:
                suspect_tids = set(
                    str(tid)
                    for tid in conn_db("cip").distinct("task_id", {"domain_count": 0})
                    if tid
                )
                if suspect_tids:
                    tids_needing_fix = []
                    suspect_list = list(suspect_tids)
                    for i in range(0, len(suspect_list), 500):
                        chunk = suspect_list[i:i + 500]
                        has_domain_tids = conn_db("ip").distinct(
                            "task_id",
                            {"task_id": {"$in": chunk}, "domain.0": {"$exists": True}},
                        )
                        tids_needing_fix.extend(str(t) for t in has_domain_tids if t)
                    if tids_needing_fix:
                        rebuild_task_derived_collections(tids_needing_fix, targets=("cip",))
            except Exception as cip_err:
                log.warning(f"Cascade heal task cip domain_list repair failed: {cip_err}")

            bump_asset_cache_versions()
            cfg_col.update_one(
                {"_id": sentinel_id},
                {
                    "$set": {
                        "status": "completed",
                        "updated_at": time.time(),
                        "orphan_cleaned": orphan_cleaned,
                        "healed_scopes": len(live_scope_ids),
                    }
                },
            )
            log.info(
                f"Completed {sentinel_id}: orphan_cleaned={orphan_cleaned}, healed_scopes={len(live_scope_ids)}"
            )
        except Exception as e:
            log.error(f"{sentinel_id} failed: {e}", exc_info=True)
            try:
                cfg_col.update_one(
                    {"_id": sentinel_id},
                    {"$set": {"status": "failed", "updated_at": time.time(), "error": str(e)}},
                )
            except Exception:
                pass

    if run_in_thread:
        threading.Thread(target=_run_heal, daemon=True).start()
    else:
        _run_heal()


def migrate_unified_service_assets():
    """
    🛡️【Nmap 端口服务与 Python 插件服务单端点融合平滑迁移】
    1. 移除旧版 service 上按 (task_id, service_name) 的唯一索引（允许同任务下多个不同 IP:Port 共享同一 service_name）；
    2. 将存量 service / asset_service 中含 service_info 嵌套数组的聚合文档展开为 (owner_id, ip, port_id) 单端点文档；
    3. 将存量 npoc_service / asset_npoc_service 文档按 (owner_id, ip, port_id) 合流归并入 service / asset_service（校准 service_name 并保留双来源标签与原始发现时间）；
    4. 采用两阶段安全写入（先 upsert 单端点文档，再仅删除旧版嵌套文档），规避中断丢数，并同步刷新受影响任务的 statistic.service_cnt。
    """
    import logging
    import time
    from bson import ObjectId
    from pymongo import UpdateOne
    from app.services.service_fusion import (
        expand_service_doc_to_endpoints,
        merge_endpoint_records,
        normalize_host,
        normalize_port,
    )
    from app.utils.time import curr_date_obj, to_datetime_obj

    log = logging.getLogger()

    # 1. 移除旧版 (task_id, service_name) / (scope_id, service_name) 唯一索引（降级为普通索引）
    for col_name, old_keys in (
        ("service", [("task_id", 1), ("service_name", 1)]),
        ("asset_service", [("scope_id", 1), ("service_name", 1)]),
    ):
        try:
            idx_info = conn_db(col_name).index_information()
            for idx_name, meta in idx_info.items():
                if [(k, int(d)) for k, d in meta.get("key", [])] == old_keys and meta.get("unique", False):
                    conn_db(col_name).drop_index(idx_name)
                    log.info(f"Dropped legacy unique index {idx_name} on {col_name} for per-endpoint service schema.")
        except Exception as idx_err:
            log.warning(f"Failed to check/drop legacy unique index on {col_name}: {idx_err}")

    cfg_col = conn_db("system_config")
    sentinel_id = "migration_unified_service_v1"
    sentinel = cfg_col.find_one({"_id": sentinel_id})
    legacy_query = {
        "$or": [
            {"ip": {"$exists": False}},
            {"ip": None},
            {"ip": ""},
            {"port_id": {"$exists": False}},
            {"port_id": None},
            {"service_info.1": {"$exists": True}},
        ]
    }

    has_legacy_service = conn_db("service").find_one(legacy_query, {"_id": 1}) is not None
    has_legacy_asset_service = conn_db("asset_service").find_one(legacy_query, {"_id": 1}) is not None
    if sentinel and sentinel.get("status") == "completed" and not has_legacy_service and not has_legacy_asset_service:
        return True

    now_ts = time.time()
    cfg_col.update_one(
        {"_id": sentinel_id},
        {"$setOnInsert": {"status": "pending", "updated_at": 0}},
        upsert=True,
    )
    claim_query = {
        "_id": sentinel_id,
        "$or": [
            {"status": {"$in": ["pending", "failed", "error"]}},
            {"status": "running", "updated_at": {"$lt": now_ts - 600}},
        ],
    }
    if has_legacy_service or has_legacy_asset_service:
        claim_query["$or"].append({"status": "completed"})

    claim = cfg_col.update_one(
        claim_query,
        {"$set": {"status": "running", "updated_at": now_ts}},
    )
    if getattr(claim, "modified_count", 1) == 0:
        # 另一个进程正在执行迁移时保守返回 False，避免本进程抢建唯一索引误去重未展开旧数据
        return False

    affected_task_ids = set()
    now_dt = curr_date_obj()

    try:
        for svc_col_name, npoc_col_name, owner_field in (
            ("service", "npoc_service", "task_id"),
            ("asset_service", "asset_npoc_service", "scope_id"),
        ):
            svc_col = conn_db(svc_col_name)
            npoc_col = conn_db(npoc_col_name)
            is_asset_col = owner_field == "scope_id"

            owner_ids = set()
            for d in svc_col.find({}, {owner_field: 1, "_id": 0}):
                if d.get(owner_field):
                    owner_ids.add(str(d[owner_field]))
            for d in npoc_col.find({}, {owner_field: 1, "_id": 0}):
                if d.get(owner_field):
                    owner_ids.add(str(d[owner_field]))

            for oid in owner_ids:
                endpoint_map = {}
                legacy_ids = []
                mixed_keys = set()
                for doc in svc_col.find({owner_field: oid}):
                    top_ip = normalize_host(doc.get("ip"))
                    top_port = normalize_port(doc.get("port_id"))
                    infos = doc.get("service_info")
                    expanded = expand_service_doc_to_endpoints(doc, default_source="nmap")
                    if not top_ip or top_port is None or (isinstance(infos, list) and len(infos) > 1):
                        if not expanded or (isinstance(infos, list) and len(expanded) < len(infos)):
                            raise ValueError("Incomplete legacy service record; preserving source")
                        # A mixed row may itself be the destination of an upsert. Keep its
                        # identity, and never erase a top-level key absent from the array.
                        if top_ip and top_port is not None and not any(
                            (ep["ip"], ep["port_id"]) == (top_ip, top_port) for ep in expanded
                        ):
                            raise ValueError("Ambiguous legacy service record; preserving source")
                        if top_ip and top_port is not None:
                            mixed_keys.add((top_ip, top_port))
                        legacy_ids.append(doc["_id"])
                    for ep in expanded:
                        key = (ep["ip"], ep["port_id"])
                        endpoint_map[key] = merge_endpoint_records(endpoint_map.get(key), ep)

                npoc_docs = list(npoc_col.find({owner_field: oid}))
                for ndoc in npoc_docs:
                    for ep in expand_service_doc_to_endpoints(ndoc, default_source="npoc"):
                        key = (ep["ip"], ep["port_id"])
                        endpoint_map[key] = merge_endpoint_records(
                            endpoint_map.get(key),
                            ep,
                            prefer_incoming_service=True,
                        )

                if not legacy_ids and not npoc_docs:
                    continue

                # 阶段一：两阶段安全写入——先幂等 upsert 所有合并后的单端点文档，保留最早 save_date
                bulk_ops = []
                mixed_ops = []
                for (ip_val, port_val), ep_doc in endpoint_map.items():
                    set_doc = dict(ep_doc)
                    set_doc.pop("_id", None)
                    set_doc[owner_field] = oid
                    saved_dt = to_datetime_obj(set_doc.get("save_date")) or now_dt
                    set_doc["save_date"] = saved_dt
                    if is_asset_col:
                        upd_dt = to_datetime_obj(set_doc.get("update_date")) or saved_dt
                        set_doc["update_date"] = upd_dt
                    ops = mixed_ops if (ip_val, port_val) in mixed_keys else bulk_ops
                    ops.append(
                        UpdateOne(
                            {owner_field: oid, "ip": ip_val, "port_id": port_val},
                            {"$set": set_doc},
                            upsert=True,
                        )
                    )

                # Write new rows before replacing any source that is also a destination.
                for ops in (bulk_ops, mixed_ops):
                    for i in range(0, len(ops), 1000):
                        svc_col.bulk_write(ops[i:i + 1000], ordered=False)

                # 阶段二：新单端点文档确认落盘后，再清理被展开的旧嵌套聚合文档
                if legacy_ids:
                    for i in range(0, len(legacy_ids), 1000):
                        svc_col.delete_many({"_id": {"$in": legacy_ids[i:i + 1000]}, **legacy_query})

                if owner_field == "task_id":
                    affected_task_ids.add(oid)

        # Unowned or concurrently inserted rows were never verified by the migration.
        if any(conn_db(name).find_one(legacy_query, {"_id": 1}) for name in ("service", "asset_service")):
            raise ValueError("Unmigrated legacy records remain; skipping unique index creation")

        # 刷新受影响任务的 statistic.service_cnt
        task_col = conn_db("task")
        for tid in affected_task_ids:
            if ObjectId.is_valid(tid):
                try:
                    cnt = conn_db("service").count_documents({"task_id": tid})
                    task_col.update_one(
                        {"_id": ObjectId(tid), "statistic": {"$type": "object"}},
                        {"$set": {"statistic.service_cnt": cnt}},
                    )
                except Exception:
                    pass

        cfg_col.update_one(
            {"_id": sentinel_id},
            {"$set": {"status": "completed", "updated_at": time.time(), "migrated_tasks": len(affected_task_ids)}},
            upsert=True,
        )
        return True
    except Exception as ex:
        log.error(f"migrate_unified_service_assets failed: {ex}", exc_info=True)
        try:
            cfg_col.update_one(
                {"_id": sentinel_id},
                {"$set": {"status": "failed", "updated_at": time.time(), "error": str(ex)}},
                upsert=True,
            )
        except Exception:
            pass
        return False


def migrate_asset_discovery_timestamps(run_async=False, batch_size=500, pause_seconds=0.02):
    """
    幂等补齐并归一化 26 张资产集合（13 张任务表 + 13 张资产组表）的发现时间 save_date 与更新时间 update_date：
    1. 将存量字符串格式时间转换为本地时区 BSON datetime（精确到秒）；
    2. 为缺失 save_date 的历史文档使用 MongoDB _id 内嵌创建时间（换算本地时区）自动回填；
    3. 为资产组集合缺失 update_date 的历史文档对齐至 save_date。
    使用 system_config 哨兵（migration_asset_discovery_timestamps）防止重复全表扫描与多容器并发重入；
    服务启动阶段以 run_async=True 在后台守护线程分批低负载执行，避免阻塞 Web 启动。
    """
    import datetime
    import logging
    import time
    from pymongo import UpdateOne
    from app.utils.time import curr_date_obj, to_datetime_obj

    logger = logging.getLogger()
    sentinel_id = "migration_asset_discovery_timestamps"
    cfg_col = conn_db("system_config")

    existing = cfg_col.find_one({"_id": sentinel_id})
    if existing and existing.get("status") == "completed":
        return 0

    now_ts = time.time()
    # 原子抢占迁移执行权：仅当未完成且无活跃执行线程（10分钟心跳）时允许启动
    cfg_col.update_one(
        {"_id": sentinel_id},
        {"$setOnInsert": {"status": "pending", "updated_at": 0, "migrated_count": 0}},
        upsert=True,
    )
    claim = cfg_col.update_one(
        {
            "_id": sentinel_id,
            "$or": [
                {"status": {"$in": ["pending", "error", "idle"]}},
                {"status": "running", "updated_at": {"$lt": now_ts - 600}},
            ],
        },
        {"$set": {"status": "running", "started_at": now_ts, "updated_at": now_ts}},
    )
    if claim.modified_count == 0:
        return 0

    task_collections = (
        "site", "domain", "ip", "cert", "service", "fileleak", "url",
        "cip", "stat_finger", "wih", "vuln", "nuclei_result", "npoc_service",
    )
    asset_collections = tuple(f"asset_{name}" for name in task_collections)

    def _execute():
        if run_async:
            # 避开 gunicorn --preload fork 窗口，确保主进程完成 worker 派生后再启动批量迁移
            time.sleep(3)
        now_dt = curr_date_obj()
        total_updated = 0
        had_error = False
        last_error = ""

        def _migrate_collection(col_name, is_asset):
            col = conn_db(col_name)
            need_conditions = [
                {"save_date": {"$exists": False}},
                {"save_date": None},
                {"save_date": ""},
                {"save_date": {"$type": "string"}},
            ]
            if is_asset:
                need_conditions.extend([
                    {"update_date": {"$exists": False}},
                    {"update_date": None},
                    {"update_date": ""},
                    {"update_date": {"$type": "string"}},
                ])
            else:
                need_conditions.append({"update_date": {"$type": "string"}})

            query = {"$or": need_conditions}
            cursor = col.find(query, {"_id": 1, "save_date": 1, "update_date": 1}).batch_size(batch_size)
            ops = []
            updated = 0

            for doc in cursor:
                raw_save = doc.get("save_date")
                raw_upd = doc.get("update_date")
                oid_dt = to_datetime_obj(None, fallback_oid=doc.get("_id"))
                parsed_save = to_datetime_obj(raw_save)
                parsed_upd = to_datetime_obj(raw_upd)

                set_fields = {}
                if is_asset:
                    if parsed_save is not None:
                        target_save = parsed_save
                    elif parsed_upd is not None and oid_dt is not None:
                        target_save = min(parsed_upd, oid_dt)
                    else:
                        target_save = parsed_upd or oid_dt or now_dt
                    target_upd = parsed_upd or target_save

                    if not isinstance(raw_save, datetime.datetime) or raw_save != target_save:
                        set_fields["save_date"] = target_save
                    if not isinstance(raw_upd, datetime.datetime) or raw_upd != target_upd:
                        set_fields["update_date"] = target_upd
                else:
                    target_save = parsed_save or parsed_upd or oid_dt or now_dt
                    if not isinstance(raw_save, datetime.datetime) or raw_save != target_save:
                        set_fields["save_date"] = target_save
                    if isinstance(raw_upd, str) and parsed_upd is not None:
                        set_fields["update_date"] = parsed_upd

                if set_fields:
                    ops.append(UpdateOne({"_id": doc["_id"]}, {"$set": set_fields}))
                    if len(ops) >= batch_size:
                        col.bulk_write(ops, ordered=False)
                        updated += len(ops)
                        ops.clear()
                        cfg_col.update_one(
                            {"_id": sentinel_id},
                            {"$set": {
                                "updated_at": time.time(),
                                "current_collection": col_name,
                                "migrated_count": total_updated + updated,
                            }},
                        )
                        if run_async and pause_seconds > 0:
                            time.sleep(pause_seconds)

            if ops:
                col.bulk_write(ops, ordered=False)
                updated += len(ops)
            return updated

        try:
            for col_name in task_collections:
                try:
                    total_updated += _migrate_collection(col_name, is_asset=False)
                except Exception as col_ex:
                    had_error = True
                    last_error = f"{col_name}: {col_ex}"
                    logger.error(f"migrate_asset_discovery_timestamps failed on {col_name}: {col_ex}", exc_info=True)
            for col_name in asset_collections:
                try:
                    total_updated += _migrate_collection(col_name, is_asset=True)
                except Exception as col_ex:
                    had_error = True
                    last_error = f"{col_name}: {col_ex}"
                    logger.error(f"migrate_asset_discovery_timestamps failed on {col_name}: {col_ex}", exc_info=True)

            if had_error:
                cfg_col.update_one(
                    {"_id": sentinel_id},
                    {"$set": {
                        "status": "error",
                        "updated_at": time.time(),
                        "migrated_count": total_updated,
                        "error": last_error,
                    }},
                )
            else:
                cfg_col.update_one(
                    {"_id": sentinel_id},
                    {"$set": {
                        "status": "completed",
                        "updated_at": time.time(),
                        "completed_at": time.time(),
                        "migrated_count": total_updated,
                        "current_collection": "",
                    }},
                )
                logger.info(f"migrate_asset_discovery_timestamps: completed ({total_updated} documents normalized/backfilled).")
        except Exception as ex:
            logger.error(f"migrate_asset_discovery_timestamps fatal error: {ex}", exc_info=True)
            cfg_col.update_one(
                {"_id": sentinel_id},
                {"$set": {"status": "error", "updated_at": time.time(), "error": str(ex)}},
            )
        return total_updated

    if run_async:
        threading.Thread(target=_execute, name="migrate-discovery-timestamps", daemon=True).start()
        return 0
    return _execute()


def backfill_terminal_task_statistics(run_async=False):
    """
    一次性后台补齐存量已结束（done/stop/error）且缺失 statistic 核心计数的任务记录。
    复用 recalculate_tasks_statistics 恒定 O(13) 并发聚合批处理，通过 system_config 哨兵保证幂等。
    """
    def _execute():
        import logging
        import time
        log = logging.getLogger()
        sys_db = conn_db("system_config")
        sentinel_id = "migration_backfill_terminal_task_statistics_v1"
        record = sys_db.find_one({"_id": sentinel_id})
        if record and record.get("status") == "completed":
            return 0

        missing_query = {
            "status": {"$in": ["done", "stop", "error"]},
            "$or": [
                {"statistic": {"$exists": False}},
                {"statistic": None},
                {"statistic": {"$not": {"$type": "object"}}},
                {"statistic.site_cnt": {"$exists": False}},
                {"statistic.domain_cnt": {"$exists": False}},
                {"statistic.ip_cnt": {"$exists": False}},
                {"statistic.wih_cnt": {"$exists": False}},
                {"statistic.vuln_cnt": {"$exists": False}},
                {"statistic.nuclei_result_cnt": {"$exists": False}},
            ],
        }

        try:
            task_ids = [
                str(doc["_id"])
                for doc in conn_db("task").find(missing_query, {"_id": 1})
                if doc.get("_id") is not None
            ]
            backfilled = 0
            if task_ids:
                from app.services.asset_cascade_service import recalculate_tasks_statistics
                batch_size = 200
                for i in range(0, len(task_ids), batch_size):
                    batch = task_ids[i:i + batch_size]
                    recalculate_tasks_statistics(batch)
                    backfilled += len(batch)
                log.info(f"backfill_terminal_task_statistics: backfilled {backfilled} terminal tasks.")

            sys_db.update_one(
                {"_id": sentinel_id},
                {"$set": {"status": "completed", "completed_at": time.time(), "backfilled_count": backfilled}},
                upsert=True,
            )
            return backfilled
        except Exception as exc:
            log.error(f"backfill_terminal_task_statistics error: {exc}", exc_info=True)
            return 0

    if run_async:
        threading.Thread(target=_execute, name="backfill-terminal-task-stats", daemon=True).start()
        return 0
    return _execute()


def start_deferred_asset_migrations():
    """
    以单一后台守护线程串行编排派生表自愈、存量终态任务统计补齐与 26 集合发现时间归一化迁移：
    先避开 gunicorn --preload fork 窗口，再顺序执行自愈重建、统计回填与时间戳归一化，规避双后台线程并发读写同一集合的竞态。
    """
    def _runner():
        import logging
        import time
        log = logging.getLogger()
        time.sleep(3)
        for name, fn in (
            ("migrate_heal_cascade_and_derived_assets", lambda: migrate_heal_cascade_and_derived_assets(run_in_thread=False)),
            ("backfill_terminal_task_statistics", lambda: backfill_terminal_task_statistics(run_async=False)),
            ("migrate_asset_discovery_timestamps", lambda: migrate_asset_discovery_timestamps(run_async=False)),
        ):
            try:
                fn()
            except Exception as ex:
                log.error(f"Deferred startup migration '{name}' failed: {ex}", exc_info=True)

    threading.Thread(target=_runner, name="arl-deferred-migrations", daemon=True).start()


def arl_update():
    if is_run_flask_routes():
        return

    import time
    db = conn_db('system_config')
    now = time.time()
    
    # 尝试初始化锁记录，使用 upsert 和 $setOnInsert 避免 DuplicateKeyError
    db.update_one(
        {"_id": "init_lock"},
        {"$setOnInsert": {"status": "idle", "locked_at": 0, "last_completed_at": 0}},
        upsert=True
    )

    # 兼容 v1.2.1 及更早版本的锁状态："completed" 迁移为 "idle"，
    # 否则存量 init_lock 停留在旧版完成态，新版抢占条件永不命中导致迁移逻辑（索引/补齐/收敛）永久跳过
    db.update_one(
        {"_id": "init_lock", "status": "completed"},
        {"$set": {"status": "idle", "last_completed_at": 0}}
    )

    # 检查并释放过期的死锁（超过60秒未完成）
    stale_time = now - 60
    db.update_one(
        {"_id": "init_lock", "status": "processing", "locked_at": {"$lt": stale_time}},
        {"$set": {"status": "idle"}}
    )
    
    # 尝试抢占初始化锁：允许在 idle 或初次 pending 时抢占，且距离上次完成时间至少大于 15 秒（避免同一次启动中多 Worker 重复执行）
    result = db.update_one(
        {
            "_id": "init_lock",
            "$or": [
                {"status": {"$in": ["pending", "idle"]}, "last_completed_at": {"$lt": now - 15}},
                {"status": {"$in": ["pending", "idle"]}, "last_completed_at": {"$exists": False}}
            ]
        },
        {"$set": {"status": "processing", "locked_at": now}}
    )
    
    # 如果没拿到锁，说明已有其他进程正在处理或刚刚处理完毕
    if result.modified_count == 0:
        return

    def _run_step(name, func):
        """单步兜底：任一增量步骤异常都不得连带跳过其后的迁移/清理，且必须留痕便于定位毒插件"""
        try:
            func()
        except Exception as e:
            import logging
            logging.getLogger().error(f"arl_update step '{name}' failed: {e}", exc_info=True)

    try:
        _run_step("ensure_builtin_dicts", ensure_builtin_dicts)
        _run_step("fingerprint_info_update", fingerprint_info_update)
        _run_step("update_task_tag", update_task_tag)
        _run_step("create_index", create_index)
        _run_step("migrate_user_sessions", migrate_user_sessions)
        _run_step("npoc_info_update", npoc_info_update)
        _run_step("cleanup_asset_scope_dead_fields", cleanup_asset_scope_dead_fields)
        _run_step("migrate_asset_scope_domain_status", migrate_asset_scope_domain_status)
        _run_step("migrate_asset_site_pending_test_tag", migrate_asset_site_pending_test_tag)
        _run_step("heal_historical_invalid_sites", heal_historical_invalid_sites)
        _run_step("migrate_asset_cip_merge", migrate_asset_cip_merge)
        _run_step("migrate_geo_ip_data", migrate_geo_ip_data)
        _run_step("heal_polluted_site_fingers", heal_polluted_site_fingers)
        _run_step("backfill_icp_task_synced_scopes", backfill_icp_task_synced_scopes)
        _run_step("migrate_asset_group_sort_order", migrate_asset_group_sort_order)
        _run_step("migrate_performance_config_schema", migrate_performance_config_schema)
        _run_step("normalize_threat_radar_configs", normalize_threat_radar_configs)
        _run_step("backfill_cve_last_pushed_at", backfill_cve_last_pushed_at)
        _run_step("update_policy_schema", update_policy_schema)
        _run_step("heal_stale_updating_icp_tasks", heal_stale_updating_icp_tasks)
        _run_step("migrate_icp_auto_group_intent", migrate_icp_auto_group_intent)
        _run_step("ensure_mcp_governance_schema", ensure_mcp_governance_schema)
        _run_step("ensure_packet_lease_schema", ensure_packet_lease_schema)
        _run_step("ensure_proxy_config_schema", ensure_proxy_config_schema)
        _run_step("migrate_nuclei_push_options", migrate_nuclei_push_options)
        _run_step("migrate_osint_dual_track_and_egress_config", migrate_osint_dual_track_and_egress_config)
        _run_step("migrate_query_plugin_defaults", migrate_query_plugin_defaults)
        _run_step("migrate_query_plugin_alienvault_key", migrate_query_plugin_alienvault_key)
        _run_step("migrate_nuclei_result_template_source", migrate_nuclei_result_template_source)
        _run_step("migrate_host_discovery_auto_to_skip", migrate_host_discovery_auto_to_skip)
        _run_step("start_deferred_asset_migrations", start_deferred_asset_migrations)
        db.update_one({"_id": "init_lock"}, {"$set": {"status": "idle", "last_completed_at": time.time()}})
    except Exception as e:
        import logging
        logging.getLogger().error(f"Failed to complete arl_update: {e}")
        db.update_one({"_id": "init_lock"}, {"$set": {"status": "idle", "locked_at": 0}}, upsert=True)


# 创建锁，防止多线程同时更新
lock = threading.Lock()


def npoc_info_update():
    from app.services.npoc import NPoC
    with lock:
        n = NPoC()
        db = conn_db('poc')
        existing_names = set(db.distinct('plugin_name'))
        missing_names = set(n.plugin_name_list) - existing_names
        if missing_names:
            # 仅增量同步新增插件，避免全量 sync_to_db 覆盖既有插件元数据与 update_date
            # 已通过 POST /poc/delete/ 删除的插件会同时移除磁盘脚本，重启后不再加载，天然不复活
            n.sync_to_db(names=missing_names)


# 判断是否是-m flask routes 模式运行
def is_run_flask_routes():
    if len(sys.argv) == 2:
        if "flask/__main__.py" in sys.argv[0]:
            if sys.argv[1] == "routes":
                return True

    return False
