"""排队任务对账与过期投递校验的离线测试。

背景：docker-compose.prod.yml 中 rabbitmq 未固定主机名时，容器重建会换成新的空节点，
此前排队的消息丢失，task / github_task 中对应记录永久停在 waiting。
这里用 mongomock 和伪造的 broker / inspect 结果验证调度器的对账判定与收敛行为，
以及 Worker 执行前对 celery_id 的校验。
"""
import datetime
import os
import sys
import time
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import amqp.exceptions
import mongomock
import yaml
from bson import ObjectId

BACKEND_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if BACKEND_ROOT not in sys.path:
    sys.path.insert(0, BACKEND_ROOT)

# 跳过导入阶段的系统配置读库
import app.config  # noqa: E402

app.config._config_cache["data"] = {}
app.config._config_cache["last_update"] = 9999999999

from app import celerytask, scheduler  # noqa: E402
from app.modules import CeleryAction, SchedulerStatus, TaskStatus, TaskTag  # noqa: E402

REPO_ROOT = os.path.abspath(os.path.join(BACKEND_ROOT, ".."))
ASSET_QUEUES = ("arltask", "arltask_heavy", "arltask_light")


def _oid_at(ts):
    return ObjectId.from_datetime(datetime.datetime.fromtimestamp(ts, tz=datetime.timezone.utc))


class FakeChannel:
    def __init__(self, broker):
        self.broker = broker

    def queue_declare(self, queue, passive=False):
        assert passive, "对账只能被动声明队列，不得创建队列"
        self.broker.declared.append(queue)
        if queue in self.broker.missing:
            raise amqp.exceptions.NotFound(f"no queue '{queue}'", None, 404)
        ready, consumers = self.broker.depths.get(queue, (0, 0))
        return SimpleNamespace(), ready, consumers

    def close(self):
        pass


class FakeBrokerConnection:
    def __init__(self, broker):
        self.broker = broker

    def __enter__(self):
        if self.broker.fail:
            raise ConnectionError("broker down")
        return self

    def __exit__(self, *exc):
        return False

    def channel(self):
        return FakeChannel(self.broker)


class FakeInspector:
    def __init__(self, broker):
        self.broker = broker

    def active(self):
        return self.broker.inspect.get("active")

    def reserved(self):
        return self.broker.inspect.get("reserved")

    def scheduled(self):
        return self.broker.inspect.get("scheduled")

    def active_queues(self):
        return self.broker.inspect.get("active_queues")


class FakeCelery:
    """模拟 celery_app.connection_or_acquire() 与 celery_app.control.inspect()。"""

    def __init__(self):
        self.depths = {}
        self.missing = set()
        self.fail = False
        self.declared = []
        self.inspect = {}
        self.inspect_calls = 0
        self.control = SimpleNamespace(inspect=self._make_inspector)

    def _make_inspector(self, timeout=None):
        self.inspect_calls += 1
        return FakeInspector(self)

    def connection_or_acquire(self):
        return FakeBrokerConnection(self)

    def set_workers(self, active=None, reserved=None, scheduled=None, queues=None):
        """queues: {worker 名: [队列名, ...]}；未传 active 等时视为对应 Worker 空闲。"""
        queues = queues or {}
        self.inspect = {
            "active": active if active is not None else {w: [] for w in queues},
            "reserved": reserved if reserved is not None else {w: [] for w in queues},
            "scheduled": scheduled if scheduled is not None else {w: [] for w in queues},
            "active_queues": {w: [{"name": q} for q in qs] for w, qs in queues.items()},
        }

    def set_no_workers(self):
        self.inspect = {"active": None, "reserved": None, "scheduled": None, "active_queues": None}


HEAVY = "arltask_heavy@node1"
LIGHT = "arltask_light@node1"
GITHUB = "arlgithub@node1"
DEFAULT_QUEUES = {
    HEAVY: ["arltask", "arltask_heavy"],
    LIGHT: ["arltask_light"],
    GITHUB: ["arlgithub"],
}


class OrphanWaitingReconcileTests(unittest.TestCase):
    def setUp(self):
        self.db = mongomock.MongoClient().arl
        self.conn_patch = patch.object(scheduler, "conn", side_effect=lambda name, *a, **k: self.db[name])
        self.conn_patch.start()
        self.addCleanup(self.conn_patch.stop)
        scheduler._orphan_waiting_suspects.clear()
        self.addCleanup(scheduler._orphan_waiting_suspects.clear)

        self.now = time.time()
        self.celery = FakeCelery()
        # 默认：队列全空，3 组 Worker 都在线且空闲，消费者数与响应数一致
        self.celery.depths = {
            "arltask": (0, 1), "arltask_heavy": (0, 1), "arltask_light": (0, 1), "arlgithub": (0, 1),
        }
        self.celery.set_workers(queues=DEFAULT_QUEUES)

    def _insert_waiting(self, col="task", age=1200, **fields):
        doc = {
            "_id": _oid_at(self.now - age),
            "name": "demo",
            "status": TaskStatus.WAITING,
            "start_time": "-",
            "end_time": "-",
            "celery_id": "celery-" + str(age),
        }
        doc.update(fields)
        self.db[col].insert_one(doc)
        return doc["_id"]

    def _reconcile(self, offset=0):
        return scheduler.reconcile_orphan_waiting_tasks(now=self.now + offset, celery_app=self.celery)

    def _status(self, oid, col="task"):
        return self.db[col].find_one({"_id": oid})["status"]

    def test_lost_message_converged_after_two_rounds(self):
        oid = self._insert_waiting()

        self.assertEqual(self._reconcile(0), 0)
        self.assertEqual(self._status(oid), TaskStatus.WAITING, "首轮只记录疑似孤儿")

        self.assertEqual(self._reconcile(scheduler.ORPHAN_WAITING_CONFIRM_SECONDS - 1), 0)
        self.assertEqual(self._status(oid), TaskStatus.WAITING, "确认间隔不足时不收敛")

        self.assertEqual(self._reconcile(scheduler.ORPHAN_WAITING_CONFIRM_SECONDS + 1), 1)
        doc = self.db.task.find_one({"_id": oid})
        self.assertEqual(doc["status"], TaskStatus.ERROR)
        self.assertEqual(doc["end_reason"], scheduler.ORPHAN_WAITING_END_REASON)
        self.assertIn("RabbitMQ", doc["error_msg"])
        self.assertNotEqual(doc["end_time"], "-")
        log = self.db.syslog.find_one({"task_id": str(oid)})
        self.assertIsNotNone(log)
        self.assertEqual(log["level"], "ERROR")
        self.assertEqual(scheduler._orphan_waiting_suspects, {})

    def test_github_task_orphan_is_converged(self):
        oid = self._insert_waiting(col="github_task", keyword="demo")
        self._reconcile(0)
        self.assertEqual(self._reconcile(400), 1)
        self.assertEqual(self._status(oid, "github_task"), TaskStatus.ERROR)

    def test_recent_waiting_task_is_not_candidate(self):
        oid = self._insert_waiting(age=scheduler.ORPHAN_WAITING_GRACE_SECONDS - 60)
        self._reconcile(0)
        self._reconcile(400)
        # 两轮之后创建时间超过 10 分钟，但还没满足两轮确认
        self.assertEqual(self._status(oid), TaskStatus.WAITING)

    def test_no_candidates_skips_broker(self):
        self._insert_waiting(age=60)
        self.db.task.insert_one({"_id": _oid_at(self.now - 5000), "status": "port_scan", "celery_id": "x"})
        self.assertEqual(self._reconcile(0), 0)
        self.assertEqual(self.celery.declared, [])
        self.assertEqual(self.celery.inspect_calls, 0)

    def test_recent_heartbeat_keeps_task_out_of_candidates(self):
        oid = self._insert_waiting(last_updated=self.now - 30, worker_node=HEAVY)
        self._reconcile(0)
        self._reconcile(400)
        self.assertEqual(self._status(oid), TaskStatus.WAITING)

    def test_task_held_by_worker_is_kept(self):
        by_celery_id = self._insert_waiting(age=1200, celery_id="held-1")
        by_task_id = self._insert_waiting(age=1300, celery_id="")
        by_text = self._insert_waiting(age=1400, celery_id="")
        scheduled_one = self._insert_waiting(age=1500, celery_id="eta-1")
        self.celery.set_workers(
            queues=DEFAULT_QUEUES,
            active={HEAVY: [{"id": "held-1", "kwargs": {"options": {"data": {"task_id": "other"}}}}],
                    LIGHT: [], GITHUB: []},
            reserved={HEAVY: [{"id": "r-1", "kwargs": {"options": {"data": {"task_id": str(by_task_id)}}}}],
                      LIGHT: [{"id": "r-2", "kwargs": "{'options': {'data': {'task_id': '%s'}}}" % by_text}],
                      GITHUB: []},
            scheduled={HEAVY: [{"eta": None, "priority": 0, "request": {"id": "eta-1", "kwargs": {}}}],
                       LIGHT: [], GITHUB: []},
        )
        self._reconcile(0)
        self._reconcile(400)
        for oid in (by_celery_id, by_task_id, by_text, scheduled_one):
            self.assertEqual(self._status(oid), TaskStatus.WAITING)

    def test_queue_backlog_skips_collection(self):
        oid = self._insert_waiting()
        github_oid = self._insert_waiting(col="github_task")
        self.celery.depths["arltask_heavy"] = (3, 1)
        self._reconcile(0)
        self._reconcile(400)
        self.assertEqual(self._status(oid), TaskStatus.WAITING, "资产队列仍有待投递消息时无法区分，跳过")
        self.assertEqual(self._status(github_oid, "github_task"), TaskStatus.ERROR, "其他集合不受影响")

    def test_unresponsive_consumer_skips_collection(self):
        oid = self._insert_waiting()
        # 队列上有 2 个消费者，但只有 1 个 Worker 响应巡检，可能有消息被未响应的 Worker 持有
        self.celery.depths["arltask_heavy"] = (0, 2)
        self._reconcile(0)
        self._reconcile(400)
        self.assertEqual(self._status(oid), TaskStatus.WAITING)

    def test_no_worker_response_but_consumers_present_skips(self):
        oid = self._insert_waiting()
        self.celery.set_no_workers()
        self._reconcile(0)
        self._reconcile(400)
        self.assertEqual(self._status(oid), TaskStatus.WAITING)

    def test_no_worker_and_no_consumer_converges(self):
        oid = self._insert_waiting()
        self.celery.set_no_workers()
        self.celery.depths = {q: (0, 0) for q in ("arltask", "arltask_heavy", "arltask_light", "arlgithub")}
        self._reconcile(0)
        self.assertEqual(self._reconcile(400), 1)
        self.assertEqual(self._status(oid), TaskStatus.ERROR)

    def test_missing_queue_is_treated_as_empty(self):
        oid = self._insert_waiting(col="github_task")
        self.celery.missing = {"arlgithub"}
        self.celery.set_workers(queues={HEAVY: DEFAULT_QUEUES[HEAVY], LIGHT: DEFAULT_QUEUES[LIGHT]})
        self._reconcile(0)
        self.assertEqual(self._reconcile(400), 1)
        self.assertEqual(self._status(oid, "github_task"), TaskStatus.ERROR)

    def test_broker_failure_requires_fresh_confirmation(self):
        oid = self._insert_waiting()
        self._reconcile(0)
        self.celery.fail = True
        self.assertEqual(self._reconcile(400), 0)
        self.assertEqual(scheduler._orphan_waiting_suspects, {}, "无法判定的一轮会清空疑似记录")
        self.celery.fail = False
        self.assertEqual(self._reconcile(800), 0, "恢复后重新开始两轮确认")
        self.assertEqual(self._status(oid), TaskStatus.WAITING)
        self.assertEqual(self._reconcile(1200), 1)

    def test_task_picked_up_between_rounds_is_kept(self):
        oid = self._insert_waiting(celery_id="c-1")
        self._reconcile(0)
        # 两轮之间 Worker 领取了任务，第二轮巡检时它在执行中
        self.celery.set_workers(
            queues=DEFAULT_QUEUES,
            active={HEAVY: [{"id": "c-1", "kwargs": {}}], LIGHT: [], GITHUB: []},
        )
        self._reconcile(400)
        self.assertEqual(self._status(oid), TaskStatus.WAITING)
        self.assertEqual(scheduler._orphan_waiting_suspects, {})

    def test_converge_skips_when_record_changed(self):
        oid = self._insert_waiting(celery_id="c-1")
        stale = self.db.task.find_one({"_id": oid})
        self.db.task.update_one({"_id": oid}, {"$set": {"worker_boot_id": "boot-2", "worker_node": HEAVY}})
        self.assertFalse(scheduler._converge_orphan_waiting_task("task", stale))
        self.assertEqual(self._status(oid), TaskStatus.WAITING)

        self.db.task.update_one({"_id": oid}, {"$unset": {"worker_boot_id": ""}, "$set": {"celery_id": "c-2"}})
        self.assertFalse(scheduler._converge_orphan_waiting_task("task", stale), "重新派发后不再收敛")
        self.assertEqual(self._status(oid), TaskStatus.WAITING)

    def test_monitor_orphan_reschedules_running_scheduler(self):
        running_sid = ObjectId()
        stopped_sid = ObjectId()
        self.db.scheduler.insert_many([
            {"_id": running_sid, "status": SchedulerStatus.RUNNING, "next_run_time": int(self.now) + 86400},
            {"_id": stopped_sid, "status": SchedulerStatus.STOP, "next_run_time": 2 ** 62},
        ])
        monitor = self._insert_waiting(task_tag=TaskTag.MONITOR, options={"scheduler_id": str(running_sid)})
        stopped_monitor = self._insert_waiting(age=1300, task_tag=TaskTag.MONITOR,
                                               options={"scheduler_id": str(stopped_sid)})
        self._reconcile(0)
        self.assertEqual(self._reconcile(400), 2)
        self.assertEqual(self._status(monitor), TaskStatus.ERROR)
        self.assertEqual(self._status(stopped_monitor), TaskStatus.ERROR)
        next_run = self.db.scheduler.find_one({"_id": running_sid})["next_run_time"]
        self.assertLessEqual(next_run, int(time.time()) + 61)
        self.assertEqual(self.db.scheduler.find_one({"_id": stopped_sid})["next_run_time"], 2 ** 62)

    def test_converged_orphan_no_longer_blocks_monitor_dispatch(self):
        """孤儿收敛后，asset_monitor_scheduler 的防重叠检查不再把它当作进行中。"""
        scope_id = ObjectId()
        sid = ObjectId()
        self.db.asset_scope.insert_one({"_id": scope_id, "scope_array": ["example.com"]})
        self.db.scheduler.insert_one({
            "_id": sid, "status": SchedulerStatus.RUNNING, "scope_id": str(scope_id),
            "domain": "example.com", "scope_type": "domain", "interval": 3600,
            "next_run_time": 0, "monitor_options": {}, "name": "m",
        })
        self._insert_waiting(task_tag=TaskTag.MONITOR, options={"scheduler_id": str(sid)})

        with patch.object(scheduler.celerytask.arl_task, "apply_async") as apply_async:
            apply_async.return_value = "new-celery-id"
            scheduler.asset_monitor_scheduler()
            apply_async.assert_not_called()

            self._reconcile(0)
            self.assertEqual(self._reconcile(400), 1)
            self.db.scheduler.update_one({"_id": sid}, {"$set": {"next_run_time": 0}})
            scheduler.asset_monitor_scheduler()
            apply_async.assert_called_once()

    def test_reconcile_survives_unexpected_inspect_error(self):
        oid = self._insert_waiting()

        def boom(timeout=None):
            raise RuntimeError("inspect exploded")

        self.celery.control = SimpleNamespace(inspect=boom)
        self.assertEqual(self._reconcile(0), 0)
        self.assertEqual(self._reconcile(400), 0)
        self.assertEqual(self._status(oid), TaskStatus.WAITING)


class SupersededDeliveryTests(unittest.TestCase):
    def test_truth_table(self):
        f = celerytask.is_superseded_delivery
        self.assertTrue(f({"celery_id": "new"}, CeleryAction.DOMAIN_TASK, "old"))
        self.assertFalse(f({"celery_id": "same"}, CeleryAction.DOMAIN_TASK, "same"), "重启后的重投是同一条消息")
        self.assertFalse(f({"celery_id": ""}, CeleryAction.DOMAIN_TASK, "old"), "派发方尚未回写 celery_id")
        self.assertFalse(f({}, CeleryAction.IP_TASK, "old"))
        self.assertFalse(f({"celery_id": "celery_id_placeholder"}, CeleryAction.DOMAIN_EXEC_TASK, "old"))
        self.assertFalse(f({"celery_id": "fake_celery_id"}, CeleryAction.GITHUB_TASK_TASK, "old"))
        self.assertFalse(f({"celery_id": "new"}, CeleryAction.DOMAIN_TASK, ""), "不在 Celery 中执行时不校验")
        for action in celerytask.ALLOW_AFTER_DONE_ACTIONS:
            self.assertFalse(f({"celery_id": "scan"}, action, "sync"), action)


class RunTaskCeleryIdGuardTests(unittest.TestCase):
    def setUp(self):
        self.db = mongomock.MongoClient().arl
        patchers = [
            patch.object(celerytask.utils, "conn_db", side_effect=lambda name, *a, **k: self.db[name]),
            patch.object(celerytask.utils, "clean_task_data"),
            patch.object(celerytask, "domain_task"),
            patch.object(celerytask, "domain_task_sync"),
        ]
        self.mocks = [p.start() for p in patchers]
        for p in patchers:
            self.addCleanup(p.stop)
        self.clean_task_data = self.mocks[1]
        self.domain_task = self.mocks[2]
        self.domain_task_sync = self.mocks[3]

    def _run(self, task_id, action, current_id):
        fake_task = SimpleNamespace(request=SimpleNamespace(id=current_id))
        options = {"celery_action": action, "data": {"task_id": str(task_id), "target": "example.com", "options": {}}}
        with patch.object(celerytask, "current_task", fake_task):
            celerytask._run_task_with_managed_signal(options)

    def _insert(self, **fields):
        doc = {"_id": ObjectId(), "status": TaskStatus.WAITING}
        doc.update(fields)
        self.db.task.insert_one(doc)
        return doc["_id"]

    def test_superseded_delivery_is_skipped_before_cleaning(self):
        oid = self._insert(celery_id="new-id")
        self._run(oid, CeleryAction.DOMAIN_TASK, "old-id")
        self.domain_task.assert_not_called()
        self.clean_task_data.assert_not_called()

    def test_matching_delivery_runs(self):
        oid = self._insert(celery_id="same-id")
        self._run(oid, CeleryAction.DOMAIN_TASK, "same-id")
        self.clean_task_data.assert_called_once_with(str(oid))
        self.domain_task.assert_called_once()

    def test_delivery_before_celery_id_written_runs(self):
        oid = self._insert(celery_id="")
        self._run(oid, CeleryAction.DOMAIN_TASK, "first-id")
        self.domain_task.assert_called_once()

    def test_sync_after_done_still_runs(self):
        oid = self._insert(status=TaskStatus.DONE, celery_id="scan-id")
        self._run(oid, CeleryAction.DOMAIN_TASK_SYNC_TASK, "sync-id")
        self.domain_task_sync.assert_called_once()


class ComposeRabbitmqHostnameTests(unittest.TestCase):
    def test_rabbitmq_hostname_is_fixed(self):
        with open(os.path.join(REPO_ROOT, "docker-compose.prod.yml"), encoding="utf-8") as f:
            compose = yaml.safe_load(f)
        rabbit = compose["services"]["rabbitmq"]
        self.assertEqual(rabbit.get("hostname"), "arl-rabbitmq")
        env = rabbit.get("environment") or []
        self.assertFalse(any(str(e).startswith("RABBITMQ_NODENAME=") for e in env),
                         "节点名由固定主机名决定，不应再单独覆盖")


if __name__ == "__main__":
    unittest.main()
