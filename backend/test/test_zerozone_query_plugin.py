import os
import sys
import unittest
from unittest.mock import MagicMock, patch

# Ensure backend root is on sys.path
backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

# Bypass mongo lookups during unit tests
import app.config

app.config._config_cache["data"] = {}
app.config._config_cache["last_update"] = 9999999999

from app.config import DEFAULT_BUILTIN_QUERY_PLUGINS, merge_query_plugin_config
from app.services import dns_query
from app.services.dns_query_plugin import zerozone
from app.utils import arlupdate, query_loader


class _FakeResp:
    def __init__(self, status_code=200, payload=None, json_exc=None):
        self.status_code = status_code
        self._payload = payload
        self._json_exc = json_exc

    def json(self):
        if self._json_exc is not None:
            raise self._json_exc
        return self._payload


class TestZeroZoneQueryPlugin(unittest.TestCase):
    def setUp(self):
        app.config._config_cache["data"] = {}
        app.config._config_cache["last_update"] = 9999999999

    def test_tc01_dual_source_domain_and_site_with_san_extraction(self):
        """TC-01: domain + site 双源融合收集，精准提取 URL/Host/SSL SAN 并过滤非归属域名"""
        calls = []

        def fake_http_req(url, method="get", **kwargs):
            calls.append((url, method, kwargs))
            body = kwargs["json"]
            qtype = body["query_type"]
            if qtype == "domain":
                return _FakeResp(
                    200,
                    {
                        "code": 0,
                        "message": "success",
                        "total": 3,
                        "data": [
                            {"url": "static.example.com", "domain": "static.example.com"},
                            {"url": "API.Example.com", "domain": "API.Example.com"},
                            {"url": "evil-example.com", "domain": "evil-example.com"},
                        ],
                    },
                )
            if qtype == "site":
                return _FakeResp(
                    200,
                    {
                        "code": 0,
                        "message": "success",
                        "total": 2,
                        "data": [
                            {
                                "url": "https://portal.example.com:8443/login",
                                "redirect_url": "https://sso.example.com/auth",
                                "hostname": "gw.example.com",
                                "ssl_hostname": "*.cdn.example.com",
                                "ssl_info": {
                                    "subject_cn": "*.internal.example.com",
                                    "detail": (
                                        "X509v3 Subject Alternative Name:\n"
                                        "    DNS:*.san1.example.com, DNS:san2.example.com, DNS:other.org\n"
                                    ),
                                },
                            },
                            {
                                "url": "http://192.0.2.10:8080",
                                "hostname": "",
                                "ssl_hostname": "",
                                "ssl_info": {},
                            },
                        ],
                    },
                )
            raise AssertionError(f"unexpected query_type: {qtype}")

        plugin = zerozone.Query()
        plugin.init_key(api_key="zz_fixture_key_0123456789", page_size=500, max_page=3, enable_site=True)
        plugin.request_interval = 0

        # page_size 必须钳制到 100
        self.assertEqual(plugin.page_size, 100)

        with patch.object(zerozone.utils, "http_req", side_effect=fake_http_req):
            found = plugin.sub_domains("example.com")

        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0][1], "post")
        self.assertEqual(calls[0][2]["proxy_domain"], "intel")
        self.assertEqual(calls[0][2]["json"]["query"], "url=$.example.com")
        self.assertEqual(calls[0][2]["json"]["query_type"], "domain")
        self.assertEqual(calls[0][2]["json"]["pagesize"], 100)

        self.assertEqual(calls[1][2]["json"]["query"], "url==example.com")
        self.assertEqual(calls[1][2]["json"]["query_type"], "site")

        self.assertEqual(
            found,
            [
                "api.example.com",
                "cdn.example.com",
                "gw.example.com",
                "internal.example.com",
                "portal.example.com",
                "san1.example.com",
                "san2.example.com",
                "sso.example.com",
                "static.example.com",
            ],
        )

    def test_tc02_enable_site_false_runs_through_run_plugin(self):
        """TC-02: enable_site=False 时仅查 domain 源，且 run_plugin 不会因布尔 False 误跳过插件"""
        calls = []

        def fake_http_req(url, method="get", **kwargs):
            calls.append(kwargs["json"]["query_type"])
            return _FakeResp(
                200,
                {
                    "code": 0,
                    "message": "success",
                    "total": 1,
                    "data": [{"url": "sub.example.com", "domain": "sub.example.com"}],
                },
            )

        plugin = zerozone.Query()
        plugin.request_interval = 0
        cfg = {
            "zerozone": {
                "enable": True,
                "api_key": "zz_fixture_key_0123456789",
                "page_size": 100,
                "max_page": 2,
                "enable_site": False,
            }
        }
        with patch.object(dns_query.Config, "QUERY_PLUGIN_CONFIG", cfg, create=True), patch.object(
            zerozone.utils, "http_req", side_effect=fake_http_req
        ):
            source_name, results = dns_query.run_plugin(plugin, "example.com")

        self.assertEqual(source_name, "zerozone")
        self.assertEqual(calls, ["domain"])
        self.assertEqual(results, ["sub.example.com"])
        # 共享配置字典未被原地 pop 污染
        self.assertTrue(cfg["zerozone"]["enable"])
        self.assertFalse(cfg["zerozone"]["enable_site"])

    def test_tc03_empty_api_key_still_skips_plugin_in_run_plugin(self):
        """TC-03: 凭据为空串或纯空白时 run_plugin 仍正确跳过"""
        plugin = zerozone.Query()
        cfg = {
            "zerozone": {
                "enable": True,
                "api_key": "   ",
                "page_size": 100,
                "max_page": 3,
                "enable_site": True,
            }
        }
        with patch.object(dns_query.Config, "QUERY_PLUGIN_CONFIG", cfg, create=True), patch.object(
            zerozone.utils, "http_req"
        ) as mock_req:
            source_name, results = dns_query.run_plugin(plugin, "example.com")

        self.assertEqual((source_name, results), ("zerozone", []))
        mock_req.assert_not_called()

    def test_tc04_pagination_early_stop_and_max_page_cap(self):
        """TC-04: 遵循 max_page 上限，遇到 total 或不足一页时提前停止"""
        pages_requested = []

        def fake_http_req(url, method="get", **kwargs):
            page = kwargs["json"]["page"]
            pages_requested.append(page)
            return _FakeResp(
                200,
                {
                    "code": 0,
                    "message": "success",
                    "total": "4",
                    "data": [
                        {"url": f"p{page}a.example.com"},
                        {"url": f"p{page}b.example.com"},
                    ],
                },
            )

        plugin = zerozone.Query()
        plugin.init_key(api_key="zz_fixture_key_0123456789", page_size=2, max_page=5, enable_site=False)
        plugin.request_interval = 0

        with patch.object(zerozone.utils, "http_req", side_effect=fake_http_req):
            found = plugin.sub_domains("example.com")

        # total=4, page_size=2 -> 2 页后即满足 2*2 >= 4，立即停翻，不发第 3 页请求
        self.assertEqual(pages_requested, [1, 2])
        self.assertEqual(
            found,
            ["p1a.example.com", "p1b.example.com", "p2a.example.com", "p2b.example.com"],
        )

    def test_tc05_quota_exhausted_and_key_sanitization(self):
        """TC-05: 翻页中途额度耗尽优雅早退保留已收集数据；异常消息不泄露明文 API Key"""
        secret_key = "zz_secret_do_not_leak_99999"

        def fake_http_req(url, method="get", **kwargs):
            page = kwargs["json"]["page"]
            if page == 1:
                return _FakeResp(
                    200,
                    {
                        "code": 0,
                        "message": "success",
                        "total": 100,
                        "data": [{"url": "a.example.com"}, {"url": "b.example.com"}],
                    },
                )
            return _FakeResp(
                200,
                {
                    "code": 1,
                    "message": f"今日查询次数已达上限 key={secret_key}",
                    "data": None,
                },
            )

        plugin = zerozone.Query()
        plugin.init_key(api_key=secret_key, page_size=2, max_page=5, enable_site=False)
        plugin.request_interval = 0
        fake_logger = MagicMock()
        plugin.logger = fake_logger

        with patch.object(zerozone.utils, "http_req", side_effect=fake_http_req):
            found = plugin.sub_domains("example.com")

        self.assertEqual(found, ["a.example.com", "b.example.com"])
        self.assertTrue(fake_logger.warning.called)
        logged_str = " ".join(str(a) for call in fake_logger.warning.call_args_list for a in call.args)
        self.assertNotIn(secret_key, logged_str)
        self.assertIn("zz_s****9999", logged_str)

    def test_tc06_probe_zerozone_key_success_and_sanitized_failure(self):
        """TC-06: probe_zerozone_key 返回额度概况，且失败时不泄露明文 Key"""
        empty_res = zerozone.probe_zerozone_key("")
        self.assertFalse(empty_res["ok"])

        secret_key = "zz_probe_secret_abcdef1234"
        with patch.object(
            zerozone.utils,
            "http_req",
            return_value=_FakeResp(
                200,
                {
                    "code": 0,
                    "message": "success",
                    "data": [],
                    "today_api_search_count": {"domain": "1/250", "site": "0/250"},
                },
            ),
        ):
            ok_res = zerozone.probe_zerozone_key(secret_key)

        self.assertTrue(ok_res["ok"])
        self.assertEqual(ok_res["quota"], {"domain": "1/250", "site": "0/250"})

        with patch.object(
            zerozone.utils,
            "http_req",
            side_effect=RuntimeError(f"connection failed for {secret_key}"),
        ):
            err_res = zerozone.probe_zerozone_key(secret_key)

        self.assertFalse(err_res["ok"])
        self.assertNotIn(secret_key, err_res["message"])
        self.assertIn("zz_p****1234", err_res["message"])

    def test_tc07_merge_query_plugin_config_preserves_existing_and_backfills_zerozone(self):
        """TC-07: 存量 query_plugin_config 合并默认项时不覆盖用户旧值且自动补齐 zerozone"""
        saved = {
            "hunter_qax": {"api_key": "existing_hunter", "enable": True, "max_page": 9, "page_size": 50},
            "alienvault": {"enable": False},
        }
        yaml_defaults = {
            "alienvault": {"enable": True},
            "hunter_qax": {"api_key": "", "enable": False, "max_page": 5, "page_size": 100},
        }
        merged = merge_query_plugin_config(saved, yaml_defaults)

        self.assertIn("zerozone", merged)
        self.assertEqual(merged["zerozone"], DEFAULT_BUILTIN_QUERY_PLUGINS["zerozone"])
        self.assertEqual(merged["hunter_qax"]["api_key"], "existing_hunter")
        self.assertTrue(merged["hunter_qax"]["enable"])
        self.assertFalse(merged["alienvault"]["enable"])

        # 若用户已显式关闭 zerozone.enable_site，合并时不得覆写回 True
        saved_with_zz = {
            "zerozone": {"api_key": "my_zz", "enable": True, "enable_site": False},
        }
        merged2 = merge_query_plugin_config(saved_with_zz, yaml_defaults)
        self.assertEqual(merged2["zerozone"]["api_key"], "my_zz")
        self.assertFalse(merged2["zerozone"]["enable_site"])
        self.assertEqual(merged2["zerozone"]["page_size"], 100)
        self.assertEqual(merged2["zerozone"]["max_page"], 3)

    def test_tc08_migrate_query_plugin_defaults_idempotent_backfill(self):
        """TC-08: arlupdate.migrate_query_plugin_defaults 无损补齐存量 general_config 且幂等"""
        store = {
            "general_config": {
                "_id": "general_config",
                "query_plugin_config": {
                    "hunter_qax": {"api_key": "kept", "enable": True},
                },
            }
        }

        class _FakeColl:
            def find_one(self, flt):
                return store.get(flt.get("_id"))

            def update_one(self, flt, upd, upsert=False):
                doc_id = flt.get("_id")
                doc = store.get(doc_id)
                if doc is None:
                    if not upsert:
                        return
                    doc = {"_id": doc_id}
                    store[doc_id] = doc
                for k, v in (upd.get("$set") or {}).items():
                    if "." in k:
                        parts = k.split(".")
                        cur = doc
                        for part in parts[:-1]:
                            cur = cur.setdefault(part, {})
                        cur[parts[-1]] = v
                    else:
                        doc[k] = v

        fake_coll = _FakeColl()
        with patch.object(arlupdate, "conn_db", return_value=fake_coll), patch(
            "app.config.clear_system_config_cache"
        ) as mock_clear, patch("app.config.bump_system_config_version") as mock_bump:
            arlupdate.migrate_query_plugin_defaults()
            # 第二次调用应因哨兵已 completed 而直接短路
            arlupdate.migrate_query_plugin_defaults()

        mock_clear.assert_called_once()
        mock_bump.assert_called_once()
        self.assertEqual(store["general_config"]["query_plugin_config"]["hunter_qax"]["api_key"], "kept")
        self.assertEqual(
            store["general_config"]["query_plugin_config"]["zerozone"],
            DEFAULT_BUILTIN_QUERY_PLUGINS["zerozone"],
        )
        self.assertEqual(store["migration_query_plugin_zerozone"]["status"], "completed")

    def test_tc09_query_loader_discovers_zerozone_plugin(self):
        """TC-09: load_query_plugins 自动发现 zerozone 插件"""
        plugins = query_loader.load_query_plugins(app.config.Config.dns_query_plugin_path)
        names = [p.source_name for p in plugins]
        self.assertIn("zerozone", names)

    def test_tc10_test_zerozone_route_uses_payload_or_saved_key(self):
        """TC-10: POST /api/system_config/test_zerozone 支持传参校验与已存配置回退"""
        from flask import Flask
        from app.routes.system_config import TestZeroZone

        flask_app = Flask(__name__)
        resource = TestZeroZone()

        with flask_app.test_request_context(
            "/api/system_config/test_zerozone",
            method="POST",
            json={"api_key": "zz_explicit_key_123456"},
        ), patch(
            "app.services.dns_query_plugin.zerozone.probe_zerozone_key",
            return_value={"ok": True, "message": "连接成功", "quota": {"domain": "1/250", "site": "0/250"}},
        ) as mock_probe:
            resp = TestZeroZone.post.__wrapped__(resource)

        mock_probe.assert_called_once_with("zz_explicit_key_123456")
        self.assertEqual(resp["code"], 200)
        self.assertEqual(resp["data"]["quota"]["domain"], "1/250")

        saved_cfg = {"zerozone": {"api_key": "zz_saved_key_987654", "enable": True}}
        with flask_app.test_request_context(
            "/api/system_config/test_zerozone",
            method="POST",
            json={},
        ), patch.object(app.config.Config, "QUERY_PLUGIN_CONFIG", saved_cfg, create=True), patch(
            "app.services.dns_query_plugin.zerozone.probe_zerozone_key",
            return_value={"ok": False, "message": "无效的 API Key", "quota": {}},
        ) as mock_probe2:
            resp2 = TestZeroZone.post.__wrapped__(resource)

        mock_probe2.assert_called_once_with("zz_saved_key_987654")
        self.assertEqual(resp2["code"], 400)
        self.assertEqual(resp2["message"], "无效的 API Key")


if __name__ == "__main__":
    unittest.main()
