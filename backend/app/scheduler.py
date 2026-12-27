import datetime
import os
import sys
from bson import ObjectId
from bson.errors import InvalidId
from pymongo import UpdateOne
from pymongo.errors import PyMongoError
from app.utils import conn_db as conn, curr_date
from app import utils
import time
from app.modules import CeleryAction, SchedulerStatus, AssetScopeType, TaskStatus, CeleryRoutingKey, TaskTag
from app.helpers import task_schedule, asset_site_monitor, asset_wih_monitor

logger = utils.get_logger()

domain_monitor_options = {
    'domain_brute': True,
    'domain_brute_type': 'big',
    'alt_dns': False,
    'arl_search': True,
    'port_scan_type': 'top100',
    'port_scan': True,
    'dns_query_plugin': True,
    'site_identify': False,
    'site_capture': True
}

ip_monitor_options = {
    'port_scan_type': 'top100',
    'port_scan': True,
    'site_identify': False,
    'site_capture': True
}


def create_scheduler_job(domain, scope_id, interval, scope_type, name="", custom_options=None):
    logger.info("add {} job {} {} {}".format(scope_type, interval, domain, scope_id))
    current_time = int(time.time()) + 30
    
    if custom_options is None:
        if scope_type == AssetScopeType.DOMAIN:
            custom_options = domain_monitor_options.copy()
        elif scope_type == AssetScopeType.IP:
            custom_options = ip_monitor_options.copy()
        else:
            custom_options = {}

    if scope_type == AssetScopeType.IP:
        custom_options.update({
            "domain_brute": False,
            "alt_dns": False,
            "dns_query_plugin": False,
            "arl_search": False
        })

    item = {
        "domain": domain,
        "scope_id": scope_id,
        "interval": interval,
        "next_run_time": current_time,
        "next_run_date": utils.time2date(current_time),
        "last_run_time": 0,
        "last_run_date": "-",
        "run_number": 0,
        "status": SchedulerStatus.RUNNING,
        "monitor_options": custom_options,
        "name": name,
        "scope_type": scope_type
    }
    conn('scheduler').insert_one(item)
    return str(item["_id"])

def add_scheduler(domain, scope_id, options=None, interval=60 * 1, name="", scope_type=AssetScopeType.DOMAIN):
    return create_scheduler_job(domain, scope_id, interval, scope_type, name, options)

def add_asset_site_monitor_job(scope_id, name, interval=60 * 1):
    return create_scheduler_job("资产站点更新", scope_id, interval, "site_update_monitor", name)

def add_asset_wih_monitor_job(scope_id, name, interval=60 * 1):
    return create_scheduler_job("资产组 WIH 更新", scope_id, interval, "wih_update_monitor", name)


def delete_scheduler(scheduler_id):
    ret = conn("scheduler").delete_one({"_id": ObjectId(scheduler_id)})
    return ret


def stop_scheduler(scheduler_id):
    item = find_scheduler(scheduler_id)
    item["next_run_date"] = "-"
    item["next_run_time"] = sys.maxsize
    item["status"] = SchedulerStatus.STOP
    query = {"_id": ObjectId(scheduler_id)}
    ret = conn('scheduler').find_one_and_replace(query, item)
    return ret


def recover_scheduler(scheduler_id):
    current_time = int(time.time()) + 30
    item = find_scheduler(scheduler_id)

    next_run_time = current_time + item["interval"]
    item["next_run_date"] = utils.time2date(next_run_time)
    item["next_run_time"] = next_run_time
    item["status"] = SchedulerStatus.RUNNING
    query = {"_id": ObjectId(scheduler_id)}
    ret = conn('scheduler').find_one_and_replace(query, item)
    return ret


def run_scheduler(scheduler_id):
    item = find_scheduler(scheduler_id)
    if not item:
        return False

    if item.get("status") == SchedulerStatus.STOP:
        recover_scheduler(scheduler_id)
        item = find_scheduler(scheduler_id)

    domain = item["domain"]
    scope_id = item["scope_id"]
    options = item["monitor_options"]
    name = item["name"]
    scope_type = item.get("scope_type")

    if not scope_type:
        scope_type = AssetScopeType.DOMAIN

    if scope_type == "site_update_monitor":
        asset_site_monitor.submit_asset_site_monitor_job(scope_id=scope_id,
                                                         name=name,
                                                         scheduler_id=str(item["_id"]))

    elif scope_type == "wih_update_monitor":
        asset_wih_monitor.submit_asset_wih_monitor_job(scope_id=scope_id,
                                                       name=name,
                                                       scheduler_id=str(item["_id"]))

    else:
        submit_scheduler(domain=domain, scheduler_id=str(item["_id"]),
                   scope_id=scope_id, options=options,
                   name=name, scope_type=scope_type)

    return True


def find_scheduler(scheduler_id):
    query = {"_id": ObjectId(scheduler_id)}
    item = conn('scheduler').find_one(query)
    return item


def all_scheduler():
    items = []
    for item in conn('scheduler').find():
        items.append(item)
    return items


def submit_scheduler(domain, scheduler_id, scope_id, options=None, name="", scope_type=AssetScopeType.DOMAIN):
    monitor_options = domain_monitor_options.copy()
    if scope_type == AssetScopeType.IP:
        monitor_options = ip_monitor_options.copy()

    if options is None:
        options = {}

    monitor_options.update(options)

    # 预建 WAITING 任务工单，保证排队可见与全生命周期追踪
    merged_options = monitor_options.copy()
    merged_options.update({
        "scope_id": scope_id,
        "scheduler_id": scheduler_id
    })
    task_record = {
        "name": name,
        "target": domain,
        "start_time": "-",
        "status": TaskStatus.WAITING,
        "type": scope_type,
        "task_tag": TaskTag.MONITOR,
        "end_time": "-",
        "service": [],
        "options": merged_options,
        "scope_id": str(scope_id),
        "celery_id": ""
    }
    insert_res = conn('task').insert_one(task_record)
    task_id = str(insert_res.inserted_id)

    task_data = {
        "domain": domain,
        "scope_id": scope_id,
        "scheduler_id": scheduler_id,
        "type": scope_type,
        "monitor_options": monitor_options,
        "name": name,
        "task_id": task_id
    }

    try:
        if scope_type == AssetScopeType.DOMAIN:
            task_options = {
                "celery_action": CeleryAction.DOMAIN_EXEC_TASK,
                "data": task_data
            }
            celery_id = celerytask.arl_task.apply_async(kwargs={'options': task_options}, queue=CeleryRoutingKey.ASSET_TASK_HEAVY)
            conn('task').update_one({"_id": ObjectId(task_id)}, {"$set": {"celery_id": str(celery_id)}})
            logger.info("submit domain job {} {} {} task_id={}".format(celery_id, domain, scope_id, task_id))

        if scope_type == AssetScopeType.IP:
            task_options = {
                "celery_action": CeleryAction.IP_EXEC_TASK,
                "data": task_data
            }
            celery_id = celerytask.arl_task.apply_async(kwargs={'options': task_options}, queue=CeleryRoutingKey.ASSET_TASK_HEAVY)
            conn('task').update_one({"_id": ObjectId(task_id)}, {"$set": {"celery_id": str(celery_id)}})
            logger.info("submit ip job {} {} {} task_id={}".format(celery_id, domain, scope_id, task_id))
    except Exception:
        conn('task').delete_one({"_id": ObjectId(task_id)})
        raise


def update_scheduler_run(scheduler_id):
    curr_time = int(time.time())
    item = find_scheduler(scheduler_id)
    if not item:
        return
    item["next_run_time"] = curr_time + item["interval"]
    item["next_run_date"] = utils.time2date(item["next_run_time"])
    item["last_run_time"] = curr_time
    item["last_run_date"] = utils.time2date(curr_time)
    item["run_number"] += 1
    query = {"_id": item["_id"]}
    conn('scheduler').find_one_and_replace(query, item)

from app import celerytask

DISPATCH_MAP = {
    AssetScopeType.DOMAIN: {
        "action": CeleryAction.DOMAIN_EXEC_TASK,
        "queue": CeleryRoutingKey.ASSET_TASK_HEAVY
    },
    AssetScopeType.IP: {
        "action": CeleryAction.IP_EXEC_TASK,
        "queue": CeleryRoutingKey.ASSET_TASK_HEAVY
    },
    "site_update_monitor": {
        "func": asset_site_monitor.submit_asset_site_monitor_job
    },
    "wih_update_monitor": {
        "func": asset_wih_monitor.submit_asset_wih_monitor_job
    }
}

def asset_monitor_scheduler():
    curr_time = int(time.time())
    query = {
        "status": SchedulerStatus.RUNNING,
        "next_run_time": {"$lte": curr_time}
    }
    due_tasks = conn('scheduler').find(query)
    bulk_updates = []

    for item in due_tasks:
        try:
            scheduler_id_str = str(item["_id"])
            scope_id_str = str(item.get("scope_id", ""))

            # 关口 2：查验关联资产组有效性与监控目标包含关系 (自愈与盲派发阻断 - Issue #48 加固)
            try:
                scope_obj = conn('asset_scope').find_one({"_id": ObjectId(scope_id_str)})
            except InvalidId:
                logger.warning(f"Invalid scope_id '{scope_id_str}' in scheduler {scheduler_id_str}. Auto-deleting orphan scheduler.")
                conn('scheduler').delete_one({"_id": item["_id"]})
                continue
            except PyMongoError as ex:
                logger.error(f"MongoDB error checking scope {scope_id_str} for scheduler {scheduler_id_str}: {ex}. Skipping this run.")
                continue
            except Exception as ex:
                logger.error(f"Unexpected error checking scope {scope_id_str} for scheduler {scheduler_id_str}: {ex}. Skipping this run.")
                continue

            if not scope_obj:
                logger.warning(f"Orphan scheduler detected: scope_id '{scope_id_str}' not found in asset_scope. Auto-deleting scheduler {scheduler_id_str}.")
                conn('scheduler').delete_one({"_id": item["_id"]})
                continue

            scope_type = item.get("scope_type") or AssetScopeType.DOMAIN
            valid_scopes = set(scope_obj.get("scope_array", []))
            target_str = item.get("domain", "")

            # 仅对域名/IP 目标级监控执行 scope_array 包含校验；
            # 组级 site_update_monitor / wih_update_monitor 的 domain 为中文展示名，严禁误判为孤儿删除。
            if scope_type == AssetScopeType.IP and " " in target_str:
                valid_targets = [t for t in target_str.split() if t in valid_scopes]
                if not valid_targets:
                    logger.warning(f"Orphan composite IP scheduler: all targets in '{target_str}' removed from scope {scope_id_str}. Auto-deleting scheduler {scheduler_id_str}.")
                    conn('scheduler').delete_one({"_id": item["_id"]})
                    continue
                item["domain"] = " ".join(valid_targets)
            elif scope_type in (AssetScopeType.DOMAIN, AssetScopeType.IP) and target_str:
                if target_str not in valid_scopes:
                    logger.warning(f"Orphan scheduler detected: target '{target_str}' no longer in scope {scope_id_str}. Auto-deleting scheduler {scheduler_id_str}.")
                    conn('scheduler').delete_one({"_id": item["_id"]})
                    continue

            running_tasks = conn('task').count_documents({
                "options.scheduler_id": scheduler_id_str,
                "status": {"$nin": [TaskStatus.DONE, TaskStatus.ERROR, TaskStatus.STOP]}
            })

            if running_tasks > 0:
                logger.info(f"Task overlap prevented: scheduler {scheduler_id_str} is already running. Skipping this round.")
                next_time = curr_time + item.get("interval", 3600)
                bulk_updates.append(UpdateOne(
                    {"_id": item["_id"]},
                    {"$set": {"next_run_time": next_time, "next_run_date": utils.time2date(next_time)}}
                ))
                continue

            strategy = DISPATCH_MAP.get(scope_type)

            if not strategy:
                logger.error(f"Unknown scope type: {scope_type}")
                continue

            if "func" in strategy:
                strategy["func"](scope_id=item["scope_id"], name=item.get("name", ""), scheduler_id=scheduler_id_str)
            else:
                # 预建 WAITING 任务工单，保证排队可见与全生命周期追踪
                merged_options = (item.get("monitor_options") or {}).copy()
                merged_options.update({
                    "scope_id": item["scope_id"],
                    "scheduler_id": scheduler_id_str
                })
                task_record = {
                    "name": item.get("name", ""),
                    "target": item["domain"],
                    "start_time": "-",
                    "status": TaskStatus.WAITING,
                    "type": scope_type,
                    "task_tag": TaskTag.MONITOR,
                    "end_time": "-",
                    "service": [],
                    "options": merged_options,
                    "scope_id": scope_id_str,
                    "celery_id": ""
                }
                insert_res = conn('task').insert_one(task_record)
                task_id = str(insert_res.inserted_id)

                task_data = {
                    "domain": item["domain"],
                    "scope_id": item["scope_id"],
                    "scheduler_id": scheduler_id_str,
                    "type": scope_type,
                    "monitor_options": item.get("monitor_options", {}),
                    "name": item.get("name", ""),
                    "task_id": task_id
                }
                task_options = {
                    "celery_action": strategy["action"],
                    "data": task_data
                }
                try:
                    celery_id = celerytask.arl_task.apply_async(kwargs={'options': task_options}, queue=strategy["queue"])
                    conn('task').update_one({"_id": ObjectId(task_id)}, {"$set": {"celery_id": str(celery_id)}})
                    logger.info(f"submit {scope_type} job {celery_id} {item['domain']} {item['scope_id']} task_id={task_id}")
                except Exception:
                    conn('task').delete_one({"_id": ObjectId(task_id)})
                    raise

            next_time = curr_time + item.get("interval", 3600)
            bulk_updates.append(UpdateOne(
                {"_id": item["_id"]},
                {"$set": {
                    "next_run_time": next_time,
                    "next_run_date": utils.time2date(next_time),
                    "last_run_time": curr_time,
                    "last_run_date": utils.time2date(curr_time)
                }, "$inc": {"run_number": 1}}
            ))

        except Exception as e:
            logger.exception(f"Scheduler dispatch error for {item.get('_id')}: {str(e)}")

    if bulk_updates:
        try:
            conn('scheduler').bulk_write(bulk_updates, ordered=False)
        except Exception as e:
            logger.error(f"Bulk write error in scheduler: {str(e)}")


def _parse_task_timestamp(val):
    if not val or val == "-":
        return None
    if isinstance(val, (int, float)):
        return float(val)
    if isinstance(val, datetime.datetime):
        if val.tzinfo is not None:
            return val.timestamp()
        return val.timestamp()
    if isinstance(val, str):
        try:
            struct = time.strptime(val, "%Y-%m-%d %H:%M:%S")
            return time.mktime(struct)
        except Exception:
            pass
        try:
            from app.utils.time import date2time
            return date2time(val)
        except Exception:
            pass
        try:
            return utils.parse_datetime(val).timestamp()
        except Exception:
            pass
    return None


def _get_task_latest_activity(task):
    """
    获取任务最近活跃时间戳，按 update_date、update_time、last_updated、start_time 及 _id 生成时间依次探测
    """
    ts_candidates = []
    for field in ["update_date", "update_time", "last_updated", "start_time"]:
        val = task.get(field)
        ts = _parse_task_timestamp(val)
        if ts is not None:
            ts_candidates.append(ts)

    # 兜底：若以上字段均无有效时间，检查 ObjectId 自带的生成时间
    obj_id = task.get("_id")
    if hasattr(obj_id, "generation_time"):
        try:
            ts_candidates.append(obj_id.generation_time.timestamp())
        except Exception:
            pass

    if ts_candidates:
        return max(ts_candidates)
    return None


def icp_auto_group_scheduler():
    """
    企业全景测绘「自动纳管建组」后台消费器

    消费两类事件：
    1. 初次建组：status=done 且 auto_group=true 且 is_partial!=true 且尚未被消费的主任务；
    2. 慢轨增量追补：开启 auto_group 的主任务在关联 ICP 双轨查重子任务回填新域名后置位
       icp_enrich_sync_pending=true，自动将漏网新域名增量同步至对应资产组（含首次 0 域名兜底建组）。
    """
    query = {
        "status": TaskStatus.DONE,
        "auto_group": True,
        "is_partial": {"$ne": True},
        "task_type": {"$ne": "icp_enrich"},
        "$or": [
            {"auto_group_claimed": {"$exists": False}},
            {"auto_group_claimed": False}
        ]
    }

    claimed = []
    for item in conn('icp_task').find(query).limit(20):
        # 原子领取：仅当仍未领取时才置位，避免并发重复消费
        res = conn('icp_task').update_one(
            {"_id": item["_id"],
             "is_partial": {"$ne": True},
             "$or": [{"auto_group_claimed": {"$exists": False}},
                     {"auto_group_claimed": False}]},
            {"$set": {"auto_group_claimed": True, "auto_group_claim_time": utils.curr_date()}}
        )
        if res.modified_count == 1:
            claimed.append(item)

    for item in claimed:
        task_id = str(item["_id"])
        try:
            process_icp_auto_group(item, task_id)
        except Exception as e:
            logger.exception(f"Failed to auto-group icp task {task_id}: {e}")
            conn('icp_task').update_one(
                {"_id": item["_id"]},
                {"$set": {"auto_group_result": "error", "auto_group_msg": str(e)[:500]}}
            )

    # 第二类：慢轨 ICP 回填新域名后的自动增量追补
    inc_query = {
        "status": TaskStatus.DONE,
        "auto_group": True,
        "icp_enrich_sync_pending": True,
    }
    inc_claimed = []
    for item in conn('icp_task').find(inc_query).limit(20):
        res = conn('icp_task').update_one(
            {"_id": item["_id"], "icp_enrich_sync_pending": True},
            {"$set": {"icp_enrich_sync_pending": False, "icp_enrich_sync_claim_time": utils.curr_date()}}
        )
        if res.modified_count == 1:
            inc_claimed.append(item)

    for item in inc_claimed:
        task_id = str(item["_id"])
        try:
            process_icp_enrich_incremental_sync(item, task_id)
        except Exception as e:
            logger.exception(f"Failed to run incremental auto-group sync for task {task_id}: {e}")

    return len(claimed) + len(inc_claimed)


def process_icp_enrich_incremental_sync(task, task_id):
    """ICP 慢轨查出漏网域名回填后，对已开启 auto_group 的主任务自动增量追补进资产组。"""
    from app.routes.icp import build_auto_group_payload, perform_icp_sync

    domains = []
    for asset in conn('icp_asset').find({"task_id": task_id, "query_type": "web"}):
        d = asset.get('domain') or asset.get('ym')
        if d and isinstance(d, str):
            domains.append(d.strip().lower())
    domains = sorted(set(domains))
    if not domains:
        return

    existing_scope_id = str(task.get("synced_scope_id") or task.get("auto_group_scope_id") or "").strip()
    if existing_scope_id:
        payload = {
            "mode": "existing",
            "scope_id": existing_scope_id,
            "group_id": task.get("group_id") or "",
            "selected_domains": domains,
            "auto_scan": bool(task.get("auto_group_scan")),
            "task_type": task.get("auto_group_task_type") or "oneshot",
            "policy_id": task.get("auto_group_policy_id") or "",
            "interval_hours": int(task.get("auto_group_interval_hours") or 24),
        }
        ok, _err, result = perform_icp_sync(task_id, payload)
        if ok:
            logger.info(
                f"Incremental auto-group sync finished for {task_id}: "
                f"+{result.get('insert_count', 0)} domains into scope {existing_scope_id}"
            )
            return

    # 兜底：若天眼查阶段 0 域名导致此前未建组，现由 ICP 补出域名后自动完成建组
    payload = build_auto_group_payload(task, domains)
    ok, _err, result = perform_icp_sync(task_id, payload)
    logger.info(f"Fallback auto-group creation after ICP enrich for {task_id}: {len(domains)} domains, ok={ok}")


def osint_egress_alert_scheduler():
    """
    消费 OSINT 企业测绘全出口封禁挂起/超时告警事件，通过 unified_push 发送去重通知。
    """
    from app.utils.push import unified_push

    col = conn('icp_task')
    sent = 0
    for item in col.find({"egress_alert_pending": {"$exists": True}}).limit(20):
        alert = item.get("egress_alert_pending")
        if not isinstance(alert, dict):
            col.update_one({"_id": item["_id"]}, {"$unset": {"egress_alert_pending": ""}})
            continue
        # 原子摘除待消费事件，规避多实例重复推送
        res = col.update_one(
            {"_id": item["_id"], "egress_alert_pending": alert},
            {"$unset": {"egress_alert_pending": ""}},
        )
        if getattr(res, "modified_count", 0) != 1:
            continue

        event = str(alert.get("event") or "")
        scope = str(alert.get("scope") or "miit")
        scope_label = "工信部 ICP" if scope == "miit" else "天眼查"
        task_name = item.get("name") or item.get("target") or str(item["_id"])
        reason = alert.get("reason") or "所有可用出口均被封禁"
        probe_min = max(1, int(round(int(alert.get("probe_interval_sec") or 600) / 60)))
        max_wait_sec = int(alert.get("max_wait_sec") or 0)
        cap_desc = f"{max_wait_sec // 3600} 小时" if max_wait_sec >= 3600 else (f"{max_wait_sec // 60} 分钟" if max_wait_sec > 0 else "不限时")

        if event == "wait_started":
            title = f"[ARL-Next] 企业测绘出口全封禁告警：{task_name}"
            content = (
                f"任务名称：{task_name}\n"
                f"受阻服务：{scope_label}\n"
                f"阻断原因：{reason}\n"
                f"当前状态：本机直连与所有绑定代理均被封禁，任务已进入挂起自愈等待。\n"
                f"自动探活：每约 {probe_min} 分钟探测一次是否解封（最大等待上限：{cap_desc}）。\n"
                f"处理建议：前往「系统设置 -> 代理与出口策略」新增可用代理节点或重置冷却，任务将在 5 秒内自动唤醒恢复。"
            )
        elif event == "wait_timeout":
            title = f"[ARL-Next] 企业测绘封禁等待超时中止：{task_name}"
            content = (
                f"任务名称：{task_name}\n"
                f"受阻服务：{scope_label}\n"
                f"阻断原因：{reason}\n"
                f"探测轮次：已连续探活 {alert.get('wait_rounds', 0)} 轮，达到等待上限（{cap_desc}）。\n"
                f"处理结果：任务已保留精确断点并安全中止（已抓取资产完整保留）。补充可用代理或解封后，可在任务详情页一键点击「补跑未完成部分」。"
            )
        else:
            continue

        try:
            if unified_push("osint_egress_alert", title, content):
                sent += 1
        except Exception as e:
            logger.warning(f"osint_egress_alert_scheduler push error for {item.get('_id')}: {e}")
    return sent


def process_icp_auto_group(task, task_id):
    """对单个已完成的企业测绘任务执行自动建组与资产入库"""
    from app.routes.icp import build_auto_group_payload, perform_icp_sync

    domains = []
    for asset in conn('icp_asset').find({"task_id": task_id, "query_type": "web"}):
        d = asset.get('domain') or asset.get('ym')
        if d and isinstance(d, str):
            domains.append(d.strip().lower())
    domains = sorted(set(domains))

    if not domains:
        logger.info(f"Auto-group skipped for {task_id}: no web domains found")
        conn('icp_task').update_one(
            {"_id": task["_id"]},
            {"$set": {"auto_group_result": "no_domain",
                      "auto_group_msg": "未发现可纳管的网站域名"}}
        )
        return

    payload = build_auto_group_payload(task, domains)
    ok, err_code, result = perform_icp_sync(task_id, payload)

    conn('icp_task').update_one(
        {"_id": task["_id"]},
        {"$set": {
            "auto_group_result": "success" if ok else "error",
            "auto_group_msg": result.get("msg") or result.get("error", ""),
            "auto_group_domain_count": len(domains),
            "auto_group_scope_id": result.get("scope_id") or "",
            "auto_group_time": utils.curr_date()
        }}
    )
    logger.info(f"Auto-group finished for {task_id}: {len(domains)} domains, ok={ok}")


def _get_celery_module():
    mod = sys.modules.get("app.celerytask")
    if mod is not None:
        return mod
    import importlib
    return importlib.import_module("app.celerytask")


def _load_worker_boot_maps():
    worker_boot_map = {}
    worker_boot_time_map = {}
    try:
        wi_col = conn('worker_instances')
        if wi_col and hasattr(wi_col, 'find'):
            for wdoc in wi_col.find({}):
                if not isinstance(wdoc, dict) or not wdoc.get("worker_node"):
                    continue
                node = str(wdoc["worker_node"])
                if wdoc.get("boot_id"):
                    worker_boot_map[node] = str(wdoc["boot_id"])
                if isinstance(wdoc.get("boot_time"), (int, float)):
                    worker_boot_time_map[node] = float(wdoc["boot_time"])
    except Exception as we:
        logger.debug(f"Failed to query worker_instances: {we}")
    return worker_boot_map, worker_boot_time_map


def _iter_sorted_docs(col, query, limit=None):
    if not col or not hasattr(col, "find"):
        return []
    cursor = col.find(query)
    if not isinstance(cursor, list) and hasattr(cursor, "sort"):
        cursor = cursor.sort("_id", 1)
        if limit is not None and hasattr(cursor, "limit"):
            cursor = cursor.limit(limit)
        return list(cursor)
    docs = list(cursor)
    docs.sort(key=lambda d: str(d.get("_id", "")))
    if limit is not None:
        return docs[:limit]
    return docs


def _get_waiting_reference_timestamp(task):
    """获取排队任务创建时间与最近一次补发时间中的较晚值，用于宽限窗防竞态。"""
    candidates = []
    requeued_ts = _parse_task_timestamp(task.get("last_requeued_at"))
    if requeued_ts is not None and requeued_ts > 0:
        candidates.append(requeued_ts)
    obj_id = task.get("_id")
    if hasattr(obj_id, "generation_time"):
        try:
            candidates.append(obj_id.generation_time.timestamp())
        except Exception:
            pass
    if candidates:
        return max(candidates)
    return _get_task_latest_activity(task)


_INFLIGHT_STALL_ALERT_TRACKER = {}
DEFAULT_INFLIGHT_STALL_ALERT_SECONDS = 3600
DEFAULT_INFLIGHT_STALL_ALERT_COOLDOWN_SECONDS = 1800


def _get_inflight_stall_alert_seconds():
    raw = os.environ.get("ARL_INFLIGHT_STALL_ALERT_SECONDS")
    if raw is None or str(raw).strip() == "":
        return DEFAULT_INFLIGHT_STALL_ALERT_SECONDS
    try:
        val = int(str(raw).strip())
        if val <= 0:
            return 0
        return max(300, val)
    except (TypeError, ValueError):
        return DEFAULT_INFLIGHT_STALL_ALERT_SECONDS


def _check_inflight_heartbeat_stall(
    col_name,
    task,
    *,
    celery_id,
    active_celery_ids,
    now,
    threshold_seconds,
    cooldown_seconds=DEFAULT_INFLIGHT_STALL_ALERT_COOLDOWN_SECONDS,
    tracker=None,
):
    """对仍在 Celery active 槽位但心跳长期停滞的任务发出限频诊断告警（不自动终止任务）。"""
    state = _INFLIGHT_STALL_ALERT_TRACKER if tracker is None else tracker
    task_id = str(task["_id"])
    if threshold_seconds <= 0 or celery_id not in active_celery_ids:
        return False

    raw_last_updated = task.get("last_updated")
    if not isinstance(raw_last_updated, (int, float)) or raw_last_updated <= 0:
        return False

    stalled_seconds = now - float(raw_last_updated)
    if stalled_seconds < threshold_seconds:
        state.pop(task_id, None)
        return False

    last_alert_at = state.get(task_id)
    if last_alert_at is not None and (now - last_alert_at) < cooldown_seconds:
        return False

    state[task_id] = now
    stalled_minutes = int(stalled_seconds // 60)
    phase = str(task.get("status") or "unknown")
    worker_node = str(task.get("worker_node") or "-")
    logger.warning(
        f"In-flight heartbeat stall detected (alert only, no auto-kill): "
        f"{col_name}/{task_id} (celery_id={celery_id}, worker={worker_node}, "
        f"phase={phase}, stalled={stalled_minutes}m)."
    )
    _write_task_syslog(
        task_id,
        (
            f"【⚠️ 执行心跳停滞告警】任务仍在执行节点 ({worker_node}) 活跃槽位中，"
            f"但心跳已连续 {stalled_minutes} 分钟未更新（当前记录阶段: {phase}），"
            f"可能存在执行进程阻塞。为避免误杀超长扫描任务，系统不会自动强制终止，请按需人工核查或手动停止。"
        ),
        level="WARNING",
    )
    return True


def _write_task_syslog(task_id, message, level="INFO", time_str=None):
    try:
        syslog_col = conn('syslog')
        if hasattr(syslog_col, 'insert_one'):
            syslog_col.insert_one({
                "task_id": str(task_id),
                "message": message,
                "level": level,
                "time": time_str or utils.curr_date(),
                "timestamp": int(time.time()),
            })
    except Exception as log_ex:
        logger.warning(f"Failed to write syslog for task {task_id}: {log_ex}")


def cleanup_zombie_tasks(
    window_seconds=1800,
    max_recovery_attempts=None,
    _stats_out=None,
    _snapshot=None,
):
    """
    🛡️【系统韧性与重启自愈】巡检 `task` 与 `github_task` 的非终态运行中任务：
    1. Celery 活性核验：`active()` 或 `reserved()` 中的任务绝不处置；
    2. Worker 重启与队列联动保护：
       - 若节点已重启 (`worker_rebooted`) 且目标队列仍有 `ready > 0` 消息（原任务可能正在队列中等待重投），
         或 `consuming == 0`（消费者冷启动/备份恢复暂停），或 Broker 探测失败，均暂缓收敛，避免误杀；
       - 当 `consuming > 0` 且 `ready == 0` 确认消息已丢失时，在 `max_recovery_attempts`（默认 2 次）内
         原地重置为 `waiting` 并原子补发重跑；超限或缺少必填参数时保留半程资产收敛为 `ERROR`；
    3. 同代际失联快收敛：节点未重启（`boot_id` 一致）却在线核验未持有该 `celery_id`，直接收敛为 `ERROR`；
    4. 心跳安全时间窗：未确认重启且未收到节点在线确认时，保留 `window_seconds`（默认 30 分钟）防误杀；
    5. 监控任务保留审计：严禁物理删除，收敛为 `ERROR` 后平滑延后调度。
    """
    from app.helpers.task_recovery import (
        NON_RUNNING_TASK_STATUSES,
        PLACEHOLDER_CELERY_ID,
        build_recovery_dispatch,
        claim_and_dispatch_task,
        collect_worker_inspect_snapshot,
        evaluate_queue_group,
        get_max_recovery_attempts,
        infer_target_queue,
        is_worker_rebooted_for_task,
        probe_broker_queues,
    )

    non_running_statuses = list(NON_RUNNING_TASK_STATUSES)
    candidates = []
    for col_name in ("task", "github_task"):
        for doc in _iter_sorted_docs(conn(col_name), {"status": {"$nin": non_running_statuses}}):
            if isinstance(doc, dict) and "_id" in doc:
                candidates.append((col_name, doc))

    if not candidates:
        return 0

    recovery_limit = (
        get_max_recovery_attempts()
        if max_recovery_attempts is None
        else max(0, int(max_recovery_attempts))
    )

    celery_mod = _get_celery_module()
    celery_app = getattr(celery_mod, "celery", None)

    if isinstance(_snapshot, dict):
        queue_stats = _snapshot.get("queue_stats")
        queue_probe_status = _snapshot.get("queue_probe_status")
        active_celery_ids = set(_snapshot.get("active_ids") or ())
        reserved_celery_ids = set(_snapshot.get("reserved_ids") or ())
        responding_workers = set(_snapshot.get("responding_workers") or ())
    else:
        # 先被动探测 RabbitMQ 队列，再读取 Celery active/reserved，消除消息出队瞬间的观察盲区
        queue_stats, queue_probe_status = probe_broker_queues(celery_app, logger=logger)

        active_celery_ids = set()
        reserved_celery_ids = set()
        responding_workers = set()
        try:
            inspector = celery_app.control.inspect(timeout=5.0) if celery_app else None
            snap = collect_worker_inspect_snapshot(inspector, logger=logger)
            active_celery_ids = snap["active_ids"]
            reserved_celery_ids = snap["reserved_ids"]
            # 运行中任务已离开 waiting，同代际快收敛以 active() 响应为准（in_flight_ids 仍含 reserved_ids 兜底保护）
            responding_workers = snap["active_workers"]
            logger.info(
                f"Celery inspect found {len(active_celery_ids)} active, {len(reserved_celery_ids)} reserved tasks "
                f"across {len(responding_workers)} responding workers (queue_probe={queue_probe_status})"
            )
        except Exception as e:
            logger.warning(f"Failed to inspect celery active tasks: {e}")

    in_flight_ids = active_celery_ids | reserved_celery_ids
    worker_boot_map, worker_boot_time_map = _load_worker_boot_maps()

    now = time.time()
    converged_count = 0
    recovered_count = 0
    inflight_stall_alerts = 0
    recovered_task_keys = set()
    stall_alert_threshold = _get_inflight_stall_alert_seconds()
    active_task_ids = set()

    for col_name, task in candidates:
        col = conn(col_name)
        task_id = str(task["_id"])
        celery_id = str(task.get("celery_id", "") or "")
        old_status = task.get("status")

        # a. 若任务的 celery_id 仍在 active 或 reserved 队列中，严禁收敛或补发；
        #    若在 active 中但心跳连续停滞超阈值，仅发出限频可观测告警供人工核查。
        if celery_id and celery_id in in_flight_ids:
            if celery_id in active_celery_ids:
                active_task_ids.add(task_id)
                if _check_inflight_heartbeat_stall(
                    col_name,
                    task,
                    celery_id=celery_id,
                    active_celery_ids=active_celery_ids,
                    now=now,
                    threshold_seconds=stall_alert_threshold,
                ):
                    inflight_stall_alerts += 1
            logger.info(f"Task {col_name}/{task_id} (celery_id: {celery_id}) is in-flight in Celery, skipping.")
            continue

        target_queue = infer_target_queue(task, collection=col_name)
        qinfo = evaluate_queue_group(queue_stats, target_queue)
        latest_act = _get_task_latest_activity(task)
        worker_node = str(task.get("worker_node", "") or "")

        worker_rebooted = is_worker_rebooted_for_task(
            task, worker_boot_map, worker_boot_time_map, target_queue, latest_act
        )
        worker_confirmed_absent = bool(
            not worker_rebooted
            and worker_node
            and worker_node in responding_workers
            and celery_id
            and celery_id != PLACEHOLDER_CELERY_ID
        )

        # b. 重启保护：队列探测失败 / 消费者未上线(或备份恢复暂停) / 队列仍有待投递消息时暂缓处置
        if worker_rebooted:
            if queue_probe_status == "error":
                logger.info(
                    f"Task {col_name}/{task_id} reboot detected but broker queue probe failed, deferring."
                )
                continue
            if qinfo["known"]:
                if qinfo["consuming"] <= 0:
                    logger.info(
                        f"Task {col_name}/{task_id} queue '{target_queue}' has 0 consumers "
                        f"(starting up or paused), deferring recovery."
                    )
                    continue
                if qinfo["ready"] > 0:
                    logger.info(
                        f"Task {col_name}/{task_id} queue '{target_queue}' still has {qinfo['ready']} "
                        f"ready message(s), deferring so RabbitMQ redelivery can run."
                    )
                    continue

        # c. 未确认节点重启且未收到同代际节点在线确认时，保留心跳安全时间窗防误杀
        if not (worker_rebooted or worker_confirmed_absent):
            if latest_act is not None and (now - latest_act) < window_seconds:
                logger.info(
                    f"Task {col_name}/{task_id} (celery_id: {celery_id}) was active {now - latest_act:.1f}s ago "
                    f"(within {window_seconds}s heartbeat window), skipping convergence."
                )
                continue
            if queue_probe_status == "error" or (qinfo["known"] and (qinfo["consuming"] <= 0 or qinfo["ready"] > 0)):
                logger.info(
                    f"Task {col_name}/{task_id} heartbeat window elapsed but queue '{target_queue}' is not drained "
                    f"(probe={queue_probe_status}, qinfo={qinfo}), deferring."
                )
                continue

        # 收敛/恢复前二次回查数据库，防止在 Inspect 期间任务刚好正常完成或被手动停止
        try:
            fresh_doc = col.find_one({"_id": task["_id"]})
            if isinstance(fresh_doc, dict) and fresh_doc.get("status") in non_running_statuses:
                logger.info(
                    f"Task {col_name}/{task_id} already transitioned to {fresh_doc.get('status')}, skipping."
                )
                continue
            if isinstance(fresh_doc, dict):
                task = fresh_doc
                old_status = task.get("status")
        except Exception:
            pass

        # d. 仅针对重启导致消息丢失的任务尝试原地自动恢复（OOM/SIGKILL 已由 handle_task_failure 熔断为 ERROR）
        prev_attempts = int(task.get("recovery_attempts") or 0)
        exhausted_recovery = False
        unrecoverable_payload = False
        if worker_rebooted and qinfo["known"] and qinfo["consuming"] > 0 and qinfo["ready"] == 0:
            if prev_attempts < recovery_limit:
                spec = build_recovery_dispatch(task, collection=col_name)
                if spec is not None:
                    try:
                        utils.clean_task_tmp_files(task_id)
                    except Exception as e:
                        logger.warning(f"Failed to clean temporary disk files before recovering {task_id}: {e}")
                    try:
                        from app.utils.packet_lease import release_task_packet_slots
                        release_task_packet_slots(task_id, collection=conn('packet_phase_lease'))
                    except Exception:
                        pass

                    ok, new_cid, next_attempt = claim_and_dispatch_task(
                        col,
                        task,
                        celery_mod,
                        spec,
                        mode="running",
                        now=now,
                        logger=logger,
                    )
                    if ok:
                        recovered_count += 1
                        recovered_task_keys.add((col_name, task_id))
                        logger.warning(
                            f"Auto-recovered interrupted task {col_name}/{task_id} after worker reboot: "
                            f"prev_status={old_status}, new_celery_id={new_cid}, "
                            f"attempt={next_attempt}/{recovery_limit}"
                        )
                        _write_task_syslog(
                            task_id,
                            (
                                f"【🔄 自动恢复重排队】检测到执行节点重启且队列中已无该任务投递记录"
                                f"（中断阶段: {old_status}），已自动重置为排队中并重新入队"
                                f"（第 {next_attempt}/{recovery_limit} 次）。"
                            ),
                            level="WARNING",
                        )
                        continue
                    # 认领竞争失败或 Broker 临时报错时，留待下一轮巡检，不直接标 ERROR
                    continue
                unrecoverable_payload = True
            else:
                exhausted_recovery = True

        if worker_rebooted:
            if exhausted_recovery:
                fast_tag = "worker_rebooted_max_retries"
                end_reason = "服务重启/异常中断（已达最大自动恢复次数）"
                converge_error_msg = (
                    f"检测到执行节点 {worker_node or target_queue} 重启导致任务中断，"
                    f"已达最大自动恢复次数 ({recovery_limit}/{recovery_limit})，已保留半程资产并收敛"
                )
            elif unrecoverable_payload:
                fast_tag = "worker_rebooted_unrecoverable"
                end_reason = "服务重启/异常中断"
                converge_error_msg = (
                    f"检测到执行节点 {worker_node or target_queue} 已重启，"
                    f"该工单缺少自动重派发所需参数，已保留半程资产并收敛"
                )
            else:
                fast_tag = "worker_rebooted"
                end_reason = "服务重启/异常中断"
                converge_error_msg = f"检测到执行节点 {worker_node} 已重启（代际变更），原任务进程丢失，已快速收敛"
        elif worker_confirmed_absent:
            fast_tag = "worker_confirmed_absent"
            end_reason = "服务重启/异常中断"
            converge_error_msg = f"执行节点 {worker_node} 在线核验未持有该任务进程 (celery_id={celery_id})，已快速收敛"
        else:
            fast_tag = "heartbeat_timeout"
            end_reason = "服务重启/异常中断"
            converge_error_msg = "任务心跳超时失联且 Inspect 未检测到活跃执行，已由看门狗自动收敛"

        # 确认为无法自动恢复的僵尸任务，保留 MongoDB 已入库资产，仅收敛状态与清理磁盘临时文件
        logger.warning(
            f"Converging confirmed zombie task ({fast_tag}): {col_name}/{task_id}, status: {old_status}, "
            f"celery_id: {celery_id}, elapsed since activity: {now - (latest_act or 0):.1f}s"
        )

        try:
            utils.clean_task_tmp_files(task_id)
        except Exception as e:
            logger.warning(f"Failed to clean temporary disk files for zombie task {task_id}: {e}")

        try:
            from app.utils.packet_lease import release_task_packet_slots
            release_task_packet_slots(task_id, collection=conn('packet_phase_lease'))
        except Exception:
            pass

        curr_d = utils.curr_date()
        is_monitor = (col_name == "task" and task.get("task_tag") == "monitor")

        col.update_one(
            {"_id": task["_id"], "status": {"$nin": non_running_statuses}},
            {"$set": {
                "status": TaskStatus.ERROR,
                "end_time": curr_d,
                "end_reason": end_reason,
                "error_msg": converge_error_msg,
            }}
        )

        _write_task_syslog(
            task_id,
            (
                f"【⚠️ 异常收敛 ({fast_tag})】{converge_error_msg}（最后记录阶段: {old_status}），"
                f"已由系统看门狗自动收敛为异常失败终止态。"
            ),
            level="ERROR",
            time_str=curr_d,
        )

        if is_monitor:
            options = task.get("options", {})
            scheduler_id = options.get("scheduler_id") if isinstance(options, dict) else None
            if scheduler_id:
                logger.info(f"Re-scheduling monitor job: {scheduler_id} next_run_time in 60s")
                try:
                    conn('scheduler').update_one(
                        {"_id": ObjectId(scheduler_id)},
                        {"$set": {"next_run_time": int(time.time()) + 60}}
                    )
                except Exception as e:
                    logger.error(f"Failed to reschedule monitor job {scheduler_id}: {e}")

        converged_count += 1

    for stale_tid in [tid for tid in list(_INFLIGHT_STALL_ALERT_TRACKER.keys()) if tid not in active_task_ids]:
        _INFLIGHT_STALL_ALERT_TRACKER.pop(stale_tid, None)

    if isinstance(_stats_out, dict):
        _stats_out["recovered"] = recovered_count
        _stats_out["converged"] = converged_count
        _stats_out["inflight_stall_alerts"] = inflight_stall_alerts
        _stats_out["recovered_task_keys"] = recovered_task_keys

    if recovered_count > 0 or converged_count > 0:
        logger.info(
            f"cleanup_zombie_tasks summary: recovered={recovered_count}, converged_to_error={converged_count}."
        )

    return converged_count


def reconcile_orphan_waiting_tasks(
    grace_seconds=None,
    batch_limit=200,
    corrupt_timeout_seconds=None,
    _snapshot=None,
    _exclude_task_keys=None,
):
    """
    🔄【排队孤儿自愈补发】扫描 `task` 与 `github_task` 中处于 `waiting`（排队中）的工单：
    - 当目标 Celery 队列在线 (`consuming > 0`) 且已排空 (`ready == 0`)，
      且工单 `celery_id` 不在 `active()` / `reserved()` 中、并超过宽限窗 (`grace_seconds`) 时，
      按 `_id` 正序 (FIFO) 原子认领并原地重新入队（不消耗 `recovery_attempts`）。
    - 自动兼容：RabbitMQ 容器重建换库（如首次固定节点名或切换镜像源）及历史存量卡死排队工单。
    - 天然避让：备份恢复期间 `cancel_consumer`（`consuming == 0`）与 `github_concurrency=0`。
    """
    from app.helpers.task_recovery import (
        DEFAULT_CORRUPT_WAITING_TIMEOUT_SECONDS,
        build_recovery_dispatch,
        claim_and_dispatch_task,
        collect_worker_in_flight_ids,
        count_responding_workers_for_queue,
        evaluate_queue_group,
        get_waiting_requeue_grace_seconds,
        infer_target_queue,
        probe_broker_queues,
        queue_group_for_target,
    )

    waiting_docs = []
    for col_name in ("task", "github_task"):
        for doc in _iter_sorted_docs(conn(col_name), {"status": TaskStatus.WAITING}, limit=batch_limit):
            if isinstance(doc, dict) and "_id" in doc:
                waiting_docs.append((col_name, doc))

    if not waiting_docs:
        return 0

    celery_mod = _get_celery_module()
    celery_app = getattr(celery_mod, "celery", None)

    if isinstance(_snapshot, dict):
        queue_stats = _snapshot.get("queue_stats")
        probe_status = _snapshot.get("queue_probe_status")
        active_ids = set(_snapshot.get("active_ids") or ())
        reserved_ids = set(_snapshot.get("reserved_ids") or ())
        raw_workers = (
            _snapshot.get("verified_workers")
            if "verified_workers" in _snapshot
            else _snapshot.get("responding_workers")
        )
        responding_workers = set(raw_workers or ())
        inspect_ok = bool(_snapshot.get("inspect_ok"))
    else:
        queue_stats, probe_status = probe_broker_queues(celery_app, logger=logger)
        if probe_status != "ok" or not isinstance(queue_stats, dict):
            return 0
        try:
            inspector = celery_app.control.inspect(timeout=5.0) if celery_app else None
            active_ids, reserved_ids, responding_workers, inspect_ok = collect_worker_in_flight_ids(
                inspector, logger=logger
            )
        except Exception as exc:
            logger.warning(f"reconcile_orphan_waiting_tasks inspect failed: {exc}")
            return 0

    if probe_status != "ok" or not isinstance(queue_stats, dict) or not inspect_ok:
        return 0

    excluded = set(_exclude_task_keys or ())
    in_flight_ids = active_ids | reserved_ids
    grace = (
        get_waiting_requeue_grace_seconds()
        if grace_seconds is None
        else max(0, int(grace_seconds))
    )
    corrupt_timeout = (
        DEFAULT_CORRUPT_WAITING_TIMEOUT_SECONDS
        if corrupt_timeout_seconds is None
        else max(0, int(corrupt_timeout_seconds))
    )
    now = time.time()
    requeued_count = 0

    for col_name, doc in waiting_docs:
        task_id = str(doc["_id"])
        if (col_name, task_id) in excluded:
            continue
        celery_id = str(doc.get("celery_id", "") or "")
        if celery_id and celery_id in in_flight_ids:
            continue

        target_queue = infer_target_queue(doc, collection=col_name)
        qinfo = evaluate_queue_group(queue_stats, target_queue)
        if not (qinfo["known"] and qinfo["consuming"] > 0 and qinfo["ready"] == 0):
            continue

        # 必须确认目标队列组内全部在线消费者均同时响应了 active() 与 reserved()，
        # 否则已 prefetch (unacknowledged) 的工单不在 ready 中，可能被误判为孤儿重复入队。
        missing_worker_queue = None
        for gq in queue_group_for_target(target_queue):
            gq_consuming = queue_stats[gq]["consuming"]
            if gq_consuming > 0:
                matched_workers = count_responding_workers_for_queue(responding_workers, gq)
                if matched_workers < gq_consuming:
                    missing_worker_queue = (gq, matched_workers, gq_consuming)
                    break
        if missing_worker_queue is not None:
            gq, matched_workers, gq_consuming = missing_worker_queue
            logger.debug(
                f"Deferring waiting task {col_name}/{task_id} on queue '{target_queue}' "
                f"(group member '{gq}': responding_workers={matched_workers} < consuming={gq_consuming})"
            )
            continue

        ref_ts = _get_waiting_reference_timestamp(doc)
        if ref_ts is not None and (now - ref_ts) < grace:
            continue

        col = conn(col_name)
        spec = build_recovery_dispatch(doc, collection=col_name)
        if spec is None:
            if ref_ts is not None and (now - ref_ts) >= corrupt_timeout:
                curr_d = utils.curr_date()
                msg = "排队任务缺少必要调度参数，无法自动补发，已收敛为异常失败"
                res = col.update_one(
                    {"_id": doc["_id"], "status": TaskStatus.WAITING},
                    {"$set": {
                        "status": TaskStatus.ERROR,
                        "end_time": curr_d,
                        "end_reason": "参数缺失无法恢复",
                        "error_msg": msg,
                    }},
                )
                if getattr(res, "modified_count", 0) == 1:
                    logger.warning(f"Converged unrecoverable waiting task {col_name}/{task_id} to ERROR.")
                    _write_task_syslog(task_id, f"【⚠️ 队列自愈失败】{msg}。", level="ERROR", time_str=curr_d)
            else:
                logger.warning(f"Orphan waiting task {col_name}/{task_id} cannot be reconstructed; skipping.")
            continue

        ok, new_cid, _ = claim_and_dispatch_task(
            col,
            doc,
            celery_mod,
            spec,
            mode="waiting",
            now=now,
            logger=logger,
        )
        if ok:
            requeued_count += 1
            logger.info(
                f"Re-enqueued orphan waiting task {col_name}/{task_id} to queue '{target_queue}' "
                f"(new_celery_id={new_cid})."
            )
            _write_task_syslog(
                task_id,
                "【🔄 队列自愈补发】检测到排队中任务在消息队列中缺失投递记录，已按原顺序自动重新入队。",
                level="INFO",
            )

    if requeued_count > 0:
        logger.info(f"reconcile_orphan_waiting_tasks re-enqueued {requeued_count} waiting task(s).")

    return requeued_count


def reconcile_task_queues(window_seconds=1800, waiting_grace_seconds=None, max_recovery_attempts=None):
    """统一执行运行中中断任务恢复/收敛与孤儿排队工单补发。

    在同一轮内共享派发前的 Broker 队列与 Worker 在途快照，使被中断的运行中任务先入队、
    随后原排队孤儿按 FIFO 紧随入队，避免前者入队瞬间拉高 `ready` 导致后者被迫延迟等待。
    MongoDB 无任何非终态任务时直接短路返回，不发起 Broker / Inspect 探测。
    """
    from app.helpers.task_recovery import (
        TERMINAL_TASK_STATUSES,
        collect_worker_inspect_snapshot,
        probe_broker_queues,
    )

    stats = {"recovered": 0, "converged": 0, "requeued_waiting": 0}
    has_non_terminal = False
    terminal_list = list(TERMINAL_TASK_STATUSES)
    for col_name in ("task", "github_task"):
        col = conn(col_name)
        if col and hasattr(col, "find_one"):
            if col.find_one({"status": {"$nin": terminal_list}}) is not None:
                has_non_terminal = True
                break
        elif _iter_sorted_docs(col, {"status": {"$nin": terminal_list}}, limit=1):
            has_non_terminal = True
            break

    if not has_non_terminal:
        return stats

    celery_mod = _get_celery_module()
    celery_app = getattr(celery_mod, "celery", None)

    queue_stats, queue_probe_status = probe_broker_queues(celery_app, logger=logger)
    active_ids = set()
    reserved_ids = set()
    responding_workers = set()
    verified_workers = set()
    inspect_ok = False
    try:
        inspector = celery_app.control.inspect(timeout=5.0) if celery_app else None
        snap = collect_worker_inspect_snapshot(inspector, logger=logger)
        active_ids = snap["active_ids"]
        reserved_ids = snap["reserved_ids"]
        responding_workers = snap["active_workers"]
        verified_workers = snap["verified_workers"]
        inspect_ok = snap["inspect_ok"]
    except Exception as exc:
        logger.warning(f"reconcile_task_queues inspect failed: {exc}")

    snapshot = {
        "queue_stats": queue_stats,
        "queue_probe_status": queue_probe_status,
        "active_ids": active_ids,
        "reserved_ids": reserved_ids,
        "responding_workers": responding_workers,
        "verified_workers": verified_workers,
        "inspect_ok": inspect_ok,
    }

    cleanup_zombie_tasks(
        window_seconds=window_seconds,
        max_recovery_attempts=max_recovery_attempts,
        _stats_out=stats,
        _snapshot=snapshot,
    )
    recovered_keys = stats.pop("recovered_task_keys", set())
    stats.pop("inflight_stall_alerts", None)
    stats["requeued_waiting"] = reconcile_orphan_waiting_tasks(
        grace_seconds=waiting_grace_seconds,
        _snapshot=snapshot,
        _exclude_task_keys=recovered_keys,
    )
    return stats


_REVERSE_ZOMBIE_TRACKER = {}
_QUEUE_STALL_TRACKER = {}
_SCAN_CELERY_TASK_SUFFIXES = ("arl_task", "arl_github")


def _is_scan_celery_task_name(task_name):
    name = str(task_name or "").strip()
    if not name:
        return True
    return any(name == suffix or name.endswith("." + suffix) for suffix in _SCAN_CELERY_TASK_SUFFIXES)


def _lookup_task_doc_for_active(business_task_id, celery_id):
    if business_task_id and ObjectId.is_valid(str(business_task_id)):
        oid = ObjectId(str(business_task_id))
        for col_name in ("task", "github_task"):
            col = conn(col_name)
            if col and hasattr(col, "find_one"):
                doc = col.find_one({"_id": oid})
                if isinstance(doc, dict):
                    return col_name, doc
    if celery_id:
        for col_name in ("task", "github_task"):
            col = conn(col_name)
            if col and hasattr(col, "find_one"):
                doc = col.find_one({"celery_id": str(celery_id)})
                if isinstance(doc, dict):
                    return col_name, doc
    return None, None


def evict_reverse_zombie_slots(
    active_tasks,
    celery_app,
    *,
    grace_seconds=60.0,
    sigkill_delay_seconds=30.0,
    now=None,
    tracker=None,
):
    """反向槽位巡检：检测 Celery 仍占槽执行、但 MongoDB 已是终态或已删除的幽灵任务并两阶段驱逐。

    策略：
    - 豁免 DOMAIN_TASK_SYNC_TASK（合法在 DONE 后执行）及无业务 task_id 的系统级周期任务；
    - 超出安全宽限窗（默认 60s）后首轮补发 SIGTERM revoke；
    - 下一轮（默认 >= 30s 后）同一 celery_id 仍占槽时升级为 SIGKILL，并清理发包租约与临时文件。
    """
    ts = float(now if now is not None else time.time())
    state = _REVERSE_ZOMBIE_TRACKER if tracker is None else tracker
    summary = {"checked": 0, "deferred": 0, "sigterm_sent": 0, "sigkill_sent": 0}
    seen_cids = set()

    for item in active_tasks or ():
        if not isinstance(item, dict):
            continue
        celery_id = str(item.get("celery_id") or "").strip()
        if not celery_id:
            continue
        seen_cids.add(celery_id)

        task_name = str(item.get("task_name") or "")
        if not _is_scan_celery_task_name(task_name):
            continue

        celery_action = str(item.get("celery_action") or "")
        if celery_action == CeleryAction.DOMAIN_TASK_SYNC_TASK:
            state.pop(celery_id, None)
            continue

        business_task_id = str(item.get("business_task_id") or "").strip()
        worker_node = str(item.get("worker_node") or "").strip()
        col_name, doc = _lookup_task_doc_for_active(business_task_id, celery_id)

        has_valid_bid = bool(business_task_id and ObjectId.is_valid(business_task_id))
        is_deleted = (doc is None and has_valid_bid)
        doc_status = doc.get("status") if isinstance(doc, dict) else None
        is_terminal = doc_status in (TaskStatus.STOP, TaskStatus.ERROR, TaskStatus.DONE)

        if not (is_deleted or is_terminal):
            state.pop(celery_id, None)
            continue

        summary["checked"] += 1
        entry = state.setdefault(
            celery_id,
            {"first_seen": ts, "sigterm_sent_at": None, "sigkill_sent_at": None},
        )

        ref_ts = entry["first_seen"]
        if is_terminal and isinstance(doc, dict):
            parsed_end = _parse_task_timestamp(doc.get("end_time"))
            if parsed_end is not None:
                ref_ts = parsed_end

        if (ts - ref_ts) < float(grace_seconds):
            summary["deferred"] += 1
            continue

        control = getattr(celery_app, "control", None) if celery_app else None
        revoke_fn = getattr(control, "revoke", None) if control else None
        if not callable(revoke_fn):
            continue

        resolved_task_id = str(doc["_id"]) if isinstance(doc, dict) and doc.get("_id") is not None else business_task_id
        reason_tag = "deleted" if is_deleted else f"terminal:{doc_status}"
        revoke_kwargs = {"terminate": True}
        if worker_node:
            revoke_kwargs["destination"] = [worker_node]

        if entry["sigterm_sent_at"] is None:
            try:
                revoke_fn(celery_id, signal="SIGTERM", **revoke_kwargs)
                entry["sigterm_sent_at"] = ts
                summary["sigterm_sent"] += 1
                logger.warning(
                    f"Reverse zombie slot detected ({reason_tag}): celery_id={celery_id}, "
                    f"task_id={resolved_task_id or '-'}, worker={worker_node or '-'}, "
                    f"sent stage-1 SIGTERM revoke."
                )
            except Exception as exc:
                logger.warning(f"Failed to send SIGTERM revoke for reverse zombie {celery_id}: {exc}")
        elif entry["sigkill_sent_at"] is None and (ts - float(entry["sigterm_sent_at"])) >= float(sigkill_delay_seconds):
            try:
                revoke_fn(celery_id, signal="SIGKILL", **revoke_kwargs)
                entry["sigkill_sent_at"] = ts
                summary["sigkill_sent"] += 1
                logger.error(
                    f"Reverse zombie slot persisted after SIGTERM ({reason_tag}): celery_id={celery_id}, "
                    f"task_id={resolved_task_id or '-'}, worker={worker_node or '-'}, "
                    f"escalated to stage-2 SIGKILL revoke."
                )
                if resolved_task_id:
                    try:
                        from app.utils.packet_lease import release_task_packet_slots
                        release_task_packet_slots(resolved_task_id, collection=conn('packet_phase_lease'))
                    except Exception:
                        pass
                    try:
                        utils.clean_task_tmp_files(resolved_task_id)
                    except Exception:
                        pass
                    if isinstance(doc, dict):
                        _write_task_syslog(
                            resolved_task_id,
                            f"【🛡️ 反向槽位强制回收】检测到任务已处于终态 ({doc_status}) 但 Worker 槽位仍被占用，"
                            f"已升级 SIGKILL 强制释放槽位并清理残留租约。",
                            level="WARNING",
                        )
            except Exception as exc:
                logger.error(f"Failed to send SIGKILL revoke for reverse zombie {celery_id}: {exc}")

    # 清理已经释放出 active() 的历史跟踪条目
    for stale_cid in [cid for cid in list(state.keys()) if cid not in seen_cids]:
        state.pop(stale_cid, None)

    return summary


def _collect_queue_progress_markers():
    """收集各队列在 MongoDB 中的 waiting 数量、队首工单 ID 与终态总数，用于判定队列是否真实推进。"""
    from app.helpers.task_recovery import infer_target_queue
    from app.utils.worker_health import MANAGED_QUEUE_ORDER

    waiting_counts = {q: 0 for q in MANAGED_QUEUE_ORDER}
    oldest_waiting = {q: "" for q in MANAGED_QUEUE_ORDER}
    terminal_counts = {"task": 0, "github_task": 0}
    terminal_statuses = [TaskStatus.DONE, TaskStatus.ERROR, TaskStatus.STOP]

    for col_name in ("task", "github_task"):
        col = conn(col_name)
        if not col or not hasattr(col, "find"):
            continue
        docs = _iter_sorted_docs(col, {"status": TaskStatus.WAITING}, limit=500)
        for doc in docs:
            if not isinstance(doc, dict):
                continue
            q = infer_target_queue(doc, collection=col_name)
            if q == CeleryRoutingKey.ASSET_TASK:
                q = CeleryRoutingKey.ASSET_TASK_HEAVY
            if q in waiting_counts:
                waiting_counts[q] += 1
                if not oldest_waiting[q]:
                    oldest_waiting[q] = str(doc.get("_id", ""))
        try:
            if hasattr(col, "count_documents"):
                terminal_counts[col_name] = int(col.count_documents({"status": {"$in": terminal_statuses}}))
            else:
                terminal_counts[col_name] = len(list(col.find({"status": {"$in": terminal_statuses}})))
        except Exception:
            terminal_counts[col_name] = 0

    return waiting_counts, oldest_waiting, terminal_counts


def monitor_worker_queue_health(
    *,
    now=None,
    stall_threshold=None,
    reverse_grace_seconds=60.0,
    reverse_sigkill_delay_seconds=30.0,
    control_dir=None,
    lock_path=None,
    marker_path=None,
    stall_tracker=None,
    reverse_tracker=None,
    perf_cfg=None,
):
    """综合巡检 Worker 队列健康：反向幽灵槽位驱逐、零消费者/持续停滞检测、定向重启与快照落库。"""
    from app.helpers.task_recovery import (
        collect_worker_inspect_snapshot,
        evaluate_queue_group,
        probe_broker_queues,
    )
    from app.utils.worker_health import (
        MANAGED_QUEUE_ORDER,
        evaluate_worker_health,
        get_expected_worker_queues,
        get_stall_threshold,
        is_restore_pause_active,
        read_restore_dirty_marker,
        request_worker_restart,
        save_queue_health_snapshot,
    )

    ts = float(now if now is not None else time.time())
    threshold = get_stall_threshold() if stall_threshold is None else max(1, int(stall_threshold))
    s_tracker = _QUEUE_STALL_TRACKER if stall_tracker is None else stall_tracker

    celery_mod = _get_celery_module()
    celery_app = getattr(celery_mod, "celery", None)

    expected_queues = get_expected_worker_queues(perf_cfg=perf_cfg)
    restore_active = is_restore_pause_active(lock_path=lock_path)
    dirty_marker = read_restore_dirty_marker(marker_path=marker_path)
    queue_stats, queue_probe_status = probe_broker_queues(celery_app, logger=logger)

    snap = collect_worker_inspect_snapshot(None, logger=logger)
    runtime_stats = None
    ping_map = None
    try:
        inspector = celery_app.control.inspect(timeout=5.0) if celery_app else None
        if inspector:
            snap = collect_worker_inspect_snapshot(inspector, logger=logger)
            stats_fn = getattr(inspector, "stats", None)
            if callable(stats_fn):
                runtime_stats = stats_fn()
            if not isinstance(runtime_stats, dict):
                ping_fn = getattr(inspector, "ping", None)
                if callable(ping_fn):
                    ping_map = ping_fn()
            else:
                ping_map = {k: {"ok": "pong"} for k in runtime_stats.keys()}
    except Exception as exc:
        logger.warning(f"monitor_worker_queue_health inspect failed: {exc}")

    reverse_summary = evict_reverse_zombie_slots(
        snap.get("active_tasks", []),
        celery_app,
        grace_seconds=reverse_grace_seconds,
        sigkill_delay_seconds=reverse_sigkill_delay_seconds,
        now=ts,
        tracker=reverse_tracker,
    )

    waiting_counts, oldest_waiting, terminal_counts = _collect_queue_progress_markers()
    broker_ok = queue_probe_status == "ok" and isinstance(queue_stats, dict)

    # 统计连续停滞轮次：存在积压（Broker ready > 0 或 DB waiting > 0）但消费中活跃与预取均为 0 且无进度推进
    from app.utils.worker_health import _count_map_items_for_queue
    for q in MANAGED_QUEUE_ORDER:
        target = int(expected_queues.get(q, 1) or 0)
        qinfo = evaluate_queue_group(queue_stats, q) if broker_ok else {"known": False, "ready": 0, "consuming": 0}
        consuming = int(qinfo["consuming"]) if qinfo["known"] else 0
        ready = int(qinfo["ready"]) if qinfo["known"] else 0
        waiting_db = int(waiting_counts.get(q, 0) or 0)
        active_cnt = _count_map_items_for_queue(snap.get("active_map"), q)
        reserved_cnt = _count_map_items_for_queue(snap.get("reserved_map"), q)
        term_cnt = terminal_counts["github_task"] if q == CeleryRoutingKey.GITHUB_TASK else terminal_counts["task"]

        if (
            target > 0
            and broker_ok
            and consuming > 0
            and (ready > 0 or waiting_db > 0)
            and active_cnt == 0
            and reserved_cnt == 0
            and not restore_active
            and not dirty_marker
        ):
            sig = (waiting_db, oldest_waiting.get(q, ""), term_cnt)
            prev = s_tracker.get(q)
            if isinstance(prev, dict) and prev.get("signature") == sig:
                prev["streak"] = int(prev.get("streak", 0)) + 1
            else:
                s_tracker[q] = {
                    "streak": 1,
                    "first_stalled_at": ts,
                    "signature": sig,
                }
        else:
            s_tracker[q] = {"streak": 0, "first_stalled_at": 0.0, "signature": None}

    report = evaluate_worker_health(
        expected_queues,
        ping_map=ping_map,
        queue_stats=queue_stats,
        queue_probe_status=queue_probe_status,
        restore_active=restore_active,
        dirty_marker=dirty_marker,
        runtime_stats=runtime_stats,
        active_map=snap.get("active_map"),
        reserved_map=snap.get("reserved_map"),
        waiting_counts=waiting_counts,
        stall_info=s_tracker,
        stall_threshold=threshold,
        now=ts,
    )
    report["reverse_zombies"] = reverse_summary
    restart_requested = []

    if not restore_active and not dirty_marker:
        for anomaly in report.get("anomalies", []):
            code = anomaly.get("code")
            q = anomaly.get("queue")
            if code in ("zero_consumers", "stalled") and q in MANAGED_QUEUE_ORDER:
                reason = (
                    f"{code}: ready={anomaly.get('ready', 0)}, "
                    f"waiting_db={anomaly.get('waiting_db', 0)}, "
                    f"consuming={anomaly.get('consuming', 0)}, "
                    f"streak={anomaly.get('stall_streak', 0)}"
                )
                logger.error(f"Worker queue anomaly detected on '{q}' ({reason}), requesting targeted restart.")
                if request_worker_restart(q, reason=reason, control_dir=control_dir, now=ts):
                    restart_requested.append(q)

    report["restart_requested"] = restart_requested
    save_queue_health_snapshot(report, conn_db_fn=conn)
    return report
        
def reconcile_worker_concurrency():
    """
    巡检并自动对齐 Celery Worker 运行时进程池与数据库中保存的目标并发配置：
    - 当运行进程数低于目标配置时，执行 pool_grow 扩容；
    - 当运行进程数高于目标配置（例如用户保存缩容时有任务占用导致暂缓），仅在该节点当前无活跃任务时执行 pool_shrink 空闲缩容。
    """
    try:
        from app.utils.performance_config import get_performance_config
        from app.celerytask import celery as celery_app
    except Exception:
        return 0

    try:
        cfg = get_performance_config()
    except Exception as e:
        logger.debug(f"reconcile_worker_concurrency failed to read config: {e}")
        return 0

    try:
        inspector = celery_app.control.inspect(timeout=1.5)
        stats = inspector.stats() if inspector else None
        if not isinstance(stats, dict) or not stats:
            return 0
        active_map = inspector.active() or {}
    except Exception as e:
        logger.debug(f"reconcile_worker_concurrency inspect failed: {e}")
        return 0

    queue_targets = [
        ("arltask_heavy", max(1, int(cfg.get("celery_heavy_concurrency", 1)))),
        ("arltask_light", max(1, int(cfg.get("celery_light_concurrency", 1)))),
        ("arlgithub", max(1, int(cfg.get("github_concurrency", 1)))),
    ]

    adjusted = 0
    for node, node_stats in stats.items():
        if not isinstance(node_stats, dict):
            continue
        pool = node_stats.get("pool")
        processes = pool.get("processes") if isinstance(pool, dict) else None
        if not isinstance(processes, list):
            continue
        current = len(processes)

        desired = None
        for key, val in queue_targets:
            if key in str(node):
                desired = val
                break
        if desired is None or current == desired:
            continue

        diff = desired - current
        if diff > 0:
            try:
                celery_app.control.pool_grow(n=diff, destination=[node], reply=True, timeout=1.5)
                logger.info(f"reconcile_worker_concurrency: grew {node} from {current} to {desired}")
                adjusted += 1
            except Exception as e:
                logger.warning(f"reconcile_worker_concurrency: pool_grow failed on {node}: {e}")
        else:
            node_active = active_map.get(node) if isinstance(active_map, dict) else None
            if isinstance(node_active, list) and len(node_active) == 0:
                try:
                    celery_app.control.pool_shrink(n=abs(diff), destination=[node], reply=True, timeout=1.5)
                    logger.info(f"reconcile_worker_concurrency: shrank idle {node} from {current} toward {desired}")
                    adjusted += 1
                except Exception as e:
                    logger.warning(f"reconcile_worker_concurrency: pool_shrink failed on {node}: {e}")
            else:
                logger.debug(
                    f"reconcile_worker_concurrency: deferring shrink on busy node {node} "
                    f"(runtime={current}, target={desired})"
                )

    return adjusted


def cleanup_orphan_tmp_files(max_age_seconds=604800):
    """
    清理 TMP_PATH 目录下的孤儿临时文件（如强行终止任务遗留的 wih、nuclei、massdns 等中间文件）
    默认清理修改时间超过 7 天 (604800秒) 的临时文件，白名单排除系统配置文件，充分护航 2-3 天超长扫描任务
    """
    import os
    import shutil
    from app.config import Config

    tmp_dir = Config.TMP_PATH
    if not os.path.exists(tmp_dir):
        return

    now = time.time()
    clean_count = 0
    preserved_files = {'github.hash', '.gitkeep', '.gitignore'}

    try:
        for fname in os.listdir(tmp_dir):
            if fname in preserved_files or fname.startswith('.'):
                continue

            fpath = os.path.join(tmp_dir, fname)
            try:
                if os.path.isfile(fpath) or os.path.islink(fpath):
                    mtime = os.path.getmtime(fpath)
                    if (now - mtime) > max_age_seconds:
                        os.unlink(fpath)
                        clean_count += 1
                elif os.path.isdir(fpath):
                    mtime = os.path.getmtime(fpath)
                    if (now - mtime) > max_age_seconds:
                        shutil.rmtree(fpath, ignore_errors=True)
                        clean_count += 1
            except Exception as fe:
                logger.warning(f"Failed to clean tmp file {fpath}: {fe}")
    except Exception as e:
        logger.error(f"Error scanning tmp_dir {tmp_dir}: {e}")

    if clean_count > 0:
        logger.info(f"Cleaned up {clean_count} orphan tmp files older than {max_age_seconds}s from {tmp_dir}.")


def run_forever():
    from app.utils.github_task import github_task_scheduler
    from app.tasks.github_threat_monitor import threat_intelligence_scheduler
    logger.info("start scheduler server ")
    
    # 启动时先执行一轮队列对账与中断任务自愈（若后台 Worker 尚未就绪将自动暂缓）
    reconcile_task_queues()
    # 启动时清理孤儿临时文件
    cleanup_orphan_tmp_files()

    boot_time = time.time()
    last_tmp_clean = boot_time
    last_zombie_clean = boot_time

    while True:
        # Threat Intelligence (CVE/Tools/Hackers) 异步解耦任务调度
        threat_intelligence_scheduler()

        # 资产监控任务调度
        asset_monitor_scheduler()

        # Github 监控任务调度
        github_task_scheduler()

        # 计划任务调度
        task_schedule.task_scheduler()

        # 企业全景测绘自动纳管建组与慢轨 ICP 增量追补
        icp_auto_group_scheduler()

        # OSINT 全出口封禁挂起/超时告警去重推送
        try:
            osint_egress_alert_scheduler()
        except Exception as alert_err:
            logger.debug(f"osint_egress_alert_scheduler tick error: {alert_err}")

        # Worker 运行时并发与配置目标空闲对齐（弥补任务执行中缩容暂缓的场景）
        try:
            reconcile_worker_concurrency()
        except Exception as rec_err:
            logger.debug(f"reconcile_worker_concurrency tick error: {rec_err}")

        # 每小时自动巡检并清理一次孤儿临时文件
        curr_time = time.time()
        if curr_time - last_tmp_clean > 3600:
            cleanup_orphan_tmp_files()
            last_tmp_clean = curr_time

        # 启动前 3 分钟每轮巡检（等待后台 Celery 消费者上线后第一时间恢复任务），
        # 稳态后每 2 分钟巡检一次；MongoDB 无非终态任务时直接短路返回，无 Broker 开销。
        reconcile_interval = 0 if (curr_time - boot_time) < 180 else 120
        if (curr_time - last_zombie_clean) >= reconcile_interval:
            try:
                reconcile_task_queues(window_seconds=1800)
            except Exception as z_err:
                logger.warning(f"reconcile_task_queues tick error: {z_err}")
            try:
                monitor_worker_queue_health()
            except Exception as h_err:
                logger.warning(f"monitor_worker_queue_health tick error: {h_err}")
            last_zombie_clean = curr_time

        # logger.debug(time.time())
        # sleep 时间不能超过60S，Github 里的任务可能运行不了。
        time.sleep(58)



if __name__ == '__main__':
    run_forever()
