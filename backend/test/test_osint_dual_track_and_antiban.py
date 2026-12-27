# -*- coding: utf-8 -*-
"""
企业全景测绘双轨解耦（TYC 快轨 + ICP 慢轨）与全出口封禁 10 分钟探活自愈单元测试集。
"""

import ast
import asyncio
import os
import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from bson import ObjectId

_TEST_DIR = os.path.dirname(os.path.abspath(__file__))
_BACKEND_DIR = os.path.dirname(_TEST_DIR)
_OSINT_DIR = os.path.join(_BACKEND_DIR, "osint_service")
for _p in (_OSINT_DIR, _BACKEND_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

try:
    import app.config as _app_cfg
    _app_cfg._config_cache["data"] = {}
    _app_cfg._config_cache["last_update"] = 9999999999
except Exception:
    pass


class _FakeInsertResult:
    def __init__(self, inserted_id=None):
        self.inserted_id = inserted_id


class _FakeUpdateResult:
    def __init__(self, matched_count=1, modified_count=1):
        self.matched_count = matched_count
        self.modified_count = modified_count


class _FakeCursor:
    def __init__(self, docs):
        self._docs = list(docs)

    def sort(self, field, direction=1):
        self._docs.sort(key=lambda d: str(d.get(field) or ""), reverse=(direction < 0))
        return self

    def limit(self, n):
        return _FakeCursor(self._docs[:n])

    def __iter__(self):
        return iter(self._docs)

    async def to_list(self, length=None):
        return list(self._docs if length is None else self._docs[:length])

    def __aiter__(self):
        self._iter = iter(self._docs)
        return self

    async def __anext__(self):
        try:
            return next(self._iter)
        except StopIteration:
            raise StopAsyncIteration


def _match_filter(doc, filt):
    for k, v in (filt or {}).items():
        if k == "$or":
            if not any(_match_filter(doc, sub) for sub in v):
                return False
            continue
        val = doc.get(k)
        if isinstance(v, dict):
            if "$in" in v and val not in v["$in"]:
                return False
            if "$nin" in v and val in v["$nin"]:
                return False
            if "$ne" in v and val == v["$ne"]:
                return False
            if "$exists" in v:
                exists = k in doc
                if bool(v["$exists"]) != exists:
                    return False
        elif val != v:
            return False
    return True


def _apply_update(doc, update):
    for k, v in (update.get("$set") or {}).items():
        if "." in k:
            parts = k.split(".")
            cur = doc
            for part in parts[:-1]:
                if part not in cur or not isinstance(cur[part], dict):
                    cur[part] = {}
                cur = cur[part]
            cur[parts[-1]] = v
        else:
            doc[k] = v
    for k in (update.get("$unset") or {}).keys():
        if "." in k:
            parts = k.split(".")
            cur = doc
            for part in parts[:-1]:
                if not isinstance(cur, dict) or part not in cur:
                    cur = None
                    break
                cur = cur[part]
            if isinstance(cur, dict):
                cur.pop(parts[-1], None)
        else:
            doc.pop(k, None)
    for k, v in (update.get("$addToSet") or {}).items():
        cur_list = doc.get(k)
        if isinstance(cur_list, list) and v not in cur_list:
            cur_list.append(v)


class _FakeAsyncCollection:
    def __init__(self, docs=None):
        self.docs = [dict(d) for d in (docs or [])]

    def find(self, filt=None, projection=None):
        matched = [dict(d) for d in self.docs if _match_filter(d, filt)]
        return _FakeCursor(matched)

    async def find_one(self, filt=None, projection=None):
        for d in self.docs:
            if _match_filter(d, filt):
                return dict(d)
        return None

    async def insert_one(self, doc):
        copy_doc = dict(doc)
        copy_doc.setdefault("_id", ObjectId())
        self.docs.append(copy_doc)
        return _FakeInsertResult(copy_doc["_id"])

    async def insert_many(self, docs, ordered=True):
        ids = []
        for d in docs:
            res = await self.insert_one(d)
            ids.append(res.inserted_id)
        return SimpleNamespace(inserted_ids=ids)

    async def update_one(self, filt, update, upsert=False):
        for d in self.docs:
            if _match_filter(d, filt):
                _apply_update(d, update)
                return _FakeUpdateResult(1, 1)
        if upsert:
            doc = dict(filt or {})
            _apply_update(doc, update)
            doc.setdefault("_id", ObjectId())
            self.docs.append(doc)
            return _FakeUpdateResult(1, 1)
        return _FakeUpdateResult(0, 0)

    async def delete_one(self, filt):
        for i, d in enumerate(self.docs):
            if _match_filter(d, filt):
                self.docs.pop(i)
                return SimpleNamespace(deleted_count=1)
        return SimpleNamespace(deleted_count=0)

    async def delete_many(self, filt):
        kept = [d for d in self.docs if not _match_filter(d, filt)]
        deleted = len(self.docs) - len(kept)
        self.docs = kept
        return SimpleNamespace(deleted_count=deleted)

    async def count_documents(self, filt):
        return sum(1 for d in self.docs if _match_filter(d, filt))


class _FakeSyncCollection:
    def __init__(self, docs=None):
        self.docs = [dict(d) for d in (docs or [])]
        self.indexes = []

    def create_index(self, field, **_kwargs):
        self.indexes.append(field)

    def find(self, filt=None, projection=None):
        return _FakeCursor([dict(d) for d in self.docs if _match_filter(d, filt)])

    def find_one(self, filt=None, projection=None):
        for d in self.docs:
            if _match_filter(d, filt):
                return dict(d)
        return None

    def insert_one(self, doc):
        copy_doc = dict(doc)
        copy_doc.setdefault("_id", ObjectId())
        self.docs.append(copy_doc)
        return _FakeInsertResult(copy_doc["_id"])

    def update_one(self, filt, update, upsert=False):
        for d in self.docs:
            if _match_filter(d, filt):
                _apply_update(d, update)
                return _FakeUpdateResult(1, 1)
        if upsert:
            doc = dict(filt or {})
            _apply_update(doc, update)
            doc.setdefault("_id", ObjectId())
            self.docs.append(doc)
            return _FakeUpdateResult(1, 1)
        return _FakeUpdateResult(0, 0)

    def update_many(self, filt, update):
        matched = 0
        for d in self.docs:
            if _match_filter(d, filt):
                matched += 1
                _apply_update(d, update)
        return _FakeUpdateResult(matched, matched)

    def delete_one(self, filt):
        for i, d in enumerate(self.docs):
            if _match_filter(d, filt):
                self.docs.pop(i)
                return SimpleNamespace(deleted_count=1)
        return SimpleNamespace(deleted_count=0)

    def delete_many(self, filt):
        kept = [d for d in self.docs if not _match_filter(d, filt)]
        deleted = len(self.docs) - len(kept)
        self.docs = kept
        return SimpleNamespace(deleted_count=deleted)


class _FakeDb:
    def __init__(self, cols):
        self._cols = cols

    def __getitem__(self, name):
        return self._cols[name]


class TestProxyPolicyAndScopeIsolation(unittest.TestCase):
    """验证后端 proxy_service 新增策略参数校验与 miit/tyc 作用域冷却隔离。"""

    def setUp(self):
        from app import config as _cfg
        _cfg._config_cache["data"] = {}
        _cfg._config_cache["last_update"] = 9999999999
        _cfg._config_cache["version"] = 1
        self._patches = [
            patch.object(_cfg, "_read_config_version", return_value=1),
            patch.object(_cfg, "bump_system_config_version", return_value=None),
            patch.object(_cfg, "clear_system_config_cache", return_value=None),
        ]
        for p in self._patches:
            p.start()
        from app.services import proxy_service as ps
        self.ps = ps
        self.ps.clear_proxy_local_cache()
        self.sys_col = _FakeSyncCollection()
        p_db = patch.object(self.ps, "_get_conn_db", return_value=lambda _name: self.sys_col)
        p_db.start()
        self._patches.append(p_db)

    def tearDown(self):
        for p in self._patches:
            p.stop()
        self.ps.clear_proxy_local_cache()

    def test_probe_interval_and_max_block_wait_validation(self):
        cfg = self.ps.load_proxy_config(use_cache=False)
        self.assertEqual(cfg["policies"]["osint"]["probe_interval_sec"], 600)
        self.assertEqual(cfg["policies"]["osint"]["max_block_wait_sec"], 86400)

        saved = self.ps.update_proxy_policies({
            "policies": {"osint": {"mode": "direct_only", "probe_interval_sec": 720, "max_block_wait_sec": 0}}
        })
        self.assertEqual(saved["policies"]["osint"]["probe_interval_sec"], 720)
        self.assertEqual(saved["policies"]["osint"]["max_block_wait_sec"], 0)

        with self.assertRaises(ValueError):
            self.ps.update_proxy_policies({"policies": {"osint": {"probe_interval_sec": 10}}})
        with self.assertRaises(ValueError):
            self.ps.update_proxy_policies({"policies": {"osint": {"max_block_wait_sec": 120}}})

    def test_scoped_blocked_exits_do_not_overwrite_each_other(self):
        self.ps.upsert_proxy_node({
            "id": "n1", "name": "Backup-1", "protocol": "http", "host": "192.0.2.10", "port": 8080, "enabled": True
        })
        self.ps.update_proxy_policies({
            "policies": {"osint": {"mode": "failover", "node_ids": ["n1"], "cooldown_sec": 300}}
        })
        self.ps.record_osint_exit_event(None, blocked=True, cooldown_sec=300, reason="创宇盾403", service_scope="miit")
        self.ps.record_osint_exit_event("http://192.0.2.10:8080", blocked=True, cooldown_sec=300, reason="创宇盾403", service_scope="miit")
        self.ps.record_osint_exit_event(None, blocked=True, cooldown_sec=180, reason="TYC419", service_scope="tyc")

        rt_doc = self.sys_col.find_one({"_id": "proxy_runtime_status"})
        blocked_keys = set((rt_doc.get("blocked_exits") or {}).keys())
        self.assertIn("miit:__direct__", blocked_keys)
        self.assertIn("miit:n1", blocked_keys)
        self.assertIn("tyc:__direct__", blocked_keys)

        # miit 全部被封 -> 总体态势应反映 degraded_blocked，且列表中区分作用域
        summary = self.ps.get_proxy_runtime_summary("osint")
        self.assertEqual(summary["state"], "degraded_blocked")
        scopes = {item["service_scope"] for item in summary["blocked_exits"]}
        self.assertEqual(scopes, {"miit", "tyc"})


class TestDualTrackRoutesAndScheduler(unittest.TestCase):
    """验证 icp.py 父子级联停止/done态部分完成续跑、scheduler 增量追补与统一告警推送。"""

    def setUp(self):
        self._cfg_patches = []
        try:
            import app.config as _cfg
            _cfg._config_cache["data"] = {}
            _cfg._config_cache["last_update"] = 9999999999
            _cfg._config_cache["version"] = 1
            for fn_name in ("_read_config_version", "bump_system_config_version", "clear_system_config_cache"):
                if hasattr(_cfg, fn_name):
                    p = patch.object(_cfg, fn_name, return_value=1 if fn_name == "_read_config_version" else None)
                    p.start()
                    self._cfg_patches.append(p)
        except Exception:
            pass

    def tearDown(self):
        for p in getattr(self, "_cfg_patches", []):
            p.stop()

    def _extract_icp_symbols(self, names, cols, recon_calls):
        icp_path = Path(_BACKEND_DIR) / "app" / "routes" / "icp.py"
        src = icp_path.read_text(encoding="utf-8")
        tree = ast.parse(src, filename=str(icp_path))
        wanted = set(names)
        selected = [
            node for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name in wanted
        ]
        mod = ast.Module(body=selected, type_ignores=[])
        ast.fix_missing_locations(mod)

        class _NS:
            @staticmethod
            def route(*_a, **_k):
                return lambda cls: cls

        class _TaskStatus:
            WAITING = "waiting"
            RUNNING = "running"
            DONE = "done"
            STOP = "stop"
            ERROR = "error"

        class _ErrorMsg:
            Success = {"code": 200, "message": "success"}
            NotFoundTask = {"code": 404, "message": "not found"}
            TaskIsRunning = {"code": 409, "message": "running"}
            Error = {"code": 500, "message": "error"}

        def _build_ret(err, data=None):
            ret = dict(err)
            if data is not None:
                ret["data"] = data
            return ret

        env = {
            "bson": SimpleNamespace(ObjectId=ObjectId),
            "ns": _NS(),
            "ARLResource": object,
            "auth": lambda fn: fn,
            "TaskStatus": _TaskStatus,
            "ErrorMsg": _ErrorMsg,
            "build_ret": _build_ret,
            "curr_date": lambda: "2026-12-20 22:50:00",
            "logger": SimpleNamespace(info=lambda *a, **k: None, warning=lambda *a, **k: None, error=lambda *a, **k: None),
            "conn_db": lambda name: cols[name],
            "_request_recon": lambda action, opts: (recon_calls.append((action, opts)) or {"code": 200}),
        }
        exec(compile(mod, str(icp_path), "exec"), env)
        return env

    def test_parent_stop_cascades_to_icp_child_and_resume_allows_done_partial(self):
        parent_id = ObjectId()
        child_id = ObjectId()
        icp_tasks = _FakeSyncCollection([
            {
                "_id": parent_id,
                "name": "示例科技全景测绘",
                "task_type": "tyc",
                "status": "running",
                "icp_child_task_id": str(child_id),
            },
            {
                "_id": child_id,
                "name": "示例科技 · ICP双轨查重",
                "task_type": "icp_enrich",
                "parent_task_id": str(parent_id),
                "status": "running",
                "seed_stream_open": True,
                "seed_companies": [{"gid": "1", "company_name": "示例科技", "status": "pending", "done_dims": []}],
            },
        ])
        cols = {"icp_task": icp_tasks, "asset_scope": _FakeSyncCollection()}
        recon_calls = []
        env = self._extract_icp_symbols(
            ["_stop_single_icp_task", "_build_task_recon_options", "IcpTaskResume"],
            cols,
            recon_calls,
        )

        # 停止父任务 -> 级联封口并停止子任务
        flag, _data = env["_stop_single_icp_task"](str(parent_id))
        self.assertEqual(flag, "stopped")
        child_doc = icp_tasks.find_one({"_id": child_id})
        self.assertEqual(child_doc["status"], "stop")
        self.assertFalse(child_doc["seed_stream_open"])
        stopped_tids = [opts["task_id"] for act, opts in recon_calls if act == "stop"]
        self.assertEqual(stopped_tids, [str(parent_id), str(child_id)])

        # 模拟部分完成的 done 子任务 -> IcpTaskResume 允许从 done 态原位补跑
        icp_tasks.update_one(
            {"_id": child_id},
            {"$set": {"status": "done", "is_partial": True, "partial_reason": "封禁超时", "recon_checkpoint": {"completed": False, "seed_total": 1}}},
        )
        res = env["IcpTaskResume"]().post(str(child_id))
        self.assertEqual(res["code"], 200)
        child_after = icp_tasks.find_one({"_id": child_id})
        self.assertEqual(child_after["status"], "waiting")
        self.assertFalse(child_after["is_partial"])
        self.assertTrue(any(act == "resume" and opts["type"] == "icp_enrich" for act, opts in recon_calls))

    def test_restart_tyc_creates_and_dispatches_linked_icp_enrich_child(self):
        old_id = ObjectId()
        icp_tasks = _FakeSyncCollection([{
            "_id": old_id,
            "name": "示例科技全景测绘",
            "target": "TYC_888",
            "task_type": "tyc",
            "gid": "888",
            "depth": 2,
            "invest_ratio": 50,
            "query_type": ["invest", "web", "app"],
            "enable_icp": True,
            "company_name": "示例科技有限公司",
            "status": "done",
        }])
        cols = {"icp_task": icp_tasks, "asset_scope": _FakeSyncCollection()}
        recon_calls = []
        env = self._extract_icp_symbols(
            ["_extract_enabled_miit_types", "_create_icp_enrich_child_doc", "_dispatch_icp_enrich_child", "_restart_single_icp_task"],
            cols,
            recon_calls,
        )
        fake_tyc_mod = types.SimpleNamespace(TycClient=lambda: SimpleNamespace(gid="g", token="t"))
        with patch.dict(sys.modules, {"app.services.tycClient": fake_tyc_mod}):
            ok, reason, res = env["_restart_single_icp_task"](str(old_id))
        self.assertTrue(ok, reason)
        self.assertTrue(res.get("icp_child_task_id"))
        self.assertEqual(len(icp_tasks.docs), 3)
        dispatched_types = [opts.get("type") for act, opts in recon_calls if act == "start"]
        self.assertEqual(dispatched_types, ["tyc", "icp_enrich"])

    def test_scheduler_skips_partial_auto_group_runs_incremental_sync_and_pushes_egress_alert(self):
        from app import scheduler as sched_mod

        t_partial = ObjectId()
        t_inc = ObjectId()
        t_alert = ObjectId()
        tasks_col = _FakeSyncCollection([
            {
                "_id": t_partial,
                "name": "部分完成任务",
                "status": "done",
                "auto_group": True,
                "is_partial": True,
                "task_type": "icp",
            },
            {
                "_id": t_inc,
                "name": "主任务增量追补",
                "status": "done",
                "auto_group": True,
                "auto_group_claimed": True,
                "synced_scope_id": str(ObjectId()),
                "icp_enrich_sync_pending": True,
                "task_type": "tyc",
            },
            {
                "_id": t_alert,
                "name": "封禁告警任务",
                "status": "running",
                "egress_alert_pending": {
                    "event": "wait_started",
                    "scope": "miit",
                    "reason": "创宇盾 403",
                    "probe_interval_sec": 600,
                    "max_wait_sec": 86400,
                    "wait_rounds": 1,
                },
            },
        ])
        assets_col = _FakeSyncCollection([
            {"_id": ObjectId(), "task_id": str(t_inc), "query_type": "web", "domain": "new-from-icp.example.com"}
        ])
        cols = {"icp_task": tasks_col, "icp_asset": assets_col}

        sync_calls = []
        push_calls = []

        def fake_perform_sync(tid, payload):
            sync_calls.append((tid, payload))
            return True, {"code": 200}, {"insert_count": 1, "scope_id": payload.get("scope_id", "")}

        def fake_unified_push(ptype, title, content, html_content=None):
            push_calls.append((ptype, title, content))
            return True

        with patch.object(sched_mod, "conn", side_effect=lambda name: cols[name]), \
             patch("app.routes.icp.perform_icp_sync", side_effect=fake_perform_sync), \
             patch("app.utils.push.unified_push", side_effect=fake_unified_push):
            cnt = sched_mod.icp_auto_group_scheduler()
            self.assertEqual(cnt, 1)
            # is_partial=True 任务绝不能被自动建组消费
            self.assertFalse(tasks_col.find_one({"_id": t_partial}).get("auto_group_claimed", False))
            # icp_enrich_sync_pending 任务应触发增量同步进已有资产组
            self.assertEqual(len(sync_calls), 1)
            self.assertEqual(sync_calls[0][0], str(t_inc))
            self.assertEqual(sync_calls[0][1]["mode"], "existing")
            self.assertIn("new-from-icp.example.com", sync_calls[0][1]["selected_domains"])

            # 告警推送仅发一次且原子清空 egress_alert_pending
            sent1 = sched_mod.osint_egress_alert_scheduler()
            sent2 = sched_mod.osint_egress_alert_scheduler()
            self.assertEqual(sent1, 1)
            self.assertEqual(sent2, 0)
            self.assertEqual(push_calls[0][0], "osint_egress_alert")
            self.assertIn("10 分钟", push_calls[0][2])

    def test_arlupdate_migration_backfills_osint_config_and_push_option(self):
        from app.utils import arlupdate
        from app import config as app_cfg
        sys_col = _FakeSyncCollection([
            {"_id": "proxy_config", "policies": {"osint": {"mode": "failover", "cooldown_sec": 300}}},
            {"_id": "general_config", "push_options": ["task_complete"]},
        ])
        icp_col = _FakeSyncCollection()
        cols = {"system_config": sys_col, "icp_task": icp_col}
        with patch.object(arlupdate, "conn_db", side_effect=lambda name: cols[name]), \
             patch.object(app_cfg, "bump_system_config_version", return_value=None), \
             patch.object(app_cfg, "clear_system_config_cache", return_value=None):
            arlupdate.migrate_osint_dual_track_and_egress_config()
            p_doc = sys_col.find_one({"_id": "proxy_config"})
            self.assertEqual(p_doc["policies"]["osint"]["probe_interval_sec"], 600)
            self.assertEqual(p_doc["policies"]["osint"]["max_block_wait_sec"], 86400)
            g_doc = sys_col.find_one({"_id": "general_config"})
            self.assertIn("osint_egress_alert", g_doc["push_options"])
            self.assertIn("parent_task_id", icp_col.indexes)

            # 管理员手动关闭后再次运行迁移，不得复活该订阅项
            sys_col.update_one({"_id": "general_config"}, {"$set": {"push_options": ["task_complete"]}})
            arlupdate.migrate_osint_dual_track_and_egress_config()
            self.assertNotIn("osint_egress_alert", sys_col.find_one({"_id": "general_config"})["push_options"])


try:
    import aiohttp  # noqa: F401
    import motor  # noqa: F401
    _HAS_OSINT_DEPS = True
except ImportError:
    _HAS_OSINT_DEPS = False


@unittest.skipUnless(_HAS_OSINT_DEPS, "aiohttp/motor not installed in current python env")
class TestOsintDualTrackEngineAndProbing(unittest.TestCase):
    """验证 osint-service 双轨并发、10 分钟探活/热重载唤醒、分页精确续跑与 TYC 防硬撞。"""

    def test_lane_semaphores_isolate_tyc_and_icp_tracks(self):
        from routes.recon_routes import _resolve_lane_semaphore_name
        self.assertEqual(_resolve_lane_semaphore_name({"type": "tyc"}), "tyc_task")
        self.assertEqual(_resolve_lane_semaphore_name({"type": "icp"}), "icp_task")
        self.assertEqual(_resolve_lane_semaphore_name({"type": "icp_enrich"}), "icp_task")
        self.assertEqual(_resolve_lane_semaphore_name({"type": "tyc", "action": "backfill_details"}), "icp_task")

    def test_proxy_router_traverses_all_bound_nodes_and_hot_reloads(self):
        from proxy_router import OsintProxyRouter, DIRECT_EXIT_ID

        async def run():
            sys_col = _FakeAsyncCollection([
                {
                    "_id": "proxy_config",
                    "nodes": [
                        {"id": f"n{i}", "name": f"Node-{i}", "protocol": "http", "host": f"192.0.2.{10+i}", "port": 8080, "enabled": True}
                        for i in range(1, 5)
                    ],
                    "policies": {
                        "osint": {
                            "mode": "failover",
                            "node_ids": ["n1", "n2", "n3", "n4"],
                            "cooldown_sec": 300,
                            "probe_interval_sec": 600,
                            "max_block_wait_sec": 86400,
                        }
                    },
                }
            ])
            fake_db = _FakeDb({"system_config": sys_col})
            router = OsintProxyRouter(db=fake_db, service_scope="miit")
            await router.sync_from_db(fake_db)
            # 无隐式 max_failovers=2 截断：应返回直连 + 全部 4 台备机共 5 个候选
            cands = router.get_candidates()
            self.assertEqual([c.exit_id for c in cands], [DIRECT_EXIT_ID, "n1", "n2", "n3", "n4"])

            # 全部 5 个出口封禁后，新增第 5 台健康节点 -> reload_config_from_db 立即唤醒识别新节点
            for cid in [DIRECT_EXIT_ID, "n1", "n2", "n3", "n4"]:
                router.mark_exit_blocked(cid, reason="403")
            await router.persist_runtime_status()
            self.assertTrue(router.is_all_exits_blocked())

            p_doc = await sys_col.find_one({"_id": "proxy_config"})
            p_doc["nodes"].append({"id": "n5", "name": "Node-5", "protocol": "http", "host": "192.0.2.55", "port": 8080, "enabled": True})
            p_doc["policies"]["osint"]["node_ids"].append("n5")
            await sys_col.update_one({"_id": "proxy_config"}, {"$set": {"nodes": p_doc["nodes"], "policies": p_doc["policies"]}})

            recovered = await router.reload_config_from_db(fake_db)
            self.assertTrue(recovered)
            self.assertEqual([c.exit_id for c in router.get_candidates()], ["n5"])

        asyncio.run(run())

    def test_tyc_all_exits_blocked_does_not_hammer_blocked_exits(self):
        from proxy_router import OsintProxyRouter, DIRECT_EXIT_ID
        from clients.tyc_async import AsyncTycClient, TycAllExitsBlockedError

        async def run():
            router = OsintProxyRouter(
                bundle={
                    "policy": {"mode": "failover", "cooldown_sec": 300},
                    "nodes": [{"id": "n1", "name": "B1", "protocol": "http", "proxy_url": "http://192.0.2.21:8080"}],
                },
                service_scope="tyc",
            )
            router.mark_exit_blocked(DIRECT_EXIT_ID, reason="419")
            router.mark_exit_blocked("n1", reason="403")
            client = AsyncTycClient("gid", "tok", proxy_router=router)
            self.assertEqual(client._get_candidates(), [])
            with patch("asyncio.sleep", return_value=None):
                with self.assertRaises(TycAllExitsBlockedError):
                    await client._request("GET", "/cloud-company-background/test")

        asyncio.run(run())

    def test_decoupled_tyc_fast_track_and_icp_slow_track_backfill_after_parent_done(self):
        import ymicp
        from clients import job_runner, tyc_async

        async def run():
            parent_id = ObjectId()
            child_id = ObjectId()
            tasks_col = _FakeAsyncCollection([
                {
                    "_id": parent_id,
                    "name": "示例科技全景测绘",
                    "company_name": "示例科技有限公司",
                    "task_type": "tyc",
                    "status": "waiting",
                    "auto_group": True,
                    "icp_child_task_id": str(child_id),
                },
                {
                    "_id": child_id,
                    "name": "示例科技 · ICP双轨查重",
                    "task_type": "icp_enrich",
                    "parent_task_id": str(parent_id),
                    "status": "waiting",
                    "seed_stream_open": True,
                    "seed_companies": [],
                    "query_type": ["web"],
                },
            ])
            assets_col = _FakeAsyncCollection()
            syslog_col = _FakeAsyncCollection()
            sys_col = _FakeAsyncCollection([
                {"_id": "proxy_config", "nodes": [], "policies": {"osint": {"mode": "direct_only", "cooldown_sec": 300, "probe_interval_sec": 60, "max_block_wait_sec": 300}}}
            ])
            fake_db = _FakeDb({
                "icp_task": tasks_col,
                "icp_asset": assets_col,
                "syslog": syslog_col,
                "asset_scope": _FakeAsyncCollection(),
                "system_config": sys_col,
            })

            async def _no_sleep(*_a, **_k):
                return None

            async def fake_web(_gid):
                return [{"domain": "tyc-only.example.com", "ym": "tyc-only.example.com"}]

            # 1. 先跑天眼查快轨：不调用 MIIT，跑完立即 done 并投喂种子、封口种子流
            with patch.object(job_runner, "db", fake_db), \
                 patch.object(job_runner.asyncio, "sleep", side_effect=_no_sleep), \
                 patch.object(tyc_async.AsyncTycClient, "get_icp_record_list", side_effect=fake_web):
                await job_runner.run_tyc_job({
                    "task_id": str(parent_id),
                    "gid": "G100",
                    "depth": 1,
                    "query_type": ["web"],
                    "enable_icp": True,
                    "icp_child_task_id": str(child_id),
                    "company_name": "示例科技有限公司",
                    "tyc_id": "id",
                    "tyc_token": "tok",
                })

            parent_after_tyc = await tasks_col.find_one({"_id": parent_id})
            child_after_tyc = await tasks_col.find_one({"_id": child_id})
            self.assertEqual(parent_after_tyc["status"], "done")
            self.assertFalse(child_after_tyc["seed_stream_open"])
            self.assertEqual(len(child_after_tyc["seed_companies"]), 1)
            self.assertEqual(child_after_tyc["seed_companies"][0]["company_name"], "示例科技有限公司")

            # 2. 此时父任务已是 done 态，运行独立 ICP 慢轨：应正常将漏网域名回填到父任务资产池并置位增量追补
            client_icp = ymicp.beian()

            async def fake_query_page(name, sp, page_num, page_size, proxy=""):
                return True, {
                    "code": 200,
                    "success": True,
                    "params": {
                        "total": 2,
                        "pages": 1,
                        "list": [
                            {"domain": "tyc-only.example.com", "unitName": name, "serviceLicence": "粤ICP备1号"},
                            {"domain": "icp-extra.example.com", "unitName": name, "serviceLicence": "粤ICP备2号"},
                        ],
                    },
                }, None

            with patch.object(job_runner, "db", fake_db), \
                 patch.object(job_runner.asyncio, "sleep", side_effect=_no_sleep), \
                 patch.object(ymicp.asyncio, "sleep", side_effect=_no_sleep), \
                 patch.object(ymicp, "beian", return_value=client_icp), \
                 patch.object(client_icp, "_query_beian_page", side_effect=fake_query_page):
                await job_runner.run_icp_enrich_job({
                    "task_id": str(child_id),
                    "parent_task_id": str(parent_id),
                    "query_type": ["web"],
                })

            child_done = await tasks_col.find_one({"_id": child_id})
            parent_final = await tasks_col.find_one({"_id": parent_id})
            self.assertEqual(child_done["status"], "done")
            self.assertFalse(child_done.get("is_partial"))
            self.assertEqual(child_done["statistic"]["seed_done"], 1)
            self.assertEqual(child_done["statistic"]["new_cnt"], 1)
            self.assertEqual(child_done["statistic"]["merged_cnt"], 1)
            # 父任务资产池合并去重后共 2 条，且触发了 auto_group 增量追补标记
            parent_assets = await assets_col.find({"task_id": str(parent_id)}).to_list(length=100)
            self.assertEqual(sorted(a["domain"] for a in parent_assets), ["icp-extra.example.com", "tyc-only.example.com"])
            self.assertEqual(parent_final["statistic"]["web_cnt"], 2)
            self.assertTrue(parent_final.get("icp_enrich_sync_pending"))

        asyncio.run(run())

    def test_egress_wait_timeout_marks_done_partial_and_resumes_from_truncated_page(self):
        import ymicp
        from clients import job_runner

        async def run():
            tid = ObjectId()
            tasks_col = _FakeAsyncCollection([
                {"_id": tid, "name": "分页封禁测试", "target": "测试有限公司", "task_type": "icp", "status": "waiting"}
            ])
            assets_col = _FakeAsyncCollection()
            syslog_col = _FakeAsyncCollection()
            sys_col = _FakeAsyncCollection([
                {"_id": "proxy_config", "nodes": [], "policies": {"osint": {"mode": "direct_only", "cooldown_sec": 300, "probe_interval_sec": 60, "max_block_wait_sec": 300}}}
            ])
            fake_db = _FakeDb({
                "icp_task": tasks_col,
                "icp_asset": assets_col,
                "syslog": syslog_col,
                "asset_scope": _FakeAsyncCollection(),
                "system_config": sys_col,
            })

            async def _no_sleep(*_a, **_k):
                return None

            client_icp = ymicp.beian()
            queried_pages = []

            async def fake_query_page(name, sp, page_num, page_size, proxy=""):
                queried_pages.append(page_num)
                if page_num == 1:
                    return True, {
                        "code": 200, "success": True,
                        "params": {"total": 52, "pages": 2, "list": [{"domain": "p1.example.com", "unitName": name}]},
                    }, None
                # 第 2 页命中全局封禁
                client_icp.proxy_router.mark_exit_blocked("__direct__", reason="创宇盾403")
                client_icp._waf_trip("列表查询")
                return False, "当前访问已被创宇盾拦截", None

            async def fake_wait_timeout(self_tracker, scene, reason=""):
                self_tracker.timed_out = True
                await self_tracker._emit_alert_event("wait_timeout", reason)
                return False

            with patch.object(job_runner, "db", fake_db), \
                 patch.object(job_runner.asyncio, "sleep", side_effect=_no_sleep), \
                 patch.object(ymicp.asyncio, "sleep", side_effect=_no_sleep), \
                 patch.object(ymicp, "beian", return_value=client_icp), \
                 patch.object(client_icp, "_query_beian_page", side_effect=fake_query_page), \
                 patch.object(job_runner._EgressWaitTracker, "wait_until_ready", fake_wait_timeout):
                await job_runner.run_icp_job({"task_id": str(tid), "target": "测试有限公司", "query_type": ["web"]})

            doc_after_p1 = await tasks_col.find_one({"_id": tid})
            # 已有第 1 页资产 -> 终态 done + is_partial=True + 页级断点 next_page=2 + 告警事件
            self.assertEqual(doc_after_p1["status"], "done")
            self.assertTrue(doc_after_p1["is_partial"])
            self.assertFalse(doc_after_p1["recon_checkpoint"]["completed"])
            self.assertEqual(doc_after_p1["recon_checkpoint"]["partial_pages"]["web"]["next_page"], 2)
            self.assertEqual(doc_after_p1["egress_alert_pending"]["event"], "wait_timeout")

            # 第二阶段：解封后从 done + is_partial 原位补跑 -> 直接从第 2 页开始，不删第 1 页资产！
            queried_pages.clear()
            client_icp2 = ymicp.beian()

            async def fake_query_page_resume(name, sp, page_num, page_size, proxy=""):
                queried_pages.append(page_num)
                return True, {
                    "code": 200, "success": True,
                    "params": {"total": 52, "pages": 2, "list": [{"domain": "p2.example.com", "unitName": name}]},
                }, None

            with patch.object(job_runner, "db", fake_db), \
                 patch.object(job_runner.asyncio, "sleep", side_effect=_no_sleep), \
                 patch.object(ymicp.asyncio, "sleep", side_effect=_no_sleep), \
                 patch.object(ymicp, "beian", return_value=client_icp2), \
                 patch.object(client_icp2, "_query_beian_page", side_effect=fake_query_page_resume):
                await job_runner.run_icp_job({"task_id": str(tid), "target": "测试有限公司", "query_type": ["web"], "resume": True})

            self.assertEqual(queried_pages, [2])
            doc_final = await tasks_col.find_one({"_id": tid})
            self.assertEqual(doc_final["status"], "done")
            self.assertFalse(doc_final["is_partial"])
            self.assertTrue(doc_final["recon_checkpoint"]["completed"])
            final_assets = await assets_col.find({"task_id": str(tid)}).to_list(length=100)
            self.assertEqual(sorted(a["domain"] for a in final_assets), ["p1.example.com", "p2.example.com"])

        asyncio.run(run())

    def test_egress_wait_tracker_hot_reload_and_periodic_probe_wakeups(self):
        from clients import job_runner
        from proxy_router import OsintProxyRouter, DIRECT_EXIT_ID

        async def run():
            # Case A: 挂起期间管理员新增代理节点 -> 下一轮 5s 轮询立即热重载唤醒
            tid1 = ObjectId()
            tasks_col = _FakeAsyncCollection([{"_id": tid1, "status": "running", "name": "热重载任务"}])
            sys_col = _FakeAsyncCollection([{
                "_id": "proxy_config",
                "nodes": [],
                "policies": {"osint": {"mode": "failover", "node_ids": [], "cooldown_sec": 300, "probe_interval_sec": 600, "max_block_wait_sec": 86400}},
            }])
            fake_db = _FakeDb({"icp_task": tasks_col, "system_config": sys_col, "syslog": _FakeAsyncCollection()})
            router = OsintProxyRouter(db=fake_db, service_scope="miit")
            await router.sync_from_db(fake_db)
            router.mark_exit_blocked(DIRECT_EXIT_ID, reason="创宇盾403")
            await router.persist_runtime_status()

            tracker = job_runner._EgressWaitTracker(str(tid1), router, "miit", poll_interval_sec=0.05)

            async def _inject_new_proxy():
                await asyncio.sleep(0.08)
                # 确认挂起期间已落库 egress_wait_state 与 wait_started 告警事件
                t_now = await tasks_col.find_one({"_id": tid1})
                self.assertTrue((t_now.get("egress_wait_state") or {}).get("waiting"))
                self.assertEqual((t_now.get("egress_alert_pending") or {}).get("event"), "wait_started")
                await sys_col.update_one(
                    {"_id": "proxy_config"},
                    {"$set": {
                        "nodes": [{"id": "new1", "name": "NewProxy", "protocol": "http", "host": "192.0.2.99", "port": 8080, "enabled": True}],
                        "policies.osint.node_ids": ["new1"],
                    }},
                )

            with patch.object(job_runner, "db", fake_db):
                injector = asyncio.create_task(_inject_new_proxy())
                recovered = await tracker.wait_until_ready("web查询", "创宇盾403")
                await injector

            self.assertTrue(recovered)
            self.assertFalse(tracker.timed_out)
            self.assertEqual([c.exit_id for c in router.get_candidates()], ["new1"])
            t_after = await tasks_col.find_one({"_id": tid1})
            self.assertNotIn("egress_wait_state", t_after)

            # Case B: 无新增代理时到达周期探活点 -> 释放出口进入单探针探测
            tid2 = ObjectId()
            tasks_col2 = _FakeAsyncCollection([{"_id": tid2, "status": "running", "name": "周期探活任务"}])
            sys_col2 = _FakeAsyncCollection([{
                "_id": "proxy_config",
                "nodes": [],
                "policies": {"osint": {"mode": "direct_only", "node_ids": [], "cooldown_sec": 300, "probe_interval_sec": 60, "max_block_wait_sec": 86400}},
            }])
            fake_db2 = _FakeDb({"icp_task": tasks_col2, "system_config": sys_col2, "syslog": _FakeAsyncCollection()})
            router2 = OsintProxyRouter(db=fake_db2, service_scope="miit")
            await router2.sync_from_db(fake_db2)
            router2.mark_exit_blocked(DIRECT_EXIT_ID, reason="创宇盾403")
            await router2.persist_runtime_status()
            tracker2 = job_runner._EgressWaitTracker(str(tid2), router2, "miit", poll_interval_sec=0.05)

            with patch.object(job_runner, "db", fake_db2), \
                 patch.object(router2, "compute_probe_wait_sec", return_value=0.06):
                recovered2 = await tracker2.wait_until_ready("app查询", "创宇盾403")

            self.assertTrue(recovered2)
            self.assertFalse(router2.is_all_exits_blocked())

        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
