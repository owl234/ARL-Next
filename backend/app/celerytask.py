import os
import signal
import socket
import time
import uuid
from bson import ObjectId
from app.config import Config
from celery import Celery, platforms, current_task
from app import utils
from app import tasks as wrap_tasks
from app.modules import CeleryAction, TaskStatus, CeleryRoutingKey

logger = utils.get_logger()

celery = Celery('task', broker=Config.CELERY_BROKER_URL)

celery.conf.update(
    task_acks_late=True,
    worker_max_tasks_per_child=50,
    broker_connection_retry_on_startup=True,
    broker_connection_max_retries=None,
    broker_heartbeat=30,
    worker_cancel_long_running_tasks_on_connection_loss=True,
    task_soft_time_limit=2592000,
    task_time_limit=2592300,
    worker_prefetch_multiplier=1,
    broker_transport_options={"max_retries": 3, "interval_start": 0, "interval_step": 0.2, "interval_max": 0.5},
)
platforms.C_FORCE_ROOT = True

from celery.signals import task_prerun, task_postrun, worker_process_init, task_failure
try:
    from celery.signals import worker_ready, worker_shutdown
except ImportError:
    worker_ready = None
    worker_shutdown = None
try:
    from celery.exceptions import WorkerLostError
except ImportError:
    try:
        from billiard.exceptions import WorkerLostError
    except ImportError:
        WorkerLostError = None

from app.utils import arl_task_id_var, MongoSyslogHandler
from app.utils.packet_lease import release_task_packet_slots
import threading
_token_local = threading.local()

WORKER_BOOT_ID = f"{socket.gethostname()}:{int(time.time())}:{uuid.uuid4().hex[:8]}"
WORKER_BOOT_TIME = time.time()


def _resolve_worker_nodename(obj=None):
    if obj is not None:
        hostname = getattr(obj, "hostname", None)
        if hostname:
            return str(hostname)
    env_name = os.environ.get("CELERY_WORKER_NAME")
    if env_name:
        return str(env_name)
    return socket.gethostname()


def _register_worker_instance(sender=None, status="ready", **kw):
    try:
        worker_node = _resolve_worker_nodename(sender)
        col = utils.conn_db("worker_instances")
        if col and hasattr(col, "update_one"):
            col.update_one(
                {"_id": worker_node},
                {
                    "$set": {
                        "worker_node": worker_node,
                        "boot_id": WORKER_BOOT_ID,
                        "boot_time": WORKER_BOOT_TIME,
                        "pid": os.getpid(),
                        "status": status,
                        "updated_at": time.time(),
                    }
                },
                upsert=True,
            )
    except Exception:
        pass


def on_worker_ready(sender=None, **kw):
    _register_worker_instance(sender=sender, status="ready")


def on_worker_shutdown(sender=None, **kw):
    _register_worker_instance(sender=sender, status="stopped")


if worker_ready is not None:
    worker_ready.connect(on_worker_ready)
if worker_shutdown is not None:
    worker_shutdown.connect(on_worker_shutdown)


@worker_process_init.connect
def setup_worker_process(**kw):
    try:
        MongoSyslogHandler._ensure_worker()
    except Exception:
        pass

@task_prerun.connect
def setup_task_context(task_id, task, args, kwargs, **kw):
    try:
        options = None
        if args and len(args) > 0:
            options = args[0]
        elif kwargs and 'options' in kwargs:
            options = kwargs.get('options')
            
        business_task_id = "global"
        if isinstance(options, dict):
            if "data" in options and isinstance(options["data"], dict):
                business_task_id = options["data"].get("task_id") or options["data"].get("scheduler_id") or options["data"].get("_id") or "global"
            elif "task_id" in options:
                business_task_id = options.get("task_id") or "global"
            elif "scheduler_id" in options:
                business_task_id = options.get("scheduler_id") or "global"
            elif "_id" in options:
                business_task_id = options.get("_id") or "global"
                
        token = arl_task_id_var.set(str(business_task_id))
        _token_local.token = token

        worker_node = _resolve_worker_nodename(getattr(task, "request", None))
        worker_meta = {
            "worker_node": worker_node,
            "worker_boot_id": WORKER_BOOT_ID,
            "worker_boot_time": WORKER_BOOT_TIME,
        }
        terminal_guard = {"$nin": [TaskStatus.DONE, TaskStatus.ERROR, TaskStatus.STOP]}
        celery_id_guard = (
            [
                {"celery_id": str(task_id)},
                {"celery_id": ""},
                {"celery_id": "celery_id_placeholder"},
                {"celery_id": {"$exists": False}},
            ]
            if task_id
            else None
        )
        updated = False
        if business_task_id and business_task_id != "global":
            b_str = str(business_task_id)
            if ObjectId.is_valid(b_str):
                base_filter = {"_id": ObjectId(b_str), "status": terminal_guard}
                if celery_id_guard is not None:
                    base_filter["$or"] = celery_id_guard
                for col_name in ("task", "github_task"):
                    col = utils.conn_db(col_name)
                    if col and hasattr(col, "update_one"):
                        res = col.update_one(base_filter, {"$set": worker_meta})
                        if getattr(res, "matched_count", 0) > 0:
                            updated = True
                            break
        if not updated and task_id:
            for col_name in ("task", "github_task"):
                col = utils.conn_db(col_name)
                if col and hasattr(col, "update_one"):
                    res = col.update_one(
                        {"celery_id": str(task_id), "status": terminal_guard},
                        {"$set": worker_meta},
                    )
                    if getattr(res, "matched_count", 0) > 0:
                        break
    except Exception:
        pass

@task_postrun.connect
def teardown_task_context(**kw):
    token = getattr(_token_local, 'token', None)
    if token:
        try:
            arl_task_id_var.reset(token)
        except ValueError:
            pass
        _token_local.token = None

@task_failure.connect
def handle_task_failure(sender=None, task_id=None, exception=None, args=None, kwargs=None, traceback=None, einfo=None, **kw):
    """
    捕获 Celery Worker 执行失败，特别针对 Linux 内核 OOM Killer (SIGKILL / Signal 9 / WorkerLostError)
    实现秒级熔断收敛，在 MongoDB 任务记录与对应 task_id 的 syslog 中抛出完整诊断卡片，
    防止 RabbitMQ 重复投递导致无限 OOM 崩溃循环，让后续排队任务正常拉起。
    """
    try:
        exc_str = str(exception)
        is_worker_lost = False
        if WorkerLostError and isinstance(exception, WorkerLostError):
            is_worker_lost = True
        elif "signal 9" in exc_str or "SIGKILL" in exc_str or "exitcode 137" in exc_str or "WorkerLostError" in exc_str:
            is_worker_lost = True

        # 提取业务任务编号 (business_task_id)
        options = None
        if args and len(args) > 0:
            options = args[0]
        elif kwargs and 'options' in kwargs:
            options = kwargs.get('options')

        business_task_id = None
        if isinstance(options, dict):
            if "data" in options and isinstance(options["data"], dict):
                business_task_id = options["data"].get("task_id") or options["data"].get("scheduler_id") or options["data"].get("_id")
            elif "task_id" in options:
                business_task_id = options.get("task_id")
            elif "scheduler_id" in options:
                business_task_id = options.get("scheduler_id")
            elif "_id" in options:
                business_task_id = options.get("_id")

        target_collection = 'task'
        task_data = None
        if business_task_id and business_task_id != "global":
            try:
                b_task_id_str = str(business_task_id)
                if ObjectId.is_valid(b_task_id_str):
                    task_data = utils.conn_db('task').find_one({"_id": ObjectId(b_task_id_str)})
                    if not task_data:
                        task_data = utils.conn_db('github_task').find_one({"_id": ObjectId(b_task_id_str)})
                        if task_data:
                            target_collection = 'github_task'
            except Exception:
                pass

        if not task_data and task_id:
            task_data = utils.conn_db('task').find_one({"celery_id": str(task_id)})
            if not task_data:
                task_data = utils.conn_db('github_task').find_one({"celery_id": str(task_id)})
                if task_data:
                    target_collection = 'github_task'

        if not task_data:
            logger.warning(f"Task failure handler: could not locate task for celery_id={task_id}, exc={exc_str}")
            return

        db_id = task_data["_id"]
        current_status = task_data.get("status", "")
        # 如果任务已经被标记为结束或手动停止，不重复覆盖
        if current_status in [TaskStatus.DONE, TaskStatus.STOP]:
            return

        curr_d = utils.curr_date()
        if is_worker_lost:
            last_phase = current_status or "未知阶段"
            log_msg = (
                f"【🚨 CRITICAL 异常抛出】【OOM-KILLER】检测到 Worker 扫描子进程异常终止 (WorkerLostError: signal 9 SIGKILL)！\n"
                f"• 根因推断: Linux 内核物理内存耗尽 (OOM Killer) 强行杀死扫描子进程 (或宿主机外部强制 SIGKILL)\n"
                f"• 中断阶段: 任务在【{last_phase}】阶段失联\n"
                f"• 原始异常: {exc_str}\n"
                f"• 排查指引: \n"
                f"   1. 登录宿主机执行: dmesg -T | grep -i oom 确认内核 OOM 强杀记录\n"
                f"   2. 检查宿主机内存与 Swap 分区（建议配置 2GB~4GB Swap 规避突发峰值）\n"
                f"   3. 避免在较小内存机器上配置超大域名/目录爆破字典或超高扫描并发\n"
                f"• 熔断保护: 当前任务已标记为 ERROR 终止态，Worker 槽位已释放，排队任务正常继续执行"
            )
            logger.critical(f"Task {db_id} terminated prematurely by OOM/SIGKILL in phase [{last_phase}]")
            end_reason = "系统内存耗尽 (OOM Killer 强杀)"
        else:
            log_msg = f"【❌ 任务执行异常】Celery Worker 报告未捕获错误: {exc_str}"
            logger.error(f"Task {db_id} failed with error: {exc_str}")
            end_reason = f"任务执行异常: {exc_str[:100]}"

        # 写入该任务的专属 syslog 日志集合 (整型时间戳统一模型)
        try:
            utils.conn_db('syslog').insert_one({
                "task_id": str(db_id),
                "message": log_msg,
                "level": "CRITICAL" if is_worker_lost else "ERROR",
                "time": curr_d,
                "timestamp": int(time.time())
            })
        except Exception as log_err:
            logger.error(f"Failed to insert failure syslog for task {db_id}: {log_err}")

        # 数据库原子级更新为 ERROR，同时防范与用户在 Web 端手动点击 STOP 的时序竞态
        try:
            update_ret = utils.conn_db(target_collection).update_one(
                {"_id": db_id, "status": {"$nin": [TaskStatus.DONE, TaskStatus.STOP]}},
                {"$set": {
                    "status": TaskStatus.ERROR,
                    "end_reason": end_reason,
                    "error_msg": exc_str,
                    "end_time": curr_d
                }}
            )
            if update_ret.matched_count == 0:
                logger.info(f"Task {db_id} was already finalized or stopped, skipping failure overwrite.")
            elif target_collection == 'task':
                try:
                    from app.utils.task_statistics import flush_task_statistic_safely
                    threading.Thread(
                        target=flush_task_statistic_safely,
                        args=(str(db_id), logger, utils.conn_db),
                        daemon=True,
                        name=f"FlushTaskStat-{db_id}"
                    ).start()
                except Exception as stat_err:
                    logger.warning(f"Failed to spawn flush_task_statistic_safely thread for task {db_id}: {stat_err}")
        except Exception as db_err:
            logger.error(f"Failed to update task {db_id} status on failure: {db_err}")

        release_task_packet_slots(str(db_id), collection=utils.conn_db("packet_phase_lease"))

        # 异步线程清理临时文件，规避 Celery 主进程同步 I/O 阻塞导致 RabbitMQ 心跳超时
        try:
            threading.Thread(
                target=utils.clean_task_tmp_files,
                args=(str(db_id),),
                daemon=True,
                name=f"CleanTmpFiles-{db_id}"
            ).start()
        except Exception as clean_err:
            logger.warning(f"Failed to spawn clean_task_tmp_files thread for task {db_id}: {clean_err}")

    except Exception as e:
        logger.exception(f"Unexpected error in handle_task_failure: {e}")


@celery.task(queue=CeleryRoutingKey.ASSET_TASK)
def arl_task(options):
    # 这里不检验 celery_action， 调用的时候区分
    run_task(options)


@celery.task(name='app.celerytask.dict_import_celery_task', queue=CeleryRoutingKey.ASSET_TASK_LIGHT)
def dict_import_celery_task(task_id, temp_file_path, target_dict_path):
    """
    异步超大字典流式导入与去重写入（由 Celery Worker 容器独立调度执行，彻底规避 Web 容器 Worker 回收中断）
    """
    from app.services.dict_upload import background_process_dict
    background_process_dict(task_id, temp_file_path, target_dict_path)


@celery.task(name='app.celerytask.nuclei_template_sync_task', queue=CeleryRoutingKey.ASSET_TASK_LIGHT)
def nuclei_template_sync_task(zip_file_path=None, target_version=None):
    """
    Worker 节点协同更新官方社区模板（保持多容器环境模板版本与 Web 面板一致）
    """
    logger.info("Executing Worker nuclei_template_sync_task...")
    try:
        from app.services.nuclei_template_service import (
            get_community_templates_dir,
            extract_templates_zip_to_dir,
            update_templates_config_version,
            load_community_index,
        )
        import os
        import requests
        from app.config import Config

        target_dir = get_community_templates_dir() or "/root/nuclei-templates"
        if zip_file_path and os.path.isfile(zip_file_path):
            extract_templates_zip_to_dir(zip_file_path, target_dir)
            if target_version:
                update_templates_config_version(target_version)
        else:
            mirrors = ["https://ghfast.top/", "https://ghproxy.net/"]
            raw_url = "https://github.com/projectdiscovery/nuclei-templates/releases/latest/download/nuclei-templates.zip"
            tmp_zip = os.path.join(Config.TMP_PATH, "worker_nuclei_sync.zip")
            for m in mirrors:
                try:
                    resp = requests.get(f"{m}{raw_url}", stream=True, timeout=30)
                    if resp.status_code == 200:
                        with open(tmp_zip, "wb") as f:
                            for chunk in resp.iter_content(chunk_size=128 * 1024):
                                if chunk:
                                    f.write(chunk)
                        extract_templates_zip_to_dir(tmp_zip, target_dir)
                        if target_version:
                            update_templates_config_version(target_version)
                        if os.path.exists(tmp_zip):
                            os.unlink(tmp_zip)
                        break
                except Exception as ex:
                    logger.warning(f"Worker mirror sync attempt {m} failed: {ex}")
        load_community_index(force_refresh=True)
        logger.info("Worker nuclei_template_sync_task completed successfully.")
    except Exception as e:
        logger.error(f"Worker nuclei_template_sync_task failed: {e}")


def sigterm_handler(signum, frame):
    if not current_task:
        return
    req = getattr(current_task, "request", None)
    celery_id = getattr(req, "id", "") or ""
    delivery_info = getattr(req, "delivery_info", None)
    routing_key = delivery_info.get("routing_key", "unknown") if isinstance(delivery_info, dict) else "unknown"
    logger.info(f"Caught signal {signum}, celery_id:{celery_id} terminating {routing_key}...")

    logger.info(f"{req}")
    # Removed writing TaskStatus.STOP to database so that interrupted tasks remain RUNNING
    # and can be automatically resumed/re-executed when RabbitMQ requeues them.

    utils.exit_gracefully(signum, frame)


def _install_sigterm_handler():
    """Install task SIGTERM handler on main thread and return previous handler."""
    try:
        return signal.signal(signal.SIGTERM, sigterm_handler)
    except ValueError:
        return None


def _restore_sigterm_handler(prev_handler):
    """Restore previous SIGTERM handler when run_task returns control to Celery pool."""
    if prev_handler is None:
        return
    try:
        if signal.getsignal(signal.SIGTERM) is sigterm_handler:
            signal.signal(signal.SIGTERM, prev_handler)
    except ValueError:
        pass


def run_task(options):
    """Execute one queued task while scoping the task SIGTERM handler to the active run."""
    prev_sigterm = _install_sigterm_handler()
    try:
        _run_task_with_managed_signal(options)
    finally:
        _restore_sigterm_handler(prev_sigterm)


# 附属参数 -> 父开关映射：父开关关闭时，附属参数（字典、端口策略等）不会被扫描阶段读取，
# 因此不应出现在启动日志中，避免被误读为对应阶段已执行。
TASK_OPTION_PARENT_SWITCH = {
    "domain_brute_type": "domain_brute",
    "alt_dns_dict": "alt_dns",
    "port_scan_type": "port_scan",
    "port_custom": "port_scan",
    "host_timeout_type": "port_scan",
    "host_discovery_mode": "port_scan",
    "exclude_ports": "port_scan",
    "file_leak_dict": "file_leak",
}


def build_task_options_summary(task_options):
    """生成任务启动日志的配置摘要：仅列出已开启的开关及其生效中的附属参数。"""
    if not isinstance(task_options, dict):
        return []
    summary = []
    for key, value in task_options.items():
        parent = TASK_OPTION_PARENT_SWITCH.get(key)
        if parent and task_options.get(parent) is not True:
            continue
        if value is True:
            summary.append(f"已开启 {key}")
        elif isinstance(value, str) and value:
            summary.append(f"{key}: {value}")
    return summary


def _run_task_with_managed_signal(options):
    action = options.get("celery_action")
    data = options.get("data")
    action_map = {
        CeleryAction.DOMAIN_TASK_SYNC_TASK: domain_task_sync,
        CeleryAction.DOMAIN_EXEC_TASK: domain_exec,
        CeleryAction.IP_EXEC_TASK: ip_exec,
        CeleryAction.DOMAIN_TASK: domain_task,
        CeleryAction.IP_TASK: ip_task,
        CeleryAction.RUN_RISK_CRUISING: run_risk_cruising_task,
        CeleryAction.FOFA_TASK: fofa_task,
        CeleryAction.GITHUB_TASK_TASK: github_task_task,
        CeleryAction.GITHUB_TASK_MONITOR: github_task_monitor,
        CeleryAction.ASSET_SITE_UPDATE: asset_site_update,
        CeleryAction.ADD_ASSET_SITE_TASK: asset_site_add_task,
        CeleryAction.ASSET_WIH_UPDATE: asset_wih_update_task,
        CeleryAction.ONESHOT_DOMAIN_EXEC_TASK: oneshot_domain_exec,
        CeleryAction.ONESHOT_IP_EXEC_TASK: oneshot_ip_exec,
        CeleryAction.GITHUB_THREAT_CVE: github_threat_cve_task,
        CeleryAction.GITHUB_THREAT_TOOLS: github_threat_tools_task,
        CeleryAction.GITHUB_THREAT_HACKERS: github_threat_hackers_task,
    }
    start_time = time.time()
    # 这里监控任务 task_id 和 target 是空的
    logger.info("run_task action:{} time: {}".format(action, start_time))
    logger.info("name:{}, target:{}, task_id:{}".format(
        data.get("name"), data.get("target"), data.get("task_id")))

    active_opts = build_task_options_summary(data.get("options", {}))
    if active_opts:
        logger.info(f"任务配置: {', '.join(active_opts)}")

    task_id = data.get("task_id")
    if task_id:
        try:
            # 校验任务是否已被人工主动停止或已结束
            item_col_name = 'task'
            item = utils.conn_db('task').find_one({"_id": ObjectId(task_id)})
            if not item:
                item = utils.conn_db('github_task').find_one({"_id": ObjectId(task_id)})
                if item:
                    item_col_name = 'github_task'

            allow_after_done = (
                CeleryAction.DOMAIN_TASK_SYNC_TASK,
            )
            is_terminal = bool(
                item and item.get("status") in (TaskStatus.STOP, TaskStatus.ERROR, TaskStatus.DONE)
            )
            if is_terminal:
                # 仅 DOMAIN_TASK_SYNC_TASK 会复用已结束扫描任务的 task_id；
                # 其余动作（含 ASSET_SITE_UPDATE / ASSET_WIH_UPDATE / ADD_ASSET_SITE_TASK）均持有独立工单，终态重复投递一律跳过
                if action not in allow_after_done:
                    logger.info(f"Task {task_id} has been stopped or ended ({item.get('status')}), skip execution")
                    return

            # celery_id 世代校验：对账补发生成新 celery_id 后，若旧重复消息迟到则直接跳过并 ACK
            # DOMAIN_TASK_SYNC_TASK 复用原扫描任务的 task_id，不覆写其 celery_id，需豁免
            req = getattr(current_task, "request", None) if current_task else None
            current_celery_id = str(getattr(req, "id", "") or "")
            stored_celery_id = str((item or {}).get("celery_id") or "")
            if (
                item
                and action != CeleryAction.DOMAIN_TASK_SYNC_TASK
                and current_celery_id
                and stored_celery_id
                and stored_celery_id != "celery_id_placeholder"
                and current_celery_id != stored_celery_id
            ):
                logger.info(
                    f"Task {task_id} celery_id mismatch (msg={current_celery_id}, db={stored_celery_id}), "
                    f"skip stale duplicate delivery"
                )
                return

            # RabbitMQ 原生重投（AMQP redelivered=True 且任务已离开 waiting）计数与上限熔断
            delivery_info = getattr(req, "delivery_info", None)
            is_native_redelivery = bool(
                item
                and action != CeleryAction.DOMAIN_TASK_SYNC_TASK
                and isinstance(delivery_info, dict)
                and delivery_info.get("redelivered") is True
                and item.get("status") not in (TaskStatus.WAITING, TaskStatus.DONE, TaskStatus.ERROR, TaskStatus.STOP)
            )
            if is_native_redelivery:
                from app.helpers.task_recovery import get_max_recovery_attempts
                prev_attempts = int(item.get("recovery_attempts") or 0)
                max_attempts = get_max_recovery_attempts()
                curr_d = utils.curr_date()
                if prev_attempts >= max_attempts:
                    err_msg = (
                        f"任务被消息队列重复重投，已达最大自动恢复次数 ({max_attempts}/{max_attempts})，"
                        f"已保留半程资产并收敛为异常失败"
                    )
                    logger.warning(f"Task {task_id} reached max native redelivery attempts ({max_attempts}), stopping.")
                    cap_res = utils.conn_db(item_col_name).update_one(
                        {"_id": item["_id"], "status": {"$nin": [TaskStatus.DONE, TaskStatus.STOP, TaskStatus.ERROR]}},
                        {"$set": {
                            "status": TaskStatus.ERROR,
                            "end_time": curr_d,
                            "end_reason": "服务重启/异常中断（已达最大自动恢复次数）",
                            "error_msg": err_msg,
                        }},
                    )
                    if cap_res is not None and getattr(cap_res, "modified_count", 1) == 0:
                        logger.info(f"Task {task_id} already transitioned to terminal state concurrently, skip cap side effects.")
                        return
                    try:
                        utils.clean_task_tmp_files(str(task_id))
                    except Exception as clean_err:
                        logger.warning(f"Failed to clean temporary disk files for capped task {task_id}: {clean_err}")
                    try:
                        release_task_packet_slots(str(task_id), collection=utils.conn_db("packet_phase_lease"))
                    except Exception:
                        pass
                    if item_col_name == "task" and item.get("task_tag") == "monitor":
                        item_opts = item.get("options") if isinstance(item.get("options"), dict) else {}
                        scheduler_id = item_opts.get("scheduler_id") or data.get("scheduler_id")
                        if scheduler_id and ObjectId.is_valid(str(scheduler_id)):
                            try:
                                utils.conn_db("scheduler").update_one(
                                    {"_id": ObjectId(str(scheduler_id))},
                                    {"$set": {"next_run_time": int(time.time()) + 60}},
                                )
                            except Exception as sch_err:
                                logger.error(f"Failed to reschedule monitor job {scheduler_id}: {sch_err}")
                    try:
                        syslog_col = utils.conn_db('syslog')
                        if hasattr(syslog_col, 'insert_one'):
                            syslog_col.insert_one({
                                "task_id": str(task_id),
                                "message": f"【⚠️ 自动恢复熔断】{err_msg}。",
                                "level": "ERROR",
                                "time": curr_d,
                                "timestamp": int(time.time()),
                            })
                    except Exception:
                        pass
                    return
                next_attempt = prev_attempts + 1
                utils.conn_db(item_col_name).update_one(
                    {"_id": item["_id"]},
                    {"$set": {
                        "recovery_attempts": next_attempt,
                        "last_recovery_reason": "broker_redelivered",
                    }},
                )
                item["recovery_attempts"] = next_attempt
                try:
                    syslog_col = utils.conn_db('syslog')
                    if hasattr(syslog_col, 'insert_one'):
                        syslog_col.insert_one({
                            "task_id": str(task_id),
                            "message": (
                                f"【🔄 自动恢复重跑】收到队列重投消息（中断阶段: {item.get('status')}），"
                                f"正在自动重新拉起执行（第 {next_attempt}/{max_attempts} 次）。"
                            ),
                            "level": "WARNING",
                            "time": curr_d,
                            "timestamp": int(time.time()),
                        })
                except Exception:
                    pass

            # 任务通过终态、世代与原生重投校验后，立即在清理与首阶段执行前原子脱离 waiting，
            # 规避前置清理或首阶段同步 I/O 阻塞时出现“槽位已占满但库中仍显示排队中”的盲区。
            if (
                item
                and not is_terminal
                and action != CeleryAction.DOMAIN_TASK_SYNC_TASK
                and item.get("status") == TaskStatus.WAITING
            ):
                curr_d = utils.curr_date()
                set_running = {
                    "status": TaskStatus.RUNNING,
                    "last_updated": time.time(),
                    "update_date": curr_d,
                }
                if item.get("start_time") in (None, "", "-"):
                    set_running["start_time"] = curr_d
                utils.conn_db(item_col_name).update_one(
                    {"_id": item["_id"], "status": TaskStatus.WAITING},
                    {"$set": set_running},
                )
                item["status"] = TaskStatus.RUNNING

            # 如果任务被系统中断后重试，清除上次产生的任务级残余数据（不影响资产组主表）
            # 终态任务严禁触发 clean_task_data，防止重复投递误清已完成/已停止任务结果
            if not is_terminal:
                is_recovery_rerun = bool(
                    is_native_redelivery or (item and int(item.get("recovery_attempts") or 0) > 0)
                )
                if action in [CeleryAction.DOMAIN_TASK, CeleryAction.IP_TASK, CeleryAction.RUN_RISK_CRUISING, CeleryAction.FOFA_TASK]:
                    utils.clean_task_data(task_id)
                elif is_recovery_rerun and action in (
                    CeleryAction.DOMAIN_EXEC_TASK,
                    CeleryAction.IP_EXEC_TASK,
                    CeleryAction.ONESHOT_DOMAIN_EXEC_TASK,
                    CeleryAction.ONESHOT_IP_EXEC_TASK,
                    CeleryAction.ASSET_SITE_UPDATE,
                    CeleryAction.ASSET_WIH_UPDATE,
                    CeleryAction.ADD_ASSET_SITE_TASK,
                ):
                    utils.clean_task_data(task_id)
                elif is_recovery_rerun and action in (
                    CeleryAction.GITHUB_TASK_TASK,
                    CeleryAction.GITHUB_TASK_MONITOR,
                ):
                    gh_res_col = utils.conn_db('github_result')
                    if gh_res_col and hasattr(gh_res_col, 'delete_many'):
                        gh_res_col.delete_many({"github_task_id": str(task_id)})
        except Exception as e:
            logger.error(f"Error checking or cleaning task {task_id}: {e}")

    try:
        fun = action_map.get(action)
        if fun:
            fun(data)
        else:
            logger.warning("not found {} action".format(action))
    except Exception as e:
        logger.exception(e)

    elapsed = time.time() - start_time
    logger.info("end {} elapsed: {}".format(action, elapsed))


@celery.task(queue=CeleryRoutingKey.GITHUB_TASK)
def arl_github(options):
    # 这里不检验 celery_action， 调用的时候区分
    run_task(options)




def domain_exec(options):
    """域名监测任务"""
    scope_id = options.get("scope_id")
    domain = options.get("domain")
    scheduler_id = options.get("scheduler_id")
    monitor_options = options.get("monitor_options")
    name = options.get("name")
    task_id = options.get("task_id")
    wrap_tasks.domain_executors(base_domain=domain, scheduler_id=scheduler_id,
                                scope_id=scope_id, options=monitor_options, name=name, task_id=task_id)


def oneshot_domain_exec(options):
    """一次性域名监测任务"""
    scope_id = options.get("scope_id")
    domain = options.get("domain")
    monitor_options = options.get("monitor_options")
    name = options.get("name")
    task_id = options.get("task_id")
    wrap_tasks.oneshot_domain_executors(base_domain=domain, scope_id=scope_id, options=monitor_options, name=name, task_id=task_id)


def domain_task_sync(options):
    """同步域名或 IP 任务的已有资产结果。"""
    from app.services.task_scope_sync import sync_task_to_scope
    sync_task_to_scope(options.get("task_id"), options.get("scope_id"))


def domain_task(options):
    """常规域名任务"""
    target = options["target"]
    task_options = options["options"]
    task_id = options["task_id"]
    item = utils.conn_db('task').find_one({"_id": ObjectId(task_id)})
    if not item:
        logger.info("domain_task not found {} {}".format(target, item))
        return
    wrap_tasks.domain_task(target, task_id, task_options)


def ip_task(options):
    """常规IP任务"""
    target = options["target"]
    task_options = options["options"]
    task_id = options["task_id"]
    wrap_tasks.ip_task(target, task_id, task_options)


def run_risk_cruising_task(options):
    task_id = options["task_id"]
    wrap_tasks.run_risk_cruising_task(task_id)


def fofa_task(options):
    task_id = options["task_id"]
    task_options = options["options"]
    target = " ".join(options["fofa_ip"])
    wrap_tasks.ip_task(target, task_id, task_options)


def ip_exec(options):
    """
    IP 监测任务
    """
    scope_id = options.get("scope_id")
    target = options.get("domain")
    scheduler_id = options.get("scheduler_id")
    monitor_options = options.get("monitor_options")
    name = options.get("name")
    task_id = options.get("task_id")
    wrap_tasks.ip_executor(target=target, scope_id=scope_id,
                           task_name=name, scheduler_id=scheduler_id,
                           options=monitor_options, task_id=task_id)

def oneshot_ip_exec(options):
    """
    一次性 IP 监测任务
    """
    scope_id = options.get("scope_id")
    target = options.get("domain") # Payload uses 'domain' for IP target as well
    monitor_options = options.get("monitor_options")
    name = options.get("name")
    task_id = options.get("task_id")
    wrap_tasks.oneshot_ip_executors(target=target, scope_id=scope_id,
                                    task_name=name, options=monitor_options, task_id=task_id)


def github_task_task(options):
    task_id = options["task_id"]
    keyword = options["keyword"]
    use_builtin_rules = options.get("use_builtin_rules", True)
    enable_size_sharding = bool(options.get("enable_size_sharding", False))
    wrap_tasks.github_task_task(
        task_id=task_id,
        keyword=keyword,
        use_builtin_rules=use_builtin_rules,
        enable_size_sharding=enable_size_sharding,
        query_mode=options.get("query_mode", "raw"),
        target_expr=options.get("target_expr", ""),
        intent_templates=options.get("intent_templates"),
        exclude_keywords=options.get("exclude_keywords"),
        scope_id=options.get("scope_id", ""),
        channels=options.get("channels"),
    )


def github_task_monitor(options):
    task_id = options["task_id"]
    keyword = options["keyword"]
    scheduler_id = options["github_scheduler_id"]
    use_builtin_rules = options.get("use_builtin_rules", True)
    enable_size_sharding = bool(options.get("enable_size_sharding", False))
    wrap_tasks.github_task_monitor(
        task_id=task_id,
        keyword=keyword,
        scheduler_id=scheduler_id,
        use_builtin_rules=use_builtin_rules,
        enable_size_sharding=enable_size_sharding,
        query_mode=options.get("query_mode", "raw"),
        target_expr=options.get("target_expr", ""),
        intent_templates=options.get("intent_templates"),
        exclude_keywords=options.get("exclude_keywords"),
        push_min_risk=options.get("push_min_risk", "all"),
        scope_id=options.get("scope_id", ""),
        channels=options.get("channels"),
    )


def asset_site_update(options):
    task_id = options["task_id"]
    task_options = options["options"]
    scope_id = task_options["scope_id"]
    scheduler_id = task_options["scheduler_id"]
    wrap_tasks.asset_site_update_task(task_id=task_id,
                                      scope_id=scope_id, scheduler_id=scheduler_id)


def asset_wih_update_task(options):
    task_id = options["task_id"]
    task_options = options["options"]
    scope_id = task_options["scope_id"]
    scheduler_id = task_options["scheduler_id"]
    wrap_tasks.asset_wih_update_task(task_id=task_id,
                                     scope_id=scope_id, scheduler_id=scheduler_id)


def asset_site_add_task(options):
    task_id = options["task_id"]
    wrap_tasks.run_add_asset_site_task(task_id)


def github_threat_cve_task(options):
    from app.tasks.github_threat_monitor import run_threat_task_worker
    run_threat_task_worker("cve")


def github_threat_tools_task(options):
    from app.tasks.github_threat_monitor import run_threat_task_worker
    run_threat_task_worker("tools")


def github_threat_hackers_task(options):
    from app.tasks.github_threat_monitor import run_threat_task_worker
    run_threat_task_worker("hackers")
