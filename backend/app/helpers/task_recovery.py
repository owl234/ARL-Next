"""Celery 任务重启恢复与孤儿排队工单对账辅助模块。

设计不变量：
1. 以 MongoDB (`task` / `github_task`) 为唯一事实源，与 RabbitMQ 被动队列探测
   (`queue_declare(passive=True)`) 及 Celery `inspect` (`active` + `reserved`) 交叉校验；
2. 仅当目标队列 `consuming > 0` 且 `ready == 0`（确认消费者在线、未处于备份恢复暂停态、
   且 Broker 中无待投递/重入队消息）时，才对缺失消息的非终态工单执行原子认领与补发；
3. 预生成 `celery_id` 先行条件写入 MongoDB 再调用 `apply_async(..., task_id=...)`，
   配合 Worker 侧 `celery_id` 世代校验消除重复投递竞态；Broker 派发异常时回滚状态。
"""

import ast
import os
import re
import time
import uuid

from app.modules import CeleryAction, CeleryRoutingKey, TaskStatus, TaskTag, TaskType

DEFAULT_MAX_RECOVERY_ATTEMPTS = 2
DEFAULT_WAITING_GRACE_SECONDS = 60
DEFAULT_CORRUPT_WAITING_TIMEOUT_SECONDS = 1800
PLACEHOLDER_CELERY_ID = "celery_id_placeholder"

SCAN_QUEUES = (
    CeleryRoutingKey.ASSET_TASK,
    CeleryRoutingKey.ASSET_TASK_HEAVY,
    CeleryRoutingKey.ASSET_TASK_LIGHT,
    CeleryRoutingKey.GITHUB_TASK,
)

LIGHT_TASK_TYPES = frozenset((
    TaskType.FOFA,
    TaskType.ASSET_SITE_UPDATE,
    TaskType.ASSET_SITE_ADD,
    TaskType.ASSET_WIH_UPDATE,
))

TERMINAL_TASK_STATUSES = (TaskStatus.DONE, TaskStatus.ERROR, TaskStatus.STOP)
NON_RUNNING_TASK_STATUSES = (TaskStatus.DONE, TaskStatus.WAITING, TaskStatus.ERROR, TaskStatus.STOP)


def get_max_recovery_attempts():
    """读取运行中任务因容器重启触发自动恢复的最大次数（默认 2，允许范围 0-10）。"""
    raw = os.environ.get("ARL_TASK_MAX_RECOVERY_ATTEMPTS")
    if raw is None or str(raw).strip() == "":
        return DEFAULT_MAX_RECOVERY_ATTEMPTS
    try:
        return max(0, min(10, int(str(raw).strip())))
    except (TypeError, ValueError):
        return DEFAULT_MAX_RECOVERY_ATTEMPTS


def get_waiting_requeue_grace_seconds():
    """读取排队任务被判定为孤儿前的最小宽限秒数（默认 60s，避让提交期 insert/apply_async 窗口）。"""
    raw = os.environ.get("ARL_WAITING_REQUEUE_GRACE_SECONDS")
    if raw is None or str(raw).strip() == "":
        return DEFAULT_WAITING_GRACE_SECONDS
    try:
        return max(0, min(3600, int(str(raw).strip())))
    except (TypeError, ValueError):
        return DEFAULT_WAITING_GRACE_SECONDS


def infer_target_queue(doc, collection="task"):
    """推断任务所属 Celery 队列名称。"""
    if collection == "github_task":
        return CeleryRoutingKey.GITHUB_TASK
    task_type = (doc or {}).get("type") or ""
    if task_type in LIGHT_TASK_TYPES:
        return CeleryRoutingKey.ASSET_TASK_LIGHT
    worker_node = str((doc or {}).get("worker_node") or "")
    if CeleryRoutingKey.ASSET_TASK_LIGHT in worker_node:
        return CeleryRoutingKey.ASSET_TASK_LIGHT
    return CeleryRoutingKey.ASSET_TASK_HEAVY


def queue_group_for_target(target_queue):
    """返回需联合判空的队列组（heavy 节点同时消费遗留 arltask 与 arltask_heavy）。"""
    if target_queue in (CeleryRoutingKey.ASSET_TASK_HEAVY, CeleryRoutingKey.ASSET_TASK):
        return (CeleryRoutingKey.ASSET_TASK_HEAVY, CeleryRoutingKey.ASSET_TASK)
    return (target_queue,)


def _is_amqp_not_found(exc):
    code = getattr(exc, "reply_code", None)
    if code is None:
        code = getattr(exc, "code", None)
    if code == 404:
        return True
    return exc.__class__.__name__ == "NotFound"


def _is_strict_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def probe_broker_queues(celery_app, queues=SCAN_QUEUES, logger=None):
    """被动探测各 Celery 队列的 ready 消息数与在线消费者数。

    返回 `(stats, status)`:
    - `status == "ok"`: `stats` 为 `{queue: {"exists": bool, "ready": int, "consuming": int}}`
    - `status == "unsupported"`: `celery_app` 未提供 `connection_for_write`（如精简单测桩对象）
    - `status == "error"`: Broker 连接/探测异常，调用方应 fail-closed 暂缓补发与误杀
    """
    conn_factory = getattr(celery_app, "connection_for_write", None)
    if not callable(conn_factory):
        return None, "unsupported"

    stats = {}
    for queue in queues:
        try:
            with conn_factory() as connection:
                channel = connection.default_channel
                try:
                    _, ready, consuming = channel.queue_declare(queue=queue, passive=True)
                except Exception as exc:
                    if _is_amqp_not_found(exc):
                        stats[queue] = {"exists": False, "ready": 0, "consuming": 0}
                        continue
                    raise
                if not (_is_strict_int(ready) and _is_strict_int(consuming)):
                    if logger:
                        logger.warning(f"Unexpected queue_declare reply for {queue}: ready={ready!r}, consuming={consuming!r}")
                    return None, "error"
                stats[queue] = {"exists": True, "ready": ready, "consuming": consuming}
        except Exception as exc:
            if logger:
                logger.warning(f"Failed to probe RabbitMQ queue '{queue}': {exc}")
            return None, "error"
    return stats, "ok"


def evaluate_queue_group(queue_stats, target_queue):
    """汇总目标队列及其同节点队列组的状态。"""
    if not isinstance(queue_stats, dict) or target_queue not in queue_stats:
        return {"known": False, "ready": 0, "consuming": 0}
    group = queue_group_for_target(target_queue)
    for q in group:
        if q not in queue_stats:
            return {"known": False, "ready": 0, "consuming": 0}
    return {
        "known": True,
        "ready": sum(queue_stats[q]["ready"] for q in group),
        "consuming": queue_stats[target_queue]["consuming"],
    }


def _worker_matches_queue(worker_name, target_queue):
    """判定 Celery Worker 节点名是否消费目标队列。

    方向约束：`arltask_heavy` 同时消费 `arltask_heavy` 与遗留 `arltask`，但遗留 `arltask`
    节点并不消费 `arltask_heavy`；按词边界匹配，避免 `arltask` 误匹配 `arltask_light`。
    """
    node = str(worker_name or "").strip().lower()
    queue = str(target_queue or "").strip().lower()
    if not node or not queue:
        return False
    candidates = (
        (CeleryRoutingKey.ASSET_TASK_HEAVY, CeleryRoutingKey.ASSET_TASK)
        if queue == CeleryRoutingKey.ASSET_TASK
        else (queue,)
    )
    for q in candidates:
        q_low = q.lower()
        if re.search(rf"(?<![a-z0-9_]){re.escape(q_low)}(?![a-z0-9_])", node):
            return True
    return False


def count_responding_workers_for_queue(responding_workers, target_queue):
    """统计同时完成 `active()` 与 `reserved()` 响应且归属目标队列的 Worker 数量。"""
    if not responding_workers:
        return 0
    return sum(1 for w in responding_workers if _worker_matches_queue(w, target_queue))


def _parse_celery_payload(raw_value):
    if isinstance(raw_value, (dict, list, tuple)):
        return raw_value
    if isinstance(raw_value, str) and raw_value.strip():
        try:
            return ast.literal_eval(raw_value)
        except Exception:
            return None
    return None


def extract_active_task_meta(task_entry):
    """从 Celery inspect.active() 单条记录中提取 (business_task_id, celery_action)。"""
    if not isinstance(task_entry, dict):
        return "", ""
    options = None
    kwargs_obj = _parse_celery_payload(task_entry.get("kwargs"))
    if isinstance(kwargs_obj, dict) and isinstance(kwargs_obj.get("options"), dict):
        options = kwargs_obj.get("options")
    if options is None:
        args_obj = _parse_celery_payload(task_entry.get("args"))
        if isinstance(args_obj, (list, tuple)) and args_obj and isinstance(args_obj[0], dict):
            options = args_obj[0]

    if not isinstance(options, dict):
        return "", ""

    action = str(options.get("celery_action") or "")
    business_task_id = ""
    data = options.get("data")
    if isinstance(data, dict):
        business_task_id = str(data.get("task_id") or data.get("_id") or "")
    elif options.get("task_id"):
        business_task_id = str(options.get("task_id") or "")
    elif options.get("_id"):
        business_task_id = str(options.get("_id") or "")
    return business_task_id, action


def collect_worker_inspect_snapshot(inspector, logger=None):
    """采集 Celery `active()` 与 `reserved()` 的完整在途快照。

    字段说明：
    - `active_ids` / `reserved_ids`: 各自成功采集到的任务 ID 集合（即便另一方失败也保留，保护在途任务）；
    - `active_tasks`: 从 `active()` 归一化提取的活跃任务明细列表（供反向僵尸槽位核验）；
    - `active_map` / `reserved_map`: 原始按 Worker 节点分组的任务映射；
    - `active_workers` / `reserved_workers`: 各自返回任务列表的在线 Worker 节点集合；
    - `active_ok` / `reserved_ok`: 对应 `inspect` 调用是否成功返回 `dict`；
    - `inspect_ok`: 仅当 `active_ok and reserved_ok` 时为 `True`；
    - `verified_workers`: 仅当 `inspect_ok` 时为 `active_workers & reserved_workers`（双响应交集），
      供 `reconcile_orphan_waiting_tasks` 判定目标队列消费者是否完整汇报了 `active` 与 `reserved`。
    """
    active_ids = set()
    reserved_ids = set()
    active_tasks = []
    active_map_out = {}
    reserved_map_out = {}
    active_workers = set()
    reserved_workers = set()
    active_ok = False
    reserved_ok = False
    if not inspector:
        return {
            "active_ids": active_ids,
            "reserved_ids": reserved_ids,
            "active_tasks": active_tasks,
            "active_map": active_map_out,
            "reserved_map": reserved_map_out,
            "active_workers": active_workers,
            "reserved_workers": reserved_workers,
            "verified_workers": set(),
            "active_ok": False,
            "reserved_ok": False,
            "inspect_ok": False,
        }

    try:
        active_map = inspector.active()
        if isinstance(active_map, dict):
            active_ok = True
            for worker_name, tasks in active_map.items():
                if isinstance(tasks, list):
                    wnode = str(worker_name)
                    active_workers.add(wnode)
                    active_map_out[wnode] = list(tasks)
                    for t in tasks:
                        if isinstance(t, dict) and t.get("id"):
                            cid = str(t["id"])
                            active_ids.add(cid)
                            bid, action = extract_active_task_meta(t)
                            active_tasks.append({
                                "celery_id": cid,
                                "worker_node": wnode,
                                "worker_pid": t.get("worker_pid"),
                                "task_name": str(t.get("name") or ""),
                                "business_task_id": bid,
                                "celery_action": action,
                                "time_start": t.get("time_start"),
                            })
    except Exception as exc:
        if logger:
            logger.warning(f"Failed to inspect celery active tasks: {exc}")

    try:
        reserved_fn = getattr(inspector, "reserved", None)
        reserved_map = reserved_fn() if callable(reserved_fn) else None
        if isinstance(reserved_map, dict):
            reserved_ok = True
            for worker_name, tasks in reserved_map.items():
                if isinstance(tasks, list):
                    wnode = str(worker_name)
                    reserved_workers.add(wnode)
                    reserved_map_out[wnode] = list(tasks)
                    for t in tasks:
                        if isinstance(t, dict) and t.get("id"):
                            reserved_ids.add(str(t["id"]))
    except Exception as exc:
        if logger:
            logger.warning(f"Failed to inspect celery reserved tasks: {exc}")

    inspect_ok = active_ok and reserved_ok
    verified_workers = (active_workers & reserved_workers) if inspect_ok else set()
    return {
        "active_ids": active_ids,
        "reserved_ids": reserved_ids,
        "active_tasks": active_tasks,
        "active_map": active_map_out,
        "reserved_map": reserved_map_out,
        "active_workers": active_workers,
        "reserved_workers": reserved_workers,
        "verified_workers": verified_workers,
        "active_ok": active_ok,
        "reserved_ok": reserved_ok,
        "inspect_ok": inspect_ok,
    }


def collect_worker_in_flight_ids(inspector, logger=None):
    """兼容封装：返回 `(active_ids, reserved_ids, verified_workers, inspect_ok)`。

    - 仅当 `active()` 与 `reserved()` **均**成功返回 `dict` 时 `inspect_ok` 才为 `True`；
    - `verified_workers` 仅包含同时响应 `active()` 与 `reserved()` 的节点交集。
    """
    snap = collect_worker_inspect_snapshot(inspector, logger=logger)
    return snap["active_ids"], snap["reserved_ids"], snap["verified_workers"], snap["inspect_ok"]


def is_worker_rebooted_for_task(task, worker_boot_map, worker_boot_time_map, target_queue, latest_act):
    """判定任务原执行节点是否已发生重启（优先精确比对 boot_id，兼容无 boot_id 的旧工单）。"""
    worker_node = str(task.get("worker_node", "") or "")
    task_boot_id = str(task.get("worker_boot_id", "") or "")

    if worker_node and task_boot_id and worker_node in worker_boot_map:
        return worker_boot_map[worker_node] != task_boot_id

    if not task_boot_id and latest_act is not None and worker_boot_time_map:
        matched_boot_time = None
        if worker_node and worker_node in worker_boot_time_map:
            matched_boot_time = worker_boot_time_map[worker_node]
        else:
            for node_name, btime in worker_boot_time_map.items():
                if target_queue in str(node_name):
                    matched_boot_time = btime
                    break
        if matched_boot_time is not None and matched_boot_time > (latest_act + 5.0):
            return True

    return False


def build_recovery_dispatch(doc, collection="task"):
    """从 MongoDB 工单文档重建 Celery 派发参数。

    成功返回 `(celery_task_attr, target_queue, task_options)`；
    文档缺少必填字段无法安全重建时返回 `None`。
    """
    if not isinstance(doc, dict) or "_id" not in doc:
        return None
    task_id = str(doc["_id"])

    if collection == "github_task":
        raw_channels = doc.get("channels")
        channels = list(raw_channels) if isinstance(raw_channels, list) and raw_channels else ["code"]
        raw_keyword = doc.get("keyword")
        if raw_keyword is None and "code" in channels:
            return None
        keyword = str(raw_keyword or "")
        scheduler_id = str(doc.get("github_scheduler_id") or "")
        use_builtin = True if doc.get("use_builtin_rules") is None else bool(doc.get("use_builtin_rules"))
        data = {
            "task_id": task_id,
            "name": doc.get("name") or "",
            "keyword": keyword,
            "use_builtin_rules": use_builtin,
            "enable_size_sharding": bool(doc.get("enable_size_sharding", False)),
            "query_mode": doc.get("query_mode") or "raw",
            "target_expr": doc.get("target_expr") or "",
            "intent_templates": list(doc.get("intent_templates") or []),
            "exclude_keywords": list(doc.get("exclude_keywords") or []),
            "scope_id": str(doc.get("scope_id") or ""),
            "channels": channels,
        }
        if scheduler_id:
            data["github_scheduler_id"] = scheduler_id
            data["push_min_risk"] = doc.get("push_min_risk") or "all"
            action = CeleryAction.GITHUB_TASK_MONITOR
        else:
            action = CeleryAction.GITHUB_TASK_TASK
        return (
            "arl_github",
            CeleryRoutingKey.GITHUB_TASK,
            {"celery_action": action, "data": data},
        )

    task_type = str(doc.get("type") or "")
    task_tag = str(doc.get("task_tag") or "")
    target = doc.get("target")
    name = doc.get("name") or ""
    options = dict(doc.get("options")) if isinstance(doc.get("options"), dict) else {}

    if task_type == TaskType.ASSET_SITE_UPDATE:
        if not (options.get("scope_id") and options.get("scheduler_id")):
            return None
        return (
            "arl_task",
            CeleryRoutingKey.ASSET_TASK_LIGHT,
            {
                "celery_action": CeleryAction.ASSET_SITE_UPDATE,
                "data": {
                    "task_id": task_id,
                    "name": name,
                    "target": target or "资产站点更新",
                    "options": options,
                },
            },
        )

    if task_type == TaskType.ASSET_WIH_UPDATE:
        if not (options.get("scope_id") and options.get("scheduler_id")):
            return None
        return (
            "arl_task",
            CeleryRoutingKey.ASSET_TASK_LIGHT,
            {
                "celery_action": CeleryAction.ASSET_WIH_UPDATE,
                "data": {
                    "task_id": task_id,
                    "name": name,
                    "target": target or "资产组 WIH 更新",
                    "options": options,
                },
            },
        )

    if task_type == TaskType.ASSET_SITE_ADD:
        if not doc.get("cruising_target"):
            return None
        return (
            "arl_task",
            CeleryRoutingKey.ASSET_TASK_LIGHT,
            {
                "celery_action": CeleryAction.ADD_ASSET_SITE_TASK,
                "data": {
                    "task_id": task_id,
                    "name": name,
                    "target": target or "",
                    "options": options,
                },
            },
        )

    if task_type == TaskType.RISK_CRUISING:
        if not (doc.get("cruising_target") or doc.get("result_set_id")):
            return None
        return (
            "arl_task",
            CeleryRoutingKey.ASSET_TASK_HEAVY,
            {
                "celery_action": CeleryAction.RUN_RISK_CRUISING,
                "data": {
                    "task_id": task_id,
                    "name": name,
                    "target": target or "",
                    "options": options,
                },
            },
        )

    if task_type == TaskType.FOFA:
        fofa_ip = doc.get("fofa_ip")
        if not isinstance(fofa_ip, list) or not fofa_ip:
            return None
        return (
            "arl_task",
            CeleryRoutingKey.ASSET_TASK_LIGHT,
            {
                "celery_action": CeleryAction.FOFA_TASK,
                "data": {
                    "task_id": task_id,
                    "name": name,
                    "target": target or "",
                    "options": options,
                    "fofa_ip": list(fofa_ip),
                },
            },
        )

    if task_tag == TaskTag.MONITOR and task_type in (TaskType.DOMAIN, TaskType.IP):
        scope_id = str(options.get("scope_id") or doc.get("scope_id") or "")
        if not (isinstance(target, str) and target.strip() and scope_id):
            return None
        scheduler_id = str(options.get("scheduler_id") or "")
        data = {
            "domain": target,
            "scope_id": scope_id,
            "type": task_type,
            "monitor_options": options,
            "name": name,
            "task_id": task_id,
        }
        if scheduler_id and scheduler_id != "oneshot":
            data["scheduler_id"] = scheduler_id
            action = (
                CeleryAction.DOMAIN_EXEC_TASK
                if task_type == TaskType.DOMAIN
                else CeleryAction.IP_EXEC_TASK
            )
        else:
            action = (
                CeleryAction.ONESHOT_DOMAIN_EXEC_TASK
                if task_type == TaskType.DOMAIN
                else CeleryAction.ONESHOT_IP_EXEC_TASK
            )
        return (
            "arl_task",
            CeleryRoutingKey.ASSET_TASK_HEAVY,
            {"celery_action": action, "data": data},
        )

    if task_type in (TaskType.DOMAIN, TaskType.IP):
        if not (isinstance(target, str) and target.strip()):
            return None
        action = CeleryAction.DOMAIN_TASK if task_type == TaskType.DOMAIN else CeleryAction.IP_TASK
        return (
            "arl_task",
            CeleryRoutingKey.ASSET_TASK_HEAVY,
            {
                "celery_action": action,
                "data": {
                    "task_id": task_id,
                    "name": name,
                    "target": target,
                    "options": options,
                    "type": task_type,
                    "task_tag": task_tag or TaskTag.TASK,
                },
            },
        )

    return None


def claim_and_dispatch_task(
    col,
    doc,
    celery_mod,
    spec,
    *,
    mode,
    now=None,
    logger=None,
):
    """原子认领任务工单并重新派发到 Celery；派发失败时回滚工单状态。

    `mode`:
    - `"running"`: 被重启中断的运行中任务，重置为 `waiting` 并递增 `recovery_attempts`；
    - `"waiting"`: 队列丢失的孤儿排队任务，保持 `waiting` 并递增 `waiting_requeue_count`（不耗重跑次数）。

    返回 `(ok: bool, new_celery_id: str, next_attempt: int)`。
    """
    celery_task_attr, target_queue, task_options = spec
    celery_task_fn = getattr(celery_mod, celery_task_attr, None)
    apply_async = getattr(celery_task_fn, "apply_async", None)
    if not callable(apply_async):
        return False, "", int(doc.get("recovery_attempts") or 0)

    ts = float(now if now is not None else time.time())
    old_status = doc.get("status")
    old_celery_id = doc.get("celery_id")
    old_boot_id = str(doc.get("worker_boot_id", "") or "")
    prev_attempts = int(doc.get("recovery_attempts") or 0)
    prev_wait_requeue = int(doc.get("waiting_requeue_count") or 0)
    new_celery_id = str(uuid.uuid4())

    claim_filter = {"_id": doc["_id"], "status": old_status}
    if "celery_id" in doc:
        claim_filter["celery_id"] = old_celery_id
    if mode == "running" and old_boot_id:
        claim_filter["worker_boot_id"] = old_boot_id
    if mode == "waiting" and "last_requeued_at" in doc:
        claim_filter["last_requeued_at"] = doc["last_requeued_at"]

    if mode == "running":
        next_attempt = prev_attempts + 1
        set_fields = {
            "status": TaskStatus.WAITING,
            "celery_id": new_celery_id,
            "worker_node": "",
            "worker_boot_id": "",
            "worker_boot_time": 0,
            "recovery_attempts": next_attempt,
            "last_requeued_at": ts,
            "last_recovery_reason": "worker_rebooted",
            "end_time": "-",
            "end_reason": "",
            "error_msg": "",
        }
        rollback_fields = {
            "status": old_status,
            "celery_id": old_celery_id if old_celery_id is not None else "",
            "worker_node": doc.get("worker_node", ""),
            "worker_boot_id": old_boot_id,
            "worker_boot_time": doc.get("worker_boot_time", 0),
            "recovery_attempts": prev_attempts,
            "last_requeued_at": doc.get("last_requeued_at", 0),
            "last_recovery_reason": doc.get("last_recovery_reason", ""),
            "end_time": doc.get("end_time", "-"),
            "end_reason": doc.get("end_reason", ""),
            "error_msg": doc.get("error_msg", ""),
        }
    else:
        next_attempt = prev_attempts
        set_fields = {
            "status": TaskStatus.WAITING,
            "celery_id": new_celery_id,
            "last_requeued_at": ts,
            "waiting_requeue_count": prev_wait_requeue + 1,
            "last_recovery_reason": "orphan_waiting",
        }
        rollback_fields = {
            "status": old_status,
            "celery_id": old_celery_id if old_celery_id is not None else "",
            "last_requeued_at": doc.get("last_requeued_at", 0),
            "waiting_requeue_count": prev_wait_requeue,
            "last_recovery_reason": doc.get("last_recovery_reason", ""),
        }

    res = col.update_one(claim_filter, {"$set": set_fields})
    if getattr(res, "modified_count", 0) != 1:
        return False, "", prev_attempts

    try:
        apply_async(kwargs={"options": task_options}, queue=target_queue, task_id=new_celery_id)
    except Exception as exc:
        if logger:
            logger.error(f"Failed to re-enqueue task {doc['_id']} (mode={mode}, queue={target_queue}): {exc}")
        try:
            col.update_one(
                {"_id": doc["_id"], "celery_id": new_celery_id},
                {"$set": rollback_fields},
            )
        except Exception as rb_exc:
            if logger:
                logger.error(f"Failed to rollback task {doc['_id']} after re-enqueue error: {rb_exc}")
        return False, "", prev_attempts

    return True, new_celery_id, next_attempt
