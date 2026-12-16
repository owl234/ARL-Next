"""Celery Worker 按队列探活、恢复暂停态共享锁与队列健康诊断核心模块。

设计不变量：
1. 以 MongoDB 并发配置为基线，逐一校验所有已启用队列（arltask_heavy / arltask_light / arlgithub）
   既响应 Celery inspect，又在 RabbitMQ 中保持 consuming > 0，消除单一节点存活导致健康检查误报正常的盲区；
2. 通过共享备份卷上的文件锁与只读脏库标记，与 backup_workers 的恢复暂停态跨容器对齐：
   - 恢复执行期间（flock 持有）暂缓 consuming 断言，避免 autoheal 在恢复中途误重启 Worker；
   - 恢复在清库后异常中断（脏库锁定标记存在）时不触发自动重启，改由健康诊断与界面明确告警；
3. 提供同容器轻量级控制目录，供 scheduler 在确认队列零消费者或持续停滞时向 PID-1 守护器发起定向单队列重启。
"""

import argparse
import fcntl
import json
import os
import sys
import tempfile
import time

from app.modules import CeleryRoutingKey

MANAGED_QUEUE_ORDER = (
    CeleryRoutingKey.ASSET_TASK_HEAVY,
    CeleryRoutingKey.ASSET_TASK_LIGHT,
    CeleryRoutingKey.GITHUB_TASK,
)

QUEUE_CONFIG_KEYS = {
    CeleryRoutingKey.ASSET_TASK_HEAVY: "celery_heavy_concurrency",
    CeleryRoutingKey.ASSET_TASK_LIGHT: "celery_light_concurrency",
    CeleryRoutingKey.GITHUB_TASK: "github_concurrency",
}

QUEUE_HEALTH_CONFIG_ID = "queue_health"
RESTORE_LOCK_FILENAME = ".restore_pause.lock"
RESTORE_DIRTY_MARKER_FILENAME = ".restore_dirty_pause.json"
DEFAULT_FALLBACK_LOCK = "/tmp/arl_restore.lock"
DEFAULT_CONTROL_DIR = "/tmp/arl_worker_control"
DEFAULT_STALL_THRESHOLD = 3


def get_stall_threshold():
    """连续零推进巡检轮次阈值（默认 3 轮，范围 1-20）。"""
    raw = os.environ.get("ARL_QUEUE_STALL_THRESHOLD")
    if raw is None or str(raw).strip() == "":
        return DEFAULT_STALL_THRESHOLD
    try:
        return max(1, min(20, int(str(raw).strip())))
    except (TypeError, ValueError):
        return DEFAULT_STALL_THRESHOLD


def _resolve_shared_backup_dir(backup_dir=None):
    if backup_dir:
        return str(backup_dir)
    env_dir = os.environ.get("ARL_BACKUP_DIR")
    if env_dir and str(env_dir).strip():
        return str(env_dir).strip()
    try:
        from app.services.backup_service import get_backup_dir
        resolved = get_backup_dir()
        if resolved:
            return str(resolved)
    except Exception:
        pass
    backend_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
    return os.path.join(backend_root, "data", "backups")


def get_restore_lock_path(backup_dir=None):
    """返回跨容器共享的恢复暂停锁路径（优先位于 arl_backups 卷内）。"""
    target_dir = _resolve_shared_backup_dir(backup_dir=backup_dir)
    try:
        os.makedirs(target_dir, exist_ok=True)
        return os.path.join(target_dir, RESTORE_LOCK_FILENAME)
    except OSError:
        return DEFAULT_FALLBACK_LOCK


def get_restore_dirty_marker_path(backup_dir=None, lock_path=None):
    """返回恢复清库失败后的只读锁定标记路径。"""
    if lock_path:
        parent = os.path.dirname(os.path.abspath(str(lock_path)))
        return os.path.join(parent, RESTORE_DIRTY_MARKER_FILENAME)
    target_dir = _resolve_shared_backup_dir(backup_dir=backup_dir)
    try:
        os.makedirs(target_dir, exist_ok=True)
        return os.path.join(target_dir, RESTORE_DIRTY_MARKER_FILENAME)
    except OSError:
        return os.path.join("/tmp", RESTORE_DIRTY_MARKER_FILENAME)


def is_restore_pause_active(lock_path=None):
    """非阻塞探测恢复暂停锁是否正由活跃进程持有（跨容器共享 inode 生效）。"""
    path = lock_path or get_restore_lock_path()
    if not path or not os.path.exists(path):
        return False
    fd = None
    try:
        fd = os.open(path, os.O_RDWR)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass
        return False
    except OSError:
        return False
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass


def write_restore_dirty_marker(reason="", marker_path=None, now=None):
    """在数据库恢复已进入写库阶段但失败时原子写入脏库暂停标记。"""
    path = marker_path or get_restore_dirty_marker_path()
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    payload = {
        "paused_at": float(now if now is not None else time.time()),
        "reason": str(reason or "数据库恢复中途失败，扫描队列已锁定暂停")[:300],
    }
    tmp_path = None
    try:
        fd, tmp_path = tempfile.mkstemp(prefix=".restore_dirty_", suffix=".tmp", dir=parent)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False)
        os.replace(tmp_path, path)
        return payload
    except OSError:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
        return None


def read_restore_dirty_marker(marker_path=None):
    """读取脏库暂停标记；不存在或损坏时返回 None。"""
    path = marker_path or get_restore_dirty_marker_path()
    if not path or not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {"paused_at": 0.0, "reason": ""}
    except Exception:
        return None


def clear_restore_dirty_marker(marker_path=None):
    """清理脏库暂停标记（在恢复成功或 Worker 洁净重启时调用）。"""
    path = marker_path or get_restore_dirty_marker_path()
    if not path:
        return False
    try:
        os.unlink(path)
        return True
    except FileNotFoundError:
        return False
    except OSError:
        return False


def get_worker_control_dir(control_dir=None):
    if control_dir:
        return str(control_dir)
    env_dir = os.environ.get("ARL_WORKER_CONTROL_DIR")
    if env_dir and str(env_dir).strip():
        return str(env_dir).strip()
    return DEFAULT_CONTROL_DIR


def request_worker_restart(queue_name, reason="", control_dir=None, now=None):
    """向同容器 PID-1 进程守护器写入定向单队列 Worker 重启请求。"""
    q = str(queue_name or "").strip()
    if q not in MANAGED_QUEUE_ORDER:
        return False
    target_dir = get_worker_control_dir(control_dir=control_dir)
    try:
        os.makedirs(target_dir, exist_ok=True)
        req_path = os.path.join(target_dir, f"restart_{q}.json")
        payload = {
            "queue": q,
            "reason": str(reason or "queue_anomaly")[:200],
            "requested_at": float(now if now is not None else time.time()),
        }
        fd, tmp_path = tempfile.mkstemp(prefix=f".restart_{q}_", suffix=".tmp", dir=target_dir)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False)
        os.replace(tmp_path, req_path)
        return True
    except OSError:
        return False


def consume_worker_restart_requests(control_dir=None):
    """读取并消费待处理的定向重启请求列表，返回 [(queue_name, payload), ...]。"""
    target_dir = get_worker_control_dir(control_dir=control_dir)
    if not os.path.isdir(target_dir):
        return []
    requests_out = []
    for q in MANAGED_QUEUE_ORDER:
        req_path = os.path.join(target_dir, f"restart_{q}.json")
        if not os.path.isfile(req_path):
            continue
        payload = {"queue": q, "reason": "", "requested_at": 0.0}
        try:
            with open(req_path, "r", encoding="utf-8") as fh:
                loaded = json.load(fh)
            if isinstance(loaded, dict):
                payload.update(loaded)
        except Exception:
            pass
        try:
            os.unlink(req_path)
        except OSError:
            pass
        requests_out.append((q, payload))
    return requests_out


def clear_worker_restart_requests(control_dir=None):
    """清理控制目录下遗留的重启请求文件（容器启动时调用）。"""
    consume_worker_restart_requests(control_dir=control_dir)


def get_expected_worker_queues(perf_cfg=None):
    """返回三队列的目标并发配置映射 {queue: target_concurrency}。"""
    if perf_cfg is None:
        try:
            from app.utils.performance_config import get_performance_config
            perf_cfg = get_performance_config()
        except Exception:
            perf_cfg = {}
    cfg = perf_cfg if isinstance(perf_cfg, dict) else {}
    result = {}
    for queue_name in MANAGED_QUEUE_ORDER:
        key = QUEUE_CONFIG_KEYS[queue_name]
        raw_val = cfg.get(key, 1)
        try:
            val = max(0, int(raw_val))
        except (TypeError, ValueError):
            val = 1
        result[queue_name] = val
    return result


def _count_runtime_processes_for_queue(runtime_stats, target_queue):
    if not isinstance(runtime_stats, dict):
        return None
    from app.helpers.task_recovery import _worker_matches_queue

    matched = False
    total = 0
    for node, node_stats in runtime_stats.items():
        if not _worker_matches_queue(node, target_queue):
            continue
        matched = True
        if not isinstance(node_stats, dict):
            continue
        pool_info = node_stats.get("pool") or {}
        processes = pool_info.get("processes")
        if isinstance(processes, list):
            total += len(processes)
        else:
            try:
                total += int(pool_info.get("max-concurrency", 0))
            except (TypeError, ValueError):
                pass
    return total if matched else None


def _count_map_items_for_queue(task_map, target_queue):
    if not isinstance(task_map, dict):
        return 0
    from app.helpers.task_recovery import _worker_matches_queue

    total = 0
    for node, tasks in task_map.items():
        if _worker_matches_queue(node, target_queue) and isinstance(tasks, list):
            total += len(tasks)
    return total


def evaluate_worker_health(
    expected_queues,
    ping_map=None,
    queue_stats=None,
    queue_probe_status="ok",
    *,
    restore_active=False,
    dirty_marker=None,
    runtime_stats=None,
    active_map=None,
    reserved_map=None,
    waiting_counts=None,
    stall_info=None,
    stall_threshold=None,
    now=None,
):
    """综合 Celery 节点响应、RabbitMQ 队列状态、备份恢复态与停滞计数生成统一健康报告。"""
    from app.helpers.task_recovery import _worker_matches_queue, evaluate_queue_group

    ts = float(now if now is not None else time.time())
    threshold = get_stall_threshold() if stall_threshold is None else max(1, int(stall_threshold))
    ping_nodes = set(ping_map.keys()) if isinstance(ping_map, dict) else set()
    stats_nodes = set(runtime_stats.keys()) if isinstance(runtime_stats, dict) else set()
    online_nodes = ping_nodes | stats_nodes
    waiting_map = waiting_counts if isinstance(waiting_counts, dict) else {}
    stall_map = stall_info if isinstance(stall_info, dict) else {}
    dirty_paused = bool(dirty_marker)
    dirty_reason = str((dirty_marker or {}).get("reason") or "") if isinstance(dirty_marker, dict) else ""

    queues_report = {}
    anomalies = []
    healthcheck_ok = True

    broker_ok = queue_probe_status == "ok" and isinstance(queue_stats, dict)
    if queue_probe_status == "error":
        healthcheck_ok = False
        anomalies.append({
            "queue": "all",
            "code": "broker_error",
            "ready": 0,
            "waiting_db": sum(int(v or 0) for v in waiting_map.values()),
            "consuming": 0,
            "detected_at": ts,
        })

    for q in MANAGED_QUEUE_ORDER:
        target = int(expected_queues.get(q, 1) or 0)
        enabled = target > 0
        runtime_proc = _count_runtime_processes_for_queue(runtime_stats, q)
        node_online = any(_worker_matches_queue(node, q) for node in online_nodes)
        qinfo = evaluate_queue_group(queue_stats, q) if broker_ok else {"known": False, "ready": 0, "consuming": 0}
        consuming = int(qinfo["consuming"]) if qinfo["known"] else 0
        ready = int(qinfo["ready"]) if qinfo["known"] else 0
        active_cnt = _count_map_items_for_queue(active_map, q)
        reserved_cnt = _count_map_items_for_queue(reserved_map, q)
        waiting_db = int(waiting_map.get(q, 0) or 0)
        q_stall = stall_map.get(q) if isinstance(stall_map.get(q), dict) else {}
        stall_streak = int(q_stall.get("streak", 0) or 0)

        if not enabled:
            q_status = "disabled"
        elif queue_probe_status == "error":
            q_status = "broker_error"
        elif not node_online:
            q_status = "worker_offline"
            healthcheck_ok = False
            anomalies.append({
                "queue": q,
                "code": "worker_offline",
                "ready": ready,
                "waiting_db": waiting_db,
                "consuming": consuming,
                "detected_at": ts,
            })
        elif broker_ok and consuming <= 0:
            if restore_active:
                q_status = "restore_paused"
            elif dirty_paused:
                q_status = "restore_dirty_paused"
                anomalies.append({
                    "queue": q,
                    "code": "restore_dirty_paused",
                    "ready": ready,
                    "waiting_db": waiting_db,
                    "consuming": 0,
                    "reason": dirty_reason,
                    "detected_at": float((dirty_marker or {}).get("paused_at") or ts),
                })
            else:
                q_status = "zero_consumers"
                healthcheck_ok = False
                anomalies.append({
                    "queue": q,
                    "code": "zero_consumers",
                    "ready": ready,
                    "waiting_db": waiting_db,
                    "consuming": 0,
                    "detected_at": ts,
                })
        elif stall_streak >= threshold and (ready > 0 or waiting_db > 0) and active_cnt == 0 and reserved_cnt == 0:
            q_status = "stalled"
            anomalies.append({
                "queue": q,
                "code": "stalled",
                "ready": ready,
                "waiting_db": waiting_db,
                "consuming": consuming,
                "stall_streak": stall_streak,
                "detected_at": float(q_stall.get("first_stalled_at") or ts),
            })
        else:
            q_status = "healthy"

        queues_report[q] = {
            "enabled": enabled,
            "target_concurrency": target,
            "runtime_concurrency": runtime_proc,
            "online": node_online,
            "consuming": consuming,
            "ready": ready,
            "active": active_cnt,
            "reserved": reserved_cnt,
            "waiting_db": waiting_db,
            "stall_streak": stall_streak,
            "status": q_status,
        }

    if anomalies:
        overall_status = "degraded"
    elif restore_active:
        overall_status = "paused"
    else:
        overall_status = "healthy"

    return {
        "updated_at": ts,
        "status": overall_status,
        "healthy": healthcheck_ok,
        "restore_paused": bool(restore_active),
        "restore_dirty_paused": dirty_paused,
        "restore_dirty_reason": dirty_reason,
        "broker_status": queue_probe_status,
        "queues": queues_report,
        "anomalies": anomalies,
    }


def load_persisted_queue_health(conn_db_fn=None):
    """读取 scheduler 持久化的队列健康快照文档（无记录或异常时返回 None）。"""
    try:
        if conn_db_fn is None:
            from app.utils.conn import conn_db
            conn_db_fn = conn_db
        col = conn_db_fn("system_config")
        if not col or not hasattr(col, "find_one"):
            return None
        doc = col.find_one({"_id": QUEUE_HEALTH_CONFIG_ID})
        if isinstance(doc, dict):
            out = dict(doc)
            out.pop("_id", None)
            return out
    except Exception:
        pass
    return None


def save_queue_health_snapshot(snapshot, conn_db_fn=None):
    """将队列健康快照持久化到 system_config，供 Web/API 低开销读取。"""
    if not isinstance(snapshot, dict):
        return False
    try:
        if conn_db_fn is None:
            from app.utils.conn import conn_db
            conn_db_fn = conn_db
        col = conn_db_fn("system_config")
        if not col or not hasattr(col, "update_one"):
            return False
        doc = dict(snapshot)
        doc.pop("_id", None)
        col.update_one(
            {"_id": QUEUE_HEALTH_CONFIG_ID},
            {"$set": doc},
            upsert=True,
        )
        return True
    except Exception:
        return False


def count_waiting_tasks_by_queue(conn_db_fn=None):
    """统计 MongoDB 中当前各队列的 waiting 任务数量。"""
    from app.helpers.task_recovery import infer_target_queue
    from app.modules import TaskStatus

    counts = {q: 0 for q in MANAGED_QUEUE_ORDER}
    try:
        if conn_db_fn is None:
            from app.utils.conn import conn_db
            conn_db_fn = conn_db
        for col_name in ("task", "github_task"):
            col = conn_db_fn(col_name)
            if not col or not hasattr(col, "find"):
                continue
            cursor = col.find({"status": TaskStatus.WAITING}, {"type": 1, "worker_node": 1})
            for doc in cursor:
                if not isinstance(doc, dict):
                    continue
                q = infer_target_queue(doc, collection=col_name)
                if q == CeleryRoutingKey.ASSET_TASK:
                    q = CeleryRoutingKey.ASSET_TASK_HEAVY
                if q in counts:
                    counts[q] += 1
    except Exception:
        pass
    return counts


def probe_live_worker_health(
    celery_app=None,
    *,
    timeout=5.0,
    include_broker=True,
    perf_cfg=None,
    runtime_stats=None,
    include_waiting_db=False,
    include_persisted_stall=True,
    lock_path=None,
    marker_path=None,
    conn_db_fn=None,
    logger=None,
):
    """实时探测 Celery Worker 与 RabbitMQ 队列健康状态。"""
    from app.helpers.task_recovery import probe_broker_queues

    if celery_app is None:
        from app.celerytask import celery as default_celery
        celery_app = default_celery

    expected = get_expected_worker_queues(perf_cfg=perf_cfg)
    restore_active = is_restore_pause_active(lock_path=lock_path)
    dirty_marker = read_restore_dirty_marker(marker_path=marker_path)

    ping_map = None
    stats_map = runtime_stats
    try:
        inspector = celery_app.control.inspect(timeout=float(timeout)) if celery_app else None
        if inspector:
            if stats_map is None:
                ping_map = inspector.ping()
            else:
                ping_map = {k: {"ok": "pong"} for k in stats_map.keys()}
    except Exception as exc:
        if logger:
            logger.warning(f"worker_health inspect failed: {exc}")

    if include_broker:
        queue_stats, queue_probe_status = probe_broker_queues(celery_app, logger=logger)
    else:
        queue_stats, queue_probe_status = None, "unsupported"

    waiting_counts = count_waiting_tasks_by_queue(conn_db_fn=conn_db_fn) if include_waiting_db else {}
    stall_info = {}
    if include_persisted_stall:
        persisted = load_persisted_queue_health(conn_db_fn=conn_db_fn)
        if isinstance(persisted, dict) and isinstance(persisted.get("queues"), dict):
            for q, qdata in persisted["queues"].items():
                if isinstance(qdata, dict) and int(qdata.get("stall_streak", 0) or 0) > 0:
                    stall_info[q] = {
                        "streak": int(qdata.get("stall_streak", 0) or 0),
                        "first_stalled_at": persisted.get("updated_at", 0.0),
                    }

    return evaluate_worker_health(
        expected,
        ping_map=ping_map,
        queue_stats=queue_stats,
        queue_probe_status=queue_probe_status,
        restore_active=restore_active,
        dirty_marker=dirty_marker,
        runtime_stats=stats_map,
        waiting_counts=waiting_counts,
        stall_info=stall_info,
    )


def _cli_main(argv=None):
    parser = argparse.ArgumentParser(description="ARL-Next Celery Worker 按队列精准健康探针")
    parser.add_argument("--timeout", type=float, default=10.0, help="Celery inspect 超时秒数")
    parser.add_argument("--no-broker", action="store_true", help="跳过 RabbitMQ 被动队列消费数校验")
    parser.add_argument("--json", action="store_true", dest="as_json", help="以 JSON 格式输出完整诊断信息")
    args = parser.parse_args(argv)

    report = probe_live_worker_health(
        timeout=args.timeout,
        include_broker=not args.no_broker,
        include_waiting_db=False,
        include_persisted_stall=False,
    )
    if args.as_json:
        print(json.dumps(report, ensure_ascii=False))
    else:
        parts = []
        for q in MANAGED_QUEUE_ORDER:
            info = report["queues"].get(q, {})
            if not info.get("enabled"):
                continue
            parts.append(f"{q}={info.get('status')}(online={info.get('online')},consuming={info.get('consuming')},ready={info.get('ready')})")
        print(f"[worker_health] healthy={report['healthy']} status={report['status']} " + " ".join(parts))
    return 0 if report.get("healthy") else 1


if __name__ == "__main__":
    sys.exit(_cli_main())
