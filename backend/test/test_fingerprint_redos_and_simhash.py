import json
import os
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import mongomock
from bson import ObjectId

BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
XING_DIR = os.path.join(BACKEND_DIR, 'ARL-NPoC')
for p in (BACKEND_DIR, XING_DIR):
    if os.path.isdir(p) and p not in sys.path:
        sys.path.insert(0, p)

# 单元测试导入期绕过全局配置与异步日志线程对远端 Mongo 的连接探测
import app.config as app_config
app_config._config_cache["data"] = {}
app_config._config_cache["last_update"] = 9999999999
app_config._read_config_version = lambda: None

from app import utils
utils.MongoSyslogHandler.emit = lambda self, record: None
utils.MongoSyslogHandler._flush_on_exit = classmethod(lambda cls: None)

from app.config import Config
from app.services import expr, fingerprint_cache
from app.services.fingerprint import FingerPrint
from app.services.fingerprint_cache import FingerPrintCache
from app.utils import arlupdate
from app.utils.simhash_helper import (
    SIMHASH_LEGACY_MAX_CHARS,
    compute_body_simhash,
    compute_full_body_simhash,
)
from app import scheduler as scheduler_mod


class TestFingerprintRedosDefense(unittest.TestCase):
    def test_regex_engine_and_per_match_timeout_on_catastrophic_custom_rule(self):
        self.assertTrue(
            expr.HAS_REGEX_TIMEOUT,
            "Test environment should have 'regex' installed to verify hard timeout",
        )
        # 经典 O(L^3) 自定义恶意正则，即使未经过规则清洗，也必须在毫秒级预算内硬中断
        evil_pat = r"/ruxitagentjs_(?:.+)_(?:.+)\.js"
        payload = "/ruxitagentjs_" * 3000

        t0 = time.perf_counter()
        with expr.regex_budget_scope(budget_seconds=0.5, per_match_timeout=0.05) as budget:
            budget.current_rule = "CustomEvilRule"
            matched = expr.safe_regex_match(evil_pat, payload)
        elapsed = time.perf_counter() - t0

        self.assertFalse(matched)
        self.assertLess(elapsed, 0.35)
        self.assertEqual(budget.timeout_count, 1)
        self.assertIn("CustomEvilRule", budget.timed_out_rules)

    def test_site_regex_budget_circuit_breaker(self):
        evil_pat = r"/ruxitagentjs_(?:.+)_(?:.+)\.js"
        payload = "/ruxitagentjs_" * 3000

        with expr.regex_budget_scope(budget_seconds=0.08, per_match_timeout=0.05) as budget:
            for i in range(10):
                budget.current_rule = f"Rule-{i}"
                expr.safe_regex_match(evil_pat, payload)
            self.assertTrue(budget.exhausted)
            # 熔断后不应执行完 10 次超时，最多触发 2~3 次即截停
            self.assertLessEqual(budget.timeout_count, 3)

    def test_head_tail_window_preserves_head_and_footer_fingerprints(self):
        head_part = '<html><head><meta name="generator" content="HeadApp 1.0"></head><body>'
        middle_noise = "x" * (800 * 1024)
        tail_part = '<script src="/footer/special-tail-sdk.min.js"></script></body></html>'
        big_body = head_part + middle_noise + tail_part

        sliced = expr.slice_regex_text(big_body)
        self.assertEqual(
            len(sliced),
            expr.REGEX_BODY_HEAD_CHARS + 1 + expr.REGEX_BODY_TAIL_CHARS,
        )
        self.assertTrue(expr.safe_regex_match(r"HeadApp\s+1\.0", big_body))
        self.assertTrue(expr.safe_regex_match(r"special-tail-sdk\.min\.js", big_body))

    def test_boolean_short_circuit_skips_rhs_regex(self):
        calls = []
        orig_match = expr.safe_regex_match

        def spy_regex(pat, txt):
            calls.append(pat)
            return orig_match(pat, txt)

        with patch.dict(expr.operators, {"~=": spy_regex, "~": spy_regex}):
            res_and = expr.evaluate(
                'body="aniview.com/" && body~="/never-called-regex\\d+"',
                {"body": "plain page without keyword", "header": "", "title": "", "icon_hash": ""},
            )
            self.assertFalse(res_and)
            self.assertEqual(calls, [])

            res_or = expr.evaluate(
                'body="present-token" || body~="/never-called-regex\\d+"',
                {"body": "page has present-token here", "header": "", "title": "", "icon_hash": ""},
            )
            self.assertTrue(res_or)
            self.assertEqual(calls, [])

    def test_required_literal_extraction_and_mixed_or_safety(self):
        # 1. 复合含 != 规则仍可安全提取正向必现字面量并走 AC 短路
        fp_aniview = FingerPrint("Aniview Ad Server", 'body="aniview.com/" && body!="player.aniview.com/"')
        fp_aniview.build_parsed()
        self.assertFalse(fp_aniview.has_not_or_regex)
        self.assertEqual(fp_aniview.literals["body"], {"aniview.com/"})

        # 2. 正则规则提取必现锚点进入 AC 短路，且优先选择产品特征词而非 HTML 通用骨架（如 `<div class=`）
        fp_dyn = FingerPrint("Dynatrace RUM", 'body~="/ruxitagentjs_[^\\"\'<>\\s_]{1,64}_[^\\"\'<>\\s]{1,64}\\.js"')
        fp_dyn.build_parsed()
        self.assertFalse(fp_dyn.has_not_or_regex)
        self.assertIn("/ruxitagentjs_", fp_dyn.literals["body"])

        fp_gf = FingerPrint("Gravity Forms", 'body="<div class=(?:\\"|\')[>]*gform_body"')
        fp_gf.build_parsed()
        self.assertFalse(fp_gf.has_not_or_regex)
        self.assertEqual(fp_gf.literals["body"], {"gform_body"})

        fp_solo = FingerPrint("Solodev", 'body="<div class=[\\"\']dynamicdiv[\\"\'] id=[\\"\']dd\\.\\d\\.\\d(?:\\.\\d)?[\\"\']>"')
        fp_solo.build_parsed()
        self.assertFalse(fp_solo.has_not_or_regex)
        self.assertEqual(fp_solo.literals["body"], {"dynamicdiv"})

        # 3. 混合 icon_hash 的 OR 规则绝不误短路，防止漏报纯 favicon 命中
        fp_mixed = FingerPrint("MixedIcon", 'body="rare-token" || icon_hash="123456789"')
        fp_mixed.build_parsed()
        self.assertTrue(fp_mixed.has_not_or_regex)
        self.assertTrue(
            fp_mixed.identify({"body": "", "header": "", "title": "", "icon_hash": "123456789"})
        )

    def test_regex_indicator_does_not_mispromote_windows_paths_and_rejects_invalid_regex(self):
        pre = expr.preprocess_expression('body="\\webapps\\geoserver"')
        self.assertNotIn("~=", pre)

        ok, err = expr.check_expression_with_error('body~="[unclosed-group"')
        self.assertFalse(ok)
        self.assertIn("Invalid regex pattern", str(err))

    def test_all_builtin_webapp_rules_fast_on_large_single_line_html(self):
        webapp_path = os.path.join(BACKEND_DIR, "app", "dicts", "webapp.json")
        with open(webapp_path, "r", encoding="utf-8") as f:
            rules = json.load(f)

        # 验证所有 26 条修复规则均与 webapp.json 一致且可正常解析
        for name, (_legacy, expected_new) in arlupdate.REDOS_REMEDIATION_RULES.items():
            self.assertEqual(rules[name]["fofa_rule"], expected_new)
            ok, err = expr.check_expression_with_error(expected_new)
            self.assertTrue(ok, f"Rule {name} failed validation: {err}")

        # 端到端构造 1.25 MB 超长无命中单行正文，运行全部 26 条修复规则 + 缓存流水线
        single_line_html = (
            '<div class="card" data-id="12345"><span>hello world /assets/app.js</span></div>' * 16000
        )
        self.assertGreater(len(single_line_html), 1_200_000)

        client = mongomock.MongoClient()
        db = client["arl_redos_e2e"]
        cache = FingerPrintCache()
        db["fingerprint"].insert_many(
            [{"name": name, "human_rule": rules[name]["fofa_rule"]} for name in arlupdate.REDOS_REMEDIATION_RULES]
        )
        db["system_config"].insert_one({"_id": "fingerprint_initialized_v1", "initialized": True})

        with (
            patch.object(fingerprint_cache, "conn_db", side_effect=lambda c, db_name=None: db[c]),
            patch.object(fingerprint_cache, "finger_db_cache", cache),
        ):
            t0 = time.perf_counter()
            hits = fingerprint_cache.finger_db_identify(
                {"body": single_line_html, "header": "server: nginx", "title": "Home", "icon_hash": "0"}
            )
            elapsed = time.perf_counter() - t0

        self.assertEqual(hits, [])
        self.assertLess(elapsed, 1.0, f"1.25MB single-line scan took too long: {elapsed:.3f}s")


class TestArlUpdateRedosMigration(unittest.TestCase):
    def setUp(self):
        self.client = mongomock.MongoClient()
        self.db = self.client["arl_mig_test"]
        self._tmp = tempfile.TemporaryDirectory()
        self.webapp_path = os.path.join(self._tmp.name, "webapp.json")
        self.cache = FingerPrintCache()
        with open(self.webapp_path, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "Aniview Ad Server": {
                        "fofa_rule": arlupdate.REDOS_REMEDIATION_RULES["Aniview Ad Server"][1]
                    },
                    "Dynatrace RUM": {
                        "fofa_rule": arlupdate.REDOS_REMEDIATION_RULES["Dynatrace RUM"][1]
                    },
                    "MindBody": {
                        "fofa_rule": arlupdate.REDOS_REMEDIATION_RULES["MindBody"][1]
                    },
                },
                f,
                ensure_ascii=False,
            )

    def tearDown(self):
        self._tmp.cleanup()

    def test_smooth_remediation_updates_legacy_preserves_custom_and_respects_deleted(self):
        legacy_aniview = arlupdate.REDOS_REMEDIATION_RULES["Aniview Ad Server"][0][0]
        new_aniview = arlupdate.REDOS_REMEDIATION_RULES["Aniview Ad Server"][1]
        custom_dynatrace = 'body="my-custom-dynatrace-marker"'

        self.db["system_config"].insert_one({"_id": "fingerprint_initialized_v1", "initialized": True})
        self.db["fingerprint"].insert_many([
            {"name": "Aniview Ad Server", "human_rule": legacy_aniview},
            {"name": "Dynatrace RUM", "human_rule": custom_dynatrace},
        ])
        # MindBody 被用户主动删除，不得复活
        self.db["fingerprint_deleted"].insert_one({"name": "MindBody"})

        with (
            patch.object(Config, "web_app_rule", self.webapp_path),
            patch.object(arlupdate, "conn_db", side_effect=lambda c, db_name=None: self.db[c]),
            patch.object(fingerprint_cache, "conn_db", side_effect=lambda c, db_name=None: self.db[c]),
            patch.object(fingerprint_cache, "finger_db_cache", self.cache),
            patch.object(arlupdate, "finger_db_cache", self.cache, create=True),
        ):
            arlupdate.fingerprint_info_update()
            # 二次调用需保持幂等
            arlupdate.fingerprint_info_update()

        aniview_doc = self.db["fingerprint"].find_one({"name": "Aniview Ad Server"})
        dyn_doc = self.db["fingerprint"].find_one({"name": "Dynatrace RUM"})
        mind_doc = self.db["fingerprint"].find_one({"name": "MindBody"})

        self.assertEqual(aniview_doc["human_rule"], new_aniview)
        self.assertEqual(dyn_doc["human_rule"], custom_dynatrace)
        self.assertIsNone(mind_doc)


class TestFullBodySimhash(unittest.TestCase):
    def test_large_page_detects_middle_body_changes_without_truncation(self):
        header = "<header>" + ("<nav>首页 产品 服务 解决方案 关于我们</nav>" * 4000) + "</header>"
        footer = "<footer>" + ("<p>Copyright 2026 Enterprise Corp All Rights Reserved</p>" * 4000) + "</footer>"
        mid_a = "<main>" + ("<article><h2>公告</h2><p>系统正常运营，资产测绘服务稳定。</p></article>" * 3000) + "</main>"
        mid_b = "<main>" + ("<article><h2>维护升级</h2><p>核心网关迁移完成，开启新版告警引擎。</p></article>" * 3000) + "</main>"

        page_a1 = header + mid_a + "<span>ts=1700000001</span>" + footer
        page_a2 = header + mid_a + "<span>ts=1700009999</span>" + footer
        page_b = header + mid_b + "<span>ts=1700000001</span>" + footer

        self.assertGreater(len(page_a1), SIMHASH_LEGACY_MAX_CHARS)

        h_a1 = int(compute_body_simhash(page_a1))
        h_a2 = int(compute_body_simhash(page_a2))
        h_b = int(compute_body_simhash(page_b))

        self.assertGreater(h_a1, 0)
        # 仅时间戳抖动：汉明距离 <= 3
        self.assertLessEqual(bin(h_a1 ^ h_a2).count("1"), 3)
        # 头尾完全相同、仅中间业务正文改版：汉明距离 > 3（证明未截断中间正文）
        self.assertGreater(bin(h_a1 ^ h_b).count("1"), 3)

    def test_large_3_74mb_page_performance_budget(self):
        unit = '<div class="item" data-id="998877"><span>Enterprise portal content 2026</span></div>'
        big_text = (unit * (3_740_000 // len(unit) + 1))[:3_740_000]
        t0 = time.perf_counter()
        val = compute_body_simhash(big_text)
        elapsed = time.perf_counter() - t0
        self.assertTrue(val.isdigit())
        self.assertLess(elapsed, 1.5, f"3.74MB full-body simhash took {elapsed:.3f}s")

    def test_empty_and_symbol_only_fallback(self):
        self.assertEqual(compute_body_simhash(""), "")
        self.assertGreater(compute_full_body_simhash("!!!! #### @@@@ $$$$"), 0)


class TestInflightHeartbeatStallAlert(unittest.TestCase):
    def setUp(self):
        self.client = mongomock.MongoClient()
        self.db = self.client["arl_stall_alert"]
        scheduler_mod._INFLIGHT_STALL_ALERT_TRACKER.clear()

    def tearDown(self):
        scheduler_mod._INFLIGHT_STALL_ALERT_TRACKER.clear()

    def test_active_stalled_task_emits_rate_limited_alert_without_killing(self):
        task_oid = ObjectId()
        now = time.time()
        self.db["task"].insert_one({
            "_id": task_oid,
            "status": "fetch_site",
            "celery_id": "cid-stalled-1",
            "worker_node": "arltask_heavy@worker1",
            "last_updated": now - 4200,  # 停滞 70 分钟
        })

        snapshot = {
            "queue_stats": {"arltask_heavy": {"ready": 0, "consuming": 1}},
            "queue_probe_status": "ok",
            "active_ids": {"cid-stalled-1"},
            "reserved_ids": set(),
            "responding_workers": {"arltask_heavy@worker1"},
        }

        stats_first = {}
        stats_second = {}
        with (
            patch.object(scheduler_mod, "conn", side_effect=lambda c: self.db[c]),
            patch.object(scheduler_mod, "_get_celery_module", return_value=None),
        ):
            converged_1 = scheduler_mod.cleanup_zombie_tasks(_stats_out=stats_first, _snapshot=snapshot)
            converged_2 = scheduler_mod.cleanup_zombie_tasks(_stats_out=stats_second, _snapshot=snapshot)

        # 不自动强杀、不改任务状态
        self.assertEqual(converged_1, 0)
        self.assertEqual(converged_2, 0)
        doc = self.db["task"].find_one({"_id": task_oid})
        self.assertEqual(doc["status"], "fetch_site")

        # 首轮触发 1 条告警，冷却期内二轮不重复刷屏
        self.assertEqual(stats_first.get("inflight_stall_alerts"), 1)
        self.assertEqual(stats_second.get("inflight_stall_alerts"), 0)
        syslogs = list(self.db["syslog"].find({"task_id": str(task_oid)}))
        self.assertEqual(len(syslogs), 1)
        self.assertEqual(syslogs[0]["level"], "WARNING")
        self.assertIn("心跳停滞告警", syslogs[0]["message"])

    def test_healthy_long_task_and_reserved_task_do_not_alert(self):
        healthy_oid = ObjectId()
        reserved_oid = ObjectId()
        now = time.time()
        self.db["task"].insert_many([
            {
                "_id": healthy_oid,
                "status": "port_scan",
                "celery_id": "cid-healthy",
                "worker_node": "arltask_heavy@worker1",
                "last_updated": now - 120,  # 2 分钟前刷新，正常长任务
            },
            {
                "_id": reserved_oid,
                "status": "waiting",
                "celery_id": "cid-reserved",
                "last_updated": now - 5000,  # 仅在 reserved 预取排队，未开始执行
            },
        ])
        snapshot = {
            "queue_stats": {"arltask_heavy": {"ready": 0, "consuming": 1}},
            "queue_probe_status": "ok",
            "active_ids": {"cid-healthy"},
            "reserved_ids": {"cid-reserved"},
            "responding_workers": {"arltask_heavy@worker1"},
        }
        stats = {}
        with (
            patch.object(scheduler_mod, "conn", side_effect=lambda c: self.db[c]),
            patch.object(scheduler_mod, "_get_celery_module", return_value=None),
        ):
            scheduler_mod.cleanup_zombie_tasks(_stats_out=stats, _snapshot=snapshot)

        self.assertEqual(stats.get("inflight_stall_alerts"), 0)
        self.assertEqual(self.db["syslog"].count_documents({}), 0)


if __name__ == "__main__":
    unittest.main()
