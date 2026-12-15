"""站点时间线笔记完整单元测试：覆盖 URL 标准化、CRUD、批量追加、跨表富化筛选、导出与 MCP 格式化。"""
import ast
import copy
from datetime import datetime
import functools
import importlib.util
from pathlib import Path
import re
import sys
import time
import types
import unittest
from urllib.parse import quote, urlsplit, urlunsplit

from bson import ObjectId
from flask import Flask, has_request_context, make_response, request
from flask_restx import Api, Namespace, Resource, fields, reqparse
import mongomock

ROOT = Path(__file__).resolve().parents[1]


def _load_module_direct(mod_name, rel_path):
    spec = importlib.util.spec_from_file_location(mod_name, ROOT / rel_path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


site_note_service = _load_module_direct("site_note_service_test_mod", "app/services/site_note_service.py")


def execute_nodes(path, env, select):
    nodes = [copy.deepcopy(n) for n in ast.parse(path.read_text()).body if select(n)]
    exec(compile(ast.fix_missing_locations(ast.Module(body=nodes, type_ignores=[])), str(path), "exec"), env)


def assigned(node, names):
    return isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id in names for t in node.targets)


class SiteNoteServiceTests(unittest.TestCase):
    def setUp(self):
        self.db = mongomock.MongoClient().arl
        self.db_getter = self.db.__getitem__

    def test_normalize_site_key_edge_cases(self):
        norm = site_note_service.normalize_site_key
        self.assertEqual(norm("https://Admin.Example.COM:443/"), "https://admin.example.com")
        self.assertEqual(norm("https://admin.example.com"), "https://admin.example.com")
        self.assertEqual(norm("http://EXAMPLE.com:80/"), "http://example.com")
        self.assertEqual(norm("http://example.com:8080/login/"), "http://example.com:8080/login")
        self.assertEqual(norm("https://example.com:8443/app/?id=1#hash"), "https://example.com:8443/app?id=1")
        self.assertEqual(norm("http://[::1]:80/"), "http://[::1]")
        self.assertEqual(norm("https://[::1]:8443/"), "https://[::1]:8443")
        self.assertNotEqual(norm("http://example.com"), norm("https://example.com"))
        self.assertEqual(norm("   "), "")
        self.assertEqual(norm(None), "")

    def test_crud_timeline_and_validation(self):
        scope_id = str(self.db["asset_scope"].insert_one({"name": "示例资产组"}).inserted_id)
        task_id = str(self.db["task"].insert_one({"name": "示例测绘任务"}).inserted_id)

        first = site_note_service.add_site_note(
            site="https://Admin.Example.com:443/",
            content="  第一条排查：发现登录页\r\n待测弱口令  ",
            source_type="asset_site",
            scope_id=scope_id,
            actor="alice",
            db_getter=self.db_getter,
        )
        self.assertEqual(first["item"]["site_key"], "https://admin.example.com")
        self.assertEqual(first["item"]["content"], "第一条排查：发现登录页\n待测弱口令")
        self.assertEqual(first["item"]["scope_name"], "示例资产组")
        self.assertEqual(first["item"]["created_by"], "alice")
        self.assertFalse(first["item"]["is_edited"])
        self.assertEqual(first["summary"]["note_count"], 1)

        # 调整第一条时间早于第二条，确保倒序确定
        first_oid = ObjectId(first["item"]["_id"])
        earlier = datetime(2026, 12, 10, 9, 0, 0)
        self.db["site_note"].update_one({"_id": first_oid}, {"$set": {"created_at": earlier, "updated_at": earlier}})

        second = site_note_service.add_site_note(
            site="https://admin.example.com",
            content="第二条排查：确认存在未授权接口",
            source_type="site",
            task_id=task_id,
            actor="bob",
            db_getter=self.db_getter,
        )
        self.assertEqual(second["item"]["task_name"], "示例测绘任务")
        self.assertEqual(second["summary"]["note_count"], 2)
        self.assertEqual(second["summary"]["latest_note"], "第二条排查：确认存在未授权接口")
        self.assertEqual(second["summary"]["latest_note_by"], "bob")

        listed = site_note_service.list_site_notes("https://admin.example.com/", page=1, size=10, db_getter=self.db_getter)
        self.assertEqual(listed["total"], 2)
        self.assertEqual(listed["items"][0]["_id"], second["item"]["_id"])
        self.assertEqual(listed["items"][1]["_id"], first["item"]["_id"])

        # 编辑最新一条
        updated = site_note_service.update_site_note(
            second["item"]["_id"],
            "第二条排查（已复测）：接口已修复",
            actor="carol",
            db_getter=self.db_getter,
        )
        self.assertTrue(updated["item"]["is_edited"])
        self.assertEqual(updated["item"]["updated_by"], "carol")
        self.assertEqual(updated["summary"]["latest_note"], "第二条排查（已复测）：接口已修复")

        # 删除最新一条后摘要自动回退到第一条
        deleted = site_note_service.delete_site_note(second["item"]["_id"], db_getter=self.db_getter)
        self.assertEqual(deleted["summary"]["note_count"], 1)
        self.assertEqual(deleted["summary"]["latest_note"], "第一条排查：发现登录页\n待测弱口令")

        # 不存在 ID 返回 None；非法 ID、空文本、超长文本抛出 ValueError
        self.assertIsNone(site_note_service.update_site_note(str(ObjectId()), "hello", db_getter=self.db_getter))
        self.assertIsNone(site_note_service.delete_site_note(str(ObjectId()), db_getter=self.db_getter))
        with self.assertRaises(ValueError):
            site_note_service.add_site_note("https://a.example", "   ", db_getter=self.db_getter)
        with self.assertRaises(ValueError):
            site_note_service.add_site_note("https://a.example", "x" * 2001, db_getter=self.db_getter)
        with self.assertRaises(ValueError):
            site_note_service.update_site_note("bad-id", "ok", db_getter=self.db_getter)

    def test_batch_add_deduplicates_and_enforces_limit(self):
        res = site_note_service.batch_add_site_notes(
            sites=[
                "https://App.Example.com:443/",
                "https://app.example.com",
                "http://api.example.com:8080/",
                "   ",
            ],
            content="批量核查完成",
            actor="alice",
            db_getter=self.db_getter,
        )
        self.assertEqual(res["count"], 2)
        self.assertEqual(set(res["site_keys"]), {"https://app.example.com", "http://api.example.com:8080"})
        self.assertEqual(res["summaries"]["https://app.example.com"]["note_count"], 1)

        with self.assertRaises(ValueError):
            site_note_service.batch_add_site_notes(
                sites=[f"https://s{i}.example.com" for i in range(501)],
                content="over limit",
                db_getter=self.db_getter,
            )

    def test_excel_and_mcp_formatters(self):
        notes = [
            {
                "content": "=1+1\x00危险公式" + "a" * 600,
                "created_at": "2026-12-15 12:30:00",
                "created_by": "admin",
                "is_edited": True,
                "updated_at": "2026-12-15 13:00:00",
                "scope_name": "测试组",
            }
        ]
        excel_str = site_note_service.format_notes_for_excel(notes)
        self.assertNotIn("\x00", excel_str)
        self.assertTrue(excel_str.startswith("[2026-12-15 12:30 admin] =1+1危险公式"))

        mcp_notes = site_note_service.format_notes_for_mcp_profile(notes)
        self.assertEqual(len(mcp_notes), 1)
        self.assertLessEqual(len(mcp_notes[0]["content"]), site_note_service.MCP_NOTE_TEXT_MAX_LENGTH + 3)
        self.assertEqual(mcp_notes[0]["scope_name"], "测试组")
        self.assertEqual(mcp_notes[0]["updated_at"], "2026-12-15 13:00:00")


class SiteNoteRoutesIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.db = mongomock.MongoClient().arl
        self.app = Flask(__name__)
        api = Api(self.app, prefix="/api")

        def conn(name):
            return self.db[name]

        def cut_filename(url):
            parsed = urlsplit(url)
            return urlunsplit((parsed.scheme, parsed.netloc, "", "", ""))

        self.utils_ns = types.SimpleNamespace(
            conn_db=conn,
            curr_date_obj=lambda: datetime(2026, 12, 15, 10, 0, 0),
            url=types.SimpleNamespace(cut_filename=cut_filename),
            build_ret=lambda error, data: dict(error, data=data),
            get_logger=lambda: types.SimpleNamespace(exception=lambda *a, **k: None, warning=lambda *a, **k: None),
        )

        auth_env = dict(
            functools=functools,
            Config=types.SimpleNamespace(AUTH=True),
            user_login_header=lambda: {"username": "tester", "type": "login"}
            if request.headers.get("Token") == "fixture-token"
            else False,
        )
        execute_nodes(ROOT / "app/utils/user.py", auth_env, lambda n: isinstance(n, ast.FunctionDef) and n.name == "auth")

        # 让独立加载的 site_note_service 绑定本次内存 MongoDB 与测试账号
        sys.modules["_arl_site_note_service_standalone"] = site_note_service

        base_env = dict(
            Resource=Resource,
            fields=fields,
            reqparse=reqparse,
            re=re,
            json=__import__("json"),
            ObjectId=ObjectId,
            copy=copy,
            datetime=datetime,
            quote=quote,
            time=time,
            make_response=make_response,
            conn=conn,
            request=request,
            has_request_context=has_request_context,
            utils=self.utils_ns,
        )
        execute_nodes(ROOT / "app/utils/wih_export.py", base_env, lambda n: isinstance(n, ast.FunctionDef))
        execute_nodes(
            ROOT / "app/helpers/asset_scope_filter.py",
            base_env,
            lambda n: assigned(n, ("MAX_SCOPE_IDS", "UNASSIGNED_GROUP_ID", "VALID_SCOPE_MODES", "ASSET_SCOPE_EXTRA_SEARCH_FIELDS"))
            or isinstance(n, (ast.ClassDef, ast.FunctionDef)),
        )
        execute_nodes(
            ROOT / "app/routes/__init__.py",
            base_env,
            lambda n: assigned(n, ("base_query_fields", "EQUAL_FIELDS"))
            or (isinstance(n, ast.ClassDef) and n.name == "ARLResource")
            or (isinstance(n, ast.FunctionDef) and n.name == "get_arl_parser"),
        )
        execute_nodes(ROOT / "app/routes/http_status.py", base_env, lambda n: isinstance(n, (ast.ClassDef, ast.FunctionDef)))

        # 注册 site 与 asset_site 路由
        for filename, namespace, class_names in (
            ("site.py", "site", ["ARLSite", "ARLSiteExport", "ARLSaveResultSet"]),
            ("assetSite.py", "asset_site", ["ARLAssetSite", "ARLSiteExport", "ARLSaveResultSet"]),
        ):
            env = dict(
                base_env,
                ns=Namespace(namespace),
                auth=auth_env["auth"],
                ErrorMsg=types.SimpleNamespace(Success={"code": 200}, QueryResultIsEmpty={"code": 400}, Error={"code": 500}),
            )
            path = ROOT / "app/routes" / filename
            execute_nodes(
                path,
                env,
                lambda n: assigned(n, ("base_search_fields", "site_search_fields"))
                or (
                    isinstance(n, ast.Expr)
                    and isinstance(n.value, ast.Call)
                    and isinstance(n.value.func, ast.Attribute)
                    and isinstance(n.value.func.value, ast.Name)
                    and n.value.func.value.id == "base_search_fields"
                ),
            )
            for node in ast.parse(path.read_text()).body:
                if isinstance(node, ast.ClassDef) and node.name in class_names:
                    node = copy.deepcopy(node)
                    node.body = [n for n in node.body if not isinstance(n, ast.FunctionDef) or n.name == "get" or n.name.startswith("_")]
                    exec(compile(ast.fix_missing_locations(ast.Module(body=[node], type_ignores=[])), str(path), "exec"), env)
            api.add_namespace(env["ns"])

        # 绑定 site_note 路由（把 db_getter / actor 指向测试环境）
        svc_proxy = types.SimpleNamespace(
            DEFAULT_PAGE_SIZE=site_note_service.DEFAULT_PAGE_SIZE,
            list_site_notes=lambda **kw: site_note_service.list_site_notes(db_getter=conn, **kw),
            add_site_note=lambda **kw: site_note_service.add_site_note(actor="tester", db_getter=conn, **kw),
            update_site_note=lambda **kw: site_note_service.update_site_note(actor="tester", db_getter=conn, **kw),
            delete_site_note=lambda **kw: site_note_service.delete_site_note(db_getter=conn, **kw),
            batch_add_site_notes=lambda **kw: site_note_service.batch_add_site_notes(actor="tester", db_getter=conn, **kw),
        )
        note_env = dict(
            base_env,
            Namespace=Namespace,
            auth=auth_env["auth"],
            get_logger=self.utils_ns.get_logger,
            logger=self.utils_ns.get_logger(),
            ErrorMsg=types.SimpleNamespace(Success={"code": 200}, Error={"code": 500}),
            site_note_service=svc_proxy,
        )
        execute_nodes(
            ROOT / "app/routes/site_note.py",
            note_env,
            lambda n: not isinstance(n, (ast.Import, ast.ImportFrom)),
        )
        api.add_namespace(note_env["ns"])

        # 预置跨表测试站点
        self.db["site"].insert_many([
            {"site": "https://alpha.example.com", "title": "Alpha Admin", "status": 200, "task_id": "task-1"},
            {"site": "https://alpha.example.com:443/", "title": "Alpha Rescan", "status": 200, "task_id": "task-2"},
            {"site": "https://beta.example.com", "title": "Beta Portal", "status": 403, "task_id": "task-1"},
            {"site": "http://gamma.example.com:8080", "title": "Gamma API", "status": 200, "task_id": "task-1"},
        ])
        self.db["asset_site"].insert_many([
            {"site": "https://alpha.example.com", "title": "Alpha Admin", "status": 200, "scope_id": "scope-1"},
            {"site": "https://beta.example.com", "title": "Beta Portal", "status": 403, "scope_id": "scope-1"},
            {"site": "http://gamma.example.com:8080", "title": "Gamma API", "status": 200, "scope_id": "scope-1"},
        ])

        self.client = self.app.test_client()
        self.headers = {"Token": "fixture-token"}

    def tearDown(self):
        sys.modules.pop("_arl_site_note_service_standalone", None)

    def test_site_note_api_requires_auth(self):
        self.assertEqual(self.client.get("/api/site_note/?site=https://alpha.example.com").get_json()["code"], 401)
        self.assertEqual(self.client.post("/api/site_note/", json={"site": "https://alpha.example.com", "content": "x"}).get_json()["code"], 401)

    def test_cross_table_sharing_filtering_export_and_retention(self):
        # 1. 在任务页写入一条笔记（包含正则特殊字符 C++[1]）
        add_resp = self.client.post(
            "/api/site_note/",
            json={"site": "https://alpha.example.com", "content": "发现弱口令 C++[1] 待复测", "source_type": "site"},
            headers=self.headers,
        )
        self.assertEqual(add_resp.status_code, 200)
        note_id = add_resp.get_json()["data"]["item"]["_id"]

        # 2. 任务 1、任务 2（带 :443/）以及资产组表均能读到同一条笔记摘要
        for path in ("/api/site/?task_id=task-1", "/api/site/?task_id=task-2", "/api/asset_site/?scope_id=scope-1"):
            body = self.client.get(path, headers=self.headers).get_json()
            alpha_rows = [it for it in body["items"] if "alpha.example.com" in it["site"]]
            self.assertEqual(len(alpha_rows), 1)
            self.assertEqual(alpha_rows[0]["note_count"], 1)
            self.assertIn("C++[1]", alpha_rows[0]["latest_note"])

        # 3. 高级筛选：has_note=true / has_note=false / note=关键词 / 互斥条件 / 与 site 筛选组合
        for prefix in ("/api/site/", "/api/asset_site/"):
            noted = self.client.get(f"{prefix}?has_note=true", headers=self.headers).get_json()
            self.assertTrue(all("alpha.example.com" in it["site"] for it in noted["items"]))
            self.assertEqual(noted["query"].get("has_note"), True)
            # 回显 query 不应泄露 $in 大数组
            self.assertNotIn("$in", str(noted["query"].get("site", "")))

            unnoted = self.client.get(f"{prefix}?has_note=false", headers=self.headers).get_json()
            self.assertEqual({it["site"] for it in unnoted["items"]}, {"https://beta.example.com", "http://gamma.example.com:8080"})

            kw_hit = self.client.get(f"{prefix}?note={quote('C++[1]')}", headers=self.headers).get_json()
            self.assertTrue(len(kw_hit["items"]) >= 1)
            self.assertTrue(all("alpha.example.com" in it["site"] for it in kw_hit["items"]))

            # 与 site 筛选叠加不互相覆盖
            combo_miss = self.client.get(f"{prefix}?site=beta&has_note=true", headers=self.headers).get_json()
            self.assertEqual(combo_miss["total"], 0)

            # 互斥条件短路返回空
            contradiction = self.client.get(f"{prefix}?has_note=false&note=弱口令", headers=self.headers).get_json()
            self.assertEqual(contradiction["total"], 0)

            # 非法 has_note 返回 400
            bad = self.client.get(f"{prefix}?has_note=maybe", headers=self.headers)
            self.assertEqual(bad.status_code, 400)

        # 4. TXT 导出与结果集保存均遵循笔记筛选条件
        export_resp = self.client.get("/api/asset_site/export/?scope_id=scope-1&has_note=true", headers=self.headers)
        self.assertEqual(export_resp.status_code, 200)
        self.assertEqual(export_resp.get_data(as_text=True).splitlines(), ["https://alpha.example.com"])

        rs_resp = self.client.get("/api/asset_site/save_result_set/?scope_id=scope-1&has_note=true", headers=self.headers).get_json()
        rs_doc = self.db["result_set"].find_one({"_id": ObjectId(rs_resp["data"]["result_set_id"])})
        self.assertEqual(rs_doc["items"], ["https://alpha.example.com"])

        # 5. 批量追加 + 编辑 + 删除 + 删除资产记录后笔记仍独立保留
        batch_resp = self.client.post(
            "/api/site_note/batch_add/",
            json={"sites": ["https://beta.example.com", "http://gamma.example.com:8080"], "content": "统一排查完毕"},
            headers=self.headers,
        )
        self.assertEqual(batch_resp.status_code, 200)
        self.assertEqual(batch_resp.get_json()["data"]["count"], 2)

        upd_resp = self.client.post(
            "/api/site_note/update/",
            json={"_id": note_id, "content": "弱口令已验证关闭"},
            headers=self.headers,
        )
        self.assertEqual(upd_resp.status_code, 200)
        self.assertEqual(upd_resp.get_json()["data"]["summary"]["latest_note"], "弱口令已验证关闭")

        # 模拟删除站点后笔记仍完整保留
        self.db["site"].delete_many({"site": {"$regex": "alpha"}})
        self.db["asset_site"].delete_many({"site": {"$regex": "alpha"}})
        still_there = self.client.get("/api/site_note/?site=https://alpha.example.com", headers=self.headers).get_json()
        self.assertEqual(still_there["total"], 1)
        self.assertEqual(still_there["items"][0]["content"], "弱口令已验证关闭")

        del_resp = self.client.post("/api/site_note/delete/", json={"_id": note_id}, headers=self.headers)
        self.assertEqual(del_resp.status_code, 200)
        self.assertEqual(del_resp.get_json()["data"]["summary"]["note_count"], 0)


class SiteNoteExcelExportTests(unittest.TestCase):
    def test_collect_site_rows_includes_notes_and_preserves_column_indices(self):
        from collections import OrderedDict

        db = mongomock.MongoClient().arl
        db["site"].insert_one({
            "site": "https://app.example.com",
            "title": "App",
            "status": 200,
            "http_server": "nginx",
            "finger": [{"name": "Vue"}],
            "favicon": {"hash": 123},
            "ip": "192.0.2.1",
            "tag": ["待测试"],
            "save_date": datetime(2026, 12, 15, 10, 0, 0),
            "task_id": "t1",
        })
        site_note_service.add_site_note(
            site="https://app.example.com",
            content="=1+1 需验证越权",
            actor="alice",
            db_getter=db.__getitem__,
        )

        excel_env = {
            "OrderedDict": OrderedDict,
            "datetime": datetime,
            "__file__": str(ROOT / "app/services/task_excel_export.py"),
        }
        helper_names = {
            "_iter_cursor_docs",
            "_unique_ordered_list",
            "_extend_unique",
            "_format_datetime",
            "_earlier_date",
            "_collect_site_rows",
        }
        execute_nodes(
            ROOT / "app/services/task_excel_export.py",
            excel_env,
            lambda n: isinstance(n, ast.FunctionDef) and n.name in helper_names,
        )

        # 验证去重模式与明细模式均包含「笔记」列且不破坏既有列索引
        for dedup in (True, False):
            headers, widths, rows, truncated = excel_env["_collect_site_rows"](
                db.__getitem__, ["t1"], {"t1": "任务A"}, deduplicate=dedup, max_rows=100
            )
            self.assertFalse(truncated)
            self.assertEqual(len(headers), len(widths))
            self.assertEqual(headers[9], "来源任务")
            self.assertEqual(headers[10], "笔记")
            self.assertEqual(rows[0][9], "任务A")
            self.assertIn("=1+1 需验证越权", rows[0][10])


if __name__ == "__main__":
    unittest.main()
