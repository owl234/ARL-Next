"""4 层 Worker 队列防假死与防全员排队回归测试。

覆盖范围：
1. 第 1 层：WorkerSupervisor 进程守护（崩溃退避重启、高频熔断、定向单队列重启冷却、SIGTERM 优雅收尾）、
   按队列精准探活（消除单队列死亡假绿）与跨容器恢复暂停锁/脏库锁定避让；
2. 第 2 层：sigterm_handler 安全容错、任务入口原子脱离 waiting、反向幽灵槽位两阶段驱逐（SIGTERM -> SIGKILL）；
3. 第 3 层：Broker 无限重连/心跳/断连取消配置、队列零消费者与持续停滞检测及定向重启触发、快照落库；
4. 第 4 层：/api/system_config/queue_health 快照叠加与实时探测、/api/system_config/performance 增量兼容。
"""

import fcntl
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import yaml
from bson import ObjectId

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = REPO_ROOT / "backend"
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

import app.config
app.config._config_cache["data"] = {}
app.config._config_cache["last_update"] = 9999999999

from app.modules import CeleryAction, TaskStatus
from app.utils import worker_health
import worker_supervisor


class _FakeCol:
    def __init__(self, docs=None):
        self.docs = {}
        self.inserted = []
        for d in docs or ():
            row = dict(d)
            if "_id" not in row:
                row["_id"] = ObjectId()
            self.docs[row["_id"]] = row

    def _match(self, doc, query):
        if not query:
            return True
        for k, cond in query.items():
            if k == "$or":
                if not any(self._match(doc, branch) for branch in cond):
                    return False
                continue
            val = doc.get(k)
            if isinstance(cond, dict):
                if "$in" in cond and val not in cond["$in"]:
                    return False
                if "$nin" in cond and val in cond["$nin"]:
                    return False
                if "$exists" in cond and (k in doc) != bool(cond["$exists"]):
                    return False
            elif val != cond:
                return False
        return True

    def find_one(self, query=None, projection=None):
        for doc in self.docs.values():
            if self._match(doc, query or {}):
                return dict(doc)
        return None

    def find(self, query=None, projection=None):
        return [dict(doc) for doc in self.docs.values() if self._match(doc, query or {})]

    def count_documents(self, query=None):
        return len(self.find(query))

    def update_one(self, query, update, upsert=False):
        for doc in self.docs.values():
            if self._match(doc, query):
                if "$set" in update:
                    doc.update(update["$set"])
                return SimpleNamespace(matched_count=1, modified_count=1)
        if upsert:
            new_doc = {"_id": (query or {}).get("_id", ObjectId())}
            if "$setOnInsert" in update:
                new_doc.update(update["$setOnInsert"])
            if "$set" in update:
                new_doc.update(update["$set"])
            self.docs[new_doc["_id"]] = new_doc
            return SimpleNamespace(matched_count=0, modified_count=1)
        return SimpleNamespace(matched_count=0, modified_count=0)

    def insert_one(self, doc):
        row = dict(doc)
        if "_id" not in row:
            row["_id"] = ObjectId()
        self.docs[row["_id"]] = row
        self.inserted.append(row)
        return SimpleNamespace(inserted_id=row["_id"])


class _FakeChannel:
    def __init__(self, queue_map):
        self.queue_map = dict(queue_map)

    def queue_declare(self, queue, passive=True):
        if queue not in self.queue_map:
            err = Exception(f"NOT_FOUND {queue}")
            err.reply_code = 404
            raise err
        ready, consuming = self.queue_map[queue]
        return (queue, ready, consuming)


def _make_fake_celery(queue_map, *, active_map=None, reserved_map=None, stats_map=None, ping_map=None):
    revokes = []

    class _ConnCtx:
        def __enter__(self):
            return SimpleNamespace(default_channel=_FakeChannel(queue_map))

        def __exit__(self, *args):
            return False

    class _Inspector:
        def active(self):
            return active_map if active_map is not None else {}

        def reserved(self):
            return reserved_map if reserved_map is not None else {}

        def stats(self):
            return stats_map

        def ping(self):
            return ping_map

    def _revoke(cid, **kwargs):
        revokes.append((cid, dict(kwargs)))

    control = SimpleNamespace(
        inspect=lambda timeout=5.0: _Inspector(),
        revoke=_revoke,
    )
    celery_app = SimpleNamespace(
        connection_for_write=lambda: _ConnCtx(),
        control=control,
    )
    return SimpleNamespace(celery=celery_app, _revokes=revokes)


class TestWorkerHealthAndSupervisor(unittest.TestCase):
    def test_compose_and_startup_scripts_use_supervisor_and_worker_health(self):
        compose = yaml.safe_load((REPO_ROOT / "docker-compose.prod.yml").read_text(encoding="utf-8"))
        worker_svc = compose["services"]["arl-worker"]
        self.assertIn("exec /code/backend/start_worker_prod.sh", worker_svc["command"])
        hc_cmd = " ".join(worker_svc["healthcheck"]["test"])
        self.assertIn("app.utils.worker_health", hc_cmd)
        # 持久化卷名与挂载路径不得改动
        self.assertIn("mongo_data_v7", compose["volumes"])
        self.assertIn("rabbitmq_data", compose["volumes"])
        self.assertIn("arl_backups", compose["volumes"])

        start_worker = (BACKEND_ROOT / "start_worker_prod.sh").read_text(encoding="utf-8")
        self.assertIn("exec python3 /code/backend/worker_supervisor.py", start_worker)

        start_prod = (REPO_ROOT / "start-prod.sh").read_text(encoding="utf-8")
        self.assertIn("app.utils.worker_health", start_prod)

    def test_evaluate_worker_health_detects_single_queue_offline_and_zero_consumers(self):
        expected = {
            "arltask_heavy": 1,
            "arltask_light": 1,
            "arlgithub": 1,
        }
        # 仅 arltask_light 和 arlgithub 在线，arltask_heavy 死亡 -> 必须报 unhealthy，杜绝假绿
        report = worker_health.evaluate_worker_health(
            expected,
            ping_map={"celery@arltask_light": {"ok": "pong"}, "celery@arlgithub": {"ok": "pong"}},
            queue_stats={
                "arltask_heavy": {"exists": True, "ready": 120, "consuming": 0},
                "arltask": {"exists": True, "ready": 0, "consuming": 0},
                "arltask_light": {"exists": True, "ready": 0, "consuming": 1},
                "arlgithub": {"exists": True, "ready": 0, "consuming": 1},
            },
            queue_probe_status="ok",
            waiting_counts={"arltask_heavy": 120, "arltask_light": 0, "arlgithub": 0},
        )
        self.assertFalse(report["healthy"])
        self.assertEqual(report["status"], "degraded")
        self.assertEqual(report["queues"]["arltask_heavy"]["status"], "worker_offline")
        self.assertTrue(any(a["queue"] == "arltask_heavy" and a["code"] == "worker_offline" for a in report["anomalies"]))

        # 全部节点在线，但 arltask_heavy 消费者被取消 (consuming == 0) 且非恢复暂停 -> unhealthy
        report2 = worker_health.evaluate_worker_health(
            expected,
            ping_map={
                "celery@arltask_heavy": {"ok": "pong"},
                "celery@arltask_light": {"ok": "pong"},
                "celery@arlgithub": {"ok": "pong"},
            },
            queue_stats={
                "arltask_heavy": {"exists": True, "ready": 50, "consuming": 0},
                "arltask": {"exists": True, "ready": 0, "consuming": 0},
                "arltask_light": {"exists": True, "ready": 0, "consuming": 1},
                "arlgithub": {"exists": True, "ready": 0, "consuming": 1},
            },
            queue_probe_status="ok",
        )
        self.assertFalse(report2["healthy"])
        self.assertEqual(report2["queues"]["arltask_heavy"]["status"], "zero_consumers")

    def test_evaluate_worker_health_respects_restore_pause_and_dirty_lock(self):
        expected = {"arltask_heavy": 1, "arltask_light": 1, "arlgithub": 0}
        ping_map = {"celery@arltask_heavy": {"ok": "pong"}, "celery@arltask_light": {"ok": "pong"}}
        qstats = {
            "arltask_heavy": {"exists": True, "ready": 0, "consuming": 0},
            "arltask": {"exists": True, "ready": 0, "consuming": 0},
            "arltask_light": {"exists": True, "ready": 0, "consuming": 0},
            "arlgithub": {"exists": True, "ready": 0, "consuming": 0},
        }
        # 恢复运行期：healthy=True 防止 autoheal 误杀，status=paused
        paused = worker_health.evaluate_worker_health(
            expected, ping_map=ping_map, queue_stats=qstats, queue_probe_status="ok",
            restore_active=True,
        )
        self.assertTrue(paused["healthy"])
        self.assertEqual(paused["status"], "paused")
        self.assertEqual(paused["queues"]["arltask_heavy"]["status"], "restore_paused")
        self.assertEqual(paused["queues"]["arlgithub"]["status"], "disabled")
        self.assertEqual(paused["anomalies"], [])

        # 清库失败锁定：healthy=True 避免 autoheal 盲目重启到脏库，但 status=degraded 且暴露异常
        dirty = worker_health.evaluate_worker_health(
            expected, ping_map=ping_map, queue_stats=qstats, queue_probe_status="ok",
            restore_active=False,
            dirty_marker={"paused_at": 1000.0, "reason": "mongorestore failed"},
        )
        self.assertTrue(dirty["healthy"])
        self.assertEqual(dirty["status"], "degraded")
        self.assertTrue(dirty["restore_dirty_paused"])
        self.assertEqual(dirty["queues"]["arltask_heavy"]["status"], "restore_dirty_paused")
        self.assertTrue(any(a["code"] == "restore_dirty_paused" for a in dirty["anomalies"]))

    def test_restore_lock_flock_and_dirty_marker_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            lock_path = worker_health.get_restore_lock_path(backup_dir=td)
            marker_path = worker_health.get_restore_dirty_marker_path(lock_path=lock_path)
            self.assertFalse(worker_health.is_restore_pause_active(lock_path=lock_path))

            fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                self.assertTrue(worker_health.is_restore_pause_active(lock_path=lock_path))
            finally:
                fcntl.flock(fd, fcntl.LOCK_UN)
                os.close(fd)
            self.assertFalse(worker_health.is_restore_pause_active(lock_path=lock_path))

            worker_health.write_restore_dirty_marker("restore failed", marker_path=marker_path, now=1234.5)
            marker = worker_health.read_restore_dirty_marker(marker_path=marker_path)
            self.assertEqual(marker["reason"], "restore failed")
            self.assertTrue(worker_health.clear_restore_dirty_marker(marker_path=marker_path))
            self.assertIsNone(worker_health.read_restore_dirty_marker(marker_path=marker_path))

    def test_supervisor_restarts_crashed_child_targeted_restart_and_graceful_shutdown(self):
        with tempfile.TemporaryDirectory() as td:
            # 1. 短命崩溃进程会被退避拉起，且收到 SIGTERM 能优雅退出
            spec_alive = worker_supervisor.ProcessSpec(
                name="arltask_heavy",
                command=[sys.executable, "-c", "import signal, time; signal.signal(signal.SIGTERM, lambda *a: exit(0)); time.sleep(30)"],
            )
            spec_light = worker_supervisor.ProcessSpec(
                name="arltask_light",
                command=[sys.executable, "-c", "import signal, time; signal.signal(signal.SIGTERM, lambda *a: exit(0)); time.sleep(30)"],
            )
            logs = []
            sup = worker_supervisor.WorkerSupervisor(
                [spec_alive, spec_light],
                control_dir=td,
                poll_interval=0.05,
                shutdown_grace_seconds=5.0,
                targeted_stop_grace_seconds=3.0,
                restart_cooldown_seconds=60.0,
                base_backoff_seconds=0.05,
                max_backoff_seconds=0.2,
                log_fn=logs.append,
            )
            for st in sup.states.values():
                sup._spawn(st)
            try:
                old_heavy_pid = sup.states["arltask_heavy"].proc.pid
                old_light_pid = sup.states["arltask_light"].proc.pid

                # 定向重启仅重启 arltask_heavy，不影响 arltask_light
                self.assertTrue(worker_health.request_worker_restart("arltask_heavy", "stalled", control_dir=td))
                sup.step()
                new_heavy_pid = sup.states["arltask_heavy"].proc.pid
                self.assertNotEqual(new_heavy_pid, old_heavy_pid)
                self.assertEqual(sup.states["arltask_light"].proc.pid, old_light_pid)

                # 冷却窗口内重复请求应被限频忽略
                self.assertTrue(worker_health.request_worker_restart("arltask_heavy", "stalled_again", control_dir=td))
                sup.step()
                self.assertEqual(sup.states["arltask_heavy"].proc.pid, new_heavy_pid)
                self.assertTrue(any("冷却窗口" in line for line in logs))
            finally:
                sup.request_shutdown(15)
                sup.shutdown_all()
            self.assertIsNone(sup.states["arltask_heavy"].proc)
            self.assertIsNone(sup.states["arltask_light"].proc)

    def test_supervisor_circuit_breaks_on_rapid_crash_loop(self):
        spec_crash = worker_supervisor.ProcessSpec(
            name="arltask_heavy",
            command=[sys.executable, "-c", "import sys; sys.exit(2)"],
            critical=True,
        )
        sup = worker_supervisor.WorkerSupervisor(
            [spec_crash],
            poll_interval=0.05,
            base_backoff_seconds=0.05,
            max_backoff_seconds=0.05,
            crash_window_seconds=60.0,
            max_crashes_in_window=2,
            log_fn=lambda _: None,
        )
        rc = sup.run()
        self.assertEqual(rc, 1)


class TestCeleryAndReverseZombieHardening(unittest.TestCase):
    def test_celery_broker_resilience_config_and_sigterm_handler_safe_delivery_info(self):
        from app import celerytask

        self.assertIsNone(celerytask.celery.conf.broker_connection_max_retries)
        self.assertEqual(celerytask.celery.conf.broker_heartbeat, 30)
        self.assertTrue(celerytask.celery.conf.worker_cancel_long_running_tasks_on_connection_loss)

        # delivery_info 缺失或缺少 routing_key 时不得抛 KeyError，仍须调用 exit_gracefully
        fake_curr = SimpleNamespace(request=SimpleNamespace(id="cid-sig", delivery_info={}))
        with patch.object(celerytask, "current_task", fake_curr), \
             patch.object(celerytask.utils, "exit_gracefully") as mock_exit:
            celerytask.sigterm_handler(15, None)
        mock_exit.assert_called_once()

    def test_run_task_marks_waiting_as_running_before_clean_and_execution(self):
        from app import celerytask

        oid = ObjectId()
        task_col = _FakeCol([{"_id": oid, "status": TaskStatus.WAITING, "celery_id": "cid-1", "start_time": "-"}])
        observed = []

        def fake_clean(tid):
            observed.append(("clean", task_col.docs[oid]["status"]))

        def fake_domain_task(data):
            observed.append(("exec", task_col.docs[oid]["status"]))

        fake_curr = SimpleNamespace(request=SimpleNamespace(id="cid-1", delivery_info={}))
        with patch.object(celerytask.utils, "conn_db", side_effect=lambda n: task_col if n == "task" else _FakeCol()), \
             patch.object(celerytask.utils, "clean_task_data", side_effect=fake_clean), \
             patch.object(celerytask, "current_task", fake_curr), \
             patch.object(celerytask, "domain_task", side_effect=fake_domain_task):
            celerytask.run_task({
                "celery_action": CeleryAction.DOMAIN_TASK,
                "data": {"task_id": str(oid), "target": "example.com", "name": "t", "options": {}},
            })

        self.assertEqual(observed, [("clean", TaskStatus.RUNNING), ("exec", TaskStatus.RUNNING)])
        self.assertNotEqual(task_col.docs[oid]["start_time"], "-")

    def test_reverse_zombie_two_stage_eviction_and_exemptions(self):
        from app import scheduler

        stopped_oid = ObjectId()
        deleted_oid = ObjectId()
        just_done_oid = ObjectId()
        sync_done_oid = ObjectId()
        now = 2000.0
        end_old = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now - 120))
        end_recent = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now - 10))

        task_col = _FakeCol([
            {"_id": stopped_oid, "status": TaskStatus.STOP, "celery_id": "cid-stop", "end_time": end_old},
            {"_id": just_done_oid, "status": TaskStatus.DONE, "celery_id": "cid-just-done", "end_time": end_recent},
            {"_id": sync_done_oid, "status": TaskStatus.DONE, "celery_id": "cid-old", "end_time": end_old},
        ])
        syslog_col = _FakeCol()
        lease_col = _FakeCol()
        fake_mod = _make_fake_celery({})
        tracker = {}

        active_tasks = [
            # 已停止超宽限：应首轮发 SIGTERM，次轮发 SIGKILL
            {"celery_id": "cid-stop", "worker_node": "celery@arltask_heavy", "task_name": "app.celerytask.arl_task",
             "business_task_id": str(stopped_oid), "celery_action": CeleryAction.DOMAIN_TASK},
            # 已删除工单：首轮记 first_seen 暂缓，超 60s 发 SIGTERM，再过 30s 发 SIGKILL
            {"celery_id": "cid-deleted", "worker_node": "celery@arltask_heavy", "task_name": "app.celerytask.arl_task",
             "business_task_id": str(deleted_oid), "celery_action": CeleryAction.DOMAIN_TASK},
            # 刚完成 10s：在 60s 宽限内不得误杀
            {"celery_id": "cid-just-done", "worker_node": "celery@arltask_heavy", "task_name": "app.celerytask.arl_task",
             "business_task_id": str(just_done_oid), "celery_action": CeleryAction.DOMAIN_TASK},
            # DOMAIN_TASK_SYNC_TASK 合法在 DONE 后运行：豁免
            {"celery_id": "cid-sync", "worker_node": "celery@arltask_light", "task_name": "app.celerytask.arl_task",
             "business_task_id": str(sync_done_oid), "celery_action": CeleryAction.DOMAIN_TASK_SYNC_TASK},
            # 无 task_id 的系统级威胁情报任务：豁免
            {"celery_id": "cid-threat", "worker_node": "celery@arlgithub", "task_name": "app.celerytask.arl_github",
             "business_task_id": "", "celery_action": CeleryAction.GITHUB_THREAT_CVE},
        ]

        def fake_conn(name):
            return {"task": task_col, "syslog": syslog_col, "packet_phase_lease": lease_col}.get(name, _FakeCol())

        with patch.object(scheduler, "conn", side_effect=fake_conn), \
             patch.object(scheduler.utils, "clean_task_tmp_files") as mock_clean:
            # Tick 1 (now=2000): cid-stop 立即 SIGTERM；cid-deleted 与 cid-just-done 暂缓
            s1 = scheduler.evict_reverse_zombie_slots(active_tasks, fake_mod.celery, grace_seconds=60.0, sigkill_delay_seconds=30.0, now=now, tracker=tracker)
            self.assertEqual(s1["sigterm_sent"], 1)
            self.assertEqual(s1["sigkill_sent"], 0)
            self.assertEqual(fake_mod._revokes[-1][0], "cid-stop")
            self.assertEqual(fake_mod._revokes[-1][1]["signal"], "SIGTERM")

            # Tick 2 (now=2040): cid-stop 持续占槽 >= 30s -> 升级 SIGKILL
            s2 = scheduler.evict_reverse_zombie_slots(active_tasks, fake_mod.celery, grace_seconds=60.0, sigkill_delay_seconds=30.0, now=now + 40, tracker=tracker)
            self.assertEqual(s2["sigkill_sent"], 1)
            self.assertEqual(fake_mod._revokes[-1][0], "cid-stop")
            self.assertEqual(fake_mod._revokes[-1][1]["signal"], "SIGKILL")
            mock_clean.assert_called_with(str(stopped_oid))
            self.assertEqual(len(syslog_col.inserted), 1)

            # Tick 3 (now=2065): cid-deleted 超过 60s 宽限 -> 发 SIGTERM；cid-sync / cid-threat 始终未触碰
            s3 = scheduler.evict_reverse_zombie_slots(active_tasks, fake_mod.celery, grace_seconds=60.0, sigkill_delay_seconds=30.0, now=now + 65, tracker=tracker)
            revoked_ids = [cid for cid, _ in fake_mod._revokes]
            self.assertIn("cid-deleted", revoked_ids)
            self.assertNotIn("cid-sync", revoked_ids)
            self.assertNotIn("cid-threat", revoked_ids)
            self.assertGreaterEqual(s3["sigterm_sent"], 1)

    def test_monitor_worker_queue_health_detects_stall_and_requests_targeted_restart(self):
        from app import scheduler

        w_id = ObjectId()
        task_col = _FakeCol([
            {"_id": w_id, "status": TaskStatus.WAITING, "type": "domain", "task_tag": "task"},
        ])
        sys_col = _FakeCol()
        fake_mod = _make_fake_celery(
            {
                "arltask_heavy": (10, 1),
                "arltask": (0, 1),
                "arltask_light": (0, 1),
                "arlgithub": (0, 1),
            },
            active_map={"celery@arltask_heavy": [], "celery@arltask_light": [], "celery@arlgithub": []},
            reserved_map={"celery@arltask_heavy": [], "celery@arltask_light": [], "celery@arlgithub": []},
            stats_map={
                "celery@arltask_heavy": {"pool": {"processes": [101]}},
                "celery@arltask_light": {"pool": {"processes": [102]}},
                "celery@arlgithub": {"pool": {"processes": [103]}},
            },
        )
        stall_tracker = {}
        reverse_tracker = {}

        def fake_conn(name):
            return {"task": task_col, "system_config": sys_col}.get(name, _FakeCol())

        with tempfile.TemporaryDirectory() as td, \
             patch.object(scheduler, "conn", side_effect=fake_conn), \
             patch.dict(sys.modules, {"app.celerytask": fake_mod}):
            lock_path = os.path.join(td, ".restore_pause.lock")
            marker_path = os.path.join(td, ".restore_dirty_pause.json")
            ctrl_dir = os.path.join(td, "ctrl")
            perf_cfg = {"celery_heavy_concurrency": 1, "celery_light_concurrency": 1, "github_concurrency": 1}

            # 第 1、2 轮未达阈值 3：不触发重启
            for step_idx in range(2):
                rep = scheduler.monitor_worker_queue_health(
                    now=1000.0 + step_idx * 120,
                    stall_threshold=3,
                    control_dir=ctrl_dir,
                    lock_path=lock_path,
                    marker_path=marker_path,
                    stall_tracker=stall_tracker,
                    reverse_tracker=reverse_tracker,
                    perf_cfg=perf_cfg,
                )
                self.assertEqual(rep["restart_requested"], [])
                self.assertEqual(rep["queues"]["arltask_heavy"]["stall_streak"], step_idx + 1)

            # 第 3 轮持续停滞：标记 stalled、落库异常快照并触发 arltask_heavy 定向重启
            rep3 = scheduler.monitor_worker_queue_health(
                now=1240.0,
                stall_threshold=3,
                control_dir=ctrl_dir,
                lock_path=lock_path,
                marker_path=marker_path,
                stall_tracker=stall_tracker,
                reverse_tracker=reverse_tracker,
                perf_cfg=perf_cfg,
            )
            self.assertEqual(rep3["status"], "degraded")
            self.assertEqual(rep3["queues"]["arltask_heavy"]["status"], "stalled")
            self.assertEqual(rep3["restart_requested"], ["arltask_heavy"])

            # 验证快照已写入 system_config._id="queue_health" 且控制目录有重启请求
            saved = sys_col.find_one({"_id": "queue_health"})
            self.assertIsNotNone(saved)
            self.assertEqual(saved["status"], "degraded")
            pending = worker_health.consume_worker_restart_requests(control_dir=ctrl_dir)
            self.assertEqual([q for q, _ in pending], ["arltask_heavy"])


class TestQueueHealthApi(unittest.TestCase):
    def test_queue_health_route_reads_fresh_snapshot_and_overlays_dirty_marker(self):
        from flask import Flask
        from app.routes import system_config as sc_mod

        app = Flask(__name__)
        now = time.time()
        fresh_snapshot = {
            "updated_at": now - 10,
            "status": "healthy",
            "healthy": True,
            "restore_paused": False,
            "restore_dirty_paused": False,
            "restore_dirty_reason": "",
            "broker_status": "ok",
            "queues": {"arltask_heavy": {"enabled": True, "status": "healthy", "consuming": 1, "ready": 0}},
            "anomalies": [],
        }

        with app.test_request_context("/api/system_config/queue_health"), \
             patch.object(worker_health, "load_persisted_queue_health", return_value=dict(fresh_snapshot)), \
             patch.object(worker_health, "is_restore_pause_active", return_value=False), \
             patch.object(worker_health, "read_restore_dirty_marker", return_value={"paused_at": now, "reason": "disk full"}), \
             patch.object(worker_health, "probe_live_worker_health") as mock_live:
            res = sc_mod.QueueHealth.get.__wrapped__(sc_mod.QueueHealth())
        mock_live.assert_not_called()
        self.assertEqual(res["code"], 200)
        self.assertTrue(res["data"]["restore_dirty_paused"])
        self.assertEqual(res["data"]["status"], "degraded")
        self.assertTrue(any(a["code"] == "restore_dirty_paused" for a in res["data"]["anomalies"]))


if __name__ == "__main__":
    unittest.main()
