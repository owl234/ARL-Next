"""任务队列持久化、重启自动拉起与孤儿排队工单对账全链路回归测试。"""

import os
import re
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import yaml
from bson import ObjectId

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = REPO_ROOT / "backend"
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

COMPOSE_PROD = REPO_ROOT / "docker-compose.prod.yml"
RELEASE_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "release-images.yml"
START_PROD = REPO_ROOT / "start-prod.sh"


class FakeCollection:
    """支持条件原子更新、delete_many 与 insert_one 的内存 Mongo 集合桩。"""

    def __init__(self, docs=None):
        self.docs = {}
        self.inserted = []
        self.deleted_queries = []
        for doc in docs or ():
            d = dict(doc)
            self.docs[d["_id"]] = d

    def _matches(self, doc, query):
        if not query:
            return True
        for key, cond in query.items():
            if key == "$or":
                if not any(self._matches(doc, branch) for branch in cond):
                    return False
                continue
            val = doc.get(key)
            if isinstance(cond, dict):
                if "$exists" in cond and (key in doc) != bool(cond["$exists"]):
                    return False
                if "$nin" in cond and val in cond["$nin"]:
                    return False
                if "$in" in cond and val not in cond["$in"]:
                    return False
                if "$lt" in cond and (not isinstance(val, (int, float)) or not (val < cond["$lt"])):
                    return False
            else:
                if val != cond:
                    return False
        return True

    def find_one(self, query=None):
        for doc in self.docs.values():
            if self._matches(doc, query or {}):
                return dict(doc)
        return None

    def find(self, query=None):
        return [dict(doc) for doc in self.docs.values() if self._matches(doc, query or {})]

    def update_one(self, query, update, upsert=False):
        for doc in self.docs.values():
            if self._matches(doc, query):
                if "$set" in update:
                    doc.update(update["$set"])
                return SimpleNamespace(matched_count=1, modified_count=1)
        if upsert:
            new_doc = {"_id": query.get("_id", ObjectId())}
            if "$setOnInsert" in update:
                new_doc.update(update["$setOnInsert"])
            if "$set" in update:
                new_doc.update(update["$set"])
            self.docs[new_doc["_id"]] = new_doc
            return SimpleNamespace(matched_count=0, modified_count=1)
        return SimpleNamespace(matched_count=0, modified_count=0)

    def update_many(self, query, update):
        modified = 0
        for doc in self.docs.values():
            if self._matches(doc, query):
                if "$set" in update:
                    doc.update(update["$set"])
                modified += 1
        return SimpleNamespace(matched_count=modified, modified_count=modified)

    def insert_one(self, doc):
        d = dict(doc)
        self.inserted.append(d)
        if "_id" not in d:
            d["_id"] = ObjectId()
        self.docs[d["_id"]] = d
        return SimpleNamespace(inserted_id=d["_id"])

    def delete_many(self, query):
        self.deleted_queries.append(dict(query))
        to_del = [k for k, v in self.docs.items() if self._matches(v, query)]
        for k in to_del:
            del self.docs[k]
        return SimpleNamespace(deleted_count=len(to_del))


class _NotFoundError(Exception):
    reply_code = 404


def _make_fake_celery_mod(
    queue_map,
    active_map=None,
    reserved_map=None,
    reserved_exc=None,
    apply_async_log=None,
    apply_async_exc=None,
    probe_exc=None,
):
    """构建带被动队列探测、inspect 与 apply_async 记录的伪 celerytask 模块。"""
    dispatch_log = apply_async_log if apply_async_log is not None else []

    class _FakeChannel:
        def queue_declare(self, queue, passive=True):
            assert passive is True
            if probe_exc is not None:
                raise probe_exc
            if queue not in queue_map:
                raise _NotFoundError(f"NOT_FOUND - no queue '{queue}'")
            ready, consuming = queue_map[queue]
            return (queue, ready, consuming)

    class _FakeConn:
        default_channel = _FakeChannel()

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    inspector = MagicMock()
    inspector.active.return_value = active_map if active_map is not None else {}
    if reserved_exc is not None:
        inspector.reserved.side_effect = reserved_exc
    elif reserved_map is not None:
        inspector.reserved.return_value = reserved_map
    elif isinstance(active_map, dict):
        # 真实 Celery inspector.reserved() 会为每个在线响应节点返回空列表 []
        inspector.reserved.return_value = {w: [] for w in active_map}
    else:
        inspector.reserved.return_value = {}

    def _make_task_sender(attr_name):
        def _apply_async(kwargs=None, queue=None, task_id=None, **_extra):
            if apply_async_exc is not None:
                raise apply_async_exc
            dispatch_log.append({
                "sender": attr_name,
                "queue": queue,
                "task_id": task_id,
                "options": kwargs.get("options") if isinstance(kwargs, dict) else None,
            })
            return task_id

        return SimpleNamespace(apply_async=_apply_async)

    fake_app = SimpleNamespace(
        connection_for_write=lambda: _FakeConn(),
        control=SimpleNamespace(inspect=lambda timeout=5.0: inspector),
    )
    return SimpleNamespace(
        celery=fake_app,
        arl_task=_make_task_sender("arl_task"),
        arl_github=_make_task_sender("arl_github"),
        _dispatch_log=dispatch_log,
        _inspector=inspector,
    )


_OID_COUNTER = 0


def _old_object_id(seconds_ago):
    global _OID_COUNTER
    _OID_COUNTER += 1
    ts = int(time.time() - seconds_ago)
    return ObjectId(f"{ts:08x}0000000000{_OID_COUNTER:06x}")


def _extract_bash_func(script_text, func_name):
    match = re.search(rf"^{re.escape(func_name)}\(\)\s*\{{", script_text, re.MULTILINE)
    assert match is not None, f"Function {func_name} not found in start-prod.sh"
    start = match.start()
    depth = 0
    in_func = False
    end = None
    for idx in range(match.end() - 1, len(script_text)):
        ch = script_text[idx]
        if ch == "{":
            depth += 1
            in_func = True
        elif ch == "}":
            depth -= 1
            if in_func and depth == 0:
                end = idx + 1
                break
    assert end is not None, f"Unterminated bash function {func_name}"
    return script_text[start:end]


def _write_exec(path, content):
    path.write_text(content, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


class TestTaskQueuePersistenceAndRecovery(unittest.TestCase):
    # ------------------------------------------------------------------
    # 1. Compose & CI hardening
    # ------------------------------------------------------------------
    def test_compose_rabbitmq_fixed_hostname_and_nodename_preserves_volume(self):
        data = yaml.safe_load(COMPOSE_PROD.read_text(encoding="utf-8"))
        rabbit = data["services"]["rabbitmq"]
        self.assertEqual(rabbit.get("hostname"), "rabbitmq")
        env_list = rabbit.get("environment") or []
        self.assertIn("RABBITMQ_NODENAME=rabbit@rabbitmq", env_list)
        self.assertIn("rabbitmq_data:/var/lib/rabbitmq", rabbit.get("volumes") or [])
        self.assertIn("rabbitmq_data", data["volumes"])

        # P2-7: 校验 arl-mcp 与 arl-worker 补齐 .env 环境变量透传（不改动任何持久化卷）
        mcp_env = "\n".join(data["services"]["arl-mcp"].get("environment") or [])
        for key in (
            "ARL_MCP_THREAD_WORKERS",
            "ARL_MCP_POLICY_CACHE_TTL",
            "ARL_MCP_SUMMARY_CACHE_TTL",
            "ARL_MCP_PROFILE_CACHE_TTL",
            "ARL_MCP_ASYNC_AUDIT",
            "ARL_MONGO_MAX_POOL_SIZE",
        ):
            self.assertIn(key, mcp_env)

        worker_env = "\n".join(data["services"]["arl-worker"].get("environment") or [])
        for key in (
            "ARL_TASK_MAX_RECOVERY_ATTEMPTS",
            "ARL_WAITING_REQUEUE_GRACE_SECONDS",
            "ARL_MONGO_MAX_POOL_SIZE",
        ):
            self.assertIn(key, worker_env)

    def test_release_images_official_mirror_skips_existing_unless_forced(self):
        raw = RELEASE_WORKFLOW.read_text(encoding="utf-8")
        wf = yaml.safe_load(raw)
        mirror_job = wf["jobs"]["push-official-images"]
        mirror_step = next(
            s for s in mirror_job["steps"]
            if "mirror official infra images" in s.get("name", "").lower()
        )
        env_cfg = mirror_step.get("env") or {}
        self.assertIn("FORCE_OVERWRITE_OFFICIAL", env_cfg)
        self.assertNotIn("secrets.", str(mirror_job.get("if") or ""))
        self.assertNotIn("secrets.", str(mirror_step.get("if") or ""))

        run_script = mirror_step["run"]
        mirror_fn = _extract_bash_func(run_script, "mirror_one")

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            bin_dir = tmp / "bin"
            bin_dir.mkdir()
            copy_log = tmp / "copy.log"
            summary = tmp / "summary.md"
            authfile = tmp / "auth.json"
            authfile.write_text('{"auths":{}}\n', encoding="utf-8")

            _write_exec(
                bin_dir / "skopeo",
                f"""#!/bin/bash
cmd="$1"
shift
if [ "$cmd" = "inspect" ]; then
    if [ "${{MOCK_DST_EXISTS:-0}}" = "1" ]; then
        echo "sha256:existingdigest123456"
        exit 0
    fi
    exit 1
elif [ "$cmd" = "copy" ]; then
    echo "$*" >> {str(copy_log)!r}
    export MOCK_DST_EXISTS=1
    exit 0
fi
exit 1
""",
            )

            def _run_mirror(force_flag, dst_exists):
                copy_log.unlink(missing_ok=True)
                summary.write_text("", encoding="utf-8")
                env = os.environ.copy()
                env["PATH"] = f"{bin_dir}:{env['PATH']}"
                env["AUTHFILE"] = str(authfile)
                env["GITHUB_STEP_SUMMARY"] = str(summary)
                env["FORCE_OVERWRITE_OFFICIAL"] = force_flag
                env["MOCK_DST_EXISTS"] = "1" if dst_exists else "0"
                # After copy succeeds, inspect returns new digest for summary
                cmd = f"""
set -euo pipefail
{mirror_fn}
mirror_one "docker.io/library/rabbitmq:3-alpine" "example.registry/ns/rabbitmq:3-alpine"
"""
                return subprocess.run(["bash", "-c", cmd], env=env, capture_output=True, text=True, timeout=15)

            # Case A: Routine tag push + image already present on ACR -> SKIP copy
            res_skip = _run_mirror("false", dst_exists=True)
            self.assertEqual(res_skip.returncode, 0, res_skip.stderr)
            self.assertFalse(copy_log.exists())
            self.assertIn("SKIPPED (exists)", summary.read_text(encoding="utf-8"))

            # Case B: Routine tag push + image missing on fresh ACR -> COPY
            _write_exec(
                bin_dir / "skopeo",
                f"""#!/bin/bash
cmd="$1"
shift
marker={str(tmp / 'copied.flag')!r}
if [ "$cmd" = "inspect" ]; then
    if [ -f "$marker" ] || [ "${{MOCK_DST_EXISTS:-0}}" = "1" ]; then
        echo "sha256:newdigest789"
        exit 0
    fi
    exit 1
elif [ "$cmd" = "copy" ]; then
    touch "$marker"
    echo "$*" >> {str(copy_log)!r}
    exit 0
fi
exit 1
""",
            )
            res_missing = _run_mirror("false", dst_exists=False)
            self.assertEqual(res_missing.returncode, 0, res_missing.stderr)
            self.assertTrue(copy_log.exists())
            self.assertIn("rabbitmq:3-alpine", copy_log.read_text(encoding="utf-8"))

            # Case C: Manual workflow_dispatch force overwrite even when exists -> COPY
            (tmp / "copied.flag").unlink(missing_ok=True)
            res_force = _run_mirror("true", dst_exists=True)
            self.assertEqual(res_force.returncode, 0, res_force.stderr)
            self.assertTrue(copy_log.exists())

    # ------------------------------------------------------------------
    # 2. Payload reconstruction & broker queue probe
    # ------------------------------------------------------------------
    def test_build_recovery_dispatch_all_types_and_invalid_docs(self):
        from app.helpers.task_recovery import build_recovery_dispatch
        from app.modules import CeleryAction, CeleryRoutingKey

        oid = ObjectId()
        sid = str(ObjectId())
        sch_id = str(ObjectId())

        # Ordinary domain & ip
        attr, q, opt = build_recovery_dispatch({"_id": oid, "type": "domain", "task_tag": "task", "target": "example.com", "options": {"port_scan": True}})
        self.assertEqual((attr, q, opt["celery_action"]), ("arl_task", CeleryRoutingKey.ASSET_TASK_HEAVY, CeleryAction.DOMAIN_TASK))
        self.assertEqual(opt["data"]["task_id"], str(oid))

        attr, q, opt = build_recovery_dispatch({"_id": oid, "type": "ip", "task_tag": "task", "target": "192.0.2.1", "options": {}})
        self.assertEqual((attr, q, opt["celery_action"]), ("arl_task", CeleryRoutingKey.ASSET_TASK_HEAVY, CeleryAction.IP_TASK))

        # FOFA
        attr, q, opt = build_recovery_dispatch({"_id": oid, "type": "fofa", "target": "port=80", "fofa_ip": ["192.0.2.10"], "options": {}})
        self.assertEqual((attr, q, opt["celery_action"]), ("arl_task", CeleryRoutingKey.ASSET_TASK_LIGHT, CeleryAction.FOFA_TASK))
        self.assertIsNone(build_recovery_dispatch({"_id": oid, "type": "fofa", "target": "port=80", "options": {}}))

        # Risk cruising
        attr, q, opt = build_recovery_dispatch({"_id": oid, "type": "risk_cruising", "cruising_target": ["https://example.com"]})
        self.assertEqual((attr, q, opt["celery_action"]), ("arl_task", CeleryRoutingKey.ASSET_TASK_HEAVY, CeleryAction.RUN_RISK_CRUISING))
        self.assertIsNotNone(build_recovery_dispatch({"_id": oid, "type": "risk_cruising", "result_set_id": "rs-1"}))
        self.assertIsNone(build_recovery_dispatch({"_id": oid, "type": "risk_cruising"}))

        # Periodic & oneshot monitor tasks
        attr, q, opt = build_recovery_dispatch({
            "_id": oid, "type": "domain", "task_tag": "monitor", "target": "example.com",
            "options": {"scope_id": sid, "scheduler_id": sch_id},
        })
        self.assertEqual((attr, q, opt["celery_action"]), ("arl_task", CeleryRoutingKey.ASSET_TASK_HEAVY, CeleryAction.DOMAIN_EXEC_TASK))
        self.assertEqual(opt["data"]["scheduler_id"], sch_id)

        attr, q, opt = build_recovery_dispatch({
            "_id": oid, "type": "ip", "task_tag": "monitor", "target": "192.0.2.2",
            "scope_id": sid, "options": {"scheduler_id": "oneshot"},
        })
        self.assertEqual((attr, q, opt["celery_action"]), ("arl_task", CeleryRoutingKey.ASSET_TASK_HEAVY, CeleryAction.ONESHOT_IP_EXEC_TASK))
        self.assertIsNone(build_recovery_dispatch({"_id": oid, "type": "domain", "task_tag": "monitor", "target": "example.com", "options": {}}))

        # Light asset update tasks
        attr, q, opt = build_recovery_dispatch({"_id": oid, "type": "asset_site_update", "options": {"scope_id": sid, "scheduler_id": sch_id}})
        self.assertEqual((attr, q, opt["celery_action"]), ("arl_task", CeleryRoutingKey.ASSET_TASK_LIGHT, CeleryAction.ASSET_SITE_UPDATE))
        attr, q, opt = build_recovery_dispatch({"_id": oid, "type": "asset_wih_update", "options": {"scope_id": sid, "scheduler_id": sch_id}})
        self.assertEqual((attr, q, opt["celery_action"]), ("arl_task", CeleryRoutingKey.ASSET_TASK_LIGHT, CeleryAction.ASSET_WIH_UPDATE))
        attr, q, opt = build_recovery_dispatch({"_id": oid, "type": "asset_site_add", "cruising_target": ["https://a.example.com"]})
        self.assertEqual((attr, q, opt["celery_action"]), ("arl_task", CeleryRoutingKey.ASSET_TASK_LIGHT, CeleryAction.ADD_ASSET_SITE_TASK))
        self.assertIsNone(build_recovery_dispatch({"_id": oid, "type": "asset_site_add"}))

        # GitHub tasks
        attr, q, opt = build_recovery_dispatch({
            "_id": oid, "name": "gh1", "keyword": "acme", "channels": ["code", "commit"],
            "use_builtin_rules": False, "enable_size_sharding": True,
        }, collection="github_task")
        self.assertEqual((attr, q, opt["celery_action"]), ("arl_github", CeleryRoutingKey.GITHUB_TASK, CeleryAction.GITHUB_TASK_TASK))
        self.assertFalse(opt["data"]["use_builtin_rules"])
        self.assertEqual(opt["data"]["channels"], ["code", "commit"])

        attr, q, opt = build_recovery_dispatch({
            "_id": oid, "name": "ghm", "keyword": "acme", "github_scheduler_id": sch_id, "push_min_risk": "high",
        }, collection="github_task")
        self.assertEqual((attr, q, opt["celery_action"]), ("arl_github", CeleryRoutingKey.GITHUB_TASK, CeleryAction.GITHUB_TASK_MONITOR))
        self.assertEqual(opt["data"]["push_min_risk"], "high")
        self.assertIsNone(build_recovery_dispatch({"_id": oid, "name": "bad"}, collection="github_task"))

    def test_probe_broker_queues_ok_404_error_and_unsupported(self):
        from app.helpers.task_recovery import evaluate_queue_group, probe_broker_queues

        stats, status = probe_broker_queues(SimpleNamespace())
        self.assertEqual((stats, status), (None, "unsupported"))

        fake_mod = _make_fake_celery_mod({"arltask_heavy": (1, 1), "arltask": (2, 1), "arltask_light": (0, 1)})
        stats, status = probe_broker_queues(fake_mod.celery)
        self.assertEqual(status, "ok")
        self.assertFalse(stats["arlgithub"]["exists"])
        self.assertEqual(evaluate_queue_group(stats, "arltask_heavy"), {"known": True, "ready": 3, "consuming": 1})
        self.assertEqual(evaluate_queue_group(stats, "arltask_light"), {"known": True, "ready": 0, "consuming": 1})

        fake_err = _make_fake_celery_mod({}, probe_exc=ConnectionError("broker down"))
        stats, status = probe_broker_queues(fake_err.celery)
        self.assertEqual((stats, status), (None, "error"))

    # ------------------------------------------------------------------
    # 3. Interrupted running tasks recovery & safety gates
    # ------------------------------------------------------------------
    def test_rebooted_running_task_deferred_when_ready_gt_0_or_paused_or_error(self):
        from app import scheduler

        oid = _old_object_id(300)
        base_doc = {
            "_id": oid, "type": "domain", "task_tag": "task", "target": "example.com",
            "status": "port_scan", "celery_id": "old-cid",
            "worker_node": "arltask_heavy", "worker_boot_id": "old-boot",
            "last_updated": time.time() - 10,
        }
        wi_col = FakeCollection([{"_id": "arltask_heavy", "worker_node": "arltask_heavy", "boot_id": "new-boot", "boot_time": time.time()}])

        for label, qmap, pexc in (
            ("ready_in_heavy", {"arltask_heavy": (1, 1), "arltask": (0, 1)}, None),
            ("ready_in_legacy_arltask", {"arltask_heavy": (0, 1), "arltask": (1, 1)}, None),
            ("no_consumers_paused", {"arltask_heavy": (0, 0), "arltask": (0, 0)}, None),
            ("broker_error", {}, ConnectionError("timeout")),
        ):
            with self.subTest(label=label):
                task_col = FakeCollection([base_doc])
                fake_mod = _make_fake_celery_mod(qmap, active_map={"arltask_heavy": []}, probe_exc=pexc)

                def fake_conn(name, tc=task_col):
                    return {"task": tc, "worker_instances": wi_col}.get(name, FakeCollection())

                with patch.object(scheduler, "conn", side_effect=fake_conn), \
                     patch.dict(sys.modules, {"app.celerytask": fake_mod}), \
                     patch.object(scheduler.utils, "clean_task_tmp_files"):
                    converged = scheduler.cleanup_zombie_tasks(window_seconds=1800)
                self.assertEqual(converged, 0)
                self.assertEqual(task_col.docs[oid]["status"], "port_scan")
                self.assertEqual(len(fake_mod._dispatch_log), 0)

    def test_reserved_task_never_converged_or_requeued(self):
        from app import scheduler

        oid = _old_object_id(300)
        task_col = FakeCollection([{
            "_id": oid, "type": "domain", "task_tag": "task", "target": "example.com",
            "status": "domain_brute", "celery_id": "cid-reserved",
            "worker_node": "arltask_heavy", "worker_boot_id": "old-boot",
        }])
        wi_col = FakeCollection([{"_id": "arltask_heavy", "worker_node": "arltask_heavy", "boot_id": "new-boot"}])
        fake_mod = _make_fake_celery_mod(
            {"arltask_heavy": (0, 1), "arltask": (0, 1)},
            active_map={"arltask_heavy": []},
            reserved_map={"arltask_heavy": [{"id": "cid-reserved"}]},
        )

        with patch.object(scheduler, "conn", side_effect=lambda n: {"task": task_col, "worker_instances": wi_col}.get(n, FakeCollection())), \
             patch.dict(sys.modules, {"app.celerytask": fake_mod}):
            converged = scheduler.cleanup_zombie_tasks()
        self.assertEqual(converged, 0)
        self.assertEqual(task_col.docs[oid]["status"], "domain_brute")
        self.assertEqual(len(fake_mod._dispatch_log), 0)

    def test_rebooted_running_task_recovers_twice_then_converges_preserving_assets(self):
        from app import scheduler
        from app.modules import TaskStatus

        oid = _old_object_id(600)
        sch_oid = ObjectId()
        scope_id = str(ObjectId())
        task_col = FakeCollection([{
            "_id": oid, "name": "mon-example", "type": "domain", "task_tag": "monitor",
            "target": "example.com", "status": "find_site", "celery_id": "cid-0",
            "worker_node": "arltask_heavy", "worker_boot_id": "boot-0",
            "options": {"scope_id": scope_id, "scheduler_id": str(sch_oid)},
        }])
        sch_col = FakeCollection([{"_id": sch_oid, "next_run_time": 0}])
        wi_col = FakeCollection([{"_id": "arltask_heavy", "worker_node": "arltask_heavy", "boot_id": "boot-1"}])
        lease_col = FakeCollection([{"_id": "packet_slot_0", "state": "busy", "task_id": str(oid)}])
        syslog_col = FakeCollection()

        def fake_conn(name):
            return {
                "task": task_col, "scheduler": sch_col, "worker_instances": wi_col,
                "packet_phase_lease": lease_col, "syslog": syslog_col,
            }.get(name, FakeCollection())

        # Attempt 1 -> requeued (recovery_attempts: 0 -> 1)
        fake_mod = _make_fake_celery_mod({"arltask_heavy": (0, 1), "arltask": (0, 1)}, active_map={"arltask_heavy": []})
        with patch.object(scheduler, "conn", side_effect=fake_conn), \
             patch.dict(sys.modules, {"app.celerytask": fake_mod}), \
             patch.object(scheduler.utils, "clean_task_tmp_files") as mock_clean_tmp, \
             patch.object(scheduler.utils, "clean_task_data") as mock_clean_data:
            self.assertEqual(scheduler.cleanup_zombie_tasks(max_recovery_attempts=2), 0)
            mock_clean_tmp.assert_called_once_with(str(oid))
            mock_clean_data.assert_not_called()

        self.assertEqual(task_col.docs[oid]["status"], TaskStatus.WAITING)
        self.assertEqual(task_col.docs[oid]["recovery_attempts"], 1)
        self.assertEqual(lease_col.docs["packet_slot_0"]["state"], "free")
        self.assertEqual(len(fake_mod._dispatch_log), 1)
        cid_1 = fake_mod._dispatch_log[0]["task_id"]
        self.assertEqual(task_col.docs[oid]["celery_id"], cid_1)
        self.assertIn("第 1/2 次", syslog_col.inserted[-1]["message"])

        # Simulate task restarted on boot-1 and interrupted again on boot-2 -> Attempt 2
        task_col.docs[oid].update({"status": "port_scan", "worker_node": "arltask_heavy", "worker_boot_id": "boot-1"})
        wi_col.docs["arltask_heavy"]["boot_id"] = "boot-2"
        fake_mod2 = _make_fake_celery_mod({"arltask_heavy": (0, 1), "arltask": (0, 1)}, active_map={"arltask_heavy": []})
        with patch.object(scheduler, "conn", side_effect=fake_conn), \
             patch.dict(sys.modules, {"app.celerytask": fake_mod2}), \
             patch.object(scheduler.utils, "clean_task_tmp_files"):
            self.assertEqual(scheduler.cleanup_zombie_tasks(max_recovery_attempts=2), 0)
        self.assertEqual(task_col.docs[oid]["status"], TaskStatus.WAITING)
        self.assertEqual(task_col.docs[oid]["recovery_attempts"], 2)
        self.assertEqual(len(fake_mod2._dispatch_log), 1)

        # Simulate interrupted a 3rd time on boot-3 -> cap reached -> ERROR, partial assets preserved, monitor rescheduled
        task_col.docs[oid].update({"status": "port_scan", "worker_node": "arltask_heavy", "worker_boot_id": "boot-2"})
        wi_col.docs["arltask_heavy"]["boot_id"] = "boot-3"
        fake_mod3 = _make_fake_celery_mod({"arltask_heavy": (0, 1), "arltask": (0, 1)}, active_map={"arltask_heavy": []})
        with patch.object(scheduler, "conn", side_effect=fake_conn), \
             patch.dict(sys.modules, {"app.celerytask": fake_mod3}), \
             patch.object(scheduler.utils, "clean_task_tmp_files"), \
             patch.object(scheduler.utils, "clean_task_data") as mock_clean_data3:
            self.assertEqual(scheduler.cleanup_zombie_tasks(max_recovery_attempts=2), 1)
            mock_clean_data3.assert_not_called()

        self.assertEqual(task_col.docs[oid]["status"], TaskStatus.ERROR)
        self.assertIn("已达最大自动恢复次数", task_col.docs[oid]["end_reason"])
        self.assertEqual(len(fake_mod3._dispatch_log), 0)
        self.assertGreater(sch_col.docs[sch_oid]["next_run_time"], 0)

    def test_legacy_running_task_without_boot_id_and_github_running_task_recover(self):
        from app import scheduler
        from app.modules import TaskStatus

        now = time.time()
        tid = _old_object_id(500)
        gid = _old_object_id(500)
        err_id = _old_object_id(900)
        same_boot_id = _old_object_id(400)

        task_col = FakeCollection([
            # Legacy doc without worker_boot_id, active before worker boot_time
            {"_id": tid, "type": "ip", "task_tag": "task", "target": "192.0.2.9", "status": "port_scan",
             "celery_id": "legacy-cid", "last_updated": now - 120},
            # Historical error task must never be touched
            {"_id": err_id, "type": "domain", "task_tag": "task", "target": "old.example.com",
             "status": TaskStatus.ERROR, "end_reason": "服务重启/异常中断", "celery_id": "err-cid"},
            # Same-boot absent task must fast-converge to ERROR (not auto-requeue)
            {"_id": same_boot_id, "type": "domain", "task_tag": "task", "target": "dead.example.com",
             "status": "domain_brute", "celery_id": "same-boot-cid",
             "worker_node": "arltask_heavy", "worker_boot_id": "boot-now", "last_updated": now - 5},
        ])
        gh_col = FakeCollection([
            {"_id": gid, "name": "gh-scan", "keyword": "secret-token", "status": "search",
             "celery_id": "gh-old-cid", "worker_node": "arlgithub", "worker_boot_id": "gh-boot-old"},
        ])
        wi_col = FakeCollection([
            {"_id": "arltask_heavy", "worker_node": "arltask_heavy", "boot_id": "boot-now", "boot_time": now - 10},
            {"_id": "arlgithub", "worker_node": "arlgithub", "boot_id": "gh-boot-new", "boot_time": now - 10},
        ])
        fake_mod = _make_fake_celery_mod(
            {"arltask_heavy": (0, 1), "arltask": (0, 1), "arlgithub": (0, 1)},
            active_map={"arltask_heavy": [], "arlgithub": []},
        )

        def fake_conn(name):
            return {"task": task_col, "github_task": gh_col, "worker_instances": wi_col}.get(name, FakeCollection())

        with patch.object(scheduler, "conn", side_effect=fake_conn), \
             patch.dict(sys.modules, {"app.celerytask": fake_mod}), \
             patch.object(scheduler.utils, "clean_task_tmp_files"):
            converged = scheduler.cleanup_zombie_tasks()

        self.assertEqual(converged, 1)
        self.assertEqual(task_col.docs[same_boot_id]["status"], TaskStatus.ERROR)
        self.assertEqual(task_col.docs[err_id]["status"], TaskStatus.ERROR)
        self.assertEqual(task_col.docs[err_id]["celery_id"], "err-cid")
        self.assertEqual(task_col.docs[tid]["status"], TaskStatus.WAITING)
        self.assertEqual(task_col.docs[tid]["recovery_attempts"], 1)
        self.assertEqual(gh_col.docs[gid]["status"], TaskStatus.WAITING)
        self.assertEqual(gh_col.docs[gid]["recovery_attempts"], 1)
        senders = {(d["sender"], d["queue"]) for d in fake_mod._dispatch_log}
        self.assertEqual(senders, {("arl_task", "arltask_heavy"), ("arl_github", "arlgithub")})

    def test_dispatch_failure_rolls_back_status_and_attempts(self):
        from app import scheduler

        oid = _old_object_id(300)
        task_col = FakeCollection([{
            "_id": oid, "type": "domain", "task_tag": "task", "target": "example.com",
            "status": "domain_brute", "celery_id": "orig-cid",
            "worker_node": "arltask_heavy", "worker_boot_id": "boot-old", "recovery_attempts": 1,
        }])
        wi_col = FakeCollection([{"_id": "arltask_heavy", "worker_node": "arltask_heavy", "boot_id": "boot-new"}])
        called = []

        def _failing_apply_async(**_kw):
            called.append(True)
            raise RuntimeError("broker write failed")

        fake_mod = _make_fake_celery_mod(
            {"arltask_heavy": (0, 1), "arltask": (0, 1)},
            active_map={"arltask_heavy": []},
        )
        fake_mod.arl_task = SimpleNamespace(apply_async=_failing_apply_async)

        with patch.object(scheduler, "conn", side_effect=lambda n: {"task": task_col, "worker_instances": wi_col}.get(n, FakeCollection())), \
             patch.dict(sys.modules, {"app.celerytask": fake_mod}), \
             patch.object(scheduler.utils, "clean_task_tmp_files"):
            converged = scheduler.cleanup_zombie_tasks()

        self.assertEqual(called, [True])
        self.assertEqual(converged, 0)
        doc = task_col.docs[oid]
        self.assertEqual(doc["status"], "domain_brute")
        self.assertEqual(doc["celery_id"], "orig-cid")
        self.assertEqual(doc["worker_boot_id"], "boot-old")
        self.assertEqual(doc["recovery_attempts"], 1)

    # ------------------------------------------------------------------
    # 4. Orphan waiting reconciliation & single-sweep shared snapshot
    # ------------------------------------------------------------------
    def test_orphan_waiting_requeued_fifo_respecting_grace_pause_ready_and_corrupt(self):
        from app import scheduler
        from app.modules import TaskStatus

        w1 = _old_object_id(400)
        w2 = _old_object_id(200)
        w_fresh = _old_object_id(5)
        w_active = _old_object_id(350)
        w_light_ready = _old_object_id(350)
        w_corrupt = _old_object_id(2400)
        g_paused = _old_object_id(300)

        task_col = FakeCollection([
            {"_id": w2, "type": "domain", "task_tag": "task", "target": "second.example.com", "status": "waiting", "celery_id": "c-w2"},
            {"_id": w1, "type": "domain", "task_tag": "task", "target": "first.example.com", "status": "waiting", "celery_id": "c-w1"},
            {"_id": w_fresh, "type": "domain", "task_tag": "task", "target": "fresh.example.com", "status": "waiting", "celery_id": "c-fresh"},
            {"_id": w_active, "type": "domain", "task_tag": "task", "target": "active.example.com", "status": "waiting", "celery_id": "c-active"},
            {"_id": w_light_ready, "type": "fofa", "fofa_ip": ["192.0.2.5"], "target": "q", "status": "waiting", "celery_id": "c-fofa"},
            {"_id": w_corrupt, "type": "fofa", "target": "broken", "status": "waiting", "celery_id": "c-bad"},
        ])
        gh_col = FakeCollection([
            {"_id": g_paused, "name": "gh-wait", "keyword": "foo", "status": "waiting", "celery_id": "c-gh"},
        ])
        fake_mod = _make_fake_celery_mod(
            {
                "arltask_heavy": (0, 1),
                "arltask": (0, 1),
                "arltask_light": (1, 1),  # ready > 0 -> skip light
                "arlgithub": (0, 0),      # consuming == 0 (paused/disabled) -> skip github
            },
            active_map={"arltask_heavy": [{"id": "c-active"}], "arltask_light": []},
        )

        # Put w_corrupt on heavy so we verify corrupt convergence too
        task_col.docs[w_corrupt]["type"] = "domain"
        task_col.docs[w_corrupt]["target"] = ""

        with patch.object(scheduler, "conn", side_effect=lambda n: {"task": task_col, "github_task": gh_col}.get(n, FakeCollection())), \
             patch.dict(sys.modules, {"app.celerytask": fake_mod}):
            requeued = scheduler.reconcile_orphan_waiting_tasks(grace_seconds=60, corrupt_timeout_seconds=1800)

        self.assertEqual(requeued, 2)
        dispatched_targets = [d["options"]["data"]["target"] for d in fake_mod._dispatch_log]
        self.assertEqual(dispatched_targets, ["first.example.com", "second.example.com"])
        # Waiting re-enqueue does NOT consume recovery_attempts
        self.assertEqual(task_col.docs[w1].get("recovery_attempts", 0), 0)
        self.assertEqual(task_col.docs[w1]["waiting_requeue_count"], 1)
        self.assertEqual(task_col.docs[w_fresh]["celery_id"], "c-fresh")
        self.assertEqual(task_col.docs[w_active]["celery_id"], "c-active")
        self.assertEqual(task_col.docs[w_light_ready]["celery_id"], "c-fofa")
        self.assertEqual(gh_col.docs[g_paused]["celery_id"], "c-gh")
        self.assertEqual(task_col.docs[w_corrupt]["status"], TaskStatus.ERROR)

    def test_orphan_waiting_defers_when_reserved_fails_or_target_worker_silent(self):
        """P1-5: reserved() 失败/返回 None、目标队列 Worker 未响应、或 consuming>responding 时严禁误补发。"""
        from app import scheduler
        from app.helpers.task_recovery import count_responding_workers_for_queue

        # 确认 legacy arltask 不会误匹配 arltask_light，且 legacy arltask 节点不得冒充 arltask_heavy 消费者
        self.assertEqual(count_responding_workers_for_queue({"arltask_light"}, "arltask"), 0)
        self.assertEqual(count_responding_workers_for_queue({"arltask_heavy"}, "arltask"), 1)
        self.assertEqual(count_responding_workers_for_queue({"celery@arltask_heavy"}, "arltask_heavy"), 1)
        self.assertEqual(count_responding_workers_for_queue({"celery@arltask"}, "arltask_heavy"), 0)
        self.assertEqual(count_responding_workers_for_queue({"arltask-1@node1"}, "arltask"), 1)

        w_heavy = _old_object_id(300)
        w_light = _old_object_id(300)
        base_docs = [
            {"_id": w_heavy, "type": "domain", "task_tag": "task", "target": "heavy.example.com", "status": "waiting", "celery_id": "c-h"},
            {"_id": w_light, "type": "fofa", "fofa_ip": ["192.0.2.8"], "target": "q", "status": "waiting", "celery_id": "c-l"},
        ]
        qmap = {"arltask_heavy": (0, 1), "arltask": (0, 1), "arltask_light": (0, 1)}

        # Case 1: reserved() 抛异常 -> 全部暂缓
        tc1 = FakeCollection(base_docs)
        mod1 = _make_fake_celery_mod(qmap, active_map={"arltask_heavy": [], "arltask_light": []}, reserved_exc=TimeoutError("reserved timeout"))
        with patch.object(scheduler, "conn", side_effect=lambda n: tc1 if n == "task" else FakeCollection()), \
             patch.dict(sys.modules, {"app.celerytask": mod1}):
            self.assertEqual(scheduler.reconcile_orphan_waiting_tasks(grace_seconds=60), 0)
        self.assertEqual(mod1._dispatch_log, [])

        # Case 2: reserved() 返回 None -> 全部暂缓
        tc2 = FakeCollection(base_docs)
        mod2 = _make_fake_celery_mod(qmap, active_map={"arltask_heavy": []})
        mod2._inspector.reserved.return_value = None
        with patch.object(scheduler, "conn", side_effect=lambda n: tc2 if n == "task" else FakeCollection()), \
             patch.dict(sys.modules, {"app.celerytask": mod2}):
            self.assertEqual(scheduler.reconcile_orphan_waiting_tasks(grace_seconds=60), 0)
        self.assertEqual(mod2._dispatch_log, [])

        # Case 3: 仅 arltask_light 响应，arltask_heavy 超时未响应 -> 跳过 heavy，仅补发 light
        tc3 = FakeCollection(base_docs)
        mod3 = _make_fake_celery_mod(qmap, active_map={"arltask_light": []}, reserved_map={"arltask_light": []})
        with patch.object(scheduler, "conn", side_effect=lambda n: tc3 if n == "task" else FakeCollection()), \
             patch.dict(sys.modules, {"app.celerytask": mod3}):
            self.assertEqual(scheduler.reconcile_orphan_waiting_tasks(grace_seconds=60), 1)
        self.assertEqual([d["queue"] for d in mod3._dispatch_log], ["arltask_light"])
        self.assertEqual(tc3.docs[w_heavy]["celery_id"], "c-h")

        # Case 4: arltask_heavy 响应了 active() 但 reserved() 超时未响应 -> 跳过 heavy
        tc4 = FakeCollection([base_docs[0]])
        mod4 = _make_fake_celery_mod(
            qmap,
            active_map={"arltask_heavy": [], "arltask_light": []},
            reserved_map={"arltask_light": []},
        )
        with patch.object(scheduler, "conn", side_effect=lambda n: tc4 if n == "task" else FakeCollection()), \
             patch.dict(sys.modules, {"app.celerytask": mod4}):
            self.assertEqual(scheduler.reconcile_orphan_waiting_tasks(grace_seconds=60), 0)
        self.assertEqual(mod4._dispatch_log, [])

        # Case 5: 多消费者 consuming=2 但仅 1 个 heavy Worker 响应 -> 暂缓
        tc5 = FakeCollection([base_docs[0]])
        mod5 = _make_fake_celery_mod(
            {"arltask_heavy": (0, 2), "arltask": (0, 2)},
            active_map={"arltask_heavy-1@node1": []},
            reserved_map={"arltask_heavy-1@node1": []},
        )
        with patch.object(scheduler, "conn", side_effect=lambda n: tc5 if n == "task" else FakeCollection()), \
             patch.dict(sys.modules, {"app.celerytask": mod5}):
            self.assertEqual(scheduler.reconcile_orphan_waiting_tasks(grace_seconds=60), 0)
        self.assertEqual(mod5._dispatch_log, [])

        # Case 6: 仅遗留 celery@arltask 响应而 arltask_heavy 静默 -> 不得误判 heavy 已响应
        tc6 = FakeCollection([base_docs[0]])
        mod6 = _make_fake_celery_mod(
            {"arltask_heavy": (0, 1), "arltask": (0, 1)},
            active_map={"celery@arltask": []},
            reserved_map={"celery@arltask": []},
        )
        with patch.object(scheduler, "conn", side_effect=lambda n: tc6 if n == "task" else FakeCollection()), \
             patch.dict(sys.modules, {"app.celerytask": mod6}):
            self.assertEqual(scheduler.reconcile_orphan_waiting_tasks(grace_seconds=60), 0)
        self.assertEqual(mod6._dispatch_log, [])

        # Case 7: arltask_heavy(consuming=1) 已响应，但同组遗留 arltask(consuming=2) 仍有第 2 消费者静默 -> 暂缓
        tc7 = FakeCollection([base_docs[0]])
        mod7 = _make_fake_celery_mod(
            {"arltask_heavy": (0, 1), "arltask": (0, 2)},
            active_map={"celery@arltask_heavy": []},
            reserved_map={"celery@arltask_heavy": []},
        )
        with patch.object(scheduler, "conn", side_effect=lambda n: tc7 if n == "task" else FakeCollection()), \
             patch.dict(sys.modules, {"app.celerytask": mod7}):
            self.assertEqual(scheduler.reconcile_orphan_waiting_tasks(grace_seconds=60), 0)
        self.assertEqual(mod7._dispatch_log, [])

    def test_reconcile_task_queues_restores_running_then_waiting_in_single_sweep(self):
        from app import scheduler

        r_id = _old_object_id(500)
        w1 = _old_object_id(400)
        w2 = _old_object_id(300)
        task_col = FakeCollection([
            {"_id": r_id, "type": "domain", "task_tag": "task", "target": "running.example.com",
             "status": "port_scan", "celery_id": "cid-r", "worker_node": "arltask_heavy", "worker_boot_id": "old"},
            {"_id": w1, "type": "domain", "task_tag": "task", "target": "w1.example.com", "status": "waiting", "celery_id": "cid-w1"},
            {"_id": w2, "type": "domain", "task_tag": "task", "target": "w2.example.com", "status": "waiting", "celery_id": "cid-w2"},
        ])
        wi_col = FakeCollection([{"_id": "arltask_heavy", "worker_node": "arltask_heavy", "boot_id": "new"}])
        fake_mod = _make_fake_celery_mod(
            {"arltask_heavy": (0, 1), "arltask": (0, 1)},
            active_map={"arltask_heavy": []},
        )

        with patch.object(scheduler, "conn", side_effect=lambda n: {"task": task_col, "worker_instances": wi_col}.get(n, FakeCollection())), \
             patch.dict(sys.modules, {"app.celerytask": fake_mod}), \
             patch.object(scheduler.utils, "clean_task_tmp_files"):
            # Even with waiting_grace_seconds=0, r_id must NOT be dispatched twice
            stats = scheduler.reconcile_task_queues(waiting_grace_seconds=0)

        self.assertEqual(stats, {"recovered": 1, "converged": 0, "requeued_waiting": 2})
        self.assertEqual(
            [d["options"]["data"]["target"] for d in fake_mod._dispatch_log],
            ["running.example.com", "w1.example.com", "w2.example.com"],
        )

    def test_reconcile_task_queues_short_circuits_when_only_terminal_tasks(self):
        from app import scheduler

        task_col = FakeCollection([{"_id": ObjectId(), "status": "done"}])
        fake_mod = SimpleNamespace(celery=MagicMock())
        with patch.object(scheduler, "conn", side_effect=lambda n: task_col if n == "task" else FakeCollection()), \
             patch.dict(sys.modules, {"app.celerytask": fake_mod}):
            stats = scheduler.reconcile_task_queues()
        self.assertEqual(stats, {"recovered": 0, "converged": 0, "requeued_waiting": 0})
        fake_mod.celery.connection_for_write.assert_not_called()

    # ------------------------------------------------------------------
    # 5. Worker fencing, native redelivery cap & task entry guards
    # ------------------------------------------------------------------
    def test_celerytask_fencing_and_setup_task_context_guards(self):
        from app import celerytask
        from app.modules import CeleryAction, TaskStatus

        oid = ObjectId()
        task_col = FakeCollection([{
            "_id": oid, "status": TaskStatus.WAITING, "celery_id": "new-cid", "worker_boot_id": "keep-boot",
        }])
        executed = []

        # Stale delivery must not overwrite worker_boot_id in setup_task_context
        with patch.object(celerytask.utils, "conn_db", side_effect=lambda n: task_col if n == "task" else FakeCollection()):
            celerytask.setup_task_context(
                task_id="stale-cid",
                task=SimpleNamespace(request=SimpleNamespace(hostname="arltask_heavy")),
                args=[{"data": {"task_id": str(oid)}}],
                kwargs={},
            )
            self.assertEqual(task_col.docs[oid]["worker_boot_id"], "keep-boot")

        # Stale delivery must be skipped in run_task
        fake_current = SimpleNamespace(request=SimpleNamespace(id="stale-cid", delivery_info={}))
        with patch.object(celerytask.utils, "conn_db", side_effect=lambda n: task_col if n == "task" else FakeCollection()), \
             patch.object(celerytask, "current_task", fake_current), \
             patch.object(celerytask, "domain_task", side_effect=lambda d: executed.append(d)):
            celerytask.run_task({
                "celery_action": CeleryAction.DOMAIN_TASK,
                "data": {"task_id": str(oid), "target": "example.com", "name": "t", "options": {}},
            })
        self.assertEqual(executed, [])

        # DOMAIN_TASK_SYNC_TASK on a DONE task with a different celery_id must still execute
        task_col.docs[oid]["status"] = TaskStatus.DONE
        with patch.object(celerytask.utils, "conn_db", side_effect=lambda n: task_col if n == "task" else FakeCollection()), \
             patch.object(celerytask, "current_task", fake_current), \
             patch.object(celerytask, "domain_task_sync", side_effect=lambda d: executed.append("sync")):
            celerytask.run_task({
                "celery_action": CeleryAction.DOMAIN_TASK_SYNC_TASK,
                "data": {"task_id": str(oid), "scope_id": str(ObjectId())},
            })
        self.assertEqual(executed, ["sync"])

    def test_native_redelivery_increments_cleans_and_caps_at_max_attempts(self):
        from app import celerytask
        from app.modules import CeleryAction, TaskStatus

        gid = ObjectId()
        gh_col = FakeCollection([{
            "_id": gid, "status": "search", "celery_id": "cid-gh", "recovery_attempts": 1,
        }])
        gh_res = FakeCollection([
            {"_id": ObjectId(), "github_task_id": str(gid), "content": "partial"},
            {"_id": ObjectId(), "github_task_id": "other", "content": "keep"},
        ])
        syslog_col = FakeCollection()
        ran = []
        fake_current = SimpleNamespace(request=SimpleNamespace(id="cid-gh", delivery_info={"redelivered": True}))

        def fake_conn(name):
            return {"github_task": gh_col, "github_result": gh_res, "syslog": syslog_col}.get(name, FakeCollection())

        # Attempt 2 of 2: runs and cleans partial github_result for this task only
        with patch.object(celerytask.utils, "conn_db", side_effect=fake_conn), \
             patch.object(celerytask, "current_task", fake_current), \
             patch.object(celerytask, "github_task_task", side_effect=lambda d: ran.append("ok")), \
             patch.dict(os.environ, {"ARL_TASK_MAX_RECOVERY_ATTEMPTS": "2"}):
            celerytask.run_task({
                "celery_action": CeleryAction.GITHUB_TASK_TASK,
                "data": {"task_id": str(gid), "keyword": "acme", "name": "gh"},
            })
        self.assertEqual(ran, ["ok"])
        self.assertEqual(gh_col.docs[gid]["recovery_attempts"], 2)
        self.assertEqual(len(gh_res.docs), 1)

        # Attempt 3 of 2: capped -> ERROR without running or wiping partial results
        gh_res.insert_one({"github_task_id": str(gid), "content": "preserve-me"})
        with patch.object(celerytask.utils, "conn_db", side_effect=fake_conn), \
             patch.object(celerytask, "current_task", fake_current), \
             patch.object(celerytask, "github_task_task", side_effect=lambda d: ran.append("should-not-run")), \
             patch.dict(os.environ, {"ARL_TASK_MAX_RECOVERY_ATTEMPTS": "2"}):
            celerytask.run_task({
                "celery_action": CeleryAction.GITHUB_TASK_TASK,
                "data": {"task_id": str(gid), "keyword": "acme", "name": "gh"},
            })
        self.assertEqual(ran, ["ok"])
        self.assertEqual(gh_col.docs[gid]["status"], TaskStatus.ERROR)
        self.assertEqual(len(gh_res.docs), 2)

    def test_terminal_redelivery_blocks_asset_update_and_preserves_task_data(self):
        """P1-1: ADD_ASSET_SITE_TASK / ASSET_SITE_UPDATE / ASSET_WIH_UPDATE 终态重复投递严禁清数据或重跑。"""
        from app import celerytask
        from app.modules import CeleryAction, TaskStatus
        from app.tasks import asset_site, asset_wih

        for action, handler_attr in (
            (CeleryAction.ADD_ASSET_SITE_TASK, "asset_site_add_task"),
            (CeleryAction.ASSET_SITE_UPDATE, "asset_site_update"),
            (CeleryAction.ASSET_WIH_UPDATE, "asset_wih_update_task"),
        ):
            for status in (TaskStatus.DONE, TaskStatus.STOP, TaskStatus.ERROR):
                with self.subTest(action=action, status=status):
                    oid = ObjectId()
                    task_col = FakeCollection([{
                        "_id": oid,
                        "status": status,
                        "celery_id": "same-cid",
                        "recovery_attempts": 1,
                    }])
                    fake_current = SimpleNamespace(request=SimpleNamespace(id="same-cid", delivery_info={"redelivered": True}))
                    with patch.object(celerytask.utils, "conn_db", side_effect=lambda n: task_col if n == "task" else FakeCollection()), \
                         patch.object(celerytask.utils, "clean_task_data") as mock_clean, \
                         patch.object(celerytask, "current_task", fake_current), \
                         patch.object(celerytask, handler_attr) as mock_handler:
                        celerytask.run_task({
                            "celery_action": action,
                            "data": {"task_id": str(oid), "name": "t", "target": "x", "options": {}},
                        })
                    mock_clean.assert_not_called()
                    mock_handler.assert_not_called()

        # 直接入口守卫：asset_site_update_task 与 asset_wih_update_task 亦拦截终态
        for status in (TaskStatus.DONE, TaskStatus.STOP, TaskStatus.ERROR):
            oid = ObjectId()
            col = FakeCollection([{"_id": oid, "status": status}])
            with patch.object(asset_site.utils, "conn_db", return_value=col), \
                 patch.object(asset_site, "AssetSiteUpdateTask") as mock_site_cls:
                asset_site.asset_site_update_task(str(oid), "scope1", "sch1")
                mock_site_cls.assert_not_called()
            with patch.object(asset_wih.utils, "conn_db", return_value=col), \
                 patch.object(asset_wih, "AssetWihUpdateTask") as mock_wih_cls:
                asset_wih.asset_wih_update_task(str(oid), "scope1", "sch1")
                mock_wih_cls.assert_not_called()

    def test_native_redelivery_cap_cleans_tmp_releases_lease_and_reschedules_monitor(self):
        """P2-3: 原生 AMQP 重投熔断收敛 ERROR 时，补齐临时文件清理、发包租约释放与监控延后 (+60s)。"""
        from app import celerytask
        from app.modules import CeleryAction, TaskStatus

        tid = ObjectId()
        sch_id = ObjectId()
        task_col = FakeCollection([{
            "_id": tid,
            "status": "port_scan",
            "task_tag": "monitor",
            "celery_id": "cid-mon",
            "recovery_attempts": 2,
            "options": {"scheduler_id": str(sch_id)},
        }])
        sch_col = FakeCollection([{"_id": sch_id, "next_run_time": 100}])
        lease_col = FakeCollection([{"_id": "slot_0", "state": "busy", "task_id": str(tid)}])
        syslog_col = FakeCollection()
        fake_current = SimpleNamespace(request=SimpleNamespace(id="cid-mon", delivery_info={"redelivered": True}))

        def fake_conn(name):
            return {
                "task": task_col,
                "scheduler": sch_col,
                "packet_phase_lease": lease_col,
                "syslog": syslog_col,
            }.get(name, FakeCollection())

        before = int(time.time())
        with patch.object(celerytask.utils, "conn_db", side_effect=fake_conn), \
             patch.object(celerytask.utils, "clean_task_tmp_files") as mock_clean_tmp, \
             patch.object(celerytask, "current_task", fake_current), \
             patch.object(celerytask, "domain_exec") as mock_exec, \
             patch.dict(os.environ, {"ARL_TASK_MAX_RECOVERY_ATTEMPTS": "2"}):
            celerytask.run_task({
                "celery_action": CeleryAction.DOMAIN_EXEC_TASK,
                "data": {"task_id": str(tid), "domain": "example.com", "scheduler_id": str(sch_id)},
            })
        after = int(time.time())

        mock_exec.assert_not_called()
        mock_clean_tmp.assert_called_once_with(str(tid))
        self.assertEqual(task_col.docs[tid]["status"], TaskStatus.ERROR)
        self.assertEqual(lease_col.docs["slot_0"]["state"], "free")
        self.assertGreaterEqual(sch_col.docs[sch_id]["next_run_time"], before + 60)
        self.assertLessEqual(sch_col.docs[sch_id]["next_run_time"], after + 65)

        # 并发竞态：若 update_one 时任务已被其他节点收敛为 ERROR/DONE/STOP (modified_count=0)，跳过重复副作用
        race_tid = ObjectId()
        race_sch_id = ObjectId()
        race_sch_col = FakeCollection([{"_id": race_sch_id, "next_run_time": 100}])
        race_syslog_col = FakeCollection()

        class _RacingTaskCol(FakeCollection):
            def update_one(self, query, update, upsert=False):
                return SimpleNamespace(matched_count=0, modified_count=0)

        race_task_col = _RacingTaskCol([{
            "_id": race_tid,
            "status": "port_scan",
            "task_tag": "monitor",
            "celery_id": "cid-race",
            "recovery_attempts": 2,
            "options": {"scheduler_id": str(race_sch_id)},
        }])
        race_current = SimpleNamespace(request=SimpleNamespace(id="cid-race", delivery_info={"redelivered": True}))
        with patch.object(
            celerytask.utils,
            "conn_db",
            side_effect=lambda n: {"task": race_task_col, "scheduler": race_sch_col, "syslog": race_syslog_col}.get(n, FakeCollection()),
        ), patch.object(celerytask.utils, "clean_task_tmp_files") as mock_race_clean, \
             patch.object(celerytask, "current_task", race_current), \
             patch.object(celerytask, "domain_exec") as mock_race_exec, \
             patch.dict(os.environ, {"ARL_TASK_MAX_RECOVERY_ATTEMPTS": "2"}):
            celerytask.run_task({
                "celery_action": CeleryAction.DOMAIN_EXEC_TASK,
                "data": {"task_id": str(race_tid), "domain": "example.com", "scheduler_id": str(race_sch_id)},
            })
        mock_race_exec.assert_not_called()
        mock_race_clean.assert_not_called()
        self.assertEqual(race_sch_col.docs[race_sch_id]["next_run_time"], 100)
        self.assertEqual(race_syslog_col.inserted, [])

    def test_poc_and_add_asset_site_allow_non_terminal_redelivery_and_block_terminal(self):
        from app.tasks import asset_site, poc

        for status, should_run in (("waiting", True), ("poc 2/10", True), ("done", False), ("stop", False), ("error", False)):
            oid = ObjectId()
            col = FakeCollection([{"_id": oid, "status": status}])
            with patch.object(poc.utils, "conn_db", return_value=col), \
                 patch.object(poc, "RiskCruising") as mock_rc:
                poc.run_risk_cruising_task(str(oid))
                self.assertEqual(mock_rc.called, should_run, f"poc status={status}")

            with patch.object(asset_site.utils, "conn_db", return_value=col), \
                 patch.object(asset_site, "AddAssetSiteTask") as mock_as:
                asset_site.run_add_asset_site_task(str(oid))
                self.assertEqual(mock_as.called, should_run, f"asset_site status={status}")

    # ------------------------------------------------------------------
    # 6. start-prod.sh wait_worker_ready probe
    # ------------------------------------------------------------------
    def test_start_prod_wait_worker_ready_success_crash_and_timeout(self):
        script_text = START_PROD.read_text(encoding="utf-8")
        fn_src = _extract_bash_func(script_text, "wait_worker_ready")
        self.assertIn("wait_worker_ready || exit 1", script_text)

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            bin_dir = tmp / "bin"
            bin_dir.mkdir()
            probes = tmp / "probes.txt"
            _write_exec(
                bin_dir / "docker",
                f"""#!/bin/bash
if [ "$1" = "exec" ]; then
    cnt=0
    [ -f {str(probes)!r} ] && cnt=$(cat {str(probes)!r})
    echo $((cnt + 1)) > {str(probes)!r}
    if [ "${{MOCK_PING_SLEEP:-0}}" != "0" ]; then
        sleep "${{MOCK_PING_SLEEP}}"
    fi
    if [ -n "${{MOCK_PING_OK_ON:-}}" ] && [ "$((cnt + 1))" -ge "${{MOCK_PING_OK_ON}}" ]; then
        echo "-> arltask_heavy: OK pong"
        exit 0
    fi
    if [ "${{MOCK_PING_OK:-0}}" = "1" ]; then
        echo "-> arltask_heavy: OK pong"
        exit 0
    fi
    exit 1
elif [ "$1" = "inspect" ]; then
    if [[ "$*" == *"State.Status"* ]]; then
        echo "${{MOCK_WORKER_STATUS:-running}}"
    elif [[ "$*" == *"State.Restarting"* ]]; then
        echo "${{MOCK_WORKER_RESTARTING:-false}}"
    elif [[ "$*" == *"RestartCount"* ]]; then
        echo "${{MOCK_WORKER_RESTARTS:-0}}"
    fi
    exit 0
elif [ "$1" = "logs" ]; then
    echo "Worker error: cannot connect to amqp://rabbitmq:5672"
    exit 0
fi
exit 0
""",
            )

            def _run(extra_env):
                probes.unlink(missing_ok=True)
                env = os.environ.copy()
                env["PATH"] = f"{bin_dir}:{env['PATH']}"
                env.update({
                    "ARL_IMAGE_REGISTRY": "docker.io/owl234",
                    "ARL_IMAGE_TAG": "latest",
                    **extra_env,
                })
                return subprocess.run(
                    ["bash", "-c", f"set -e\n{fn_src}\nwait_worker_ready\n"],
                    env=env, capture_output=True, text=True, timeout=15,
                )

            # 1. Ready immediately
            ok = _run({"MOCK_PING_OK": "1", "ARL_WORKER_READY_TIMEOUT": "10", "ARL_WORKER_READY_INTERVAL": "0"})
            self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
            self.assertEqual(probes.read_text(encoding="utf-8").strip(), "1")

            # 2. Exited container fails fast on attempt 1
            crash = _run({
                "MOCK_PING_OK": "0",
                "MOCK_WORKER_STATUS": "exited",
                "ARL_WORKER_READY_TIMEOUT": "60",
                "ARL_WORKER_READY_INTERVAL": "0",
            })
            self.assertNotEqual(crash.returncode, 0)
            self.assertEqual(probes.read_text(encoding="utf-8").strip(), "1")
            self.assertIn("backup-stable", crash.stdout)
            self.assertIn("cannot connect to amqp", crash.stdout)

            # 3. Running container timing out exits non-zero with RabbitMQ hint
            timeout_res = _run({
                "MOCK_PING_OK": "0",
                "MOCK_WORKER_STATUS": "running",
                "ARL_WORKER_READY_TIMEOUT": "2",
                "ARL_WORKER_READY_INTERVAL": "1",
            })
            self.assertNotEqual(timeout_res.returncode, 0)
            self.assertIn("arl-rabbitmq-prod", timeout_res.stdout)

            # 4. P2-6: Slow docker exec consumes wall-clock SECONDS budget instead of multiplying wait time
            t0 = time.monotonic()
            slow_timeout = _run({
                "MOCK_PING_OK": "0",
                "MOCK_PING_SLEEP": "2",
                "MOCK_WORKER_STATUS": "running",
                "ARL_WORKER_READY_TIMEOUT": "2",
                "ARL_WORKER_READY_INTERVAL": "5",
            })
            elapsed = time.monotonic() - t0
            self.assertNotEqual(slow_timeout.returncode, 0)
            self.assertEqual(probes.read_text(encoding="utf-8").strip(), "1")
            self.assertLess(elapsed, 4.5)

            # 5. Sleeping to remaining deadline (interval == timeout) MUST run a final readiness probe instead of discarding the wait
            final_probe_ok = _run({
                "MOCK_PING_OK": "0",
                "MOCK_PING_OK_ON": "2",
                "MOCK_WORKER_STATUS": "running",
                "ARL_WORKER_READY_TIMEOUT": "1",
                "ARL_WORKER_READY_INTERVAL": "1",
            })
            self.assertEqual(final_probe_ok.returncode, 0, final_probe_ok.stdout + final_probe_ok.stderr)
            self.assertEqual(probes.read_text(encoding="utf-8").strip(), "2")


if __name__ == "__main__":
    unittest.main()
