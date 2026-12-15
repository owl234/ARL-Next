"""资产搜索四档范围（全库 / 全部已纳管 / 按集团 / 多资产组）、跨组隔离级联删除与 MCP 多作用域回归测试。"""

import ast
import concurrent.futures
from datetime import datetime
from pathlib import Path
import types
import unittest
from unittest.mock import patch

from bson import ObjectId
from flask import Flask, request
from flask_restx import Api, Namespace
import mongomock

from test_http_status_filter import assigned, execute_nodes, load_base

ROOT = Path(__file__).resolve().parents[1]


def _make_fake_conn_mongo(conn_fn):
    class _FakeConnMongo:
        def get_collection_proxy(self, collection, db_name=None):
            return conn_fn(collection)

    return _FakeConnMongo()


class AssetScopeFilterHelperTests(unittest.TestCase):
    def setUp(self):
        self.db = mongomock.MongoClient()["arl_test_scope_helper"]
        self.conn = self.db.__getitem__
        self.env = load_base(self.conn)

    def test_parse_scope_ids_dedup_and_validation(self):
        a = str(ObjectId())
        b = str(ObjectId())
        parse_sids = self.env["parse_scope_ids_param"]
        ScopeFilterError = self.env["ScopeFilterError"]

        self.assertEqual(parse_sids(f"{a}, {b} ,{a}"), [a, b])
        self.assertEqual(parse_sids([a, f"{b},{a}"]), [a, b])
        self.assertEqual(parse_sids(""), [])
        self.assertEqual(parse_sids(None), [])

        with self.assertRaises(ScopeFilterError):
            parse_sids("not-an-objectid")
        with self.assertRaises(ScopeFilterError):
            parse_sids(f"{a},bad")
        with self.assertRaises(ScopeFilterError):
            parse_sids([str(ObjectId()) for _ in range(101)])

    def test_parse_group_id_and_resolve_empty_and_conflicts(self):
        g_named = ObjectId()
        g_empty = ObjectId()
        s_a = ObjectId()
        s_b = ObjectId()
        s_unassigned = ObjectId()

        self.db["asset_scope"].insert_many([
            {"_id": s_a, "name": "ScopeA", "group_id": str(g_named)},
            {"_id": s_b, "name": "ScopeB", "group_id": str(g_named)},
            {"_id": s_unassigned, "name": "ScopeU", "group_id": ""},
        ])

        resolve = self.env["resolve_asset_scope_filter"]
        ScopeFilterError = self.env["ScopeFilterError"]

        res_named = resolve(group_id=str(g_named), db_getter=self.conn)
        self.assertTrue(res_named["has_scope_filter"])
        self.assertFalse(res_named["is_empty"])
        self.assertEqual(set(res_named["scope_ids"]), {str(s_a), str(s_b)})
        self.assertEqual(set(res_named["mongo_condition"]["$in"]), {str(s_a), str(s_b)})

        res_unassigned = resolve(group_id="unassigned", db_getter=self.conn)
        self.assertEqual(res_unassigned["scope_ids"], [str(s_unassigned)])
        self.assertEqual(res_unassigned["mongo_condition"], str(s_unassigned))

        res_empty = resolve(group_id=str(g_empty), db_getter=self.conn)
        self.assertTrue(res_empty["has_scope_filter"])
        self.assertTrue(res_empty["is_empty"])
        self.assertEqual(res_empty["scope_ids"], [])
        self.assertEqual(res_empty["mongo_condition"], {"$in": []})

        for kwargs in (
            {"scope_id": str(s_a), "scope_ids": str(s_b)},
            {"scope_id": str(s_a), "group_id": str(g_named)},
            {"scope_ids": str(s_a), "group_id": str(g_named)},
            {"task_id": str(ObjectId()), "group_id": str(g_named), "allow_task_id": False},
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(ScopeFilterError):
                resolve(db_getter=self.conn, **kwargs)

    def test_enrich_items_with_scope_meta_batches_single_lookup(self):
        g_id = ObjectId()
        s_a = ObjectId()
        self.db["asset_group"].insert_one({"_id": g_id, "name": "核心集团"})
        self.db["asset_scope"].insert_one({"_id": s_a, "name": "门户资产组", "group_id": str(g_id)})

        items = [
            {"site": "https://a.example.test", "scope_id": str(s_a)},
            {"site": "https://keep.example.test", "scope_id": str(s_a), "scope_name": "已存在名称"},
            {"site": "https://bad.example.test", "scope_id": "non-oid"},
        ]
        self.env["enrich_items_with_scope_meta"](items, db_getter=self.conn)
        self.assertEqual(items[0]["scope_name"], "门户资产组")
        self.assertEqual(items[0]["group_name"], "核心集团")
        self.assertEqual(items[1]["scope_name"], "已存在名称")
        self.assertNotIn("scope_name", items[2])


class AssetRoutesScopeFilterTests(unittest.TestCase):
    def setUp(self):
        self.db = mongomock.MongoClient()["arl_test_routes_scope"]
        self.conn = self.db.__getitem__
        self.app = Flask(__name__)
        api = Api(self.app, prefix="/api")
        self.env = load_base(self.conn)
        self.env.update(
            auth=lambda fn: fn,
            logger=types.SimpleNamespace(info=lambda *a, **k: None, warning=lambda *a, **k: None, error=lambda *a, **k: None),
            ErrorMsg=types.SimpleNamespace(
                Success={"code": 200, "message": "success"},
                QueryResultIsEmpty={"code": 400, "message": "查询结果为空"},
            ),
            as_completed=concurrent.futures.as_completed,
            get_shared_executor=lambda: concurrent.futures.ThreadPoolExecutor(max_workers=2),
        )
        self.env["utils"].build_ret = lambda err, data: dict(err, data=data)
        self.env["utils"].get_logger = lambda: self.env["logger"]
        self.env["utils"].url = types.SimpleNamespace(cut_filename=lambda s: s)

        # 加载 ServiceResource 供 assetService.py 继承
        self.env["ns"] = Namespace("service_base_placeholder")
        execute_nodes(
            ROOT / "app/routes/service.py",
            self.env,
            lambda n: isinstance(n, ast.ClassDef) and n.name == "ServiceResource",
        )

        routes_to_load = [
            ("assetSite.py", "asset_site", ["ARLAssetSite", "ARLSiteExport", "ARLSaveResultSet"]),
            ("assetDomain.py", "asset_domain", ["ARLAssetDomain"]),
            ("assetUrl.py", "asset_url", ["ARLAssetUrl"]),
            ("assetService.py", "asset_service", ["ARLAssetService"]),
            ("assetCip.py", "asset_cip", ["ARLAssetCip"]),
            ("assetStatFinger.py", "asset_stat_finger", ["ARLAssetStatFinger"]),
            ("assetNucleiResult.py", "asset_nuclei_result", ["ARLAssetNucleiResult"]),
            ("assetOverview.py", "asset_overview", ["AssetOverviewCount"]),
        ]
        for filename, ns_name, class_names in routes_to_load:
            self.env["ns"] = Namespace(ns_name)
            execute_nodes(
                ROOT / "app/routes" / filename,
                self.env,
                lambda n, cls_names=class_names: (
                    assigned(n, (
                        "base_search_fields",
                        "site_search_fields",
                        "save_asset_site_result_set_fields",
                        "OVERVIEW_COLLECTIONS",
                        "overview_count_fields",
                        "add_site_fields",
                        "add_domain_fields",
                    ))
                    or (isinstance(n, ast.FunctionDef) and n.name == "_count_collection")
                    or (isinstance(n, ast.ClassDef) and n.name in cls_names)
                    or (
                        isinstance(n, ast.Expr)
                        and isinstance(n.value, ast.Call)
                        and isinstance(n.value.func, ast.Attribute)
                        and isinstance(n.value.func.value, ast.Name)
                        and n.value.func.value.id in ("base_search_fields", "site_search_fields")
                    )
                ),
            )
            api.add_namespace(self.env["ns"])

        self.client = self.app.test_client()

        # 构造跨集团与跨资产组样本
        self.g_main = ObjectId()
        self.g_empty = ObjectId()
        self.scope_a = ObjectId()
        self.scope_b = ObjectId()
        self.scope_u = ObjectId()

        self.db["asset_group"].insert_many([
            {"_id": self.g_main, "name": "主集团"},
            {"_id": self.g_empty, "name": "空集团"},
        ])
        self.db["asset_scope"].insert_many([
            {"_id": self.scope_a, "name": "资产组A", "group_id": str(self.g_main)},
            {"_id": self.scope_b, "name": "资产组B", "group_id": str(self.g_main)},
            {"_id": self.scope_u, "name": "未分组资产组", "group_id": ""},
        ])

        now = datetime(2026, 4, 1, 10, 0, 0)
        # 独立任务全库表（非 asset_*）
        self.db["site"].insert_one({
            "site": "https://standalone.example.test", "title": "Standalone", "status": 200, "task_id": "t-solo",
        })
        # asset_site：A 与 B 含有同 URL，测试跨组不去重且各自带 scope_name
        self.db["asset_site"].insert_many([
            {"site": "https://shared.example.test", "title": "SharedA", "status": 200, "scope_id": str(self.scope_a), "save_date": now},
            {"site": "https://only-a.example.test", "title": "OnlyA", "status": 200, "scope_id": str(self.scope_a), "save_date": now},
            {"site": "https://shared.example.test", "title": "SharedB", "status": 200, "scope_id": str(self.scope_b), "save_date": now},
            {"site": "https://unassigned.example.test", "title": "Unassigned", "status": 200, "scope_id": str(self.scope_u), "save_date": now},
        ])
        self.db["asset_url"].insert_many([
            {"url": "https://a.example.test/small", "status_code": 200, "content_length": 50, "scope_id": str(self.scope_a)},
            {"url": "https://a.example.test/mid", "status_code": 200, "content_length": 250, "scope_id": str(self.scope_a)},
            {"url": "https://b.example.test/big", "status_code": 200, "content_length": 900, "scope_id": str(self.scope_b)},
            {"url": "https://u.example.test/mid", "status_code": 200, "content_length": 300, "scope_id": str(self.scope_u)},
        ])
        self.db["asset_cip"].insert_many([
            {"cidr_ip": "192.0.2.0/24", "ip_count": 2, "domain_count": 1, "scope_id": str(self.scope_a)},
            {"cidr_ip": "192.0.2.0/24", "ip_count": 3, "domain_count": 2, "scope_id": str(self.scope_b)},
            {"cidr_ip": "198.51.100.0/24", "ip_count": 1, "domain_count": 0, "scope_id": str(self.scope_u)},
        ])
        self.db["asset_stat_finger"].insert_many([
            {"name": "Nginx", "cnt": 3, "scope_id": str(self.scope_a), "save_date": now},
            {"name": "Nginx", "cnt": 4, "scope_id": str(self.scope_b), "save_date": now},
            {"name": "SpringBoot", "cnt": 2, "scope_id": str(self.scope_b), "save_date": now},
            {"name": "Redis", "cnt": 1, "scope_id": str(self.scope_u), "save_date": now},
        ])
        self.db["asset_nuclei_result"].insert_many([
            {"vuln_name": "CVE-A", "vuln_severity": "high", "target": "https://only-a.example.test", "scope_id": str(self.scope_a)},
            {"vuln_name": "CVE-U", "vuln_severity": "medium", "target": "https://unassigned.example.test", "scope_id": str(self.scope_u)},
        ])

    def test_asset_site_four_scopes_enrichment_and_empty_group(self):
        # managed: 无范围参数返回全部 3 个资产组共 4 条（不含全库独立任务站）
        res_all_managed = self.client.get("/api/asset_site/").get_json()
        self.assertEqual(res_all_managed["total"], 4)
        self.assertNotIn("https://standalone.example.test", {i["site"] for i in res_all_managed["items"]})
        by_title = {i["title"]: i for i in res_all_managed["items"]}
        self.assertEqual(by_title["SharedA"]["scope_name"], "资产组A")
        self.assertEqual(by_title["SharedA"]["group_name"], "主集团")
        self.assertEqual(by_title["SharedB"]["scope_name"], "资产组B")
        self.assertEqual(by_title["Unassigned"]["scope_name"], "未分组资产组")

        # 多资产组不去重：同 URL 在 A 与 B 中分别返回
        res_multi = self.client.get(f"/api/asset_site/?scope_ids={self.scope_a},{self.scope_b}").get_json()
        self.assertEqual(res_multi["total"], 3)
        shared_rows = [i for i in res_multi["items"] if i["site"] == "https://shared.example.test"]
        self.assertEqual(len(shared_rows), 2)
        self.assertEqual({r["scope_name"] for r in shared_rows}, {"资产组A", "资产组B"})

        # 按集团
        res_group = self.client.get(f"/api/asset_site/?group_id={self.g_main}").get_json()
        self.assertEqual(res_group["total"], 3)

        # 未归属集团
        res_unassigned = self.client.get("/api/asset_site/?group_id=unassigned").get_json()
        self.assertEqual(res_unassigned["total"], 1)
        self.assertEqual(res_unassigned["items"][0]["site"], "https://unassigned.example.test")

        # 空集团绝不回退全表
        res_empty = self.client.get(f"/api/asset_site/?group_id={self.g_empty}").get_json()
        self.assertEqual(res_empty["total"], 0)
        self.assertEqual(res_empty["items"], [])

        # 互斥参数与非法值返回 HTTP 400
        self.assertEqual(
            self.client.get(f"/api/asset_site/?scope_id={self.scope_a}&group_id={self.g_main}").status_code,
            400,
        )
        self.assertEqual(self.client.get("/api/asset_site/?scope_ids=bad-id").status_code, 400)
        self.assertEqual(self.client.get("/api/asset_site/?group_id=bad-gid").status_code, 400)

    def test_asset_url_content_length_bounds_and_group_filter(self):
        res = self.client.get(
            f"/api/asset_url/?group_id={self.g_main}&content_length__gt=100&content_length__lt=500"
        ).get_json()
        self.assertEqual(res["total"], 1)
        self.assertEqual(res["items"][0]["url"], "https://a.example.test/mid")

    def test_asset_cip_and_stat_finger_cross_scope_semantics(self):
        # asset_cip 保留按资产组台账行（不跨组折叠），附带 scope_name
        cip_res = self.client.get(f"/api/asset_cip/?scope_ids={self.scope_a},{self.scope_b}").get_json()
        self.assertEqual(cip_res["total"], 2)
        self.assertEqual({item["scope_name"] for item in cip_res["items"]}, {"资产组A", "资产组B"})

        # asset_stat_finger 按指纹名跨组聚合 cnt
        finger_res = self.client.get(f"/api/asset_stat_finger/?group_id={self.g_main}").get_json()
        self.assertEqual(finger_res["total"], 2)
        by_name = {item["name"]: item["cnt"] for item in finger_res["items"]}
        self.assertEqual(by_name, {"Nginx": 7, "SpringBoot": 2})

        # 空集团聚合返回 0 条
        empty_finger = self.client.get(f"/api/asset_stat_finger/?group_id={self.g_empty}").get_json()
        self.assertEqual(empty_finger["total"], 0)
        self.assertEqual(empty_finger["items"], [])

    def test_save_result_set_respects_group_and_empty_group(self):
        res = self.client.get(f"/api/asset_site/save_result_set/?group_id={self.g_main}").get_json()
        self.assertEqual(res["code"], 200)
        self.assertEqual(res["data"]["result_total"], 2)  # shared + only-a 去重站点集合

        res_empty = self.client.get(f"/api/asset_site/save_result_set/?group_id={self.g_empty}").get_json()
        self.assertEqual(res_empty["code"], 400)
        self.assertEqual(res_empty["data"], {})

    def test_asset_overview_count_matches_list_totals_across_modes(self):
        # 1. all（全库）
        c_all = self.client.get("/api/asset_overview/count").get_json()
        self.assertEqual(c_all["counts"]["site"], 1)

        # 2. managed（全部已纳管资产组）
        c_managed = self.client.get("/api/asset_overview/count?scope_mode=managed").get_json()
        self.assertEqual(c_managed["counts"]["site"], 4)
        self.assertEqual(c_managed["counts"]["cip"], 3)
        self.assertEqual(c_managed["counts"]["stat_finger"], 3)  # Nginx, SpringBoot, Redis
        self.assertEqual(c_managed["counts"]["nuclei_result"], 2)

        # 3. group=主集团（必须与列表 total 严格一致）
        c_group = self.client.get(f"/api/asset_overview/count?scope_mode=group&group_id={self.g_main}").get_json()
        self.assertEqual(c_group["counts"]["site"], 3)
        self.assertEqual(c_group["counts"]["cip"], 2)
        self.assertEqual(c_group["counts"]["stat_finger"], 2)
        self.assertEqual(c_group["counts"]["nuclei_result"], 1)

        # 4. group=unassigned
        c_unassigned = self.client.get("/api/asset_overview/count?scope_mode=group&group_id=unassigned").get_json()
        self.assertEqual(c_unassigned["counts"]["site"], 1)
        self.assertEqual(c_unassigned["counts"]["stat_finger"], 1)

        # 5. 空集团直接全 0
        c_empty = self.client.get(f"/api/asset_overview/count?scope_mode=group&group_id={self.g_empty}").get_json()
        self.assertEqual(c_empty["code"], 200)
        self.assertTrue(all(val == 0 for val in c_empty["counts"].values()))

        # 6. 多资产组
        c_multi = self.client.get(
            f"/api/asset_overview/count?scope_mode=scope&scope_ids={self.scope_a},{self.scope_b}"
        ).get_json()
        self.assertEqual(c_multi["counts"]["site"], 3)

        # 7. 参数冲突或缺失返回 400
        self.assertEqual(self.client.get(f"/api/asset_overview/count?scope_mode=all&group_id={self.g_main}").status_code, 400)
        self.assertEqual(self.client.get("/api/asset_overview/count?scope_mode=group").status_code, 400)
        self.assertEqual(self.client.get("/api/asset_overview/count?scope_mode=scope").status_code, 400)
        self.assertEqual(self.client.get("/api/asset_overview/count?scope_mode=invalid").status_code, 400)


class IsolatedMultiScopeCascadeDeleteTests(unittest.TestCase):
    def setUp(self):
        self.db = mongomock.MongoClient()["arl_test_isolated_delete"]
        self.conn = self.db.__getitem__
        import app.utils as utils_mod
        import app.utils.conn as conn_mod
        import app.services.asset_cascade_service as cascade_mod

        self.cascade_mod = cascade_mod
        fake_mongo = _make_fake_conn_mongo(self.conn)
        self.patchers = [
            patch.object(utils_mod, "conn_db", side_effect=self.conn),
            patch.object(conn_mod, "conn_db", side_effect=self.conn),
            patch.object(conn_mod, "ConnMongo", return_value=fake_mongo),
            patch.object(cascade_mod, "_revoke_celery_tasks", return_value=[]),
            patch.object(cascade_mod, "_cleanup_unreferenced_screenshots", return_value=0),
        ]
        for p in self.patchers:
            p.start()

    def tearDown(self):
        for p in reversed(self.patchers):
            p.stop()

    def test_multi_scope_batch_delete_does_not_contaminate_other_scopes(self):
        scope_a = str(ObjectId())
        scope_b = str(ObjectId())
        dom_a_shared = ObjectId()
        dom_b_shared = ObjectId()
        dom_b_only = ObjectId()

        self.db["asset_domain"].insert_many([
            {"_id": dom_a_shared, "domain": "shared.example.test", "scope_id": scope_a, "ips": ["192.0.2.10"]},
            {"_id": dom_b_shared, "domain": "shared.example.test", "scope_id": scope_b, "ips": ["192.0.2.10"]},
            {"_id": dom_b_only, "domain": "only-b.example.test", "scope_id": scope_b, "ips": ["192.0.2.20"]},
        ])
        self.db["asset_site"].insert_many([
            {"_id": ObjectId(), "site": "https://shared.example.test", "hostname": "shared.example.test", "scope_id": scope_a},
            {"_id": ObjectId(), "site": "https://shared.example.test", "hostname": "shared.example.test", "scope_id": scope_b},
            {"_id": ObjectId(), "site": "https://only-b.example.test", "hostname": "only-b.example.test", "scope_id": scope_b},
        ])

        # 跨资产组选中：删 A 组的 shared.example.test 与 B 组的 only-b.example.test
        res = self.cascade_mod.handle_dimension_delete(
            "domain",
            True,
            {"_id": [str(dom_a_shared), str(dom_b_only)]},
            build_ret_fn=lambda msg, data: {"code": 200, "data": data},
            success_msg={"code": 200},
            db_getter=self.conn,
        )
        self.assertEqual(res["code"], 200)

        # A 组 shared 域名及关联站点已清除
        self.assertIsNone(self.db["asset_domain"].find_one({"_id": dom_a_shared}))
        self.assertIsNone(self.db["asset_site"].find_one({"scope_id": scope_a, "hostname": "shared.example.test"}))

        # B 组 only-b 已清除，但 B 组同名 shared.example.test 及其站点完好无损
        self.assertIsNone(self.db["asset_domain"].find_one({"_id": dom_b_only}))
        self.assertIsNotNone(self.db["asset_domain"].find_one({"_id": dom_b_shared}))
        self.assertIsNotNone(self.db["asset_site"].find_one({"scope_id": scope_b, "hostname": "shared.example.test"}))

    def test_explicit_scope_id_prevents_deleting_foreign_scope_records(self):
        scope_a = str(ObjectId())
        scope_b = str(ObjectId())
        dom_b = ObjectId()

        self.db["asset_domain"].insert_one({
            "_id": dom_b, "domain": "foreign.example.test", "scope_id": scope_b,
        })

        self.cascade_mod.handle_dimension_delete(
            "domain",
            True,
            {"_id": [str(dom_b)], "scope_id": scope_a},
            build_ret_fn=lambda msg, data: {"code": 200, "data": data},
            success_msg={"code": 200},
            db_getter=self.conn,
        )
        self.assertIsNotNone(self.db["asset_domain"].find_one({"_id": dom_b}))


class McpMultiScopeAndGroupTests(unittest.TestCase):
    def setUp(self):
        self.db = mongomock.MongoClient()["arl_test_mcp_scope"]
        self.conn = self.db.__getitem__
        import app.utils as utils_mod
        import app.utils.conn as conn_mod
        import app.mcp_asset as mcp_asset

        self.mcp_asset = mcp_asset
        fake_mongo = _make_fake_conn_mongo(self.conn)
        self.patchers = [
            patch.object(utils_mod, "conn_db", side_effect=self.conn),
            patch.object(conn_mod, "conn_db", side_effect=self.conn),
            patch.object(conn_mod, "ConnMongo", return_value=fake_mongo),
        ]
        for p in self.patchers:
            p.start()

        self.g_main = ObjectId()
        self.g_empty = ObjectId()
        self.scope_a = ObjectId()
        self.scope_b = ObjectId()
        self.scope_u = ObjectId()

        self.db["asset_group"].insert_many([
            {"_id": self.g_main, "name": "研发集团"},
            {"_id": self.g_empty, "name": "空集团"},
        ])
        self.db["asset_scope"].insert_many([
            {"_id": self.scope_a, "name": "华东组", "group_id": str(self.g_main), "group_name": "研发集团"},
            {"_id": self.scope_b, "name": "华南组", "group_id": str(self.g_main), "group_name": "研发集团"},
            {"_id": self.scope_u, "name": "独立组", "group_id": ""},
        ])
        self.db["asset_site"].insert_many([
            {"site": "https://a.example.test", "title": "A", "status": 200, "scope_id": str(self.scope_a), "finger": [{"name": "Nginx"}]},
            {"site": "https://b.example.test", "title": "B", "status": 200, "scope_id": str(self.scope_b), "finger": [{"name": "Nginx"}]},
            {"site": "https://u.example.test", "title": "U", "status": 200, "scope_id": str(self.scope_u), "finger": [{"name": "Apache"}]},
        ])
        self.db["asset_stat_finger"].insert_many([
            {"name": "Nginx", "cnt": 3, "scope_id": str(self.scope_a)},
            {"name": "Nginx", "cnt": 5, "scope_id": str(self.scope_b)},
            {"name": "Tomcat", "cnt": 2, "scope_id": str(self.scope_b)},
        ])
        self.db["asset_cip"].insert_many([
            {"cidr_ip": "192.0.2.0/24", "ip_count": 2, "domain_count": 1, "scope_id": str(self.scope_a)},
            {"cidr_ip": "192.0.2.0/24", "ip_count": 4, "domain_count": 3, "scope_id": str(self.scope_b)},
        ])

    def tearDown(self):
        for p in reversed(self.patchers):
            p.stop()

    def test_search_mcp_assets_supports_scope_ids_and_group_id(self):
        res_multi, is_err = self.mcp_asset.search_mcp_assets(
            asset_type="site",
            scope_ids=[str(self.scope_a), str(self.scope_b)],
        )
        self.assertFalse(is_err)
        self.assertEqual(res_multi["total"], 2)
        self.assertEqual({item["scope_name"] for item in res_multi["items"]}, {"华东组", "华南组"})

        res_group, is_err = self.mcp_asset.search_mcp_assets(asset_type="site", group_id=str(self.g_main))
        self.assertFalse(is_err)
        self.assertEqual(res_group["total"], 2)
        self.assertEqual(res_group["group_id"], str(self.g_main))

        res_unassigned, is_err = self.mcp_asset.search_mcp_assets(asset_type="site", group_id="unassigned")
        self.assertFalse(is_err)
        self.assertEqual(res_unassigned["total"], 1)
        self.assertEqual(res_unassigned["items"][0]["site"], "https://u.example.test")

        res_empty, is_err = self.mcp_asset.search_mcp_assets(asset_type="site", group_id=str(self.g_empty))
        self.assertFalse(is_err)
        self.assertEqual(res_empty["total"], 0)
        self.assertEqual(res_empty["items"], [])
        self.assertEqual(res_empty["group_id"], str(self.g_empty))

        err_conflict_1, is_err_1 = self.mcp_asset.search_mcp_assets(
            asset_type="site", scope_id=str(self.scope_a), group_id=str(self.g_main)
        )
        self.assertTrue(is_err_1)
        self.assertEqual(err_conflict_1["status"], "error")

        err_conflict_2, is_err_2 = self.mcp_asset.search_mcp_assets(
            asset_type="site", task_id=str(ObjectId()), scope_ids=str(self.scope_a)
        )
        self.assertTrue(is_err_2)
        self.assertEqual(err_conflict_2["status"], "error")

    def test_attack_surface_summary_supports_multi_scope_and_group(self):
        summary, is_err = self.mcp_asset.get_mcp_attack_surface_summary(
            scope_ids=f"{self.scope_a},{self.scope_b}",
            top_n=5,
        )
        self.assertFalse(is_err)
        self.assertEqual(summary["target"]["mode"], "asset_groups")
        self.assertEqual(summary["asset_counts"]["site"], 2)
        top_fp = {fp["name"]: fp["count"] for fp in summary["top_fingerprints"]}
        self.assertEqual(top_fp["Nginx"], 8)
        self.assertEqual(top_fp["Tomcat"], 2)
        self.assertEqual(summary["top_c_segments"][0]["cidr_ip"], "192.0.2.0/24")
        self.assertEqual(summary["top_c_segments"][0]["ip_count"], 6)

        group_summary, is_err = self.mcp_asset.get_mcp_attack_surface_summary(group_id=str(self.g_main))
        self.assertFalse(is_err)
        self.assertEqual(group_summary["target"]["mode"], "organization_group")
        self.assertEqual(group_summary["target"]["name"], "研发集团")
        self.assertEqual(group_summary["asset_counts"]["site"], 2)

        unassigned_summary, is_err = self.mcp_asset.get_mcp_attack_surface_summary(group_id="unassigned")
        self.assertFalse(is_err)
        self.assertEqual(unassigned_summary["target"]["mode"], "organization_group")
        self.assertEqual(unassigned_summary["asset_counts"]["site"], 1)

        empty_summary, is_err = self.mcp_asset.get_mcp_attack_surface_summary(group_id=str(self.g_empty))
        self.assertFalse(is_err)
        self.assertEqual(empty_summary["target"]["mode"], "organization_group")
        self.assertTrue(all(v == 0 for v in empty_summary["asset_counts"].values()))
        self.assertEqual(empty_summary["top_fingerprints"], [])

        err_conflict, is_err_c = self.mcp_asset.get_mcp_attack_surface_summary(
            scope_id=str(self.scope_a), scope_ids=str(self.scope_b)
        )
        self.assertTrue(is_err_c)
        self.assertEqual(err_conflict["status"], "error")


if __name__ == "__main__":
    unittest.main()
